"""Project lifecycle and media ingestion services."""
from __future__ import annotations

import hashlib
import mimetypes
import os
import shutil
from pathlib import Path
from typing import Any, BinaryIO

from ..context import AppContext
from ..db import transaction
from ..errors import AppError
from ..media import MediaTools
from ..utils import ensure_idle, new_id, resolve_under, sanitize_filename, sha256_file, utcnow

SUPPORTED_LANGUAGES = ("zh-CN", "en", "ja")
SOURCE_LANGUAGES = ("auto",) + SUPPORTED_LANGUAGES
TARGET_LANGUAGES = SUPPORTED_LANGUAGES

PROJECT_STATUSES = ("queued", "running", "cancelling")


def _validate_languages(source_language: str | None, target_language: str | None) -> tuple[str, str]:
    source = (source_language or "auto").strip()
    target = (target_language or "zh-CN").strip()
    if source not in SOURCE_LANGUAGES:
        raise AppError("UNSUPPORTED_LANGUAGE", f"Unsupported source language: {source}")
    if target not in TARGET_LANGUAGES:
        raise AppError("UNSUPPORTED_LANGUAGE", f"Unsupported target language: {target}")
    return source, target


def _clean_project_name(name: str | None) -> str:
    value = (name or "").strip()
    if not value:
        raise AppError("VALIDATION_ERROR", "Project name is required", details={"field": "name"})
    if len(value) > 120:
        raise AppError("VALIDATION_ERROR", "Project name is too long", details={"field": "name", "max_length": 120})
    return value


def _clean_description(description: str | None) -> str:
    value = (description or "").strip()
    if len(value) > 2000:
        raise AppError("VALIDATION_ERROR", "Description is too long", details={"field": "description"})
    return value


def active_task_count(conn, project_id: str | None = None) -> int:
    placeholders = ",".join("?" for _ in PROJECT_STATUSES)
    sql = f"SELECT COUNT(*) AS n FROM tasks WHERE status IN ({placeholders})"
    params: list[Any] = list(PROJECT_STATUSES)
    if project_id is not None:
        sql += " AND project_id = ?"
        params.append(project_id)
    return int(conn.execute(sql, params).fetchone()["n"])


def get_project(conn, project_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM projects WHERE id = ? AND deleted_at IS NULL", (project_id,)).fetchone()
    if not row:
        raise AppError("PROJECT_NOT_FOUND", "Project not found")
    return dict(row)


def project_payload(conn, row: dict[str, Any]) -> dict[str, Any]:
    project_id = row["id"]
    counts = conn.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM media WHERE project_id = ?) AS media_count,
          (SELECT COUNT(*) FROM transcription_versions WHERE project_id = ?) AS transcription_version_count,
          (SELECT COUNT(*) FROM artifacts WHERE project_id = ?) AS artifact_count
        """,
        (project_id, project_id, project_id),
    ).fetchone()
    current = conn.execute(
        "SELECT id FROM transcription_versions WHERE project_id = ? AND is_current = 1",
        (project_id,),
    ).fetchone()
    latest_snapshot = conn.execute(
        "SELECT id FROM dubbing_snapshots WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (project_id,),
    ).fetchone()
    result = dict(row)
    result.update(
        {
            "media_count": int(counts["media_count"]),
            "transcription_version_count": int(counts["transcription_version_count"]),
            "artifact_count": int(counts["artifact_count"]),
            "current_transcription_version_id": current["id"] if current else None,
            "latest_snapshot_id": latest_snapshot["id"] if latest_snapshot else None,
        }
    )
    return result


def create_project(
    conn,
    *,
    name: str | None,
    description: str | None = None,
    source_language: str | None = None,
    target_language: str | None = None,
) -> dict[str, Any]:
    cleaned_name = _clean_project_name(name)
    cleaned_description = _clean_description(description)
    source, target = _validate_languages(source_language, target_language)
    project_id = new_id()
    now = utcnow()
    with transaction(conn, immediate=True):
        conn.execute(
            """
            INSERT INTO projects(id, name, description, source_language, target_language, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, cleaned_name, cleaned_description, source, target, now, now),
        )
    return get_project(conn, project_id)


