"""Batched, validated AI translation of the current transcription version."""
from __future__ import annotations

from typing import Any, Callable

from ..ai import (
    AIClient,
    build_translation_prompts,
    parse_translation_response,
)
from ..db import transaction
from ..errors import AppError, TaskCancelled
from ..utils import new_id, utcnow
from . import providers as providers_service
from . import transcription as transcription_service
from .projects import get_project

TRANSLATION_BATCH_SIZE = 25


def translate_project(
    ctx,
    conn,
    project_id: str,
    *,
    override: bool = False,
    progress: Callable[[int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Translate missing (or all) segments and apply the validated result atomically.

    No segment is updated until every batch has returned a complete, valid and
    fully validated response. Revision conflicts roll the entire update back.
    """
    project = get_project(conn, project_id)
    version = transcription_service.get_current_transcription(conn, project_id)
    provider_info, spec = providers_service.require_bound_provider(ctx, conn, "translation")
    if spec.protocol not in ("openai_responses", "openai_chat"):
        raise AppError(
            "PROVIDER_PROTOCOL_INVALID",
            "The translation role only supports OpenAI-compatible protocols (openai_responses or openai_chat)",
            details={"protocol": spec.protocol, "role": "translation"},
        )
    all_segments = version["segments"]
    selected = [
        segment
        for segment in all_segments
        if override or not str(segment.get("translated_text") or "").strip()
    ]
    result = {
        "provider": {
            "id": provider_info["id"],
            "name": provider_info["name"],
            "protocol": provider_info["protocol"],
            "model": provider_info["model"],
        },
        "transcription_version_id": version["id"],
        "segment_count": len(all_segments),
        "selected_count": len(selected),
        "translated_count": 0,
        "skipped": not selected,
    }
    if not selected:
        if progress:
            progress(100, "All segments already have translations")
        return result

    client = AIClient(spec)
    translations: dict[str, str] = {}
    revisions: dict[str, int] = {}
    batches = [
        selected[index : index + TRANSLATION_BATCH_SIZE]
        for index in range(0, len(selected), TRANSLATION_BATCH_SIZE)
    ]
    for batch_index, batch in enumerate(batches):
        if cancel_check and cancel_check():
            raise TaskCancelled()
        system, user = build_translation_prompts(
            batch,
            source_language=project["source_language"],
            target_language=project["target_language"],
        )
        raw = client.complete_text(system, user, task="translation")
        parsed = parse_translation_response(raw, [segment["id"] for segment in batch])
        translations.update(parsed)
        revisions.update({segment["id"]: int(segment["revision"]) for segment in batch})
        if progress:
            pct = 5 + int(85 * (batch_index + 1) / max(1, len(batches)))
            progress(pct, f"Translated batch {batch_index + 1}/{len(batches)}")

    if cancel_check and cancel_check():
        raise TaskCancelled()
    now = utcnow()
    with transaction(conn, immediate=True):
        current = transcription_service.get_current_transcription(conn, project_id)
        if current["id"] != version["id"]:
            raise AppError(
                "TRANSCRIPTION_NOT_CURRENT",
                "The transcription version changed while translation was running",
            )
        for segment in selected:
            segment_id = segment["id"]
            row = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
            if row is None or row["transcription_version_id"] != version["id"]:
                raise AppError("SEGMENT_NOT_FOUND", "Segment not found")
            if int(row["revision"]) != revisions[segment_id]:
                raise AppError(
                    "REVISION_CONFLICT",
                    "Segment was revised elsewhere while translation was running",
                    details={"segment_id": segment_id, "current_revision": row["revision"]},
                )
            new_text = translations[segment_id]
            new_revision = int(row["revision"]) + 1
            conn.execute(
                """
                UPDATE segments
                   SET translated_text = ?, revision = ?, revision_updated_at = ?, updated_at = ?
                 WHERE id = ?
                """,
                (new_text, new_revision, now, now, segment_id),
            )
            conn.execute(
                """
                INSERT INTO segment_revisions(
                    id, segment_id, transcription_version_id, project_id, revision_no,
                    old_text, new_text, old_translated_text, new_translated_text, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'translation', ?)
                """,
                (
                    new_id(),
                    segment_id,
                    version["id"],
                    project_id,
                    new_revision,
                    row["text"],
                    row["text"],
                    row["translated_text"],
                    new_text,
                    now,
                ),
            )
    result["translated_count"] = len(selected)
    if progress:
        progress(100, "Translation complete")
    return result
