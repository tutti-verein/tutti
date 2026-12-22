# SPDX-License-Identifier: AGPL-3.0-or-later
"""Login and logout over OIDC (authorization code flow with PKCE).

`/auth/login` sends the browser to the IdP, `/auth/callback` checks its answer, signs the user
in through `sign_in` and starts a fresh session. `/auth/logout` ends the session in the app and,
through the end session endpoint of the IdP, the one there as well (RP-initiated logout). These
are the only async routes of the app, because Authlib talks to the IdP asynchronously. In the
demo (``DEMO_MODE``) login and logout lead to ``/demo`` instead (``tutti.demo.routes``).
"""

import logging
import time
from typing import Any
from urllib.parse import urlencode

import httpx2
from authlib.integrations.base_client import MismatchingStateError, OAuthError
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from joserfc.errors import JoseError

from tutti.auth.oidc import LoginNotAllowedError, expire_old_metadata, read_claims, sign_in
from tutti.auth.session import (
    SESSION_LOGIN_AT_KEY,
    SESSION_NEXT_KEY,
    SESSION_USER_KEY,
    safe_next_path,
)
from tutti.db import DbSession
from tutti.i18n import N_, _
from tutti.observability import count_idp_call
from tutti.preferences import adopt_device_choices
from tutti.ratelimit import client_address, enforce
from tutti.templating import templates

router = APIRouter(prefix="/auth")
logger = logging.getLogger(__name__)

SESSION_LOGIN_RETRIED_KEY = "login_retried"
SESSION_ID_TOKEN_KEY = "id_token"
SESSION_LOGGED_OUT_KEY = "logged_out"
# The ID token rides along in the session cookie as hint for the logout. Browsers drop cookies
# above 4 KB, which would break the login, so a token with many groups is left out and the
# logout identifies the app by its client id instead.
MAX_ID_TOKEN_LENGTH = 2000

LOGIN_FAILED = N_("Die Anmeldung ist fehlgeschlagen. Bitte versuche es noch einmal.")
# Shown while the IdP cannot be reached; sessions that already exist go on working (#143)
IDP_UNREACHABLE = N_(
    "Der Anmeldedienst ist gerade nicht erreichbar. "
    "Bitte versuche es in ein paar Minuten noch einmal."
)
# Seconds a browser or proxy is told to wait before the next try
LOGIN_RETRY_AFTER_SECONDS = 60
# Answers of the IdP that are not about the login itself: it is down or overloaded
UNREACHABLE_ERRORS = (httpx2.TransportError,)
# Statuses that say the IdP is busy, like a server error
BUSY_STATUSES = frozenset({408, 429})
# Says nothing about which groups exist or would have been needed
LOGIN_NOT_ALLOWED = N_(
    "Mit diesem Konto ist keine Anmeldung bei Tutti möglich. "
    "Wende dich an die Verwaltung deines Vereins, wenn du Zugang brauchst."
)


def is_unreachable(error: httpx2.HTTPError) -> bool:
    """Tells whether a failed call means the IdP is down rather than the login being wrong.

    :param error: Error of the HTTP client.
    :return: True for connection errors, timeouts, 408, 429 and server errors (5xx) of the IdP.
    """
    if isinstance(error, httpx2.HTTPStatusError):
        code = error.response.status_code
        return code >= 500 or code in BUSY_STATUSES
    return isinstance(error, UNREACHABLE_ERRORS)


def idp_unreachable(purpose: str, error: httpx2.HTTPError) -> HTTPException:
    """Counts and logs a call to an unreachable IdP and builds the error page for it.

    :param purpose: ``login`` or ``callback``, the label of the metric.
    :param error: Error of the HTTP client.
    :return: 503 with the message for an unreachable IdP and ``Retry-After``.
    """
    outcome = "timeout" if isinstance(error, httpx2.TimeoutException) else "error"
    count_idp_call("web", purpose, outcome)
    logger.warning("IdP not reachable during the %s: %r", purpose, error)
    return HTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        _(IDP_UNREACHABLE),
        {"Retry-After": str(LOGIN_RETRY_AFTER_SECONDS)},
    )


