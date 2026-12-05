"""
FastAPI application factory for Jeanette's Companion (M1-B).

Thin by design: builds the active inference client, registers routers,
and keeps /health, model discovery, and the static UI mount.

Endpoints (routers):
  POST /api/chat                 - raw passthrough OR character mode (routers/chat.py)
  GET  /api/inference/models     - list models on the inference endpoint
  GET  /api/characters[/{id}[/media]]   (routers/characters.py)
  GET  /api/personas[/{id}]              (routers/personas.py)
  GET  /api/threads[/{id}[/messages]]    (routers/threads.py)
  GET/PUT /api/settings/system-prompt, backups, restore;
  PUT /api/characters/{id}, /api/personas/{id}; POST /api/prompt/preview
       (routers/settings.py)

Protected endpoints require header X-Auth-Token == UI_AUTH_TOKEN from .env.
"""

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles

from companion.config import load_config, get_project_root
from companion.core.inference import InferenceError
from companion.core.inference_settings import InferenceSettings
from companion.routers.chat import create_chat_router
from companion.routers.characters import create_characters_router
from companion.routers.common import make_auth_dependency as make_check
from companion.routers.personas import create_personas_router
from companion.routers.settings import create_settings_router
from companion.routers.threads import create_threads_router

log = logging.getLogger("companion.server")


def create_app(config: Optional[dict] = None, client=None) -> FastAPI:
    config = config or load_config()
    inference = InferenceSettings(config) if client is None else None
    if inference is not None:
        client = inference

    def current_client():
        return inference.client if inference is not None else client

    token = config.get("env", {}).get("ui_auth_token") or ""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Resolve the key at startup so /health can report it.
        client.load_key()
        log.info(
            "Server ready. Inference target: %s | key: %s",
            current_client().base_url,
            current_client().key_source,
        )
        if not token.strip():
            log.warning("UI_AUTH_TOKEN is missing or blank - protected API requests will be denied")
        yield

    app = FastAPI(title="Jeanette's Companion", version="0.2.0-m1b", lifespan=lifespan)

    _token_check = make_check(token)

    # Routers (registered before the static mount so they always win)
    app.include_router(create_chat_router(config, client))
    app.include_router(create_characters_router(config))
    app.include_router(create_personas_router(config))
    app.include_router(create_settings_router(config, inference=inference))
    app.include_router(create_threads_router(config))

    @app.get("/health")
    def health():
        active = current_client()
        return {
            "status": "ok",
            "server": f"{config['env']['host']}:{config['env']['port']}",
            "inference_mode": config["inference"]["mode"],
            "inference_target": active.base_url,
            "key_available": active.key_available,
            "key_source": active.key_source,
        }

    @app.get("/api/inference/models")
    def models(x_auth_token: Optional[str] = Header(default=None)):
        _token_check(x_auth_token)
        try:
            return {"models": client.models()}
        except InferenceError as e:
            raise HTTPException(status_code=502, detail=str(e))

    # Static UI (last, so it never shadows the API routes above)
    ui_dir = os.path.join(get_project_root(), "ui")
    if os.path.isdir(ui_dir):
        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")

    return app
