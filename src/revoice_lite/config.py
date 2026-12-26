"""Application configuration.

Defaults are intentionally safe for a single-user local installation.  Every
setting can be overridden through environment variables (and a local .env).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SUPPORTED_UI_LANGUAGES = ("zh-CN", "en", "ja")


def _load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                values[key] = value
    except OSError:
        return {}
    return values


def _as_int(value: object, default: int, minimum: int = 0, maximum: int = 1_000_000) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _as_float(value: object, default: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    # Packaged installs keep large read-only model weights outside data_dir.
    models_dir_override: Path | None = None
    desktop_mode: bool = False
    # Supplied by the Electron main process for one launch only. Never logged.
    desktop_token: str | None = field(default=None, repr=False, compare=False)
    host: str = "127.0.0.1"
    port: int = 8765
    max_parallel_tasks: int = 4
    gpu_concurrency: int = 1
    worker_mode: str = "inline"  # inline | external | disabled
    engine_mode: str = "fake"  # fake | real
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    fake_asr_delay_ms: int = 0
    fake_tts_delay_ms: int = 0
    fake_task_delay_ms: int = 0
    worker_poll_interval_ms: int = 80
    max_upload_bytes: int = 2 * 1024 * 1024 * 1024
    quality_max_images: int = 4
    quality_max_audio_clips: int = 2
    quality_duration_tolerance_ms: int = 250
    quality_similarity_threshold: float = 0.65
    match_max_images: int = 6
    match_max_audio_clips: int = 4
    match_pass_threshold: float = 0.75
    match_mismatch_threshold: float = 0.45
    max_dub_speed: float = 1.5
    secret_service_name: str = "revoice-lite"
    whisper_model: str = "small"
    whisper_device: str = "cuda"
    whisper_compute_type: str = "float16"
    qwen_tts_model: str = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def voices_dir(self) -> Path:
        return self.data_dir / "voices"

    @property
    def quality_dir(self) -> Path:
        return self.data_dir / "quality"

    @property
    def speech_dir(self) -> Path:
        return self.data_dir / "speech"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def models_dir(self) -> Path:
        return self.models_dir_override or (self.data_dir / "models")

    @property
    def static_dir(self) -> Path:
        return Path(__file__).resolve().parent / "static"

    @classmethod
    def from_env(
        cls,
        base_dir: str | Path | None = None,
        env: dict[str, str] | None = None,
        **overrides: object,
    ) -> "Settings":
        source: dict[str, str] = dict(os.environ)
        if env is not None:
            source.update({k: str(v) for k, v in env.items()})
        root = Path(base_dir) if base_dir is not None else PROJECT_ROOT
        packaged = source.get("REVOICE_PACKAGED", "").strip().lower() in {"1", "true", "yes"}
        # A packaged app carries explicit machine paths and must never inherit
        # secrets or developer overrides from a dotenv next to the executable.
        dotenv = {} if packaged else _load_dotenv(root / ".env")
        for key, value in dotenv.items():
            source.setdefault(key, value)

        raw_data_dir = source.get("REVOICE_DATA_DIR")
        data_dir = Path(raw_data_dir).expanduser() if raw_data_dir else root / "data"
        if not data_dir.is_absolute():
            data_dir = (root / data_dir).resolve()
        raw_models_dir = (source.get("REVOICE_MODELS_DIR") or "").strip()
        models_dir = Path(raw_models_dir).expanduser() if raw_models_dir else None
        if models_dir is not None and not models_dir.is_absolute():
            models_dir = (root / models_dir).resolve()
        desktop_mode = source.get("REVOICE_DESKTOP_MODE", "").strip().lower() in {"1", "true", "yes"}
        desktop_token = (source.get("REVOICE_DESKTOP_TOKEN") or "").strip() or None
        if not desktop_mode:
            desktop_token = None

        worker_mode = source.get("REVOICE_WORKER_MODE", "inline").strip().lower()
        if worker_mode not in {"inline", "external", "disabled"}:
            worker_mode = "inline"
        engine_mode = source.get("REVOICE_ENGINE_MODE", "fake").strip().lower()
        if engine_mode not in {"fake", "real"}:
            engine_mode = "fake"

        values = {
            "data_dir": data_dir,
            "models_dir_override": models_dir,
            "desktop_mode": desktop_mode,
            "desktop_token": desktop_token if desktop_mode else None,
            "host": source.get("REVOICE_HOST", "127.0.0.1").strip() or "127.0.0.1",
            "port": _as_int(source.get("REVOICE_PORT"), 8765, 1, 65535),
            "max_parallel_tasks": _as_int(source.get("REVOICE_MAX_PARALLEL_TASKS"), 4, 1, 32),
            "gpu_concurrency": _as_int(source.get("REVOICE_GPU_CONCURRENCY"), 1, 1, 8),
            "worker_mode": worker_mode,
            "engine_mode": engine_mode,
            "ffmpeg_path": (source.get("REVOICE_FFMPEG_PATH") or "").strip() or None,
            "ffprobe_path": (source.get("REVOICE_FFPROBE_PATH") or "").strip() or None,
            "fake_asr_delay_ms": _as_int(source.get("REVOICE_FAKE_ASR_DELAY_MS"), 0, 0, 600_000),
            "fake_tts_delay_ms": _as_int(source.get("REVOICE_FAKE_TTS_DELAY_MS"), 0, 0, 600_000),
            "fake_task_delay_ms": _as_int(source.get("REVOICE_FAKE_TASK_DELAY_MS"), 0, 0, 600_000),
            "worker_poll_interval_ms": _as_int(source.get("REVOICE_WORKER_POLL_INTERVAL_MS"), 80, 10, 10_000),
            "max_upload_bytes": _as_int(
                source.get("REVOICE_MAX_UPLOAD_MB"), 2048, 1, 100_000
            )
            * 1024
            * 1024,
            "quality_max_images": _as_int(source.get("REVOICE_QUALITY_MAX_IMAGES"), 4, 0, 24),
            "quality_max_audio_clips": _as_int(source.get("REVOICE_QUALITY_MAX_AUDIO_CLIPS"), 2, 0, 12),
            "quality_duration_tolerance_ms": _as_int(
                source.get("REVOICE_QUALITY_DURATION_TOLERANCE_MS"), 250, 0, 10_000
            ),
            "quality_similarity_threshold": _as_float(
                source.get("REVOICE_QUALITY_SIMILARITY_THRESHOLD"), 0.65, 0.0, 1.0
            ),
            "match_max_images": _as_int(source.get("REVOICE_MATCH_MAX_IMAGES"), 6, 0, 24),
            "match_max_audio_clips": _as_int(source.get("REVOICE_MATCH_MAX_AUDIO_CLIPS"), 4, 0, 12),
            "match_pass_threshold": _as_float(
                source.get("REVOICE_MATCH_PASS_THRESHOLD"), 0.75, 0.0, 1.0
            ),
            "match_mismatch_threshold": _as_float(
                source.get("REVOICE_MATCH_MISMATCH_THRESHOLD"), 0.45, 0.0, 1.0
            ),
            "max_dub_speed": _as_float(source.get("REVOICE_MAX_DUB_SPEED"), 1.5, 1.0, 4.0),
            "secret_service_name": source.get("REVOICE_SECRET_SERVICE_NAME", "revoice-lite"),
            "whisper_model": source.get("REVOICE_WHISPER_MODEL", "small"),
            "whisper_device": source.get("REVOICE_WHISPER_DEVICE", "cuda"),
            "whisper_compute_type": source.get("REVOICE_WHISPER_COMPUTE_TYPE", "float16"),
            "qwen_tts_model": source.get("REVOICE_QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-0.6B-Base"),
        }
        valid_names = {f.name for f in fields(cls)}
        for key, value in overrides.items():
            if key in valid_names:
                values[key] = value
        if "data_dir" in overrides:
            values["data_dir"] = Path(values["data_dir"]).expanduser().resolve()
        if "models_dir_override" in overrides and values["models_dir_override"] is not None:
            values["models_dir_override"] = Path(values["models_dir_override"]).expanduser().resolve()
        return cls(**values)

    def with_data_dir(self, data_dir: str | Path) -> "Settings":
        return replace(self, data_dir=Path(data_dir).expanduser().resolve())
