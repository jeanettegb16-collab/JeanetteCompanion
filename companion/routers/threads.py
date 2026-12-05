"""
Thread API router (M1-B).

Endpoints (all require X-Auth-Token):
  GET  /api/threads                        - metadata list (snapshots excluded;
                                              corrupt threads appear with ok=False)
  GET  /api/threads/{thread_id}            - full thread: meta + messages
  POST /api/threads/{thread_id}/messages   - append {"role", "content"}

Error mapping (core errors -> HTTP, via thread_error_status):
  ThreadBusyError / ThreadAlreadyExists        -> 409
  ThreadNotFound                               -> 404
  CorruptThreadError / ThreadWriteError        -> 500
  ThreadError (bad id/role/content)            -> 400

The append endpoint takes the same per-thread mutation lock a chat turn
takes, non-blocking: while a generation is in flight the append is
refused and nothing is written. Reads stay available.

Dependencies: companion.core.threads + routers.common only.
Interface: create_threads_router(config, threads_dir=None) -> APIRouter.
"""

import hashlib

from companion.core import artwork
from fastapi.responses import Response
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from companion.core import threads as T
from companion.routers.common import make_auth_dependency


class MessageIn(BaseModel):
    role: str
    content: str


def thread_error_status(e: T.ThreadError) -> int:
    """Single source of truth: one core thread failure -> one HTTP status."""
    if isinstance(e, (T.CorruptThreadError, T.ThreadWriteError)):
        return 500
    if isinstance(e, (T.ThreadBusyError, T.ThreadAlreadyExists)):
        return 409
    if isinstance(e, T.ThreadNotFound):
        return 404
    return 400


def _raise(e: T.ThreadError) -> None:
    raise HTTPException(status_code=thread_error_status(e), detail=str(e)) from e


def create_threads_router(config: dict, threads_dir=None) -> APIRouter:
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["threads"], dependencies=[Depends(auth)])

    @router.get('/artwork/{digest}')
    def get_artwork(digest: str):
        try:
            path = artwork.object_path(threads_dir or T.default_threads_dir(), digest)
            with open(path, 'rb') as stream:
                data = stream.read(artwork.LIMIT + 1)
            mime = artwork.media_type(data)
            if not mime or len(data) > artwork.LIMIT or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
        except (ValueError, OSError):
            raise HTTPException(404, 'Artwork unavailable') from None
        return Response(data, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox"})

    @router.get("/threads")
    def list_threads():
        return {"threads": T.list_threads(threads_dir)}

    @router.get("/threads/{thread_id}")
    def get_thread(thread_id: str):
        try:
            t = T.get_thread(thread_id, threads_dir)
        except T.ThreadError as e:
            _raise(e)
        return {"meta": t.meta, "messages": t.messages}

    @router.post("/threads/{thread_id}/messages")
    def append_message(thread_id: str, body: MessageIn):
        try:
            with T.thread_mutating(thread_id, threads_dir, blocking=False):
                t = T.append_message(thread_id, body.role, body.content, threads_dir=threads_dir)
        except T.ThreadError as e:
            _raise(e)
        return {"meta": t.meta, "last_message": t.messages[-1]}

    return router
