"""SQLite persistence with explicit migrations and pre-migration backups.

SQLite is the single source of truth for metadata.  Binary media is stored on
disk and registered with size, mime type and SHA-256 checksums.  Every thread
opens an independent connection (no check_same_thread tricks); WAL mode and a
busy timeout make concurrent readers/writers safe.
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .errors import AppError
from .utils import new_id, utcnow


@contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]
    # Table rebuilds that temporarily remove parent tables need foreign keys
    # disabled outside the migration transaction; the runner re-checks them.
    foreign_keys_off: bool = False


V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        description TEXT NOT NULL DEFAULT '',
        source_language TEXT NOT NULL DEFAULT 'auto',
        target_language TEXT NOT NULL DEFAULT 'zh-CN',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    )
    """,
    """
    CREATE TABLE media (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('audio','video')),
        original_name TEXT NOT NULL,
        relative_path TEXT NOT NULL UNIQUE,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
        has_video INTEGER NOT NULL CHECK(has_video IN (0,1)),
        has_audio INTEGER NOT NULL DEFAULT 1 CHECK(has_audio IN (0,1)),
        sample_rate INTEGER,
        channels INTEGER,
        width INTEGER,
        height INTEGER,
        fps REAL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE transcription_versions (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        media_id TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        version_no INTEGER NOT NULL CHECK(version_no >= 1),
        is_current INTEGER NOT NULL DEFAULT 0 CHECK(is_current IN (0,1)),
        provider_info_json TEXT NOT NULL,
        language TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(project_id, version_no)
    )
    """,
    """
    CREATE TABLE segments (
        id TEXT PRIMARY KEY,
        transcription_version_id TEXT NOT NULL REFERENCES transcription_versions(id) ON DELETE CASCADE,
        idx INTEGER NOT NULL CHECK(idx >= 0),
        start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
        end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
        text TEXT NOT NULL DEFAULT '',
        translated_text TEXT NOT NULL DEFAULT '',
        revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
        revision_updated_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(transcription_version_id, idx)
    )
    """,
    """
    CREATE TABLE voice_profiles (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        language TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        relative_path TEXT NOT NULL UNIQUE,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK(duration_ms >= 3000 AND duration_ms <= 30000),
        sample_rate INTEGER NOT NULL CHECK(sample_rate = 24000),
        channels INTEGER NOT NULL CHECK(channels = 1),
        consent_version TEXT NOT NULL,
        consent_text TEXT NOT NULL,
        consent_accepted_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    )
    """,
    """
    CREATE TABLE provider_configs (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        protocol TEXT NOT NULL CHECK(protocol IN ('openai_responses','openai_chat','custom_http')),
        base_url TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        api_key_secret_name TEXT,
        extra_headers_json TEXT NOT NULL DEFAULT '{}',
        timeout_s REAL NOT NULL DEFAULT 30 CHECK(timeout_s > 0 AND timeout_s <= 600),
        max_retries INTEGER NOT NULL DEFAULT 2 CHECK(max_retries >= 0 AND max_retries <= 5),
        capabilities_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    )
    """,
    """
    CREATE TABLE role_bindings (
        role TEXT PRIMARY KEY CHECK(role IN ('translation','quality')),
        provider_id TEXT NOT NULL REFERENCES provider_configs(id) ON DELETE CASCADE,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE cache_entries (
        id TEXT PRIMARY KEY,
        voice_id TEXT NOT NULL REFERENCES voice_profiles(id) ON DELETE RESTRICT,
        text_hash TEXT NOT NULL,
        text_language TEXT NOT NULL DEFAULT 'auto',
        parameters_json TEXT NOT NULL,
        engine_fingerprint TEXT NOT NULL,
        relative_path TEXT NOT NULL UNIQUE,
        mime_type TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
        size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
        sample_rate INTEGER NOT NULL,
        channels INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','invalid')),
        created_at TEXT NOT NULL,
        invalidated_at TEXT,
        UNIQUE(voice_id, text_hash, text_language, parameters_json, engine_fingerprint)
    )
    """,
    """
    CREATE TABLE dubbing_snapshots (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        media_id TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        transcription_version_id TEXT NOT NULL REFERENCES transcription_versions(id) ON DELETE CASCADE,
        segments_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE quality_reports (
        id TEXT PRIMARY KEY,
        snapshot_id TEXT NOT NULL REFERENCES dubbing_snapshots(id) ON DELETE CASCADE,
        version_no INTEGER NOT NULL CHECK(version_no >= 1),
        status TEXT NOT NULL CHECK(status IN ('complete','degraded')),
        overall_verdict TEXT NOT NULL CHECK(overall_verdict IN ('pass','warn','fail')),
        rules_json TEXT NOT NULL,
        ai_status TEXT NOT NULL CHECK(ai_status IN ('succeeded','failed','skipped','unconfigured')),
        ai_result_json TEXT,
        evidence_json TEXT NOT NULL DEFAULT '{}',
        evidence_cleared INTEGER NOT NULL DEFAULT 0 CHECK(evidence_cleared IN (0,1)),
        final_verdict TEXT NOT NULL CHECK(final_verdict IN ('pass','warn','fail')),
        created_at TEXT NOT NULL,
        UNIQUE(snapshot_id, version_no)
    )
    """,
    """
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
        type TEXT NOT NULL CHECK(type IN (
            'project_import','transcribe','translate','dub','quality',
            'subtitle_export','backup','media_delete'
        )),
        status TEXT NOT NULL CHECK(status IN (
            'queued','running','succeeded','failed','cancelled','cancelling','interrupted'
        )),
        progress INTEGER NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 100),
        payload_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT,
        error_code TEXT,
        error_message TEXT,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
        cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE task_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        progress INTEGER,
        data_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE artifacts (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        kind TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
        sha256 TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
)

V2_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX idx_media_project ON media(project_id)",
    "CREATE INDEX idx_transcription_project ON transcription_versions(project_id, version_no)",
    "CREATE UNIQUE INDEX idx_transcription_current ON transcription_versions(project_id) WHERE is_current = 1",
    "CREATE INDEX idx_segments_version ON segments(transcription_version_id, idx)",
    "CREATE INDEX idx_voices_deleted ON voice_profiles(deleted_at)",
    "CREATE INDEX idx_providers_deleted ON provider_configs(deleted_at)",
    "CREATE INDEX idx_cache_lookup ON cache_entries(voice_id, text_hash, text_language, status)",
    "CREATE INDEX idx_snapshots_project ON dubbing_snapshots(project_id, created_at)",
    "CREATE INDEX idx_quality_snapshot ON quality_reports(snapshot_id, version_no)",
    "CREATE INDEX idx_tasks_status ON tasks(status, created_at)",
    "CREATE INDEX idx_tasks_project ON tasks(project_id, status)",
    "CREATE INDEX idx_task_events_task ON task_events(task_id, id)",
    "CREATE INDEX idx_artifacts_project ON artifacts(project_id, kind)",
    "CREATE INDEX idx_projects_deleted ON projects(deleted_at)",
)

V3_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE voice_profiles ADD COLUMN reference_text TEXT NOT NULL DEFAULT ''",
    """
    CREATE TABLE segment_revisions (
        id TEXT PRIMARY KEY,
        segment_id TEXT NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
        transcription_version_id TEXT NOT NULL REFERENCES transcription_versions(id) ON DELETE CASCADE,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        revision_no INTEGER NOT NULL,
        old_text TEXT NOT NULL,
        new_text TEXT NOT NULL,
        old_translated_text TEXT NOT NULL DEFAULT '',
        new_translated_text TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'manual' CHECK(source IN ('manual','translation')),
        created_at TEXT NOT NULL,
        UNIQUE(segment_id, revision_no)
    )
    """,
    """
    CREATE TABLE tts_generations (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        transcription_version_id TEXT NOT NULL REFERENCES transcription_versions(id) ON DELETE CASCADE,
        segment_id TEXT NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
        voice_id TEXT NOT NULL REFERENCES voice_profiles(id) ON DELETE RESTRICT,
        text_hash TEXT NOT NULL,
        text_snapshot TEXT NOT NULL,
        text_language TEXT NOT NULL,
        parameters_json TEXT NOT NULL,
        cache_key TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
        sample_rate INTEGER NOT NULL CHECK(sample_rate = 24000),
        channels INTEGER NOT NULL CHECK(channels = 1),
        cache_hit INTEGER NOT NULL DEFAULT 0 CHECK(cache_hit IN (0,1)),
        force INTEGER NOT NULL DEFAULT 0 CHECK(force IN (0,1)),
        engine_fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_segment_revisions_segment ON segment_revisions(segment_id, revision_no)",
    "CREATE INDEX idx_segment_revisions_project ON segment_revisions(project_id, created_at)",
    "CREATE INDEX idx_tts_generations_segment ON tts_generations(segment_id, voice_id, created_at)",
    "CREATE INDEX idx_tts_generations_project ON tts_generations(project_id, created_at)",
)

