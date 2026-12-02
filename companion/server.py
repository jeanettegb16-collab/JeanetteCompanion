"""
FastAPI server for Jeanette's Companion (M0-B).

Endpoints:
  GET  /health                 - liveness + config summary (no secrets)
  GET  /api/inference/models   - list models on the inference endpoint
  POST /api/chat               - one chat completion round-trip

Protected endpoints require header X-Auth-Token == UI_AUTH_TOKEN from .env.
"""

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from companion.config import load_config
from companion.core.inference import InferenceClient, InferenceError

log = logging.getLogger("companion.server")


class ChatRequest(BaseModel):
    messages: list
    model: Optional[str] = None
    max_tokens: int = 512
    temperature: float = 0.7


def create_app(config: Optional[dict] = None) -> FastAPI:
    config = config or load_config()
    client = InferenceClient(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Resolve the key at startup so /health can report it.
        client.load_key()
        log.info(
            "Server ready. Inference target: %s | key: %s",
            client.base_url,
            client.key_source,
        )
        yield

    app = FastAPI(title="Jeanette's Companion", version="0.1.0-m0b", lifespan=lifespan)

    def _check_token(x_auth_token: Optional[str]) -> None:
        expected = config["env"]["ui_auth_token"]
        if not expected:
            log.warning("UI_AUTH_TOKEN is empty in .env - endpoints are UNPROTECTED")
            return
        if x_auth_token != expected:
            raise HTTPException(status_code=401, detail="Invalid or missing X-Auth-Token")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "server": f"{config['env']['host']}:{config['env']['port']}",
            "inference_mode": config["inference"]["mode"],
            "inference_target": client.base_url,
            "key_available": client.key_available,
            "key_source": client.key_source,
        }

    @app.get("/api/inference/models")
    def models(x_auth_token: Optional[str] = Header(default=None)):
        _check_token(x_auth_token)
        try:
            return {"models": client.models()}
        except InferenceError as e:
            raise HTTPException(status_code=502, detail=str(e))

    @app.post("/api/chat")
    def chat(req: ChatRequest, x_auth_token: Optional[str] = Header(default=None)):
        _check_token(x_auth_token)
        try:
            return client.chat(
                req.messages,
                model=req.model,
                max_tokens=req.max_tokens,
                temperature=req.temperature,
            )
        except InferenceError as e:
            raise HTTPException(status_code=502, detail=str(e))

    # Static UI (last, so it never shadows the API routes above)
    from companion.config import get_project_root
    ui_dir = os.path.join(get_project_root(), "ui")
    if os.path.isdir(ui_dir):
        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")

    return app
