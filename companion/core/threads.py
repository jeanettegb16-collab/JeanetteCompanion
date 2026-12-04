"""
Persistent conversation storage (M1-A). JSONL, one file per thread.

Layout: data/threads/<thread_id>.jsonl
    line 1 : {"type": "meta", ...} - full metadata plus COMPLETE snapshots
             of the character card and persona used at creation time, so
             a thread stays reproducible after its source configs are
             edited or deleted.
    rest   : {"type": "msg", "role": "user"|"assistant", "content": ..., "ts": ...}

Safety rules:
    - Every write rewrites the whole file to a temporary file in the same
      directory and atomically replaces it (tmp + os.replace). A thread
      file is therefore either the old complete version or the new
      complete version - never a partial write. No database involved.
    - Files are fully validated BEFORE any write. Corrupt or unreadable
      files raise CorruptThreadError and are left byte-for-byte untouched;
      they are never silently overwritten (replacement only happens after
      a successful load+validate of that same file).

Public interface:
    default_threads_dir() -> str
    create_thread(character, persona, model=None, threads_dir=None) -> Thread
    get_thread(thread_id, threads_dir=None) -> Thread
    append_message(thread_id, role, content, model=None, threads_dir=None) -> Thread
    list_threads(threads_dir=None) -> list[dict]
        Metadata only (snapshots excluded). Corrupt threads appear with
        ok=False and an error string instead of being hidden.

Thread: dataclass with .meta (dict) and .messages (list of validated
message line dicts, each containing role/content/ts).

Metadata keys: thread_id, version, created_at, updated_at, character_id,
persona_id, model, message_count, character_snapshot, persona_snapshot.

Dependencies: stdlib only. Directories are injected so tests can use
temporary folders and M1-B passes the real configured paths.
"""

import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from companion.config import get_project_root
from companion.core.paths import contained_path, is_file_component

META_VERSION = 1
_MSG_ROLES = ("user", "assistant")
_META_REQUIRED = (
    "thread_id", "created_at", "updated_at",
    "character_id", "persona_id", "message_count",
    "character_snapshot", "persona_snapshot",
)
_THREAD_ID_RE = re.compile(r"[A-Za-z0-9._-]+")


class ThreadError(Exception):
    """Thread operation failed. Message is safe to display."""


class CorruptThreadError(ThreadError):
    """The thread file exists but failed validation. It was not modified."""


@dataclass
class Thread:
    meta: dict
    messages: list


def default_threads_dir() -> str:
    return os.path.join(get_project_root(), "data", "threads")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _thread_path(threads_dir: str, thread_id: str) -> str:
    if not _THREAD_ID_RE.fullmatch(thread_id) or not is_file_component(thread_id):
        raise ThreadError(f"invalid thread id {thread_id!r}")
    name = thread_id + ".jsonl"
    try:
        contained_path(threads_dir, name)
    except ValueError:
        raise ThreadError("invalid thread path") from None
    return os.path.join(threads_dir, name)


def _write_atomic(path: str, lines: list) -> None:
    tmp = path + ".tmp"
    try:
        contained_path(os.path.dirname(path), os.path.basename(tmp))
        if os.path.islink(tmp):
            raise ValueError("thread temporary file is a link")
    except ValueError:
        raise ThreadError("invalid thread temporary path") from None
    payload = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _parse_meta(thread_id: str, obj) -> dict:
    if not isinstance(obj, dict) or obj.get("type") != "meta":
        raise CorruptThreadError(f"thread {thread_id!r}: first line must be the meta record")
    if obj.get("version") != META_VERSION:
        raise CorruptThreadError(
            f"thread {thread_id!r}: unsupported meta version {obj.get('version')!r}")
    for key in _META_REQUIRED:
        if key not in obj:
            raise CorruptThreadError(f"thread {thread_id!r}: meta missing {key!r}")
    if obj["thread_id"] != thread_id:
        raise CorruptThreadError(f"thread {thread_id!r}: meta thread_id mismatch")
    if not isinstance(obj["message_count"], int) or obj["message_count"] < 0:
        raise CorruptThreadError(f"thread {thread_id!r}: bad message_count")
    for key in ("character_snapshot", "persona_snapshot"):
        if not isinstance(obj[key], dict):
            raise CorruptThreadError(f"thread {thread_id!r}: {key} must be a mapping")
    return obj


