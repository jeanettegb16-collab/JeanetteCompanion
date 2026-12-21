"""
Persistent JSONL conversations. Version-1 records may contain legacy identity headers,
thread-owned prompt revisions and optional message binding references.

Layout: data/threads/<thread_id>.jsonl
    line 1 : {"type": "meta", ...} - full metadata plus COMPLETE snapshots
             of the character card and persona used at creation time, so
             a thread stays reproducible after its source configs are
             edited or deleted.
    rest   : {"type": "msg", "role": "user"|"assistant", "content": ..., "ts": ...}

Safety rules:
    - Every write flushes and fsyncs a new temporary file in the same
      directory before atomically replacing the committed JSONL. If a
      process stops before replacement, only the previous JSONL is read;
      abandoned temporary files are never promoted or removed by the app.
    - Mutations are serialized by a process-wide registry of reentrant
      per-thread gates (thread_mutating): one threading.RLock per canonical
      thread path, reference-counted so the entry outlives every entrant
      (holder AND waiters). The key normalizes realpath spellings so aliases,
      separators, case and Windows drive prefixes reach the SAME gate.
      It covers both the create check+write and the append read-modify-write.
      A whole chat turn - history read, user turns, inference and assistant
      save - holds that same gate, so overlapping turns get ThreadBusyError
      instead of interleaved writes. Single process only; no cross-process
      locking.
    - Reads never wait for a generation: they take a separate, short I/O
      lock that covers only reading the file and replacing it. That keeps
      GETs available mid-turn and stops Windows from failing an
      os.replace over an open read handle.
    - Files are fully validated BEFORE any write. Corrupt or unreadable
      files raise CorruptThreadError and are left byte-for-byte untouched;
      they are never silently overwritten (replacement only happens after
      a successful load+validate of that same file).

Public interface:
    default_threads_dir() -> str
    new_thread_id() -> str
    thread_mutating(thread_id, threads_dir=None, blocking=True)
    create_thread(character, persona, model=None, threads_dir=None) -> Thread
    get_thread(thread_id, threads_dir=None) -> Thread
    append_message(thread_id, role, content, model=None, threads_dir=None) -> Thread
    list_threads(threads_dir=None) -> list[dict]
        Metadata only (snapshots excluded). Corrupt threads appear with
        ok=False and an error string instead of being hidden.

Typed errors:
    ThreadError          - base class, message is safe to display
    ThreadNotFound       - no such thread (404)
    ThreadAlreadyExists  - create with an id already on disk (409)
    ThreadWriteError     - the file or its directory could not be written (500)
    CorruptThreadError   - the file exists but failed validation (500)
    ThreadBusyError      - another operation owns the thread right now (409)

Thread: dataclass with .meta (dict) and .messages (list of validated
message line dicts, each containing role/content/ts).

Metadata keys: thread_id, version, created_at, updated_at, character_id,
persona_id, model, message_count, character_snapshot, persona_snapshot.

Dependencies: stdlib only. Directories are injected so tests can use
temporary folders and M1-B passes the real configured paths.
"""

import contextlib
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from companion.core import bindings as B
from companion.config import get_project_root
from companion.core.paths import contained_path, is_file_component, resolved_path_key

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


class ThreadNotFound(ThreadError):
    """No thread file with that id. Nothing was read or written."""


class ThreadAlreadyExists(ThreadError):
    """A thread with that id is already on disk. It was not overwritten."""


class ThreadWriteError(ThreadError):
    """The thread file or its directory could not be written.

    Previous bytes are always left intact and no temp is promoted.
    """


class CorruptThreadError(ThreadError):
    """The thread file exists but failed validation. It was not modified."""


class ThreadBusyError(ThreadError):
    """The thread is being mutated by another operation right now.

    Nothing was read for write purposes and nothing was written.
    """


@dataclass
class Thread:
    meta: dict
    messages: list


def default_threads_dir() -> str:
    return os.path.join(get_project_root(), "data", "threads")


# --- locking ---------------------------------------------------------------
# Short I/O lock: held only while reading a thread file or replacing it with
# a finished temp. Deliberately NOT the mutation gate, so a slow generation
# never blocks a GET.
_IO_LOCK = threading.RLock()

# Process-wide registry of mutation gates: canonical thread path -> entry.
# Each entry holds one reentrant lock plus a reference count of everyone
# inside it (holder AND waiters), so a whole turn can call create/append
# reentrantly without deadlocking itself, and the entry cannot disappear
# while somebody is still waiting for it. The key is canonical
# (normcase+realpath) so that aliases, separators, case and root spellings
# of the same file reach the SAME gate.
#
# "Count me in" happens in the SAME critical section as "hand me the lock",
# so a non-blocking entrant is never lost and always unwinds its own claim.
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict = {}


def _lock_key(path: str) -> str:
    """Canonical identity of a thread file: two spellings of the same file
    must resolve to the same gate."""
    return resolved_path_key(os.path.realpath(path))


