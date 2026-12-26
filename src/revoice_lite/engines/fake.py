"""Deterministic fake engines for automated tests and UI development."""
from __future__ import annotations

import array
import hashlib
import math
import re
import threading
import time
from pathlib import Path

from ..errors import TaskCancelled
from ..media import (
    CANONICAL_CHANNELS,
    CANONICAL_SAMPLE_RATE,
    read_wav_comment,
    wav_duration_ms,
    write_pcm16,
    write_wav_comment,
)
from .base import CancelCheck, ProgressCallback, SynthesizedAudio, TranscriptionResult, TranscriptSegment


def _sleep_with_cancel(total_ms: int, *, cancel_check: CancelCheck | None = None) -> None:
    if total_ms <= 0:
        if cancel_check and cancel_check():
            raise TaskCancelled()
        return
    remaining = total_ms / 1000.0
    while remaining > 0:
        if cancel_check and cancel_check():
            raise TaskCancelled()
        step = min(remaining, 0.05)
        time.sleep(step)
        remaining -= step
    if cancel_check and cancel_check():
        raise TaskCancelled()


class FakeASREngine:
    """Splits the clip into <=5s segments with stable placeholder text."""

    def __init__(self, *, delay_ms: int = 0) -> None:
        self.delay_ms = max(0, int(delay_ms))

    def transcribe(
        self,
        media_path: str | Path,
        *,
        language: str | None = None,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> TranscriptionResult:
        duration_ms = wav_duration_ms(media_path)
        if duration_ms <= 0:
            raise ValueError("Empty audio input")
        comment = read_wav_comment(media_path)
        if comment.strip():
            _sleep_with_cancel(self.delay_ms, cancel_check=cancel_check)
            if progress:
                progress(95)
            return TranscriptionResult(
                segments=[
                    TranscriptSegment(
                        start_ms=0,
                        end_ms=duration_ms,
                        text=comment.strip(),
                    )
                ],
                language=language if language and language != "auto" else "zh-CN",
                provider_info={
                    "engine": "fake",
                    "model": "fake-asr-v1",
                    "device": "cpu",
                    "duration_ms": duration_ms,
                    "read_comment": True,
                },
            )
        chunk_ms = 5000
        count = max(1, math.ceil(duration_ms / chunk_ms))
        resolved_language = language if language and language != "auto" else "zh-CN"
        chinese = resolved_language.lower().startswith("zh")
        segments: list[TranscriptSegment] = []
        if progress:
            progress(10)
        per_chunk_delay = self.delay_ms // count
        for index in range(count):
            _sleep_with_cancel(per_chunk_delay, cancel_check=cancel_check)
            start = index * chunk_ms
            end = min(duration_ms, start + chunk_ms)
            if end <= start:
                break
            if chinese:
                text = f"这是第{index + 1}段模拟转写内容。"
            else:
                text = f"This is simulated transcript segment {index + 1}."
            segments.append(TranscriptSegment(start_ms=start, end_ms=end, text=text))
            if progress:
                progress(10 + int(80 * (index + 1) / count))
        _sleep_with_cancel(self.delay_ms % max(1, count), cancel_check=cancel_check)
        if progress:
            progress(95)
        return TranscriptionResult(
            segments=segments,
            language=resolved_language,
            provider_info={
                "engine": "fake",
                "model": "fake-asr-v1",
                "device": "cpu",
                "duration_ms": duration_ms,
            },
        )


class FakeTTSEngine:
    fingerprint = "fake-tts-v1"

    def __init__(self, *, delay_ms: int = 0) -> None:
        self.delay_ms = max(0, int(delay_ms))

    @staticmethod
    def _text_duration_ms(text: str, language: str) -> int:
        stripped = re.sub(r"\s+", "", text or "")
        if language.lower().startswith("zh") or language.lower().startswith("ja"):
            units = len(stripped)
            duration = units * 95
        else:
            words = [word for word in re.split(r"\s+", (text or "").strip()) if word]
            duration = len(words) * 300
        return max(500, min(9000, int(duration)))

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
    ) -> SynthesizedAudio:
        check = cancel_check
        if cancel_event is not None:
            previous = cancel_check

            def combined() -> bool:
                return bool(cancel_event.is_set() or (previous and previous()))

            check = combined
        if not (text or "").strip():
            raise ValueError("TTS text must not be empty")
        _sleep_with_cancel(self.delay_ms, cancel_check=check)
        duration_ms = self._text_duration_ms(text, language)
        frames = int(round(duration_ms * CANONICAL_SAMPLE_RATE / 1000.0))
        digest = hashlib.sha256((text + "|" + language).encode("utf-8")).digest()
        frequency = 180.0 + (digest[0] / 255.0) * 220.0
        amplitude = 6200
        fade_frames = int(CANONICAL_SAMPLE_RATE * 0.015)
        samples = array.array("h", [0]) * frames
        phase_step = 2.0 * math.pi * frequency / CANONICAL_SAMPLE_RATE
        for index in range(frames):
            envelope = 1.0
            if index < fade_frames:
                envelope = index / fade_frames
            elif index >= frames - fade_frames:
                envelope = (frames - 1 - index) / max(1, fade_frames)
            samples[index] = int(amplitude * envelope * math.sin(phase_step * index))
        target = Path(output_path)
        write_pcm16(target, CANONICAL_SAMPLE_RATE, CANONICAL_CHANNELS, samples)
        # Fake ASR reads this comment back, so replay checks can compare the
        # synthesized text without a real speech model.
        write_wav_comment(target, text.strip())
        return SynthesizedAudio(
            path=target,
            duration_ms=duration_ms,
            sample_rate=CANONICAL_SAMPLE_RATE,
            channels=CANONICAL_CHANNELS,
            engine_fingerprint=self.fingerprint,
        )
