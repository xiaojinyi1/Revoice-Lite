"""Command-line entry point for the local Revoice Lite server and data tools."""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__
from .api import create_app
from .config import Settings
from .errors import AppError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="revoice-lite", description="Revoice Lite local workbench")
    subparsers = parser.add_subparsers(dest="command")

    serve = subparsers.add_parser("serve", help="Start the local HTTP server")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--open", action="store_true", help="Open the browser after startup")

    subparsers.add_parser("init", help="Initialise data directories and the database")
    check = subparsers.add_parser("check", help="Print resolved configuration and health")
    check.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    subparsers.add_parser("worker", help="Run the task scheduler in this process")

    doctor = subparsers.add_parser("doctor", help="Check runtime dependencies and configuration")
    doctor.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    backup = subparsers.add_parser("backup", help="Create a verified backup immediately")
    backup.add_argument("--scope", choices=["database", "full"], default="database")
    backup.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    backups = subparsers.add_parser("backups", help="List or verify stored backups")
    backups.add_argument("--verify", metavar="FILENAME", default=None)

    restore = subparsers.add_parser(
        "restore", help="Restore a backup offline; stop the server and worker first"
    )
    restore.add_argument("mode", choices=["database", "bundle"])
    restore.add_argument("path")
    restore.add_argument("--yes", action="store_true", help="Confirm the destructive restore")
    restore.add_argument("--data-dir", default=None, help="Target data directory")

    return parser


def _open_browser_later(url: str) -> None:  # pragma: no cover - UI side effect
    timer = threading.Timer(1.2, lambda: webbrowser.open(url))
    timer.daemon = True
    timer.start()


