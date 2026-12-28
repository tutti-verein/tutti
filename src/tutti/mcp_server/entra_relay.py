# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps the sign-in of assistants at Microsoft Entra ID alive (#1379).

Assistants such as Claude renew an access token without naming a ``scope``, which OAuth allows
(RFC 6749, 6). Entra then takes the client itself as the target. "Tutti MCP" is client and API in
one registration, so Entra refuses with ``AADSTS90009`` and the member has to sign in again after
about an hour.

With ``OIDC_PROVIDER=entra`` the MCP server therefore names itself as authorization server. Its
metadata (RFC 8414) are those of Entra with one change: the token endpoint is ``/mcp/token`` of
this server, which passes the request on to Entra and adds the scopes of ``MCP_OIDC_SCOPES`` to a
renewal without any. Members still sign in on the pages of Entra, and the tokens are still issued
and signed by Entra.

The relay holds no secret and no state. Tokens only pass through: they are neither stored nor
logged. It takes requests of the clients of this installation only, so it is of no use for others.
"""

import json
import logging
from collections import Counter
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import anyio
import httpx2
from fastapi import FastAPI, HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response

from tutti.api.tokens import IDP_BACKOFF_SECONDS, IdpUnavailableError, TokenVerifier
from tutti.config import Settings
from tutti.mcp_setup import MCP_PATH, TOKEN_PATH, public_url
from tutti.observability import count_idp_call
from tutti.ratelimit import client_address, enforce

logger = logging.getLogger(__name__)

# Where clients look for the metadata of an authorization server whose address has a path (MCP
# specification, Authorization): between host and path, or below the path
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
OPENID_CONFIGURATION_PATH = "/.well-known/openid-configuration"
# What the metadata take over from Entra; the token endpoint is the one of this server
KEPT_METADATA = (
    "authorization_endpoint",
    "jwks_uri",
    "response_types_supported",
    "response_modes_supported",
    "subject_types_supported",
    "id_token_signing_alg_values_supported",
)
# The grants an assistant needs, and the fields that belong to them; nothing else is passed on
GRANT_TYPES = ("authorization_code", "refresh_token")
TOKEN_FIELDS = frozenset(
    {
        "grant_type",
        "client_id",
        "code",
        "redirect_uri",
        "code_verifier",
        "refresh_token",
        "scope",
        "resource",
    }
)
# Codes and refresh tokens of Entra have one to two kilobytes
MAX_BODY_BYTES = 64 * 1024
MAX_FIELDS = 30
FORM_TYPE = "application/x-www-form-urlencoded"
# Requests waiting for Entra at the same time. Each holds one of the 40 threads that the token check
# and /health need as well, so a slow Entra must not take them all
MAX_FORWARDS = 8
# Token answers must not end up in a cache (RFC 6749, 5.1)
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def is_relayed(settings: Settings) -> bool:
    """Tells whether assistants renew their tokens through this server.

    :param settings: Settings of the MCP server.
    :return: True for Entra, the only provider that refuses a renewal without scopes.
    """
    return settings.oidc_provider == "entra"


def authorization_server(settings: Settings) -> str:
    """Names the authorization server the metadata of the resource point to.

    :param settings: Settings of the MCP server.
    :return: The public address of this server for Entra, otherwise the issuer of the tokens.
    """
    return public_url(settings).rstrip("/") if is_relayed(settings) else settings.api_issuer


def _mcp_paths(settings: Settings) -> set[str]:
    """Lists the paths under which requests for ``/mcp`` arrive.

    :param settings: Settings of the MCP server.
    :return: ``/mcp`` and the path of the public address, which differs when a proxy serves the
        server under another path.
    """
    return {MCP_PATH, urlsplit(public_url(settings)).path.rstrip("/")}


def metadata_paths(settings: Settings) -> frozenset[str]:
    """Lists the paths that answer with the metadata of the authorization server.

    :param settings: Settings of the MCP server.
    :return: Both places a client looks at.
    """
    paths = _mcp_paths(settings)
    return frozenset(
        {AUTHORIZATION_SERVER_PATH + path for path in paths}
        | {path + OPENID_CONFIGURATION_PATH for path in paths}
    )


def token_paths(settings: Settings) -> frozenset[str]:
    """Lists the paths of the token endpoint.

    :param settings: Settings of the MCP server.
    :return: The paths.
    """
    return frozenset(path + TOKEN_PATH for path in _mcp_paths(settings))


def server_metadata(settings: Settings, discovery: dict[str, Any]) -> dict[str, Any]:
    """Describes this server as authorization server (RFC 8414).

    :param settings: Settings of the MCP server.
    :param discovery: Discovery document of Entra.
    :return: The metadata of Entra with the token endpoint of this server. PKCE is named because
        Entra supports it without saying so, and clients stop without it.
    """
    issuer = authorization_server(settings)
    return {
        **{name: discovery[name] for name in KEPT_METADATA if name in discovery},
        "issuer": issuer,
        "token_endpoint": issuer + TOKEN_PATH,
        "token_endpoint_auth_methods_supported": ["none"],
        "grant_types_supported": list(GRANT_TYPES),
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": list(settings.oidc_api_scopes),
    }


def _refusal(status_code: int, error: str, description: str, **headers: str) -> Response:
    """Builds an error answer of the token endpoint (RFC 6749, 5.2).

    :param status_code: HTTP status.
    :param error: Error code of OAuth.
    :param description: English text for whoever sets up the client.
    :param headers: Further headers, with ``_`` for ``-``.
    :return: The answer.
    """
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status_code,
        headers=NO_STORE | {name.replace("_", "-"): value for name, value in headers.items()},
    )


def _unavailable() -> Response:
    """Answers while Entra cannot be reached, so the client keeps its token and tries again.

    :return: 503 with ``Retry-After``.
    """
    return _refusal(
        503,
        "temporarily_unavailable",
        "Microsoft Entra ID cannot be reached, try again shortly.",
        Retry_After=str(IDP_BACKOFF_SECONDS),
    )


async def _read_body(request: Request) -> bytes | None:
    """Reads the body of a request up to the limit.

    :param request: The request.
    :return: The body, ``None`` when it is longer than ``MAX_BODY_BYTES``.
    :raises ClientDisconnect: When the client goes away while it sends.
    """
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    return body


def token_form(settings: Settings, body: bytes) -> dict[str, str] | Response:
    """Checks a token request and completes the scopes of a renewal.

    :param settings: Settings of the MCP server.
    :param body: Form of the client.
    :return: The fields for Entra, or the refusal.
    """
    try:
        pairs = parse_qsl(body.decode("ascii"), max_num_fields=MAX_FIELDS)
    except ValueError:
        return _refusal(400, "invalid_request", "The form cannot be read.")
    if any(count > 1 for count in Counter(name for name, _ in pairs).values()):
        return _refusal(400, "invalid_request", "A field is given more than once.")
    form = {name: value for name, value in pairs if name in TOKEN_FIELDS}
    if form.get("grant_type") not in GRANT_TYPES:
        return _refusal(400, "unsupported_grant_type", f"Use one of {', '.join(GRANT_TYPES)}.")
    # With v2 tokens the audience is the id of the registration, and so of the client
    known = {settings.oidc_api_audience.strip(), settings.mcp_oidc_client_id.strip()} - {""}
    if form.get("client_id") not in known:
        logger.info("MCP sign-in refused: the client id belongs to no client of this server")
        return _refusal(400, "invalid_client", "The client id does not belong to this server.")
    if form["grant_type"] == "refresh_token" and not form.get("scope", "").strip():
        form["scope"] = " ".join(settings.oidc_api_scopes)
    return form


def _forward(verifier: TokenVerifier, form: dict[str, str]) -> Response:
    """Sends a token request to Entra and returns its answer unchanged.

    :param verifier: Token verifier of the API, for the discovery document and the HTTP client.
    :param form: Fields of the request.
    :return: Status and JSON of Entra, 503 when it cannot be reached or answers with an error of
        its own.
    """
    try:
        address = verifier.discovery()["token_endpoint"]
        answer = verifier.client.post(
            address, data=form, headers={"Accept": "application/json"}, follow_redirects=False
        )
    except (IdpUnavailableError, KeyError) as error:
        logger.warning("MCP sign-in: no token endpoint of Entra: %r", error)
        return _unavailable()
    except httpx2.HTTPError as error:
        outcome = "timeout" if isinstance(error, httpx2.TimeoutException) else "error"
        count_idp_call("api", "token", outcome)
        # Only the kind of failure: the request in the exception carries the token
        logger.warning("MCP sign-in: Entra not reached: %s", type(error).__name__)
        return _unavailable()
    try:
        document = answer.json()
    except ValueError:
        document = None
    if answer.status_code >= 500 or answer.status_code in (408, 429) or document is None:
        count_idp_call("api", "token", "error")
        logger.warning("MCP sign-in: Entra answered with status %d", answer.status_code)
        return _unavailable()
    if answer.is_success:
        count_idp_call("api", "token", "ok")
    else:
        count_idp_call("api", "token", "rejected")
        _log_refusal(form["grant_type"], document)
    return Response(
        json.dumps(document),
        status_code=answer.status_code,
        media_type="application/json",
        headers=NO_STORE,
    )


def _log_refusal(grant_type: str, document: Any) -> None:
    """Logs why Entra refused, with the numbers of its error catalog (``AADSTS…``).

    The description stays out, it can name the member.

    :param grant_type: Grant of the request.
    :param document: Answer of Entra.
    """
    codes = document.get("error_codes") if isinstance(document, dict) else None
    numbers = [code for code in codes if isinstance(code, int)] if isinstance(codes, list) else []
    logger.warning("MCP sign-in: Entra refused %s with AADSTS %s", grant_type, numbers or "?")


class EntraRelay:
    """Answers for the metadata of the authorization server and its token endpoint.

    :param api: API app whose token verifier and rate limits are used.
    :param settings: Settings of the MCP server.
    """

    def __init__(self, api: FastAPI, settings: Settings) -> None:
        """Remembers the API app and the settings.

        :param api: API app whose token verifier and rate limits are used.
        :param settings: Settings of the MCP server.
        """
        self.api = api
        self.settings = settings
        # Only the event loop changes it, so it needs no lock
        self._forwards = 0

    def _limit(self, request: Request) -> Response | None:
        """Counts a request against the limit ``mcp_token`` of its address.

        :param request: The request, without token.
        :return: 429 once the limit is used up, otherwise ``None``.
        """
        try:
            enforce(
                Request({**request.scope, "app": self.api}), "mcp_token", client_address(request)
            )
        except HTTPException as error:
            return _refusal(
                error.status_code,
                "temporarily_unavailable",
                "Too many requests, try again shortly.",
                Retry_After=(error.headers or {})["Retry-After"],
            )
        return None

    async def metadata(self, request: Request) -> Response:
        """Serves the metadata of the authorization server.

        :param request: The request, without token.
        :return: The metadata, 503 while the document of Entra is not known and cannot be read.
        """
        try:
            discovery = await anyio.to_thread.run_sync(self.api.state.token_verifier.discovery)
        except IdpUnavailableError as error:
            logger.warning("MCP sign-in: no discovery document of Entra: %r", error)
            return _unavailable()
        return JSONResponse(server_metadata(self.settings, discovery))

    async def token(self, request: Request) -> Response:
        """Passes a token request on to Entra.

        :param request: Form of the client with its code or refresh token.
        :return: The answer of Entra, or the refusal of this server.
        """
        refused = await anyio.to_thread.run_sync(self._limit, request)
        if refused is not None:
            return refused
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != FORM_TYPE:
            return _refusal(400, "invalid_request", f"The content type must be {FORM_TYPE}.")
        try:
            body = await _read_body(request)
        except ClientDisconnect:
            # Nobody reads this answer, but the log stays free of a traceback
            return _refusal(400, "invalid_request", "The request is incomplete.")
        if body is None:
            return _refusal(413, "invalid_request", "The request is too large.")
        form = token_form(self.settings, body)
        if isinstance(form, Response):
            return form
        if self._forwards >= MAX_FORWARDS:
            logger.warning("MCP sign-in: %d requests already wait for Entra", self._forwards)
            return _unavailable()
        self._forwards += 1
        try:
            return await anyio.to_thread.run_sync(_forward, self.api.state.token_verifier, form)
        finally:
            self._forwards -= 1
