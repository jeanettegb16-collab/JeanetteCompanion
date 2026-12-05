"""OS-backed protection for credentials persisted by Companion."""

import base64
import ctypes
import os
from ctypes import wintypes
from typing import Protocol


class CredentialError(Exception):
    """The OS could not protect or recover a credential."""


class CredentialStorage(Protocol):
    def protect(self, secret: str, scope: str) -> str: ...

    def unprotect(self, protected: str, scope: str) -> str: ...


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


class WindowsCredentialStorage:
    """DPAPI, scoped to the current Windows user and the provider URL."""

    @staticmethod
    def _transform(data: bytes, scope: str, *, encrypt: bool) -> bytes:
        if os.name != "nt":
            raise CredentialError("Secure API key storage is unavailable on this platform")
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
        blob_ptr = ctypes.POINTER(_Blob)
        fn.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, blob_ptr]
        fn.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        source = ctypes.create_string_buffer(data)
        entropy = scope.encode("utf-8")
        salt = ctypes.create_string_buffer(entropy)
        result = _Blob()
        if not fn(ctypes.byref(_Blob(len(data), ctypes.addressof(source))), None,
                  ctypes.byref(_Blob(len(entropy), ctypes.addressof(salt))), None, None,
                  1, ctypes.byref(result)):  # CRYPTPROTECT_UI_FORBIDDEN
            raise CredentialError("Windows could not access the saved API key")
        try:
            return ctypes.string_at(result.data, result.size)
        finally:
            kernel32.LocalFree(result.data)

    def protect(self, secret: str, scope: str) -> str:
        return base64.b64encode(self._transform(secret.encode("utf-8"), scope, encrypt=True)).decode("ascii")

    def unprotect(self, protected: str, scope: str) -> str:
        try:
            return self._transform(base64.b64decode(protected, validate=True), scope, encrypt=False).decode("utf-8")
        except ValueError:
            raise CredentialError("Saved API key is invalid") from None