def list_projects(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM projects WHERE deleted_at IS NULL ORDER BY created_at DESC, rowid DESC"
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        payload = project_payload(conn, dict(row))
        last_task = conn.execute(
            "SELECT status FROM tasks WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (row["id"],),
        ).fetchone()
        payload["latest_task_status"] = last_task["status"] if last_task else None
        result.append(payload)
    return result


def get_project_payload(conn, project_id: str) -> dict[str, Any]:
    project = get_project(conn, project_id)
    payload = project_payload(conn, project)
    last_task = conn.execute(
        "SELECT status FROM tasks WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (project_id,),
    ).fetchone()
    payload["latest_task_status"] = last_task["status"] if last_task else None
    return payload


def update_project(
    conn,
    project_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    source_language: str | None = None,
    target_language: str | None = None,
) -> dict[str, Any]:
    current = get_project(conn, project_id)
    cleaned_name = _clean_project_name(name) if name is not None else current["name"]
    cleaned_description = _clean_description(description) if description is not None else current["description"]
    source, target = _validate_languages(
        source_language if source_language is not None else current["source_language"],
        target_language if target_language is not None else current["target_language"],
    )
    if source != "auto" and target == source:
        raise AppError("VALIDATION_ERROR", "Source and target languages must differ")
    now = utcnow()
    with transaction(conn, immediate=True):
        conn.execute(
            """
            UPDATE projects
               SET name = ?, description = ?, source_language = ?, target_language = ?, updated_at = ?
             WHERE id = ? AND deleted_at IS NULL
            """,
            (cleaned_name, cleaned_description, source, target, now, project_id),
        )
    return get_project_payload(conn, project_id)


def delete_project(context: AppContext, project_id: str, confirmation: str | None) -> dict[str, Any]:
    conn = context.connect()
    try:
        with transaction(conn, immediate=True):
            project = get_project(conn, project_id)
            if active_task_count(conn, project_id) > 0:
                raise AppError(
                    "PROJECT_ACTIVE_TASKS",
                    "Project has active tasks and cannot be deleted",
                    details={"active_tasks": active_task_count(conn, project_id)},
                )
            if (confirmation or "").strip() != project["name"]:
                raise AppError(
                    "CONFIRMATION_REQUIRED",
                    "Type the exact project name to confirm deletion",
                )
            report_ids = [
                row["id"]
                for row in conn.execute(
                    """
                    SELECT q.id FROM quality_reports q
                    JOIN dubbing_snapshots s ON s.id = q.snapshot_id
                    WHERE s.project_id = ?
                    """,
                    (project_id,),
                ).fetchall()
            ]
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    finally:
        conn.close()
    project_dir = context.project_dir(project_id)
    if project_dir.exists():
        shutil.rmtree(project_dir)
    # Quality evidence lives outside the project directory, keyed by report id.
    for report_id in report_ids:
        report_dir = resolve_under(context.settings.quality_dir, report_id)
        if report_dir.exists():
            shutil.rmtree(report_dir)
    return {"deleted": True, "project_id": project_id}


# -- media ------------------------------------------------------------------
def _media_payload(row: Any) -> dict[str, Any]:
    data = dict(row)
    data["has_video"] = bool(data.get("has_video"))
    data["has_audio"] = bool(data.get("has_audio"))
    return data


def get_media(conn, project_id: str, media_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM media WHERE id = ? AND project_id = ?",
        (media_id, project_id),
    ).fetchone()
    if not row:
        raise AppError("MEDIA_NOT_FOUND", "Media not found")
    return _media_payload(row)


def list_media(conn, project_id: str) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    rows = conn.execute(
        "SELECT * FROM media WHERE project_id = ? ORDER BY created_at ASC, rowid ASC",
        (project_id,),
    ).fetchall()
    return [_media_payload(row) for row in rows]


def _guess_mime(filename: str, content_type: str | None, kind: str) -> str:
    from_content_type = (content_type or "").split(";")[0].strip().lower()
    if from_content_type.startswith(f"{kind}/"):
        return from_content_type
    guessed = mimetypes.guess_type(filename)[0]
    if guessed and guessed.startswith(f"{kind}/"):
        return guessed
    return f"{kind}/octet-stream"


def _stream_upload(
    source: BinaryIO,
    destination: Path,
    *,
    max_bytes: int,
) -> tuple[int, str]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(destination, "wb") as target:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise AppError(
                        "MEDIA_TOO_LARGE",
                        "Uploaded media exceeds the configured size limit",
                        details={"max_bytes": max_bytes},
                    )
                digest.update(chunk)
                target.write(chunk)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    if size == 0:
        destination.unlink(missing_ok=True)
        raise AppError("MEDIA_EMPTY", "Uploaded media file is empty")
    return size, digest.hexdigest()


def ingest_media(
    context: AppContext,
    project_id: str,
    source: BinaryIO,
    *,
    filename: str | None,
    content_type: str | None = None,
    kind: str | None = None,
) -> dict[str, Any]:
    conn = context.connect()
    try:
        project = get_project(conn, project_id)
    finally:
        conn.close()
    if kind is not None and kind not in {"audio", "video", "auto"}:
        raise AppError("VALIDATION_ERROR", "kind must be audio, video or auto")
    safe_name = sanitize_filename(filename, "upload.bin")
    media_id = new_id()
    temp_path = resolve_under(context.settings.tmp_dir, f"upload-{media_id}.part")
    size_bytes, digest = _stream_upload(
        source,
        temp_path,
        max_bytes=context.settings.max_upload_bytes,
    )
    try:
        lookup_conn = context.connect()
        try:
            existing = lookup_conn.execute(
                "SELECT * FROM media WHERE project_id = ? AND sha256 = ? AND size_bytes = ?",
                (project_id, digest, size_bytes),
            ).fetchone()
        finally:
            lookup_conn.close()
        if existing:
            temp_path.unlink(missing_ok=True)
            payload = _media_payload(existing)
            payload["duplicate"] = True
            return payload
        try:
            info = context.media.probe(temp_path)
        except AppError:
            raise
        except Exception as exc:
            raise AppError("MEDIA_INVALID", f"Unable to probe uploaded media: {exc}") from exc
        inferred_kind = "video" if info.get("has_video") else "audio"
        requested = inferred_kind if kind in (None, "auto") else kind
        if requested != inferred_kind:
            raise AppError(
                "MEDIA_INVALID",
                f"Uploaded file is {inferred_kind} media, not {requested}",
                details={"detected_kind": inferred_kind},
            )
        duration_ms = int(info["duration_ms"])
        if duration_ms <= 0:
            raise AppError("MEDIA_INVALID", "Media duration must be positive")
        extension = Path(safe_name).suffix.lower()
        if not extension or len(extension) > 12:
            extension = ".mp4" if inferred_kind == "video" else ".bin"
        stored_name = f"{media_id}{extension}"
        final_path = resolve_under(context.settings.projects_dir, project_id, "media", media_id, stored_name)
        final_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temp_path, final_path)
        mime_type = _guess_mime(safe_name, content_type, inferred_kind)
        relative = context.relative(final_path)
        now = utcnow()
        write_conn = context.connect()
        try:
            try:
                with transaction(write_conn, immediate=True):
                    # Re-check the project inside the write transaction so a
                    # concurrent delete cannot leave dangling media.
                    fresh = write_conn.execute(
                        "SELECT id FROM projects WHERE id = ? AND deleted_at IS NULL", (project_id,)
                    ).fetchone()
                    if not fresh:
                        raise AppError("PROJECT_NOT_FOUND", "Project not found")
                    write_conn.execute(
                        """
                        INSERT INTO media(
                            id, project_id, kind, original_name, relative_path, mime_type,
                            size_bytes, sha256, duration_ms, has_video, has_audio,
                            sample_rate, channels, width, height, fps, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            media_id,
                            project_id,
                            inferred_kind,
                            safe_name,
                            relative,
                            mime_type,
                            size_bytes,
                            digest,
                            duration_ms,
                            1 if info.get("has_video") else 0,
                            1 if info.get("has_audio") else 0,
                            info.get("sample_rate"),
                            info.get("channels"),
                            info.get("width"),
                            info.get("height"),
                            info.get("fps"),
                            now,
                        ),
                    )
            except BaseException:
                final_path.unlink(missing_ok=True)
                try:
                    final_path.parent.rmdir()
                except OSError:
                    pass
                raise
        finally:
            write_conn.close()
    finally:
        temp_path.unlink(missing_ok=True)
    return {
        "id": media_id,
        "project_id": project_id,
        "kind": inferred_kind,
        "original_name": safe_name,
        "relative_path": relative,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "sha256": digest,
        "duration_ms": duration_ms,
        "has_video": bool(info.get("has_video")),
        "has_audio": bool(info.get("has_audio")),
        "sample_rate": info.get("sample_rate"),
        "channels": info.get("channels"),
        "width": info.get("width"),
        "height": info.get("height"),
        "fps": info.get("fps"),
        "created_at": now,
    }


def media_source_path(context: AppContext, media: dict[str, Any]) -> Path:
    path = resolve_under(context.settings.data_dir, media["relative_path"])
    if not path.is_file():
        raise AppError("MEDIA_NOT_FOUND", "Media file is missing from disk")
    return path


def delete_media(
    context: AppContext,
    conn,
    project_id: str,
    media_id: str | None,
    *,
    confirm: Any = None,
) -> dict[str, Any]:
    """Delete one media item via the queued ``media_delete`` task.

    The task performing the delete is itself active, so active tasks for the
    same project other than pending/running media_delete tasks for the same
    media block the operation.  History that cascades from media is counted so
    the caller can show the impact in the task result.
    """
    import json as _json

    get_project(conn, project_id)
    if not media_id:
        raise AppError("VALIDATION_ERROR", "media_id is required")
    if confirm is not True and str(confirm).lower() not in {"1", "true", "yes", "delete"}:
        raise AppError("CONFIRMATION_REQUIRED", "Media deletion must be explicitly confirmed")
    media = get_media(conn, project_id, media_id)
    active = conn.execute(
        "SELECT id, type, status, payload_json FROM tasks WHERE project_id = ? AND status IN ('queued','running','cancelling')",
        (project_id,),
    ).fetchall()
    blockers = []
    for row in active:
        try:
            payload = _json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        if row["type"] == "media_delete" and payload.get("media_id") == media_id:
            continue
        blockers.append({"id": row["id"], "type": row["type"], "status": row["status"]})
    if blockers:
        raise AppError(
            "MEDIA_IN_USE",
            "Media is referenced by active tasks and cannot be deleted",
            details={"blocking_tasks": blockers},
        )
    snapshot_count = conn.execute(
        "SELECT COUNT(*) FROM dubbing_snapshots WHERE media_id = ?", (media_id,)
    ).fetchone()[0]
    if snapshot_count:
        raise AppError(
            "MEDIA_IN_USE",
            "Media is referenced by dubbing snapshots and cannot be deleted",
            details={"snapshot_count": int(snapshot_count)},
        )
    versions = conn.execute(
        "SELECT COUNT(*) FROM transcription_versions WHERE media_id = ?", (media_id,)
    ).fetchone()[0]
    match_reports = conn.execute(
        "SELECT id FROM match_reports WHERE project_id = ? AND media_id = ?",
        (project_id, media_id),
    ).fetchall()
    match_report_ids = [row["id"] for row in match_reports]
    with transaction(conn, immediate=True):
        if match_report_ids:
            placeholders = ",".join("?" for _ in match_report_ids)
            conn.execute(
                f"""
                DELETE FROM artifacts
                 WHERE project_id = ? AND kind IN ('match_report_json', 'match_report_md')
                   AND json_extract(meta_json, '$.match_report_id') IN ({placeholders})
                """,
                [project_id, *match_report_ids],
            )
        # Cascades remove transcription versions, segments, dubbing snapshots,
        # match reports, quality reports and the media row itself.
        conn.execute("DELETE FROM media WHERE id = ? AND project_id = ?", (media_id, project_id))
    media_dir = resolve_under(context.settings.projects_dir, project_id, "media", media_id)
    if media_dir.is_dir():
        shutil.rmtree(media_dir, ignore_errors=True)
    for match_report_id in match_report_ids:
        report_dir = resolve_under(
            context.settings.projects_dir, project_id, "match", match_report_id
        )
        if report_dir.is_dir():
            shutil.rmtree(report_dir, ignore_errors=True)
    return {
        "deleted": True,
        "project_id": project_id,
        "media_id": media_id,
        "original_name": media["original_name"],
        "removed_transcription_versions": int(versions),
        "removed_dubbing_snapshots": int(snapshot_count),
        "removed_match_reports": len(match_report_ids),
    }


def media_audio_path(context: AppContext, media: dict[str, Any]) -> Path:
    """Return/create a canonical 24 kHz mono extraction of media audio."""
    if not media.get("has_audio"):
        raise AppError("NO_AUDIO", "This media has no audio track")
    source = media_source_path(context, media)
    target = resolve_under(
        context.settings.projects_dir,
        media["project_id"],
        "media",
        media["id"],
        "source_audio.wav",
    )
    if target.is_file() and target.stat().st_size > 44:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    context.media.extract_audio_wav(source, target)
    return target
