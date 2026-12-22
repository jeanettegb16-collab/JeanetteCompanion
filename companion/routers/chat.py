"""
Chat API router (M1-B). Owns POST /api/chat in BOTH modes.

Raw mode (backward compatible, M0-B behavior - byte-identical contract):
  request has NO character_id -> req.messages is passed straight to the
  inference client and its response is returned untouched. The old UI
  works unmodified.

Character mode:
  request carries character_id (+ optional persona_id, thread_id).
    - new thread   : card+persona snapshotted at creation, include_initial=True
    - existing     : history loaded from the thread, include_initial=False
  req.messages in this mode are NEW turns (normally one user message);
  they are validated, appended to the thread BEFORE inference (a crashed
  generation never loses the user's words) and the assistant reply is
  appended after a successful call.

  Response shape: {"thread_id": ..., "response": <inference result>}

Errors: unknown card/persona/thread -> 404; bad new turns -> 400;
corrupt or unwritable thread -> 500; inference failure -> 502 (as in
M0-B); overlapping turn or id already taken -> 409 (nothing was mutated).
Thread failures are mapped ONCE, at the end of the branch, through
routers.threads.thread_error_status.

Concurrency: the WHOLE turn - history read, thread creation with a
pre-allocated id, user turns, inference and the assistant save - runs
under one exclusive, non-blocking per-thread lock (core.threads.
thread_mutating). A second turn or a manual append hitting the same
thread gets 409 instead of interleaving.

Dependencies: core.{characters,personas,prompt,threads} + routers.common.
Interface: create_chat_router(config, client, cards_dir=None,
                              personas_dir=None, threads_dir=None) -> APIRouter.
`client` is duck-typed (needs .chat); tests inject a fake.
"""

import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from companion.core import settings as S
from companion.core import preparation
from companion.core import bindings as B
from companion.core import characters as C
from companion.core import personas as P
from companion.core import prompt as PR
from companion.core import threads as T
from companion.core.inference import InferenceError
from companion.routers.common import make_auth_dependency
from companion.routers.threads import thread_error_status


class ChatRequest(BaseModel):
    # M0-B fields (unchanged) ...
    messages: list
    model: Optional[str] = None
    max_tokens: int = 512
    temperature: Optional[float] = None  # M1-C: explicit value overrides the
                                  # card; absent -> card default, else 0.7
    # ... M1-B additions (all optional -> old clients unaffected)
    generation: Optional[dict] = None
    inspected: Optional[str] = None
    character_id: Optional[str] = None
    persona_id: Optional[str] = None      # defaults to "default"
    thread_id: Optional[str] = None


_NO_PERSONA = P.Persona(id="(none)", name="the user", description="", raw={})


def _resolve_persona(persona_id: Optional[str], personas_dir):
    """persona_id explicit -> must exist (404 if not). Unset -> 'default' if
    present, else a minimal anonymous persona (character mode still works
    in directories that have no default.yaml)."""
    try:
        return P.load_persona(persona_id or P.default_persona_id(personas_dir), personas_dir)
    except P.PersonaError:
        if persona_id is not None:
            raise
        return _NO_PERSONA


def _new_turns(messages: list) -> list:
    """Validate req.messages in character mode: plain role/content turns."""
    if not isinstance(messages, list) or not messages:
        raise HTTPException(status_code=400, detail="messages must be a non-empty list")
    turns = []
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") \
                or not isinstance(m.get("content"), str) or not m["content"].strip():
            raise HTTPException(
                status_code=400,
                detail=f"messages[{i}] must be {{role: user|assistant, content: non-empty string}}")
        turns.append({"role": m["role"], "content": m["content"]})
    return turns


