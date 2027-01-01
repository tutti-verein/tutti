# SPDX-License-Identifier: AGPL-3.0-or-later
"""The API ``/api/v1`` inside the MCP server, called as the signed-in member (#378, #457).

The MCP server builds the normal app (``create_app``) without starting it: no lifespan, so no
import worker and no nightly jobs, and no port. Its tools send requests to this app through
``httpx2.ASGITransport``. The auth middleware of the server has already checked the access token
of the member with ``get_api_user``; one dependency override hands that member to the API
(``CURRENT_USER``), so the token is checked once per request and not again for every call of a
tool. A second override builds the group context as an assistant (``GroupContext.assistant``,
#602): permissions flagged ``assistant_blocked`` (confidential committee items) are missing, so
the API treats the member as one without them, for ``call_api`` and every tool alike.
Everything else is the code of the app: the group context with membership, roles and account
state (``load_group_context``), the checks inside each route and the actor in the history. The
overrides exist only in this process; the app the users reach never accepts them.
"""

import logging
import re
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Annotated, Any

import anyio
import httpx2
from fastapi import Depends, FastAPI, HTTPException, Request, status
from sqlalchemy import Connection, Engine, event
from sqlalchemy.exc import DBAPIError

from tutti.access import (
    GroupContext,
    get_api_group_context,
    get_api_group_context_also_read_only,
    get_api_user,
    is_assistant_call,
    load_group_context,
)
from tutti.db import DbSession
from tutti.models import User

logger = logging.getLogger(__name__)

# Member of the tool call being served; set by the gateway around each request to the API
CURRENT_USER: ContextVar[uuid.UUID | None] = ContextVar("tutti_mcp_user", default=None)
# Whether the access token of that member names an admin group; the flag in the database is that of
# the last web login and does not count here (#1081)
CURRENT_ADMIN: ContextVar[bool] = ContextVar("tutti_mcp_admin", default=False)
API_PREFIX = "/api/v1/g/"
ME_PATH = "/api/v1/me"
# A path the tools may call: below a group, plain segments only. No "%": the transport decodes
# the path before the app sees it, so "%2e%2e" or "%2f" would change the route behind the check
GROUP_PATH = re.compile(r"^/api/v1/g/(?P<slug>[A-Za-z0-9_-]+)(?:/[A-Za-z0-9_.~:-]+)*/?$")
# Routes of the member that sit outside a group, as (method, path) pairs: only what the dedicated
# tools use (the own settings with ``GET`` and ``PATCH /me`` (#922), the calendar link state
# and kinds, the avatar with a read for the dry run, the
# accounts the member owns with their stats and exports, the label formats; UUIDs in lower case
# only). Reached through ``ApiGateway.call_user``, never by ``call_api``. Creating the calendar
# link (``POST /me/calendar``) is not among them: the secret link stays a credential of the
# member
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
USER_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"/api/v1/me")),
    ("PATCH", re.compile(r"/api/v1/me")),
    ("GET", re.compile(r"/api/v1/me/calendar")),
    ("DELETE", re.compile(r"/api/v1/me/calendar")),
    ("PUT", re.compile(r"/api/v1/me/calendar/kinds")),
    ("GET", re.compile(r"/api/v1/me/avatar")),
    ("DELETE", re.compile(r"/api/v1/me/avatar")),
    ("GET", re.compile(r"/api/v1/labels/layouts")),
    ("GET", re.compile(r"/api/v1/accounts")),
    ("GET", re.compile(rf"/api/v1/accounts/{_UUID}/stats")),
    ("GET", re.compile(rf"/api/v1/accounts/{_UUID}/exports")),
    ("POST", re.compile(rf"/api/v1/accounts/{_UUID}/exports")),
)
DOT_SEGMENTS = frozenset({".", ".."})
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
# Host of the requests inside the process; never resolved, the transport hands them to the app
INTERNAL_BASE_URL = "http://localhost"
# Longest wait for one request to the API, in seconds; a slow export must not hang the tool. The
# ASGI transport ignores the timeouts of httpx, so ``call`` sets this deadline itself
API_TIMEOUT_SECONDS = 120
# Longest single statement of the MCP server, in seconds. A synchronous route runs in a thread that
# cannot be cancelled, so for it the deadline above ends nothing; Postgres ends the statement it
# hangs in. Below the deadline, so the statement gives up first
STATEMENT_TIMEOUT_SECONDS = 110
QUERY_CANCELED = "57014"


class GatewayError(Exception):
    """A request the gateway refuses before it reaches the API (bad path or method)."""


@dataclass(frozen=True)
class McpUser:
    """The member behind the access token of a request to the MCP server.

    :param id: Id of the user in Tutti.
    :param display_name: Name of the user, as the history shows it.
    :param is_admin: Whether the token names an admin group (``OIDC_ADMIN_GROUPS``).
    """

    id: uuid.UUID
    display_name: str
    is_admin: bool = False


