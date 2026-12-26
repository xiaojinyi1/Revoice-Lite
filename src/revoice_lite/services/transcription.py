"""Transcription versions, segment editing and immutable history."""
from __future__ import annotations

from typing import Any

from ..db import transaction
from ..errors import AppError
from ..engines.base import TranscriptionResult
from ..utils import json_dumps, json_loads, new_id, utcnow
from .projects import get_media, get_project, media_audio_path


def _segment_payload(row: Any, *, is_current: bool) -> dict[str, Any]:
    return {
        "id": row["id"],
        "transcription_version_id": row["transcription_version_id"],
        "idx": row["idx"],
        "start_ms": row["start_ms"],
        "end_ms": row["end_ms"],
        "text": row["text"],
        "translated_text": row["translated_text"],
        "revision": row["revision"],
        "revision_updated_at": row["revision_updated_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "readonly": not is_current,
    }


def _version_payload(conn, row: Any, *, include_segments: bool = True) -> dict[str, Any]:
    version = dict(row)
    media_row = conn.execute("SELECT * FROM media WHERE id = ?", (version["media_id"],)).fetchone()
    media = None
    if media_row:
        media = dict(media_row)
        media["has_video"] = bool(media.get("has_video"))
        media["has_audio"] = bool(media.get("has_audio"))
    version["is_current"] = bool(version["is_current"])
    version["provider_info"] = json_loads(version.pop("provider_info_json", "{}"), {})
    version["media"] = media
    if include_segments:
        rows = conn.execute(
            "SELECT * FROM segments WHERE transcription_version_id = ? ORDER BY idx ASC",
            (version["id"],),
        ).fetchall()
        version["segments"] = [
            _segment_payload(segment, is_current=version["is_current"]) for segment in rows
        ]
    return version


def create_transcription_version(
    conn,
    project_id: str,
    media_id: str,
    result: TranscriptionResult,
) -> dict[str, Any]:
    get_project(conn, project_id)
    media = get_media(conn, project_id, media_id)
    duration_ms = int(media["duration_ms"])
    prepared: list[tuple[int, int, str]] = []
    for segment in result.segments:
        start = max(0, int(segment.start_ms))
        end = min(duration_ms, int(segment.end_ms))
        text = (segment.text or "").strip()
        if not text or end <= start:
            continue
        prepared.append((start, end, text))
    if not prepared:
        raise AppError("NO_SEGMENTS", "Transcription produced no usable segments")
    version_id = new_id()
    now = utcnow()
    with transaction(conn, immediate=True):
        fresh = conn.execute(
            "SELECT id FROM projects WHERE id = ? AND deleted_at IS NULL", (project_id,)
        ).fetchone()
        if not fresh:
            raise AppError("PROJECT_NOT_FOUND", "Project not found")
        current = conn.execute(
            "SELECT COALESCE(MAX(version_no), 0) AS v FROM transcription_versions WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        version_no = int(current["v"]) + 1
        conn.execute(
            "UPDATE transcription_versions SET is_current = 0 WHERE project_id = ? AND is_current = 1",
            (project_id,),
        )
        conn.execute(
            """
            INSERT INTO transcription_versions(
                id, project_id, media_id, version_no, is_current, provider_info_json, language, created_at
            ) VALUES (?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                version_id,
                project_id,
                media_id,
                version_no,
                json_dumps(result.provider_info or {}),
                result.language or None,
                now,
            ),
        )
        for index, (start, end, text) in enumerate(prepared):
            conn.execute(
                """
                INSERT INTO segments(
                    id, transcription_version_id, idx, start_ms, end_ms, text,
                    translated_text, revision, revision_updated_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', 0, NULL, ?, ?)
                """,
                (new_id(), version_id, index, start, end, text, now, now),
            )
    row = conn.execute("SELECT * FROM transcription_versions WHERE id = ?", (version_id,)).fetchone()
    return _version_payload(conn, row)


def get_current_transcription(conn, project_id: str, *, media: dict[str, Any] | None = None) -> dict[str, Any]:
    get_project(conn, project_id)
    if media is None:
        media_rows = conn.execute("SELECT * FROM media WHERE project_id = ? ORDER BY created_at ASC, rowid ASC", (project_id,)).fetchall()
        if not media_rows:
            raise AppError("NO_MEDIA", "Upload media before transcribing")
        media = dict(media_rows[0])
    row = conn.execute(
        "SELECT * FROM transcription_versions WHERE project_id = ? AND is_current = 1",
        (project_id,),
    ).fetchone()
    if not row:
        raise AppError("TRANSCRIPTION_NOT_FOUND", "No current transcription exists")
    return _version_payload(conn, row)


def get_current_for_media(
    conn, project_id: str, media_id: str, *, require_current: bool = True
) -> dict[str, Any]:
    media = get_media(conn, project_id, media_id)
    row = conn.execute(
        "SELECT * FROM transcription_versions WHERE project_id = ? AND media_id = ? ORDER BY version_no DESC LIMIT 1",
        (project_id, media_id),
    ).fetchone()
    if not row:
        raise AppError("TRANSCRIPTION_NOT_FOUND", "No transcription exists for this media")
    if require_current and not row["is_current"]:
        raise AppError("TRANSCRIPTION_NOT_CURRENT", "Only the current transcription version can be used")
    return _version_payload(conn, row) | {"media": media}


def list_transcription_versions(conn, project_id: str) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    rows = conn.execute(
        """
        SELECT tv.*, (SELECT COUNT(*) FROM segments s WHERE s.transcription_version_id = tv.id) AS segment_count
          FROM transcription_versions tv
         WHERE tv.project_id = ?
         ORDER BY tv.version_no DESC
        """,
        (project_id,),
    ).fetchall()
    result = []
    for row in rows:
        payload = _version_payload(conn, row, include_segments=False)
        payload["segment_count"] = int(payload.pop("segment_count"))
        result.append(payload)
    return result


def get_transcription_version(conn, project_id: str, version_id: str) -> dict[str, Any]:
    get_project(conn, project_id)
    row = conn.execute(
        "SELECT * FROM transcription_versions WHERE id = ? AND project_id = ?",
        (version_id, project_id),
    ).fetchone()
    if not row:
        raise AppError("TRANSCRIPTION_NOT_FOUND", "Transcription version not found")
    return _version_payload(conn, row)


def update_segment(
    conn,
    project_id: str,
    segment_id: str,
    *,
    text: str | None = None,
    translated_text: str | None = None,
    expected_revision: int | None = None,
    source: str = "manual",
) -> dict[str, Any]:
    if text is None and translated_text is None:
        raise AppError("VALIDATION_ERROR", "Provide text or translated_text")
    if source not in {"manual", "translation"}:
        raise AppError("VALIDATION_ERROR", "Unsupported revision source")
    for field_name, value in (("text", text), ("translated_text", translated_text)):
        if value is not None:
            if not isinstance(value, str):
                raise AppError("VALIDATION_ERROR", f"{field_name} must be a string")
            if len(value) > 5000:
                raise AppError("VALIDATION_ERROR", f"{field_name} is too long")
    with transaction(conn, immediate=True):
        row = conn.execute(
            """
            SELECT s.*, tv.project_id AS version_project_id, tv.is_current AS version_is_current,
                   tv.version_no AS version_no
              FROM segments s
              JOIN transcription_versions tv ON tv.id = s.transcription_version_id
             WHERE s.id = ?
            """,
            (segment_id,),
        ).fetchone()
        if not row or row["version_project_id"] != project_id:
            raise AppError("SEGMENT_NOT_FOUND", "Segment not found")
        if not row["version_is_current"]:
            raise AppError(
                "HISTORY_READONLY",
                "Segments in historical transcription versions are read-only",
                details={"version_no": row["version_no"]},
            )
        if expected_revision is not None and int(expected_revision) != int(row["revision"]):
            raise AppError(
                "REVISION_CONFLICT",
                "Segment was revised elsewhere; reload and try again",
                details={"current_revision": row["revision"]},
            )
        new_text = row["text"] if text is None else text.strip()
        new_translation = row["translated_text"] if translated_text is None else translated_text.strip()
        now = utcnow()
        new_revision = int(row["revision"]) + 1
        conn.execute(
            """
            UPDATE segments
               SET text = ?, translated_text = ?, revision = ?, revision_updated_at = ?, updated_at = ?
             WHERE id = ?
            """,
            (new_text, new_translation, new_revision, now, now, segment_id),
        )
        conn.execute(
            """
            INSERT INTO segment_revisions(
                id, segment_id, transcription_version_id, project_id, revision_no,
                old_text, new_text, old_translated_text, new_translated_text, source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id(),
                segment_id,
                row["transcription_version_id"],
                project_id,
                new_revision,
                row["text"],
                new_text,
                row["translated_text"],
                new_translation,
                source,
                now,
            ),
        )
        updated = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    return _segment_payload(updated, is_current=True)


def list_segments_for_project(conn, project_id: str) -> list[dict[str, Any]]:
    version = get_current_transcription(conn, project_id)
    return version["segments"]
