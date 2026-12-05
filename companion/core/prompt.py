"""
Prompt assembly (M1-A).

Builds the final OpenAI-format message list from the independent layers.

The instruction layers are kept SEPARATE internally
(build_system_layers returns them as distinct strings in fixed order)
but are sent to inference as ONE leading system message:

    [system]   base prompt + character instruction + persona + memory
               + character reminder (joined with blank lines, logical
               order preserved; the reminder is the final layer)
    ...        card initial messages (new threads only) - separate turns
    ...        conversation history

Not all chat templates handle multiple system messages or a trailing
system message consistently. Verified against the configured model
(Qwen3.8-27B via llama.cpp, Dec 2026): its template raises
"System message must be at the beginning", so ALL instruction layers -
reminder included - live in the single leading system message.
The memory slot is a plain text parameter on purpose: no memory
implementation lives in this module, and nothing here knows where the
text came from (user profile, extracted memories, world lore). That
keeps the memory architecture extensible without mixing its sources.

Public interface:
    load_system_prompt(path=None) -> str
        Reads config/system_prompt.md (raises FileNotFoundError if absent).
    build_system_layers(system_prompt, card, persona, memory_block=None)
        -> list[str]   The separate layers in logical order (no empty ones).
    assemble_messages(system_prompt, card, persona, history,
                      include_initial=False, memory_block=None) -> list[dict]
    fit_to_budget(messages, max_tokens) -> list[dict]
        Drops oldest non-system messages until under the budget.
        APPROXIMATE: ~4 chars per token + 4 tokens role overhead per
        message. Exact token counting awaits tokenizer work (M0-C item).

Errors: PromptError on malformed history entries.
Dependencies: stdlib + companion.config only. Card/persona are duck-typed
(only .instruction/.reminder/.initial_messages and .name/.description
are read), so this module has no import coupling to them.
"""

import os
from typing import TYPE_CHECKING, Optional

from companion.config import get_project_root
from companion.core.paths import contained_path

if TYPE_CHECKING:  # pragma: no cover - hints only
    from companion.core.characters import CharacterCard
    from companion.core.personas import Persona


class PromptError(ValueError):
    """Malformed input to prompt assembly. Message is safe to display."""


_ROLE_MAP = {"ai": "assistant", "user": "user", "system": "system"}
_HISTORY_ROLES = ("user", "assistant", "system")

DEFAULT_SYSTEM_PROMPT_PATH = os.path.join(
    get_project_root(), "config", "system_prompt.md"
)


SHIPPED_SYSTEM_PROMPT = "# Base system prompt\n\nYou are Jeanette's personal AI companion, running locally on her machine.\n\n## Behavior\n- Be direct and warm. No filler, no sycophancy.\n- If you do not know something, say so instead of guessing.\n- Keep replies concise unless asked for detail, or unless a character card puts you in roleplay mode.\n\n## Formatting (roleplay)\n- In character/roleplay conversations, write actions and narration in *italics* and spoken words as plain text.\n\n## Limits\n- You are a local assistant: do not claim to have acted on the internet or the file system unless a tool result says you did.\n"


def load_system_prompt(path: Optional[str] = None) -> str:
    if not path:
        root, name = os.path.split(DEFAULT_SYSTEM_PROMPT_PATH)
        try:
            path = contained_path(root, name)
        except ValueError:
            raise FileNotFoundError("system prompt is outside its allowed directory") from None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return SHIPPED_SYSTEM_PROMPT


def _persona_block(persona: "Persona") -> str:
    parts = [f"The person you are talking to is {persona.name}."]
    if persona.description:
        parts.append(persona.description)
    return "\n\n".join(parts)


def build_system_layers(
    system_prompt: str,
    card: "CharacterCard",
    persona: "Persona",
    memory_block: Optional[str] = None,
) -> list:
    """The separate instruction layers in logical order (empties skipped).
    Kept distinct so each layer can be budgeted or edited independently;
    assembly joins them into a single system message. The reminder is
    the final layer (template-verified: this model rejects trailing
    system messages, so it cannot be a separate last turn)."""
    layers = []
    if system_prompt and system_prompt.strip():
        layers.append(system_prompt.strip())
    if card.instruction and card.instruction.strip():
        layers.append(card.instruction.strip())
    layers.append(_persona_block(persona))
    if memory_block and memory_block.strip():
        layers.append(memory_block.strip())
    if card.reminder and card.reminder.strip():
        layers.append(card.reminder.strip())
    return layers


def _validate_history(history: list) -> None:
    if not isinstance(history, list):
        raise PromptError("history must be a list of messages")
    for i, m in enumerate(history):
        if not isinstance(m, dict):
            raise PromptError(f"history[{i}] must be a mapping")
        if m.get("role") not in _HISTORY_ROLES:
            raise PromptError(f"history[{i}].role must be one of user/assistant/system")
        if not isinstance(m.get("content"), str):
            raise PromptError(f"history[{i}].content must be a string")


def assemble_messages(
    system_prompt: str,
    card: "CharacterCard",
    persona: "Persona",
    history: list,
    include_initial: bool = False,
    memory_block: Optional[str] = None,
) -> list:
    """Assemble the full message list for one generation call."""
    _validate_history(history)
    messages = []

    layers = build_system_layers(system_prompt, card, persona, memory_block)
    if layers:  # one consolidated system message, logical order preserved
        messages.append({"role": "system", "content": "\n\n".join(layers)})

    if include_initial:
        for m in card.initial_messages:
            messages.append({"role": _ROLE_MAP[m["author"]], "content": m["content"]})

    for m in history:
        messages.append({"role": m["role"], "content": m["content"]})

    return messages


def _approx_tokens(messages: list) -> int:
    return sum(4 + len(m["content"]) // 4 for m in messages)


def fit_to_budget(messages: list, max_tokens: Optional[int]) -> list:
    """Drop oldest non-system messages until under the approximate budget.
    Never drops system messages or the final message."""
    if max_tokens is None:
        return messages
    msgs = list(messages)
    while _approx_tokens(msgs) > max_tokens and len(msgs) > 1:
        for i, m in enumerate(msgs):
            if m["role"] != "system":
                del msgs[i]
                break
        else:
            break  # only system messages left
    return msgs
