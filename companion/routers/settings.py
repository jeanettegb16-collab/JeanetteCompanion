"""
Settings API router (M1-C, batch 1).

Endpoints (all require X-Auth-Token, like every other /api router):
  GET  /api/settings/system-prompt      current global system prompt
  PUT  /api/settings/system-prompt      replace it (validated -> backup -> atomic write)
  PUT  /api/characters/{card_id}        edit card fields (partial merge, validated)
  PUT  /api/personas/{persona_id}       edit persona fields
  POST /api/prompt/preview              EXACT prompt assembly for a character+persona
  GET  /api/settings/backups            list restorable config backups
  POST /api/settings/restore            restore one backup (itself reversible)

All writes go through companion.core.settings. Validation reuses the
existing card/persona validators, so the API can never put a file in a
state the loaders would reject. A failed validation or write leaves the
original file intact. No credentials appear in requests or responses.

The preview endpoint calls the same functions the chat router uses
(core.prompt.load_system_prompt / build_system_layers / assemble_messages),
so it reproduces the real inference assembly - not an approximation.

Dependencies: core.{settings,characters,personas,prompt} + routers.common.
Interface: create_settings_router(config, cards_dir=None, personas_dir=None,
                                  backups_dir=None, system_prompt_path=None)
"""

import os
from typing import Optional

import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from companion.core import characters as C
from companion.core import personas as P
from companion.core import prompt as PR
from companion.core import settings as S
from companion.routers.common import make_auth_dependency


class SystemPromptIn(BaseModel):
    content: str


class CharacterEdit(BaseModel):
    name: Optional[str] = None
    instruction: Optional[str] = None
    tagline: Optional[str] = None
    reminder: Optional[str] = None


class PersonaEdit(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class PreviewIn(BaseModel):
    character_id: str
    persona_id: Optional[str] = None


class RestoreIn(BaseModel):
    backup: str


_NO_PERSONA = P.Persona(id="(none)", name="the user", description="", raw={})


def _resolve_persona(persona_id: Optional[str], personas_dir):
    """Same rule as the chat router: explicit id must exist; omitted ->
    'default' if present, else a minimal anonymous persona."""
    try:
        return P.load_persona(persona_id or "default", personas_dir)
    except P.PersonaError:
        if persona_id is not None:
            raise
        return _NO_PERSONA


def _card_file_path(card: C.CharacterCard, cards_dir=None) -> str:
    d = card.directory or (cards_dir or C.default_cards_dir())
    for ext in (".yaml", ".yml"):
        p = os.path.join(d, card.id + ext)
        if os.path.isfile(p):
            return p
    raise HTTPException(status_code=500, detail=f"card file for {card.id!r} not found on disk")


def create_settings_router(config: dict, cards_dir=None, personas_dir=None,
                           backups_dir=None, system_prompt_path=None) -> APIRouter:
    auth = make_auth_dependency(config["env"]["ui_auth_token"])
    router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(auth)])
    sp_path = system_prompt_path or PR.DEFAULT_SYSTEM_PROMPT_PATH

    # ------------------------------------------------------------- system prompt
    @router.get("/settings/system-prompt")
    def get_system_prompt():
        try:
            return {"content": PR.load_system_prompt(sp_path)}
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="system prompt file not found")

    @router.put("/settings/system-prompt")
    def put_system_prompt(body: SystemPromptIn):
        if not body.content.strip():
            raise HTTPException(status_code=400, detail="content must be a non-empty string")
        backup = None
        try:
            S.validate_size(body.content, S.MAX_SYSTEM_PROMPT_BYTES, "system prompt")
            if os.path.isfile(sp_path):
                backup = S.backup_file(sp_path, backups_dir)
            S.atomic_write_text(sp_path, body.content)
        except S.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"write failed ({e.__class__.__name__})")
        return {"ok": True, "backup": backup}

    # ------------------------------------------------------------- characters
    @router.put("/characters/{card_id}")
    def put_character(card_id: str, body: CharacterEdit):
        try:
            card = C.load_card(card_id, cards_dir)
        except C.CardError as e:
            raise HTTPException(status_code=404, detail=str(e))
        merged = dict(card.raw)
        for field in ("name", "instruction", "tagline", "reminder"):
            value = getattr(body, field)
            if value is not None:
                merged[field] = value
        try:
            C._validate(card_id, merged)  # existing validator: API cannot break the card
        except C.CardError as e:
            raise HTTPException(status_code=400, detail=str(e))
        path = _card_file_path(card, cards_dir)
        text = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False,
                              default_flow_style=False)
        try:
            S.validate_size(text, S.MAX_YAML_DOC_BYTES, "character card")
            backup = S.backup_file(path, backups_dir)
            S.atomic_write_text(path, text)
        except S.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"write failed ({e.__class__.__name__})")
        return {"ok": True, "backup": backup}

    # ------------------------------------------------------------- personas
    @router.put("/personas/{persona_id}")
    def put_persona(persona_id: str, body: PersonaEdit):
        try:
            persona = P.load_persona(persona_id, personas_dir)
        except P.PersonaError as e:
            raise HTTPException(status_code=404, detail=str(e))
        merged = dict(persona.raw)
        for field in ("name", "description"):
            value = getattr(body, field)
            if value is not None:
                merged[field] = value
        try:
            P._validate(persona_id, merged)
        except P.PersonaError as e:
            raise HTTPException(status_code=400, detail=str(e))
        d = persona.directory or (personas_dir or P.default_personas_dir())
        path = None
        for ext in (".yaml", ".yml"):
            p = os.path.join(d, persona_id + ext)
            if os.path.isfile(p):
                path = p
                break
        if path is None:
            raise HTTPException(status_code=500, detail=f"persona file for {persona_id!r} not found")
        text = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False,
                              default_flow_style=False)
        try:
            S.validate_size(text, S.MAX_YAML_DOC_BYTES, "persona")
            backup = S.backup_file(path, backups_dir)
            S.atomic_write_text(path, text)
        except S.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"write failed ({e.__class__.__name__})")
        return {"ok": True, "backup": backup}

    # ------------------------------------------------------------- prompt preview
    @router.post("/prompt/preview")
    def prompt_preview(body: PreviewIn):
        try:
            card = C.load_card(body.character_id, cards_dir)
        except C.CardError as e:
            raise HTTPException(status_code=404, detail=str(e))
        try:
            persona = _resolve_persona(body.persona_id, personas_dir)
        except P.PersonaError as e:
            raise HTTPException(status_code=404, detail=str(e))
        system_prompt = PR.load_system_prompt(sp_path)
        layers = PR.build_system_layers(system_prompt, card, persona)
        assembled = PR.assemble_messages(system_prompt, card, persona, [],
                                         include_initial=True)
        return {"layers": layers, "assembled": assembled}

    # ------------------------------------------------------------- backups / restore
    @router.get("/settings/backups")
    def list_backups():
        return {"backups": S.list_backups(backups_dir)}

    @router.post("/settings/restore")
    def restore(body: RestoreIn):
        search_dirs = [os.path.dirname(sp_path),
                       cards_dir or C.default_cards_dir(),
                       personas_dir or P.default_personas_dir()]
        try:
            result = S.restore_backup(body.backup, backups_dir, search_dirs=search_dirs)
        except S.SettingsError as e:
            status = 404 if "not found" in str(e) else 400
            raise HTTPException(status_code=status, detail=str(e))
        return {"ok": True, **result}

    return router
