"""Media probing, audio normalisation, WAV helpers and video muxing."""
from __future__ import annotations

import array
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .config import Settings
from .errors import AppError

CANONICAL_SAMPLE_RATE = 24_000
CANONICAL_CHANNELS = 1


class FFmpegError(RuntimeError):
    pass


@dataclass(frozen=True)
class ClipPlacement:
    path: Path
    start_ms: int


def _to_little_endian(samples: array.array) -> array.array:
    if sys.byteorder != "little":
        swapped = array.array("h", samples)
        swapped.byteswap()
        return swapped
    return samples


def read_pcm16(path: str | Path) -> tuple[int, int, array.array]:
    """Read a 16-bit PCM WAV and return (sample_rate, channels, samples)."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (wave.Error, OSError) as exc:
        raise AppError("MEDIA_INVALID", f"Not a readable PCM WAV file: {exc}") from exc
    if width != 2:
        raise AppError("MEDIA_INVALID", "Only 16-bit PCM WAV is supported here")
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    return rate, channels, samples


def write_pcm16(path: str | Path, sample_rate: int, channels: int, samples: array.array) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = samples
    if sys.byteorder != "little":
        data = array.array("h", samples)
        data.byteswap()
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(data.tobytes())


def wav_duration_ms(path: str | Path) -> int:
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate()
            frames = handle.getnframes()
            if rate <= 0:
                return 0
            return int(round(frames * 1000.0 / rate))
    except (wave.Error, OSError) as exc:
        raise AppError("MEDIA_INVALID", f"Not a readable WAV file: {exc}") from exc


def _riff_chunks(raw: bytes) -> list[tuple[bytes, bytes]]:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return []
    chunks: list[tuple[bytes, bytes]] = []
    offset = 12
    while offset + 8 <= len(raw):
        chunk_id = raw[offset : offset + 4]
        size = struct.unpack("<I", raw[offset + 4 : offset + 8])[0]
        start = offset + 8
        end = start + size
        if end > len(raw):
            break
        chunks.append((chunk_id, raw[start:end]))
        offset = end + (size % 2)
    return chunks


def read_wav_comment(path: str | Path) -> str:
    """Return the RIFF ``LIST/INFO/ICMT`` comment of a WAV, or an empty string."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return ""
    for chunk_id, payload in _riff_chunks(raw):
        if chunk_id != b"LIST" or not payload.startswith(b"INFO"):
            continue
        offset = 4
        while offset + 8 <= len(payload):
            sub_id = payload[offset : offset + 4]
            size = struct.unpack("<I", payload[offset + 4 : offset + 8])[0]
            start = offset + 8
            end = start + size
            if end > len(payload):
                break
            if sub_id == b"ICMT":
                return payload[start:end].rstrip(b"\x00").decode("utf-8", errors="ignore")
            offset = end + (size % 2)
    return ""


