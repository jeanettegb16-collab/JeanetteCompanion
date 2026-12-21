"""Persist an inference provider and switch clients without moving credentials."""

import ipaddress
import json
import os
from threading import Lock
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

import httpx

from companion.config import get_project_root
from companion.core.inference import InferenceClient, InferenceError
from companion.core.key_storage import CredentialError, CredentialStorage, WindowsCredentialStorage
from companion.core.settings import SettingsError, atomic_write_text, checked_file

_FILENAME = "inference-credentials.json"


def _text(value, name: str, limit: int) -> str:
    try:
        if isinstance(value, str) and len(value.encode("utf-8")) <= limit \
                and not any(ord(c) < 32 or ord(c) == 127 for c in value):
            return value.strip()
    except UnicodeError:
        pass
    raise ValueError(f"Invalid {name}")


def _base_url(value) -> str:
    value = _text(value, "API base URL", 2048)
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc \
                or parts.port == 0 or any(c.isspace() or c in "\\?#" for c in value):
            raise ValueError
        url = httpx.URL(value)
        if url.scheme == "http":
            host = url.host
            if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
                raise ValueError
        return str(url).rstrip("/")
    except (ValueError, httpx.InvalidURL):
        raise ValueError("Use an HTTPS API base URL, or HTTP on loopback, without credentials, query, or fragment") from None


def _api_key(value) -> str:
    key = _text(value, "API key", 4096)
    if any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError("Invalid API key")
    return key


class _Provider(NamedTuple):
    client: InferenceClient
    model: Optional[str] = None
    protected_key: Optional[str] = None
    legacy: bool = False


class InferenceSettings:
    """Use a single provider snapshot per call. Persist before switching it."""

    def __init__(self, config: dict, credentials: Optional[CredentialStorage] = None):
        self._root = config.get("paths", {}).get("data") or os.path.join(get_project_root(), "data")
        self._credentials = credentials if credentials is not None else WindowsCredentialStorage()
        self._lock = Lock()
        try:
            path = checked_file(self._root, _FILENAME, write=True)
            with open(path, encoding="utf-8") as f:
                record = json.load(f)
            url = _base_url(record["base_url"])
            model = _text(record.get("model", ""), "model ID", 512) or None
            protected = record.get("protected_key")
            legacy = record.get("legacy", False)
            if (protected is not None and (not isinstance(protected, str) or not protected)) \
                    or type(legacy) is not bool or (protected and legacy):
                raise ValueError
            key = _api_key(self._credentials.unprotect(protected, url)) if protected else None
            client = InferenceClient.for_provider(url, key)
            if legacy:
                original = InferenceClient(config)
                legacy = original.base_url == url
                if legacy:
                    client = original
            self._provider = _Provider(client, model, protected, legacy)
        except FileNotFoundError:
            self._provider = _Provider(InferenceClient(config), legacy=True)
        except (OSError, ValueError, TypeError, KeyError, SettingsError, CredentialError):
            raise InferenceError("Saved inference settings could not be loaded") from None

    @property
    def client(self) -> InferenceClient:
        return self._provider.client

    def load_key(self) -> bool:
        return self.client.load_key()

    def _public(self, provider: _Provider) -> dict:
        return {"base_url": provider.client.base_url, "model": provider.model,
                "key_configured": provider.client.key_available,
                "key_saved": provider.protected_key is not None}

    def get(self) -> dict:
        return self._public(self._provider)

    def update(self, body) -> dict:
        if not isinstance(body, dict) or body.keys() - {"base_url", "model", "api_key"}:
            raise ValueError("Invalid inference settings")
        url = _base_url(body.get("base_url"))
        model = _text(body.get("model", ""), "model ID", 512) or None
        with self._lock:
            current = self._provider
            try:
                if "api_key" not in body and url == current.client.base_url:
                    provider = current._replace(model=model)
                else:
                    key = _api_key(body.get("api_key", ""))
                    protected = self._credentials.protect(key, url) if key else None
                    provider = _Provider(InferenceClient.for_provider(url, key), model, protected)
                os.makedirs(self._root, exist_ok=True)
                path = checked_file(self._root, _FILENAME, write=True)
                atomic_write_text(path, json.dumps({"base_url": url, "model": model or "",
                                                    "protected_key": provider.protected_key,
                                                    "legacy": provider.legacy}) + "\n")
            except (OSError, SettingsError, CredentialError):
                raise InferenceError("Inference settings could not be saved securely") from None
            self._provider = provider
            return self._public(provider)

    def models(self) -> list:
        return self.client.models()

    def delivery(self):
        provider = self._provider
        return provider.client, provider.model

    def chat(self, messages, model=None, **kwargs) -> dict:
        provider = self._provider
        return provider.client.chat(messages, model=model or provider.model, **kwargs)

    def test_connection(self) -> dict:
        provider = self._provider
        if not provider.model:
            provider.client.models()
            return {"checked": "models"}
        reply = provider.client.chat([{"role": "user", "content": "Reply with OK."}],
                                     model=provider.model, max_tokens=16, timeout=30)
        try:
            content = reply["choices"][0]["message"]["content"]
        except (KeyError, TypeError, IndexError):
            content = None
        if not isinstance(content, str) or not content.strip():
            raise InferenceError("Inference provider did not return a chat reply")
        return {"checked": "chat"}
