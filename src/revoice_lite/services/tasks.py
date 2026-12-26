"""Durable task queue, state machine, events and the in-process worker pool."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from ..db import transaction
from ..engines import get_asr_engine
from ..errors import AppError, TaskCancelled
from ..utils import json_dumps, json_loads, new_id, resolve_under, utcnow
from . import artifacts as artifacts_service
from . import backups as backups_service
from . import dubbing as dubbing_service
from . import projects as projects_service
from . import quality as quality_service
from . import transcription as transcription_service
from . import translation as translation_service
from . import maintenance as maintenance_service
from . import match as match_service
from . import speech as speech_service
from .projects import get_media, get_project, media_audio_path

logger = logging.getLogger(__name__)

TASK_TYPES = (
    "project_import",
    "transcribe",
    "translate",
    "dub",
    "quality",
    "match",
    "speech",
    "subtitle_export",
    "backup",
    "media_delete",
)
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}
ACTIVE_STATUSES = {"queued", "running", "cancelling"}
GPU_TYPES = {"transcribe", "translate", "dub", "quality", "match", "speech"}


def task_payload(row: Any, *, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    payload = dict(row)
    payload["payload"] = json_loads(payload.pop("payload_json", "{}"), {})
    payload["result"] = json_loads(payload.get("result_json"), None)
    payload.pop("result_json", None)
    payload["cancel_requested"] = bool(payload.get("cancel_requested"))
    payload["can_cancel"] = payload["status"] in {"queued", "running"}
    payload["can_retry"] = payload["status"] in {"failed", "cancelled", "interrupted"}
    if events is not None:
        payload["events"] = events
    return payload


def _add_event(conn, task_id: str, event_type: str, message: str = "", progress: int | None = None,
               data: dict[str, Any] | None = None) -> None:
    conn.execute(
        "INSERT INTO task_events(task_id, event_type, message, progress, data_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (task_id, event_type, message, progress, json_dumps(data or {}), utcnow()),
    )


def create_task(ctx, conn, *, type: str, project_id: str | None = None,
                payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if type not in TASK_TYPES:
        raise AppError("VALIDATION_ERROR", f"Unknown task type: {type}")
    if project_id is not None:
        get_project(conn, project_id)
    task_id = new_id()
    now = utcnow()
    with maintenance_service.MAINTENANCE_LOCK:
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO tasks(id, project_id, type, status, progress, payload_json, attempts,
                                  cancel_requested, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', 0, ?, 0, 0, ?, ?)
                """,
                (task_id, project_id, type, json_dumps(payload or {}), now, now),
            )
            _add_event(conn, task_id, "task_queued", "Task queued", 0)
    if ctx.dispatcher is not None:
        ctx.dispatcher.notify()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return task_payload(row)


def list_tasks(conn, *, project_id: str | None = None, status: str | None = None,
               limit: int = 200) -> list[dict[str, Any]]:
    if project_id is not None:
        get_project(conn, project_id)
    clauses: list[str] = []
    params: list[Any] = []
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM tasks{where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (*params, max(1, min(int(limit), 1000))),
    ).fetchall()
    return [task_payload(row) for row in rows]


