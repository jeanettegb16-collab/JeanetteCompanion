"""
Thread API router (M1-B).

Endpoints (all require X-Auth-Token):
  GET  /api/threads                        - metadata list (snapshots excluded;
                                              corrupt threads appear with ok=False)
  GET  /api/threads/{thread_id}            - full thread: meta + messages
  POST /api/threads/{thread_id}/messages   - append {"role", "content"}

Error mapping (core errors -> HTTP):
  ThreadError "not found"      -> 404
  ThreadError (bad id/role/content) -> 400
  CorruptThreadError           -> 500 (server data problem, file left untouched)

Dependencies: companion.core.threads + routers.common only.
Interface: create_threads_router(config, threads_dir=None) -> APIRouter.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from companion.core import threads as T
from companion.routers.common import make_auth_dependency


class MessageIn(BaseModel):
    role: str
    content: str


def _raise(e: T.ThreadError) -> None:
    if isinstance(e, T.CorruptThreadError):
        raise HTTPException(status_code=500, detail=str(e))
    if "not found" in str(e):
        raise HTTPException(status_code=404, detail=str(e))
    raise HTTPException(status_code=400, detail=str(e))


def create_threads_router(config: dict, threads_dir=None) -> APIRouter:
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["threads"], dependencies=[Depends(auth)])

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
            t = T.append_message(thread_id, body.role, body.content, threads_dir=threads_dir)
        except T.ThreadError as e:
            _raise(e)
        return {"meta": t.meta, "last_message": t.messages[-1]}

    return router
