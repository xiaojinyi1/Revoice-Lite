"""Global voice profiles: consent, validation, normalisation and soft deletion."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..db import transaction
from ..errors import AppError
from ..media import read_pcm16, rms_normalised
from ..utils import new_id, resolve_under, sanitize_filename, sha256_file, utcnow

SUPPORTED_VOICE_LANGUAGES = ("zh-CN", "en", "ja")
MAX_VOICE_AUDIO_BYTES = 50 * 1024 * 1024
MAX_NAME_LENGTH = 120
MAX_REFERENCE_TEXT_LENGTH = 1000
MAX_DESCRIPTION_LENGTH = 2000
MIN_DURATION_MS = 3000
MAX_DURATION_MS = 30000
SILENCE_RMS_THRESHOLD = 0.002
ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm"}
CONSENT_VERSION = "v1"
CONSENT_TEXT = (
    "I confirm that I have the right to use this recording and that the speaker has "
    "consented to voice cloning and synthesis with this voice."
)


def _voice_payload(row: Any) -> dict[str, Any]:
    payload = dict(row)
    payload["deleted"] = payload.get("deleted_at") is not None
    return payload


def _validate_text_fields(
    name: str,
    reference_text: str,
    language: str,
    description: str,
) -> tuple[str, str, str, str]:
    if not isinstance(name, str) or not name.strip():
        raise AppError("VOICE_NAME_REQUIRED", "Voice name is required")
    clean_name = name.strip()
    if len(clean_name) > MAX_NAME_LENGTH:
        raise AppError("VALIDATION_ERROR", f"Voice name must be at most {MAX_NAME_LENGTH} characters")
    if language not in SUPPORTED_VOICE_LANGUAGES:
        raise AppError(
            "UNSUPPORTED_LANGUAGE",
            "Unsupported voice language",
            details={"supported": list(SUPPORTED_VOICE_LANGUAGES)},
        )
    if not isinstance(reference_text, str) or not reference_text.strip():
        raise AppError("VOICE_TEXT_REQUIRED", "Reference text is required")
    clean_reference = reference_text.strip()
    if len(clean_reference) > MAX_REFERENCE_TEXT_LENGTH:
        raise AppError(
            "VALIDATION_ERROR",
            f"Reference text must be at most {MAX_REFERENCE_TEXT_LENGTH} characters",
        )
    if not isinstance(description, str):
        raise AppError("VALIDATION_ERROR", "Description must be a string")
    clean_description = description.strip()
    if len(clean_description) > MAX_DESCRIPTION_LENGTH:
        raise AppError("VALIDATION_ERROR", "Description is too long")
    return clean_name, clean_reference, language, clean_description


def create_voice(
    ctx,
    conn,
    *,
    display_name: str,
    language: str,
    reference_text: str,
    consent_confirmed: bool,
    description: str = "",
    consent_version: str = CONSENT_VERSION,
    filename: str,
    data: bytes,
) -> dict[str, Any]:
    """Validate, normalise and persist a global voice profile."""
    if consent_confirmed is not True:
        raise AppError("CONSENT_REQUIRED", "Explicit speaker consent is required before creating a voice")
    name, ref_text, lang, desc = _validate_text_fields(
        display_name, reference_text, language, description
    )
    if not isinstance(filename, str) or not filename:
        raise AppError("VOICE_AUDIO_INVALID", "A reference audio filename is required")
    safe_name = sanitize_filename(filename, "reference")
    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_AUDIO_EXTENSIONS:
        raise AppError(
            "VOICE_AUDIO_INVALID",
            "Unsupported reference audio format",
            details={"allowed": sorted(ALLOWED_AUDIO_EXTENSIONS)},
        )
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise AppError("VOICE_AUDIO_INVALID", "Reference audio file is empty")
    if len(data) > MAX_VOICE_AUDIO_BYTES:
        raise AppError(
            "MEDIA_TOO_LARGE",
            "Reference audio exceeds the 50 MB limit",
            details={"maximum_bytes": MAX_VOICE_AUDIO_BYTES},
        )

    voice_id = new_id()
    now = utcnow()
    settings = ctx.settings
    voices_dir = settings.voices_dir
    voices_dir.mkdir(parents=True, exist_ok=True)
    voice_dir = resolve_under(voices_dir, voice_id)
    source_tmp = voices_dir / f".upload-{voice_id}{extension}"
    normalized_tmp = voices_dir / f".normalized-{voice_id}.wav"
    final_path = resolve_under(voice_dir, "reference.wav")
    clean_version = (consent_version or CONSENT_VERSION).strip()[:32] or CONSENT_VERSION

    try:
        source_tmp.write_bytes(bytes(data))
        try:
            info = ctx.media.probe(source_tmp)
        except AppError as exc:
            raise AppError("VOICE_AUDIO_INVALID", f"Reference audio could not be read: {exc.message}") from exc
        if not info.get("has_audio"):
            raise AppError("VOICE_AUDIO_INVALID", "Reference file does not contain an audio stream")
        duration_ms = int(info.get("duration_ms") or 0)
        if duration_ms < MIN_DURATION_MS:
            raise AppError(
                "VOICE_TOO_SHORT",
                "Reference audio must be at least 3 seconds long",
                details={"duration_ms": duration_ms, "minimum_ms": MIN_DURATION_MS},
            )
        if duration_ms > MAX_DURATION_MS:
            raise AppError(
                "VOICE_TOO_LONG",
                "Reference audio must be at most 30 seconds long",
                details={"duration_ms": duration_ms, "maximum_ms": MAX_DURATION_MS},
            )
        try:
            canonical_duration = ctx.media.convert_reference_wav(
                source_tmp,
                normalized_tmp,
                source_duration_ms=duration_ms,
            )
        except AppError as exc:
            if exc.code in {"VOICE_TOO_SHORT", "VOICE_TOO_LONG"}:
                raise
            raise AppError("VOICE_AUDIO_INVALID", f"Reference audio conversion failed: {exc.message}") from exc
        try:
            rate, channels, samples = read_pcm16(normalized_tmp)
        except AppError as exc:
            raise AppError("VOICE_AUDIO_INVALID", f"Normalised audio is unreadable: {exc.message}") from exc
        if rate != 24000 or channels != 1:
            raise AppError("VOICE_AUDIO_INVALID", "Normalised reference audio is not 24 kHz mono")
        if rms_normalised(samples) < SILENCE_RMS_THRESHOLD:
            raise AppError("VOICE_SILENT", "Reference audio is silent")

        voice_dir.mkdir(parents=True, exist_ok=True)
        os.replace(normalized_tmp, final_path)
        size_bytes = final_path.stat().st_size
        digest = sha256_file(final_path)
        relative_path = ctx.relative(final_path)
        consent_at = utcnow()
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO voice_profiles(
                    id, name, language, description, reference_text, relative_path, mime_type,
                    size_bytes, sha256, duration_ms, sample_rate, channels,
                    consent_version, consent_text, consent_accepted_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'audio/wav', ?, ?, ?, 24000, 1, ?, ?, ?, ?, ?)
                """,
                (
                    voice_id,
                    name,
                    lang,
                    desc,
                    ref_text,
                    relative_path,
                    size_bytes,
                    digest,
                    canonical_duration,
                    clean_version,
                    CONSENT_TEXT,
                    consent_at,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM voice_profiles WHERE id = ?", (voice_id,)).fetchone()
        return _voice_payload(row)
    except BaseException:
        try:
            if final_path.exists() and not conn.execute(
                "SELECT 1 FROM voice_profiles WHERE id = ?", (voice_id,)
            ).fetchone():
                final_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    finally:
        source_tmp.unlink(missing_ok=True)
        normalized_tmp.unlink(missing_ok=True)


def list_voices(conn, *, include_deleted: bool = False) -> list[dict[str, Any]]:
    if include_deleted:
        rows = conn.execute("SELECT * FROM voice_profiles ORDER BY created_at DESC, id DESC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM voice_profiles WHERE deleted_at IS NULL ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [_voice_payload(row) for row in rows]


def get_voice(conn, voice_id: str, *, include_deleted: bool = True) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM voice_profiles WHERE id = ?", (voice_id,)).fetchone()
    if not row:
        raise AppError("VOICE_NOT_FOUND", "Voice profile not found")
    payload = _voice_payload(row)
    if payload["deleted"] and not include_deleted:
        raise AppError("VOICE_DELETED", "Voice profile has been deleted")
    return payload


def require_active_voice(conn, voice_id: str) -> dict[str, Any]:
    voice = get_voice(conn, voice_id, include_deleted=True)
    if voice["deleted"]:
        raise AppError("VOICE_DELETED", "Voice profile has been deleted")
    return voice


def update_voice(
    conn,
    voice_id: str,
    *,
    display_name: str | None = None,
    description: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    with transaction(conn, immediate=True):
        voice = require_active_voice(conn, voice_id)
        name = voice["name"]
        desc = voice["description"]
        lang = voice["language"]
        if display_name is not None:
            if not isinstance(display_name, str) or not display_name.strip():
                raise AppError("VOICE_NAME_REQUIRED", "Voice name is required")
            name = display_name.strip()
            if len(name) > MAX_NAME_LENGTH:
                raise AppError("VALIDATION_ERROR", "Voice name is too long")
        if description is not None:
            if not isinstance(description, str):
                raise AppError("VALIDATION_ERROR", "Description must be a string")
            desc = description.strip()
            if len(desc) > MAX_DESCRIPTION_LENGTH:
                raise AppError("VALIDATION_ERROR", "Description is too long")
        if language is not None:
            if language not in SUPPORTED_VOICE_LANGUAGES:
                raise AppError("UNSUPPORTED_LANGUAGE", "Unsupported voice language")
            lang = language
        conn.execute(
            """
            UPDATE voice_profiles SET name = ?, description = ?, language = ?, updated_at = ?
             WHERE id = ?
            """,
            (name, desc, lang, utcnow(), voice_id),
        )
        row = conn.execute("SELECT * FROM voice_profiles WHERE id = ?", (voice_id,)).fetchone()
    return _voice_payload(row)


def soft_delete_voice(conn, voice_id: str) -> dict[str, Any]:
    with transaction(conn, immediate=True):
        voice = require_active_voice(conn, voice_id)
        now = utcnow()
        conn.execute(
            "UPDATE voice_profiles SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, voice_id),
        )
        row = conn.execute("SELECT * FROM voice_profiles WHERE id = ?", (voice_id,)).fetchone()
    return _voice_payload(row)


def voice_audio_path(ctx, conn, voice_id: str, *, allow_deleted: bool = False) -> tuple[dict[str, Any], Path]:
    voice = get_voice(conn, voice_id, include_deleted=allow_deleted)
    if voice["deleted"] and not allow_deleted:
        raise AppError("VOICE_DELETED", "Voice profile has been deleted")
    path = resolve_under(ctx.settings.data_dir, voice["relative_path"])
    if not path.is_file():
        raise AppError("VOICE_AUDIO_INVALID", "Reference audio file is missing")
    return voice, path


def list_segment_revisions(conn, project_id: str, segment_id: str | None = None) -> list[dict[str, Any]]:
    if segment_id:
        rows = conn.execute(
            "SELECT * FROM segment_revisions WHERE project_id = ? AND segment_id = ? ORDER BY created_at ASC",
            (project_id, segment_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM segment_revisions WHERE project_id = ? ORDER BY created_at ASC, id ASC",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]