def get_task(conn, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise AppError("TASK_NOT_FOUND", "Task was not found")
    return task_payload(row)


def list_task_events(conn, task_id: str, *, after_id: int = 0) -> list[dict[str, Any]]:
    row = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise AppError("TASK_NOT_FOUND", "Task was not found")
    rows = conn.execute(
        "SELECT * FROM task_events WHERE task_id = ? AND id > ? ORDER BY id ASC",
        (task_id, int(after_id)),
    ).fetchall()
    events = []
    for item in rows:
        event = dict(item)
        event["data"] = json_loads(event.pop("data_json", "{}"), {})
        events.append(event)
    return events


def request_cancel(ctx, conn, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise AppError("TASK_NOT_FOUND", "Task was not found")
    if row["status"] not in {"queued", "running", "cancelling"}:
        raise AppError("TASK_NOT_CANCELLABLE", "Only queued or running tasks can be cancelled")
    now = utcnow()
    with transaction(conn, immediate=True):
        if row["status"] == "queued":
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', cancel_requested = 1, finished_at = ?, updated_at = ? WHERE id = ?",
                (now, now, task_id),
            )
            _add_event(conn, task_id, "task_cancelled", "Cancelled before execution")
        elif row["status"] == "running":
            conn.execute(
                "UPDATE tasks SET status = 'cancelling', cancel_requested = 1, updated_at = ? WHERE id = ?",
                (now, task_id),
            )
            _add_event(conn, task_id, "cancel_requested", "Cancellation requested")
        else:
            conn.execute(
                "UPDATE tasks SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                (now, task_id),
            )
    if ctx.dispatcher is not None:
        ctx.dispatcher.cancel(task_id)
    return get_task(conn, task_id)


def retry_task(ctx, conn, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise AppError("TASK_NOT_FOUND", "Task was not found")
    if row["status"] not in {"failed", "cancelled", "interrupted"}:
        raise AppError("TASK_NOT_RETRYABLE", "Only failed, cancelled or interrupted tasks can be retried")
    payload = json_loads(row["payload_json"], {})
    payload["_retry_of"] = task_id
    return create_task(ctx, conn, type=row["type"], project_id=row["project_id"], payload=payload)


def recover_interrupted(conn) -> int:
    now = utcnow()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('running','cancelling')"
    ).fetchall()
    with transaction(conn, immediate=True):
        for row in rows:
            conn.execute(
                "UPDATE tasks SET status = 'interrupted', finished_at = ?, updated_at = ? WHERE id = ?",
                (now, now, row["id"]),
            )
            _add_event(conn, row["id"], "task_interrupted", "Task was interrupted by a server restart")
    return len(rows)


def _check_cancel(conn, task_id: str) -> bool:
    row = conn.execute("SELECT cancel_requested FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return bool(row and row["cancel_requested"])


def _run_handler(ctx, conn, task_id: str, task_type: str, project_id: str | None,
                 payload: dict[str, Any], progress: Callable[[int, str], None],
                 cancel_check: Callable[[], bool]) -> dict[str, Any]:
    if task_type == "project_import":
        if not project_id:
            raise AppError("VALIDATION_ERROR", "project_import requires a project")
        get_project(conn, project_id)
        source_path = payload.get("source_path")
        if not isinstance(source_path, str) or not source_path:
            raise AppError("VALIDATION_ERROR", "project_import requires a staged source_path")
        import_dir = resolve_under(ctx.settings.tmp_dir, "project_imports")
        staged = resolve_under(import_dir, Path(source_path).name)
        if not staged.is_file():
            raise AppError("MEDIA_NOT_FOUND", "Staged import file is missing; upload the file again")
        progress(5, "Importing media")
        try:
            with staged.open("rb") as handle:
                outcome = projects_service.ingest_media(
                    ctx, project_id, handle,
                    filename=payload.get("filename") or staged.name,
                    content_type=payload.get("content_type"),
                    kind=payload.get("kind"),
                )
        finally:
            staged.unlink(missing_ok=True)
        progress(100, "Media imported")
        return outcome

    if task_type == "transcribe":
        project = get_project(conn, project_id) if project_id else None
        media_id = payload.get("media_id")
        if media_id:
            media = get_media(conn, project_id, media_id)
        else:
            medias = projects_service.list_media(conn, project_id)
            if not medias:
                raise AppError("NO_MEDIA", "Upload media before transcribing")
            media = medias[0]
        source = media_audio_path(ctx, media)
        language = payload.get("language") or (
            project["source_language"] if project and project["source_language"] != "auto" else None
        )
        engine = get_asr_engine(ctx.settings)
        progress(5, "Transcribing media")
        result = engine.transcribe(
            source,
            language=language,
            progress=lambda pct: progress(5 + int(70 * max(0, min(100, pct)) / 100), "Transcribing media"),
            cancel_check=cancel_check,
        )
        if cancel_check():
            raise TaskCancelled()
        progress(85, "Storing transcription version")
        version = transcription_service.create_transcription_version(conn, project_id, media["id"], result)
        progress(100, "Transcription complete")
        return {"transcription": version}

    if task_type == "translate":
        result = translation_service.translate_project(
            ctx, conn, project_id, override=bool(payload.get("override", False)),
            progress=progress, cancel_check=cancel_check,
        )
        progress(100, "Translation complete")
        return result

    if task_type == "dub":
        result = dubbing_service.dub_project(
            ctx, conn, project_id,
            voice_id=payload.get("voice_id"),
            use_translation=bool(payload.get("use_translation", True)),
            use_reference_text=bool(payload.get("use_reference_text", True)),
            media_id=payload.get("media_id"),
            qa_focus=payload.get("qa_focus"),
            auto_quality=bool(payload.get("auto_quality", False)),
            progress=progress, cancel_check=cancel_check,
            task_id=task_id,
        )
        if payload.get("auto_quality"):
            create_task(
                ctx, conn, type="quality", project_id=project_id,
                payload={
                    "snapshot_id": result["snapshot_id"],
                    "qa_focus": payload.get("qa_focus") or "",
                    "ui_language": payload.get("ui_language") or "zh-CN",
                    "use_vision": bool(payload.get("use_vision", True)),
                    "use_audio": bool(payload.get("use_audio", True)),
                    "_auto_after_dub": task_id,
                },
            )
        progress(100, "Dubbing complete")
        return result

    if task_type == "quality":
        result = quality_service.run_quality(
            ctx, conn, project_id,
            snapshot_id=payload.get("snapshot_id"),
            qa_focus=payload.get("qa_focus"),
            ui_language=payload.get("ui_language") or "zh-CN",
            use_vision=bool(payload.get("use_vision", True)),
            use_audio=bool(payload.get("use_audio", True)),
            progress=progress, cancel_check=cancel_check, task_id=task_id,
        )
        progress(100, "Quality check complete")
        return result

    if task_type == "match":
        result = match_service.run_match(
            ctx, conn, project_id,
            media_id=payload.get("media_id"),
            source=payload.get("source") or "transcription",
            text=payload.get("text"),
            voice_id=payload.get("voice_id"),
            language=payload.get("language"),
            use_reference_text=bool(payload.get("use_reference_text", True)),
            qa_focus=payload.get("qa_focus"),
            ui_language=payload.get("ui_language") or "zh-CN",
            use_vision=bool(payload.get("use_vision", True)),
            use_audio=bool(payload.get("use_audio", bool(payload.get("voice_id")))),
            progress=progress, cancel_check=cancel_check, task_id=task_id,
        )
        progress(100, "Match analysis complete")
        return result

    if task_type == "subtitle_export":
        return artifacts_service.export_subtitles(
            ctx, conn, project_id,
            fmt=payload.get("format") or "srt",
            content=payload.get("content") or "source",
            version_id=payload.get("version_id"),
            task_id=task_id,
        )

    if task_type == "speech":
        return speech_service.generate_speech(
            ctx, conn,
            task_id=task_id,
            voice_id=str(payload.get("voice_id") or ""),
            text=payload.get("text"),
            progress=progress, cancel_check=cancel_check,
        )

    if task_type == "backup":
        scope = payload.get("scope") or "database"
        if scope == "full":
            return backups_service.create_full_bundle(ctx)
        return backups_service.create_db_backup(ctx)

    if task_type == "media_delete":
        return projects_service.delete_media(
            ctx, conn, project_id, payload.get("media_id"), confirm=payload.get("confirm")
        )

    raise AppError("VALIDATION_ERROR", f"Task type {task_type} is not implemented by this worker")


def execute_task(ctx, task_id: str) -> None:
    """Execute one already-claimed task.  All exceptions become durable task state."""
    conn = ctx.connect()
    cancel_event = getattr(ctx.dispatcher, "event_for", lambda _: None)(task_id)
    try:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return
        payload = json_loads(row["payload_json"], {})
        task_type = row["type"]
        project_id = row["project_id"]
        started = time.perf_counter()
        if getattr(ctx.settings, "fake_task_delay_ms", 0) and task_type != "backup":
            delay = ctx.settings.fake_task_delay_ms / 1000.0
            while time.perf_counter() - started < delay:
                if cancel_event is not None and cancel_event.is_set():
                    break
                time.sleep(0.02)

        last_progress = -1

        def progress(pct: int, message: str = "") -> None:
            nonlocal last_progress
            value = max(0, min(100, int(pct)))
            if value == last_progress:
                return
            last_progress = value
            pconn = ctx.connect()
            try:
                with transaction(pconn, immediate=True):
                    current = pconn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
                    if current is None or current["status"] not in {"running", "cancelling"}:
                        return
                    pconn.execute(
                        "UPDATE tasks SET progress = ?, updated_at = ? WHERE id = ?",
                        (value, utcnow(), task_id),
                    )
                    _add_event(pconn, task_id, "progress", message, value)
            finally:
                pconn.close()

        def cancel_check() -> bool:
            if cancel_event is not None and cancel_event.is_set():
                return True
            c = ctx.connect()
            try:
                return _check_cancel(c, task_id)
            finally:
                c.close()

        try:
            result = _run_handler(ctx, conn, task_id, task_type, project_id, payload, progress, cancel_check)
            if cancel_check():
                raise TaskCancelled()
        except TaskCancelled:
            now = utcnow()
            with transaction(conn, immediate=True):
                conn.execute(
                    "UPDATE tasks SET status = 'cancelled', progress = 0, cancel_requested = 1, finished_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, task_id),
                )
                _add_event(conn, task_id, "task_cancelled", "Task cancelled")
            return
        except AppError as exc:
            now = utcnow()
            with transaction(conn, immediate=True):
                conn.execute(
                    "UPDATE tasks SET status = 'failed', error_code = ?, error_message = ?, finished_at = ?, updated_at = ? WHERE id = ?",
                    (exc.code, exc.message, now, now, task_id),
                )
                _add_event(conn, task_id, "task_failed", exc.message, data={"code": exc.code})
            return
        except Exception as exc:  # pragma: no cover - defensive boundary
            logger.exception("Task %s failed unexpectedly", task_id)
            now = utcnow()
            with transaction(conn, immediate=True):
                conn.execute(
                    "UPDATE tasks SET status = 'failed', error_code = 'INTERNAL_ERROR', error_message = ?, finished_at = ?, updated_at = ? WHERE id = ?",
                    (str(exc)[:500], now, now, task_id),
                )
                _add_event(conn, task_id, "task_failed", str(exc)[:500], data={"code": "INTERNAL_ERROR"})
            return
        now = utcnow()
        try:
            serialized = json_dumps(result)
        except (TypeError, ValueError):
            serialized = json_dumps({"result": str(result)})
        with transaction(conn, immediate=True):
            conn.execute(
                "UPDATE tasks SET status = 'succeeded', progress = 100, result_json = ?, finished_at = ?, updated_at = ? WHERE id = ?",
                (serialized, now, now, task_id),
            )
            _add_event(conn, task_id, "task_succeeded", "Task completed", 100)
    finally:
        conn.close()


class TaskDispatcher:
    """Schedules queued tasks with project-level serialisation and GPU limits."""

    def __init__(self, context) -> None:
        self.ctx = context
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._events: dict[str, threading.Event] = {}

    def start(self) -> None:
        if self.ctx.settings.worker_mode != "inline" or self._thread is not None:
            return
        self._stop.clear()
        conn = self.ctx.connect()
        try:
            recover_interrupted(conn)
        finally:
            conn.close()
        self._executor = ThreadPoolExecutor(
            max_workers=max(2, self.ctx.settings.max_parallel_tasks + 1),
            thread_name_prefix="revoice-task",
        )
        self._thread = threading.Thread(target=self._loop, name="revoice-scheduler", daemon=True)
        self._thread.start()
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    def notify(self) -> None:
        self._wake.set()

    def event_for(self, task_id: str) -> threading.Event | None:
        with self._lock:
            return self._events.get(task_id)

    def cancel(self, task_id: str) -> None:
        with self._lock:
            event = self._events.get(task_id)
        if event is not None:
            event.set()
        if self.ctx.settings.worker_mode == "external":
            self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            timeout = max(0.01, self.ctx.settings.worker_poll_interval_ms / 1000.0)
            self._wake.wait(timeout)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self._schedule()
            except Exception:  # pragma: no cover - scheduler must survive
                logger.exception("Task scheduler iteration failed")

    def _schedule(self) -> None:
        conn = self.ctx.connect()
        try:
            max_parallel = int(self.ctx.settings.max_parallel_tasks)
            gpu_limit = int(self.ctx.settings.gpu_concurrency)
            while not self._stop.is_set():
                running_rows = conn.execute(
                    "SELECT id, project_id, type FROM tasks WHERE status IN ('running','cancelling')"
                ).fetchall()
                running_ids = {r["id"] for r in running_rows} | set(self._running)
                if len(running_ids) >= max_parallel:
                    break
                busy_projects = {r["project_id"] for r in running_rows if r["project_id"]}
                gpu_running = sum(1 for r in running_rows if r["type"] in GPU_TYPES)
                queued = conn.execute(
                    "SELECT * FROM tasks WHERE status = 'queued' ORDER BY created_at ASC, rowid ASC"
                ).fetchall()
                candidate = None
                for task in queued:
                    if task["id"] in running_ids:
                        continue
                    if task["project_id"] and task["project_id"] in busy_projects:
                        continue
                    if task["type"] in GPU_TYPES and gpu_running >= gpu_limit:
                        continue
                    candidate = task
                    break
                if candidate is None:
                    break
                claimed = self._claim(conn, candidate["id"])
                if not claimed:
                    continue
                task_id = candidate["id"]
                event = threading.Event()
                with self._lock:
                    self._events[task_id] = event
                    self._running.add(task_id)
                busy_projects.add(candidate["project_id"])
                if candidate["type"] in GPU_TYPES:
                    gpu_running += 1
                executor = self._executor
                if executor is None:
                    break

                def run(tid: str = task_id) -> None:
                    try:
                        execute_task(self.ctx, tid)
                    finally:
                        with self._lock:
                            self._running.discard(tid)
                            self._events.pop(tid, None)
                        self._wake.set()

                executor.submit(run)
        finally:
            conn.close()

    @staticmethod
    def _claim(conn, task_id: str) -> bool:
        now = utcnow()
        with transaction(conn, immediate=True):
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None or row["status"] != "queued":
                return False
            if row["project_id"]:
                other = conn.execute(
                    "SELECT id FROM tasks WHERE project_id = ? AND id != ? AND status IN ('running','cancelling') LIMIT 1",
                    (row["project_id"], task_id),
                ).fetchone()
                if other:
                    return False
            conn.execute(
                "UPDATE tasks SET status = 'running', started_at = ?, updated_at = ?, attempts = attempts + 1 WHERE id = ?",
                (now, now, task_id),
            )
            _add_event(conn, task_id, "task_started", "Task started")
        return True
