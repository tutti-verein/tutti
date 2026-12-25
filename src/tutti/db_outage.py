# SPDX-License-Identifier: AGPL-3.0-or-later
"""Answers for requests that hit a short database outage, such as the failover of a cluster (#142).

When the connection breaks in the middle of a request, or the database it reaches only reads (a
former primary that came back as a replica), the request ends with ``503`` and ``Retry-After``
instead of ``500``, as a page or, below ``/api/``, as JSON with ``detail`` like the 503 of an
unreachable identity provider, so an app handles both the same way: wait and repeat.

Reading requests (GET, HEAD) except the login callback and the health checks are tried once more
after a short pause, so most of them never notice the switch: the pool has thrown the broken
connection away, the second attempt connects to the new primary. Writing requests are never
repeated by the server. Their transaction was rolled back with the connection, or it was committed
just before the connection broke; only the client can tell, and a second attempt here could store
the same thing twice. GET routes in Tutti write at most counters and data that only appears once
(e.g. default categories), the rare repeat after a commit whose answer got lost counts a download
or a visit twice, nothing more.

The handler also answers text Postgres can never store (a NUL character, #1031) with ``422``: it can
come in with every query, form and JSON field, so one place refuses it instead of every route. The
same goes for a value too large for its column (#1233): the services check their limits and name the
field, this is the net below them. It holds for a request that writes only: a number that grows too
large while reading comes from the server's own calculation and stays an error.

Likewise it answers with ``404`` when somebody deleted what a request changes or adds something to
while the request ran (#1181): the project was there when the route loaded it and is gone when the
entry is written. That can happen to every writing route.
"""

import asyncio
import logging
import random
import re

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.api.errors import error_body
from tutti.db import RowGoneError
from tutti.errors import FORM_REFUSAL_STATUSES, is_api_request, render_http_error
from tutti.i18n import N_, _
from tutti.observability import mask_calendar_token
from tutti.templating import templates

logger = logging.getLogger(__name__)

