"""Shared application context."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings
from .db import Database
from .media import MediaTools


@dataclass
class AppContext:
    settings: Settings
    db: Database
    media: MediaTools
    dispatcher: Any | None = None

    @classmethod
    def create(cls, settings: Settings) -> "AppContext":
        for directory in (
            settings.data_dir,
            settings.projects_dir,
            settings.voices_dir,
            settings.quality_dir,
            settings.speech_dir,
            settings.tmp_dir,
            settings.models_dir,
            settings.backups_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path, settings.backups_dir)
        db.initialize()
        return cls(settings=settings, db=db, media=MediaTools(settings))

    def connect(self):
        return self.db.connect()

    def project_dir(self, project_id: str) -> Path:
        from .utils import resolve_under

        return resolve_under(self.settings.projects_dir, project_id)

    def relative(self, path: str | Path) -> str:
        from .utils import rel_to_data

        return rel_to_data(self.settings.data_dir, path)