def create_chat_router(config: dict, client, cards_dir=None,
                       personas_dir=None, threads_dir=None) -> APIRouter:
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["chat"], dependencies=[Depends(auth)])
    context_limit = config.get("context", {}).get("max_tokens", 32768)

    directory = threads_dir or T.default_threads_dir()

    def global_config():
        root, name = os.path.split(config.get('paths', {}).get('system_prompt') or PR.DEFAULT_SYSTEM_PROMPT_PATH)
        try:
            with S.SETTINGS_LOCK:
                path = S.checked_file(root,name)
                return PR.load_system_prompt(path), 'local' if os.path.isfile(path) else 'shipped'
        except (OSError, S.SettingsError, UnicodeError):
            raise HTTPException(500, 'Global system prompt could not be read') from None

    def snapshot(card, persona):
        text, source = global_config()
        return dict(B.capture(card, persona, text, directory), global_source=source, context_limit=context_limit)

    @router.post('/threads/{tid}/binding')
    def update_binding(tid: str, body: dict):
        # Review and apply recompute the candidate. Neither changing the library nor
        # racing a second editor can commit a different snapshot than was reviewed.
        try:
            with T.thread_mutating(tid, directory, blocking=False) as path:
                thread = T.get_thread(tid, directory)
                meta = thread.meta
                ref = meta.get('active_binding')
                old = meta.get('binding_revisions', {}).get(ref)
                part = body.get('part')
                if any(k in body and not isinstance(body[k], str) for k in ('part','id','character_id','persona_id')):
                    raise HTTPException(400, 'Binding fields must be text')
                if not old:
                    if part != 'initialize':
                        raise HTTPException(409, 'Legacy configuration is unknown; initialize explicitly')
                    cid = body.get('character_id') or meta['character_id']
                    pid = body.get('persona_id') or meta['persona_id']
                    proposal = snapshot(C.load_card(cid, cards_dir), _NO_PERSONA if pid == '(none)' else _resolve_persona(pid, personas_dir))
                    proposal.update(context_limit=context_limit, model=client.delivery()[1] if hasattr(client,'delivery') else None)
                else:
                    proposal = dict(old)
                    if part == 'global':
                        proposal[part], proposal['global_source'] = global_config()
                    elif part == 'overrides':
                        proposal[part] = preparation.validate(body.get('values'))
                        preparation.validate_opening(proposal, proposal[part], has_history=bool(thread.messages))
                    elif part in ('character', 'persona'):
                        ident = body.get('id') or old[part]['id']
                        record = C.load_card(ident, cards_dir) if part == 'character' else _NO_PERSONA if ident == '(none)' else _resolve_persona(ident, personas_dir)
                        proposal[part] = B.identity(part, record, directory)
                    else:
                        raise HTTPException(400, 'Unknown binding operation')
                target = B.revision(proposal)
                if 'confirm' in body:
                    if body.get('expected') != ref or body['confirm'] != target:
                        raise HTTPException(409, 'Binding or source changed; preview again')
                    B.install(meta, proposal)
                    meta['binding_status'] = 'initialized' if not old else 'refreshed'
                    T._write_atomic(path, [meta, *thread.messages])
                return {'expected': ref, 'candidate': target, 'before': old.get(part) if old else None, 'after': proposal.get(part, proposal), 'changed': target != ref}
        except (C.CardError, P.PersonaError) as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except T.ThreadError as e:
            raise HTTPException(thread_error_status(e), str(e)) from None

    @router.post("/chat")
    def chat(req: ChatRequest):
        return process(req, False)

    @router.post("/chat/inspect")
    def inspect(req: ChatRequest):
        if not req.character_id: raise HTTPException(400, "Select a character to inspect")
        return process(req, True)

    def process(req, preview):
        # Raw mode is explicitly unbound in the app UI; it is not an identity thread.
        if not req.character_id:
            try:
                return client.chat(
                    req.messages,
                    model=req.model,
                    max_tokens=req.max_tokens,
                    temperature=req.temperature if req.temperature is not None else 0.7,
                )
            except InferenceError as e:
                raise HTTPException(status_code=502, detail=str(e))

        # ---- character mode -------------------------------------------
        turns = [] if preview and req.messages in ([], [{'role':'user','content':''}]) else _new_turns(req.messages)

        # One exclusive gate for the whole turn, keyed by the thread id in
        # use - the existing one, or a freshly allocated one so that a new
        # conversation is locked from the very first byte it writes.
        thread_id = req.thread_id or T.new_thread_id()
        saved_at = []

        def recovery_headers():
            return {'X-Companion-Saved-Thread': thread_id} if saved_at else None

        try:
            with T.thread_mutating(thread_id, threads_dir, blocking=False):
                if req.thread_id:
                    thread = T.get_thread(thread_id, threads_dir)
                    ref = thread.meta.get('active_binding')
                    if not ref:
                        raise HTTPException(409, 'Legacy thread: preview and initialize its missing prompt binding first')
                    snap = thread.meta['binding_revisions'][ref]
                    if req.character_id != snap['character']['id'] or req.persona_id not in (None, snap['persona']['id']):
                        raise HTTPException(409, 'Conversation identities do not match')
                    history = [{"role": m["role"], "content": m["content"]} for m in thread.messages]
                else:
                    card = C.load_card(req.character_id, cards_dir)
                    persona = _resolve_persona(req.persona_id, personas_dir)
                    snap = snapshot(card, persona)
                    history = []

                generation = dict(req.generation or {})
                for key in ('temperature', 'max_tokens'):
                    if key in req.model_fields_set and getattr(req, key) is not None:
                        generation[key] = getattr(req, key)
                transport, default_model = client.delivery() if hasattr(client, 'delivery') else (client, None)
                if not req.thread_id:
                    snap['model'] = req.model or default_model
                report = preparation.prepare(snap, history, turns, req.model or snap.get('model'), generation)
                if preview:
                    return report
                if req.inspected and req.inspected != report['payload_revision']:
                    raise HTTPException(409, 'Prepared request changed; inspect again')
                if not req.thread_id:
                    thread = T.create_thread(card, persona, model=req.model, threads_dir=threads_dir, thread_id=thread_id, snapshot=snap)

                # persist the new turns BEFORE inference (crash safety)
                for turn in turns:
                    saved = T.append_message(thread_id, turn["role"], turn["content"],
                                             model=req.model, threads_dir=threads_dir)
                    saved_at.append(saved.messages[-1]['ts'])

                try:
                    if hasattr(transport, 'send_payload'):
                        result = transport.send_payload(report['payload'])
                    else:
                        result = transport.chat(**report['payload'])
                except InferenceError as e:
                    raise HTTPException(status_code=502, detail=str(e), headers=recovery_headers()) from e

                # Persist the assistant reply. A non-standard shape has
                # nothing to save; a FAILED save is an error, never a
                # silent success (the user turns are already on disk).
                actual_model = req.model
                if isinstance(result, dict) and isinstance(result.get("model"), str):
                    actual_model = result["model"]  # the model that actually answered
                reply = None
                if isinstance(result, dict):
                    try:
                        candidate = result["choices"][0]["message"]["content"]
                        if isinstance(candidate, str) and candidate.strip():
                            reply = candidate
                    except (KeyError, IndexError, TypeError):
                        reply = None
                if reply is not None:
                    saved = T.append_message(thread_id, "assistant", reply,
                                             model=actual_model, threads_dir=threads_dir)
                    saved_at.append(saved.messages[-1]['ts'])
        except (P.PersonaError, C.CardError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except T.ThreadError as e:
            # one place maps every core failure to its status code
            raise HTTPException(status_code=thread_error_status(e), detail=str(e), headers=recovery_headers()) from e

        meta = saved.meta
        binding = {**B.presentation(snap), 'thread_id': thread_id, 'model': meta.get('model'), 'active_binding': meta['active_binding'], 'overrides':snap['overrides'], 'binding_status':meta.get('binding_status','captured')}
        return {"thread_id": thread_id, "response": result, "binding": binding, "saved_at": saved_at}

    return router
