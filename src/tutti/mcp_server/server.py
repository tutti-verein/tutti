# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP server of the MCP container (#378, #457): Streamable HTTP under ``/mcp``, OAuth2 tokens.

Started with ``python -m tutti.mcp_server`` (``scripts/start.sh mcp``) on port 8000 like the web
role, so the health check of the image works unchanged. The transport is stateless with JSON
answers: every request stands alone, which suits gateways such as LiteLLM and several replicas.

The server is an OAuth protected resource (MCP specification, Authorization): every request to
``/mcp`` needs ``Authorization: Bearer <access token>`` of the identity provider, issued for
``MCP_OIDC_AUDIENCE``. The token is checked by the code of the API (``get_api_user``), so the
assistant acts as the member it belongs to, with their groups and rights, and the history names
that member. There are no tokens of its own and no service users (#457). Without a valid token the
answer is ``401`` with ``WWW-Authenticate: Bearer resource_metadata=…``, which points the client to
the metadata (RFC 9728) under ``/.well-known/oauth-protected-resource`` and so to the provider.
With Entra they name this server, which renews tokens on behalf of the client (``entra_relay``).
``/health``, the metadata and that token endpoint answer without a token.
"""

import logging
import os
import sys
from typing import Any
from urllib.parse import urlsplit

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, status
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from tutti.access import get_api_user
from tutti.auth.providers import check_api_issuer
from tutti.build_info import build_info
from tutti.config import Settings
from tutti.i18n import reset_language, set_language
from tutti.main import create_app
from tutti.mcp_server import entra_relay
from tutti.mcp_server.gateway import ApiGateway, McpUser, install_overrides, limit_statements
from tutti.mcp_server.prompts import register_prompts
from tutti.mcp_server.tools import USER_STATE_KEY, register_tools
from tutti.mcp_setup import MCP_PATH, public_url

logger = logging.getLogger(__name__)

# MCP_PATH and public_url come from mcp_setup, so the profile page names the same address
HEALTH_PATH = "/health"
# Protected resource metadata (RFC 9728); a resource with a path has its metadata below it,
# e.g. /.well-known/oauth-protected-resource/mcp (see metadata_paths)
METADATA_PATH = "/.well-known/oauth-protected-resource"
PORT = 8000
# Exit code for a wrong configuration (EX_CONFIG), the container stops with the message
EXIT_CONFIG = 78
# Seconds a client should wait when the database cannot check its token
DATABASE_RETRY_SECONDS = 30
# OAuth error codes of answers other than 401
REFUSAL_CODES = {
    status.HTTP_429_TOO_MANY_REQUESTS: "rate_limited",
    status.HTTP_503_SERVICE_UNAVAILABLE: "temporarily_unavailable",
}
INSTRUCTIONS = (
    "Tutti manages sheet music, setlists, loans and the inventory of music groups. You act as "
    "the signed-in member, with their groups and permissions. Call list_groups first to learn "
    "the groups and your permissions in each. Dates are ISO (YYYY-MM-DD), amounts are decimal "
    "text in euros. Most writing tools only show the change until you call them with "
    "dry_run=false: nothing is saved while the answer says dry_run true. Tools without the "
    "argument dry_run write at once. Every change appears in the history under the name of the "
    "member. Tutti does not search the web: research details of a score set (duration, "
    "GEMA work number, grade) with your own web search, then write them with update_score_set."
)


class McpConfigError(ValueError):
    """The MCP server is configured wrongly; the message names the variable."""


def metadata_url(resource: str) -> str:
    """Builds the address of the protected resource metadata of a resource (RFC 9728, 3.1).

    :param resource: Public address of the MCP endpoint, e.g. ``https://tutti.example/mcp``.
    :return: The well-known address on the same host with the path of the resource appended.
    """
    parts = urlsplit(resource)
    path = parts.path.rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{METADATA_PATH}{path}"


def metadata_paths(settings: Settings) -> frozenset[str]:
    """Lists the paths that answer with the metadata, all without a token.

    :param settings: Settings of the MCP server.
    :return: The well-known path alone, below it the path of ``/mcp`` and the path of the public
        address, which differs when a proxy serves the server under another path.
    """
    public_path = urlsplit(public_url(settings)).path.rstrip("/")
    return frozenset({METADATA_PATH, METADATA_PATH + MCP_PATH, METADATA_PATH + public_path})


def resource_metadata(settings: Settings) -> dict[str, Any]:
    """Describes the MCP server as OAuth protected resource (RFC 9728).

    :param settings: Settings of the MCP server (``mcp_settings``).
    :return: Resource, issuer of the tokens, scopes and how the token is sent.
    """
    return {
        "resource": public_url(settings),
        "authorization_servers": [entra_relay.authorization_server(settings)],
        "scopes_supported": list(settings.oidc_api_scopes),
        "bearer_methods_supported": ["header"],
        "resource_name": settings.instance_name,
    }


def challenge(settings: Settings, error: str | None) -> str:
    """Builds the ``WWW-Authenticate`` header of a refused request (RFC 6750, RFC 9728).

    :param settings: Settings of the MCP server.
    :param error: ``invalid_token`` for a token that did not pass, ``None`` without a token.
    :return: Header value with the address of the metadata.
    """
    parts = [f'resource_metadata="{metadata_url(public_url(settings))}"']
    if error:
        parts.insert(0, f'error="{error}"')
    return "Bearer " + ", ".join(parts)


class OAuthMiddleware:
    """Lets only requests with a valid access token of a member through.

    The token goes through ``get_api_user`` of the API app inside this process: signature,
    issuer, audience, expiry, admission (``OIDC_REQUIRED_GROUPS``) and the rate limit ``api``. The
    user is left in the ASGI scope state for the tools (``USER_STATE_KEY``). The token is never
    logged.

    :param app: The MCP app behind the check.
    :param api: API app whose settings, token verifier and database the check uses.
    :param settings: Settings of the MCP server, for the address of the metadata.
    """

    def __init__(self, app: ASGIApp, api: FastAPI, settings: Settings) -> None:
        """Wraps the MCP app.

        :param app: The MCP app behind the check.
        :param api: API app whose settings, token verifier and database the check uses.
        :param settings: Settings of the MCP server.
        """
        self.app = app
        self.api = api
        self.settings = settings
        self.open_paths = (
            metadata_paths(settings)
            | entra_relay.metadata_paths(settings)
            | entra_relay.token_paths(settings)
            | {HEALTH_PATH}
        )

    def _authenticate(self, scope: Scope) -> McpUser:
        """Checks the token of a request with the code of the API.

        :param scope: ASGI scope of the request.
        :return: The member the token belongs to.
        :raises HTTPException: As ``get_api_user`` (401, 429, 503), and 503 when the database
            cannot be reached to look up or create the member.
        """
        request = Request({**scope, "app": self.api})
        try:
            with self.api.state.session_factory() as db:
                user = get_api_user(request, db)
                return McpUser(user.id, user.display_name, user.is_admin)
        except SQLAlchemyError as error:
            logger.exception("MCP token check: database not reachable")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Die Datenbank ist gerade nicht erreichbar.",
                headers={"Retry-After": str(DATABASE_RETRY_SECONDS)},
            ) from error

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Checks the ``Authorization`` header of an HTTP request.

        :param scope: ASGI scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if scope["type"] != "http" or path in self.open_paths:
            await self.app(scope, receive, send)
            return
        try:
            user = await anyio.to_thread.run_sync(self._authenticate, scope)
        except HTTPException as error:
            scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
            has_token = scheme.lower() == "bearer" and bool(token.strip())
            await self._refuse(error, has_token)(scope, receive, send)
            return
        scope.setdefault("state", {})[USER_STATE_KEY] = user
        # The gateway names no language, so the API answers in the one of the installation; what a
        # tool refuses itself with a text of the API must not differ from that (#1124)
        language = set_language(self.settings.default_language)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_language(language)

    def _refuse(self, error: HTTPException, has_token: bool) -> Response:
        """Turns a refusal of ``get_api_user`` into the answer of the MCP server.

        :param error: The refusal.
        :param has_token: Whether the request carried a Bearer token; without one the challenge
            names no error (RFC 6750, 3.1).
        :return: 401 with the challenge that points to the metadata, other codes (429, 503) with
            their own headers such as ``Retry-After``.
        """
        if error.status_code != status.HTTP_401_UNAUTHORIZED:
            return JSONResponse(
                {
                    "error": REFUSAL_CODES.get(error.status_code, "temporarily_unavailable"),
                    "error_description": str(error.detail),
                },
                status_code=error.status_code,
                headers=dict(error.headers or {}),
            )
        logger.info("MCP request without a valid token refused")
        return JSONResponse(
            {"error": "invalid_token", "error_description": str(error.detail)},
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={
                "WWW-Authenticate": challenge(self.settings, "invalid_token" if has_token else None)
            },
        )


def build_server(
    settings: Settings, api_app: FastAPI | None = None
) -> tuple[Starlette, ApiGateway]:
    """Builds the MCP app with its tools, the metadata and the gateway to the API.

    :param settings: Settings of the MCP server (``mcp_settings``): the API inside accepts the
        tokens of ``MCP_OIDC_AUDIENCE``.
    :param api_app: App whose API the tools call; built with ``create_app`` when left out
        (tests pass their own). Its dependency overrides are changed for good.
    :return: The ASGI app to serve and the gateway of its tools; the gateway holds no
        connections (the ASGI transport calls the app directly), so nothing needs closing.
    """
    api = api_app or create_app(settings)
    install_overrides(api)
    limit_statements(api.state.engine)
    gateway = ApiGateway(api)
    server = MCPServer(
        "Tutti", instructions=INSTRUCTIONS, version=build_info().label, website_url=None
    )
    # MCPServer sets the root logger to INFO, where httpx2 writes every request to the API with its
    # query: names somebody searched for do not belong into the log of the container (#1081)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    register_tools(server, gateway)
    register_prompts(server)

    def ask_database() -> None:
        """Runs a query that needs nothing but a reachable database.

        :raises sqlalchemy.exc.SQLAlchemyError: When the database cannot be reached.
        """
        with api.state.session_factory() as db:
            db.execute(text("SELECT 1"))

    @server.custom_route(HEALTH_PATH, methods=["GET"])
    async def health(request: Request) -> Response:
        """Answers the health check of the container, with a look at the database.

        The query runs in a thread: a database that hangs must not stop the event loop, and with
        it the liveness probe and every other request.

        :param request: The request, without token.
        :return: 200 with ``ok``, 503 when the database cannot be reached.
        """
        try:
            await anyio.to_thread.run_sync(ask_database)
        except Exception:  # noqa: BLE001 - any failure of the database means "not healthy"
            logger.exception("MCP health check: database not reachable")
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    async def metadata(request: Request) -> Response:
        """Serves the protected resource metadata, which names the provider of the tokens.

        :param request: The request, without token.
        :return: The metadata as JSON.
        """
        return JSONResponse(resource_metadata(settings))

    for path in sorted(metadata_paths(settings)):
        server.custom_route(path, methods=["GET"])(metadata)
    # Without a relay these paths answer 404, which sends a client on to the provider
    if entra_relay.is_relayed(settings):
        relay = entra_relay.EntraRelay(api, settings)
        for path in sorted(entra_relay.metadata_paths(settings)):
            server.custom_route(path, methods=["GET"])(relay.metadata)
        for path in sorted(entra_relay.token_paths(settings)):
            server.custom_route(path, methods=["POST"])(relay.token)

    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        # The Host header comes from a gateway or reverse proxy and differs between setups; the
        # access token is the protection here, not a list of hosts
        host="0.0.0.0",  # noqa: S104 - container port, reached through the proxy
    )
    app.add_middleware(OAuthMiddleware, api=api, settings=settings)
    return app, gateway


def mcp_settings() -> Settings:
    """Reads the settings of Tutti for the MCP server.

    The API inside the server accepts the tokens of the MCP server instead of those of the native
    app: ``MCP_OIDC_AUDIENCE``, ``MCP_OIDC_ISSUER`` and ``MCP_OIDC_SCOPES`` take the place of the
    ``OIDC_API_*`` values, so the checks of the provider apply to them too; they run here first,
    so their messages name the MCP variables. The audience must differ from the one of the native
    app and from the web client, otherwise their tokens would open the MCP server. Demo tokens
    (``DEMO_MODE``) are signed with ``SECRET_KEY``, which the MCP container shares with the app,
    so the server never accepts them. The server never logs anybody in through the provider, so it
    has no use for ``OIDC_CLIENT_SECRET``; the variable may be missing in its container, and a
    value that is set anyway is not used.

    :return: Settings from the environment for the MCP server.
    :raises McpConfigError: When ``MCP_OIDC_AUDIENCE`` is empty or equals the audience of the app,
        Entra lacks the scope of the exposed API in ``MCP_OIDC_SCOPES``, or ``MCP_OIDC_ISSUER``
        does not fit the provider.
    :raises pydantic.ValidationError: if another required value is missing or invalid
    """
    base = Settings(oidc_client_secret=SecretStr(""))
    audience = base.mcp_oidc_audience.strip()
    if not audience:
        raise McpConfigError(
            "MCP_OIDC_AUDIENCE is empty; name the audience of the access tokens for the MCP "
            "server (see docs/mcp.md)"
        )
    if audience in {base.oidc_api_audience.strip(), base.oidc_client_id.strip()}:
        raise McpConfigError(
            "MCP_OIDC_AUDIENCE equals OIDC_API_AUDIENCE or OIDC_CLIENT_ID; the MCP server needs a "
            "client of its own at the provider, so tokens of the app do not open it"
        )
    scopes = base.mcp_oidc_scopes
    names_api = any(scope.startswith(("api://", "https://")) for scope in scopes)
    if base.oidc_provider == "entra" and not names_api:
        raise McpConfigError(
            "With Entra MCP_OIDC_SCOPES needs the scope of the exposed API, "
            "e.g. https://<host>/mcp/access with the server address as Application ID URI; "
            "otherwise Entra issues tokens for Graph. Clients such as Claude send that address "
            "as resource, so an api:// URI fails with AADSTS9010010"
        )
    issuer = base.mcp_oidc_issuer.strip()
    try:
        check_api_issuer(base.oidc_provider, base.oidc_issuer, issuer)
    except ValueError as error:
        raise McpConfigError(str(error).replace("OIDC_API_ISSUER", "MCP_OIDC_ISSUER")) from error
    return Settings(
        oidc_client_secret=SecretStr(""),
        oidc_api_audience=audience,
        oidc_api_issuer=issuer,
        oidc_api_scopes=scopes or list(base.oidc_scopes),
        demo_mode=False,
    )


def main() -> int:
    """Starts the MCP server.

    :return: Exit code: 0 after a normal stop, ``EXIT_CONFIG`` for a wrong configuration.
    """
    # Plain stderr: the messages have to reach "docker logs" even before logging is set up
    if os.environ.get("MCP_CLIENTS", "").strip():
        print(  # noqa: T201
            "MCP_CLIENTS is ignored: the MCP server only accepts access tokens of the identity "
            "provider (#457), clients with a token of their own are gone",
            file=sys.stderr,
        )
    try:
        settings = mcp_settings()
    except McpConfigError as error:
        print(f"MCP server not started: {error}", file=sys.stderr)  # noqa: T201
        return EXIT_CONFIG
    except ValidationError as error:
        # Only names and reasons: the inputs pydantic would show can hold secrets
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc']) or 'settings'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
        print(f"MCP server not started: {problems}", file=sys.stderr)  # noqa: T201
        return EXIT_CONFIG
    app, _ = build_server(settings)
    logger.info("MCP server for the tokens of %s on port %d", settings.api_issuer, PORT)
    uvicorn.run(
        app,
        host="0.0.0.0",  # noqa: S104 - inside the container
        port=PORT,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "*"),
    )
    return 0
