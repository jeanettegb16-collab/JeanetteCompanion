"""Filesystem boundary checks for application-controlled directories."""

import os
import re

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]', re.I)


def is_file_component(name: str) -> bool:
    """One portable filename component, not a Windows device or stream."""
    return bool(name and not name.endswith(('.', ' ')) and not _INVALID.search(name)
                and not _DEVICE.fullmatch(name.split('.', 1)[0].rstrip(' ')))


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
    if os.path.normcase(os.path.commonpath((base, path))) != os.path.normcase(base) \
            or os.path.normcase(path) == os.path.normcase(base):
        raise ValueError('path escapes its root')
    return path
