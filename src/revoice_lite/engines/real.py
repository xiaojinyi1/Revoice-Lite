"""Real local engine adapters (faster-whisper and Qwen3-TTS).

Heavy dependencies are imported lazily so the application and its automated
tests run without downloading multi-gigabyte models.  This environment could
not complete the Stage 0 GPU/licence gate; see docs/adr/0001-stage0-gate.md.
"""
from __future__ import annotations

import threading
import wave
from math import gcd
from pathlib import Path

from ..config import Settings
from ..errors import AppError, TaskCancelled
from ..media import CANONICAL_CHANNELS, CANONICAL_SAMPLE_RATE, MediaTools, ensure_canonical_wav
from .base import CancelCheck, ProgressCallback, SynthesizedAudio, TranscriptionResult, TranscriptSegment


def _decode_canonical_wav(path: str | Path) -> "object":
    """Decode the app's canonical PCM WAV to the mono 16 kHz input faster-whisper expects.

    Media and synthesis outputs are already converted by ffmpeg before they reach
    the ASR adapter.  Feeding the samples directly avoids bundling a second
    FFmpeg build solely for PyAV's decoder.
    """
    import numpy as np
    from scipy.signal import resample_poly

    with wave.open(str(path), "rb") as source:
        if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
            raise AppError("ENGINE_UNAVAILABLE", "ASR input must be a 16-bit PCM WAV file")
        channels = source.getnchannels()
        sample_rate = source.getframerate()
        frames = source.readframes(source.getnframes())
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if sample_rate != 16000:
        divisor = gcd(sample_rate, 16000)
        samples = resample_poly(samples, 16000 // divisor, sample_rate // divisor)
    return np.ascontiguousarray(samples, dtype=np.float32)


class FasterWhisperEngine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel  # type: ignore
        except Exception as exc:  # pragma: no cover - optional dependency
            raise AppError(
                "ENGINE_UNAVAILABLE",
                "faster-whisper is not installed; install the 'asr' extra and download the model",
            ) from exc
        try:
            self._model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
            )
        except Exception as exc:  # pragma: no cover - GPU and model dependent
            raise AppError("ENGINE_UNAVAILABLE", f"Unable to load faster-whisper model: {exc}") from exc
        return self._model

    def transcribe(
        self,
        media_path: str | Path,
        *,
        language: str | None = None,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> TranscriptionResult:
        model = self._load()
        whisper_language = None if not language or language == "auto" else language.split("-")[0]
        if cancel_check and cancel_check():
            raise TaskCancelled()
        try:
            audio = _decode_canonical_wav(media_path)
            segments_iter, info = model.transcribe(
                audio,
                language=whisper_language,
                vad_filter=True,
                beam_size=5,
            )
        except Exception as exc:  # pragma: no cover - model dependent
            raise AppError("ENGINE_UNAVAILABLE", f"faster-whisper failed to start: {exc}") from exc
        segments: list[TranscriptSegment] = []
        for segment in segments_iter:
            if cancel_check and cancel_check():
                raise TaskCancelled()
            start_ms = int(round(float(segment.start) * 1000))
            end_ms = int(round(float(segment.end) * 1000))
            text = str(segment.text).strip()
            if end_ms <= start_ms or not text:
                continue
            segments.append(TranscriptSegment(start_ms=max(0, start_ms), end_ms=end_ms, text=text))
            if progress:
                progress(95)
        language_code = getattr(info, "language", None) or whisper_language or "auto"
        return TranscriptionResult(
            segments=segments,
            language=str(language_code),
            provider_info={
                "engine": "faster-whisper",
                "model": self.settings.whisper_model,
                "device": self.settings.whisper_device,
                "compute_type": self.settings.whisper_compute_type,
                "duration_s": round(float(getattr(info, "duration", 0.0)), 3),
                "language_probability": round(float(getattr(info, "language_probability", 0.0)), 4),
            },
        )


class Qwen3TTSEngine:
    """Adapter for Qwen3-TTS Base voice-clone synthesis.

    The exact method signature differs between Qwen3-TTS releases, so the
    adapter inspects the loaded model and supports both the documented
    ``generate_voice_clone`` and ``generate_custom_voice`` entry points.
    """

    fingerprint = "qwen3-tts-base-v1"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None
        self._device = "cuda:0" if "cuda" in settings.whisper_device else "cpu"
        self._lock = threading.Lock()
        self.media = MediaTools(settings)

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            import torch  # type: ignore
            try:
                from qwen_tts import Qwen3TTSModel  # type: ignore
            except Exception:
                from transformers import AutoModel  # type: ignore

                Qwen3TTSModel = AutoModel
        except Exception as exc:  # pragma: no cover - optional dependency
            raise AppError(
                "ENGINE_UNAVAILABLE",
                "Qwen3-TTS is not installed; install the pinned adapter dependency and model",
            ) from exc
        try:  # pragma: no cover - GPU and model dependent
            model = Qwen3TTSModel.from_pretrained(
                self.settings.qwen_tts_model,
                trust_remote_code=True,
                device_map=self._device,
                dtype=torch.bfloat16 if self._device.startswith("cuda") else torch.float32,
            )
            self._model = model
            return model
        except Exception as exc:
            raise AppError("ENGINE_UNAVAILABLE", f"Unable to load Qwen3-TTS model: {exc}") from exc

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
        if not (text or "").strip():
            raise ValueError("TTS text must not be empty")
        model = self._load()
        if cancel_check and cancel_check():
            raise TaskCancelled()
        language_name = {"zh": "Chinese", "zh-CN": "Chinese", "en": "English", "ja": "Japanese"}.get(
            language, language
        )
        try:  # pragma: no cover - GPU and model dependent
            import soundfile as sf  # type: ignore

            temporary = Path(output_path).with_suffix(".raw.wav")
            with self._lock:
                if hasattr(model, "generate_voice_clone"):
                    base = {
                        "text": text,
                        "language": language_name,
                        "ref_audio": str(voice_path),
                    }
                    prompt = (reference_text or "").strip()
                    if use_reference_text and prompt:
                        attempts = [
                            {**base, "ref_text": prompt},
                            {**base, "x_vector_only_mode": True},
                            base,
                        ]
                    else:
                        attempts = [{**base, "x_vector_only_mode": True}, base]
                    result = None
                    last_error: TypeError | None = None
                    for kwargs in attempts:
                        try:
                            result = model.generate_voice_clone(**kwargs)
                            break
                        except TypeError as exc:
                            last_error = exc
                    if result is None:
                        raise AppError(
                            "ENGINE_UNAVAILABLE",
                            "Qwen3-TTS rejected every supported voice-clone call signature",
                        ) from last_error
                elif hasattr(model, "generate_custom_voice"):
                    result = model.generate_custom_voice(
                        text=text,
                        language=language_name,
                        speaker=str(voice_path),
                    )
                else:
                    raise AppError("ENGINE_UNAVAILABLE", "Loaded model exposes no supported Qwen3-TTS synthesis method")
            wavs, sample_rate = result
            data = wavs[0]
            if hasattr(data, "detach"):
                data = data.detach().cpu().numpy()
            sf.write(str(temporary), data, int(sample_rate))
        except AppError:
            raise
        except Exception as exc:  # pragma: no cover - model dependent
            raise AppError("ENGINE_UNAVAILABLE", f"Qwen3-TTS synthesis failed: {exc}") from exc
        if cancel_check and cancel_check():
            temporary.unlink(missing_ok=True)
            raise TaskCancelled()
        self.media.extract_audio_wav(temporary, output_path)
        temporary.unlink(missing_ok=True)
        duration_ms = ensure_canonical_wav(output_path)
        return SynthesizedAudio(
            path=Path(output_path),
            duration_ms=duration_ms,
            sample_rate=CANONICAL_SAMPLE_RATE,
            channels=CANONICAL_CHANNELS,
            engine_fingerprint=self.fingerprint,
        )
