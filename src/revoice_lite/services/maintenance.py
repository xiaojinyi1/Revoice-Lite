"""Safe maintenance operations guarded against concurrent task execution."""
from __future__ import annotations

import platform
import shutil
import threading
from pathlib import Path
from typing import Any

from ..context import AppContext
from ..db import MIGRATIONS, transaction
from ..errors import AppError
from ..utils import ensure_idle, json_loads, resolve_under, utcnow

# Shared with tasks.create_task so no new task can be enqueued while a
# maintenance operation holds the lock inside the API process.
MAINTENANCE_LOCK = threading.Lock()
MAINTENANCE_OPERATIONS = (
    "scan_orphans",
    "cleanup_orphans",
    "cleanup_temp",
    "vacuum",
    "purge_invalid_cache",
)
ORPHAN_ROOTS = ("projects", "voices")


def _dir_stats(path: Path) -> dict[str, Any]:
    files = 0
    size = 0
    if path.is_dir():
        for item in path.rglob("*"):
            if item.is_file() and not item.is_symlink():
                files += 1
                try:
                    size += item.stat().st_size
                except OSError:
                    continue
    return {"path": str(path), "files": files, "size_bytes": size}


def _active_tasks(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, project_id, type, status, progress FROM tasks WHERE status IN ('queued','running','cancelling') ORDER BY created_at ASC"
    ).fetchall()
    return [dict(row) for row in rows]


def _normalise(relative: str) -> str:
    return str(relative).replace("\\", "/").lstrip("./")


def _referenced_paths(conn, ctx: AppContext) -> set[str]:
    refs: set[str] = set()
    for table in ("media", "voice_profiles", "artifacts", "cache_entries"):
        rows = conn.execute(f"SELECT relative_path FROM {table}").fetchall()
        for row in rows:
            if row["relative_path"]:
                refs.add(_normalise(row["relative_path"]))
    # Media directories also hold a derived 24k mono WAV cache.
    media_rows = conn.execute("SELECT relative_path FROM media").fetchall()
    for row in media_rows:
        parent = Path(_normalise(row["relative_path"])).parent
        refs.add(_normalise(str(parent / "source_audio.wav")))
    # Dubbing snapshots reference fitted segment clips inside segments_json.
    for row in conn.execute("SELECT segments_json FROM dubbing_snapshots").fetchall():
        for segment in json_loads(row["segments_json"], []) or []:
            for key in ("audio_path", "generation_path"):
                value = segment.get(key)
                if isinstance(value, str) and value:
                    refs.add(_normalise(value))
    # Explicitly preserve quality report evidence directories.
    # Match reports store their evidence, synthesized speech and clips inside
    # the project directory; keep every referenced file alive for cleanup.
    for row in conn.execute(
        "SELECT project_id, id, evidence_json FROM match_reports"
    ).fetchall():
        evidence = json_loads(row["evidence_json"], {}) or {}
        for key in ("images", "audio_clips", "speech"):
            for item in evidence.get(key) or []:
                filename = item.get("filename") if isinstance(item, dict) else None
                if isinstance(filename, str) and filename:
                    refs.add(
                        _normalise(
                            str(
                                Path("projects")
                                / str(row["project_id"])
                                / "match"
                                / str(row["id"])
                                / filename
                            )
                        )
                    )
    return refs


def _orphan_files(conn, ctx: AppContext) -> list[Path]:
    refs = _referenced_paths(conn, ctx)
    orphans: list[Path] = []
    for root_name in ORPHAN_ROOTS:
        root = getattr(ctx.settings, f"{root_name}_dir")
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            relative = _normalise(str(path.relative_to(ctx.settings.data_dir)))
            # Never treat QA evidence as an orphan.
            if "/quality/" in f"/{relative}/" or relative.startswith("quality/"):
                continue
            if relative not in refs:
                orphans.append(path)
    return orphans


def _orphan_entries(conn, ctx: AppContext) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in _orphan_files(conn, ctx):
        try:
            entries.append(
                {
                    "relative_path": _normalise(str(path.relative_to(ctx.settings.data_dir))),
                    "size_bytes": path.stat().st_size,
                }
            )
        except OSError:
            continue
    return entries


