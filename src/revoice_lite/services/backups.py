"""Database backups and full portable data bundles.

Database backups contain metadata and history only.  Full bundles additionally
contain project, voice, quality and speech audio artifacts, but never
OS-keyring secrets or model caches.  Restoration is intentionally available
through the offline ``scripts/restore_backup.py`` entry point, not as an online
HTTP mutation.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..db import MIGRATIONS
from ..errors import AppError
from ..utils import json_dumps, json_loads, new_id, resolve_under, sha256_file, utcnow

BACKUP_NAME_RE = re.compile(r"^(db|full)-\d{8}T\d{6}Z-[0-9a-f]{8}\.(db|zip)$")
SUPPORTED_SCHEMA = max(m.version for m in MIGRATIONS)
BUNDLE_ROOTS = {"app.db", "projects/", "voices/", "quality/", "speech/", "manifest.json"}
MAX_MANIFEST_BYTES = 4 * 1024 * 1024


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup_name(path: Path) -> str:
    name = path.name
    if not BACKUP_NAME_RE.match(name):
        raise AppError("INVALID_BACKUP_NAME", "Invalid backup filename")
    return name


def _backup_path(ctx, name: str) -> Path:
    backup_name(Path(name))
    path = resolve_under(ctx.settings.backups_dir, name)
    if not path.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Backup file was not found")
    return path


def _verify_sqlite(path: Path) -> int:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or str(integrity[0]).lower() != "ok":
                raise AppError("BACKUP_INVALID", "SQLite integrity check failed")
            has_migrations = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_migrations:
                raise AppError("BACKUP_INVALID", "Backup is not a Revoice Lite database")
            version = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
            if version > SUPPORTED_SCHEMA:
                raise AppError(
                    "BACKUP_INVALID",
                    "Backup schema is newer than this application supports",
                    details={"schema_version": version, "supported": SUPPORTED_SCHEMA},
                )
            return version
        finally:
            conn.close()
    except AppError:
        raise
    except sqlite3.Error as exc:
        raise AppError("BACKUP_INVALID", f"Invalid SQLite backup: {exc}") from exc


def _db_metadata(path: Path) -> dict[str, Any]:
    return {
        "filename": path.name,
        "kind": "database",
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "schema_version": _verify_sqlite(path),
        "contains": "metadata, history and provider configuration headers; no media or OS-keyring secrets",
    }


def create_db_backup(ctx) -> dict[str, Any]:
    ctx.settings.backups_dir.mkdir(parents=True, exist_ok=True)
    target = resolve_under(ctx.settings.backups_dir, f"db-{_stamp()}-{new_id()[:8]}.db")
    temporary = target.with_name(target.name + ".tmp")
    try:
        ctx.db.backup_to(temporary)
        _verify_sqlite(temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return _db_metadata(target)


def list_backups(ctx) -> list[dict[str, Any]]:
    if not ctx.settings.backups_dir.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(ctx.settings.backups_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file() or not BACKUP_NAME_RE.match(path.name):
            continue
        if path.suffix == ".db":
            try:
                result.append(_db_metadata(path))
            except AppError:
                result.append({"filename": path.name, "kind": "database", "size_bytes": path.stat().st_size,
                               "created_at": utcnow(), "invalid": True})
        else:
            result.append({
                "filename": path.name,
                "kind": "full",
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
                "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "contains": "database, projects, voices, quality evidence and speech audio",
            })
    return result


def get_backup(ctx, filename: str) -> tuple[dict[str, Any], Path]:
    path = _backup_path(ctx, filename)
    if path.suffix == ".db":
        return _db_metadata(path), path
    meta = {
        "filename": path.name,
        "kind": "full",
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "created_at": utcnow(),
        "contains": "database, projects, voices, quality evidence and speech audio",
    }
    return meta, path


def verify_backup(ctx, filename: str) -> dict[str, Any]:
    path = _backup_path(ctx, filename)
    if path.suffix == ".db":
        version = _verify_sqlite(path)
        return {"valid": True, "filename": path.name, "kind": "database", "schema_version": version}
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if "manifest.json" not in names or "app.db" not in names:
                raise AppError("BACKUP_INVALID", "Full bundle is missing manifest.json or app.db")
            info = archive.getinfo("manifest.json")
            if info.file_size > MAX_MANIFEST_BYTES:
                raise AppError("BACKUP_INVALID", "Bundle manifest is too large")
            manifest = json_loads(archive.read("manifest.json").decode("utf-8"), {})
            if int(manifest.get("schema_version", 0)) > SUPPORTED_SCHEMA:
                raise AppError("BACKUP_INVALID", "Bundle schema is newer than supported")
            for member in archive.infolist():
                _safe_member(member.filename)
            with zipfile.ZipFile(path) as archive:
                # Extract app.db only to a temp location for SQLite verification.
                data = archive.read("app.db")
            tmp = ctx.settings.tmp_dir / f"verify-{new_id()}.db"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
            try:
                version = _verify_sqlite(tmp)
            finally:
                tmp.unlink(missing_ok=True)
            return {"valid": True, "filename": path.name, "kind": "full", "schema_version": version,
                    "manifest": manifest, "members": len(names)}
    except AppError:
        raise
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError, KeyError) as exc:
        raise AppError("BACKUP_INVALID", f"Invalid full bundle: {exc}") from exc


def delete_backup(ctx, filename: str) -> dict[str, Any]:
    path = _backup_path(ctx, filename)
    path.unlink(missing_ok=True)
    return {"deleted": True, "filename": filename}


def _bundle_file_list(ctx, base_dirs: tuple[str, ...]) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    for directory in base_dirs:
        root = resolve_under(ctx.settings.data_dir, directory)
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                rel = path.relative_to(ctx.settings.data_dir).as_posix()
                files.append((rel, path))
    return files


def create_full_bundle(ctx) -> dict[str, Any]:
    ctx.settings.backups_dir.mkdir(parents=True, exist_ok=True)
    target = resolve_under(ctx.settings.backups_dir, f"full-{_stamp()}-{new_id()[:8]}.zip")
    temporary = target.with_name(target.name + ".tmp")
    db_tmp = ctx.settings.tmp_dir / f"bundle-{new_id()}.db"
    db_tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        ctx.db.backup_to(db_tmp)
        version = _verify_sqlite(db_tmp)
        entries = [("app.db", db_tmp)]
        entries.extend(_bundle_file_list(ctx, ("projects", "voices", "quality", "speech")))
        manifest = {
            "format": "revoice-lite-full-v1",
            "created_at": utcnow(),
            "schema_version": version,
            "files": [{"path": rel, "size_bytes": path.stat().st_size} for rel, path in entries],
            "excluded": ["backups", "tmp", "models", "OS keyring secrets"],
            "note": "Contains provider configuration and supplementary request headers. Store securely.",
        }
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr("manifest.json", json_dumps(manifest))
            for rel, path in entries:
                archive.write(path, rel)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
        db_tmp.unlink(missing_ok=True)
    meta = {
        "filename": target.name,
        "kind": "full",
        "size_bytes": target.stat().st_size,
        "sha256": sha256_file(target),
        "created_at": utcnow(),
        "schema_version": version,
        "contains": "database, projects, voices, quality evidence and speech audio; excludes OS-keyring secrets and models",
    }
    return meta


def _safe_member(name: str) -> str:
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or ".." in normalized.split("/"):
        raise AppError("RESTORE_UNSAFE_PATH", f"Unsafe path in bundle: {name}")
    if normalized == "manifest.json" or normalized == "app.db":
        return normalized
    if not any(normalized.startswith(prefix) for prefix in ("projects/", "voices/", "quality/", "speech/")):
        raise AppError("RESTORE_UNSAFE_PATH", f"Unexpected path in bundle: {name}")
    return normalized


def restore_bundle(bundle_path: str | Path, data_dir: str | Path, *, confirm: bool,
                   active_task_guard: bool = True) -> dict[str, Any]:
    """Offline restoration with validation, pre-restore backup and path safety."""
    if not confirm:
        raise AppError("CONFIRMATION_REQUIRED", "Pass --yes to confirm restoration")
    bundle = Path(bundle_path).expanduser().resolve()
    if not bundle.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Bundle was not found")
    data = Path(data_dir).expanduser().resolve()
    data.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(bundle) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise AppError("BACKUP_INVALID", f"Corrupt zip member: {bad}")
        names = archive.namelist()
        if "manifest.json" not in names or "app.db" not in names:
            raise AppError("RESTORE_MANIFEST_INVALID", "Bundle is missing manifest.json or app.db")
        info = archive.getinfo("manifest.json")
        if info.file_size > MAX_MANIFEST_BYTES:
            raise AppError("RESTORE_MANIFEST_INVALID", "Manifest is too large")
        manifest = json_loads(archive.read("manifest.json").decode("utf-8"), None)
        if not isinstance(manifest, dict) or manifest.get("format") != "revoice-lite-full-v1":
            raise AppError("RESTORE_MANIFEST_INVALID", "Unsupported bundle manifest format")
        if int(manifest.get("schema_version", 0)) > SUPPORTED_SCHEMA:
            raise AppError("SCHEMA_TOO_NEW", "Bundle schema is newer than this application supports")
        safe_names = [_safe_member(name) for name in names if not name.endswith("/")]

        restore_tmp = data / f".restore-{new_id()}"
        restore_tmp.mkdir(parents=True, exist_ok=False)
        try:
            for name in names:
                safe = _safe_member(name)
                if name.endswith("/"):
                    continue
                target = restore_tmp / safe
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, open(target, "wb") as dest:
                    shutil.copyfileobj(source, dest)
            _verify_sqlite(restore_tmp / "app.db")
        except BaseException:
            shutil.rmtree(restore_tmp, ignore_errors=True)
            raise

    # Guard against clobbering a live, busy application.
    if active_task_guard:
        db_file = data / "app.db"
        if db_file.is_file():
            try:
                conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
                try:
                    active = conn.execute(
                        "SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','cancelling')"
                    ).fetchone()[0]
                finally:
                    conn.close()
                if active:
                    shutil.rmtree(restore_tmp, ignore_errors=True)
                    raise AppError("RESTORE_ACTIVE_TASKS", "Stop the server and finish or cancel active tasks before restoring")
            except sqlite3.Error:
                pass

    backup_root = data / "backups"
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = _stamp()
    # Pre-restore safety archive (best effort) and SQLite copy.
    if (data / "app.db").is_file():
        try:
            src = sqlite3.connect(f"file:{data / 'app.db'}?mode=ro", uri=True)
            dst = sqlite3.connect(str(backup_root / f"pre-restore-{stamp}.db"))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        except sqlite3.Error:
            pass
    if active_task_guard:
        pre_zip = backup_root / f"pre-restore-{stamp}.zip"
        with zipfile.ZipFile(pre_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for directory in ("projects", "voices", "quality", "speech"):
                root = data / directory
                if root.is_dir():
                    for path in root.rglob("*"):
                        if path.is_file():
                            archive.write(path, path.relative_to(data).as_posix())

    for name in ("app.db-wal", "app.db-shm"):
        (data / name).unlink(missing_ok=True)
    for directory in ("projects", "voices", "quality", "speech"):
        old = data / directory
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        staged = restore_tmp / directory
        if staged.exists():
            shutil.move(str(staged), str(old))
    shutil.move(str(restore_tmp / "app.db"), str(data / "app.db"))
    shutil.rmtree(restore_tmp, ignore_errors=True)
    (data / "tmp").mkdir(parents=True, exist_ok=True)
    return {"restored": True, "schema_version": int(manifest.get("schema_version", 0)),
            "files": len(safe_names), "pre_restore_backup_dir": str(backup_root)}


def restore_database(backup_path: str | Path, data_dir: str | Path, *, confirm: bool) -> dict[str, Any]:
    if not confirm:
        raise AppError("CONFIRMATION_REQUIRED", "Pass --yes to confirm restoration")
    source = Path(backup_path).expanduser().resolve()
    if not source.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Backup was not found")
    version = _verify_sqlite(source)
    data = Path(data_dir).expanduser().resolve()
    data.mkdir(parents=True, exist_ok=True)
    db_file = data / "app.db"
    if db_file.is_file():
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            try:
                active = conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','cancelling')"
                ).fetchone()[0]
            finally:
                conn.close()
            if active:
                raise AppError("RESTORE_ACTIVE_TASKS", "Finish or cancel active tasks before restoring")
        except sqlite3.Error:
            pass
    backup_root = data / "backups"
    backup_root.mkdir(parents=True, exist_ok=True)
    if db_file.is_file():
        try:
            src = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            dst = sqlite3.connect(str(backup_root / f"pre-restore-{_stamp()}.db"))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        except sqlite3.Error:
            pass
    for name in ("app.db-wal", "app.db-shm"):
        (data / name).unlink(missing_ok=True)
    staged = data / f".restore-db-{new_id()}.tmp"
    shutil.copy2(source, staged)
    os.replace(staged, db_file)
    return {"restored": True, "schema_version": version}
