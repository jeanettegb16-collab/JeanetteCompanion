"""
User persona discovery, loading and validation (M1-A).

A persona is a single YAML file inside config/personas/. The persona ID
is the file name without extension. A persona describes WHO THE USER IS
in the conversation - it is structurally independent of character cards
(no card fields are allowed to leak in: only 'name' and 'description').

Public interface:
    default_personas_dir() -> str
    discover_personas(directory=None) -> (list[Persona], list[str])
    load_persona(persona_id, directory=None) -> Persona
        Raises PersonaError if missing or invalid.

Persona fields: id, name (falls back to id), description (str, may be ""),
raw (full parsed dict - stored verbatim in thread snapshots).

Dependencies: stdlib + PyYAML + companion.config.get_project_root only.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

import yaml

from companion.config import get_project_root
from companion.core.artwork import validate_slots, PERSONA_SLOTS
from companion.core.paths import contained_path, is_file_component


class PersonaError(ValueError):
    """A persona is missing or invalid. Message is safe to display."""


def default_personas_dir() -> str:
    return os.path.join(get_project_root(), "config", "personas")


@dataclass
class Persona:
    id: str
    name: str
    description: str = ""
    directory: str = ""
    raw: dict = field(default_factory=dict)


def _validate(persona_id: str, data) -> dict:
    if not isinstance(data, dict):
        raise PersonaError(f"persona {persona_id!r}: top level must be a mapping")
    if 'artwork' in data:
        try:
            validate_slots(data['artwork'], PERSONA_SLOTS)
        except ValueError as e:
            raise PersonaError(str(e)) from None

    name = data.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise PersonaError(f"persona {persona_id!r}: 'name' must be a non-empty string or null")
    description = data.get("description")
    if description is not None and (not isinstance(description, str)):
        raise PersonaError(f"persona {persona_id!r}: 'description' must be a string or null")
    return {
        "name": name.strip() if isinstance(name, str) else persona_id,
        "description": (description or "").strip(),
    }


def _read_persona(path: str, persona_id: str, directory: str) -> Persona:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, UnicodeDecodeError) as e:
        raise PersonaError(f"persona {persona_id!r}: unreadable ({e.__class__.__name__})") from None
    except yaml.YAMLError as e:
        raise PersonaError(f"persona {persona_id!r}: invalid YAML ({e.__class__.__name__})") from None
    if data is None:  # empty or comment-only file
        data = {}
    fields = _validate(persona_id, data)
    return Persona(id=persona_id, directory=directory, raw=data or {}, **fields)


def load_persona(persona_id: str, directory: Optional[str] = None) -> Persona:
    directory = directory or default_personas_dir()
    if not is_file_component(persona_id):
        raise PersonaError("invalid persona id")
    for ext in (".yaml", ".yml"):
        try:
            path = contained_path(directory, persona_id + ext)
        except ValueError:
            raise PersonaError("invalid persona path") from None
        if os.path.isfile(path):
            return _read_persona(path, persona_id, directory)
    raise PersonaError(f"persona {persona_id!r} not found in {directory}")


def discover_personas(directory: Optional[str] = None):
    directory = directory or default_personas_dir()
    personas, errors = [], []
    if not os.path.isdir(directory):
        return personas, [f"{directory}: directory not found"]
    for name in sorted(os.listdir(directory)):
        lower = name.lower()
        if not (lower.endswith(".yaml") or lower.endswith(".yml")):
            continue
        persona_id = os.path.splitext(name)[0]
        try:
            if not is_file_component(persona_id):
                raise ValueError("invalid persona id")
            path = contained_path(directory, name)
            if os.path.isfile(path):
                personas.append(_read_persona(path, persona_id, directory))
        except ValueError as e:
            errors.append(f"{name}: {e}")
    return personas, errors


def default_persona_id(directory=None):
    directory = directory or default_personas_dir()
    try:
        path = contained_path(directory, '.default-persona')
        with open(path, encoding='utf-8') as stream:
            identity = stream.read(256)
        if is_file_component(identity) and any(os.path.isfile(contained_path(directory, identity + ext))
                                              for ext in ('.yaml', '.yml')):
            return identity
    except (OSError, ValueError):
        pass
    return 'default'