@router.get("/login")
async def login(request: Request, next: str = "/") -> Response:
    """Starts a login at the IdP and remembers where to return afterwards.

    The first login after an explicit logout asks the IdP with ``prompt=login`` for a new
    authentication, in case its session survived the logout.

    :param request: current request with the session
    :param next: path inside the app to return to; anything else falls back to "/"
    :return: redirect to the authorization endpoint of the IdP, in the demo to ``/demo``
    :raises HTTPException: 503 with ``Retry-After`` if the IdP cannot be reached or answers with
        a server error, 502 if its discovery document is unusable, 429 after too many logins from
        the same address
    """
    if request.app.state.settings.demo_mode:
        # The demo signs in without the IdP, its users are chosen on /demo
        return RedirectResponse(
            f"/demo?{urlencode({'next': safe_next_path(next)})}", status.HTTP_303_SEE_OTHER
        )
    enforce(request, "login", client_address(request))
    request.session[SESSION_NEXT_KEY] = safe_next_path(next)
    after_logout = request.session.pop(SESSION_LOGGED_OUT_KEY, False)
    extra_params = {"prompt": "login"} if after_logout else {}
    base_url = request.app.state.settings.base_url.rstrip("/")
    client = request.app.state.oauth.idp
    expire_old_metadata(client)
    try:
        response = await client.authorize_redirect(
            request, f"{base_url}/auth/callback", **extra_params
        )
    except httpx2.HTTPError as error:
        if is_unreachable(error):
            raise idp_unreachable("login", error) from error
        count_idp_call("web", "login", "error")
        logger.warning("Login not started: %r", error)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _(LOGIN_FAILED)) from error
    except (OAuthError, ValueError, KeyError, RuntimeError) as error:
        # A discovery document that is no JSON or lacks endpoints: set up wrong, not down
        count_idp_call("web", "login", "error")
        logger.warning("Login not started: %r", error)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, _(LOGIN_FAILED)) from error
    count_idp_call("web", "login", "ok")
    return response


@router.get("/callback")
async def callback(request: Request, db: DbSession) -> Response:
    """Completes a login with the answer of the IdP and starts a new session for the user.

    An answer to a login the session no longer knows starts the login once more, see
    `should_retry_login`.

    :param request: current request with the session and the answer of the IdP
    :param db: database session
    :return: redirect to the remembered path, or back to the login after an overtaken login
    :raises HTTPException: 400 if the answer of the IdP is invalid or cannot be checked, 503 with
        ``Retry-After`` if the IdP cannot be reached or answers with a server error
    """
    client = request.app.state.oauth.idp
    try:
        token = await client.authorize_access_token(request)
        claims = await read_claims(
            client,
            token,
            groups_claim=request.app.state.settings.oidc_groups_claim,
            want_picture=request.app.state.settings.oidc_fetch_picture,
        )
    except MismatchingStateError as error:
        if should_retry_login(request, client):
            return restart_login(request)
        logger.warning("Login failed: %r", error)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(LOGIN_FAILED)) from error
    except httpx2.HTTPError as error:
        if is_unreachable(error):
            raise idp_unreachable("callback", error) from error
        # The answer, not the IdP, was wrong (cancelled, used twice, bad signature)
        count_idp_call("web", "callback", "rejected")
        logger.warning("Login failed: %r", error)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(LOGIN_FAILED)) from error
    except (OAuthError, JoseError, ValueError, KeyError) as error:
        # The answer, not the IdP, was wrong (cancelled, used twice, bad signature)
        count_idp_call("web", "callback", "rejected")
        logger.warning("Login failed: %r", error)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(LOGIN_FAILED)) from error
    count_idp_call("web", "callback", "ok")

    try:
        access_token = token.get("access_token")
        user = await run_in_threadpool(
            sign_in,
            db,
            claims,
            request.app.state.settings,
            None,
            access_token if isinstance(access_token, str) else None,
        )
    except LoginNotAllowedError as error:
        # The next login asks the IdP again (prompt=login), so another account can be chosen
        request.session.clear()
        request.session[SESSION_LOGGED_OUT_KEY] = True
        logger.info("Login refused, none of the required groups")
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(LOGIN_NOT_ALLOWED)) from error

    # A color mode or language chosen on this device before the login is not lost (#922)
    if adopt_device_choices(user, request.cookies):
        await run_in_threadpool(db.commit)

    # Checked again on the way out: the session only ever holds a checked path, but the redirect
    # must not depend on every writer of the key having done so
    next_path = safe_next_path(request.session.get(SESSION_NEXT_KEY, "/"))
    request.session.clear()
    request.session[SESSION_USER_KEY] = str(user.id)
    request.session[SESSION_LOGIN_AT_KEY] = int(time.time())
    id_token = token.get("id_token")
    if isinstance(id_token, str) and len(id_token) <= MAX_ID_TOKEN_LENGTH:
        request.session[SESSION_ID_TOKEN_KEY] = id_token
    return RedirectResponse(next_path, status.HTTP_303_SEE_OTHER)