def write_wav_comment(path: str | Path, comment: str) -> None:
    """Attach a UTF-8 ``ICMT`` comment to an existing PCM WAV without touching audio."""
    target = Path(path)
    raw = target.read_bytes()
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise AppError("MEDIA_INVALID", "Cannot attach a comment to an invalid WAV")
    chunks = [(cid, payload) for cid, payload in _riff_chunks(raw) if cid != b"LIST"]
    if comment:
        message = comment.encode("utf-8")
        info = b"INFO" + b"ICMT" + struct.pack("<I", len(message)) + message
        if len(message) % 2:
            info += b"\x00"
        chunks.append((b"LIST", info))
    body = b"WAVE"
    for cid, payload in chunks:
        body += cid + struct.pack("<I", len(payload)) + payload
        if len(payload) % 2:
            body += b"\x00"
    target.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def rms_normalised(samples: array.array) -> float:
    if not samples:
        return 0.0
    total = 0.0
    stride = max(1, len(samples) // 200_000)
    count = 0
    for sample in samples[::stride]:
        value = sample / 32768.0
        total += value * value
        count += 1
    return math.sqrt(total / max(1, count))


def ensure_canonical_wav(path: str | Path, *, allow_length_ms: tuple[int, int] | None = None) -> int:
    """Verify a WAV is 24 kHz/mono/16-bit; return duration in milliseconds."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
    except (wave.Error, OSError) as exc:
        raise AppError("MEDIA_INVALID", f"Not a readable WAV file: {exc}") from exc
    if channels != CANONICAL_CHANNELS or width != 2 or rate != CANONICAL_SAMPLE_RATE:
        raise AppError(
            "MEDIA_INVALID",
            "Reference audio must be 24 kHz, 16-bit, mono",
        )
    duration_ms = int(round(frames * 1000.0 / rate))
    if allow_length_ms is not None:
        minimum, maximum = allow_length_ms
        if duration_ms < minimum:
            raise AppError(
                "VOICE_TOO_SHORT",
                "Reference audio must be at least 3 seconds long",
                details={"duration_ms": duration_ms, "minimum_ms": minimum},
            )
        if duration_ms > maximum:
            raise AppError(
                "VOICE_TOO_LONG",
                "Reference audio must be at most 30 seconds long",
                details={"duration_ms": duration_ms, "maximum_ms": maximum},
            )
    return duration_ms


def mix_clips_to_wav(
    clips: Sequence[ClipPlacement],
    total_ms: int,
    output_path: str | Path,
) -> None:
    """Place 24 kHz mono clips on a timeline and write a mixed WAV.

    Clips are clipped at the end of the timeline and summed with saturation.
    This is intentionally deterministic and dependency-free.
    """
    total_frames = max(0, int(round(total_ms * CANONICAL_SAMPLE_RATE / 1000.0)))
    mixed = array.array("h", [0]) * total_frames
    for clip in clips:
        rate, channels, samples = read_pcm16(clip.path)
        if rate != CANONICAL_SAMPLE_RATE or channels != CANONICAL_CHANNELS:
            raise AppError("MEDIA_INVALID", "TTS clips must be 24 kHz mono WAV")
        offset = int(round(clip.start_ms * rate / 1000.0))
        if offset < 0:
            offset = 0
        usable = min(len(samples), max(0, total_frames - offset))
        for index in range(usable):
            value = mixed[offset + index] + samples[index]
            if value > 32767:
                value = 32767
            elif value < -32768:
                value = -32768
            mixed[offset + index] = value
    write_pcm16(output_path, CANONICAL_SAMPLE_RATE, CANONICAL_CHANNELS, mixed)


class MediaTools:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    # -- binary discovery -------------------------------------------------
    def ffmpeg_binary(self) -> str:
        if self.settings.ffmpeg_path:
            candidate = Path(self.settings.ffmpeg_path)
            if candidate.is_file():
                return str(candidate)
            raise AppError("ENGINE_UNAVAILABLE", "Configured REVOICE_FFMPEG_PATH does not exist")
        found = shutil.which("ffmpeg")
        if found:
            return found
        try:
            import imageio_ffmpeg  # type: ignore

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:  # pragma: no cover - environment dependent
            raise AppError("ENGINE_UNAVAILABLE", f"ffmpeg is not available: {exc}") from exc

    def ffprobe_binary(self) -> str | None:
        if self.settings.ffprobe_path:
            candidate = Path(self.settings.ffprobe_path)
            if candidate.is_file():
                return str(candidate)
            return None
        return shutil.which("ffprobe")

    def _run(self, args: Sequence[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
        try:
            completed = subprocess.run(
                list(args),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AppError("ENGINE_UNAVAILABLE", f"Required executable not found: {args[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise FFmpegError(f"Process timed out after {timeout}s") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()[-1500:]
            raise FFmpegError(detail or f"Process exited with code {completed.returncode}")
        return completed

    def run_ffmpeg(self, args: Sequence[str], *, timeout: int = 300) -> None:
        self._run([self.ffmpeg_binary(), "-hide_banner", "-nostdin", "-v", "error", *args], timeout=timeout)

    # -- probing ----------------------------------------------------------
    def probe(self, path: str | Path) -> dict[str, Any]:
        source = Path(path)
        if not source.is_file():
            raise AppError("MEDIA_INVALID", "Media file does not exist")
        ffprobe = self.ffprobe_binary()
        if ffprobe:
            info = self._probe_with_ffprobe(ffprobe, source)
            if info is not None:
                return self._normalise_probe(info, source)
        return self._probe_with_ffmpeg(source)

    def _probe_with_ffprobe(self, ffprobe: str, source: Path) -> dict[str, Any] | None:
        try:
            result = self._run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(source),
                ],
                timeout=60,
            )
            payload = json.loads(result.stdout or "{}")
        except (FFmpegError, AppError, ValueError):
            return None
        streams = payload.get("streams") or []
        video = None
        audio = None
        for stream in streams:
            kind = stream.get("codec_type")
            disposition = stream.get("disposition") or {}
            if kind == "video" and not disposition.get("attached_pic"):
                video = video or stream
            elif kind == "audio":
                audio = audio or stream
        duration = self._to_float((payload.get("format") or {}).get("duration"))
        if duration is None and video is not None:
            duration = self._to_float(video.get("duration"))
        if duration is None and audio is not None:
            duration = self._to_float(audio.get("duration"))
        fps = None
        if video:
            fps = self._parse_rate(video.get("avg_frame_rate") or video.get("r_frame_rate"))
        return {
            "duration_s": duration,
            "has_video": video is not None,
            "has_audio": audio is not None,
            "width": int(video["width"]) if video and video.get("width") else None,
            "height": int(video["height"]) if video and video.get("height") else None,
            "fps": fps,
            "sample_rate": int(audio["sample_rate"]) if audio and audio.get("sample_rate") else None,
            "channels": int(audio["channels"]) if audio and audio.get("channels") else None,
            "video_codec": video.get("codec_name") if video else None,
            "audio_codec": audio.get("codec_name") if audio else None,
            "format_name": (payload.get("format") or {}).get("format_name"),
        }

    @staticmethod
    def _parse_rate(value: object) -> float | None:
        if not value or value in {"0/0", "N/A"}:
            return None
        text = str(value)
        try:
            if "/" in text:
                numerator, denominator = text.split("/", 1)
                if float(denominator) == 0:
                    return None
                return round(float(numerator) / float(denominator), 3)
            return round(float(text), 3)
        except ValueError:
            return None

    @staticmethod
    def _to_float(value: object) -> float | None:
        try:
            number = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        if math.isnan(number) or math.isinf(number):
            return None
        return number

    def _probe_with_ffmpeg(self, source: Path) -> dict[str, Any]:
        binary = self.ffmpeg_binary()
        try:
            completed = subprocess.run(
                [binary, "-hide_banner", "-nostdin", "-i", str(source)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AppError("MEDIA_INVALID", f"Unable to inspect media: {exc}") from exc
        text = (completed.stderr or "") + "\n" + (completed.stdout or "")
        duration = None
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
        if match:
            hours, minutes, seconds = match.groups()
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        video_line = next((line for line in text.splitlines() if "Stream #" in line and "Video:" in line and "attached pic" not in line), None)
        audio_line = next((line for line in text.splitlines() if "Stream #" in line and "Audio:" in line), None)
        has_video = video_line is not None
        has_audio = audio_line is not None
        if not has_video and not has_audio:
            raise AppError("MEDIA_INVALID", "File does not contain an audio or video stream")
        if duration is None or duration <= 0:
            raise AppError("MEDIA_INVALID", "Unable to determine media duration")
        width = height = fps = sample_rate = channels = None
        width_match = re.search(r",\s*(\d{2,5})x(\d{2,5})(?:[\s,\[])", video_line or "")
        if width_match:
            width, height = int(width_match.group(1)), int(width_match.group(2))
        fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", video_line or "")
        if fps_match:
            fps = float(fps_match.group(1))
        rate_match = re.search(r"(\d+)\s*Hz", audio_line or "")
        if rate_match:
            sample_rate = int(rate_match.group(1))
        if audio_line:
            if re.search(r"\bmono\b", audio_line):
                channels = 1
            elif re.search(r"\bstereo\b", audio_line):
                channels = 2
            else:
                channel_match = re.search(r",\s*(\d+)\s*channels?\b", audio_line)
                if channel_match:
                    channels = int(channel_match.group(1))
        codec_match = re.search(r"Video:\s*([A-Za-z0-9_]+)", video_line or "")
        audio_codec_match = re.search(r"Audio:\s*([A-Za-z0-9_]+)", audio_line or "")
        return self._normalise_probe(
            {
                "duration_s": duration,
                "has_video": has_video,
                "has_audio": has_audio,
                "width": width,
                "height": height,
                "fps": fps,
                "sample_rate": sample_rate,
                "channels": channels,
                "video_codec": codec_match.group(1) if codec_match else None,
                "audio_codec": audio_codec_match.group(1) if audio_codec_match else None,
                "format_name": None,
            },
            source,
        )

    def _normalise_probe(self, info: dict[str, Any], source: Path) -> dict[str, Any]:
        duration_s = info.get("duration_s")
        if duration_s is None or float(duration_s) <= 0:
            raise AppError("MEDIA_INVALID", "Unable to determine media duration")
        if not info.get("has_audio") and not info.get("has_video"):
            raise AppError("MEDIA_INVALID", "File does not contain an audio or video stream")
        result = dict(info)
        result["duration_ms"] = max(1, int(round(float(duration_s) * 1000.0)))
        result["size_bytes"] = source.stat().st_size
        return result

    # -- conversions ------------------------------------------------------
    def extract_audio_wav(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        start_ms: int | None = None,
        duration_ms: int | None = None,
        sample_rate: int = CANONICAL_SAMPLE_RATE,
        channels: int = CANONICAL_CHANNELS,
    ) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        args: list[str] = ["-y"]
        if start_ms is not None:
            args += ["-ss", f"{max(0, start_ms) / 1000.0:.3f}"]
        args += ["-i", str(source)]
        if duration_ms is not None:
            args += ["-t", f"{max(1, duration_ms) / 1000.0:.3f}"]
        args += [
            "-vn",
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(destination),
        ]
        try:
            self.run_ffmpeg(args)
        except FFmpegError as exc:
            raise AppError("MEDIA_INVALID", f"Audio extraction failed: {exc}") from exc

    def convert_reference_wav(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        source_duration_ms: int,
    ) -> int:
        if source_duration_ms < 3000:
            raise AppError(
                "VOICE_TOO_SHORT",
                "Reference audio must be at least 3 seconds long",
                details={"duration_ms": source_duration_ms, "minimum_ms": 3000},
            )
        if source_duration_ms > 30000:
            raise AppError(
                "VOICE_TOO_LONG",
                "Reference audio must be at most 30 seconds long",
                details={"duration_ms": source_duration_ms, "maximum_ms": 30000},
            )
        self.extract_audio_wav(source, destination)
        return ensure_canonical_wav(destination, allow_length_ms=(3000, 30000))

    def mux_video_with_audio(
        self,
        video_source: str | Path,
        audio_track: str | Path,
        destination: str | Path,
        *,
        duration_ms: int,
    ) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-y",
            "-i",
            str(video_source),
            "-i",
            str(audio_track),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-t",
            f"{max(1, duration_ms) / 1000.0:.3f}",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(destination),
        ]
        try:
            self.run_ffmpeg(args, timeout=1800)
        except FFmpegError as exc:
            raise AppError(
                "MEDIA_INVALID",
                "Video stream could not be copied into an MP4 container",
                details={"ffmpeg": str(exc)[:600]},
            ) from exc

    def cut_audio_clip(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        start_ms: int,
        duration_ms: int,
    ) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-y",
            "-ss",
            f"{max(0, start_ms) / 1000.0:.3f}",
            "-i",
            str(source),
            "-t",
            f"{max(250, duration_ms) / 1000.0:.3f}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(CANONICAL_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(destination),
        ]
        try:
            self.run_ffmpeg(args)
        except FFmpegError as exc:
            raise AppError("MEDIA_INVALID", f"Audio clip extraction failed: {exc}") from exc

    def extract_frame(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        at_ms: int,
    ) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        args = [
            "-y",
            "-ss",
            f"{max(0, at_ms) / 1000.0:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(destination),
        ]
        try:
            self.run_ffmpeg(args, timeout=120)
        except FFmpegError as exc:
            raise AppError("MEDIA_INVALID", f"Frame extraction failed: {exc}") from exc
