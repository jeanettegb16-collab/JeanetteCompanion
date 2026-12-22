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
        self._configured = False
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

    @classmethod
    def for_provider(cls, base_url: str, key: Optional[str]):
        """Use only this provider's credential; never consult legacy key sources."""
        client = cls.__new__(cls)
        client.base_url = base_url
        client._configured = True
        client._key = key or None
        client._key_source = "server settings" if key else None
        return client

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
                timeout=5, follow_redirects=False, trust_env=False,
            )
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    def load_key(self) -> bool:
        """Resolve the API key. Returns True on success. Safe to call repeatedly."""
        if self._configured:
            return self.key_available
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
    def _request(self, method: str, path: str, timeout: int, **kwargs):
        try:
            return httpx.request(method, f"{self.base_url}/{path}", headers=self._headers(),
                                 timeout=timeout, follow_redirects=False, trust_env=False, **kwargs)
        except (httpx.HTTPError, ValueError):
            raise InferenceError("Could not reach the inference provider") from None

    @staticmethod
    def _response(response) -> dict:
        if response.status_code in (401, 403):
            raise InferenceError(f"Provider authentication failed (HTTP {response.status_code})")
        if not response.is_success:
            raise InferenceError(f"Inference provider returned HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError:
            raise InferenceError("Inference provider did not return valid JSON") from None
        if not isinstance(result, dict):
            raise InferenceError("Inference provider returned an unexpected response")
        return result

    def models(self) -> list:
        result = self._response(self._request("GET", "models", 10))
        models = result.get("data")
        if not isinstance(models, list):
            raise InferenceError("Inference provider did not return a model list")
        return models

    def chat(
        self,
        messages: list,
        model: Optional[str] = None,
        max_tokens: int = 512,
        temperature: float = 0.7,
        *, timeout: int = 300,
    ) -> dict:
        payload = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if model:
            payload["model"] = model

        return self.send_payload(payload, timeout=timeout)

    def send_payload(self, payload, *, timeout=300):
        if not self.key_available and not self._configured:
            self.load_key()
        r = self._request("POST", "chat/completions", timeout, json=payload)
        if r.status_code == 401 and not self._configured:
            # Legacy Studio key may have rotated. Re-resolve for the same URL.
            self._key = None
            self._key_source = None
            if self.load_key():
                r = self._request("POST", "chat/completions", timeout, json=payload)
        return self._response(r)
