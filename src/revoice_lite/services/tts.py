"""Per-segment TTS synthesis, cache reuse, history and full-track assembly."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..db import transaction
from ..errors import AppError
from ..engines import get_tts_engine
from ..engines.base import CancelCheck
from ..media import ClipPlacement, ensure_canonical_wav, mix_clips_to_wav, wav_duration_ms
from ..utils import (
    json_dumps,
    json_loads,
    new_id,
    resolve_under,
    sha256_bytes,
    sha256_file,
    utcnow,
)
from .artifacts import register_artifact
from .projects import get_project
from .transcription import get_current_transcription
from .voices import SUPPORTED_VOICE_LANGUAGES, require_active_voice, voice_audio_path

SAMPLE_RATE = 24_000
CHANNELS = 1


def _engine_fingerprint(ctx) -> str:
    engine = get_tts_engine(ctx.settings)
    base = str(getattr(engine, "fingerprint", engine.__class__.__name__))
    if ctx.settings.engine_mode == "real":
        return f"real:{base}:{ctx.settings.qwen_tts_model}"
    return f"fake:{base}"


def _generation_payload(row: Any) -> dict[str, Any]:
    payload = dict(row)
    payload["cache_hit"] = bool(payload.get("cache_hit"))
    payload["force"] = bool(payload.get("force"))
    payload["parameters"] = json_loads(payload.pop("parameters_json", "{}"), {})
    return payload


def _tts_parameters(voice: dict[str, Any], use_reference_text: bool) -> str:
    reference = voice.get("reference_text") or ""
    return json_dumps(
        {
            "reference_text_sha256": sha256_bytes(reference.encode("utf-8"))
            if use_reference_text
            else None,
            "use_reference_text": bool(use_reference_text),
            "voice_sha256": voice["sha256"],
        },
        sort_keys=True,
    )


def _cache_key(
    *,
    voice_id: str,
    text_hash: str,
    language: str,
    parameters_json: str,
    fingerprint: str,
) -> str:
    return sha256_bytes(
        json_dumps(
            {
                "voice_id": voice_id,
                "text_hash": text_hash,
                "text_language": language,
                "parameters_json": parameters_json,
                "engine_fingerprint": fingerprint,
            },
            sort_keys=True,
        ).encode("utf-8")
    )


def _resolve_segment(conn, project_id: str, segment_id: str) -> Any:
    row = conn.execute(
        """
        SELECT s.*, tv.project_id AS version_project_id, tv.is_current AS version_is_current,
               tv.media_id AS version_media_id, tv.version_no AS version_no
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
            "TRANSCRIPTION_NOT_CURRENT",
            "Only segments of the current transcription version can be synthesized",
            details={"version_no": row["version_no"]},
        )
    return row


def _resolved_text(segment: Any, *, use_translation: bool) -> str:
    text = segment["translated_text"] if use_translation else segment["text"]
    if not isinstance(text, str):
        text = ""
    if use_translation and not text.strip():
        text = segment["text"] if isinstance(segment["text"], str) else ""
    text = text.strip()
    if not text:
        raise AppError("TTS_TEXT_EMPTY", "Segment has no text to synthesize")
    return text


def _prepare_request(
    ctx,
    conn,
    *,
    project_id: str,
    segment_id: str,
    voice_id: str,
    language: str | None = None,
    use_translation: bool = True,
    use_reference_text: bool = True,
) -> tuple[Any, dict[str, Any], str, str, str, str, str]:
    get_project(conn, project_id)
    segment = _resolve_segment(conn, project_id, segment_id)
    voice = require_active_voice(conn, voice_id)
    resolved_language = language or voice["language"] or "zh-CN"
    if resolved_language not in SUPPORTED_VOICE_LANGUAGES:
        raise AppError(
            "UNSUPPORTED_LANGUAGE",
            "Unsupported TTS language",
            details={"supported": list(SUPPORTED_VOICE_LANGUAGES)},
        )
    text = _resolved_text(segment, use_translation=use_translation)
    text_hash = sha256_bytes(text.encode("utf-8"))
    params = _tts_parameters(voice, bool(use_reference_text))
    fingerprint = _engine_fingerprint(ctx)
    cache_key = _cache_key(
        voice_id=voice_id,
        text_hash=text_hash,
        language=resolved_language,
        parameters_json=params,
        fingerprint=fingerprint,
    )
    return segment, voice, text, text_hash, params, fingerprint, cache_key


