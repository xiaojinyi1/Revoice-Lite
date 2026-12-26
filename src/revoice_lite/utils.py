"""Small side-effect free helpers shared by services."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import AppError


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_id() -> str:
    return uuid.uuid4().hex


def json_dumps(value: Any, *, sort_keys: bool = False) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":"))


def json_loads(value: str | None, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_filename(filename: str | None, fallback: str = "upload") -> str:
    """Strip directories and control characters from an untrusted name."""
    if not filename:
        return fallback
    name = filename.replace("\\", "/").split("/")[-1]
    name = _CONTROL_CHARS.sub("", name).strip().strip(".")
    if not name or name in {".", ".."}:
        return fallback
    return name[:180]


def resolve_under(base: str | Path, *parts: str | Path) -> Path:
    """Resolve a path and guarantee it stays underneath ``base``.

    Used for every path derived from user input, database rows or archive
    members.  Raises AppError(PATH_TRAVERSAL) instead of returning an escaping
    path.
    """
    base_path = Path(base).expanduser().resolve()
    if not parts:
        return base_path
    candidate = base_path
    for part in parts:
        raw = str(part)
        if raw in {"", "."}:
            continue
        if Path(raw).is_absolute() or raw.startswith(("/", "\\")) or ":" in raw:
            raise AppError("PATH_TRAVERSAL", "Absolute paths are not allowed here")
        candidate = candidate / raw
    resolved = candidate.resolve()
    try:
        resolved.relative_to(base_path)
    except ValueError as exc:
        raise AppError("PATH_TRAVERSAL", "Path escapes the managed data directory") from exc
    return resolved


def data_path(data_dir: str | Path, relative: str | None) -> Path | None:
    if not relative:
        return None
    return resolve_under(data_dir, relative)


def rel_to_data(data_dir: str | Path, path: str | Path) -> str:
    base = Path(data_dir).resolve()
    resolved = Path(path).resolve()
    try:
        relative = resolved.relative_to(base)
    except ValueError as exc:
        raise AppError("PATH_TRAVERSAL", "Path is outside the data directory") from exc
    return relative.as_posix()


def ensure_idle(active_count: int) -> None:
    if active_count > 0:
        raise AppError(
            "MAINTENANCE_BLOCKED",
            "This operation is disabled while tasks are queued or running",
            details={"active_tasks": active_count},
        )


def display_name_for_file(filename: str, fallback: str = "file") -> str:
    return sanitize_filename(filename, fallback)