def should_retry_login(request: Request, client: Any) -> bool:
    """Decides whether a callback with an unknown state starts the login once more.

    Safari on iOS sometimes loads a page twice at once, so two logins start in parallel. The
    session keeps only the state of the later one, the IdP may answer the earlier one. Starting
    over is silent while the IdP session lasts. Without any pending state the cookie is missing,
    and a retry could only loop. One retry per attempt, so a broken setup still ends in an error.

    :param request: current request with the session; the retry marker is taken out of it
    :param client: Authlib client of the IdP, its name prefixes the stored states
    :return: True if a login is pending and was not retried yet
    """
    state_prefix = f"_state_{client.name}_"
    has_pending_login = any(key.startswith(state_prefix) for key in request.session)
    already_retried = request.session.pop(SESSION_LOGIN_RETRIED_KEY, False)
    return has_pending_login and not already_retried


def restart_login(request: Request) -> Response:
    """Marks the retry in the session and sends the browser back to the login.

    :param request: current request with the session
    :return: redirect to `/auth/login` with the remembered path
    """
    request.session[SESSION_LOGIN_RETRIED_KEY] = True
    next_path = safe_next_path(request.session.get(SESSION_NEXT_KEY, "/"))
    return RedirectResponse(
        f"/auth/login?{urlencode({'next': next_path})}", status.HTTP_303_SEE_OTHER
    )


@router.post("/logout")
async def logout(request: Request) -> Response:
    """Ends the session in the app and at the IdP, which then returns to the logged-out page.

    Without an end session endpoint, or if the IdP cannot be reached, only the session in the
    app ends. The marker left in the session makes the next login ask for a new authentication.

    :param request: current request with the session
    :return: redirect to the end session endpoint of the IdP, or to the logged-out page; in
        the demo to ``/demo``
    """
    id_token = request.session.get(SESSION_ID_TOKEN_KEY)
    request.session.clear()
    settings = request.app.state.settings
    if settings.demo_mode:
        # Nobody signed in at the IdP, the next visitor chooses a demo user again
        return RedirectResponse("/demo", status.HTTP_303_SEE_OTHER)
    request.session[SESSION_LOGGED_OUT_KEY] = True
    logged_out_url = f"{settings.base_url.rstrip('/')}/auth/logged-out"
    end_session_url = await build_end_session_url(
        request.app.state.oauth.idp, settings.oidc_client_id, logged_out_url, id_token
    )
    # Not the start page: it would forward to the IdP, whose session might sign the user back in
    return RedirectResponse(end_session_url or "/auth/logged-out", status.HTTP_303_SEE_OTHER)


async def build_end_session_url(
    client: Any, client_id: str, logged_out_url: str, id_token: str | None
) -> str | None:
    """Builds the URL that ends the session at the IdP (OIDC RP-Initiated Logout 1.0).

    :param client: Authlib client of the IdP, its metadata names the end session endpoint
    :param client_id: client id of the app at the IdP
    :param logged_out_url: absolute URL the IdP returns to; must be registered as logout callback
    :param id_token: ID token of the login as hint for the IdP, if the session kept it
    :return: the URL, or None if the IdP offers no end session endpoint or cannot be reached
    """
    try:
        metadata = await client.load_server_metadata()
    except (OAuthError, httpx2.HTTPError, ValueError) as error:
        logger.warning("Logout at the IdP skipped, metadata unavailable: %r", error)
        return None
    endpoint = metadata.get("end_session_endpoint")
    if not isinstance(endpoint, str) or not endpoint:
        return None
    params = {"client_id": client_id, "post_logout_redirect_uri": logged_out_url}
    if id_token:
        params["id_token_hint"] = id_token
    separator = "&" if "?" in endpoint else "?"
    return f"{endpoint}{separator}{urlencode(params)}"


@router.get("/logged-out", response_class=HTMLResponse)
def logged_out(request: Request) -> HTMLResponse:
    """Shows the page after a logout, which does not forward to the IdP.

    :param request: current request
    :return: the rendered page
    """
    return templates.TemplateResponse(request, "logged_out.html")
