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
  GET/PUT /api/settings/inference        read/update the active provider
  POST /api/settings/inference/test    test the saved provider

Writes use the shared atomic settings helper. Card and persona settings
reuse the same validators as their loaders. Inference keys are write-only;
no settings response includes a credential.

The preview endpoint calls the same functions the chat router uses
(core.prompt.load_system_prompt and core.preparation.prepare),
so it reproduces the real inference assembly - not an approximation.

Dependencies: core.{settings,characters,personas,prompt} + routers.common.
Interface: create_settings_router(config, cards_dir=None, personas_dir=None,
                                  backups_dir=None, system_prompt_path=None)
"""

import os
from typing import Any, Literal, Optional

import yaml
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel

from companion.core import preparation
from companion.core import characters as C
from companion.core import personas as P
from companion.core import prompt as PR
from companion.core import settings as S
from companion.core.inference import InferenceError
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
    source: Optional[Literal["legacy"]] = None


_NO_PERSONA = P.Persona(id="(none)", name="the user", description="", raw={})


def _resolve_persona(persona_id: Optional[str], personas_dir):
    """Same rule as the chat router: explicit id must exist; omitted ->
    'default' if present, else a minimal anonymous persona."""
    try:
        return P.load_persona(persona_id or P.default_persona_id(personas_dir), personas_dir)
    except P.PersonaError:
        if persona_id is not None:
            raise
        return _NO_PERSONA


def _yaml_write_path(root: str, file_id: str) -> str:
    for ext in (".yaml", ".yml"):
        path = S.checked_file(root, file_id + ext, write=True)
        if os.path.isfile(path):
            return path
    raise S.SettingsError("settings file no longer exists")


def create_settings_router(config: dict, cards_dir=None, personas_dir=None,
                           backups_dir=None, system_prompt_path=None, inference=None) -> APIRouter:
    backups_dir, legacy_backups = S.backup_roots(config, backups_dir)
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(auth)])
    if inference is not None:
        @router.get("/settings/inference")
        def get_inference():
            return inference.get()

        @router.put("/settings/inference")
        def put_inference(body: Any = Body(...)):
            # Validate manually so an invalid request cannot echo a key in a 422.
            try:
                return inference.update(body)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from None
            except InferenceError as e:
                raise HTTPException(status_code=500, detail=str(e)) from None

        @router.post("/settings/inference/test")
        def test_inference():
            try:
                return inference.test_connection()
            except InferenceError as e:
                raise HTTPException(status_code=502, detail=str(e)) from None

    sp_path = system_prompt_path or config.get("paths", {}).get("system_prompt") or PR.DEFAULT_SYSTEM_PROMPT_PATH
    sp_dir, sp_name = os.path.split(sp_path)

    def load_prompt():
        try:
            return PR.load_system_prompt(S.checked_file(sp_dir, sp_name))
        except (S.SettingsError, FileNotFoundError):
            raise HTTPException(status_code=404, detail="system prompt file not found") from None
        except (OSError, UnicodeDecodeError):
            raise HTTPException(status_code=500, detail="could not read system prompt") from None

    # ------------------------------------------------------------- system prompt
    @router.get("/settings/system-prompt")
    def get_system_prompt():
        return {"content": load_prompt(), "default_content": PR.SHIPPED_SYSTEM_PROMPT,
                "is_set": os.path.isfile(sp_path)}

    @router.put("/settings/system-prompt")
    def put_system_prompt(body: SystemPromptIn):
        if body.content and not body.content.strip():
            raise HTTPException(400, "Whitespace-only prompts are not accepted. Clear the editor completely to omit the global layer.")
        backup = None
        try:
            S.validate_size(body.content, S.MAX_SYSTEM_PROMPT_BYTES, "system prompt")
            with S.SETTINGS_LOCK:
                path = S.checked_file(sp_dir, sp_name, write=True)
                if os.path.isfile(path):
                    backup = S.backup_file(path, backups_dir, kind="system")
                S.atomic_write_text(path, body.content)
        except S.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError:
            raise HTTPException(status_code=500, detail="settings write failed") from None
        return {"ok": True, "backup": backup}

    # ------------------------------------------------------------- characters
    @router.put("/characters/{card_id}")
    def put_character(card_id: str, body: CharacterEdit):
        try:
            with S.SETTINGS_LOCK:
                try:
                    current = C.load_card(card_id, cards_dir)
                except C.CardError as e:
                    raise HTTPException(status_code=404, detail=str(e)) from None
                path = _yaml_write_path(current.directory, current.id)
                merged = dict(current.raw)
                for field in ("name", "instruction", "tagline", "reminder"):
                    value = getattr(body, field)
                    if value is not None:
                        merged[field] = value
                C._validate(current.id, merged)
                text = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False,
                                      default_flow_style=False)
                S.validate_size(text, S.MAX_YAML_DOC_BYTES, "character card")
                backup = S.backup_file(path, backups_dir, kind="character")
                S.atomic_write_text(path, text)
        except (S.SettingsError, C.CardError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except OSError:
            raise HTTPException(status_code=500, detail="settings write failed") from None
        return {"ok": True, "backup": backup}

    # ------------------------------------------------------------- personas
    @router.put("/personas/{persona_id}")
    def put_persona(persona_id: str, body: PersonaEdit):
        try:
            with S.SETTINGS_LOCK:
                try:
                    current = P.load_persona(persona_id, personas_dir)
                except P.PersonaError as e:
                    raise HTTPException(status_code=404, detail=str(e)) from None
                path = _yaml_write_path(current.directory, current.id)
                merged = dict(current.raw)
                for field in ("name", "description"):
                    value = getattr(body, field)
                    if value is not None:
                        merged[field] = value
                P._validate(current.id, merged)
                text = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False,
                                      default_flow_style=False)
                S.validate_size(text, S.MAX_YAML_DOC_BYTES, "persona")
                backup = S.backup_file(path, backups_dir, kind="persona")
                S.atomic_write_text(path, text)
        except (S.SettingsError, P.PersonaError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except OSError:
            raise HTTPException(status_code=500, detail="settings write failed") from None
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
        system_prompt = load_prompt()
        snap = {'character': {'id': card.id, 'prompt': {**card.raw, 'name': card.name}}, 'persona': {'id': persona.id, 'prompt': {**persona.raw, 'name': persona.name}}, 'global': system_prompt, 'overrides': {},
                'context_limit': config.get('context', {}).get('max_tokens', 32768)}
        try:
            report = preparation.prepare(snap, [], [], None, {})
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {'layers': [layer['content'] for layer in report['layers']], 'assembled': report['payload']['messages']}

    # ------------------------------------------------------------- backups / restore
    @router.get("/settings/backups")
    def list_backups():
        try:
            with S.SETTINGS_LOCK:
                entries = S.list_backups(backups_dir)
                if legacy_backups:
                    entries.extend({**item, "source": "legacy"} for item in S.list_backups(legacy_backups))
                return {"backups": entries}
        except OSError:
            raise HTTPException(status_code=500, detail="could not list backups") from None

    @router.post("/settings/restore")
    def restore(body: RestoreIn):
        try:
            with S.SETTINGS_LOCK:
                if body.source and not legacy_backups:
                    raise S.BackupNotFound("backup not found")
                source = legacy_backups if body.source else backups_dir
                if (not body.source and legacy_backups and
                        not os.path.isfile(S.checked_file(backups_dir, body.backup))):
                    source = legacy_backups
                result = S.restore_backup(body.backup, backups_dir, system_prompt_path=sp_path,
                                          cards_dir=cards_dir, personas_dir=personas_dir, backup_source=source)
        except S.BackupNotFound as e:
            raise HTTPException(status_code=404, detail=str(e)) from None
        except S.SettingsError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except OSError:
            raise HTTPException(status_code=500, detail="settings restore failed") from None
        return {"ok": True, **result}

    return router
