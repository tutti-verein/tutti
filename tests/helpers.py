# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for tests: logging test clients in without the identity provider, counting queries."""

import base64
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine

from tutti.config import Settings
from tutti.main import SESSION_COOKIE_NAME
from tutti.models import User

CSRF_TOKEN = "test-csrf-token"


def iter_routes(router: APIRouter) -> Iterator[APIRoute]:
    """Lists the API routes of a router, looking into routers that were included in it.

    FastAPI keeps an included router as one entry of ``router.routes`` instead of copying its
    routes, so the module routers, which are wrapped to carry the module check, need this walk.

    :param router: Router to walk.
    :return: Every API route of the router and of the routers included in it.
    """
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from iter_routes(inner)
        else:
            yield route


def sign_session(data: dict[str, str | int], settings: Settings) -> str:
    """Signs session data the way Starlette's SessionMiddleware does.

    :param data: Session content.
    :param settings: Settings holding the secret key.
    :return: Value for the session cookie.
    """
    signer = TimestampSigner(settings.secret_key.get_secret_value())
    return signer.sign(base64.b64encode(json.dumps(data).encode())).decode()


def log_in(
    client: TestClient, user: User, settings: Settings, *, login_age_seconds: int = 0
) -> None:
    """Logs a user in by setting a signed session cookie and the CSRF header.

    :param client: Test client to log in.
    :param user: User to log in as.
    :param settings: Settings of the app under test.
    :param login_age_seconds: How long ago the login happened, to test its expiry.
    """
    session = {
        "user_id": str(user.id),
        "csrf_token": CSRF_TOKEN,
        "login_at": int(time.time()) - login_age_seconds,
    }
    client.cookies.set(
        SESSION_COOKIE_NAME, sign_session(session, settings), domain="testserver.local"
    )
    client.headers["X-CSRF-Token"] = CSRF_TOKEN


@contextmanager
def count_queries(bind: Connection | Engine) -> Iterator[list[str]]:
    """Records the SELECT statements sent to the database while the block runs.

    The tests use it to pin down that a page or function sends as many queries for many rows as
    for few (#376). Statements like ``SAVEPOINT`` are left out, only reads are counted.

    :param bind: Connection or engine the code under test works on (``db_session.get_bind()``).
    :return: Iterator yielding the list of statements, filled while the block runs.
    """
    statements: list[str] = []

    def record(conn: object, cursor: object, statement: str, *rest: object) -> None:
        """Remembers one statement if it is a read.

        :param conn: The connection, unused.
        :param cursor: The cursor, unused.
        :param statement: The SQL text.
        :param rest: Parameters, context and ``executemany`` flag, unused.
        """
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(bind, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(bind, "before_cursor_execute", record)
