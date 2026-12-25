# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sign in to the demo without the IdP (#256): the page ``/demo`` and the token for the app.

Every route answers 404 without ``DEMO_MODE``. On the web a visitor picks one of the demo users
and gets an ordinary session, as after a login at the IdP. The native app lists the users with
``GET /api/v1/demo/users`` and gets an access token from ``POST /api/v1/demo/token``, which
``get_api_user`` accepts in the demo only. Both count against the ``login`` rate limit per
address, so a script cannot hand out tokens without end.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import Field
from sqlalchemy import select

from tutti.api.errors import refused_field
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.auth.session import (
    SESSION_LOGIN_AT_KEY,
    SESSION_USER_KEY,
    safe_next_path,
)
from tutti.config import Settings
from tutti.db import DbSession
from tutti.demo.tokens import issue_token
from tutti.demo.users import DEMO_USERS, USERS_BY_KEY, DemoUser, ensure_demo_users
from tutti.i18n import N_, _
from tutti.input_limits import MAX_NAME_LENGTH
from tutti.models import User
from tutti.ratelimit import client_address, enforce
from tutti.templating import templates

router = APIRouter(tags=["demo"])

UNKNOWN_USER = N_("Diesen Demo-Zugang gibt es nicht.")


def require_demo(request: Request, *, api: bool = False) -> Settings:
    """Lets a route of the demo answer only in a demo installation.

    :param request: Current request, its app holds the settings.
    :param api: For the routes of the app: they also need the API (``OIDC_API_AUDIENCE``), since
        a token would open nothing without it.
    :return: The settings.
    :raises HTTPException: 404 without ``DEMO_MODE``, or for the app without the API.
    """
    settings: Settings = request.app.state.settings
    if not settings.demo_mode or (api and not settings.oidc_api_audience):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return settings


def demo_user(db: DbSession, demo: DemoUser) -> User:
    """Loads a demo user after repairing the demo users (``ensure_demo_users``).

    :param db: Database session of the request, committed here.
    :param demo: The chosen demo user.
    :return: The stored user.
    """
    ensure_demo_users(db)
    db.commit()
    user = db.scalar(select(User).where(User.oidc_subject == demo.subject))
    if user is None:
        raise RuntimeError(f"demo user {demo.key} missing after ensure_demo_users")
    return user


@router.get("/demo", response_class=HTMLResponse)
def demo_page(request: Request, next: str = "/") -> HTMLResponse:
    """Shows the demo users to choose from.

    :param request: Current request.
    :param next: Path inside the app to return to after signing in.
    :return: Rendered page, without login.
    :raises HTTPException: 404 without ``DEMO_MODE``.
    """
    settings = require_demo(request)
    return templates.TemplateResponse(
        request,
        "demo/index.html",
        {
            "demo_users": DEMO_USERS,
            "next_path": safe_next_path(next),
            "reset_hour": settings.demo_reset_hour,
            "max_upload_mb": settings.max_upload_mb,
        },
    )


@router.post("/demo/login")
def demo_login(
    request: Request,
    db: DbSession,
    user: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
) -> Response:
    """Signs the visitor in as the chosen demo user and starts a fresh session.

    :param request: Current request with the session.
    :param db: Database session of the request.
    :param user: Key of the demo user.
    :param next: Path inside the app to return to.
    :return: Redirect to the path.
    :raises HTTPException: 404 without ``DEMO_MODE``, 400 for an unknown user, 429 after too
        many logins from the same address.
    """
    require_demo(request)
    enforce(request, "login", client_address(request))
    demo = USERS_BY_KEY.get(user)
    if demo is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(UNKNOWN_USER))
    stored = demo_user(db, demo)
    request.session.clear()
    request.session[SESSION_USER_KEY] = str(stored.id)
    request.session[SESSION_LOGIN_AT_KEY] = int(time.time())
    return RedirectResponse(safe_next_path(next), status.HTTP_303_SEE_OTHER)


class DemoUserInfo(ResponseModel):
    """A demo user the app offers to sign in as."""

    key: str = Field(description="Key for POST /api/v1/demo/token.")
    name: str = Field(description="Invented display name.")
    label: str = Field(description="German name of the role.")
    description: str = Field(description="One German line on what the user may do.")


class DemoTokenRequest(RequestModel):
    """Which demo user the app signs in as."""

    user: Annotated[str, Shown(max_length=MAX_NAME_LENGTH)] = Field(
        description="Key of a demo user from GET /api/v1/demo/users."
    )


class DemoToken(ResponseModel):
    """Access token of a demo user, sent as Bearer token like one of the IdP."""

    access_token: str = Field(description="Bearer token for /api/v1.")
    token_type: str = Field(default="Bearer", description="Always Bearer.")
    expires_in: int = Field(description="Lifetime in seconds.")
    user: DemoUserInfo


def _info(demo: DemoUser) -> DemoUserInfo:
    """Describes a demo user for the app.

    :param demo: The demo user.
    :return: Its public fields.
    """
    return DemoUserInfo(
        key=demo.key,
        name=demo.name,
        label=str(demo.label),
        description=str(demo.description),
    )


@router.get("/api/v1/demo/users")
def demo_users(request: Request) -> list[DemoUserInfo]:
    """Lists the demo users, without login.

    :param request: Current request.
    :return: The demo users in a fixed order.
    :raises HTTPException: 404 without ``DEMO_MODE`` or ``OIDC_API_AUDIENCE``.
    """
    require_demo(request, api=True)
    return [_info(demo) for demo in DEMO_USERS]


@router.post("/api/v1/demo/token")
def demo_token(request: Request, db: DbSession, body: DemoTokenRequest) -> DemoToken:
    """Hands out an access token of a demo user, without login.

    :param request: Current request.
    :param db: Database session of the request.
    :param body: The chosen demo user.
    :return: The token.
    :raises HTTPException: 404 without ``DEMO_MODE`` or ``OIDC_API_AUDIENCE``, 422 for an
        unknown user, 429 after too many tokens for the same address.
    """
    settings = require_demo(request, api=True)
    enforce(request, "login", client_address(request))
    demo = USERS_BY_KEY.get(body.user)
    if demo is None:
        raise refused_field("user", _(UNKNOWN_USER))
    demo_user(db, demo)
    token, seconds = issue_token(settings, demo)
    return DemoToken(access_token=token, expires_in=seconds, user=_info(demo))
