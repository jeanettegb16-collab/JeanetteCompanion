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

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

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
    history_budget = config.get("context", {}).get("conversation_history_budget")

    @router.post("/chat")
    def chat(req: ChatRequest):
        # ---- raw mode: exact M0-B passthrough -------------------------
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
        try:
            card = C.load_card(req.character_id, cards_dir)
        except C.CardError as e:
            raise HTTPException(status_code=404, detail=str(e))
        turns = _new_turns(req.messages)

        # One exclusive gate for the whole turn, keyed by the thread id in
        # use - the existing one, or a freshly allocated one so that a new
        # conversation is locked from the very first byte it writes.
        thread_id = req.thread_id or T.new_thread_id()
        try:
            with T.thread_mutating(thread_id, threads_dir, blocking=False):
                if req.thread_id:
                    thread = T.get_thread(thread_id, threads_dir)
                    pid = thread.meta['persona_id']
                    if card.id != thread.meta['character_id'] or req.persona_id not in (None, pid):
                        raise HTTPException(409, "Conversation identities do not match")
                    persona = _NO_PERSONA if pid == _NO_PERSONA.id else _resolve_persona(pid, personas_dir)
                    history = [{"role": m["role"], "content": m["content"]} for m in thread.messages]
                    include_initial = False
                else:
                    persona = _resolve_persona(req.persona_id, personas_dir)
                    thread = T.create_thread(card, persona, model=req.model,
                                             threads_dir=threads_dir,
                                             thread_id=thread_id)
                    history, include_initial = [], True

                # persist the new turns BEFORE inference (crash safety)
                saved_at = []
                for turn in turns:
                    saved = T.append_message(thread_id, turn["role"], turn["content"],
                                             model=req.model, threads_dir=threads_dir)
                    saved_at.append(saved.messages[-1]['ts'])

                messages = PR.assemble_messages(
                    PR.load_system_prompt(config.get("paths", {}).get("system_prompt")), card, persona, history + turns,
                    include_initial=include_initial,
                )
                messages = PR.fit_to_budget(messages, history_budget)
                # explicit request value wins; else card default; else 0.7
                temperature = req.temperature if req.temperature is not None \
                            else card.temperature if card.temperature is not None else 0.7

                try:
                    result = client.chat(
                        messages, model=req.model, max_tokens=req.max_tokens, temperature=temperature,
                    )
                except InferenceError as e:
                    raise HTTPException(status_code=502, detail=str(e)) from e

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
        except P.PersonaError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        except T.ThreadError as e:
            # one place maps every core failure to its status code
            raise HTTPException(status_code=thread_error_status(e), detail=str(e)) from e

        meta = saved.meta
        binding = {key: meta[key] for key in ("thread_id", "character_id", "persona_id", "model", "artwork") if key in meta}
        # Return the committed presentation binding, not the prompt-bearing YAML.
        for key in ("character_snapshot", "persona_snapshot"):
            binding[key] = {field: meta[key][field] for field in ("name", "display_name", "tagline", "artwork") if field in meta[key] and (field != "artwork" or isinstance(meta[key][field], dict))}
        return {"thread_id": thread_id, "response": result, "binding": binding, "saved_at": saved_at}

    return router
