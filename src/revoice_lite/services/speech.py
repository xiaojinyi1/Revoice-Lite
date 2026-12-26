"""Speech generation service for standalone text-to-speech.

Standalone speech generations accept free-form text, validate it, split it
into engine-sized chunks and stitch the synthesized WAV chunks together with
a short silence between neighbours.  This module holds the pure primitives,
the generation task body and read-only history/audio queries; HTTP routes
live elsewhere.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import wave
from pathlib import Path
from typing import Any, Callable

from ..db import transaction
from ..engines import get_tts_engine
from ..errors import AppError, TaskCancelled
from ..media import ensure_canonical_wav, wav_duration_ms
from ..utils import new_id, resolve_under, sha256_bytes, sha256_file, utcnow
from . import voices as voices_service
from .voices import SUPPORTED_VOICE_LANGUAGES

MAX_SPEECH_CHARS = 10_000
MAX_CHUNK_CHARS = 400
CHUNK_GAP_MS = 150

# Sentence-final punctuation only ends a sentence when followed by whitespace,
# the end of the text, or a non-ASCII character.  This keeps decimal points
# and ASCII abbreviations intact while still splitting CJK text such as
# "第一句。第二句" or "Hello.你好".
_SENTENCE_BREAK = re.compile(r"(?<=[.!?。！？])(?=\s|$|[^\x00-\x7F])|\n+")
# Punctuation a long sentence prefers to break after before falling back to a
# hard cut at the chunk limit.
_SOFT_BREAK_CHARS = frozenset("，,、；;：:")
# Frames read from a chunk per streaming write (about 48 KiB at 24 kHz mono
# 16-bit) so concatenation never loads a whole recording into memory.
_STREAM_FRAMES = 24_000


def validate_speech_text(text: Any) -> str:
    """Return trimmed, newline-normalized speech text or raise ``AppError``."""
    if not isinstance(text, str):
        raise AppError("SPEECH_TEXT_REQUIRED", "Speech text is required")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise AppError("SPEECH_TEXT_REQUIRED", "Speech text is required")
    if len(normalized) > MAX_SPEECH_CHARS:
        raise AppError(
            "SPEECH_TEXT_TOO_LONG",
            f"Speech text must be at most {MAX_SPEECH_CHARS} characters",
        )
    return normalized


def _split_long_piece(piece: str) -> list[str]:
    """Split one over-long sentence piece into chunks of at most 400 chars."""
    pieces: list[str] = []
    remaining = piece
    while len(remaining) > MAX_CHUNK_CHARS:
        head = remaining[:MAX_CHUNK_CHARS]
        cut = 0
        for index in range(len(head) - 1, 0, -1):
            char = head[index]
            if char.isspace() or char in _SOFT_BREAK_CHARS:
                cut = index + 1
                break
        if cut == 0:
            cut = MAX_CHUNK_CHARS
        chunk = remaining[:cut].strip()
        if chunk:
            pieces.append(chunk)
        remaining = remaining[cut:].strip()
    if remaining:
        pieces.append(remaining)
    return pieces


def split_speech_text(text: Any) -> list[str]:
    """Validate and split speech text into ordered, non-empty chunks <= 400 chars."""
    normalized = validate_speech_text(text)
    pieces: list[str] = []
    for raw_piece in _SENTENCE_BREAK.split(normalized):
        piece = raw_piece.strip()
        if not piece:
            continue
        if len(piece) <= MAX_CHUNK_CHARS:
            pieces.append(piece)
        else:
            pieces.extend(_split_long_piece(piece))

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not current:
            current = piece
        elif len(current) + 1 + len(piece) <= MAX_CHUNK_CHARS:
            current += "\n" + piece
        else:
            chunks.append(current)
            current = piece
    if current:
        chunks.append(current)
    return chunks


def concat_wav_chunks(
    chunk_paths: list[Path],
    destination: Path,
    *,
    gap_ms: int = CHUNK_GAP_MS,
) -> None:
    """Stream PCM WAV chunks into one WAV, inserting ``gap_ms`` of silence between them."""
    if not chunk_paths:
        raise AppError("ENGINE_UNAVAILABLE", "TTS engine returned no audio chunks")

    formats: list[tuple[int, int, int]] = []
    for chunk_path in chunk_paths:
        with wave.open(str(chunk_path), "rb") as handle:
            formats.append((handle.getnchannels(), handle.getsampwidth(), handle.getframerate()))
    expected = formats[0]
    if any(fmt != expected for fmt in formats[1:]):
        raise AppError("ENGINE_UNAVAILABLE", "TTS engine returned audio with mismatched format")

    channels, sample_width, framerate = expected
    frame_bytes = channels * sample_width
    gap_frames = int(framerate * gap_ms / 1000)
    gap = b"\x00" * (gap_frames * frame_bytes)

    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(sample_width)
        output.setframerate(framerate)
        for index, chunk_path in enumerate(chunk_paths):
            if index:
                output.writeframesraw(gap)
            with wave.open(str(chunk_path), "rb") as handle:
                while True:
                    data = handle.readframes(_STREAM_FRAMES)
                    if not data:
                        break
                    output.writeframesraw(data)
        output.writeframes(b"")


def _speech_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "voice_id": row["voice_id"],
        "voice_name": row["voice_name"],
        "language": row["language"],
        "text": row["text"],
        "chunk_count": int(row["chunk_count"]),
        "mime_type": row["mime_type"],
        "size_bytes": int(row["size_bytes"]),
        "sha256": row["sha256"],
        "duration_ms": int(row["duration_ms"]),
        "sample_rate": int(row["sample_rate"]),
        "channels": int(row["channels"]),
        "task_id": row["task_id"],
        "created_at": row["created_at"],
        "download_name": f"revoice-speech-{row['id'][:8]}.wav",
    }


def list_speech_generations(
    conn: sqlite3.Connection, *, limit: int = 50
) -> list[dict[str, Any]]:
    """Return newest-first speech history, clamping ``limit`` to 1..200."""
    limit_value = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT * FROM speech_generations ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (limit_value,),
    ).fetchall()
    return [_speech_payload(row) for row in rows]


def get_speech_generation(
    conn: sqlite3.Connection, generation_id: str
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM speech_generations WHERE id = ?", (generation_id,)
    ).fetchone()
    if row is None:
        raise AppError(
            "SPEECH_GENERATION_NOT_FOUND", "Speech generation was not found"
        )
    return _speech_payload(row)


def _audio_not_found() -> AppError:
    return AppError("SPEECH_AUDIO_NOT_FOUND", "Speech audio was not found")


def speech_generation_audio(
    ctx: Any, conn: sqlite3.Connection, generation_id: str
) -> tuple[dict[str, Any], Path]:
    """Return the history payload and verified WAV path for a generation."""
    row = conn.execute(
        "SELECT * FROM speech_generations WHERE id = ?", (generation_id,)
    ).fetchone()
    if row is None:
        raise AppError(
            "SPEECH_GENERATION_NOT_FOUND", "Speech generation was not found"
        )
    payload = _speech_payload(row)
    try:
        path = resolve_under(ctx.settings.data_dir, row["relative_path"])
        path.relative_to(ctx.settings.speech_dir.resolve())
    except (AppError, ValueError):
        raise _audio_not_found() from None
    try:
        if not path.is_file():
            raise _audio_not_found()
        if path.stat().st_size != int(row["size_bytes"]):
            raise _audio_not_found()
        if sha256_file(path) != row["sha256"]:
            raise _audio_not_found()
    except OSError:
        raise _audio_not_found() from None
    return payload, path


def generate_speech(
    ctx: Any,
    conn: sqlite3.Connection,
    *,
    task_id: str,
    voice_id: str,
    text: Any,
    progress: Callable[[int, str], None],
    cancel_check: Callable[[], bool],
) -> dict[str, Any]:
    """Synthesize text into one WAV, persist its history row and clean up on failure."""
    validated_text = validate_speech_text(text)
    chunks = split_speech_text(validated_text)
    voice, reference_path = voices_service.voice_audio_path(
        ctx, conn, voice_id, allow_deleted=False
    )
    language = voice["language"] or "zh-CN"
    if language not in SUPPORTED_VOICE_LANGUAGES:
        raise AppError(
            "UNSUPPORTED_LANGUAGE",
            f"Unsupported TTS language: {language}",
            details={"supported": list(SUPPORTED_VOICE_LANGUAGES)},
        )

    generation_id = new_id()
    relative_path = f"speech/{generation_id}.wav"
    temp_dir = ctx.settings.tmp_dir / f"speech-{task_id}"
    final_tmp = temp_dir / "final.wav"
    final_path = ctx.settings.speech_dir / f"{generation_id}.wav"
    moved = False
    try:
        ctx.settings.speech_dir.mkdir(parents=True, exist_ok=True)
        temp_dir.mkdir(parents=True, exist_ok=True)
        progress(5, "Synthesizing speech")
        engine = get_tts_engine(ctx.settings)
        chunk_paths: list[Path] = []
        for index, chunk in enumerate(chunks):
            if cancel_check():
                raise TaskCancelled()
            chunk_path = temp_dir / f"chunk-{index:03d}.wav"
            try:
                engine.synthesize(
                    chunk,
                    language=language,
                    voice_path=reference_path,
                    output_path=chunk_path,
                    reference_text=voice["reference_text"],
                    use_reference_text=True,
                    cancel_check=cancel_check,
                )
            except (TaskCancelled, AppError):
                raise
            except Exception as exc:
                raise AppError("ENGINE_UNAVAILABLE", f"TTS synthesis failed: {exc}") from exc
            if cancel_check():
                raise TaskCancelled()
            try:
                chunk_duration_ms = ensure_canonical_wav(chunk_path)
            except AppError as exc:
                raise AppError(
                    "ENGINE_UNAVAILABLE", f"TTS engine returned invalid audio: {exc.message}"
                ) from exc
            if chunk_duration_ms <= 0:
                raise AppError("ENGINE_UNAVAILABLE", "TTS engine returned empty audio")
            chunk_paths.append(chunk_path)
            progress(
                5 + int(85 * (index + 1) / len(chunks)), "Synthesizing speech"
            )

        if cancel_check():
            raise TaskCancelled()
        progress(95, "Assembling speech audio")
        concat_wav_chunks(chunk_paths, final_tmp, gap_ms=CHUNK_GAP_MS)
        duration_ms = wav_duration_ms(final_tmp)
        digest = sha256_file(final_tmp)
        size_bytes = final_tmp.stat().st_size

        if cancel_check():
            raise TaskCancelled()
        os.replace(final_tmp, final_path)
        moved = True
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO speech_generations(
                    id, voice_id, voice_name, language, text, text_sha256, chunk_count,
                    relative_path, mime_type, size_bytes, sha256, duration_ms,
                    sample_rate, channels, task_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'audio/wav', ?, ?, ?, 24000, 1, ?, ?)
                """,
                (
                    generation_id,
                    voice_id,
                    voice["name"],
                    language,
                    validated_text,
                    sha256_bytes(validated_text.encode("utf-8")),
                    len(chunks),
                    relative_path,
                    size_bytes,
                    digest,
                    duration_ms,
                    task_id,
                    utcnow(),
                ),
            )
    except BaseException:
        if moved:
            try:
                final_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    return {
        "generation_id": generation_id,
        "voice_id": voice_id,
        "chunk_count": len(chunks),
        "duration_ms": duration_ms,
        "size_bytes": size_bytes,
    }
