"""Engine factory with fake and real adapter modes."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..config import Settings
from .base import (
    ASREngine,
    CancelCheck,
    ProgressCallback,
    SynthesizedAudio,
    TranscriptionResult,
    TranscriptSegment,
    TTSEngine,
)
from .fake import FakeASREngine, FakeTTSEngine


@lru_cache(maxsize=8)
def _cached_fake_asr(delay_ms: int) -> FakeASREngine:
    return FakeASREngine(delay_ms=delay_ms)


@lru_cache(maxsize=8)
def _cached_fake_tts(delay_ms: int) -> FakeTTSEngine:
    return FakeTTSEngine(delay_ms=delay_ms)


def get_asr_engine(settings: Settings) -> ASREngine:
    if settings.engine_mode == "real":
        from .real import FasterWhisperEngine

        return FasterWhisperEngine(settings)
    return _cached_fake_asr(settings.fake_asr_delay_ms)


def get_tts_engine(settings: Settings) -> TTSEngine:
    if settings.engine_mode == "real":
        from .real import Qwen3TTSEngine

        return Qwen3TTSEngine(settings)
    return _cached_fake_tts(settings.fake_tts_delay_ms)


__all__ = [
    "ASREngine",
    "TTSEngine",
    "CancelCheck",
    "ProgressCallback",
    "SynthesizedAudio",
    "TranscriptionResult",
    "TranscriptSegment",
    "FakeASREngine",
    "FakeTTSEngine",
    "get_asr_engine",
    "get_tts_engine",
]