def _lock_entry(key: str) -> dict:
    """Registry entry for one canonical path (caller holds the guard)."""
    entry = _LOCKS.get(key)
    if entry is None:
        entry = _LOCKS[key] = {"lock": threading.RLock(), "refs": 0}
    return entry


def _release_claim(key: str, entry: dict) -> None:
    """Drop one claim; the entry dies with the last one (guard held)."""
    entry["refs"] -= 1
    if entry["refs"] <= 0 and _LOCKS.get(key) is entry:
        del _LOCKS[key]


def new_thread_id() -> str:
    """Timestamp + random suffix. A collision is rejected, never overwritten."""
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6]


@contextlib.contextmanager
def thread_mutating(thread_id: str, threads_dir: Optional[str] = None,
                    blocking: bool = True):
    """Exclusive gate for every mutation of a single thread.

    blocking=False raises ThreadBusyError instead of waiting; that is what
    the API layer uses to answer 409 on overlapping turns or appends. The
    checked path is yielded so callers write through it instead of
    rebuilding it.
    """
    path = _thread_path(threads_dir or default_threads_dir(), thread_id)
    key = _lock_key(path)
    with _LOCKS_GUARD:
        entry = _lock_entry(key)
        entry["refs"] += 1  # every entrant counts, even one that is refused
        lock = entry["lock"]
    try:
        if not lock.acquire(blocking=blocking):
            raise ThreadBusyError(f"thread {thread_id!r} is busy")
        try:
            yield path
        finally:
            lock.release()
    finally:
        with _LOCKS_GUARD:
            _release_claim(key, entry)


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
    full = os.path.join(threads_dir, name)
    if os.path.islink(full):
        raise ThreadError("invalid thread path")  # never follow a linked thread file
    return full


def _write_atomic(path: str, lines: list) -> None:
    """Write a NEW complete file and atomically replace the old one.

    The temp name is unique and created exclusively in the same directory,
    so a pre-existing (or symlinked) <thread>.jsonl.tmp is never reused,
    promoted or deleted. On any failure only our own temp is removed and a
    typed ThreadError is raised - the previous bytes always survive.
    """
    directory = os.path.dirname(path) or "."
    base = os.path.basename(path)
    try:
        contained_path(directory, base)
    except ValueError:
        raise ThreadError("invalid thread path") from None
    try:
        text = "\n".join(json.dumps(line, ensure_ascii=False, allow_nan=False) for line in lines)
        payload = (text + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ThreadWriteError("thread record could not be serialized") from None
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=base + ".",
                                         suffix=".tmp", delete=False) as f:
            tmp = f.name
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        for delay in (0.01, 0.025, 0.05, 0):
            try:
                with _IO_LOCK:
                    os.replace(tmp, path)
                tmp = None  # promoted: from here on the old file is gone for good
                break
            except OSError as exc:
                # Windows can briefly deny replacement while another program
                # holds a file handle. Don't hold the read lock during a retry.
                if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32) or not delay:
                    raise
                time.sleep(delay)
    except OSError:
        raise ThreadWriteError("thread file could not be written") from None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)  # only ever our own temp
            except OSError:
                pass


def _unique_object(pairs) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _finite_number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def _parse_record(thread_id: str, line_no: int, line: str):
    try:
        obj = json.loads(line, object_pairs_hook=_unique_object,
                         parse_constant=_finite_number, parse_float=_finite_number)
        # Escapes can decode to lone surrogates even when the file is UTF-8.
        # Reject those records before they can fail on an API response or rewrite.
        if "\\u" in line:
            json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return obj
    except (ValueError, RecursionError):
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has invalid JSON") from None


def _parse_meta(thread_id: str, obj) -> dict:
    if not isinstance(obj, dict) or obj.get("type") != "meta":
        raise CorruptThreadError(f"thread {thread_id!r}: first line must be the meta record")
    if type(obj.get("version")) is not int or obj["version"] != META_VERSION:
        raise CorruptThreadError(f"thread {thread_id!r}: unsupported meta version")
    for key in _META_REQUIRED:
        if key not in obj:
            raise CorruptThreadError(f"thread {thread_id!r}: meta missing {key!r}")
    if obj["thread_id"] != thread_id:
        raise CorruptThreadError(f"thread {thread_id!r}: meta thread_id mismatch")
    if type(obj["message_count"]) is not int or obj["message_count"] < 0:
        raise CorruptThreadError(f"thread {thread_id!r}: bad message_count")
    for key in ("created_at", "updated_at", "character_id", "persona_id"):
        if not isinstance(obj[key], str) or not obj[key].strip():
            raise CorruptThreadError(f"thread {thread_id!r}: bad {key}")
    if obj.get("model") is not None and not isinstance(obj["model"], str):
        raise CorruptThreadError(f"thread {thread_id!r}: bad model")
    for key in ("character_snapshot", "persona_snapshot"):
        if not isinstance(obj[key], dict):
            raise CorruptThreadError(f"thread {thread_id!r}: {key} must be a mapping")
    return obj