@dataclass(frozen=True)
class ApiAnswer:
    """Answer of the API to one request.

    :param status: HTTP status code.
    :param data: Parsed JSON body, ``None`` for an empty or non-JSON body.
    :param content_type: Media type of the body.
    :param size: Length of the body in bytes.
    :param location: ``Location`` header of a redirect, empty otherwise (a renamed group, #830).
    """

    status: int
    data: Any
    content_type: str
    size: int
    location: str = ""

    @property
    def ok(self) -> bool:
        """Tells whether the API accepted the request.

        :return: ``True`` for a status below 400.
        """
        return self.status < 400


def _limit_transaction(connection: Connection) -> None:
    """Sets the longest statement for the transaction that begins.

    :param connection: Connection that begins a transaction.
    """
    # LOCAL: ends with the transaction, so a pooler in front of Postgres hands it to nobody else
    connection.exec_driver_sql(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT_SECONDS}s'")


def limit_statements(engine: Engine) -> None:
    """Lets Postgres end every statement of an engine after ``STATEMENT_TIMEOUT_SECONDS``.

    :param engine: Engine of the API inside the MCP server; a second call changes nothing.
    """
    if not event.contains(engine, "begin", _limit_transaction):
        event.listen(engine, "begin", _limit_transaction)


def install_overrides(app: FastAPI) -> None:
    """Lets the API of ``app`` take the member of the current tool call instead of a token.

    :param app: App built by ``create_app``; it must never serve users afterwards.
    """

    def current_user(db: DbSession) -> User:
        """Loads the member whose token the MCP server checked for this request.

        :param db: Database session of the request.
        :return: The user.
        :raises HTTPException: 401 outside a tool call or for a user that is gone.
        """
        user_id = CURRENT_USER.get()
        user = db.get(User, user_id) if user_id is not None else None
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED)
        user.decide_admin(CURRENT_ADMIN.get())
        return user

    def assistant_context(
        request: Request, slug: str, user: Annotated[User, Depends(get_api_user)], db: DbSession
    ) -> GroupContext:
        """Group context of a call through the assistant: without the rights it never holds.

        Marks the context as ``assistant``: permissions flagged ``assistant_blocked`` (confidential
        committee items, #602) are missing, whatever the member holds. The mark comes from this
        override and from nothing in the request, so the app the users reach cannot be told to
        set it, by header or otherwise.

        :param request: Current request.
        :param slug: Slug of the group from the path.
        :param user: Member of the tool call (``current_user``).
        :param db: Database session of the request.
        :return: Context with group, user, membership and the reduced permissions.
        :raises HTTPException: As ``load_group_context`` (404, 403).
        """
        return load_group_context(slug, user, db, request, assistant=True)

    def assistant_context_also_read_only(
        request: Request, slug: str, user: Annotated[User, Depends(get_api_user)], db: DbSession
    ) -> GroupContext:
        """Like ``assistant_context`` for the route that works in a read-only account (#919).

        :param request: Current request.
        :param slug: Slug of the group from the path.
        :param user: Member of the tool call (``current_user``).
        :param db: Database session of the request.
        :return: Context marked as ``assistant``, so ``refuse_assistant`` refuses it.
        :raises HTTPException: As ``load_group_context`` (404, 403).
        """
        return load_group_context(slug, user, db, request, write_allowed=True, assistant=True)

    # Every change through this app is the assistant's in the history (#1458)
    app.state.for_assistant = True
    app.dependency_overrides[get_api_user] = current_user
    app.dependency_overrides[get_api_group_context] = assistant_context
    app.dependency_overrides[get_api_group_context_also_read_only] = (
        assistant_context_also_read_only
    )
    # ``GET /me`` has no group context: it lists the rights without the blocked ones as well
    app.dependency_overrides[is_assistant_call] = lambda: True


def check_path(path: str) -> str:
    """Checks a path for the API before it is sent.

    Whether the member may reach the group decides the API (404 for a group without membership).

    :param path: Path such as ``/api/v1/g/beispielstadt/scores``.
    :return: The slug of the group in the path.
    :raises GatewayError: When the path is not below a group, holds a query, an encoded character
        or a dot segment.
    """
    match = GROUP_PATH.match(path)
    if match is None or DOT_SEGMENTS & set(path.split("/")):
        raise GatewayError(f"Nur Pfade unter {API_PREFIX}<gruppe>/ ohne Query sind erlaubt.")
    return match.group("slug")


