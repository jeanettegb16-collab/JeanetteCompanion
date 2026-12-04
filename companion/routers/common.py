"""
Shared router plumbing (M1-B).

Responsibility: the single auth dependency used by every /api/* router,
so the token rule lives in exactly one place. Nothing else shared -
routers must not depend on each other.

Dependencies: FastAPI + stdlib only.
Interface: make_auth_dependency(expected_token) -> callable for Depends.
"""

from hmac import compare_digest
from typing import Optional

from fastapi import Header, HTTPException


def make_auth_dependency(expected_token: Optional[str]):
    """Returns an async-free dependency that enforces X-Auth-Token.
    An absent or whitespace-only expected token denies every request."""
    expected = expected_token.encode("utf-8") if expected_token and expected_token.strip() else b""

    def _check(x_auth_token: Optional[str] = Header(default=None)) -> None:
        if (not expected or x_auth_token is None
                or not compare_digest(x_auth_token.encode("utf-8"), expected)):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Auth-Token")
    return _check