def _parse_msg(thread_id: str, line_no: int, obj) -> dict:
    if not isinstance(obj, dict) or obj.get("type") != "msg":
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} is not a msg record")
    if obj.get("role") not in _MSG_ROLES:
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has bad role")
    if not isinstance(obj.get("content"), str):
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has bad content")
    if not isinstance(obj.get("ts"), str):
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} is missing ts")
    return obj


def get_thread(thread_id: str, threads_dir: Optional[str] = None) -> Thread:
    threads_dir = threads_dir or default_threads_dir()
    path = _thread_path(threads_dir, thread_id)
    if not os.path.isfile(path):
        raise ThreadError(f"thread {thread_id!r} not found")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise CorruptThreadError(
            f"thread {thread_id!r}: unreadable ({e.__class__.__name__})") from None

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise CorruptThreadError(f"thread {thread_id!r}: file is empty")

    try:
        meta = _parse_meta(thread_id, json.loads(lines[0]))
        messages = [_parse_msg(thread_id, i, json.loads(ln)) for i, ln in enumerate(lines[1:], start=2)]
    except json.JSONDecodeError as e:
        raise CorruptThreadError(f"thread {thread_id!r}: invalid JSON ({e})") from None

    if meta["message_count"] != len(messages):
        raise CorruptThreadError(
            f"thread {thread_id!r}: message_count mismatch "
            f"(meta says {meta['message_count']}, file has {len(messages)})")
    return Thread(meta=meta, messages=messages)


def create_thread(character, persona, model: Optional[str] = None,
                  threads_dir: Optional[str] = None,
                  thread_id: Optional[str] = None) -> Thread:
    """Create a new thread, snapshotting the FULL card and persona configs.

    An explicit thread_id may be supplied (validated like any id). A
    thread id whose file already exists is rejected - existing
    conversations are never silently overwritten.
    """
    threads_dir = threads_dir or default_threads_dir()
    os.makedirs(threads_dir, exist_ok=True)
    if thread_id is None:
        thread_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6]
    path = _thread_path(threads_dir, thread_id)  # validates the id
    if os.path.exists(path):
        raise ThreadError(f"thread {thread_id!r} already exists")
    now = _now()
    meta = {
        "type": "meta",
        "version": META_VERSION,
        "thread_id": thread_id,
        "created_at": now,
        "updated_at": now,
        "character_id": character.id,
        "persona_id": persona.id,
        "model": model,
        "message_count": 0,
        "character_snapshot": character.raw,
        "persona_snapshot": persona.raw,
    }
    _write_atomic(path, [meta])
    return Thread(meta=meta, messages=[])


def append_message(thread_id: str, role: str, content: str,
                   model: Optional[str] = None,
                   threads_dir: Optional[str] = None) -> Thread:
    """Validate the existing file, then atomically write it back + new message."""
    if role not in _MSG_ROLES:
        raise ThreadError(f"role must be one of {('/'.join(_MSG_ROLES))!r}")
    if not isinstance(content, str) or not content.strip():
        raise ThreadError("content must be a non-empty string")

    threads_dir = threads_dir or default_threads_dir()
    thread = get_thread(thread_id, threads_dir)  # raises CorruptThreadError before any write

    msg = {"type": "msg", "role": role, "content": content, "ts": _now()}
    meta = dict(thread.meta)
    meta["updated_at"] = msg["ts"]
    meta["message_count"] = len(thread.messages) + 1
    if model:
        meta["model"] = model

    path = _thread_path(threads_dir, thread_id)
    _write_atomic(path, [meta] + thread.messages + [msg])
    return Thread(meta=meta, messages=thread.messages + [msg])


def list_threads(threads_dir: Optional[str] = None) -> list:
    threads_dir = threads_dir or default_threads_dir()
    out = []
    if not os.path.isdir(threads_dir):
        return out
    for name in sorted(os.listdir(threads_dir)):
        if not name.endswith(".jsonl"):
            continue
        thread_id = name[: -len(".jsonl")]
        try:
            thread = get_thread(thread_id, threads_dir)
            entry = {k: v for k, v in thread.meta.items()
                     if k not in ("character_snapshot", "persona_snapshot")}
            entry["ok"] = True
        except ThreadError as e:
            entry = {"thread_id": thread_id, "ok": False, "error": str(e)}
        out.append(entry)
    return out
