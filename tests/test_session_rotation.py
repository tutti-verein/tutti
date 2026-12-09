# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for changing SECRET_KEY without logging everybody out (SECRET_KEY_PREVIOUS)."""

import time
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy.orm import Session

from tests.factories import make_user
from tests.helpers import sent_to_login, sign_session
from tutti.config import Settings
from tutti.db import get_db
from tutti.main import SESSION_COOKIE_NAME, create_app


@pytest.fixture
def rotated_settings(settings: Settings) -> Settings:
    """Settings after a rotation: a new key, the test key moved to SECRET_KEY_PREVIOUS.

    :param settings: Test settings, their key signs the "old" cookies.
    :return: Copy with the new key and the previous one.
    """
    return settings.model_copy(
        update={
            "secret_key": settings.secret_key.__class__("rotated-secret-key"),
            "secret_key_previous": settings.secret_key,
        }
    )


@pytest.fixture
def rotated_client(rotated_settings: Settings, db_session: Session) -> Iterator[TestClient]:
    """Test client of an app running with the rotated keys.

    :param rotated_settings: Settings with the new and the previous key.
    :param db_session: Session every request uses.
    :return: Iterator yielding the client.
    """
    app: FastAPI = create_app(rotated_settings)
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app, base_url="http://testserver.local") as client:
        yield client


def _session(user_id: str) -> dict[str, str | int]:
    """Builds the content of a fresh login session.

    :param user_id: Id of the logged-in user.
    :return: Session data.
    """
    return {"user_id": user_id, "csrf_token": "t", "login_at": int(time.time())}


def test_cookie_signed_with_the_previous_key_stays_valid_and_is_resigned(
    rotated_client: TestClient,
    settings: Settings,
    rotated_settings: Settings,
    db_session: Session,
) -> None:
    """A session from before the rotation still logs in and comes back with the new key."""
    user = make_user(db_session)
    old_cookie = sign_session(_session(str(user.id)), settings)
    rotated_client.cookies.set(SESSION_COOKIE_NAME, old_cookie, domain="testserver.local")

    response = rotated_client.get("/", follow_redirects=False)

    assert response.status_code == 200
    new_cookie = response.cookies.get(SESSION_COOKIE_NAME)
    assert new_cookie and new_cookie != old_cookie
    new_signer = TimestampSigner(rotated_settings.secret_key.get_secret_value())
    old_signer = TimestampSigner(settings.secret_key.get_secret_value())
    assert new_signer.validate(new_cookie)
    # The signature keeps its age, a rotation does not lengthen a session
    _, old_time = old_signer.unsign(old_cookie, return_timestamp=True)
    _, new_time = new_signer.unsign(new_cookie, return_timestamp=True)
    assert new_time == old_time


def test_cookie_signed_with_the_current_key_is_not_resent(
    rotated_client: TestClient, rotated_settings: Settings, db_session: Session
) -> None:
    """An unchanged session with the current key causes no new cookie."""
    user = make_user(db_session)
    rotated_client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session(_session(str(user.id)), rotated_settings),
        domain="testserver.local",
    )

    response = rotated_client.get("/", follow_redirects=False)

    assert response.status_code == 200
    assert SESSION_COOKIE_NAME not in response.cookies


def test_cookie_signed_with_an_unknown_key_is_rejected(
    rotated_client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A cookie that neither key signed counts as no session."""
    user = make_user(db_session)
    foreign = settings.model_copy(update={"secret_key": settings.secret_key.__class__("other")})
    rotated_client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session(_session(str(user.id)), foreign),
        domain="testserver.local",
    )

    response = rotated_client.get("/", follow_redirects=False)

    assert sent_to_login(response)


def test_without_previous_key_an_old_cookie_logs_out(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without SECRET_KEY_PREVIOUS a key change ends the old sessions, as before."""
    user = make_user(db_session)
    foreign = settings.model_copy(update={"secret_key": settings.secret_key.__class__("old")})
    client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session(_session(str(user.id)), foreign),
        domain="testserver.local",
    )

    assert sent_to_login(client.get("/", follow_redirects=False))
