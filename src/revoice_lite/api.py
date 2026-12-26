"""HTTP API for Revoice Lite (local single-user application)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import Body, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .config import Settings
from .context import AppContext
from .desktop_security import install_desktop_security
from .errors import AppError
from .services import artifacts as artifacts_service
from .services import backups as backups_service
from .services import dubbing as dubbing_service
from .services import maintenance as maintenance_service
from .services import match as match_service
from .services import projects as projects_service
from .services import providers as provider_service
from .services import quality as quality_service
from .services import settings as settings_service
from .services import speech as speech_service
from .services import tasks as tasks_service
from .services import translation as translation_service
from .services import transcription as transcription_service
from .services import tts as tts_service
from .services import voices as voices_service
from .services.projects import media_source_path
from .services.voices import MAX_VOICE_AUDIO_BYTES
from .utils import json_dumps, new_id, resolve_under, sanitize_filename

logger = logging.getLogger(__name__)
API_VERSION = __version__


def _connection(ctx: AppContext):
    conn = ctx.connect()
    try:
        yield conn
    finally:
        conn.close()


def _payload(body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise AppError("VALIDATION_ERROR", "Request body must be a JSON object")
    return body


def create_app(settings: Settings | None = None, ctx: AppContext | None = None) -> FastAPI:
    context = ctx or AppContext.create(settings or Settings.from_env())

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if context.dispatcher is None:
            context.dispatcher = tasks_service.TaskDispatcher(context)
        context.dispatcher.start()
        try:
            yield
        finally:
            context.dispatcher.stop()

    app = FastAPI(
        title="Revoice Lite",
        version=API_VERSION,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.ctx = context
    install_desktop_security(app, context.settings)

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed",
                    "details": {"errors": json_safe_errors(exc.errors())},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "METHOD_NOT_ALLOWED" if exc.status_code == 405 else "INTERNAL_ERROR"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail), "details": {}}},
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API error: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error", "details": {}}},
        )

    # -- health / metadata --------------------------------------------------
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": API_VERSION,
            "db_ping_ms": round(context.db.ping(), 3),
            "engine_mode": context.settings.engine_mode,
            "worker_mode": context.settings.worker_mode,
            "desktop_mode": context.settings.desktop_mode,
            "frontend_built": (context.settings.static_dir / "index.html").is_file(),
            "languages": list(voices_service.SUPPORTED_VOICE_LANGUAGES),
        }

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        return {
            "version": API_VERSION,
            "engine_mode": context.settings.engine_mode,
            "languages": [
                {"code": "zh-CN", "name": "简体中文"},
                {"code": "en", "name": "English"},
                {"code": "ja", "name": "日本語"},
            ],
            "max_upload_bytes": context.settings.max_upload_bytes,
            "max_voice_audio_bytes": MAX_VOICE_AUDIO_BYTES,
            "speech_max_chars": speech_service.MAX_SPEECH_CHARS,
            "voice_constraints": {
                "min_duration_ms": voices_service.MIN_DURATION_MS,
                "max_duration_ms": voices_service.MAX_DURATION_MS,
                "reference_text_required": True,
                "consent_required": True,
                "consent_version": voices_service.CONSENT_VERSION,
                "consent_text": voices_service.CONSENT_TEXT,
                "allowed_extensions": sorted(voices_service.ALLOWED_AUDIO_EXTENSIONS),
                "sample_rate": 24000,
                "channels": 1,
            },
        }

    # -- projects -----------------------------------------------------------
    @app.get("/api/projects")
    def list_projects() -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return projects_service.list_projects(conn)
        finally:
            conn.close()

    @app.post("/api/projects", status_code=201)
    def create_project(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            project = projects_service.create_project(
                conn,
                name=data.get("name"),
                description=data.get("description"),
                source_language=data.get("source_language"),
                target_language=data.get("target_language"),
            )
            return projects_service.project_payload(conn, project)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return projects_service.get_project_payload(conn, project_id)
        finally:
            conn.close()

    @app.patch("/api/projects/{project_id}")
    def update_project(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            project = projects_service.update_project(
                conn,
                project_id,
                name=data.get("name"),
                description=data.get("description"),
                source_language=data.get("source_language"),
                target_language=data.get("target_language"),
            )
            return projects_service.project_payload(conn, project)
        finally:
            conn.close()

    @app.delete("/api/projects/{project_id}")
    def delete_project(
        project_id: str, confirm: str | None = Query(default=None)
    ) -> dict[str, Any]:
        return projects_service.delete_project(context, project_id, confirm)

    # -- media --------------------------------------------------------------
    @app.get("/api/projects/{project_id}/media")
    def list_media(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return projects_service.list_media(conn, project_id)
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/media", status_code=201)
    def upload_media(
        project_id: str,
        file: UploadFile = File(...),
        kind: str | None = Form(default=None),
    ) -> dict[str, Any]:
        return projects_service.ingest_media(
            context,
            project_id,
            file.file,
            filename=file.filename,
            content_type=file.content_type,
            kind=kind,
        )

    @app.get("/api/projects/{project_id}/media/{media_id}/source")
    def get_media_source(project_id: str, media_id: str, download: bool = Query(default=False)):
        conn = context.connect()
        try:
            media = projects_service.get_media(conn, project_id, media_id)
            path = media_source_path(context, media)
        finally:
            conn.close()
        return FileResponse(
            path,
            media_type=media["mime_type"] or "application/octet-stream",
            filename=media["original_name"] if download else None,
            content_disposition_type="attachment" if download else "inline",
        )

    # -- transcription versions and segments --------------------------------
    @app.get("/api/projects/{project_id}/transcriptions")
    def list_transcriptions(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return transcription_service.list_transcription_versions(conn, project_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/transcriptions/current")
    def get_current_transcription(project_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return transcription_service.get_current_transcription(conn, project_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/transcriptions/{version_id}")
    def get_transcription(project_id: str, version_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return transcription_service.get_transcription_version(conn, project_id, version_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/segments")
    def list_segments(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return transcription_service.list_segments_for_project(conn, project_id)
        finally:
            conn.close()

    @app.patch("/api/projects/{project_id}/segments/{segment_id}")
    def update_segment(
        project_id: str,
        segment_id: str,
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return transcription_service.update_segment(
                conn,
                project_id,
                segment_id,
                text=data.get("text") if "text" in data else None,
                translated_text=data.get("translated_text") if "translated_text" in data else None,
                expected_revision=data.get("expected_revision"),
                source=data.get("source") or "manual",
            )
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/segments/{segment_id}/revisions")
    def get_segment_revisions(project_id: str, segment_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            projects_service.get_project(conn, project_id)
            return voices_service.list_segment_revisions(conn, project_id, segment_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/revisions")
    def get_revisions(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            projects_service.get_project(conn, project_id)
            return voices_service.list_segment_revisions(conn, project_id)
        finally:
            conn.close()

    # -- artifacts and subtitle export --------------------------------------
    @app.get("/api/projects/{project_id}/artifacts")
    def list_artifacts(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return artifacts_service.list_artifacts(conn, project_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/artifacts/{artifact_id}")
    def get_artifact(project_id: str, artifact_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return artifacts_service.get_artifact(conn, project_id, artifact_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/artifacts/{artifact_id}/download")
    def download_artifact(project_id: str, artifact_id: str):
        conn = context.connect()
        try:
            artifact = artifacts_service.get_artifact(conn, project_id, artifact_id)
            path = artifacts_service.verify_artifact_file(context, artifact)
        finally:
            conn.close()
        return FileResponse(
            path,
            media_type=artifact["mime_type"] or "application/octet-stream",
            filename=artifacts_service.artifact_download_name(artifact),
            content_disposition_type="attachment",
        )

    @app.post("/api/projects/{project_id}/subtitles/export", status_code=201)
    def export_subtitles(
        project_id: str,
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return artifacts_service.export_subtitles(
                context,
                conn,
                project_id,
                fmt=data.get("format") or data.get("fmt") or "",
                content=data.get("content") or "",
                version_id=data.get("version_id"),
            )
        finally:
            conn.close()

    # -- global voice profiles ----------------------------------------------
    @app.get("/api/voices")
    def list_voices(include_deleted: bool = Query(default=False)) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return voices_service.list_voices(conn, include_deleted=include_deleted)
        finally:
            conn.close()

    @app.post("/api/voices", status_code=201)
    def create_voice(
        name: str = Form(...),
        language: str = Form(...),
        reference_text: str = Form(...),
        consent_confirmed: bool = Form(...),
        description: str = Form(default=""),
        consent_version: str = Form(default=voices_service.CONSENT_VERSION),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        data = file.file.read(MAX_VOICE_AUDIO_BYTES + 1)
        conn = context.connect()
        try:
            return voices_service.create_voice(
                context,
                conn,
                display_name=name,
                language=language,
                reference_text=reference_text,
                consent_confirmed=consent_confirmed,
                description=description,
                consent_version=consent_version,
                filename=file.filename or "",
                data=data,
            )
        finally:
            conn.close()

    @app.get("/api/voices/{voice_id}")
    def get_voice(voice_id: str, include_deleted: bool = Query(default=True)) -> dict[str, Any]:
        conn = context.connect()
        try:
            return voices_service.get_voice(conn, voice_id, include_deleted=include_deleted)
        finally:
            conn.close()

    @app.patch("/api/voices/{voice_id}")
    def update_voice(voice_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return voices_service.update_voice(
                conn,
                voice_id,
                display_name=data.get("name"),
                description=data.get("description"),
                language=data.get("language"),
            )
        finally:
            conn.close()

    @app.delete("/api/voices/{voice_id}")
    def delete_voice(voice_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return voices_service.soft_delete_voice(conn, voice_id)
        finally:
            conn.close()

    @app.get("/api/voices/{voice_id}/preview")
    def preview_voice(voice_id: str):
        conn = context.connect()
        try:
            voice, path = voices_service.voice_audio_path(
                context, conn, voice_id, allow_deleted=True
            )
        finally:
            conn.close()
        return FileResponse(path, media_type="audio/wav", filename=f"{voice['name']}.wav")

    # -- TTS ----------------------------------------------------------------
    @app.post("/api/projects/{project_id}/segments/{segment_id}/tts")
    def synthesize_segment(
        project_id: str,
        segment_id: str,
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        voice_id = data.get("voice_id")
        if not isinstance(voice_id, str) or not voice_id:
            raise AppError("VALIDATION_ERROR", "voice_id is required")
        conn = context.connect()
        try:
            return tts_service.synthesize_segment(
                context,
                conn,
                project_id=project_id,
                segment_id=segment_id,
                voice_id=voice_id,
                language=data.get("language"),
                use_translation=bool(data.get("use_translation", True)),
                use_reference_text=bool(data.get("use_reference_text", True)),
                force=bool(data.get("force", False)),
            )
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/segments/{segment_id}/audio")
    def get_segment_audio(
        project_id: str,
        segment_id: str,
        voice_id: str | None = Query(default=None),
        generation_id: str | None = Query(default=None),
    ):
        conn = context.connect()
        try:
            generation, path = tts_service.get_segment_audio(
                context,
                conn,
                project_id=project_id,
                segment_id=segment_id,
                voice_id=voice_id,
                generation_id=generation_id,
            )
        finally:
            conn.close()
        return FileResponse(
            path,
            media_type="audio/wav",
            filename=f"segment_{segment_id[:8]}_{generation['id'][:8]}.wav",
        )

    @app.get("/api/projects/{project_id}/tts/history")
    def get_tts_history(
        project_id: str,
        segment_id: str | None = Query(default=None),
        voice_id: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return tts_service.list_tts_history(
                conn, project_id, segment_id=segment_id, voice_id=voice_id, limit=limit
            )
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/tts/assemble", status_code=201)
    def assemble_track(
        project_id: str,
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        voice_id = data.get("voice_id")
        if not isinstance(voice_id, str) or not voice_id:
            raise AppError("VALIDATION_ERROR", "voice_id is required")
        conn = context.connect()
        try:
            return tts_service.assemble_track(
                context,
                conn,
                project_id=project_id,
                voice_id=voice_id,
                language=data.get("language"),
                use_translation=bool(data.get("use_translation", True)),
                use_reference_text=bool(data.get("use_reference_text", True)),
            )
        finally:
            conn.close()

    # -- standalone speech (text-to-speech) ---------------------------------
    @app.post("/api/speech/generations", status_code=202)
    def create_speech_generation(
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        voice_id = data.get("voice_id")
        if not isinstance(voice_id, str) or not voice_id:
            raise AppError("VALIDATION_ERROR", "voice_id is required")
        conn = context.connect()
        try:
            voices_service.require_active_voice(conn, voice_id)
            text = speech_service.validate_speech_text(data.get("text"))
            task = tasks_service.create_task(
                context,
                conn,
                type="speech",
                project_id=None,
                payload={"voice_id": voice_id, "text": text},
            )
        finally:
            conn.close()
        return {"task": task}

    @app.get("/api/speech/generations")
    def list_speech_generations(
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return speech_service.list_speech_generations(conn, limit=limit)
        finally:
            conn.close()

    @app.get("/api/speech/generations/{generation_id}/audio")
    def get_speech_generation_audio(generation_id: str):
        conn = context.connect()
        try:
            generation, path = speech_service.speech_generation_audio(
                context, conn, generation_id
            )
        finally:
            conn.close()
        return FileResponse(
            path,
            media_type="audio/wav",
            filename=generation["download_name"],
            content_disposition_type="inline",
        )

    # -- asynchronous import, transcription, translation and dubbing --------
    @app.post("/api/projects/import", status_code=202)
    def import_project(
        name: str = Form(...),
        file: UploadFile = File(...),
        description: str = Form(""),
        source_language: str = Form("auto"),
        target_language: str = Form("zh-CN"),
        kind: str = Form("auto"),
    ) -> dict[str, Any]:
        import_dir = resolve_under(context.settings.tmp_dir, "project_imports")
        import_dir.mkdir(parents=True, exist_ok=True)
        original_name = sanitize_filename(file.filename, "upload.bin")
        safe_stem = "".join(ch for ch in Path(original_name).stem if ch.isalnum() or ch in "-_")[:40] or "media"
        suffix = Path(original_name).suffix.lower()
        staged_name = f"{new_id()}_{safe_stem}{suffix[:12]}"
        staged = resolve_under(import_dir, staged_name)
        size = 0
        try:
            with staged.open("wb") as target:
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > context.settings.max_upload_bytes:
                        raise AppError(
                            "MEDIA_TOO_LARGE",
                            "Uploaded media exceeds the configured size limit",
                            details={"max_bytes": context.settings.max_upload_bytes},
                        )
                    target.write(chunk)
            if size == 0:
                raise AppError("MEDIA_EMPTY", "Uploaded media file is empty")
            conn = context.connect()
            try:
                project = projects_service.create_project(
                    conn,
                    name=name,
                    description=description or None,
                    source_language=source_language,
                    target_language=target_language,
                )
                task = tasks_service.create_task(
                    context,
                    conn,
                    type="project_import",
                    project_id=project["id"],
                    payload={
                        "source_path": staged_name,
                        "filename": original_name,
                        "content_type": file.content_type,
                        "kind": kind or "auto",
                    },
                )
            finally:
                conn.close()
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
        return {"project": project, "task": task}

    @app.delete("/api/projects/{project_id}/media/{media_id}", status_code=202)
    def delete_media(
        project_id: str,
        media_id: str,
        confirm: bool | None = Query(default=None),
        body: dict[str, Any] = Body(default={}),
    ) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            task = tasks_service.create_task(
                context,
                conn,
                type="media_delete",
                project_id=project_id,
                payload={
                    "media_id": media_id,
                    "confirm": data.get("confirm") if "confirm" in data else confirm,
                },
            )
            return {"task": task}
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/transcribe", status_code=202)
    def transcribe(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            task = tasks_service.create_task(
                context,
                conn,
                type="transcribe",
                project_id=project_id,
                payload={"media_id": data.get("media_id"), "language": data.get("language")},
            )
            return {"task": task}
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/translate", status_code=202)
    def translate(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            task = tasks_service.create_task(
                context,
                conn,
                type="translate",
                project_id=project_id,
                payload={"override": bool(data.get("override", False))},
            )
            return {"task": task}
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/dub", status_code=202)
    def dub(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        voice_id = data.get("voice_id")
        if not isinstance(voice_id, str) or not voice_id:
            raise AppError("VALIDATION_ERROR", "voice_id is required")
        conn = context.connect()
        try:
            settings = settings_service.get_settings(conn)
            auto_quality = data.get("auto_quality")
            if auto_quality is None:
                auto_quality = bool(settings.get("auto_quality", True))
            task = tasks_service.create_task(
                context,
                conn,
                type="dub",
                project_id=project_id,
                payload={
                    "voice_id": voice_id,
                    "use_translation": bool(data.get("use_translation", True)),
                    "use_reference_text": bool(data.get("use_reference_text", True)),
                    "media_id": data.get("media_id"),
                    "qa_focus": data.get("qa_focus", settings.get("qa_focus", "")),
                    "auto_quality": bool(auto_quality),
                    "ui_language": data.get("ui_language", settings.get("ui_language", "zh-CN")),
                    "use_vision": bool(data.get("use_vision", settings.get("use_vision", False))),
                    "use_audio": bool(data.get("use_audio", settings.get("use_audio", False))),
                },
            )
            return {"task": task}
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/dubbing-snapshots")
    def list_dubbing_snapshots(project_id: str) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return dubbing_service.list_snapshots(conn, project_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/dubbing-snapshots/{snapshot_id}")
    def get_dubbing_snapshot(project_id: str, snapshot_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return dubbing_service.get_snapshot(conn, project_id, snapshot_id)
        finally:
            conn.close()

    # -- quality reports ----------------------------------------------------
    @app.post("/api/projects/{project_id}/quality-reports", status_code=202)
    def run_quality(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            settings = settings_service.get_settings(conn)
            task = tasks_service.create_task(
                context,
                conn,
                type="quality",
                project_id=project_id,
                payload={
                    "snapshot_id": data.get("snapshot_id"),
                    "qa_focus": data.get("qa_focus", settings.get("qa_focus", "")),
                    "ui_language": data.get("ui_language", settings.get("ui_language", "zh-CN")),
                    "use_vision": bool(data.get("use_vision", settings.get("use_vision", False))),
                    "use_audio": bool(data.get("use_audio", settings.get("use_audio", False))),
                },
            )
            return {"task": task}
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/quality-reports")
    def list_quality_reports(project_id: str, snapshot_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return quality_service.list_reports(conn, project_id, snapshot_id=snapshot_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/quality-reports/latest")
    def latest_quality_report(project_id: str, snapshot_id: str | None = Query(default=None)) -> dict[str, Any] | None:
        conn = context.connect()
        try:
            return quality_service.latest_report(conn, project_id, snapshot_id=snapshot_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/quality-reports/{report_id}")
    def get_quality_report(project_id: str, report_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return quality_service.get_report(conn, project_id, report_id)
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/quality-reports/{report_id}/clear-evidence")
    def clear_quality_evidence(project_id: str, report_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            report = quality_service.clear_evidence(context, conn, project_id, report_id)
            return {"report": report}
        finally:
            conn.close()

    # -- AI content-to-video match reports ----------------------------------
    @app.post("/api/projects/{project_id}/match-reports", status_code=202)
    def run_match(project_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        source = data.get("source") or "transcription"
        if source not in ("transcription", "text"):
            raise AppError("VALIDATION_ERROR", "source must be transcription or text")
        if source == "text":
            match_service.parse_text_segments(data.get("text"))
        conn = context.connect()
        try:
            settings = settings_service.get_settings(conn)
            voice_id = data.get("voice_id")
            use_audio = bool(data.get("use_audio", bool(voice_id)))
            if not voice_id:
                use_audio = False
            task = tasks_service.create_task(
                context,
                conn,
                type="match",
                project_id=project_id,
                payload={
                    "media_id": data.get("media_id"),
                    "source": source,
                    "text": data.get("text"),
                    "voice_id": voice_id,
                    "language": data.get("language"),
                    "use_reference_text": bool(data.get("use_reference_text", True)),
                    "qa_focus": data.get(
                        "qa_focus", settings.get("qa_focus", "")
                    ),
                    "ui_language": data.get(
                        "ui_language", settings.get("ui_language", "zh-CN")
                    ),
                    "use_vision": bool(data.get("use_vision", True)),
                    "use_audio": use_audio,
                },
            )
            return {"task": task}
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/match-reports")
    def list_match_reports(
        project_id: str, media_id: str | None = Query(default=None)
    ) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return match_service.list_reports(conn, project_id, media_id=media_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/match-reports/latest")
    def latest_match_report(
        project_id: str, media_id: str | None = Query(default=None)
    ) -> dict[str, Any] | None:
        conn = context.connect()
        try:
            return match_service.latest_report(conn, project_id, media_id=media_id)
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/match-reports/{report_id}")
    def get_match_report(project_id: str, report_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return match_service.get_report(conn, project_id, report_id)
        finally:
            conn.close()

    @app.post("/api/projects/{project_id}/match-reports/{report_id}/clear-evidence")
    def clear_match_evidence(project_id: str, report_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            report = match_service.clear_evidence(context, conn, project_id, report_id)
            return {"report": report}
        finally:
            conn.close()

    @app.get("/api/projects/{project_id}/match-reports/{report_id}/segments/{idx}/audio")
    def get_match_segment_audio(project_id: str, report_id: str, idx: int) -> FileResponse:
        conn = context.connect()
        try:
            path = match_service.segment_audio_path(
                context, conn, project_id, report_id, idx
            )
        finally:
            conn.close()
        return FileResponse(path, media_type="audio/wav", filename=path.name)

    # -- tasks --------------------------------------------------------------
    @app.get("/api/tasks")
    def list_tasks(
        project_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return tasks_service.list_tasks(conn, project_id=project_id, status=status, limit=limit)
        finally:
            conn.close()

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            task = tasks_service.get_task(conn, task_id)
            task["events"] = tasks_service.list_task_events(conn, task_id)
            return task
        finally:
            conn.close()

    @app.get("/api/tasks/{task_id}/events")
    def get_task_events(task_id: str, after_id: int = Query(default=0, ge=0)) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            tasks_service.get_task(conn, task_id)
            return tasks_service.list_task_events(conn, task_id, after_id=after_id)
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return {"task": tasks_service.request_cancel(context, conn, task_id)}
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/retry")
    def retry_task(task_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return {"task": tasks_service.retry_task(context, conn, task_id)}
        finally:
            conn.close()

    # -- AI providers and role bindings ------------------------------------
    @app.get("/api/providers")
    def list_providers(include_deleted: bool = Query(default=False)) -> list[dict[str, Any]]:
        conn = context.connect()
        try:
            return provider_service.list_providers(conn, include_deleted=include_deleted)
        finally:
            conn.close()

    @app.post("/api/providers", status_code=201)
    def create_provider(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return provider_service.create_provider(context, conn, data)
        finally:
            conn.close()

    @app.get("/api/providers/bindings")
    def get_provider_bindings() -> dict[str, Any]:
        conn = context.connect()
        try:
            return provider_service.get_bindings(conn)
        finally:
            conn.close()

    @app.get("/api/providers/presets")
    def list_provider_presets() -> list[dict[str, Any]]:
        return provider_service.list_presets()

    @app.get("/api/providers/{provider_id}")
    def get_provider(provider_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return provider_service.get_provider(conn, provider_id)
        finally:
            conn.close()

    @app.patch("/api/providers/{provider_id}")
    def update_provider(provider_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return provider_service.update_provider(context, conn, provider_id, data)
        finally:
            conn.close()

    @app.delete("/api/providers/{provider_id}")
    def delete_provider(provider_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return provider_service.soft_delete_provider(context, conn, provider_id)
        finally:
            conn.close()

    @app.post("/api/providers/{provider_id}/test")
    def test_provider(provider_id: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return provider_service.test_provider(context, conn, provider_id)
        finally:
            conn.close()

    @app.put("/api/providers/bindings/{role}")
    def bind_provider_role(role: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return provider_service.bind_role(conn, role, data.get("provider_id"))
        finally:
            conn.close()

    @app.delete("/api/providers/bindings/{role}")
    def unbind_provider_role(role: str) -> dict[str, Any]:
        conn = context.connect()
        try:
            return provider_service.unbind_role(conn, role)
        finally:
            conn.close()

    @app.put("/api/providers/{provider_id}/roles")
    def set_provider_roles(
        provider_id: str, body: dict[str, Any] = Body(default={})
    ) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return provider_service.set_provider_roles(conn, provider_id, data.get("roles"))
        finally:
            conn.close()

    # -- settings, backups, maintenance ------------------------------------
    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        conn = context.connect()
        try:
            return settings_service.get_settings(conn)
        finally:
            conn.close()

    @app.patch("/api/settings")
    def update_settings(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        conn = context.connect()
        try:
            return settings_service.update_settings(conn, data)
        finally:
            conn.close()

    @app.get("/api/backups")
    def list_backups() -> list[dict[str, Any]]:
        return backups_service.list_backups(context)

    @app.post("/api/backups", status_code=202)
    def create_backup(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        scope = str(data.get("scope") or "database").lower()
        if scope not in {"database", "full"}:
            raise AppError("VALIDATION_ERROR", "scope must be database or full")
        conn = context.connect()
        try:
            task = tasks_service.create_task(
                context, conn, type="backup", payload={"scope": scope}
            )
            return {"task": task}
        finally:
            conn.close()

    @app.get("/api/backups/{filename}")
    def get_backup(filename: str) -> dict[str, Any]:
        meta, _ = backups_service.get_backup(context, filename)
        return meta

    @app.get("/api/backups/{filename}/download")
    def download_backup(filename: str):
        meta, path = backups_service.get_backup(context, filename)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=meta.get("filename") or path.name,
        )

    @app.post("/api/backups/{filename}/verify")
    def verify_backup(filename: str) -> dict[str, Any]:
        return backups_service.verify_backup(context, filename)

    @app.delete("/api/backups/{filename}")
    def delete_backup(filename: str, confirm: bool = Query(default=False)) -> dict[str, Any]:
        if not confirm:
            raise AppError("CONFIRMATION_REQUIRED", "Backup deletion must be explicitly confirmed")
        return backups_service.delete_backup(context, filename)

    @app.get("/api/maintenance/status")
    def maintenance_status() -> dict[str, Any]:
        return maintenance_service.status(context)

    @app.post("/api/maintenance")
    def run_maintenance(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        operation = data.get("operation")
        if not isinstance(operation, str) or not operation:
            raise AppError("VALIDATION_ERROR", "operation is required")
        return maintenance_service.run_maintenance(
            context, operation, confirm=data.get("confirm") is True
        )

    @app.post("/api/maintenance/{operation}")
    def run_maintenance_named(operation: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        data = _payload(body)
        return maintenance_service.run_maintenance(
            context, operation, confirm=data.get("confirm") is True
        )

    # -- static frontend -----------------------------------------------------
    # The single-page frontend is built into ``revoice_lite/static`` and served
    # from this same origin so the browser needs no CORS configuration and no
    # second server.  API routes are registered above, so they always win.
    static_dir = context.settings.static_dir
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise StarletteHTTPException(status_code=404, detail="Not Found")
        index = static_dir / "index.html"
        if full_path:
            candidate = resolve_under(static_dir, full_path)
            if candidate.is_file():
                return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index, media_type="text/html; charset=utf-8")
        raise StarletteHTTPException(status_code=404, detail="Frontend assets are not built")

    return app


def json_safe_errors(errors: Any) -> list[dict[str, Any]]:
    safe: list[dict[str, Any]] = []
    for item in errors or []:
        entry: dict[str, Any] = {}
        for key in ("type", "loc", "msg", "input"):
            if key not in item:
                continue
            value = item[key]
            if key == "loc":
                value = [str(part) for part in value]
            elif key == "input":
                value = str(value)[:300]
            entry[key] = value
        safe.append(entry)
    return safe