def _invalidate_cache_row(conn, row_id: str) -> None:
    with transaction(conn, immediate=True):
        conn.execute(
            """
            UPDATE cache_entries SET status = 'invalid', invalidated_at = ?
             WHERE id = ? AND status = 'active'
            """,
            (utcnow(), row_id),
        )


def _cache_file_matches(ctx, entry: Any) -> Path | None:
    try:
        path = resolve_under(ctx.settings.data_dir, entry["relative_path"])
    except AppError:
        return None
    if not path.is_file():
        return None
    if path.stat().st_size != int(entry["size_bytes"]):
        return None
    if sha256_file(path) != entry["sha256"]:
        return None
    return path


def synthesize_segment(
    ctx,
    conn,
    *,
    project_id: str,
    segment_id: str,
    voice_id: str,
    language: str | None = None,
    use_translation: bool = True,
    use_reference_text: bool = True,
    force: bool = False,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    """Synthesize one segment or reuse its deterministic cache entry."""
    segment, voice, text, text_hash, params, fingerprint, cache_key = _prepare_request(
        ctx,
        conn,
        project_id=project_id,
        segment_id=segment_id,
        voice_id=voice_id,
        language=language,
        use_translation=use_translation,
        use_reference_text=use_reference_text,
    )
    resolved_language = language or voice["language"] or "zh-CN"
    cached = conn.execute(
        """
        SELECT * FROM cache_entries
         WHERE voice_id = ? AND text_hash = ? AND text_language = ?
           AND parameters_json = ? AND engine_fingerprint = ?
        """,
        (voice_id, text_hash, resolved_language, params, fingerprint),
    ).fetchone()
    cache_hit = False
    if cached and not force:
        cached_path = _cache_file_matches(ctx, cached)
        if cached["status"] == "active" and cached_path is not None:
            cache_hit = True
        elif cached["status"] == "active":
            _invalidate_cache_row(conn, cached["id"])

    generation_id = new_id()
    now = utcnow()
    if cache_hit:
        assert cached is not None
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO tts_generations(
                    id, project_id, transcription_version_id, segment_id, voice_id,
                    text_hash, text_snapshot, text_language, parameters_json, cache_key,
                    relative_path, sha256, duration_ms, sample_rate, channels,
                    cache_hit, force, engine_fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
                """,
                (
                    generation_id,
                    project_id,
                    segment["transcription_version_id"],
                    segment_id,
                    voice_id,
                    text_hash,
                    text,
                    resolved_language,
                    params,
                    cache_key,
                    cached["relative_path"],
                    cached["sha256"],
                    cached["duration_ms"],
                    cached["sample_rate"],
                    cached["channels"],
                    fingerprint,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM tts_generations WHERE id = ?", (generation_id,)).fetchone()
        return _generation_payload(row)

    _, voice_path = voice_audio_path(ctx, conn, voice_id)
    cache_dir = resolve_under(ctx.settings.data_dir, "cache", "tts", cache_key[:2])
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = ctx.settings.tmp_dir / f"tts-{generation_id}.wav"
    final_path = cache_dir / f"{cache_key}_{generation_id[:8]}.wav"
    ctx.settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    engine = get_tts_engine(ctx.settings)
    try:
        try:
            synthesized = engine.synthesize(
                text,
                language=resolved_language,
                voice_path=voice_path,
                output_path=temporary,
                reference_text=voice.get("reference_text") if use_reference_text else None,
                use_reference_text=bool(use_reference_text),
                cancel_check=cancel_check,
            )
        except AppError:
            raise
        except Exception as exc:
            raise AppError("ENGINE_UNAVAILABLE", f"TTS synthesis failed: {exc}") from exc
        try:
            duration_ms = ensure_canonical_wav(temporary)
        except AppError as exc:
            raise AppError("ENGINE_UNAVAILABLE", f"TTS engine returned invalid audio: {exc.message}") from exc
        if duration_ms <= 0:
            raise AppError("ENGINE_UNAVAILABLE", "TTS engine returned empty audio")
        os.replace(temporary, final_path)
        size_bytes = final_path.stat().st_size
        digest = sha256_file(final_path)
        relative_path = ctx.relative(final_path)
        with transaction(conn, immediate=True):
            existing = conn.execute(
                """
                SELECT id FROM cache_entries
                 WHERE voice_id = ? AND text_hash = ? AND text_language = ?
                   AND parameters_json = ? AND engine_fingerprint = ?
                   AND status = 'active'
                """,
                (voice_id, text_hash, resolved_language, params, fingerprint),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE cache_entries
                       SET relative_path = ?, mime_type = 'audio/wav', sha256 = ?,
                           duration_ms = ?, size_bytes = ?, sample_rate = 24000,
                           channels = 1, status = 'active', invalidated_at = NULL,
                           created_at = ?
                     WHERE id = ?
                    """,
                    (relative_path, digest, duration_ms, size_bytes, now, existing["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cache_entries(
                        id, voice_id, text_hash, text_language, parameters_json,
                        engine_fingerprint, relative_path, mime_type, sha256,
                        duration_ms, size_bytes, sample_rate, channels, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'audio/wav', ?, ?, ?, 24000, 1, 'active', ?)
                    """,
                    (
                        new_id(),
                        voice_id,
                        text_hash,
                        resolved_language,
                        params,
                        fingerprint,
                        relative_path,
                        digest,
                        duration_ms,
                        size_bytes,
                        now,
                    ),
                )
            conn.execute(
                """
                INSERT INTO tts_generations(
                    id, project_id, transcription_version_id, segment_id, voice_id,
                    text_hash, text_snapshot, text_language, parameters_json, cache_key,
                    relative_path, sha256, duration_ms, sample_rate, channels,
                    cache_hit, force, engine_fingerprint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    generation_id,
                    project_id,
                    segment["transcription_version_id"],
                    segment_id,
                    voice_id,
                    text_hash,
                    text,
                    resolved_language,
                    params,
                    cache_key,
                    relative_path,
                    digest,
                    duration_ms,
                    SAMPLE_RATE,
                    CHANNELS,
                    1 if force else 0,
                    fingerprint,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM tts_generations WHERE id = ?", (generation_id,)).fetchone()
        return _generation_payload(row)
    finally:
        temporary.unlink(missing_ok=True)


def get_segment_audio(
    ctx,
    conn,
    *,
    project_id: str,
    segment_id: str,
    voice_id: str | None = None,
    generation_id: str | None = None,
) -> tuple[dict[str, Any], Path]:
    get_project(conn, project_id)
    if generation_id:
        row = conn.execute(
            "SELECT * FROM tts_generations WHERE id = ? AND project_id = ? AND segment_id = ?",
            (generation_id, project_id, segment_id),
        ).fetchone()
    elif voice_id:
        row = conn.execute(
            """
            SELECT * FROM tts_generations
             WHERE project_id = ? AND segment_id = ? AND voice_id = ?
             ORDER BY created_at DESC, rowid DESC LIMIT 1
            """,
            (project_id, segment_id, voice_id),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT * FROM tts_generations
             WHERE project_id = ? AND segment_id = ?
             ORDER BY created_at DESC, rowid DESC LIMIT 1
            """,
            (project_id, segment_id),
        ).fetchone()
    if not row:
        raise AppError("TTS_NOT_GENERATED", "No TTS generation exists for this segment")
    path = resolve_under(ctx.settings.data_dir, row["relative_path"])
    if not path.is_file():
        raise AppError("ARTIFACT_NOT_FOUND", "Generated segment audio is missing")
    if sha256_file(path) != row["sha256"]:
        raise AppError(
            "ARTIFACT_CORRUPT",
            "Generated segment audio no longer matches its recorded checksum",
            details={"generation_id": row["id"]},
        )
    return _generation_payload(row), path


def list_tts_history(
    conn,
    project_id: str,
    *,
    segment_id: str | None = None,
    voice_id: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    clauses = ["g.project_id = ?"]
    params: list[Any] = [project_id]
    if segment_id:
        clauses.append("g.segment_id = ?")
        params.append(segment_id)
    if voice_id:
        clauses.append("g.voice_id = ?")
        params.append(voice_id)
    limit_value = max(1, min(int(limit), 2000))
    rows = conn.execute(
        f"""
        SELECT g.*, s.idx AS segment_idx, v.name AS voice_name
          FROM tts_generations g
          JOIN segments s ON s.id = g.segment_id
          JOIN voice_profiles v ON v.id = g.voice_id
         WHERE {' AND '.join(clauses)}
         ORDER BY g.created_at DESC, g.rowid DESC
         LIMIT ?
        """,
        (*params, limit_value),
    ).fetchall()
    return [_generation_payload(row) for row in rows]


def assemble_track(
    ctx,
    conn,
    *,
    project_id: str,
    voice_id: str,
    language: str | None = None,
    use_translation: bool = True,
    use_reference_text: bool = True,
) -> dict[str, Any]:
    """Place the latest generated audio for every current segment on the timeline."""
    get_project(conn, project_id)
    version = get_current_transcription(conn, project_id)
    voice = require_active_voice(conn, voice_id)
    resolved_language = language or voice["language"] or "zh-CN"
    if resolved_language not in SUPPORTED_VOICE_LANGUAGES:
        raise AppError("UNSUPPORTED_LANGUAGE", "Unsupported TTS language")
    params = _tts_parameters(voice, bool(use_reference_text))
    fingerprint = _engine_fingerprint(ctx)
    missing: list[int] = []
    clips: list[ClipPlacement] = []
    generation_ids: list[str] = []
    for segment in version["segments"]:
        text = _resolved_text(segment, use_translation=use_translation)
        text_hash = sha256_bytes(text.encode("utf-8"))
        row = conn.execute(
            """
            SELECT * FROM tts_generations
             WHERE project_id = ? AND segment_id = ? AND voice_id = ?
               AND text_hash = ? AND text_language = ? AND parameters_json = ?
               AND engine_fingerprint = ?
             ORDER BY created_at DESC, rowid DESC LIMIT 1
            """,
            (
                project_id,
                segment["id"],
                voice_id,
                text_hash,
                resolved_language,
                params,
                fingerprint,
            ),
        ).fetchone()
        if not row:
            missing.append(int(segment["idx"]))
            continue
        path = resolve_under(ctx.settings.data_dir, row["relative_path"])
        if not path.is_file() or sha256_file(path) != row["sha256"]:
            raise AppError(
                "ARTIFACT_CORRUPT",
                "Generated segment audio is missing or corrupt",
                details={"generation_id": row["id"], "segment_idx": segment["idx"]},
            )
        clips.append(ClipPlacement(path=path, start_ms=int(segment["start_ms"])))
        generation_ids.append(row["id"])
    if missing:
        raise AppError(
            "TTS_NOT_GENERATED",
            "Some segments have no matching generated audio; synthesize them first",
            details={"missing_segment_indices": missing},
        )
    media_row = conn.execute(
        "SELECT duration_ms FROM media WHERE id = ?", (version["media_id"],)
    ).fetchone()
    total_ms = int(media_row["duration_ms"]) if media_row else 0
    if total_ms <= 0:
        total_ms = max((segment["end_ms"] for segment in version["segments"]), default=0)
    if total_ms <= 0:
        raise AppError("NO_SEGMENTS", "No segments available for track assembly")
    target_dir = resolve_under(ctx.settings.projects_dir, project_id, "tts")
    target_dir.mkdir(parents=True, exist_ok=True)
    track_id = new_id()
    target = target_dir / f"track_{track_id[:12]}.wav"
    temporary = target_dir / f".track_{track_id}.tmp.wav"
    try:
        mix_clips_to_wav(clips, total_ms, temporary)
        duration_ms = wav_duration_ms(temporary)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    artifact = register_artifact(
        ctx,
        conn,
        project_id=project_id,
        kind="tts_track",
        path=target,
        mime_type="audio/wav",
        meta={
            "voice_id": voice_id,
            "language": resolved_language,
            "transcription_version_id": version["id"],
            "use_translation": bool(use_translation),
            "use_reference_text": bool(use_reference_text),
            "segment_count": len(clips),
            "generation_ids": generation_ids,
            "duration_ms": duration_ms,
            "export_filename": f"tts_track_{project_id[:8]}.wav",
        },
    )
    return {"artifact": artifact, "duration_ms": duration_ms, "segment_count": len(clips)}
