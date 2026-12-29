# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for tests: logging test clients in without the identity provider, counting queries."""

import base64
import json
import re
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import httpx2
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine

from tutti.config import Settings
from tutti.main import SESSION_COOKIE_NAME
from tutti.models import User
from tutti.modules import all_permissions

CSRF_TOKEN = "test-csrf-token"

# Header of the requests htmx sends; a history without it leads to the page of its object (#1103)
HTMX = {"HX-Request": "true"}


# What differs from run to run and may hold any digits: ids and fractions of a second
_RANDOM = re.compile(
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b[0-9a-f]{32}\b|(?<=:\d\d)\.\d{6}"
)


def without_ids(text: str) -> str:
    """Takes ids and fractions of a second out of a text, before a test looks for a few digits.

    "The page does not show 3201" fails now and then when a random id holds these digits. Only for
    short pieces: look for a whole IBAN in the text as it is.

    :param text: A page, an answer or data written as text.
    :return: The text without them.
    """
    return _RANDOM.sub("", text)


def rights_of_every_role() -> set[str]:
    """Lists the permissions every standard role holds (``for_every_role``, ``mitglieder.selbst``).

    Module tests that compare the exact rights of a role subtract these.

    :return: Permission keys of the catalog flagged for every role.
    """
    return {p.key for p in all_permissions() if p.for_every_role}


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


def sent_to_login(response: httpx2.Response) -> bool:
    """Tells whether an anonymous call of a page was sent to the login.

    Anonymous GETs get the interim page (#589): status 200 with a link marked
    ``data-login-redirect`` to ``/auth/login``, which a script follows; htmx requests and other
    methods still get a redirect.

    :param response: Response of the test client, redirects not followed.
    :return: ``True`` for the interim page or a redirect to ``/auth/login``.
    """
    if response.status_code == 200:
        return 'href="/auth/login?next=' in response.text and "data-login-redirect" in response.text
    return response.status_code == 303 and response.headers["location"].startswith("/auth/login")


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


def large_csv(headers: Sequence[str], row: Sequence[str]) -> str:
    """Builds a table whose text is longer than a form field may be (1 MiB, #1384).

    :param headers: Headers of the columns the import knows.
    :param row: Their values in every row, ``{n}`` stands for the number of the row.
    :return: Text of a CSV file, its other columns mean nothing. As cp1252, the encoding of Excel,
        it is below the upload limit of the tests, as UTF-8 in a form it is twice as long.
    """
    fill = [f"Spalte {column}" for column in range(12)]
    lines = [";".join([*headers, *fill])]
    for number in range(1, 251):
        cells = [cell.format(n=number) for cell in row]
        lines.append(";".join([*cells, *(f"äöüß{number}ÄÖÜ" * 28 for _column in range(12))]))
    content = "\n".join(lines)
    assert len(content.encode("cp1252")) < 1024 * 1024 < len(content.encode())
    return content
