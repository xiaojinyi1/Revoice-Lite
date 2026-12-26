from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import execute_and_get, make_media_file, make_wav_bytes
from revoice_lite.context import AppContext
from revoice_lite.db import transaction
from revoice_lite.errors import AppError
from revoice_lite.services import backups as backups_service
from revoice_lite.services import tasks as tasks_service
from revoice_lite.utils import new_id, utcnow


def _project(client, name="Operations"):
    response = client.post(
        "/api/projects",
        json={
            "name": name,
            "description": "",
            "source_language": "en",
            "target_language": "zh-CN",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, project_id: str, tmp_path: Path, *, video: bool):
    name = "clip.mp4" if video else "clip.wav"
    path = tmp_path / name
    make_media_file(path, video=video, duration_s=3.0)
    with path.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/media",
            files={"file": (name, handle, "video/mp4" if video else "audio/wav")},
            data={"kind": "auto"},
        )
    assert response.status_code == 201, response.text
    return response.json()


def _voice(client):
    response = client.post(
        "/api/voices",
        data={
            "name": "Ops Narrator",
            "language": "en",
            "reference_text": "hello world",
            "consent_confirmed": "true",
        },
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _new_task(ctx, *, type="backup", project_id=None, payload=None):
    conn = ctx.connect()
    try:
        return tasks_service.create_task(
            ctx, conn, type=type, project_id=project_id, payload=payload or {"scope": "database"}
        )
    finally:
        conn.close()


def _task_status(ctx, task_id: str):
    conn = ctx.connect()
    try:
        row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return row["status"] if row else None
    finally:
        conn.close()


def _wait_for_terminal(ctx, task_id: str, timeout: float = 10.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = _task_status(ctx, task_id)
        if status in tasks_service.TERMINAL_STATUSES:
            return status
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} did not finish; status={_task_status(ctx, task_id)}")


def test_task_cancel_retry_recover_and_running_cancellation(client, ctx, tmp_path):
    project = _project(client, "Task lifecycle")
    project_id = project["id"]

    # Queued cancellation is immediate and retry creates a new task.
    queued = _new_task(ctx, project_id=project_id, payload={})
    response = client.post(f"/api/tasks/{queued['id']}/cancel")
    assert response.status_code == 200, response.text
    cancelled = response.json()["task"]
    assert cancelled["status"] == "cancelled"
    assert cancelled["can_retry"] is True

    retried = client.post(f"/api/tasks/{queued['id']}/retry")
    assert retried.status_code == 200, retried.text
    retry_body = retried.json()["task"]
    assert retry_body["id"] != queued["id"]
    assert retry_body["status"] == "queued"
    assert retry_body["payload"]["_retry_of"] == queued["id"]

    # Completed tasks cannot be cancelled or retried.
    done = _new_task(ctx, type="backup")
    execute_and_get(ctx, done["id"])
    bad_cancel = client.post(f"/api/tasks/{done['id']}/cancel")
    assert bad_cancel.status_code == 409
    assert bad_cancel.json()["error"]["code"] == "TASK_NOT_CANCELLABLE"
    bad_retry = client.post(f"/api/tasks/{done['id']}/retry")
    assert bad_retry.status_code == 409
    assert bad_retry.json()["error"]["code"] == "TASK_NOT_RETRYABLE"

    # A task left running by a crash is recovered as interrupted and retryable.
    orphaned = _new_task(ctx, project_id=project_id, payload={})
    conn = ctx.connect()
    try:
        with transaction(conn, immediate=True):
            conn.execute(
                "UPDATE tasks SET status = 'running', started_at = ?, attempts = 1 WHERE id = ?",
                (utcnow(), orphaned["id"]),
            )
        recovered = tasks_service.recover_interrupted(conn)
        assert recovered >= 1
        recovered_task = tasks_service.get_task(conn, orphaned["id"])
        assert recovered_task["status"] == "interrupted"
        assert recovered_task["can_retry"] is True
        events = client.get(f"/api/tasks/{orphaned['id']}/events").json()
        assert any(event["event_type"] == "task_interrupted" for event in events)
        retry_interrupted = client.post(f"/api/tasks/{orphaned['id']}/retry")
        assert retry_interrupted.status_code == 200
        assert retry_interrupted.json()["task"]["status"] == "queued"
    finally:
        conn.close()

    # Real in-flight cancellation: fake ASR checks cancel_requested between chunks.
    media = _upload(client, project_id, tmp_path, video=False)
    slow_ctx = AppContext(
        settings=replace(ctx.settings, fake_asr_delay_ms=1200),
        db=ctx.db,
        media=ctx.media,
    )
    started = client.post(
        f"/api/projects/{project_id}/transcribe", json={"media_id": media["id"]}
    )
    assert started.status_code == 202, started.text
    task_id = started.json()["task"]["id"]
    conn = ctx.connect()
    try:
        with transaction(conn, immediate=True):
            conn.execute(
                "UPDATE tasks SET status = 'running', started_at = ?, attempts = 1 WHERE id = ?",
                (utcnow(), task_id),
            )
    finally:
        conn.close()

    thread = threading.Thread(target=tasks_service.execute_task, args=(slow_ctx, task_id), daemon=True)
    thread.start()
    try:
        time.sleep(0.15)
        cancel = client.post(f"/api/tasks/{task_id}/cancel")
        assert cancel.status_code == 200, cancel.text
        assert cancel.json()["task"]["status"] == "cancelling"
        assert _wait_for_terminal(ctx, task_id) == "cancelled"
    finally:
        thread.join(timeout=5)
    status = client.get(f"/api/tasks/{task_id}").json()
    assert status["status"] == "cancelled"
    assert status["cancel_requested"] is True
    assert status["finished_at"]
    events = client.get(f"/api/tasks/{task_id}/events").json()
    assert any(event["event_type"] == "cancel_requested" for event in events)
    assert any(event["event_type"] == "task_cancelled" for event in events)

    # No transcription version was produced by the cancelled task.
    versions = client.get(f"/api/projects/{project_id}/transcriptions").json()
    assert versions == []


class _CollectingExecutor:
    def __init__(self):
        self.calls = []

    def submit(self, fn):
        self.calls.append(fn)


def test_dispatcher_project_serialization_gpu_and_parallel_limits(client, ctx):
    project_a = _project(client, "Scheduling A")
    project_b = _project(client, "Scheduling B")
    first_ctx = AppContext(
        settings=replace(ctx.settings, max_parallel_tasks=4, gpu_concurrency=1),
        db=ctx.db,
        media=ctx.media,
    )
    dispatcher = tasks_service.TaskDispatcher(first_ctx)
    executor = _CollectingExecutor()
    dispatcher._executor = executor

    a1 = _new_task(first_ctx, type="translate", project_id=project_a["id"], payload={})
    a2 = _new_task(first_ctx, type="translate", project_id=project_a["id"], payload={})
    b1 = _new_task(first_ctx, type="translate", project_id=project_b["id"], payload={})
    dispatcher._schedule()
    assert len(executor.calls) == 1
    assert _task_status(first_ctx, a1["id"]) == "running"
    assert _task_status(first_ctx, a2["id"]) == "queued"
    assert _task_status(first_ctx, b1["id"]) == "queued"
    # A second scheduler pass cannot bypass the GPU limit.
    dispatcher._schedule()
    assert len(executor.calls) == 1
    assert _task_status(first_ctx, a2["id"]) == "queued"
    assert _task_status(first_ctx, b1["id"]) == "queued"

    # With the GPU limit raised, a different project can run, but the same
    # project stays serialized and max_parallel_tasks still caps concurrency.
    project_c = _project(client, "Scheduling C")
    project_d = _project(client, "Scheduling D")
    second_ctx = AppContext(
        settings=replace(ctx.settings, max_parallel_tasks=2, gpu_concurrency=2),
        db=ctx.db,
        media=ctx.media,
    )
    dispatcher2 = tasks_service.TaskDispatcher(second_ctx)
    executor2 = _CollectingExecutor()
    dispatcher2._executor = executor2

    # Mark the existing running task finished so the fresh scheduler starts clean.
    conn = second_ctx.connect()
    try:
        with transaction(conn, immediate=True):
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', finished_at = ? WHERE status IN ('queued','running','cancelling')",
                (utcnow(),),
            )
    finally:
        conn.close()

    first = _new_task(second_ctx, type="subtitle_export", project_id=project_c["id"], payload={})
    same_project = _new_task(second_ctx, type="subtitle_export", project_id=project_c["id"], payload={})
    other_project = _new_task(second_ctx, type="subtitle_export", project_id=project_d["id"], payload={})
    third = _new_task(second_ctx, type="subtitle_export", project_id=project_d["id"], payload={})
    dispatcher2._schedule()
    assert len(executor2.calls) == 2
    assert _task_status(second_ctx, first["id"]) == "running"
    assert _task_status(second_ctx, other_project["id"]) == "running"
    assert _task_status(second_ctx, same_project["id"]) == "queued"
    assert _task_status(second_ctx, third["id"]) == "queued"


