from __future__ import annotations

import array
import io
import math
import wave

import pytest
from fastapi.testclient import TestClient

from revoice_lite.api import create_app
from revoice_lite.config import Settings
from revoice_lite.context import AppContext


def make_wav_bytes(
    duration_s: float = 4.0,
    *,
    rate: int = 24000,
    channels: int = 1,
    silent: bool = False,
    frequency: float = 440.0,
) -> bytes:
    frames = int(round(duration_s * rate))
    samples = array.array("h")
    for index in range(frames):
        value = 0 if silent else int(7000 * math.sin(2 * math.pi * frequency * index / rate))
        for _ in range(channels):
            samples.append(value)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


@pytest.fixture
def settings(tmp_path):
    return Settings.from_env(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        engine_mode="fake",
        fake_asr_delay_ms=0,
        fake_tts_delay_ms=0,
        worker_mode="disabled",
    )


@pytest.fixture
def ctx(settings):
    return AppContext.create(settings)


@pytest.fixture
def client(ctx):
    app = create_app(ctx=ctx)
    with TestClient(app) as test_client:
        yield test_client


def make_media_file(
    path,
    *,
    video: bool = True,
    duration_s: float = 3.0,
    width: int = 320,
    height: int = 240,
    fps: int = 24,
) -> str:
    """Create a tiny real media file with the bundled ffmpeg binary."""
    from pathlib import Path
    import subprocess

    import imageio_ffmpeg

    path = Path(path)
    wav_path = path.with_suffix(".src.wav")
    wav_path.write_bytes(make_wav_bytes(duration_s, frequency=330.0))
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    if video:
        command = [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=blue:s={width}x{height}:r={fps}",
            "-i", str(wav_path), "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart",
            str(path),
        ]
    else:
        command = [
            ffmpeg, "-y", "-loglevel", "error", "-i", str(wav_path),
            "-c:a", "pcm_s16le", str(path),
        ]
    subprocess.run(command, check=True, capture_output=True)
    wav_path.unlink(missing_ok=True)
    return str(path)


def execute_and_get(ctx, task_id: str) -> dict:
    from revoice_lite.services import tasks as tasks_service

    tasks_service.execute_task(ctx, task_id)
    conn = ctx.connect()
    try:
        return tasks_service.get_task(conn, task_id)
    finally:
        conn.close()
