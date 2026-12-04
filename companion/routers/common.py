"""
Shared router plumbing (M1-B).

Responsibility: the single auth dependency used by every /api/* router,
so the token rule lives in exactly one place. Nothing else shared -
routers must not depend on each other.

Dependencies: FastAPI + stdlib only.
Interface: make_auth_dependency(expected_token) -> callable for Depends.
"""

from typing import Optional

from fastapi import Header, HTTPException


def make_auth_dependency(expected_token: str):
    """Returns an async-free dependency that enforces X-Auth-Token.
    An empty expected token leaves endpoints unprotected (server.py
    logs a startup warning about this, as in M0-B)."""
    def _check(x_auth_token: Optional[str] = Header(default=None)) -> None:
        if not expected_token:
            return
        if x_auth_token != expected_token:
            raise HTTPException(status_code=401, detail="Invalid or missing X-Auth-Token")
    return _check