def status(ctx: AppContext) -> dict[str, Any]:
    conn = ctx.connect()
    try:
        active = _active_tasks(conn)
        invalid = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS bytes FROM cache_entries WHERE status = 'invalid'"
        ).fetchone()
        schema = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        db_size = ctx.settings.db_path.stat().st_size if ctx.settings.db_path.is_file() else 0
        orphans = _orphan_entries(conn, ctx)
    finally:
        conn.close()
    usage = shutil.disk_usage(ctx.settings.data_dir)
    dirs = {
        name: _dir_stats(getattr(ctx.settings, f"{name}_dir"))
        for name in ("projects", "voices", "quality", "tmp", "models", "backups")
    }
    return {
        "schema_version": int(schema),
        "supported_schema_version": max(m.version for m in MIGRATIONS),
        "active_task_count": len(active),
        "active_tasks": active,
        "maintenance_active": MAINTENANCE_LOCK.locked(),
        "worker_mode": ctx.settings.worker_mode,
        "engine_mode": ctx.settings.engine_mode,
        "database": {"path": str(ctx.settings.db_path), "size_bytes": db_size},
        "directories": dirs,
        "invalid_tts_cache": {"entries": int(invalid["n"]), "size_bytes": int(invalid["bytes"])},
        "orphans": {"count": len(orphans), "size_bytes": sum(int(o["size_bytes"]) for o in orphans),
                    "entries": orphans[:50]},
        "disk": {"total_bytes": usage.total, "used_bytes": usage.used, "free_bytes": usage.free},
        "python": platform.python_version(),
        "checked_at": utcnow(),
        "supported_operations": list(MAINTENANCE_OPERATIONS),
    }


def run_maintenance(ctx: AppContext, operation: str, *, confirm: bool = False) -> dict[str, Any]:
    if operation not in MAINTENANCE_OPERATIONS:
        raise AppError("VALIDATION_ERROR", f"Unknown maintenance operation: {operation}")
    if confirm is not True:
        raise AppError("CONFIRMATION_REQUIRED", "Maintenance operations must be explicitly confirmed")
    if not MAINTENANCE_LOCK.acquire(blocking=False):
        raise AppError("MAINTENANCE_BLOCKED", "Another maintenance operation is already running")
    try:
        conn = ctx.connect()
        try:
            active = len(_active_tasks(conn))
            ensure_idle(active)
            if operation == "scan_orphans":
                entries = _orphan_entries(conn, ctx)
                return {"operation": operation, "orphan_count": len(entries), "entries": entries,
                        "total_bytes": sum(int(entry["size_bytes"]) for entry in entries)}

            if operation == "cleanup_orphans":
                files = _orphan_files(conn, ctx)
                freed = 0
                removed = 0
                for path in files:
                    try:
                        size = path.stat().st_size
                        path.unlink(missing_ok=True)
                        freed += size
                        removed += 1
                    except OSError:
                        continue
                # Clean up now-empty managed directories (but never roots).
                for root_name in ORPHAN_ROOTS:
                    root = getattr(ctx.settings, f"{root_name}_dir")
                    if not root.is_dir():
                        continue
                    for directory in sorted((p for p in root.rglob("*") if p.is_dir()),
                                            key=lambda p: len(p.parts), reverse=True):
                        try:
                            if not any(directory.iterdir()):
                                directory.rmdir()
                        except OSError:
                            continue
                return {"operation": operation, "removed_entries": removed, "freed_bytes": freed}

            if operation == "cleanup_temp":
                tmp = ctx.settings.tmp_dir
                removed = 0
                freed = 0
                if tmp.is_dir():
                    for item in list(tmp.iterdir()):
                        path = resolve_under(tmp, item.name)
                        size = item.stat().st_size if item.is_file() else sum(
                            p.stat().st_size for p in item.rglob("*") if p.is_file()
                        )
                        if item.is_dir():
                            shutil.rmtree(item)
                        else:
                            item.unlink(missing_ok=True)
                        removed += 1
                        freed += size
                return {"operation": operation, "removed_entries": removed, "freed_bytes": freed}

            if operation == "purge_invalid_cache":
                rows = conn.execute(
                    "SELECT id, relative_path, size_bytes FROM cache_entries WHERE status = 'invalid'"
                ).fetchall()
                removed_files = 0
                for row in rows:
                    path = resolve_under(ctx.settings.data_dir, row["relative_path"])
                    if path.is_file():
                        path.unlink(missing_ok=True)
                        removed_files += 1
                with transaction(conn, immediate=True):
                    conn.execute("DELETE FROM cache_entries WHERE status = 'invalid'")
                return {
                    "operation": operation,
                    "removed_entries": len(rows),
                    "removed_files": removed_files,
                    "freed_bytes": sum(int(row["size_bytes"]) for row in rows),
                }

            if operation == "vacuum":
                before = ctx.settings.db_path.stat().st_size
                # WAL checkpoint and VACUUM must run outside an explicit transaction.
                conn.isolation_level = None
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("VACUUM")
                conn.execute("PRAGMA optimize")
                after = ctx.settings.db_path.stat().st_size
                return {
                    "operation": operation,
                    "database_bytes_before": before,
                    "database_bytes_after": after,
                    "freed_bytes": max(0, before - after),
                }
        finally:
            conn.close()
    finally:
        MAINTENANCE_LOCK.release()
