# SPDX-License-Identifier: AGPL-3.0-or-later
"""Logged-in user from the session cookie and the redirect to the login."""

import time
import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, Request, status
from fastapi.responses import RedirectResponse, Response

from tutti.db import DbSession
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

    :param next_path: Path from the query string or the session.
    :return: The path itself when it is local, otherwise ``/``.
    """
    is_local_path = next_path.startswith("/") and not next_path.startswith(("//", "/\\"))
    return next_path if is_local_path else "/"


def login_is_current(request: Request) -> bool:
    """Tells whether the last login is recent enough to keep the session.

    :param request: Current request with session.
    :return: ``True`` while the login is younger than ``LOGIN_MAX_AGE_SECONDS``.
    """
    return time.time() - request.session.get(SESSION_LOGIN_AT_KEY, 0) < LOGIN_MAX_AGE_SECONDS


def get_optional_user(request: Request, db: DbSession) -> User | None:
    """Loads the logged-in user and stores it on ``request.state`` for the templates.

    :param request: Current request with session.
    :param db: Database session of the request.
    :return: The user, or ``None`` without a current login.
    """
    user_id = request.session.get(SESSION_USER_KEY)
    user = db.get(User, uuid.UUID(user_id)) if user_id and login_is_current(request) else None
    request.state.user = user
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
    """Sends the browser to the login, for htmx requests via ``HX-Redirect``.

    :param request: Request that needed a login.
    :param error: Error holding the path to return to.
    :return: Redirect response.
    """
    login_url = f"/auth/login?{urlencode({'next': error.next_path})}"
    if "hx-request" in request.headers:
        return Response(headers={"HX-Redirect": login_url})
    return RedirectResponse(login_url, status.HTTP_303_SEE_OTHER)
