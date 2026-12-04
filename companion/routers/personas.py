"""
User persona API router (M1-B). Read-only.

Endpoints (all require X-Auth-Token):
  GET /api/personas             - list of all personas
  GET /api/personas/{persona_id} - one persona

Personas are structurally independent of cards: only id/name/description.

Dependencies: companion.core.personas + routers.common only.
Interface: create_personas_router(config, personas_dir=None) -> APIRouter.
"""

from fastapi import APIRouter, Depends, HTTPException

from companion.core import personas as P
from companion.routers.common import make_auth_dependency


def _view(persona: P.Persona) -> dict:
    return {"id": persona.id, "name": persona.name, "description": persona.description}


def create_personas_router(config: dict, personas_dir=None) -> APIRouter:
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["personas"], dependencies=[Depends(auth)])

    def _load(persona_id: str) -> P.Persona:
        try:
            return P.load_persona(persona_id, personas_dir)
        except P.PersonaError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @router.get("/personas")
    def list_personas():
        personas, errors = P.discover_personas(personas_dir)
        return {"personas": [_view(p) for p in personas], "errors": errors}

    @router.get("/personas/{persona_id}")
    def get_persona(persona_id: str):
        return _view(_load(persona_id))

    return router
