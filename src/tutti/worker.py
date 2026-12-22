# SPDX-License-Identifier: AGPL-3.0-or-later
"""The import worker as a process of its own: ``python -m tutti.worker``.

With several instances the web containers run with ``IMPORT_WORKER=false`` and one or more worker
containers (same image, ``scripts/start.sh worker``) process the queue. ``FOR UPDATE SKIP LOCKED``
and the advisory lock of ``claim_next`` keep two workers from taking the same job. The worker
reads the uploads through the file store, so it needs the same ``DATA_DIR`` volume (local backend)
or the same bucket (S3) as the web instances.

``IMPORT_WORKER_THREADS`` jobs run at once per process. On SIGTERM the worker takes no new job
and lets the running ones finish for up to ``IMPORT_STOP_TIMEOUT_SECONDS`` (#371). The worker
touches a heartbeat file after every round; ``python -m tutti.worker --check`` tells a container
health check whether the loop is still alive.
"""

import argparse
import logging
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from tutti.config import Settings, get_settings
from tutti.db import make_engine

logger = logging.getLogger(__name__)

# Written after every round of the loop; the health check compares its age
HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "tutti-worker.alive"
# A round lasts the poll interval or one job; a job reports progress far more often than this
HEARTBEAT_MAX_AGE_SECONDS = 600


def touch_heartbeat() -> None:
    """Marks the worker loop as alive for the health check."""
    try:
        HEARTBEAT_FILE.touch()
    except OSError:
        logger.warning("Heartbeat file %s cannot be written", HEARTBEAT_FILE)


def heartbeat_is_fresh(now: float | None = None) -> bool:
    """Tells whether the worker loop ran recently.

    :param now: Current time, for tests.
    :return: True when the heartbeat file is younger than ``HEARTBEAT_MAX_AGE_SECONDS``.
    """
    try:
        age = (now or time.time()) - HEARTBEAT_FILE.stat().st_mtime
    except OSError:
        return False
    return age < HEARTBEAT_MAX_AGE_SECONDS


def run(settings: Settings, stop: threading.Event) -> None:
    """Processes import jobs until ``stop`` is set.

    :param settings: Settings of the process.
    :param stop: Event that ends the loop, set by the signal handlers.
    """
    # Registers models, modules and their mapper events (quotas, sync), as in the web process
    import tutti.main  # noqa: F401
    from tutti.modules.ausschuss.reminders import ReminderWorker
    from tutti.modules.importer.service import ImportWorker, stop_workers
    from tutti.modules.mitglieder.sync_worker import RegisterSyncWorker
    from tutti.modules.noten.folder.jobs import ExportWorker

    engine = make_engine(settings.database_url)
    factory = sessionmaker(engine, expire_on_commit=False)
    workers: list[ImportWorker | ExportWorker | ReminderWorker | RegisterSyncWorker] = [
        ImportWorker(factory, settings, on_round=touch_heartbeat)
        for _ in range(max(settings.import_worker_threads, 1))
    ]
    # Large folder downloads (#408); one thread, they are rare and mostly wait on the disk
    workers.append(ExportWorker(factory, settings, on_round=touch_heartbeat))
    # Reminder mail before committee meetings (#842), one round every few minutes
    workers.append(ReminderWorker(factory, settings))
    # Memberships follow the card index by the calendar (#713), one round per hour
    workers.append(RegisterSyncWorker(factory, settings))
    for worker in workers:
        worker.start()
    logger.info("Import worker started with %s thread(s)", len(workers))
    touch_heartbeat()
    stop.wait()
    # No new jobs from here on, the running ones get IMPORT_STOP_TIMEOUT_SECONDS to finish
    logger.info("Import worker stopping, waiting for jobs in progress")
    stop_workers(workers, settings.import_stop_timeout_seconds)
    engine.dispose()
    logger.info("Import worker stopped")


def main(argv: list[str] | None = None) -> int:
    """Entry point of the worker process.

    :param argv: Command line, ``--check`` only reports the health of a running worker.
    :return: Exit code, 0 for success or a fresh heartbeat.
    """
    parser = argparse.ArgumentParser(prog="python -m tutti.worker")
    parser.add_argument("--check", action="store_true", help="exit 0 if the worker is alive")
    arguments = parser.parse_args(argv)
    if arguments.check:
        return 0 if heartbeat_is_fresh() else 1

    settings = get_settings()
    from tutti.observability import configure_logging

    # Text logs go to the root logger, which the web process gets from uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    configure_logging(settings.log_format)
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    run(settings, stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