V4_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE cache_entries_v4 (
        id TEXT PRIMARY KEY,
        voice_id TEXT NOT NULL REFERENCES voice_profiles(id) ON DELETE RESTRICT,
        text_hash TEXT NOT NULL,
        text_language TEXT NOT NULL DEFAULT 'auto',
        parameters_json TEXT NOT NULL,
        engine_fingerprint TEXT NOT NULL,
        relative_path TEXT NOT NULL UNIQUE,
        mime_type TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
        size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
        sample_rate INTEGER NOT NULL,
        channels INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','invalid')),
        created_at TEXT NOT NULL,
        invalidated_at TEXT
    )
    """,
    """
    INSERT INTO cache_entries_v4(
        id, voice_id, text_hash, text_language, parameters_json, engine_fingerprint,
        relative_path, mime_type, sha256, duration_ms, size_bytes, sample_rate,
        channels, status, created_at, invalidated_at
    )
    SELECT id, voice_id, text_hash, text_language, parameters_json, engine_fingerprint,
           relative_path, mime_type, sha256, duration_ms, size_bytes, sample_rate,
           channels, status, created_at, invalidated_at
      FROM cache_entries
    """,
    "DROP TABLE cache_entries",
    "ALTER TABLE cache_entries_v4 RENAME TO cache_entries",
    """
    CREATE UNIQUE INDEX uq_cache_active
        ON cache_entries(voice_id, text_hash, text_language, parameters_json, engine_fingerprint)
     WHERE status = 'active'
    """,
    "CREATE INDEX idx_cache_lookup ON cache_entries(voice_id, text_hash, text_language, status)",
)

V5_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE role_bindings_v5 (
        role TEXT PRIMARY KEY CHECK(role IN ('translation','quality','match')),
        provider_id TEXT NOT NULL REFERENCES provider_configs(id) ON DELETE CASCADE,
        updated_at TEXT NOT NULL
    )
    """,
    """
    INSERT INTO role_bindings_v5(role, provider_id, updated_at)
    SELECT role, provider_id, updated_at FROM role_bindings
    """,
    "DROP TABLE role_bindings",
    "ALTER TABLE role_bindings_v5 RENAME TO role_bindings",
    """
    CREATE TABLE tasks_v5 (
        id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
        type TEXT NOT NULL CHECK(type IN (
            'project_import','transcribe','translate','dub','quality','match',
            'subtitle_export','backup','media_delete'
        )),
        status TEXT NOT NULL CHECK(status IN (
            'queued','running','succeeded','failed','cancelled','cancelling','interrupted'
        )),
        progress INTEGER NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 100),
        payload_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT,
        error_code TEXT,
        error_message TEXT,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
        cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    INSERT INTO tasks_v5(
        id, project_id, type, status, progress, payload_json, result_json, error_code,
        error_message, attempts, cancel_requested, created_at, started_at, finished_at, updated_at
    )
    SELECT id, project_id, type, status, progress, payload_json, result_json, error_code,
           error_message, attempts, cancel_requested, created_at, started_at, finished_at, updated_at
      FROM tasks
    """,
    "DROP TABLE tasks",
    "ALTER TABLE tasks_v5 RENAME TO tasks",
    "CREATE INDEX idx_tasks_status ON tasks(status, created_at)",
    "CREATE INDEX idx_tasks_project ON tasks(project_id, status)",
    """
    CREATE TABLE match_reports (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        media_id TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        transcription_version_id TEXT REFERENCES transcription_versions(id) ON DELETE SET NULL,
        source TEXT NOT NULL CHECK(source IN ('transcription','text')),
        voice_id TEXT,
        timeline_mode TEXT NOT NULL CHECK(timeline_mode IN ('transcription','estimated','tts')),
        language TEXT,
        status TEXT NOT NULL CHECK(status IN ('complete','degraded')),
        verdict TEXT CHECK(verdict IN ('match','partial','mismatch')),
        match_score REAL,
        confidence REAL NOT NULL DEFAULT 0,
        dimensions_json TEXT NOT NULL DEFAULT '{}',
        segments_json TEXT NOT NULL DEFAULT '[]',
        mismatches_json TEXT NOT NULL DEFAULT '[]',
        local_checks_json TEXT NOT NULL DEFAULT '[]',
        ai_status TEXT NOT NULL CHECK(ai_status IN ('succeeded','failed','unconfigured')),
        ai_result_json TEXT,
        summary TEXT NOT NULL DEFAULT '',
        evidence_json TEXT NOT NULL DEFAULT '{}',
        evidence_cleared INTEGER NOT NULL DEFAULT 0 CHECK(evidence_cleared IN (0,1)),
        weights_json TEXT NOT NULL DEFAULT '{}',
        thresholds_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_match_reports_project ON match_reports(project_id, created_at)",
    "CREATE INDEX idx_match_reports_media ON match_reports(media_id, created_at)",
)

V6_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE tasks_v6 (
        id TEXT PRIMARY KEY,
        project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
        type TEXT NOT NULL CHECK(type IN (
            'project_import','transcribe','translate','dub','speech','quality','match',
            'subtitle_export','backup','media_delete'
        )),
        status TEXT NOT NULL CHECK(status IN (
            'queued','running','succeeded','failed','cancelled','cancelling','interrupted'
        )),
        progress INTEGER NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 100),
        payload_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT,
        error_code TEXT,
        error_message TEXT,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
        cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    INSERT INTO tasks_v6(
        id, project_id, type, status, progress, payload_json, result_json, error_code,
        error_message, attempts, cancel_requested, created_at, started_at, finished_at, updated_at
    )
    SELECT id, project_id, type, status, progress, payload_json, result_json, error_code,
           error_message, attempts, cancel_requested, created_at, started_at, finished_at, updated_at
      FROM tasks
    """,
    "DROP TABLE tasks",
    "ALTER TABLE tasks_v6 RENAME TO tasks",
    "CREATE INDEX idx_tasks_status ON tasks(status, created_at)",
    "CREATE INDEX idx_tasks_project ON tasks(project_id, status)",
    """
    CREATE TABLE speech_generations (
        id TEXT PRIMARY KEY,
        voice_id TEXT NOT NULL REFERENCES voice_profiles(id),
        voice_name TEXT NOT NULL,
        language TEXT NOT NULL,
        text TEXT NOT NULL,
        text_sha256 TEXT NOT NULL,
        chunk_count INTEGER NOT NULL,
        relative_path TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        duration_ms INTEGER NOT NULL,
        sample_rate INTEGER NOT NULL,
        channels INTEGER NOT NULL,
        task_id TEXT,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_speech_generations_created ON speech_generations(created_at DESC, id DESC)",
)

MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial schema", V1_STATEMENTS),
    Migration(2, "query indexes", V2_STATEMENTS),
    Migration(3, "voice reference text, segment revisions and tts history", V3_STATEMENTS),
    Migration(4, "retain invalidated tts cache entries alongside active replacements", V4_STATEMENTS),
    Migration(5, "ai match reports and task/provider roles", V5_STATEMENTS, foreign_keys_off=True),
    Migration(6, "standalone speech generation history and task type", V6_STATEMENTS, foreign_keys_off=True),
)


def backup_sqlite(source: str | Path, destination: str | Path) -> Path:
    """Create a consistent online SQLite backup at ``destination``."""
    src_path = Path(source)
    dst_path = Path(destination)
    if not src_path.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Database file does not exist")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = dst_path.with_name(f".{dst_path.name}.{new_id()[:8]}.tmp")
    src = sqlite3.connect(str(src_path), timeout=30)
    dst = sqlite3.connect(str(temporary), timeout=30)
    try:
        src.backup(dst)
        row = dst.execute("PRAGMA integrity_check").fetchone()
        if not row or row[0] != "ok":
            raise AppError("BACKUP_INVALID", "SQLite backup failed integrity check")
        dst.commit()
    except BaseException:
        src.close()
        dst.close()
        temporary.unlink(missing_ok=True)
        raise
    src.close()
    dst.close()
    os.replace(temporary, dst_path)
    return dst_path


class Database:
    def __init__(
        self,
        path: str | Path,
        backups_dir: str | Path | None = None,
        *,
        migrations: Iterable[Migration] | None = None,
    ) -> None:
        self.path = Path(path)
        self.backups_dir = Path(backups_dir) if backups_dir else self.path.parent / "backups"
        self.migrations: tuple[Migration, ...] = tuple(migrations or MIGRATIONS)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.path),
            timeout=30,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists() and self.path.stat().st_size > 0
        conn = self.connect()
        try:
            self.migrate(conn, existed=existed)
        finally:
            conn.close()

    @staticmethod
    def schema_version(conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if not row:
            return 0
        current = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
        return int(current["v"] if current else 0)

    @staticmethod
    def _backup_path(backups_dir: Path, version: int) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return backups_dir / f"pre_migration_v{version}_{stamp}_{new_id()[:6]}.db"

    def migrate(self, conn: sqlite3.Connection, *, existed: bool | None = None) -> None:
        migrations = sorted(self.migrations, key=lambda m: m.version)
        if not migrations:
            return
        versions = [m.version for m in migrations]
        if len(set(versions)) != len(versions):
            raise ValueError("duplicate migration versions")
        latest = versions[-1]
        if existed is None:
            existed = True
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        current = self.schema_version(conn)
        if current > latest:
            raise AppError(
                "SCHEMA_TOO_NEW",
                "Database schema is newer than this application supports",
                details={"database_version": current, "supported_version": latest},
            )
        pending = [m for m in migrations if m.version > current]
        if not pending:
            return
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        for migration in pending:
            if existed or current > 0:
                backup_path = self._backup_path(self.backups_dir, current)
                backup_sqlite(self.path, backup_path)
            fk_was_on = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
            try:
                if migration.foreign_keys_off and fk_was_on:
                    # PRAGMA foreign_keys is ignored inside a transaction.
                    conn.execute("PRAGMA foreign_keys = OFF")
                try:
                    with transaction(conn, immediate=True):
                        for statement in migration.statements:
                            conn.execute(statement)
                        if migration.foreign_keys_off:
                            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                            if violations:
                                raise AppError(
                                    "INTERNAL_ERROR",
                                    f"Database migration {migration.version} produced foreign key violations",
                                    details={"violations": [tuple(row) for row in violations[:10]]},
                                )
                        conn.execute(
                            "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                            (migration.version, migration.name, utcnow()),
                        )
                except sqlite3.Error as exc:
                    raise AppError(
                        "INTERNAL_ERROR",
                        f"Database migration {migration.version} failed: {exc}",
                    ) from exc
            finally:
                if migration.foreign_keys_off and fk_was_on:
                    conn.execute("PRAGMA foreign_keys = ON")
            current = migration.version

    def backup_to(self, destination: str | Path) -> Path:
        return backup_sqlite(self.path, destination)

    def ping(self) -> float:
        start = time.perf_counter()
        conn = self.connect()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        return (time.perf_counter() - start) * 1000.0


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict]:
    return [dict(row) for row in rows]
