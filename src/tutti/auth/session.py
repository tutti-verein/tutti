# SPDX-License-Identifier: AGPL-3.0-or-later
"""Logged-in user from the session cookie and the redirect to the login."""

import time
import uuid
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response

from tutti.db import DbSession
from tutti.i18n import use_user_language
from tutti.models import User

SESSION_USER_KEY = "user_id"
SESSION_NEXT_KEY = "login_next"
SESSION_LOGIN_AT_KEY = "login_at"
# The cookie renews itself with every response, so an active user would never log in again and
# groups taken away in the IdP would stay. The login is silent while the IdP session lasts.
LOGIN_MAX_AGE_SECONDS = 24 * 60 * 60


class LoginRequiredError(Exception):
    """Raised when a route needs a user but nobody is logged in."""

    def __init__(self, next_path: str) -> None:
        """Remembers where the user wanted to go.

        :param next_path: Local path to return to after the login.
        """
        self.next_path = next_path


def safe_next_path(next_path: str) -> str:
    """Accepts only local paths as redirect target after the login.

    Browsers drop tabs and line breaks from URLs and read a backslash like a slash, so
    ``/\\t/evil.example`` or ``/\\evil.example`` would turn into ``//evil.example``. Starlette
    percent-encodes these characters in the ``Location`` header today, which defuses them; the
    check does not rely on that, so a later sink (a header written by hand, ``HX-Redirect``, a
    template) stays safe as well.

    :param next_path: Path from the query string, a form or the session.
    :return: The path itself when it is local, otherwise ``/``.
    """
    has_unsafe_character = any(ord(char) < 0x20 or char in "\x7f\\" for char in next_path)
    if has_unsafe_character or not next_path.startswith("/") or next_path.startswith("//"):
        return "/"
    # Second safeguard: after the checks above no scheme or host can be left, but should one of
    # them be loosened later, the parser still refuses anything that points elsewhere
    parts = urlsplit(next_path)
    return "/" if parts.scheme or parts.netloc else next_path


def login_is_current(request: Request) -> bool:
    """Tells whether the last login is recent enough to keep the session.

    :param request: Current request with session.
    :return: ``True`` while the login is younger than ``LOGIN_MAX_AGE_SECONDS``.
    """
    return time.time() - request.session.get(SESSION_LOGIN_AT_KEY, 0) < LOGIN_MAX_AGE_SECONDS


def session_was_ended(request: Request, user: User) -> bool:
    """Tells whether the sessions of the user were ended after this login (factory reset).

    The login time is kept in whole seconds, so the end is cut to whole seconds as well: a login
    in the very second of the reset stays valid.

    :param request: Current request with session.
    :param user: User the session names.
    :return: ``True`` when the login is older than ``User.sessions_valid_from``.
    """
    valid_from = user.sessions_valid_from
    if valid_from is None:
        return False
    return request.session.get(SESSION_LOGIN_AT_KEY, 0) < int(valid_from.timestamp())


def load_session_user(request: Request, db: DbSession) -> User | None:
    """Loads the user the session names, if the login is current.

    :param request: Current request with session.
    :param db: Database session of the request.
    :return: The user, or ``None`` without a current login or after the sessions of the user
        were ended.
    """
    user_id = request.session.get(SESSION_USER_KEY)
    user = db.get(User, uuid.UUID(user_id)) if user_id and login_is_current(request) else None
    if user is not None and session_was_ended(request, user):
        user = None
    return user


async def get_optional_user(request: Request, db: DbSession) -> User | None:
    """Loads the logged-in user and stores it on ``request.state`` for the templates.

    The dependency is async on purpose (#922): the language the user chose at their account has to
    reach the context variable of the request, and a change made in a thread of the pool would
    not. The load itself runs in the pool. API paths keep the language of ``Accept-Language``.

    :param request: Current request with session.
    :param db: Database session of the request.
    :return: The user, or ``None`` without a current login or after the sessions of the user
        were ended.
    """
    user = await run_in_threadpool(load_session_user, request, db)
    request.state.user = user
    if user is not None and not request.url.path.startswith("/api/"):
        use_user_language(request.scope, user.language)
    return user


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


def require_user(request: Request, user: OptionalUser) -> User:
    """Requires a logged-in user.

    :param request: Current request, its path becomes the target after the login.
    :param user: User from the session, if any.
    :return: The logged-in user.
    :raises LoginRequiredError: When nobody is logged in.
    """
    if user is None:
        query = f"?{request.url.query}" if request.url.query else ""
        # After the login the browser follows with GET, which a form target would not answer
        raise LoginRequiredError(f"{request.url.path}{query}" if request.method == "GET" else "/")
    return user


CurrentUser = Annotated[User, Depends(require_user)]


async def redirect_to_login(request: Request, error: LoginRequiredError) -> Response:
    """Sends the browser to the login.

    htmx requests get ``HX-Redirect``. Plain ``GET`` requests get a small interim page with
    status 200 instead of the redirect (#589): it carries the generic link preview tags of
    ``base.html``, so the crawler of a messenger sees them, and forwards browsers at once via
    a small script (``login-redirect.js``). It is the same page for everyone (no user-agent
    detection) and shows nothing of the requested page. Other methods keep the redirect.

    :param request: Request that needed a login.
    :param error: Error holding the path to return to; it is checked again here, so no sink
        sees an unsafe target.
    :return: HX-Redirect response, interim page or redirect response.
    """
    login_url = f"/auth/login?{urlencode({'next': safe_next_path(error.next_path)})}"
    if "hx-request" in request.headers:
        return Response(headers={"HX-Redirect": login_url})
    if request.method == "GET":
        # Late import: the templating module imports helpers of this package
        from tutti.templating import templates

        return templates.TemplateResponse(
            request,
            "login_redirect.html",
            {"login_url": login_url},
            headers={"Cache-Control": "no-store"},
        )
    return RedirectResponse(login_url, status.HTTP_303_SEE_OTHER)
