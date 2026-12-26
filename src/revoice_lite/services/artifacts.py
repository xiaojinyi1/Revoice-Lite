"""Artifact registry, subtitle exports and verified downloads."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..context import AppContext
from ..db import transaction
from ..errors import AppError
from ..subtitles import mime_for_format, serialize_subtitles
from ..utils import json_dumps, json_loads, new_id, resolve_under, sha256_file, utcnow
from .projects import get_project
from .transcription import get_current_transcription, get_transcription_version


def artifact_payload(row: Any) -> dict[str, Any]:
    payload = dict(row)
    payload["meta"] = json_loads(payload.pop("meta_json", "{}"), {})
    return payload


def register_artifact(
    context: AppContext,
    conn,
    *,
    project_id: str,
    kind: str,
    path: str | Path,
    mime_type: str,
    meta: dict[str, Any] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        raise AppError("ARTIFACT_NOT_FOUND", "Artifact file was not produced")
    size_bytes = target.stat().st_size
    digest = sha256_file(target)
    artifact_id = new_id()
    relative = context.relative(target)
    now = utcnow()
    with transaction(conn, immediate=True):
        project = conn.execute(
            "SELECT id FROM projects WHERE id = ? AND deleted_at IS NULL", (project_id,)
        ).fetchone()
        if not project:
            raise AppError("PROJECT_NOT_FOUND", "Project not found")
        conn.execute(
            """
            INSERT INTO artifacts(
                id, project_id, task_id, kind, relative_path, size_bytes, sha256, mime_type, meta_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                project_id,
                task_id,
                kind,
                relative,
                size_bytes,
                digest,
                mime_type,
                json_dumps(meta or {}),
                now,
            ),
        )
    row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
    return artifact_payload(row)


def list_artifacts(conn, project_id: str) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    rows = conn.execute(
        "SELECT * FROM artifacts WHERE project_id = ? ORDER BY created_at DESC, rowid DESC",
        (project_id,),
    ).fetchall()
    return [artifact_payload(row) for row in rows]


def get_artifact(conn, project_id: str, artifact_id: str) -> dict[str, Any]:
    get_project(conn, project_id)
    row = conn.execute(
        "SELECT * FROM artifacts WHERE id = ? AND project_id = ?",
        (artifact_id, project_id),
    ).fetchone()
    if not row:
        raise AppError("ARTIFACT_NOT_FOUND", "Artifact not found")
    return artifact_payload(row)


def verify_artifact_file(context: AppContext, artifact: dict[str, Any]) -> Path:
    path = resolve_under(context.settings.data_dir, artifact["relative_path"])
    if not path.is_file():
        raise AppError("ARTIFACT_NOT_FOUND", "Artifact file is missing from disk")
    if path.stat().st_size != int(artifact["size_bytes"]) or sha256_file(path) != artifact["sha256"]:
        raise AppError(
            "ARTIFACT_CORRUPT",
            "Artifact file no longer matches its registered size and SHA-256 checksum",
            details={"artifact_id": artifact["id"]},
        )
    return path


def artifact_download_name(artifact: dict[str, Any]) -> str:
    meta = artifact.get("meta") or {}
    name = meta.get("export_filename") or Path(artifact["relative_path"]).name
    return str(name)


def export_subtitles(
    context: AppContext,
    conn,
    project_id: str,
    *,
    fmt: str,
    content: str,
    version_id: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    key = (fmt or "").lower()
    if key not in {"srt", "vtt", "txt"}:
        raise AppError("SUBTITLE_FORMAT_INVALID", "format must be srt, vtt or txt")
    if content not in {"source", "translation"}:
        raise AppError("SUBTITLE_CONTENT_INVALID", "content must be source or translation")
    project = get_project(conn, project_id)
    version = (
        get_transcription_version(conn, project_id, version_id)
        if version_id
        else get_current_transcription(conn, project_id)
    )
    text = serialize_subtitles(version["segments"], key, content=content)
    safe_project = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in project["name"])[:40] or "project"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base_name = f"{safe_project}_v{version['version_no']}_{content}_{stamp}.{key}"
    relative_dir = resolve_under(context.settings.projects_dir, project_id, "exports")
    relative_dir.mkdir(parents=True, exist_ok=True)
    target = relative_dir / f"{new_id()[:8]}_{base_name}"
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    artifact = register_artifact(
        context,
        conn,
        project_id=project_id,
        kind=f"subtitle_{content}_{key}",
        path=target,
        mime_type=mime_for_format(key),
        meta={
            "format": key,
            "content": content,
            "transcription_version_id": version["id"],
            "transcription_version_no": version["version_no"],
            "source_is_current": bool(version["is_current"]),
            "readonly_source": not bool(version["is_current"]),
            "segment_count": len(version["segments"]),
            "export_filename": base_name,
        },
        task_id=task_id,
    )
    return {"artifact": artifact, "text": text}
