"""Standalone worker entry point for ``REVOICE_WORKER_MODE=external``."""
from __future__ import annotations

import logging
import signal
import threading
from dataclasses import replace

from .config import Settings
from .context import AppContext
from .services.tasks import TaskDispatcher

logger = logging.getLogger(__name__)


def run_external_worker(settings: Settings, stop_event: threading.Event | None = None) -> int:
    """Run the durable task scheduler in this process until interrupted.

    The database is the coordination point: the web server and any number of
    worker processes compete for queued work using atomic claims.  Project
    serialisation and global/GPU limits are re-evaluated at claim time.
    """
    stop = stop_event or threading.Event()
    # The dispatcher is the in-process scheduler implementation.  From the
    # standalone worker's point of view it owns execution in this process.
    worker_settings = replace(settings, worker_mode="inline")
    context = AppContext.create(worker_settings)
    dispatcher = TaskDispatcher(context)
    context.dispatcher = dispatcher
    previous_handlers = {}

    def _stop(signum=None, frame=None) -> None:  # pragma: no cover - signal driven
        stop.set()
        dispatcher.stop()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass
    except Exception:  # pragma: no cover - non-main thread
        pass
    dispatcher.start()
    logger.info("Revoice Lite external worker started")
    try:
        while not stop.wait(0.25):
            pass
    finally:
        dispatcher.stop()
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        logger.info("Revoice Lite external worker stopped")
    return 0


def main() -> int:  # pragma: no cover - manual CLI helper
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    return run_external_worker(settings)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
