"""Load the local global prompt, falling back only when the file is absent."""
import os
from typing import Optional

from companion.config import get_project_root
from companion.core.paths import contained_path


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