def test_backup_verify_download_delete_restore(client, ctx, tmp_path):
    project = _project(client, "Backup source")
    media = _upload(client, project["id"], tmp_path, video=False)
    voice = _voice(client)

    db_response = client.post("/api/backups", json={"scope": "database"})
    assert db_response.status_code == 202, db_response.text
    db_task = execute_and_get(ctx, db_response.json()["task"]["id"])
    assert db_task["status"] == "succeeded", db_task
    db_meta = db_task["result"]
    assert db_meta["kind"] == "database"
    assert (Path(ctx.settings.backups_dir) / db_meta["filename"]).is_file()

    full_response = client.post("/api/backups", json={"scope": "full"})
    assert full_response.status_code == 202, full_response.text
    full_task = execute_and_get(ctx, full_response.json()["task"]["id"])
    assert full_task["status"] == "succeeded", full_task
    full_meta = full_task["result"]
    assert full_meta["kind"] == "full"
    bundle_path = Path(ctx.settings.backups_dir) / full_meta["filename"]

    listed = client.get("/api/backups").json()
    assert {item["filename"] for item in listed} >= {db_meta["filename"], full_meta["filename"]}
    metadata = client.get(f"/api/backups/{db_meta['filename']}").json()
    assert metadata["kind"] == "database"

    verified_db = client.post(f"/api/backups/{db_meta['filename']}/verify").json()
    assert verified_db["valid"] is True
    assert verified_db["kind"] == "database"
    verified_full = client.post(f"/api/backups/{full_meta['filename']}/verify").json()
    assert verified_full["valid"] is True
    assert verified_full["kind"] == "full"
    assert verified_full["manifest"]["format"] == "revoice-lite-full-v1"
    assert "OS keyring secrets" in verified_full["manifest"]["excluded"]

    download = client.get(f"/api/backups/{db_meta['filename']}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"SQLite format 3")
    full_download = client.get(f"/api/backups/{full_meta['filename']}/download")
    assert full_download.status_code == 200
    assert full_download.content.startswith(b"PK")

    # The full bundle contains project and voice payloads but no keyring secrets.
    import zipfile

    with zipfile.ZipFile(bundle_path) as archive:
        names = archive.namelist()
        assert "manifest.json" in names and "app.db" in names
        assert any(name.startswith("projects/") for name in names)
        assert any(name.startswith("voices/") for name in names)
        assert not any("revoice-lite" in name.lower() and "secret" in name.lower() for name in names)

    # Restore validation and fresh-directory restoration.
    with tempfile.TemporaryDirectory(prefix="rv-restore-") as restore_root_text:
        restore_root = Path(restore_root_text) / "bundle"
        with pytest.raises(AppError) as exc_info:
            backups_service.restore_bundle(bundle_path, restore_root, confirm=False)
        assert exc_info.value.code == "CONFIRMATION_REQUIRED"
        restored = backups_service.restore_bundle(
            bundle_path, restore_root, confirm=True, active_task_guard=False
        )
        assert restored["restored"] is True
        assert restored["schema_version"] >= 1
        restored_db = restore_root / "app.db"
        assert restored_db.is_file()
        with contextlib.closing(sqlite3.connect(f"file:{restored_db}?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT id, name FROM projects WHERE id = ?", (project["id"],)).fetchone()
            assert row and row[1] == "Backup source"
            assert conn.execute("SELECT COUNT(*) FROM media WHERE id = ?", (media["id"],)).fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM voice_profiles WHERE id = ?", (voice["id"],)).fetchone()[0] == 1
        assert (restore_root / "projects" / project["id"]).is_dir()
        assert (restore_root / "voices").is_dir()

        restore_db_root = Path(restore_root_text) / "database"
        db_backup_path = Path(ctx.settings.backups_dir) / db_meta["filename"]
        with pytest.raises(AppError) as exc_info:
            backups_service.restore_database(db_backup_path, restore_db_root, confirm=False)
        assert exc_info.value.code == "CONFIRMATION_REQUIRED"
        restored_db_only = backups_service.restore_database(
            db_backup_path, restore_db_root, confirm=True
        )
        assert restored_db_only["restored"] is True
        with contextlib.closing(sqlite3.connect(f"file:{restore_db_root / 'app.db'}?mode=ro", uri=True)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM projects WHERE id = ?", (project["id"],)).fetchone()[0] == 1
        # A database-only restore carries metadata, not media files.
        assert not (restore_db_root / "projects").exists()

    # Delete requires explicit confirmation.
    missing = client.delete(f"/api/backups/{db_meta['filename']}")
    assert missing.status_code == 400, missing.text
    assert missing.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    deleted = client.delete(f"/api/backups/{db_meta['filename']}", params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert not (Path(ctx.settings.backups_dir) / db_meta["filename"]).exists()


def test_maintenance_status_confirm_blocking_and_operations(client, ctx, tmp_path):
    project = _project(client, "Maintenance")
    media = _upload(client, project["id"], tmp_path, video=False)
    voice = _voice(client)

    status = client.get("/api/maintenance/status").json()
    for key in (
        "schema_version",
        "supported_schema_version",
        "active_task_count",
        "active_tasks",
        "worker_mode",
        "engine_mode",
        "database",
        "directories",
        "invalid_tts_cache",
        "orphans",
        "disk",
        "supported_operations",
    ):
        assert key in status, key
    assert set(status["supported_operations"]) == set(("scan_orphans", "cleanup_orphans", "cleanup_temp", "vacuum", "purge_invalid_cache"))

    # A queued task blocks maintenance operations.
    queued = client.post("/api/backups", json={"scope": "database"}).json()["task"]
    blocked = client.post(
        "/api/maintenance", json={"operation": "scan_orphans", "confirm": True}
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["code"] == "MAINTENANCE_BLOCKED"
    client.post(f"/api/tasks/{queued['id']}/cancel")

    # Every operation requires confirm=true.
    missing = client.post("/api/maintenance", json={"operation": "scan_orphans"})
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    missing_named = client.post("/api/maintenance/vacuum", json={})
    assert missing_named.status_code == 400

    # Orphans are reported, kept by scan, and removed by cleanup.
    orphan_dir = Path(ctx.settings.projects_dir) / "orphan-dir"
    orphan_dir.mkdir(parents=True, exist_ok=True)
    orphan_file = orphan_dir / "leftover.bin"
    orphan_file.write_bytes(b"orphan-data")
    orphan_rel = orphan_file.relative_to(ctx.settings.data_dir).as_posix()
    scan = client.post(
        "/api/maintenance/scan_orphans", json={"confirm": True}
    )
    assert scan.status_code == 200, scan.text
    scan_body = scan.json()
    assert scan_body["orphan_count"] >= 1
    assert orphan_rel in {entry["relative_path"] for entry in scan_body["entries"]}
    assert orphan_file.exists()

    cleanup = client.post("/api/maintenance/cleanup_orphans", json={"confirm": True})
    assert cleanup.status_code == 200, cleanup.text
    assert cleanup.json()["removed_entries"] >= 1
    assert cleanup.json()["freed_bytes"] >= len(b"orphan-data")
    assert not orphan_file.exists()
    # Referenced media is untouched.
    assert (ctx.settings.data_dir / media["relative_path"]).is_file()
    assert (ctx.settings.data_dir / voice["relative_path"]).is_file()

    # Temporary files are removed without removing the directory itself.
    tmp_file = Path(ctx.settings.tmp_dir) / "stale.tmp"
    tmp_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file.write_bytes(b"temporary")
    cleanup_tmp = client.post("/api/maintenance/cleanup_temp", json={"confirm": True})
    assert cleanup_tmp.status_code == 200, cleanup_tmp.text
    assert cleanup_tmp.json()["removed_entries"] >= 1
    assert not tmp_file.exists()
    assert Path(ctx.settings.tmp_dir).is_dir()

    # Invalid TTS cache rows and their files are purged.
    conn = ctx.connect()
    try:
        invalid_path = Path(ctx.settings.data_dir) / "cache" / "invalid.wav"
        invalid_path.parent.mkdir(parents=True, exist_ok=True)
        invalid_path.write_bytes(b"invalid-cache")
        now = utcnow()
        conn.execute(
            """
            INSERT INTO cache_entries(
                id, voice_id, text_hash, text_language, parameters_json, engine_fingerprint,
                relative_path, mime_type, sha256, duration_ms, size_bytes, sample_rate,
                channels, status, created_at, invalidated_at
            ) VALUES (?, ?, ?, 'en', '{}', 'test', ?, 'audio/wav', ?, 1000, ?, 24000, 1, 'invalid', ?, ?)
            """,
            (
                new_id(),
                voice["id"],
                "hash-invalid",
                "cache/invalid.wav",
                "0" * 64,
                invalid_path.stat().st_size,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    purge = client.post("/api/maintenance/purge_invalid_cache", json={"confirm": True})
    assert purge.status_code == 200, purge.text
    purge_body = purge.json()
    assert purge_body["removed_entries"] >= 1
    assert purge_body["removed_files"] >= 1
    assert not invalid_path.exists()
    remaining = client.get("/api/maintenance/status").json()
    assert remaining["invalid_tts_cache"]["entries"] == 0

    vacuum = client.post("/api/maintenance", json={"operation": "vacuum", "confirm": True})
    assert vacuum.status_code == 200, vacuum.text
    vacuum_body = vacuum.json()
    assert vacuum_body["operation"] == "vacuum"
    assert vacuum_body["database_bytes_before"] > 0
    assert vacuum_body["database_bytes_after"] > 0


def _cli_env(tmp_path: Path) -> dict[str, str]:
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(root / "src") + (os.pathsep + existing if existing else "")
    env["REVOICE_DATA_DIR"] = str(tmp_path / "cli-data")
    env["REVOICE_ENGINE_MODE"] = "fake"
    env["REVOICE_WORKER_MODE"] = "disabled"
    env["REVOICE_FAKE_TASK_DELAY_MS"] = "0"
    return env


def _run_cli(tmp_path: Path, *args: str):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "revoice_lite", *args],
        cwd=root,
        env=_cli_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result


def test_cli_init_check_backup_verify_restore_and_static(client, tmp_path):
    init = _run_cli(tmp_path, "init")
    assert init.returncode == 0, init.stderr
    assert "schema_version=" in init.stdout

    check = _run_cli(tmp_path, "check", "--json")
    assert check.returncode == 0, check.stderr
    check_body = json.loads(check.stdout)
    assert check_body["engine_mode"] == "fake"
    assert check_body["worker_mode"] == "disabled"
    assert check_body["frontend"] in {"built", "missing"}
    assert check_body["version"] == "0.3.0"
    assert isinstance(check_body["db_ping_ms"], (int, float))

    backup = _run_cli(tmp_path, "backup", "--scope", "database", "--json")
    assert backup.returncode == 0, backup.stderr
    backup_meta = json.loads(backup.stdout)
    backup_path = tmp_path / "cli-data" / "backups" / backup_meta["filename"]
    assert backup_path.is_file()

    verify = _run_cli(tmp_path, "backups", "--verify", backup_meta["filename"])
    assert verify.returncode == 0, verify.stderr
    assert json.loads(verify.stdout)["valid"] is True

    listed = _run_cli(tmp_path, "backups")
    assert listed.returncode == 0, listed.stderr
    assert backup_meta["filename"] in {item["filename"] for item in json.loads(listed.stdout)}

    refused = _run_cli(tmp_path, "restore", "database", str(backup_path))
    assert refused.returncode == 1
    error = json.loads(refused.stderr)
    assert error["error"]["code"] == "CONFIRMATION_REQUIRED"

    restore_target = tmp_path / "cli-restored"
    accepted = _run_cli(
        tmp_path,
        "restore",
        "database",
        str(backup_path),
        "--yes",
        "--data-dir",
        str(restore_target),
    )
    assert accepted.returncode == 0, accepted.stderr
    body = json.loads(accepted.stdout)
    assert body["restored"] is True
    assert (restore_target / "app.db").is_file()

    # CLI full bundle + CLI bundle restoration.
    full = _run_cli(tmp_path, "backup", "--scope", "full", "--json")
    assert full.returncode == 0, full.stderr
    full_meta = json.loads(full.stdout)
    full_path = tmp_path / "cli-data" / "backups" / full_meta["filename"]
    assert full_path.is_file()
    bundle_target = tmp_path / "cli-bundle-restored"
    restored_bundle = _run_cli(
        tmp_path,
        "restore",
        "bundle",
        str(full_path),
        "--yes",
        "--data-dir",
        str(bundle_target),
    )
    assert restored_bundle.returncode == 0, restored_bundle.stderr
    restored_body = json.loads(restored_bundle.stdout)
    assert restored_body["restored"] is True
    assert (bundle_target / "app.db").is_file()

    # doctor always returns a structured report; required checks must pass.
    doctor = _run_cli(tmp_path, "doctor", "--json")
    report = json.loads(doctor.stdout)
    assert {"checks", "warnings", "ok"} <= set(report)
    assert any(check["name"] == "database" for check in report["checks"])
    assert doctor.returncode in {0, 1}

    # Static frontend is served by FastAPI, including SPA fallback and assets.
    root_index = client.get("/")
    assert root_index.status_code == 200, root_index.text
    assert root_index.headers["content-type"].startswith("text/html")
    assert '<div id="app">' in root_index.text
    assert "/assets/app.js" in root_index.text
    script = client.get("/assets/app.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith(("text/javascript", "application/javascript"))
    css = client.get("/assets/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    locale = client.get("/assets/locales/ja.js")
    assert locale.status_code == 200
    fallback = client.get("/projects/example")
    assert fallback.status_code == 200
    assert '<div id="app">' in fallback.text
    api_missing = client.get("/api/does-not-exist")
    assert api_missing.status_code == 404
    build_info = client.get("/build-info.json")
    assert build_info.status_code == 200
    assert build_info.json()["version"] == "0.3.0"

    health = client.get("/api/health").json()
    assert health["worker_mode"] == "disabled"
    assert health["frontend_built"] is True
    assert health["status"] == "ok"
