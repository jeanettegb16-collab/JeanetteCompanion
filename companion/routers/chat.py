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
corrupt thread -> 500; inference failure -> 502 (as in M0-B).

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
        return P.load_persona(persona_id or "default", personas_dir)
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
        try:
            persona = _resolve_persona(req.persona_id, personas_dir)
        except P.PersonaError as e:
            raise HTTPException(status_code=404, detail=str(e))

        turns = _new_turns(req.messages)

        if req.thread_id:
            try:
                thread = T.get_thread(req.thread_id, threads_dir)
            except T.ThreadError as e:
                if "not found" in str(e):
                    raise HTTPException(status_code=404, detail=str(e))
                raise HTTPException(status_code=500, detail=str(e))  # corrupt or bad id
            history = [{"role": m["role"], "content": m["content"]} for m in thread.messages]
            include_initial = False
        else:
            try:
                thread = T.create_thread(card, persona, model=req.model, threads_dir=threads_dir)
            except T.ThreadError as e:
                raise HTTPException(status_code=409, detail=str(e))
            history, include_initial = [], True

        thread_id = thread.meta["thread_id"]

        # persist the new turns BEFORE inference (crash safety)
        for turn in turns:
            try:
                T.append_message(thread_id, turn["role"], turn["content"],
                                 model=req.model, threads_dir=threads_dir)
            except T.ThreadError as e:
                raise HTTPException(status_code=500, detail=str(e))

        messages = PR.assemble_messages(
            PR.load_system_prompt(), card, persona, history + turns,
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
            raise HTTPException(status_code=502, detail=str(e))

        # persist the assistant reply (best effort on the standard shape)
        actual_model = req.model
        if isinstance(result, dict) and isinstance(result.get("model"), str):
            actual_model = result["model"]  # record the model that actually answered
        try:
            reply = result["choices"][0]["message"]["content"]
            if isinstance(reply, str) and reply.strip():
                T.append_message(thread_id, "assistant", reply,
                                 model=actual_model, threads_dir=threads_dir)
        except (KeyError, IndexError, TypeError, T.ThreadError):
            pass  # non-standard response shape: return it, thread keeps the user turns

        return {"thread_id": thread_id, "response": result}

    return router
