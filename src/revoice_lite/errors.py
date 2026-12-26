"""Unified application error model and stable error codes."""
from __future__ import annotations

from typing import Any

ERROR_STATUS: dict[str, int] = {
    "VALIDATION_ERROR": 422,
    "PATH_TRAVERSAL": 400,
    "PROJECT_NOT_FOUND": 404,
    "PROJECT_ACTIVE_TASKS": 409,
    "MEDIA_NOT_FOUND": 404,
    "MEDIA_IN_USE": 409,
    "MEDIA_INVALID": 400,
    "MEDIA_TOO_LARGE": 413,
    "MEDIA_EMPTY": 400,
    "NO_MEDIA": 409,
    "NO_AUDIO": 409,
    "TRANSCRIPTION_NOT_FOUND": 404,
    "TRANSCRIPTION_NOT_CURRENT": 409,
    "HISTORY_READONLY": 409,
    "SEGMENT_NOT_FOUND": 404,
    "SEGMENT_NOT_IN_CURRENT": 409,
    "REVISION_CONFLICT": 409,
    "NO_SEGMENTS": 409,
    "CONFIRMATION_REQUIRED": 400,
    "ACTIVE_TASKS": 409,
    "VOICE_NOT_FOUND": 404,
    "VOICE_DELETED": 409,
    "VOICE_NAME_REQUIRED": 400,
    "VOICE_TEXT_REQUIRED": 400,
    "CONSENT_REQUIRED": 400,
    "VOICE_AUDIO_INVALID": 400,
    "VOICE_TOO_SHORT": 400,
    "VOICE_TOO_LONG": 400,
    "VOICE_SILENT": 400,
    "PROVIDER_NOT_FOUND": 404,
    "PROVIDER_DELETED": 409,
    "PROVIDER_BINDING_INVALID": 409,
    "PROVIDER_INVALID": 400,
    "PROVIDER_PROTOCOL_INVALID": 400,
    "ROLE_INVALID": 400,
    "NO_TRANSLATION_PROVIDER": 409,
    "NO_QUALITY_PROVIDER": 409,
    "NO_MATCH_PROVIDER": 409,
    "MATCH_TEXT_REQUIRED": 422,
    "MATCH_TEXT_TOO_LONG": 422,
    "MATCH_REPORT_NOT_FOUND": 404,
    "MATCH_AUDIO_NOT_FOUND": 404,
    "AI_REQUEST_FAILED": 502,
    "AI_RESPONSE_INVALID": 502,
    "AI_PROVIDER_UNSUPPORTED": 400,
    "TASK_NOT_FOUND": 404,
    "TASK_NOT_CANCELLABLE": 409,
    "TASK_NOT_RETRYABLE": 409,
    "TASK_CANCELLED": 409,
    "TASK_INTERRUPTED": 409,
    "NOT_VIDEO_MEDIA": 400,
    "NO_DUBBING_SNAPSHOT": 409,
    "SNAPSHOT_NOT_FOUND": 404,
    "REPORT_NOT_FOUND": 404,
    "ARTIFACT_NOT_FOUND": 404,
    "ARTIFACT_CORRUPT": 409,
    "SUBTITLE_FORMAT_INVALID": 400,
    "SUBTITLE_CONTENT_INVALID": 400,
    "BACKUP_NOT_FOUND": 404,
    "INVALID_BACKUP_NAME": 400,
    "BACKUP_INVALID": 400,
    "BACKUP_IN_USE": 409,
    "RESTORE_UNSAFE_PATH": 400,
    "RESTORE_MANIFEST_INVALID": 400,
    "RESTORE_ACTIVE_TASKS": 409,
    "SCHEMA_TOO_NEW": 409,
    "TTS_NOT_GENERATED": 409,
    "TTS_TEXT_EMPTY": 409,
    "SPEECH_TEXT_REQUIRED": 400,
    "SPEECH_TEXT_TOO_LONG": 400,
    "SPEECH_GENERATION_NOT_FOUND": 404,
    "SPEECH_AUDIO_NOT_FOUND": 404,
    "ENGINE_UNAVAILABLE": 503,
    "SECRET_STORE_UNAVAILABLE": 500,
    "SETTING_INVALID": 400,
    "MAINTENANCE_BLOCKED": 409,
    "UNSUPPORTED_LANGUAGE": 400,
    "INTERNAL_ERROR": 500,
    "NOT_FOUND": 404,
    "METHOD_NOT_ALLOWED": 405,
}


class AppError(Exception):
    """An expected, user-presentable error with a stable code."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        if code not in ERROR_STATUS:
            code = "INTERNAL_ERROR"
        self.code = code
        self.status = status or ERROR_STATUS.get(code, 400)
        self.message = message or code.replace("_", " ").title()
        self.details = details or {}
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class TaskCancelled(Exception):
    """Internal control-flow signal used by task handlers."""


class TaskInterrupted(Exception):
    """Internal control-flow signal used by task handlers."""
