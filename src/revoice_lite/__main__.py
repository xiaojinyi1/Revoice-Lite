"""Allow ``python -m revoice_lite`` to behave like the console entry point."""

from __future__ import annotations

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
