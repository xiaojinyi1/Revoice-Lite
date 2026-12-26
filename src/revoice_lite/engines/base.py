"""Pluggable local ASR/TTS engine interfaces."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol


@dataclass
class TranscriptSegment:
    start_ms: int
    end_ms: int
    text: str


@dataclass
class TranscriptionResult:
    segments: list[TranscriptSegment]
    language: str
    provider_info: dict[str, Any] = field(default_factory=dict)


@dataclass
class SynthesizedAudio:
    path: Path
    duration_ms: int
    sample_rate: int
    channels: int
    engine_fingerprint: str


ProgressCallback = Callable[[int], None]
CancelCheck = Callable[[], bool]


class ASREngine(Protocol):
    def transcribe(
        self,
        media_path: str | Path,
        *,
        language: str | None = None,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> TranscriptionResult: ...


class TTSEngine(Protocol):
    fingerprint: str

    def synthesize(
        self,
        text: str,
        *,
        language: str,
        voice_path: str | Path,
        output_path: str | Path,
        reference_text: str | None = None,
        use_reference_text: bool = True,
        cancel_event: threading.Event | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> SynthesizedAudio: ...
