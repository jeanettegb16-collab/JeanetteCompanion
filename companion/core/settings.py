"""
Safe configuration file operations (M1-C, batch 1).

This module is the ONLY writer for editable config files
(config/system_prompt.md, character cards, persona YAMLs). Rules:

    - Writes are atomic: temp file + fsync + os.replace. On any failure
      the original file is left byte-identical.
    - A timestamped backup is created in data/backups/ before every
      modification. Existing backups are NEVER overwritten (name
      collisions get a -2, -3, ... suffix).
    - Restores validate the backup first and back up the CURRENT file
      before replacing it, so a restore is itself reversible. A bad
      backup leaves everything untouched.

Public interface:
    atomic_write_text(path, text) -> None
    backup_file(path, backups_dir=None) -> str          (backup name only)
    list_backups(backups_dir=None) -> list[dict]        ({name, size, modified})
    restore_backup(backup_name, backups_dir=None, search_dirs=None) -> dict
    validate_size(text, limit, what) -> None            (raises SettingsError)

Errors: SettingsError (message is safe to display).
Dependencies: stdlib only + companion.config.get_project_root.
"""

import os
import re
import shutil
import time
from typing import Optional

from companion.config import get_project_root


class SettingsError(Exception):
    """A config-file operation failed. The original file was not modified."""


MAX_SYSTEM_PROMPT_BYTES = 32 * 1024
MAX_YAML_DOC_BYTES = 16 * 1024

_BACKUP_STAMP_RE = re.compile(r"^(?P<orig>.+)_\d{8}T\d{6}Z(?:-\d+)?$")


def default_backups_dir() -> str:
    return os.path.join(get_project_root(), "data", "backups")


def atomic_write_text(path: str, text: str) -> None:
    """Write text to path atomically. On failure the original stays intact."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def validate_size(text: str, limit: int, what: str) -> None:
    size = len(text.encode("utf-8"))
    if size > limit:
        raise SettingsError(f"{what} is too large ({size} bytes; limit {limit})")


def backup_file(path: str, backups_dir: Optional[str] = None) -> str:
    """Copy path into the backups dir; return the backup file name.

    Never overwrites an existing backup: on a name collision a -2, -3, ...
    suffix is appended until the name is free.
    """
    backups_dir = backups_dir or default_backups_dir()
    os.makedirs(backups_dir, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(path))
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    name = f"{stem}_{stamp}{ext}"
    n = 2
    while os.path.exists(os.path.join(backups_dir, name)):
        name = f"{stem}_{stamp}-{n}{ext}"
        n += 1
    shutil.copy2(path, os.path.join(backups_dir, name))
    return name


def list_backups(backups_dir: Optional[str] = None) -> list:
    backups_dir = backups_dir or default_backups_dir()
    out = []
    if not os.path.isdir(backups_dir):
        return out
    for name in sorted(os.listdir(backups_dir)):
        p = os.path.join(backups_dir, name)
        if os.path.isfile(p) and name != ".gitkeep":
            st = os.stat(p)
            out.append({
                "name": name,
                "size": st.st_size,
                "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
            })
    return out


def restore_backup(backup_name: str, backups_dir: Optional[str] = None,
                   search_dirs: Optional[list] = None) -> dict:
    """Restore a backup onto its original file.

    Backup names encode the original file name as <stem>_<UTC-stamp>[-n]<ext>.
    The original location is searched in search_dirs (default: config/,
    config/characters/, config/personas/). Before overwriting, the CURRENT
    file is backed up first, so a restore can be undone. Any problem with
    the backup raises SettingsError and changes nothing.
    """
    backups_dir = backups_dir or default_backups_dir()
    src = os.path.join(backups_dir, backup_name)
    if not os.path.isfile(src):
        raise SettingsError(f"backup {backup_name!r} not found")

    stem, ext = os.path.splitext(backup_name)
    m = _BACKUP_STAMP_RE.match(stem)
    if not m:
        raise SettingsError(f"backup {backup_name!r}: unrecognized name")
    original_name = m.group("orig") + ext

    root = get_project_root()
    if search_dirs is None:
        search_dirs = [os.path.join(root, "config"),
                       os.path.join(root, "config", "characters"),
                       os.path.join(root, "config", "personas")]
    target = next((os.path.join(d, original_name) for d in search_dirs
                   if os.path.isfile(os.path.join(d, original_name))), None)
    if target is None:
        raise SettingsError(f"backup {backup_name!r}: original file no longer exists")

    try:
        with open(src, "r", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        raise SettingsError(f"backup {backup_name!r}: unreadable") from None
    if not text.strip():
        raise SettingsError(f"backup {backup_name!r}: content is empty")

    previous = backup_file(target, backups_dir)
    atomic_write_text(target, text)
    try:
        shown = os.path.relpath(target, root)
    except ValueError:  # cross-drive (e.g. tests on a different mount)
        shown = target
    return {"restored_to": shown, "previous_backup": previous}
