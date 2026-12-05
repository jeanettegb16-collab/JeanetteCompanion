"""
Character card discovery, loading and validation (M1-A).

A character card is a single YAML file inside config/characters/.
The card ID is the file name without extension ("companion.yaml" -> "companion").

Cards define WHO a character is: instruction (identity/personality),
optional reminder, optional initial messages, plus presentation fields
(avatar, background image). Cards contain no user data and no
conversation history - those live in personas and threads.

Public interface:
    default_cards_dir() -> str
    discover_cards(directory=None) -> (list[CharacterCard], list[str])
        Loads every valid card in the directory. Invalid files are
        skipped and reported in the errors list ("filename: message"),
        so one bad card cannot hide the others.
    load_card(card_id, directory=None) -> CharacterCard
        Raises CardError if the card is missing or invalid.

CharacterCard fields:
    id, name (falls back to id when unset), instruction (str),
    tagline / reminder / avatar / background (str | None),
    temperature (float | None, 0..2),
    initial_messages: list of {"author": "ai"|"user"|"system", "content": str},
    directory: the folder the card was loaded from (for media paths),
    raw: the full parsed YAML dict - stored verbatim in thread snapshots.

Dependencies: stdlib + PyYAML + companion.config.get_project_root only.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

import yaml

from companion.config import get_project_root
from companion.core.artwork import validate_slots, CHARACTER_SLOTS
from companion.core.paths import contained_path, is_file_component


class CardError(ValueError):
    """A character card is missing or invalid. Message is safe to display."""


_VALID_AUTHORS = ("ai", "user", "system")


def default_cards_dir() -> str:
    return os.path.join(get_project_root(), "config", "characters")


@dataclass
class CharacterCard:
    id: str
    name: str
    instruction: str
    tagline: Optional[str] = None
    temperature: Optional[float] = None
    reminder: Optional[str] = None
    initial_messages: list = field(default_factory=list)
    avatar: Optional[str] = None
    background: Optional[str] = None
    directory: str = ""
    raw: dict = field(default_factory=dict)

    def media_path(self, kind: str) -> Optional[str]:
        """Absolute path of the card's 'avatar' or 'background' image,
        or None if unset, missing, or escaping the card's directory.

        Containment rules: relative paths only; resolved with realpath so
        symlinks are followed; the resolved path must stay inside the
        (also realpath-resolved) card directory.
        """
        rel = self.raw.get(kind) if kind not in ("avatar", "background") else getattr(self, kind)
        if not rel:
            return None
        try:
            path = contained_path(self.directory or default_cards_dir(), rel)
        except ValueError:
            return None
        return path if os.path.isfile(path) else None


def _validate(card_id: str, data) -> dict:
    if not isinstance(data, dict):
        raise CardError(f"card {card_id!r}: top level must be a mapping")

    if 'artwork' in data:
        try:
            validate_slots(data['artwork'], CHARACTER_SLOTS)
        except ValueError as e:
            raise CardError(str(e)) from None

    name = data.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise CardError(f"card {card_id!r}: 'name' must be a non-empty string or null")

    instruction = data.get("instruction")
    if not isinstance(instruction, str) or not instruction.strip():
        raise CardError(f"card {card_id!r}: 'instruction' is required (non-empty string)")

    tagline = data.get("tagline")
    if tagline is not None and (not isinstance(tagline, str) or not tagline.strip()):
        raise CardError(f"card {card_id!r}: 'tagline' must be a non-empty string or null")

    temperature = data.get("temperature")
    if temperature is not None:
        if (isinstance(temperature, bool)
                or not isinstance(temperature, (int, float))
                or not 0 <= float(temperature) <= 2):
            raise CardError(f"card {card_id!r}: 'temperature' must be a number between 0 and 2")

    reminder = data.get("reminder")
    if reminder is not None and (not isinstance(reminder, str) or not reminder.strip()):
        raise CardError(f"card {card_id!r}: 'reminder' must be a non-empty string or null")

    initial = data.get("initial_messages") or []
    if not isinstance(initial, list):
        raise CardError(f"card {card_id!r}: 'initial_messages' must be a list")
    messages = []
    for i, m in enumerate(initial):
        if not isinstance(m, dict) or m.get("author") not in _VALID_AUTHORS:
            raise CardError(
                f"card {card_id!r}: initial_messages[{i}].author must be one of ai/user/system")
        content = m.get("content")
        if not isinstance(content, str) or not content.strip():
            raise CardError(f"card {card_id!r}: initial_messages[{i}].content must be a non-empty string")
        messages.append({"author": m["author"], "content": content})

    for key in ("avatar", "background", "display", "card"):
        value = data.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise CardError(f"card {card_id!r}: {key!r} must be a string path or null")

    return {
        "name": name.strip() if isinstance(name, str) else card_id,
        "instruction": instruction,
        "tagline": tagline,
        "temperature": float(temperature) if temperature is not None else None,
        "reminder": reminder,
        "initial_messages": messages,
        "avatar": data.get("avatar"),
        "background": data.get("background"),
    }


def _read_card(path: str, card_id: str, directory: str) -> CharacterCard:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, UnicodeDecodeError) as e:
        raise CardError(f"card {card_id!r}: unreadable ({e.__class__.__name__})") from None
    except yaml.YAMLError as e:
        raise CardError(f"card {card_id!r}: invalid YAML ({e.__class__.__name__})") from None
    if data is None:  # empty or comment-only file
        data = {}
    fields = _validate(card_id, data)
    return CharacterCard(id=card_id, directory=directory, raw=data or {}, **fields)


def load_card(card_id: str, directory: Optional[str] = None) -> CharacterCard:
    directory = directory or default_cards_dir()
    if not is_file_component(card_id):
        raise CardError("invalid card id")
    for ext in (".yaml", ".yml"):
        try:
            path = contained_path(directory, card_id + ext)
        except ValueError:
            raise CardError("invalid card path") from None
        if os.path.isfile(path):
            return _read_card(path, card_id, directory)
    raise CardError(f"card {card_id!r} not found in {directory}")


def discover_cards(directory: Optional[str] = None):
    directory = directory or default_cards_dir()
    cards, errors = [], []
    if not os.path.isdir(directory):
        return cards, [f"{directory}: directory not found"]
    for name in sorted(os.listdir(directory)):
        lower = name.lower()
        if not (lower.endswith(".yaml") or lower.endswith(".yml")):
            continue
        card_id = os.path.splitext(name)[0]
        try:
            if not is_file_component(card_id):
                raise ValueError("invalid card id")
            path = contained_path(directory, name)
            if os.path.isfile(path):
                cards.append(_read_card(path, card_id, directory))
        except ValueError as e:
            errors.append(f"{name}: {e}")
    return cards, errors
