"""Persistent user-interface settings (stored in the ``settings`` table)."""
from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from ..config import SUPPORTED_UI_LANGUAGES
from ..db import transaction
from ..errors import AppError
from ..utils import json_dumps, json_loads, utcnow

DEFAULTS: dict[str, Any] = {
    "ui_language": "zh-CN",
    "auto_quality": True,
    "use_vision": False,
    "use_audio": False,
    "qa_focus": "",
}

# Only these keys may be written through the public API.
EDITABLE_KEYS = {"ui_language", "auto_quality", "use_vision", "use_audio", "qa_focus"}


def _read_all(conn) -> dict[str, Any]:
    result = dict(DEFAULTS)
    rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
    for row in rows:
        if row["key"] in DEFAULTS:
            try:
                result[row["key"]] = json_loads(row["value_json"], DEFAULTS[row["key"]])
            except Exception:
                result[row["key"]] = DEFAULTS[row["key"]]
    return result


def _validate(data: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(data) - EDITABLE_KEYS
    if unknown:
        raise AppError(
            "VALIDATION_ERROR",
            "Unknown settings fields",
            details={"fields": sorted(unknown)},
        )
    clean: dict[str, Any] = {}
    if "ui_language" in data:
        language = data["ui_language"]
        if language not in SUPPORTED_UI_LANGUAGES:
            raise AppError(
                "VALIDATION_ERROR",
                "Unsupported UI language",
                details={"supported": list(SUPPORTED_UI_LANGUAGES)},
            )
        clean["ui_language"] = language
    for key in ("auto_quality", "use_vision", "use_audio"):
        if key in data:
            if not isinstance(data[key], bool):
                raise AppError("VALIDATION_ERROR", f"{key} must be a boolean")
            clean[key] = data[key]
    if "qa_focus" in data:
        focus = data["qa_focus"]
        if focus is None:
            focus = ""
        if not isinstance(focus, str):
            raise AppError("VALIDATION_ERROR", "qa_focus must be a string")
        clean["qa_focus"] = focus.strip()[:2000]
    return clean


def get_settings(conn) -> dict[str, Any]:
    return _read_all(conn)


def update_settings(conn, data: Mapping[str, Any]) -> dict[str, Any]:
    clean = _validate(data)
    now = utcnow()
    with transaction(conn, immediate=True):
        for key, value in clean.items():
            conn.execute(
                """
                INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (key, json_dumps(value), now),
            )
    return _read_all(conn)
