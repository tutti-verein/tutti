# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP server of the MCP container (#378): Streamable HTTP under ``/mcp``, Bearer tokens.

Started with ``python -m tutti.mcp_server`` (``scripts/start.sh mcp``) on port 8000 like the web
role, so the health check of the image works unchanged. The transport is stateless with JSON
answers: every request stands alone, which suits gateways such as LiteLLM and several replicas.
``/health`` answers without a token; every other path needs ``Authorization: Bearer <token>`` of
a client from ``MCP_CLIENTS``.
"""

import logging
import os
import sys
from collections.abc import Sequence

import uvicorn
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from tutti.build_info import build_info
from tutti.config import Settings
from tutti.main import create_app
from tutti.mcp_server.clients import (
    ClientConfigError,
    McpClient,
    client_for_token,
    load_clients_from_environment,
)
from tutti.mcp_server.gateway import ApiGateway, ensure_service_users, install_overrides
from tutti.mcp_server.prompts import register_prompts
from tutti.mcp_server.tools import CLIENT_STATE_KEY, register_tools

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
HEALTH_PATH = "/health"
PORT = 8000
# Exit code for a wrong configuration (EX_CONFIG), the container stops with the message
EXIT_CONFIG = 78
INSTRUCTIONS = (
    "Tutti manages sheet music, setlists, loans and the inventory of music groups. Call "
    "list_groups first to learn the groups and your permissions. Dates are ISO (YYYY-MM-DD), "
    "amounts are decimal text in euros. Writing tools change data at once and appear in the "
    "history under the name of this client. Tutti does not search the web: research details "
    "of a score set (duration, GEMA work number, grade) with your own web search, then write "
    "them with update_score_set."
)


class BearerAuthMiddleware:
    """Lets only requests with the token of a configured client through.

    The client is left in the ASGI scope state for the tools (``CLIENT_STATE_KEY``). The token is
    never logged.

    :param app: The MCP app behind the check.
    :param clients: The configured clients.
    """

    def __init__(self, app: ASGIApp, clients: Sequence[McpClient]) -> None:
        """Wraps the MCP app.

        :param app: The MCP app behind the check.
        :param clients: The configured clients.
        """
        self.app = app
        self.clients = list(clients)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Checks the ``Authorization`` header of an HTTP request.

        :param scope: ASGI scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] != "http" or scope["path"] == HEALTH_PATH:
            await self.app(scope, receive, send)
            return
        scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
        client = (
            client_for_token(self.clients, token.strip()) if scheme.lower() == "bearer" else None
        )
        if client is None:
            logger.warning("MCP request without a valid token refused")
            response = JSONResponse(
                {"error": "invalid_token"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="tutti-mcp"'},
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})[CLIENT_STATE_KEY] = client
        await self.app(scope, receive, send)


def build_server(
    settings: Settings, clients: Sequence[McpClient], api_app: FastAPI | None = None
) -> tuple[Starlette, ApiGateway]:
    """Builds the MCP app with its tools, the gateway and the service users.

    :param settings: Settings of Tutti (database, storage, limits), the same as for the app.
    :param clients: The configured clients.
    :param api_app: App whose API the tools call; built with ``create_app`` when left out
        (tests pass their own). Its dependency overrides are changed for good.
    :return: The ASGI app to serve and the gateway of its tools; the gateway holds no
        connections (the ASGI transport calls the app directly), so nothing needs closing.
    """
    api = api_app or create_app(settings)
    with api.state.session_factory() as db:
        service_users = ensure_service_users(db, clients)
    install_overrides(api, service_users)
    gateway = ApiGateway(api)
    server = MCPServer(
        "Tutti", instructions=INSTRUCTIONS, version=build_info().label, website_url=None
    )
    register_tools(server, gateway, api.state.session_factory)
    register_prompts(server)

    @server.custom_route(HEALTH_PATH, methods=["GET"])
    async def health(request: Request) -> Response:
        """Answers the health check of the container, with a look at the database.

        :param request: The request, without token.
        :return: 200 with ``ok``, 503 when the database cannot be reached.
        """
        try:
            with api.state.session_factory() as db:
                db.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001 - any failure of the database means "not healthy"
            logger.exception("MCP health check: database not reachable")
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        # The Host header comes from a gateway or reverse proxy and differs between setups; the
        # Bearer token is the protection here, not a list of hosts
        host="0.0.0.0",  # noqa: S104 - container port, reached through the proxy
    )
    app.add_middleware(BearerAuthMiddleware, clients=clients)
    return app, gateway


def mcp_settings() -> Settings:
    """Reads the settings of Tutti without the client secret of the identity provider.

    The MCP server never logs anybody in through the provider, so it has no use for
    ``OIDC_CLIENT_SECRET``. The variable may be missing in its container, and a value that is
    set anyway is not used. Keeping the secret out of the process is the job of the deployment:
    the service ``mcp`` of compose.yaml sets it empty. Issuer and client id stay: they are no
    secrets and the start checks of the settings need them.

    :return: Settings from the environment, with an empty client secret.
    :raises pydantic.ValidationError: if another required value is missing or invalid
    """
    return Settings(oidc_client_secret=SecretStr(""))


def main() -> int:
    """Starts the MCP server with the clients of the environment.

    :return: Exit code: 0 after a normal stop, ``EXIT_CONFIG`` for a wrong configuration.
    """
    try:
        clients = load_clients_from_environment()
    except ClientConfigError as error:
        # Plain stderr: the reason has to reach "docker logs" even before logging is set up
        print(f"MCP server not started: {error}", file=sys.stderr)  # noqa: T201
        return EXIT_CONFIG
    app, _ = build_server(mcp_settings(), clients)
    logger.info("MCP server for %d client(s) on port %d", len(clients), PORT)
    uvicorn.run(
        app,
        host="0.0.0.0",  # noqa: S104 - inside the container
        port=PORT,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "*"),
    )
    return 0
