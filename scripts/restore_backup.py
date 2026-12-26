#!/usr/bin/env python3
"""Offline restore tool.

Run this while the web server and all workers are stopped.

Examples:
    python scripts/restore_backup.py database backups/db-....db --yes
    python scripts/restore_backup.py bundle backups/full-....zip --yes
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from revoice_lite.config import Settings  # noqa: E402
from revoice_lite.errors import AppError  # noqa: E402
from revoice_lite.services import backups  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Restore a Revoice Lite backup offline")
    parser.add_argument("mode", choices=["database", "bundle"], help="backup type to restore")
    parser.add_argument("path", help="path to a db-*.db backup or full-*.zip bundle")
    parser.add_argument("--data-dir", help="target data directory (default: configured data dir)")
    parser.add_argument("--yes", action="store_true", help="explicitly confirm the destructive restore")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(base_dir=ROOT)
    if args.data_dir:
        settings = settings.with_data_dir(args.data_dir)
    try:
        if args.mode == "bundle":
            result = backups.restore_bundle(args.path, settings.data_dir, confirm=args.yes)
        else:
            result = backups.restore_database(args.path, settings.data_dir, confirm=args.yes)
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