# Seconds a client should wait; a failover of CloudNativePG takes a few seconds up to half a minute
RETRY_AFTER_SECONDS = 5
# Pause before the one repeat of a reading request; each repeat waits between half and one and a
# half times as long, so the instances do not all knock at the new primary at the same moment
READ_RETRY_DELAY_SECONDS = 1.0
# Reading requests that are never repeated: the callback of the login redeems a one-time code at
# the IdP, a second attempt would fail with invalid_grant; health checks answer the load balancer
# at once
NO_RETRY_PREFIXES = ("/auth/callback", "/health")
# Internal header that marks a 503 from database_unavailable; RetryReadsMiddleware removes it
MARKER_HEADER = b"x-tutti-database-unavailable"
# SQLSTATE classes that mean "this database cannot serve the request right now": 08 connection
# exception, 57P admin shutdown and crash, 25006 read-only transaction (a replica after failover).
# 08P01 (protocol violation) is a bug that a repeat would only hit again.
UNAVAILABLE_SQLSTATES = ("08", "57P", "25006")
NOT_UNAVAILABLE_SQLSTATES = ("08P01",)
MESSAGE = N_(
    "Die Datenbank ist gerade nicht erreichbar. Bitte in ein paar Sekunden noch einmal versuchen."
)
REFUSED_TEXT_MESSAGE = N_("Der Text enthält ein Zeichen, das nicht gespeichert werden kann.")
# SQLSTATE of a JSON value with an escaped NUL (``\u0000``); in plain text psycopg refuses the
# character itself, before anything is sent and therefore without SQLSTATE
UNTRANSLATABLE_CHARACTER = "22P05"
NUL_REFUSED_BY_PSYCOPG = "cannot contain NUL"
TOO_LARGE_MESSAGE = N_("Ein Text ist zu lang oder eine Zahl zu groß.")
# SQLSTATEs of a text longer than its column (22001), a number its column does not hold (22003) and
# a text too long for an index (54000)
TOO_LARGE_SQLSTATES = ("22001", "22003", "54000")
READING_METHODS = ("GET", "HEAD", "OPTIONS")
# Statement that stores a value, also below a common table expression; no ``SELECT … FOR UPDATE``
_WRITES = re.compile(r"\b(INSERT\s+INTO|MERGE\s+INTO|UPDATE\s+\S+(\s+AS\s+\S+)?\s+SET)\b", re.I)
# Values written into a statement instead of being passed along: quoted texts and numbers
_LITERALS = re.compile(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b")
MAX_LOGGED_STATEMENT = 300
# SQLSTATE of a broken foreign key: a new row names one that is gone, or a deleted one is still used
FOREIGN_KEY_VIOLATION = "23503"


def is_refused_text(error: BaseException) -> bool:
    """Tells whether the database refused a text because of a NUL character (#1031).

    :param error: Error raised while handling a request.
    :return: True when a parameter of the statement holds a NUL character.
    """
    if not isinstance(error, DataError):
        return False
    sqlstate = getattr(error.orig, "sqlstate", None)
    return sqlstate == UNTRANSLATABLE_CHARACTER or (
        not sqlstate and NUL_REFUSED_BY_PSYCOPG in str(error.orig)
    )


def is_too_large(error: BaseException, method: str) -> bool:
    """Tells whether a value of the request does not fit into the database (#1233).

    :param error: Error raised while handling a request.
    :param method: Method of the request.
    :return: True for a text that is too long and a number that is too large, when a request that
        writes was about to store it. False while reading: there the server calculated the value.
    """
    return (
        isinstance(error, DBAPIError)
        and getattr(error.orig, "sqlstate", None) in TOO_LARGE_SQLSTATES
        and method not in READING_METHODS
        and _WRITES.search(error.statement or "") is not None
    )


def shape_of(statement: str | None) -> str:
    """Shortens a statement for the log, without any value.

    :param statement: SQL with placeholders for its parameters.
    :return: The start of it on one line; values written into it are left out.
    """
    return " ".join(_LITERALS.sub("?", statement or "-").split())[:MAX_LOGGED_STATEMENT]


def is_deleted_meanwhile(error: BaseException) -> bool:
    """Tells whether a request failed because a row it needs was deleted while it ran (#1181).

    :param error: Error raised while handling a request.
    :return: True when a row to change or to read again is gone, or a written row names one that is
        gone. False for a row that cannot be deleted because others still name it.
    """
    if isinstance(error, StaleDataError | ObjectDeletedError | RowGoneError):
        return True
    return (
        isinstance(error, IntegrityError)
        and getattr(error.orig, "sqlstate", None) == FOREIGN_KEY_VIOLATION
        and not (error.statement or "DELETE").startswith("DELETE")
    )


def is_database_outage(error: BaseException) -> bool:
    """Tells whether an error means the database is away or read-only for the moment.

    :param error: Error raised while handling a request.
    :return: True for a broken or refused connection, a shut-down server or a read-only database.
    """
    if not isinstance(error, DBAPIError):
        return False
    if error.connection_invalidated:
        return True
    sqlstate = getattr(error.orig, "sqlstate", None) or ""
    if sqlstate in NOT_UNAVAILABLE_SQLSTATES:
        return False
    if sqlstate.startswith(UNAVAILABLE_SQLSTATES):
        return True
    # psycopg raises OperationalError without SQLSTATE when it cannot connect at all. The same
    # class without SQLSTATE also comes from psycopg's own checks of a statement (too many
    # parameters); those carry the statement and stay errors.
    return (
        type(error.orig).__name__ == "OperationalError" and not sqlstate and error.statement is None
    )


async def database_unavailable(request: Request, error: Exception) -> Response:
    """Answers an outage with 503, a text or number it refuses with 422, a deleted row with 404.

    :param request: Request that failed.
    :param error: The database error (``sqlalchemy.exc.DBAPIError``).
    :return: Error page or JSON, with status 503 and ``Retry-After`` for an outage.
    :raises Exception: The error itself when it is none of these, so it stays a 500 with a log
        entry.
    """
    if is_deleted_meanwhile(error):
        return await deleted_meanwhile(request, error)
    if is_refused_text(error):
        return _answer(request, REFUSED_TEXT_MESSAGE, 422)
    if is_too_large(error, request.method):
        # A limit is missing in the service, which would name the field. Postgres names neither
        # table nor column for these errors, so the log shows the statement
        logger.warning(
            "Value too large during %s %s (SQLSTATE %s): %s",
            request.method,
            mask_calendar_token(request.url.path),
            error.orig.sqlstate,
            shape_of(error.statement),
        )
        return _answer(request, TOO_LARGE_MESSAGE, 422)
    if not is_database_outage(error):
        raise error
    # Class and SQLSTATE only: the text of the error can carry the parameters of the statement
    logger.warning(
        "Database unavailable during %s %s: %s (SQLSTATE %s)",
        request.method,
        # The token of a calendar link stays out of the log (#604)
        mask_calendar_token(request.url.path),
        type(error.orig).__name__,
        getattr(error.orig, "sqlstate", None) or "-",
    )
    headers = {"Retry-After": str(RETRY_AFTER_SECONDS), MARKER_HEADER.decode(): "1"}
    return _answer(request, MESSAGE, 503, headers)


async def deleted_meanwhile(request: Request, error: Exception) -> Response:
    """Answers with 404, as if the row had been gone already when the request came in.

    :param request: Request that failed.
    :param error: What ``is_deleted_meanwhile`` recognised.
    :return: Error page or JSON.
    """
    # A mistake in the code can look the same (a wrong id written), so the log says what was
    # missing. Names of the schema only: the text of the error and its detail carry values
    cause = getattr(error, "orig", None)
    diagnosis = getattr(cause, "diag", None)
    logger.warning(
        "Deleted meanwhile during %s %s: %s (SQLSTATE %s, table %s, constraint %s)",
        request.method,
        mask_calendar_token(request.url.path),
        type(error).__name__,
        getattr(cause, "sqlstate", None) or "-",
        getattr(diagnosis, "table_name", None) or "-",
        getattr(diagnosis, "constraint_name", None) or "-",
    )
    # As in ``_answer``: the session is closed, the layout must not touch the signed-in user
    request.state.user = None
    return await render_http_error(request, HTTPException(404))


def _answer(
    request: Request, message: str, status_code: int, headers: dict[str, str] | None = None
) -> Response:
    """Builds the answer to a failed request without touching the database again.

    :param request: Request that failed.
    :param message: Message id of the text to show.
    :param status_code: HTTP status.
    :param headers: Extra headers.
    :return: JSON with ``detail`` for the API and the health checks, else the error page.
    """
    if is_api_request(request) or request.url.path.startswith("/health"):
        body = error_body(status_code, _(message))
        return JSONResponse(body, status_code=status_code, headers=headers)
    # A failed flush or commit expired the objects of the session, and get_db has closed it by
    # now; the layout must not touch the signed-in user any more
    request.state.user = None
    context = {"message": _(message), "refused_form": status_code in FORM_REFUSAL_STATUSES}
    return templates.TemplateResponse(
        request, "error.html", context, status_code=status_code, headers=headers
    )


class RetryReadsMiddleware:
    """Repeats a GET or HEAD request once when its first attempt hit a database outage.

    The middleware holds back the start of the answer until it knows whether it is the marked 503
    of ``database_unavailable``. Only then it either sends the answer on (without the marker) or
    discards it and calls the app again. Other methods pass through unchanged, apart from the
    marker being removed.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wraps the app.

        :param app: The inner ASGI app.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handles one ASGI call.

        :param scope: ASGI scope of the request.
        :param receive: Receives request messages; reading requests have no body to replay.
        :param send: Sends response messages to the client.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        repeatable = scope["method"] in ("GET", "HEAD") and not scope["path"].startswith(
            NO_RETRY_PREFIXES
        )
        attempts = 2 if repeatable else 1
        for attempt in range(1, attempts + 1):
            last = attempt == attempts
            outage = await self._attempt(scope, receive, send, discard_outage=not last)
            if not outage:
                return
            logger.info(
                "Repeating %s %s after a database outage",
                scope["method"],
                # The token of a calendar link stays out of the log (#604)
                mask_calendar_token(scope["path"]),
            )
            await asyncio.sleep(READ_RETRY_DELAY_SECONDS * random.uniform(0.5, 1.5))

    async def _attempt(
        self, scope: Scope, receive: Receive, send: Send, discard_outage: bool
    ) -> bool:
        """Runs the app once.

        :param scope: ASGI scope of the request.
        :param receive: Receives request messages.
        :param send: Sends response messages to the client.
        :param discard_outage: Swallow a marked 503 instead of sending it, so the caller can repeat.
        :return: True when the answer was a marked 503 that was swallowed.
        """
        swallowed = False

        async def forward(message: Message) -> None:
            """Removes the marker and drops the messages of a swallowed answer.

            :param message: ASGI message of the response.
            """
            nonlocal swallowed
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                marked = any(name.lower() == MARKER_HEADER for name, _ in headers)
                if marked and discard_outage:
                    swallowed = True
                    return
                message["headers"] = [(n, v) for n, v in headers if n.lower() != MARKER_HEADER]
            elif swallowed:
                return
            await send(message)

        await self.app(scope, receive, forward)
        return swallowed
