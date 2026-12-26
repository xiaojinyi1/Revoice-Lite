from __future__ import annotations

import contextlib
import sqlite3

import pytest

from revoice_lite.db import MIGRATIONS, Database, transaction
from revoice_lite.errors import AppError


def test_pending_migrations_back_up_before_upgrade_and_are_idempotent(tmp_path):
    path = tmp_path / "app.db"
    backups_dir = tmp_path / "backups"

    old_db = Database(path, backups_dir, migrations=MIGRATIONS[:2])
    old_db.initialize()
    with contextlib.closing(old_db.connect()) as conn:
        assert old_db.schema_version(conn) == 2

    upgraded = Database(path, backups_dir)
    upgraded.initialize()
    with contextlib.closing(upgraded.connect()) as conn:
        assert upgraded.schema_version(conn) == MIGRATIONS[-1].version

    backups = sorted(backups_dir.glob("pre_migration_v2_*.db"))
    assert backups, "upgrading an existing database must create a pre-migration backup"
    with contextlib.closing(sqlite3.connect(str(backups[0]))) as conn:
        conn.row_factory = sqlite3.Row
        assert Database.schema_version(conn) == 2

    upgrade_backups = sorted(backups_dir.glob("pre_migration_*.db"))
    assert upgrade_backups

    # Re-running initialization with no pending migration must not create more backups.
    upgraded.initialize()
    assert sorted(backups_dir.glob("pre_migration_*.db")) == upgrade_backups


def test_database_newer_than_supported_schema_is_rejected(tmp_path):
    path = tmp_path / "app.db"
    backups_dir = tmp_path / "backups"
    Database(path, backups_dir).initialize()

    older_app = Database(path, backups_dir, migrations=MIGRATIONS[:2])
    with pytest.raises(AppError) as excinfo:
        older_app.initialize()
    assert excinfo.value.code == "SCHEMA_TOO_NEW"


def test_v6_migration_preserves_tasks_and_adds_speech(tmp_path):
    path = tmp_path / "app.db"
    backups_dir = tmp_path / "backups"
    old_db = Database(path, backups_dir, migrations=MIGRATIONS[:5])
    old_db.initialize()
    with contextlib.closing(old_db.connect()) as conn:
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO tasks(
                    id, project_id, type, status, progress, payload_json,
                    result_json, error_code, error_message, attempts,
                    cancel_requested, created_at, started_at, finished_at, updated_at
                ) VALUES (?, NULL, 'backup', 'succeeded', 100, '{}', ?, NULL, NULL, 1, 0, ?, ?, ?, ?)
                """,
                (
                    "task-old", '{"filename": "full.zip"}', "2026-01-01T00:00:00Z",
                    "2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z", "2026-01-01T00:00:02Z",
                ),
            )

    upgraded = Database(path, backups_dir)
    upgraded.initialize()
    with contextlib.closing(upgraded.connect()) as conn:
        assert upgraded.schema_version(conn) == MIGRATIONS[-1].version == 6
        old = conn.execute("SELECT * FROM tasks WHERE id = 'task-old'").fetchone()
        assert old is not None
        assert dict(old) == {
            "id": "task-old", "project_id": None, "type": "backup", "status": "succeeded",
            "progress": 100, "payload_json": "{}", "result_json": '{"filename": "full.zip"}',
            "error_code": None, "error_message": None, "attempts": 1, "cancel_requested": 0,
            "created_at": "2026-01-01T00:00:00Z", "started_at": "2026-01-01T00:00:01Z",
            "finished_at": "2026-01-01T00:00:02Z", "updated_at": "2026-01-01T00:00:02Z",
        }
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO tasks(id, project_id, type, status, created_at, updated_at)
                VALUES (?, NULL, 'speech', 'queued', ?, ?)
                """,
                ("task-speech", "2026-01-01T00:00:03Z", "2026-01-01T00:00:03Z"),
            )
        speech_task = conn.execute(
            "SELECT type, project_id FROM tasks WHERE id = 'task-speech'"
        ).fetchone()
        assert speech_task is not None
        assert speech_task["type"] == "speech"
        assert speech_task["project_id"] is None
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(speech_generations)")]
        assert columns == [
            "id", "voice_id", "voice_name", "language", "text", "text_sha256",
            "chunk_count", "relative_path", "mime_type", "size_bytes", "sha256",
            "duration_ms", "sample_rate", "channels", "task_id", "created_at",
        ]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
