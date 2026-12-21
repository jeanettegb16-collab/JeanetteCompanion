"""Atomic edits and reversible, validated backups for editable configuration.

Settings transactions are serialized within one server process. Multiple
server processes or external file editors must not write these files at
once. Configured roots are trusted, not sandboxed against local writers.
"""

import os
import re
import shutil
import tempfile
import time
from threading import RLock
from typing import Optional

import yaml

from companion.config import get_project_root
from companion.core import characters as C, personas as P, prompt as PR
from companion.core.paths import contained_path, is_file_component, resolved_path_key


class SettingsError(Exception):
    """Invalid settings operation. The original file was not modified."""


class BackupNotFound(SettingsError):
    """The requested backup does not exist."""


MAX_SYSTEM_PROMPT_BYTES = 32 * 1024
MAX_YAML_DOC_BYTES = 16 * 1024
SETTINGS_LOCK = RLock()

_KINDS = ("system", "character", "persona")
_BACKUP_STAMP_RE = re.compile(r"^(?P<orig>.+)_\d{8}T\d{6}Z(?:-\d+)?$")


def default_backups_dir() -> str:
    return os.path.join(get_project_root(), "data", "backups")


def backup_roots(config: dict, explicit: Optional[str] = None) -> tuple[str, Optional[str]]:
    """Write to the configured root; retain the previous effective root for reads."""
    if explicit is not None:
        return explicit, None
    paths = config.get('paths', {})
    previous = os.path.join(paths['data'], 'backups') if paths.get('data') else default_backups_dir()
    primary = paths.get('backups') or previous
    return primary, previous if resolved_path_key(os.path.realpath(primary)) != resolved_path_key(os.path.realpath(previous)) else None


def checked_file(root: str, name: str, *, write: bool = False) -> str:
    """Check one file within its root; edits cannot replace link aliases."""
    if not is_file_component(name):
        raise SettingsError("invalid settings filename")
    try:
        path = contained_path(root, name)
    except ValueError:
        raise SettingsError("settings path is outside its allowed directory") from None
    lexical = os.path.join(os.path.realpath(root), name)
    if write and (os.path.islink(lexical) or os.path.normcase(path) != os.path.normcase(lexical)):
        raise SettingsError("settings target must not be a link")
    return path


def atomic_write_text(path: str, text: str) -> None:
    """Atomically replace a checked target with a unique same-directory file."""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False,
                                         mode="w", encoding="utf-8", newline="\n") as f:
            tmp = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        # As with JSONL replacement, retry only transient Windows handle conflicts.
        for delay in (0.01, 0.025, 0.05, 0):
            try:
                os.replace(tmp, path)
                break
            except OSError as exc:
                if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32) or not delay:
                    raise
                time.sleep(delay)
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def validate_size(text: str, limit: int, what: str) -> None:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise SettingsError(f"{what} is not valid UTF-8 text") from None
    if size > limit:
        raise SettingsError(f"{what} is too large ({size} bytes; limit {limit})")


def backup_file(path: str, backups_dir: Optional[str] = None, *, kind: str) -> str:
    """Back up a checked target and encode its kind and exact basename."""
    if kind not in _KINDS:
        raise SettingsError("unknown backup target type")
    backups_dir = os.path.realpath(backups_dir or default_backups_dir())
    stem, ext = os.path.splitext(os.path.basename(path))
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with SETTINGS_LOCK, open(path, "rb") as src:
        os.makedirs(backups_dir, exist_ok=True)
        n = 1
        while True:
            suffix = f"-{n}" if n > 1 else ""
            name = f"{kind}~{stem}_{stamp}{suffix}{ext}.bak"
            dest = os.path.join(backups_dir, name)
            try:
                f = open(dest, "xb")  # never follow or replace an existing entry
            except FileExistsError:
                n += 1
                continue
            try:
                with f:
                    shutil.copyfileobj(src, f)
                    f.flush()
                    os.fsync(f.fileno())
            except BaseException:
                try:
                    os.unlink(dest)
                except OSError:
                    pass
                raise
            return name