def _parse_msg(thread_id: str, line_no: int, obj) -> dict:
    if not isinstance(obj, dict) or obj.get("type") != "msg":
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} is not a msg record")
    if obj.get("role") not in _MSG_ROLES:
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has bad role")
    if not isinstance(obj.get("content"), str) or not obj["content"].strip():
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has bad content")
    if not isinstance(obj.get("ts"), str) or not obj["ts"].strip():
        raise CorruptThreadError(f"thread {thread_id!r}: line {line_no} has bad ts")
    return obj


def get_thread(thread_id: str, threads_dir: Optional[str] = None) -> Thread:
    threads_dir = threads_dir or default_threads_dir()
    path = _thread_path(threads_dir, thread_id)
    with _IO_LOCK:  # short: only the read, never a generation
        if not os.path.isfile(path):
            raise ThreadNotFound(f"thread {thread_id!r} not found")
        try:
            with open(path, "r", encoding="utf-8", newline="\n") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise CorruptThreadError(
                f"thread {thread_id!r}: unreadable ({e.__class__.__name__})") from None

    # Split on the REAL newline only. str.splitlines() also breaks on
    # U+2028/U+0085/U+000B/U+000C, which would shred a JSON string that
    # legitimately contains them. Accept CRLF and a complete final record
    # without a newline, but never silently discard blank records.
    if not text:
        raise CorruptThreadError(f"thread {thread_id!r}: file is empty")
    lines = text.removesuffix("\n").split("\n")
    meta = _parse_meta(thread_id, _parse_record(thread_id, 1, lines[0]))
    messages = [_parse_msg(thread_id, i, _parse_record(thread_id, i, ln))
                for i, ln in enumerate(lines[1:], start=2)]

    if not B.validate(meta, messages):
        raise CorruptThreadError("Invalid thread binding revisions")
    if meta["message_count"] != len(messages):
        raise CorruptThreadError(
            f"thread {thread_id!r}: message_count mismatch "
            f"(meta says {meta['message_count']}, file has {len(messages)})")
    return Thread(meta=meta, messages=messages)


def create_thread(character, persona, model: Optional[str] = None,
                  threads_dir: Optional[str] = None,
                  thread_id: Optional[str] = None, *, snapshot=None) -> Thread:
    """Create a new thread, snapshotting the FULL card and persona configs.

    An explicit thread_id may be supplied (validated like any id). A
    thread id whose file already exists is rejected - existing
    conversations are never silently overwritten.
    """
    if model is not None and not isinstance(model, str):
        raise ThreadError("model must be a string or None")
    threads_dir = threads_dir or default_threads_dir()
    try:
        os.makedirs(threads_dir, exist_ok=True)
    except OSError:
        raise ThreadWriteError("thread directory could not be created") from None
    if thread_id is None:
        thread_id = new_thread_id()
    with thread_mutating(thread_id, threads_dir) as path:  # check+write: one step
        if os.path.exists(path):
            raise ThreadAlreadyExists(f"thread {thread_id!r} already exists")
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
        # Optional, server-authored extension of the original binding (never YAML-supplied).
        from companion.core.prompt import SHIPPED_SYSTEM_PROMPT
        try:
            snapshot = snapshot or dict(B.capture(character, persona, SHIPPED_SYSTEM_PROMPT, threads_dir), global_source='shipped')
            B.install(meta, snapshot)
            meta['artwork'] = B.presentation(snapshot)['artwork']
        except (ValueError, OSError):
            raise ThreadWriteError('Binding could not be archived') from None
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
    if model is not None and not isinstance(model, str):
        raise ThreadError("model must be a string or None")

    threads_dir = threads_dir or default_threads_dir()
    with thread_mutating(thread_id, threads_dir) as path:  # read-modify-write
        thread = get_thread(thread_id, threads_dir)  # raises CorruptThreadError before any write

        msg = {"type": "msg", "role": role, "content": content, "ts": _now()}
        meta = dict(thread.meta)
        if "active_binding" in meta:
            msg["binding_ref"] = meta["active_binding"]
        meta["updated_at"] = msg["ts"]
        meta["message_count"] = len(thread.messages) + 1
        if model:
            meta["model"] = model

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
                     if k not in ("character_snapshot", "persona_snapshot", "binding_revisions")}
            if "active_binding" in thread.meta:
                snap = thread.meta["binding_revisions"][thread.meta["active_binding"]]
                entry.update(character_id=snap["character"]["id"], persona_id=snap["persona"]["id"])
            entry["ok"] = True
        except ThreadError as e:
            entry = {"thread_id": thread_id, "ok": False, "error": str(e)}
        out.append(entry)
    return out
