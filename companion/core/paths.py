"""Filesystem boundary checks for application-controlled directories."""

import os
import re

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]', re.I)


def is_file_component(name: str) -> bool:
    """One portable filename component, not a Windows device or stream."""
    return bool(name and not name.endswith(('.', ' ')) and not _INVALID.search(name)
                and not _DEVICE.fullmatch(name.split('.', 1)[0].rstrip(' ')))


def resolved_path_key(path: str) -> str:
    # On Windows, realpath's fallback can retain the extended-length prefix if
    # a nonexistent component appears during resolution. Compare the equivalent
    # drive spelling, but keep the actual resolved path for filesystem I/O.
    if os.name == 'nt' and re.match(r'^\\\\\?\\[a-zA-Z]:\\', path):
        path = path[4:]
    return os.path.normcase(path)


def contained_path(root: str, relative: str) -> str:
    """Return the resolved descendant, raising ValueError on escapes.

    Roots are trusted. This is not protection against a concurrent local
    process replacing directories or links between validation and I/O.
    """
    # Check Windows syntax even when the app is running on another OS.
    parts = re.split(r'[/\\]', relative)
    if not all(part in ('.', '..') or is_file_component(part) for part in parts):
        raise ValueError('invalid relative path')
    base = os.path.realpath(root)
    path = os.path.realpath(os.path.join(base, *parts))
    base_key, path_key = resolved_path_key(base), resolved_path_key(path)
    if path_key == base_key or os.path.commonpath((base_key, path_key)) != base_key:
        raise ValueError('path escapes its root')
    return path
