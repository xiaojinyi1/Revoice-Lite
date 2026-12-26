"""Segment-level dubbing: timing fit, timeline mix, video mux and snapshots."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from ..db import transaction
from ..errors import AppError, TaskCancelled
from ..media import (
    FFmpegError,
    mix_clips_to_wav,
    read_pcm16,
    read_wav_comment,
    write_pcm16,
    write_wav_comment,
    wav_duration_ms,
)
from ..media import ClipPlacement
from ..subtitles import to_srt
from ..utils import json_dumps, json_loads, new_id, resolve_under, utcnow
from . import artifacts as artifacts_service
from . import transcription as transcription_service
from . import tts as tts_service
from . import voices as voices_service
from .projects import get_media, get_project, list_media, media_audio_path, media_source_path
from ..engines import get_tts_engine


def _decode_snapshot(row: Any) -> dict[str, Any]:
    payload = dict(row)
    payload["segments"] = json_loads(payload.pop("segments_json", "[]"), [])
    return payload


def snapshot_payload(conn, row: Any) -> dict[str, Any]:
    payload = _decode_snapshot(row)
    return payload


def get_snapshot(conn, project_id: str, snapshot_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM dubbing_snapshots WHERE id = ? AND project_id = ?",
        (snapshot_id, project_id),
    ).fetchone()
    if row is None:
        raise AppError("SNAPSHOT_NOT_FOUND", "Dubbing snapshot was not found")
    return snapshot_payload(conn, row)


def list_snapshots(conn, project_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM dubbing_snapshots WHERE project_id = ? ORDER BY created_at DESC, rowid DESC",
        (project_id,),
    ).fetchall()
    return [_decode_snapshot(row) for row in rows]


def latest_snapshot_row(conn, project_id: str, snapshot_id: str | None = None):
    if snapshot_id:
        row = conn.execute(
            "SELECT * FROM dubbing_snapshots WHERE id = ? AND project_id = ?",
            (snapshot_id, project_id),
        ).fetchone()
        if row is None:
            raise AppError("SNAPSHOT_NOT_FOUND", "Dubbing snapshot was not found")
        return row
    row = conn.execute(
        "SELECT * FROM dubbing_snapshots WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (project_id,),
    ).fetchone()
    if row is None:
        raise AppError("NO_DUBBING_SNAPSHOT", "Dub the project before running quality checks")
    return row


def _segment_hash_input(segment: dict[str, Any], use_translation: bool, voice_language: str) -> str:
    return "translation" if use_translation else "source"


def _fit_audio(
    ctx,
    source: Path,
    destination: Path,
    *,
    slot_ms: int,
    max_speed: float,
) -> tuple[int, float, bool, str]:
    """Fit one synthesized clip into its target slot.

    If the clip is longer than its slot it is time-stretched (pitch-preserving
    ffmpeg ``atempo``) up to ``max_speed``. Anything still too long is truncated
    at the slot boundary and returned with ``truncated=True`` and a warning.
    """
    duration_ms = wav_duration_ms(source)
    comment = read_wav_comment(source)
    speed = 1.0
    working = source
    if slot_ms <= 0:
        raise AppError("VALIDATION_ERROR", "Segment slot must be positive")
    if duration_ms > slot_ms:
        speed = min(max_speed, duration_ms / slot_ms)
        if speed > 1.0001:
            stretched = destination.with_suffix(".speed.wav")
            try:
                ctx.media.run_ffmpeg(
                    [
                        "-y",
                        "-i",
                        str(source),
                        "-filter:a",
                        f"atempo={speed:.6f}",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-c:a",
                        "pcm_s16le",
                        str(stretched),
                    ]
                )
            except FFmpegError as exc:
                raise AppError("ENGINE_UNAVAILABLE", "Audio time stretching failed", details={"ffmpeg": str(exc)[:600]}) from exc
            working = stretched
    rate, channels, samples = read_pcm16(working)
    truncated = False
    max_frames = int(round(slot_ms * rate / 1000.0))
    if len(samples) > max_frames:
        samples = samples[:max_frames]
        truncated = True
    write_pcm16(destination, rate, channels, samples)
    if comment:
        write_wav_comment(destination, comment)
    if working != source:
        working.unlink(missing_ok=True)
    final_ms = wav_duration_ms(destination)
    warning = ""
    if truncated:
        warning = "Audio exceeded the time slot after maximum speed adjustment and was truncated"
    return final_ms, round(speed, 4), truncated, warning


def _select_media(ctx, conn, project_id: str, media_id: str | None) -> dict[str, Any]:
    if media_id:
        media = get_media(conn, project_id, media_id)
    else:
        medias = list_media(conn, project_id)
        if not medias:
            raise AppError("NO_MEDIA", "Upload media before dubbing")
        media = min(medias, key=lambda item: (item["created_at"], item["id"]))
    if not media.get("has_video"):
        raise AppError("NOT_VIDEO_MEDIA", "Dubbing requires a video input")
    if not media.get("has_audio"):
        raise AppError("NO_AUDIO", "Dubbing requires the source video to contain an audio track for quality checks")
    return media


def dub_project(
    ctx,
    conn,
    project_id: str,
    *,
    voice_id: str,
    use_translation: bool = True,
    use_reference_text: bool = True,
    media_id: str | None = None,
    qa_focus: str | None = None,
    auto_quality: bool = False,
    progress: Callable[[int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    project = get_project(conn, project_id)
    voice = voices_service.require_active_voice(conn, voice_id)
    media = _select_media(ctx, conn, project_id, media_id)
    version = transcription_service.get_current_for_media(conn, project_id, media["id"])
    segments = version["segments"]
    if not segments:
        raise AppError("NO_SEGMENTS", "The current transcription has no segments")
    tts_language = project["target_language"] if use_translation else voice["language"]
    snapshot_id = new_id()
    snapshot_dir = resolve_under(ctx.settings.projects_dir, project_id, "dub", snapshot_id)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_segments: list[dict[str, Any]] = []
    clips: list[ClipPlacement] = []
    warnings: list[dict[str, Any]] = []
    total = len(segments)
    for index, segment in enumerate(segments):
        if cancel_check and cancel_check():
            raise TaskCancelled()
        resolved_text = str(
            (segment.get("translated_text") if use_translation else segment.get("text")) or ""
        ).strip()
        if not resolved_text:
            resolved_text = str(segment.get("text") or "").strip()
        if not resolved_text:
            raise AppError("TTS_TEXT_EMPTY", "Segment has no text to synthesize", details={"segment_idx": segment["idx"]})
        generation = tts_service.synthesize_segment(
            ctx,
            conn,
            project_id=project_id,
            segment_id=segment["id"],
            voice_id=voice_id,
            language=tts_language,
            use_translation=use_translation,
            use_reference_text=use_reference_text,
            cancel_check=cancel_check,
        )
        source_audio = resolve_under(ctx.settings.data_dir, generation["relative_path"])
        slot_ms = int(segment["end_ms"]) - int(segment["start_ms"])
        target = snapshot_dir / f"segment_{int(segment['idx']):04d}.wav"
        fitted_ms, speed, truncated, warning = _fit_audio(
            ctx,
            source_audio,
            target,
            slot_ms=slot_ms,
            max_speed=float(ctx.settings.max_dub_speed),
        )
        clips.append(ClipPlacement(path=target, start_ms=int(segment["start_ms"])))
        record = {
            "id": segment["id"],
            "idx": int(segment["idx"]),
            "start_ms": int(segment["start_ms"]),
            "end_ms": int(segment["end_ms"]),
            "text": str(segment.get("text") or ""),
            "translated_text": str(segment.get("translated_text") or ""),
            "tts_text": resolved_text,
            "voice_id": voice_id,
            "language": tts_language,
            "use_translation": bool(use_translation),
            "use_reference_text": bool(use_reference_text),
            "generation_id": generation["id"],
            "generation_path": generation["relative_path"],
            "audio_path": ctx.relative(target),
            "source_duration_ms": int(generation["duration_ms"]),
            "duration_ms": fitted_ms,
            "target_duration_ms": slot_ms,
            "speed": speed,
            "truncated": truncated,
            "warning": warning,
        }
        snapshot_segments.append(record)
        if warning:
            warnings.append({"segment_id": segment["id"], "idx": int(segment["idx"]), "message": warning})
        if progress:
            progress(5 + int(55 * (index + 1) / max(1, total)), f"Synthesized segment {index + 1}/{total}")

    if cancel_check and cancel_check():
        raise TaskCancelled()
    if progress:
        progress(65, "Mixing dubbing timeline")
    track_path = snapshot_dir / "dub_track.wav"
    mix_clips_to_wav(clips, int(media["duration_ms"]), track_path)
    if cancel_check and cancel_check():
        raise TaskCancelled()
    if progress:
        progress(75, "Muxing dubbed video")
    source_path = media_source_path(ctx, media)
    video_path = snapshot_dir / "dubbed.mp4"
    ctx.media.mux_video_with_audio(source_path, track_path, video_path, duration_ms=int(media["duration_ms"]))
    subtitle_path = snapshot_dir / "dubbed_zh.srt"
    subtitle_path.write_text(
        to_srt(snapshot_segments, content="source"),
        encoding="utf-8",
    )
    now = utcnow()
    with transaction(conn, immediate=True):
        conn.execute(
            """
            INSERT INTO dubbing_snapshots(id, project_id, media_id, transcription_version_id, segments_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (snapshot_id, project_id, media["id"], version["id"], json_dumps(snapshot_segments), now),
        )
    snapshot = get_snapshot(conn, project_id, snapshot_id)
    meta = {
        "snapshot_id": snapshot_id,
        "media_id": media["id"],
        "transcription_version_id": version["id"],
        "voice_id": voice_id,
        "use_translation": bool(use_translation),
        "use_reference_text": bool(use_reference_text),
        "segment_count": len(snapshot_segments),
        "duration_ms": int(media["duration_ms"]),
        "truncated_segments": [item["idx"] for item in warnings],
        "warnings": warnings,
        "export_filename": f"dubbed_{project_id[:8]}.mp4",
    }
    video_artifact = artifacts_service.register_artifact(
        ctx,
        conn,
        project_id=project_id,
        kind="dubbed_video",
        path=video_path,
        mime_type="video/mp4",
        meta=meta,
        task_id=task_id,
    )
    subtitle_artifact = artifacts_service.register_artifact(
        ctx,
        conn,
        project_id=project_id,
        kind="dub_subtitles",
        path=subtitle_path,
        mime_type="application/x-subrip",
        meta={
            **meta,
            "format": "srt",
            "export_filename": f"dubbed_{project_id[:8]}.srt",
        },
        task_id=task_id,
    )
    track_artifact = artifacts_service.register_artifact(
        ctx,
        conn,
        project_id=project_id,
        kind="dub_track",
        path=track_path,
        mime_type="audio/wav",
        meta={**meta, "export_filename": f"dub_track_{project_id[:8]}.wav"},
        task_id=task_id,
    )
    if progress:
        progress(95, "Dubbing finished")
    return {
        "snapshot": snapshot,
        "snapshot_id": snapshot_id,
        "artifacts": {
            "video": video_artifact,
            "subtitles": subtitle_artifact,
            "track": track_artifact,
        },
        "segment_count": len(snapshot_segments),
        "duration_ms": int(media["duration_ms"]),
        "truncated_count": len(warnings),
        "warnings": warnings,
        "qa_focus": qa_focus or "",
        "auto_quality": bool(auto_quality),
    }