def _doctor_report(settings: Settings) -> dict[str, Any]:
    """Inspect the local installation without starting the web server."""
    from .context import AppContext

    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    def add(name: str, ok: bool, detail: str, *, required: bool = True) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "required": required})
        if not ok and not required:
            warnings.append(f"{name}: {detail}")

    py_ok = (3, 12) <= sys.version_info[:2] < (3, 14)
    add("python", py_ok, platform.python_version())
    add("platform", True, f"{platform.system()} {platform.release()}")

    try:
        context = AppContext.create(settings)
        conn = context.connect()
        try:
            schema_version = context.db.schema_version(conn)
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
        add("database", integrity == "ok", f"schema={schema_version}, integrity={integrity}")
    except Exception as exc:  # pragma: no cover - environment dependent
        add("database", False, str(exc))
        context = None

    try:
        probe = settings.tmp_dir / "doctor-write.tmp"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        add("data_dir_writable", True, str(settings.data_dir))
    except Exception as exc:  # pragma: no cover - environment dependent
        add("data_dir_writable", False, str(exc))

    ffmpeg = None
    if context is not None:
        try:
            ffmpeg = context.media.ffmpeg_binary()
            version = subprocess.run(
                [ffmpeg, "-version"], capture_output=True, text=True, timeout=15
            )
            first_line = (version.stdout or version.stderr).splitlines()[0]
            encoders = subprocess.run(
                [ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15
            ).stdout
            filters = subprocess.run(
                [ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15
            ).stdout
            needs = {"libx264": "libx264" in encoders, "aac": " aac " in encoders,
                     "libmp3lame": "libmp3lame" in encoders, "atempo": "atempo" in filters}
            add(
                "ffmpeg",
                all(needs.values()),
                f"{first_line}; features={needs}",
            )
        except Exception as exc:
            add("ffmpeg", False, str(exc))

    try:
        import keyring

        backend = keyring.get_keyring()
        add("keyring", True, backend.__class__.__name__)
    except Exception as exc:  # pragma: no cover - environment dependent
        add("keyring", False, str(exc), required=False)

    static_index = settings.static_dir / "index.html"
    add("frontend", static_index.is_file(), str(settings.static_dir), required=False)
    add("paths", True, f"data={settings.data_dir}; models={settings.models_dir}")

    if settings.engine_mode == "fake":
        add("engine_mode", True, "fake (deterministic local test engines)")
    else:
        modules = {
            "faster_whisper": importlib.util.find_spec("faster_whisper") is not None,
            "torch": importlib.util.find_spec("torch") is not None,
            "qwen_tts": importlib.util.find_spec("qwen_tts") is not None,
            "soundfile": importlib.util.find_spec("soundfile") is not None,
        }
        add("engine_mode", all(modules.values()), f"real; modules={modules}")

        whisper_dir = Path(settings.whisper_model).expanduser()
        add(
            "whisper_model",
            whisper_dir.is_dir() and (whisper_dir / "model.bin").is_file(),
            str(whisper_dir),
        )
        qwen_dir = Path(settings.qwen_tts_model).expanduser()
        qwen_ok = (
            qwen_dir.is_dir()
            and (qwen_dir / "config.json").is_file()
            and (
                (qwen_dir / "model.safetensors").is_file()
                or (qwen_dir / "pytorch_model.bin").is_file()
            )
        )
        add("qwen_tts_model", qwen_ok, str(qwen_dir))
        if "cuda" in settings.whisper_device:
            try:
                import torch

                available = bool(torch.cuda.is_available())
                detail = (
                    f"{torch.cuda.get_device_name(0)}; "
                    f"{torch.cuda.get_device_properties(0).total_memory // (1024 * 1024)} MiB; "
                    f"torch={torch.__version__}; cuda={torch.version.cuda}"
                    if available
                    else f"CUDA unavailable; torch={torch.__version__}"
                )
            except Exception as exc:
                available = False
                detail = str(exc)
            add("gpu_cuda", available, detail)

    return {
        "ok": all(check["ok"] for check in checks if check["required"]),
        "version": __version__,
        "python_version": platform.python_version(),
        "data_dir": str(settings.data_dir),
        "engine_mode": settings.engine_mode,
        "worker_mode": settings.worker_mode,
        "checks": checks,
        "warnings": warnings,
    }


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _settings_from_env(base_dir: str | Path | None = None) -> Settings:
    return Settings.from_env(base_dir=base_dir)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = _settings_from_env()
    command = args.command or "serve"

    if command == "serve":
        import uvicorn

        host = args.host or settings.host
        port = int(args.port or settings.port)
        if args.host or args.port:
            settings = Settings.from_env(host=host, port=port)
        if settings.desktop_mode:
            if args.open:
                print("--open is not available in desktop mode", file=sys.stderr)
                return 2
            if host not in {"127.0.0.1", "localhost"}:
                print("Desktop mode only accepts a loopback host", file=sys.stderr)
                return 2
        app = create_app(settings)
        if settings.desktop_mode:
            # The Electron main process owns a private stdin pipe.  Closing it
            # (normal quit or a parent crash) asks uvicorn to shut down.
            server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))

            def watch_desktop_parent() -> None:
                try:
                    stream = getattr(sys.stdin, "buffer", sys.stdin)
                    while stream.read(1):
                        pass
                except Exception:
                    pass
                server.should_exit = True

            threading.Thread(
                target=watch_desktop_parent, name="desktop-parent-watch", daemon=True
            ).start()
            server.run()
            return 0
        if args.open:
            _open_browser_later(f"http://{host}:{port}/")
        uvicorn.run(app, host=host, port=port, log_level="info")
        return 0

    if command == "init":
        from .context import AppContext

        context = AppContext.create(settings)
        conn = context.connect()
        try:
            schema_version = context.db.schema_version(conn)
        finally:
            conn.close()
        print(f"data_dir={settings.data_dir}")
        print(f"db={settings.db_path}")
        print(f"schema_version={schema_version}")
        return 0

    if command == "check":
        from .context import AppContext

        context = AppContext.create(settings)
        payload = {
            "data_dir": str(settings.data_dir),
            "db_path": str(settings.db_path),
            "engine_mode": settings.engine_mode,
            "worker_mode": settings.worker_mode,
            "db_ping_ms": round(context.db.ping(), 3),
            "frontend": "built" if (settings.static_dir / "index.html").is_file() else "missing",
            "version": __version__,
        }
        if args.json:
            _print_json(payload)
        else:
            for key, value in payload.items():
                print(f"{key}={value}")
        return 0

    if command == "worker":
        from .worker import run_external_worker

        return run_external_worker(settings)

    if command == "doctor":
        report = _doctor_report(settings)
        if args.json:
            _print_json(report)
        else:
            for check in report["checks"]:
                marker = "OK" if check["ok"] else "FAIL"
                print(f"[{marker}] {check['name']}: {check['detail']}")
            for warning in report["warnings"]:
                print(f"[WARN] {warning}")
            print(f"overall={'ok' if report['ok'] else 'attention-required'}")
        return 0 if report["ok"] else 1

    if command == "backup":
        from .context import AppContext
        from .services import backups as backups_service

        context = AppContext.create(settings)
        try:
            if args.scope == "full":
                result = backups_service.create_full_bundle(context)
            else:
                result = backups_service.create_db_backup(context)
        except AppError as exc:
            print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
            return 1
        if args.json:
            _print_json(result)
        else:
            print(f"created {result['filename']} ({result['size_bytes']} bytes)")
            print(f"location={settings.backups_dir / result['filename']}")
        return 0

    if command == "backups":
        from .context import AppContext
        from .services import backups as backups_service

        context = AppContext.create(settings)
        try:
            if args.verify:
                result = backups_service.verify_backup(context, args.verify)
            else:
                result = backups_service.list_backups(context)
        except AppError as exc:
            print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
            return 1
        _print_json(result)
        return 0

    if command == "restore":
        from .services import backups as backups_service

        if args.data_dir:
            settings = settings.with_data_dir(args.data_dir)
        try:
            if args.mode == "bundle":
                result = backups_service.restore_bundle(
                    args.path, settings.data_dir, confirm=args.yes
                )
            else:
                result = backups_service.restore_database(
                    args.path, settings.data_dir, confirm=args.yes
                )
        except AppError as exc:
            print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
            return 1
        _print_json(result)
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
