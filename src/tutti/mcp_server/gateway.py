# SPDX-License-Identifier: AGPL-3.0-or-later
"""The API ``/api/v1`` inside the MCP server, called as the client of a token (#378).

The MCP server builds the normal app (``create_app``) without starting it: no lifespan, so no
import worker and no nightly jobs, and no port. Its tools send requests to this app through
``httpx2.ASGITransport``. Two dependency overrides replace the login by the identity provider:

- ``get_api_group_context`` builds the group context from the client of the current tool call
  (``CURRENT_CLIENT``): only its groups, its permissions from the environment, the service user
  as actor in the history, and the same rules for accounts as ``load_group_context`` (deletion
  404, read-only 403 for writing).
- ``get_api_user`` answers 404, so routes outside a group (``/me``, accounts, links) stay closed.

Everything else, the checks of rights and tenants inside each route included, is the code of the
app. The overrides exist only in this process; the app the users reach never accepts them.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import anyio
import httpx2
from fastapi import FastAPI, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import (
    READ_ONLY_MESSAGE,
    SAFE_METHODS,
    GroupContext,
    get_api_group_context,
    get_api_user,
)
from tutti.db import DbSession
from tutti.history.actor import set_actor
from tutti.mcp_server.clients import McpClient
from tutti.models import AccountState, Group, Membership, User

# Client of the tool call being served; set by the tool around each request to the API
CURRENT_CLIENT: ContextVar[McpClient | None] = ContextVar("tutti_mcp_client", default=None)
API_PREFIX = "/api/v1/g/"
# A path the tools may call: below a group, plain segments only. No "%": the transport decodes
# the path before the app sees it, so "%2e%2e" or "%2f" would change the route behind the check
GROUP_PATH = re.compile(r"^/api/v1/g/(?P<slug>[A-Za-z0-9_-]+)(?:/[A-Za-z0-9_.~:-]+)*/?$")
DOT_SEGMENTS = frozenset({".", ".."})
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
# Host of the requests inside the process; never resolved, the transport hands them to the app
INTERNAL_BASE_URL = "http://localhost"
# Longest wait for one request to the API, in seconds; a slow export must not hang the tool. The
# ASGI transport ignores the timeouts of httpx, so ``call`` sets this deadline itself
API_TIMEOUT_SECONDS = 120


class GatewayError(Exception):
    """A request the gateway refuses before it reaches the API (bad path, method, group)."""


@dataclass(frozen=True)
class ApiAnswer:
    """Answer of the API to one request.

    :param status: HTTP status code.
    :param data: Parsed JSON body, ``None`` for an empty or non-JSON body.
    :param content_type: Media type of the body.
    :param size: Length of the body in bytes.
    """

    status: int
    data: Any
    content_type: str
    size: int

    @property
    def ok(self) -> bool:
        """Tells whether the API accepted the request.

        :return: ``True`` for a status below 400.
        """
        return self.status < 400


def ensure_service_users(db: Session, clients: Sequence[McpClient]) -> dict[str, uuid.UUID]:
    """Creates or renames the service user of each client.

    :param db: Database session; committed here.
    :param clients: The configured clients.
    :return: Id of the service user by client name.
    """
    ids: dict[str, uuid.UUID] = {}
    for client in clients:
        user = db.scalar(select(User).where(User.oidc_subject == client.subject))
        if user is None:
            user = User(oidc_subject=client.subject, display_name=client.display_name)
            db.add(user)
        user.display_name = client.display_name
        user.email = None
        user.is_admin = False
        db.flush()
        ids[client.name] = user.id
    db.commit()
    return ids


def install_overrides(app: FastAPI, service_users: Mapping[str, uuid.UUID]) -> None:
    """Lets the API of ``app`` take the client of the current tool call instead of a token.

    :param app: App built by ``create_app``; it must never serve users afterwards.
    :param service_users: Id of the service user by client name, from ``ensure_service_users``.
    """

    def client_group_context(request: Request, slug: str, db: DbSession) -> GroupContext:
        """Group context of the current client, like ``load_group_context`` for a member.

        :param request: Request to the API.
        :param slug: Slug of the group from the path.
        :param db: Database session of the request.
        :return: Context with the service user, a stand-in membership and the client's rights.
        :raises HTTPException: 401 outside a tool call, 404 for a group the client may not reach,
            an unknown group or one of an account marked for deletion, 403 for writing in a
            read-only account.
        """
        client = CURRENT_CLIENT.get()
        if client is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED)
        if not client.reaches(slug):
            # Same answer as for an unknown slug: the client must not learn of other groups
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        group = db.scalar(select(Group).where(Group.slug == slug))
        if group is None or group.account.state == AccountState.DELETION:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        if group.account.state == AccountState.READ_ONLY and request.method not in SAFE_METHODS:
            raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_MESSAGE)
        user = db.get(User, service_users[client.name])
        if user is None:  # pragma: no cover - created at the start, never deleted
            raise HTTPException(status.HTTP_401_UNAUTHORIZED)
        set_actor(db, user)
        # Not stored, like the stand-in of an app admin: the client is no member of the group
        stand_in = Membership(user_id=user.id, group_id=group.id)
        return GroupContext(group, user, stand_in, client.permissions, is_member=False)

    def no_user() -> User:
        """Closes the routes outside a group, which would need a user of the identity provider.

        :return: Never returns.
        :raises HTTPException: 404 always.
        """
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    app.dependency_overrides[get_api_group_context] = client_group_context
    app.dependency_overrides[get_api_user] = no_user


def check_path(client: McpClient, path: str) -> str:
    """Checks a path for the API before it is sent.

    :param client: Client of the tool call.
    :param path: Path such as ``/api/v1/g/beispielstadt/scores``.
    :return: The slug of the group in the path.
    :raises GatewayError: When the path is not below a group, holds a query, an encoded character
        or a dot segment, or names a group the client may not reach (worded like an unknown group).
    """
    match = GROUP_PATH.match(path)
    if match is None or DOT_SEGMENTS & set(path.split("/")):
        raise GatewayError(f"Nur Pfade unter {API_PREFIX}<gruppe>/ ohne Query sind erlaubt.")
    slug = match.group("slug")
    if not client.reaches(slug):
        raise GatewayError(f"Gruppe {slug!r} nicht gefunden.")
    return slug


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
        client: McpClient,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        body: Any = None,
    ) -> ApiAnswer:
        """Sends one request as the client.

        :param client: Client of the tool call; its rights apply to the request.
        :param method: HTTP method, one of ``METHODS``.
        :param path: Path below ``/api/v1/g/<gruppe>/``.
        :param params: Query parameters; ``None`` values are left out.
        :param body: JSON body, ``None`` for none.
        :return: Status and body of the answer.
        :raises GatewayError: For a method or path the gateway does not send, or when the app
            does not answer within ``API_TIMEOUT_SECONDS``.
        """
        verb = method.upper()
        if verb not in METHODS:
            raise GatewayError(f"Methode {method!r} ist nicht erlaubt.")
        check_path(client, path)
        query = {key: value for key, value in (params or {}).items() if value is not None}
        token = CURRENT_CLIENT.set(client)
        try:
            # A synchronous route keeps running in its thread, but the tool answers
            with anyio.fail_after(API_TIMEOUT_SECONDS):
                response = await self._http.request(verb, path, params=query, json=body)
        except TimeoutError as error:
            raise GatewayError(
                f"Tutti hat nicht innerhalb von {API_TIMEOUT_SECONDS} Sekunden geantwortet."
            ) from error
        finally:
            CURRENT_CLIENT.reset(token)
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        data = response.json() if content_type == "application/json" and response.content else None
        return ApiAnswer(response.status_code, data, content_type, len(response.content))
