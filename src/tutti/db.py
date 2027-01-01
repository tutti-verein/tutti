# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database engine of the processes and the session per request as a FastAPI dependency.

Every process (web, worker, seed) builds its engine with ``make_engine``, so all of them behave the
same when the database goes away for a moment, e.g. during a failover of a Postgres cluster
(#142): a dead connection in the pool is noticed before use (``pool_pre_ping``), a new connection
gives up after a few seconds instead of waiting for the TCP timeout of the system, and keepalives
find connections whose server vanished without closing them.

``DATABASE_URL`` may also be a plain libpq URI (``postgresql://…`` or ``postgres://…``) as operators
such as CloudNativePG put it into their secrets; ``engine_url`` gives it the psycopg driver.
"""

import logging
import time
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.config import Settings, get_settings
from tutti.history.actor import note_origin

logger = logging.getLogger(__name__)

# How long a starting process waits for a database that is not there yet
DATABASE_WAIT_SECONDS = 60.0
DATABASE_RETRY_SECONDS = 2.0

# Key of ``Session.info`` with the settings of the app
SETTINGS = "tutti.settings"

# libpq options for every connection. A value in the query of DATABASE_URL wins, so an operator
# can still set e.g. ?connect_timeout=15 for a slow network.
CONNECTION_DEFAULTS: dict[str, int] = {
    # Seconds to wait for a new connection; a failover takes longer, the request then fails fast
    # with 503 and the next one finds the new primary
    "connect_timeout": 5,
    # TCP keepalives: a connection to a server that vanished is noticed after about a minute
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    # Keepalives only probe an idle connection. A query sent to a vanished server would wait for
    # TCP's retransmission timeout (about 15 minutes on Linux); this ends it after 30 seconds
    # without acknowledgement. Systems without TCP_USER_TIMEOUT ignore it.
    "tcp_user_timeout": 30000,
}


# Schemes of plain libpq URIs; SQLAlchemy would pick psycopg2 (not installed) or fail for them
PLAIN_SCHEMES = ("postgresql", "postgres")


def engine_url(database_url: str) -> URL:
    """Parses the URL and names the psycopg driver when the URL names none.

    :param database_url: SQLAlchemy URL or plain libpq URI of the database (``DATABASE_URL``).
    :return: The URL for ``create_engine``, other drivers unchanged.
    :raises sqlalchemy.exc.ArgumentError: When the URL cannot be parsed.
    """
    url = make_url(database_url)
    if url.drivername in PLAIN_SCHEMES:
        return url.set(drivername="postgresql+psycopg")
    return url


def connect_args(database_url: str) -> dict[str, Any]:
    """Returns the connection options that the URL does not set itself.

    :param database_url: SQLAlchemy URL of the database (``DATABASE_URL``).
    :return: Options for ``create_engine(connect_args=…)``.
    :raises sqlalchemy.exc.ArgumentError: When the URL cannot be parsed.
    """
    given = make_url(database_url).query
    return {key: value for key, value in CONNECTION_DEFAULTS.items() if key not in given}


def make_engine(database_url: str, **options: Any) -> Engine:
    """Creates the engine of a process with the settings for short database outages.

    :param database_url: SQLAlchemy URL of the database (``DATABASE_URL``).
    :param options: Further arguments for ``create_engine``.
    :return: The engine.
    :raises sqlalchemy.exc.ArgumentError: When the URL cannot be parsed or names no known driver.
    """
    return create_engine(
        engine_url(database_url),
        pool_pre_ping=True,
        connect_args=connect_args(database_url),
        # A statement that fails must not write names, birth dates or IBANs into the log
        hide_parameters=True,
        **options,
    )


def wait_for_database(engine: Engine, seconds: float = DATABASE_WAIT_SECONDS) -> None:
    """Waits until the database accepts a connection, for a process that is starting (#1097).

    After a reboot or during a failover the database may come up later than the app. Ending at once
    makes an orchestrator restart the container with ever longer pauses.

    :param engine: Engine of the process.
    :param seconds: How long to wait at most.
    :raises sqlalchemy.exc.OperationalError: When there is still no connection by then.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            with engine.connect():
                return
        except OperationalError as error:
            if time.monotonic() >= deadline:
                raise
            # The first line names host and reason, never the password
            logger.warning("Waiting for the database: %s", str(error.orig).splitlines()[0])
            time.sleep(DATABASE_RETRY_SECONDS)


def get_db(request: Request) -> Iterator[Session]:
    """Opens a session from the factory of the app and closes it after the request.

    :param request: Current request, its app holds the session factory.
    :return: Iterator yielding exactly one session.
    """
    with request.app.state.session_factory() as session:
        note_origin(session, request)
        yield session


def settings_of(db: Session) -> Settings:
    """Finds the settings the session was opened with, they name the file store.

    :param db: Database session.
    :return: The settings, those of the environment when the factory set none.
    """
    return db.info.get(SETTINGS) or get_settings()


class RowGoneError(LookupError):
    """A row the request has to change was deleted while it waited for the lock.

    For code that finds the row by its id. Whatever a route does not catch itself is answered with
    404 (``db_outage``), like the ``ObjectDeletedError`` of ``lock_row``.
    """


def lock_row(db: Session, row: object) -> None:
    """Locks a row until the transaction ends and reads it again, all of it.

    For a row the request loaded before it had to wait for somebody else. Where the row belongs to
    a group with change numbers, ``change_seq.lock_groups`` comes first. Where that lock already
    keeps everybody else away, ``read_again`` is enough.

    :param db: Database session; pending changes are flushed, reading again would drop them.
    :param row: The object, updated in place.
    :raises ObjectDeletedError: when somebody deleted it meanwhile; answers a request with 404
        (``db_outage``), where ``Session.refresh`` ends in a 500.
    """
    _load_again(db, row, lock=True)


def read_again(db: Session, row: object) -> None:
    """Reads a row again, all of it, that the request loaded before it waited for another lock.

    For a row somebody else may have changed or deleted until then, while the lock that was waited
    for (the group, the books) keeps them away from now on. ``Session.refresh`` does the same, but
    ends in a 500 when the row is gone (#1259).

    :param db: Database session; pending changes are flushed, reading again would drop them.
    :param row: The object, updated in place.
    :raises ObjectDeletedError: when somebody deleted it meanwhile, see ``lock_row``.
    """
    _load_again(db, row, lock=False)


def _load_again(db: Session, row: object, *, lock: bool) -> None:
    """Does the work of ``lock_row`` and ``read_again``.

    :param db: Database session.
    :param row: The object, updated in place.
    :param lock: Whether to lock the row as well.
    :raises ObjectDeletedError: when the row is gone.
    """
    db.flush()
    state = inspect(row)
    found = db.get(type(row), state.identity, with_for_update=lock or None, populate_existing=True)
    if found is None:
        raise ObjectDeletedError(state)


DbSession = Annotated[Session, Depends(get_db)]
