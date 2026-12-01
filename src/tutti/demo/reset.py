# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resets the demo every day: deletes the database and the stored files and seeds them again (#256).

Visitors of the demo change and upload what they like, so once a day at ``DEMO_RESET_HOUR`` the
schema ``public`` is dropped and built again by the migrations, the stored files of every group,
user and account are removed, and ``tutti.seed`` with the demo users fills it again. Dropping the
schema leaves nothing behind that a visitor made, also in tables added later.

Several instances may run the worker: a session-level advisory lock lets only one reset at a
time, and a comment on the schema with the day of the last reset keeps the others from resetting
the fresh data once more. The database user needs to own the schema ``public`` (the owner of the
database does), as for the migrations.
"""

import logging
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.orm import Session

from tutti.clock import now as local_now
from tutti.clock import today
from tutti.config import Settings
from tutti.demo.users import ensure_demo_users
from tutti.filestore import file_store
from tutti.models import Group
from tutti.seed import seed

logger = logging.getLogger(__name__)

# Any fixed number; only the demo reset takes this advisory lock
LOCK_ID = 0x7475_7474_6964_656D
# Comment on the schema "public" that holds the day of the last reset
MARKER_PREFIX = "tutti-demo "
# The worker looks at the clock this often, so the reset starts within the reset hour
CHECK_INTERVAL_SECONDS = 600
# Stored files of users (pictures) and accounts (exports) live below these keys
OTHER_PREFIXES = ("users", "accounts")
# Root of the repository or of the image (/app): alembic/ lies next to src/
ROOT = Path(__file__).resolve().parents[3]


def _marker(connection: Connection) -> str | None:
    """Reads the comment on the schema ``public``.

    :param connection: Open connection.
    :return: The comment, ``None`` without one.
    """
    return connection.scalar(text("SELECT obj_description('public'::regnamespace, 'pg_namespace')"))


def reset_on(connection: Connection) -> date | None:
    """Reads the day of the last reset.

    :param connection: Open connection.
    :return: The day, ``None`` when the database was never reset or seeded for the demo.
    """
    marker = _marker(connection) or ""
    if not marker.startswith(MARKER_PREFIX):
        return None
    try:
        return date.fromisoformat(marker.removeprefix(MARKER_PREFIX))
    except ValueError:
        return None


def _mark(connection: Connection, day: date) -> None:
    """Notes the day of a reset on the schema.

    :param connection: Open connection, committed by the caller.
    :param day: The day.
    """
    # COMMENT takes no parameters; the value is a date, never input of a visitor
    connection.execute(text(f"COMMENT ON SCHEMA public IS '{MARKER_PREFIX}{day.isoformat()}'"))


def _migrate(settings: Settings) -> None:
    """Builds the empty schema with the migrations, as ``alembic upgrade head`` does.

    No alembic.ini, so the logging of the app stays as it is.

    :param settings: Settings with the database URL.
    :raises FileNotFoundError: when the migrations are not next to the code.
    """
    script_location = ROOT / "alembic"
    if not script_location.is_dir():
        raise FileNotFoundError(script_location)
    config = Config()
    config.set_main_option("script_location", str(script_location))
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.upgrade(config, "head")


def fill(engine: Engine, settings: Settings) -> None:
    """Seeds the demo groups and creates the demo users in them.

    :param engine: Engine of the database.
    :param settings: Settings naming the file store for the parts, photos and receipts.
    """
    with Session(engine) as db:
        seed(db, settings)
        ensure_demo_users(db)
        db.commit()


def _delete_files(engine: Engine, settings: Settings) -> None:
    """Removes the stored files of every group, user and account.

    :param engine: Engine of the database, read before the schema goes.
    :param settings: Settings naming the file store.
    """
    store = file_store(settings)
    with Session(engine) as db:
        group_ids = list(db.scalars(select(Group.id)))
    for group_id in group_ids:
        store.delete_prefix(str(group_id))
    for prefix in OTHER_PREFIXES:
        store.delete_prefix(prefix)


def reset_demo(engine: Engine, settings: Settings, today: date) -> bool:
    """Deletes everything and seeds the demo again, once per day.

    :param engine: Engine of the database; its pool is emptied afterwards.
    :param settings: Settings with the demo mode, the database URL and the file store.
    :param today: The day of the reset.
    :return: ``True`` when this call reset the demo; ``False`` when it ran today already or
        another instance is resetting right now.
    :raises RuntimeError: outside the demo mode or on a database without the demo marker, so a
        mistake can never empty a real database.
    """
    if not settings.demo_mode:
        raise RuntimeError("reset_demo only runs with DEMO_MODE")
    with engine.connect() as lock:
        if not lock.scalar(select(text(f"pg_try_advisory_lock({LOCK_ID})"))):
            return False
        try:
            last = reset_on(lock)
            if last is None:
                # Only a database this module seeded carries the marker; never empty another one
                raise RuntimeError("reset_demo only runs on a database marked for the demo")
            if last == today:
                return False
            lock.commit()
            _delete_files(engine, settings)
            with engine.begin() as connection:
                connection.execute(text("DROP SCHEMA public CASCADE"))
                connection.execute(text("CREATE SCHEMA public"))
            _migrate(settings)
            fill(engine, settings)
            with engine.begin() as connection:
                _mark(connection, today)
        finally:
            lock.execute(text(f"SELECT pg_advisory_unlock({LOCK_ID})"))
            lock.commit()
    # Pooled connections may still know the old tables
    engine.dispose()
    logger.info("Demo reset for %s", today.isoformat())
    return True


def prepare_demo(engine: Engine, settings: Settings) -> None:
    """Seeds an empty demo database at the first start, without deleting anything.

    Runs under the lock of the reset, so two instances starting together seed only once.

    :param engine: Engine of the migrated database.
    :param settings: Settings naming the file store.
    :raises RuntimeError: when the database holds data but no demo marker. ``DEMO_MODE`` was then
        switched on for a real installation, whose data the nightly reset would delete.
    """
    with engine.connect() as connection:
        connection.execute(text(f"SELECT pg_advisory_lock({LOCK_ID})"))
        try:
            if reset_on(connection) is not None:
                return
            if connection.scalar(select(Group.id).limit(1)) is not None:
                raise RuntimeError(
                    "DEMO_MODE needs an empty database of its own: this one holds data that the"
                    " nightly reset would delete"
                )
            fill(engine, settings)
            _mark(connection, today())
            connection.commit()
        finally:
            connection.execute(text(f"SELECT pg_advisory_unlock({LOCK_ID})"))
            connection.commit()


def start_reset_worker(engine: Engine, settings: Settings) -> Callable[[], None]:
    """Starts a thread that resets the demo once a day in the reset hour.

    :param engine: Engine of the database.
    :param settings: Settings with ``DEMO_RESET_HOUR``.
    :return: Function that stops the thread.
    """
    stop = threading.Event()

    def run() -> None:
        """Checks the clock until stopped; a failed reset is logged and tried again."""
        while not stop.is_set():
            now = local_now()
            if now.hour == settings.demo_reset_hour:
                try:
                    reset_demo(engine, settings, now.date())
                except Exception:
                    logger.exception("Demo reset failed")
            stop.wait(CHECK_INTERVAL_SECONDS)

    thread = threading.Thread(target=run, name="demo-reset", daemon=True)
    thread.start()

    def stop_worker() -> None:
        """Stops the thread."""
        stop.set()

    return stop_worker