def _too_late(verb: str, seconds: float) -> GatewayError:
    """Builds the error for a request that took too long.

    :param verb: HTTP method in capitals.
    :param seconds: Limit that was reached.
    :return: The error; for a writing request it says that the change may be stored all the same.
    """
    message = f"Tutti hat nicht innerhalb von {seconds} Sekunden geantwortet."
    if verb != "GET":
        message += (
            " Die Änderung kann trotzdem gespeichert sein. Vor einem neuen Versuch nachsehen."
        )
    return GatewayError(message)


class ApiGateway:
    """Sends requests of the tools to the API of the app inside the process.

    :param app: App with ``install_overrides`` applied.
    """

    def __init__(self, app: FastAPI) -> None:
        """Builds the HTTP client that hands each request straight to the app.

        :param app: App with ``install_overrides`` applied.
        """
        self.app = app
        self._http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=INTERNAL_BASE_URL
        )

    async def call(
        self,
        user: McpUser,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        body: Any = None,
    ) -> ApiAnswer:
        """Sends one request as the member.

        :param user: Member of the tool call; their memberships and rights apply to the request.
        :param method: HTTP method, one of ``METHODS``.
        :param path: Path below ``/api/v1/g/<gruppe>/``.
        :param params: Query parameters; ``None`` values are left out.
        :param body: JSON body, ``None`` for none.
        :return: Status and body of the answer.
        :raises GatewayError: For a method or path the gateway does not send, or when the app
            does not answer in time (see ``_send``).
        """
        verb = method.upper()
        if verb not in METHODS:
            raise GatewayError(f"Methode {method!r} ist nicht erlaubt.")
        check_path(path)
        return await self._send(user, verb, path, params, body)

    async def call_user(
        self,
        user: McpUser,
        method: str,
        path: str,
        body: Any = None,
        params: Mapping[str, Any] | None = None,
    ) -> ApiAnswer:
        """Sends one request to a route of the member outside any group (``USER_ROUTES``).

        :param user: Member of the tool call.
        :param method: HTTP method, one of ``METHODS``.
        :param path: Path such as ``/api/v1/me/calendar`` or ``/api/v1/accounts``.
        :param body: JSON body, ``None`` for none.
        :param params: Query parameters; ``None`` values are left out.
        :return: Status and body of the answer.
        :raises GatewayError: For a method or path the gateway does not send, or on a timeout.
        """
        verb = method.upper()
        if verb not in METHODS:
            raise GatewayError(f"Methode {method!r} ist nicht erlaubt.")
        if not any(verb == allowed and route.fullmatch(path) for allowed, route in USER_ROUTES):
            raise GatewayError("Diese Anfrage ist für Werkzeuge ohne Gruppe nicht erlaubt.")
        return await self._send(user, verb, path, params, body)

    async def me(self, user: McpUser) -> ApiAnswer:
        """Reads ``/api/v1/me``: the groups of the member with role, permissions and modules.

        :param user: Member of the tool call.
        :return: Status and body of the answer.
        :raises GatewayError: When the app does not answer in time (see ``_send``).
        """
        return await self._send(user, "GET", ME_PATH, None, None)

    async def _send(
        self,
        user: McpUser,
        verb: str,
        path: str,
        params: Mapping[str, Any] | None,
        body: Any,
    ) -> ApiAnswer:
        """Hands one checked request to the app as the member.

        The deadline ends the wait for an asynchronous route only. A synchronous one runs in a
        thread until it is done; there ``limit_statements`` ends a statement that hangs.

        :param user: Member of the tool call.
        :param verb: HTTP method in capitals.
        :param path: Path of the API.
        :param params: Query parameters; ``None`` values are left out.
        :param body: JSON body, ``None`` for none.
        :return: Status and body of the answer.
        :raises GatewayError: When the app does not answer within ``API_TIMEOUT_SECONDS`` or a
            statement takes longer than ``STATEMENT_TIMEOUT_SECONDS``.
        """
        query = {key: value for key, value in (params or {}).items() if value is not None}
        token = CURRENT_USER.set(user.id)
        admin = CURRENT_ADMIN.set(user.is_admin)
        try:
            with anyio.fail_after(API_TIMEOUT_SECONDS):
                response = await self._http.request(verb, path, params=query, json=body)
        except TimeoutError as error:
            raise _too_late(verb, API_TIMEOUT_SECONDS) from error
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != QUERY_CANCELED:
                raise
            logger.warning("%s %s: a statement took too long and was ended", verb, path)
            raise _too_late(verb, STATEMENT_TIMEOUT_SECONDS) from error
        finally:
            CURRENT_ADMIN.reset(admin)
            CURRENT_USER.reset(token)
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        data = response.json() if content_type == "application/json" and response.content else None
        return ApiAnswer(
            response.status_code,
            data,
            content_type,
            len(response.content),
            response.headers.get("location", ""),
        )
