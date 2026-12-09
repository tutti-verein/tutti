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
"""

import asyncio
import logging
import random

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import DBAPIError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.errors import is_api_request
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
    """Answers a request that hit a database outage with 503, other database errors as before.

    :param request: Request that failed.
    :param error: The database error (``sqlalchemy.exc.DBAPIError``).
    :return: Error page or JSON with status 503 and ``Retry-After``.
    :raises Exception: The error itself when it is no outage, so it stays a 500 with a log entry.
    """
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
    if is_api_request(request) or request.url.path.startswith("/health"):
        return JSONResponse({"detail": _(MESSAGE)}, status_code=503, headers=headers)
    # A failed flush or commit expired the objects of the session, and get_db has closed it by
    # now; the layout must not touch the signed-in user any more
    request.state.user = None
    return templates.TemplateResponse(
        request, "error.html", {"message": _(MESSAGE)}, status_code=503, headers=headers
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