def _backup_target(name: str) -> tuple[Optional[str], str]:
    if not is_file_component(name):
        raise SettingsError("invalid backup name")
    kind = None
    if name.endswith(".bak") and name.partition("~")[0] in _KINDS:
        kind, _, name = name[:-4].partition("~")
    stem, ext = os.path.splitext(name)
    match = _BACKUP_STAMP_RE.fullmatch(stem)
    if not match or not is_file_component(match["orig"] + ext):
        raise SettingsError("unrecognized backup name")
    return kind, match["orig"] + ext


def list_backups(backups_dir: Optional[str] = None) -> list:
    backups_dir = backups_dir or default_backups_dir()
    with SETTINGS_LOCK:
        if not os.path.isdir(backups_dir):
            return []
        out = []
        for name in sorted(os.listdir(backups_dir)):
            try:
                _backup_target(name)
                path = checked_file(backups_dir, name)
                if not os.path.isfile(path):
                    continue
                st = os.stat(path)
            except (SettingsError, FileNotFoundError):
                continue
            out.append({"name": name, "size": st.st_size,
                        "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))})
        return out


def _restore_target(kind, name, system_prompt_path, cards_dir, personas_dir):
    candidates = []
    if kind in (None, "system") and os.path.normcase(name) == os.path.normcase(
            os.path.basename(system_prompt_path)):
        candidates.append(("system", os.path.dirname(system_prompt_path)))
    file_id, ext = os.path.splitext(name)
    if ext.lower() in (".yaml", ".yml") and is_file_component(file_id):
        if kind in (None, "character"):
            candidates.append(("character", cards_dir))
        if kind in (None, "persona"):
            candidates.append(("persona", personas_dir))
    existing = []
    for target_kind, directory in candidates:
        path = checked_file(directory, name, write=True)
        if os.path.isfile(path):
            existing.append((target_kind, path))
    if not existing:
        raise SettingsError("backup original is not an existing editable file")
    if len(existing) != 1:
        raise SettingsError("legacy backup target is ambiguous; no file was changed")
    return existing[0]


def _validated_backup_text(src: str, kind: str, target: str) -> str:
    limit = MAX_SYSTEM_PROMPT_BYTES if kind == "system" else MAX_YAML_DOC_BYTES
    try:
        with open(src, "rb") as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise SettingsError("backup is too large for its target")
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise SettingsError("backup is unreadable") from None
    if not text.strip() and (kind != "system" or text):
        raise SettingsError("System prompt backup must be empty or contain non-whitespace text"
                            if kind == "system" else "backup must not be blank")
    if kind != "system":
        try:
            config = yaml.safe_load(text)
            validate = C._validate if kind == "character" else P._validate
            file_id = os.path.splitext(os.path.basename(target))[0]
            validate(file_id, {} if config is None else config)
        except (yaml.YAMLError, ValueError, OverflowError, RecursionError):
            raise SettingsError(f"invalid {kind} backup") from None
    return text


def restore_backup(backup_name: str, backups_dir: Optional[str] = None, *,
                   system_prompt_path: Optional[str] = None, cards_dir: Optional[str] = None,
                   personas_dir: Optional[str] = None, backup_source: Optional[str] = None) -> dict:
    """Validate a backup, back up the current file, then replace it.

    Legacy files carry only a basename and restore only if exactly one
    existing editable target matches it.
    """
    with SETTINGS_LOCK:
        kind, name = _backup_target(backup_name)
        backups_dir = backups_dir or default_backups_dir()
        src = checked_file(backup_source or backups_dir, backup_name)
        if not os.path.isfile(src):
            raise BackupNotFound("backup not found")
        kind, target = _restore_target(kind, name,
                                       system_prompt_path or PR.DEFAULT_SYSTEM_PROMPT_PATH,
                                       cards_dir or C.default_cards_dir(),
                                       personas_dir or P.default_personas_dir())
        text = _validated_backup_text(src, kind, target)
        previous = backup_file(target, backups_dir, kind=kind)
        atomic_write_text(target, text)
    try:
        shown = os.path.relpath(target, get_project_root())
    except ValueError:  # cross-drive (e.g. tests on a different mount)
        shown = target
    return {"restored_to": shown, "previous_backup": previous}
