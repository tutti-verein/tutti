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

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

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
        **options,
    )


def get_db(request: Request) -> Iterator[Session]:
    """Opens a session from the factory of the app and closes it after the request.

    :param request: Current request, its app holds the session factory.
    :return: Iterator yielding exactly one session.
    """
    with request.app.state.session_factory() as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]
