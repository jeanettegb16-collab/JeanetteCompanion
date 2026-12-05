"""Authenticated, non-secret workspace preferences."""

import json
import os

from fastapi import APIRouter, Body, Depends, HTTPException

from companion.config import get_project_root
from companion.core.settings import SETTINGS_LOCK, SettingsError, atomic_write_text, checked_file
from companion.routers.common import make_auth_dependency

_DEFAULTS = {"left": 18, "right": 18, "library": True, "display": True, "focus": False,
             "identity": True, "session": False, "appearance": False,
             "palette": "seraphis", "avatar_size": 44, "measure": 82, "effects": True, "timestamps": False, "text_size": 15, "scanlines": False}
_RANGES = {"avatar_size": (32, 72), "measure": (52, 120), "left": (15, 25), "right": (15, 25), "text_size": (13, 21)}
_LIMIT = 4096


def _layout(value):
    if not isinstance(value, dict) or value.keys() - _DEFAULTS.keys():
        raise ValueError
    for key, item in value.items():
        if key in _RANGES:
            low, high = _RANGES[key]
            if type(item) is not int or not low <= item <= high:
                raise ValueError
        elif key == "palette":
            if item not in ("seraphis", "ember", "readable"):
                raise ValueError
        elif type(item) is not bool:
            raise ValueError
    return {**_DEFAULTS, **value}


def _read(path):
    try:
        with open(path, "rb") as stream:
            raw = stream.read(_LIMIT + 1)
    except FileNotFoundError:
        return dict(_DEFAULTS)
    if len(raw) > _LIMIT:
        raise ValueError
    record = json.loads(raw)
    if not isinstance(record, dict) or set(record) != {"version", "layout"} or type(record["version"]) is not int:
        raise ValueError
    if record["version"] == 1:
        return _layout(record["layout"])
    if record["version"] == 0 and isinstance(record["layout"], dict):
        old = record["layout"]
        if not old.keys() - {"left", "right", "focus"}:
            return _layout(old)
    raise ValueError


def create_preferences_router(config):
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api/settings", dependencies=[Depends(auth)], tags=["preferences"])
    root = config.get("paths", {}).get("data") or os.path.join(get_project_root(), "data")

    def current():
        try:
            path = checked_file(root, "preferences.json", write=True)
            return path, _read(path)
        except (OSError, ValueError, SettingsError, RecursionError):
            raise HTTPException(409, "Preferences are unreadable or use an unsupported version; file preserved") from None

    @router.get("/preferences")
    def get_preferences():
        with SETTINGS_LOCK:
            _, layout = current()
            return {"version": 1, "layout": layout}

    @router.patch("/preferences")
    def patch_preferences(body: object = Body(...)):
        try:
            _layout(body)
        except ValueError:
            raise HTTPException(400, "Invalid layout preference fields or values") from None
        with SETTINGS_LOCK:
            path, layout = current()
            record = {"version": 1, "layout": {**layout, **body}}
            try:
                os.makedirs(root, exist_ok=True)
                atomic_write_text(path, json.dumps(record) + "\n")
            except OSError:
                raise HTTPException(500, "Preferences could not be saved") from None
            return record

    return router
