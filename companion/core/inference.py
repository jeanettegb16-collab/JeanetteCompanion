"""
Inference client for Jeanette's Companion (M0-B).

Talks to any OpenAI-compatible /v1 endpoint. Unsloth Studio is NOT a
dependency: it is merely one possible provider of the API key file.

Key resolution order:
  1. PRIMARY   - API_KEY_FILE in .env: absolute path to a file holding the key.
  2. OPTIONAL  - best-effort scan of STUDIO_AUTH_DIR (default: the Unsloth
                 Studio auth folder) for small candidate files, each validated
                 against the endpoint before being accepted.

Rules honored here:
  - Key contents are never printed, logged, or embedded in error messages.
    Only file names/paths and HTTP status codes appear in logs.
  - Studio's internal database is never opened; discovery only lists plain
    files by name/size and validates them over HTTP.
"""

import logging
import os
from typing import Optional

import httpx

log = logging.getLogger("companion.inference")

DEFAULT_STUDIO_AUTH_DIR = os.path.join(
    os.path.expanduser("~"), ".unsloth", "studio", "auth"
)
# File extensions that are never key files (databases, logs, pid files, ...)
_DISCOVERY_SKIP_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".log", ".pid", ".tmp", ".marker")


class InferenceError(Exception):
    """Base error for inference client problems. Messages are safe to log."""


class KeyFileError(InferenceError):
    def __init__(self, path: str, reason: str):
        # `path` is fine to expose; key content is not.
        super().__init__(f"API key file {path!r}: {reason}")


class InferenceClient:
    def __init__(self, config: dict, studio_auth_dir: Optional[str] = None):
        inf = config["inference"]
        if inf.get("mode") != "explicit":
            raise InferenceError(
                f"Inference mode {inf.get('mode')!r} not implemented yet (M0-B uses 'explicit')"
            )
        host = inf["explicit"]["host"]
        port = int(inf["explicit"]["port"])
        self.base_url = f"http://{host}:{port}/v1"

        self._key_file = config.get("env", {}).get("api_key_file", "") or ""
        self._studio_auth_dir = (
            studio_auth_dir
            or os.getenv("STUDIO_AUTH_DIR")
            or DEFAULT_STUDIO_AUTH_DIR
        )
        # Discovery is opt-out, never a hard dependency.
        self._allow_discovery = os.getenv("ALLOW_KEY_DISCOVERY", "1") != "0"

        self._key: Optional[str] = None
        self._key_source: Optional[str] = None  # log-safe description (file name only)

    # ------------------------------------------------------------------ key
    @property
    def key_available(self) -> bool:
        return self._key is not None

    @property
    def key_source(self) -> str:
        return self._key_source or "none"

    @staticmethod
    def _read_key_file(path: str) -> str:
        if not os.path.isfile(path):
            raise KeyFileError(path, "file not found")
        try:
            with open(path, "r", encoding="utf-8") as f:
                key = f.read().strip()
        except (OSError, UnicodeDecodeError) as e:
            raise KeyFileError(path, f"unreadable ({e.__class__.__name__})")
        if not key:
            raise KeyFileError(path, "file is empty")
        return key

    def _validate_key(self, key: str) -> bool:
        """Ask the endpoint itself whether this key works. No Studio internals."""
        try:
            r = httpx.get(
                f"{self.base_url}/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=5,
            )
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    def load_key(self) -> bool:
        """Resolve the API key. Returns True on success. Safe to call repeatedly."""
        # 1. PRIMARY: explicit file from .env
        if self._key_file:
            try:
                self._key = self._read_key_file(self._key_file)
                self._key_source = f"API_KEY_FILE ({os.path.basename(self._key_file)})"
                log.info("API key loaded from %s", self._key_source)
                return True
            except KeyFileError as e:
                log.warning("%s - falling back to discovery", e)

        # 2. OPTIONAL: best-effort scan of the Studio auth directory
        if self._allow_discovery and os.path.isdir(self._studio_auth_dir):
            try:
                names = sorted(os.listdir(self._studio_auth_dir))
            except OSError as e:
                log.info("Key discovery skipped (cannot list dir: %s)", e.__class__.__name__)
                names = []
            for name in names:
                path = os.path.join(self._studio_auth_dir, name)
                try:
                    if not os.path.isfile(path):
                        continue
                    if name.lower().endswith(_DISCOVERY_SKIP_SUFFIXES):
                        continue
                    if os.path.getsize(path) > 4096:  # a key is small; a database is not
                        continue
                    candidate = self._read_key_file(path)
                except (KeyFileError, OSError):
                    continue
                if self._validate_key(candidate):
                    self._key = candidate
                    self._key_source = f"discovered in STUDIO_AUTH_DIR ({name})"
                    log.info("API key %s", self._key_source)
                    return True
                # wrong file: keep looking, never print the candidate
        if self._key is None:
            log.warning(
                "No API key available (API_KEY_FILE unset/invalid; discovery failed or disabled)"
            )
        return self._key is not None

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    # ------------------------------------------------------------------ api
    def models(self) -> list:
        r = httpx.get(f"{self.base_url}/models", headers=self._headers(), timeout=10)
        if r.status_code == 401:
            raise InferenceError(
                "Authentication failed (HTTP 401). Check API_KEY_FILE in .env."
            )
        r.raise_for_status()
        return r.json().get("data", [])

    def chat(
        self,
        messages: list,
        model: Optional[str] = None,
        max_tokens: int = 512,
        temperature: float = 0.7,
    ) -> dict:
        if not self.key_available and not self.load_key():
            raise InferenceError(
                "No API key available. Set API_KEY_FILE in .env or enable discovery."
            )
        payload = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if model:
            payload["model"] = model

        def _post():
            return httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
                timeout=300,
            )

        r = _post()
        if r.status_code == 401:
            # Key may have rotated (Studio restart): re-resolve once and retry.
            self._key = None
            if self.load_key():
                r = _post()
        if r.status_code == 401:
            raise InferenceError(
                "Authentication failed (HTTP 401). Check API_KEY_FILE in .env."
            )
        r.raise_for_status()
        return r.json()
