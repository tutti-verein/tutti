# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the demo installation (#256).

Sign in without the IdP on the web and in the app, the switch that keeps all of it off in a
normal installation, the smaller limits, and the daily reset against a database of its own.
"""

import re
import time
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc import jwt
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from tests.api_helpers import anonymous, bearer
from tests.conftest import recreate_database
from tests.factories import make_group, make_user
from tests.helpers import CSRF_TOKEN, sent_to_login, sign_session
from tutti.api.routes import server_features
from tutti.api.tokens import InvalidTokenError
from tutti.clock import today
from tutti.config import Settings
from tutti.db import get_db
from tutti.demo import reset as demo_reset
from tutti.demo.tokens import (
    ALGORITHM,
    AUDIENCE,
    SUBJECT_PREFIX,
    _issuer,
    _key,
    issue_token,
    verify_token,
)
from tutti.demo.users import DEMO_USERS, FRIENDS_SLUG, USERS_BY_KEY, ensure_demo_users
from tutti.filestore import file_store
from tutti.main import SESSION_COOKIE_NAME, create_app
from tutti.models import Group, Membership, QuotaMetric, User
from tutti.quotas.entitlements import entitlements_for, limits_enforced
from tutti.seed import GROUPS


@pytest.fixture
def demo_settings(settings: Settings) -> Settings:
    """Test settings with ``DEMO_MODE``.

    :param settings: Settings of the test app.
    :return: The same settings in the demo.
    """
    return Settings(**{**settings.model_dump(), "demo_mode": True, "_env_file": None})


def prime_csrf(client: TestClient, settings: Settings) -> None:
    """Gives an anonymous client a session with a CSRF token, as a rendered page would.

    :param client: Test client.
    :param settings: Settings with the secret key.
    """
    client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session({"csrf_token": CSRF_TOKEN}, settings),
        domain="testserver.local",
    )
    client.headers["X-CSRF-Token"] = CSRF_TOKEN


def page_csrf(client: TestClient) -> dict[str, str]:
    """Reads the CSRF token of the current session from a rendered page.

    :param client: Test client with a session.
    :return: Form data with the token.
    """
    page = client.get("/").text
    match = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert match is not None
    client.headers["X-CSRF-Token"] = match.group(1)
    return {"csrf_token": match.group(1)}


@pytest.fixture
def demo_client(
    demo_settings: Settings, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """Starts the app in the demo, without seeding or resetting the shared test database.

    :param demo_settings: Settings with ``DEMO_MODE``.
    :param db_session: Session every request uses.
    :param monkeypatch: Replaces the start of the demo.
    :return: Iterator yielding the client.
    """
    monkeypatch.setattr("tutti.main.prepare_demo", lambda engine, settings: None)
    monkeypatch.setattr("tutti.demo.reset.reset_demo", lambda engine, settings, day: None)
    application: FastAPI = create_app(demo_settings)
    application.dependency_overrides[get_db] = lambda: db_session
    with TestClient(application) as test_client:
        prime_csrf(test_client, demo_settings)
        yield test_client


@pytest.fixture
def demo_group(db_session: Session) -> Group:
    """Creates a group the demo users join.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    db_session.commit()
    return group


def test_demo_routes_answer_404_outside_the_demo(client: TestClient, settings: Settings) -> None:
    """A normal installation knows no demo, whatever is sent."""
    prime_csrf(client, settings)
    assert client.get("/demo").status_code == 404
    assert client.post("/demo/login", data={"user": "mitglied"}).status_code == 404
    api = anonymous(client)
    assert api.get("/api/v1/demo/users").status_code == 404
    assert api.post("/api/v1/demo/token", json={"user": "mitglied"}).status_code == 404


def test_demo_token_is_refused_outside_the_demo(
    client: TestClient, settings: Settings, db_session: Session, demo_group: Group
) -> None:
    """A demo token signed with the right key still opens nothing without DEMO_MODE."""
    ensure_demo_users(db_session)
    db_session.commit()
    token, _ = issue_token(settings, USERS_BY_KEY["vorstand"])

    response = anonymous(client).get("/api/v1/me", headers=bearer(token))

    assert response.status_code == 401


def test_login_leads_to_the_demo_page(demo_client: TestClient) -> None:
    """In the demo the login goes to the choice of users, not to the IdP."""
    response = demo_client.get("/auth/login?next=/g/beispielstadt", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/demo?next=%2Fg%2Fbeispielstadt"


def test_demo_page_lists_every_demo_user(demo_client: TestClient) -> None:
    """The page offers one button per demo user and names the nightly reset."""
    response = demo_client.get("/demo")

    assert response.status_code == 200
    for demo in DEMO_USERS:
        assert f'value="{demo.key}"' in response.text
        assert demo.name in response.text


def test_demo_login_signs_in_as_the_chosen_user(
    demo_client: TestClient, db_session: Session, demo_group: Group
) -> None:
    """Choosing a user creates the demo users once and opens the group in their role."""
    response = demo_client.post(
        "/demo/login",
        data={"user": "notenwart", "next": "/g/beispielstadt"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispielstadt"
    assert demo_client.get("/g/beispielstadt").status_code == 200
    count = db_session.scalar(
        select(func.count()).select_from(User).where(User.oidc_subject.like("demo:%"))
    )
    assert count == len(DEMO_USERS)


def test_demo_login_refuses_unknown_users_and_foreign_targets(
    demo_client: TestClient, demo_group: Group
) -> None:
    """An unknown key is no login, and the target stays inside the app."""
    refused = demo_client.post("/demo/login", data={"user": "admin"})
    assert refused.status_code == 400

    response = demo_client.post(
        "/demo/login",
        data={"user": "mitglied", "next": "https://example.org"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/"


def test_demo_users_are_never_app_admins(db_session: Session, demo_group: Group) -> None:
    """No demo user may delete the demo groups for everybody."""
    users = ensure_demo_users(db_session)

    assert users
    assert not any(user.is_admin for user in users)


def test_demo_login_repairs_left_memberships_and_roles(
    demo_client: TestClient, db_session: Session, demo_group: Group
) -> None:
    """A visitor who leaves the group or takes a role away cannot spoil the demo."""
    users = ensure_demo_users(db_session)
    db_session.commit()
    notenwart = users[[demo.key for demo in DEMO_USERS].index("notenwart")]
    membership = db_session.scalar(select(Membership).where(Membership.user_id == notenwart.id))
    assert membership is not None
    db_session.delete(membership)
    db_session.commit()

    demo_client.post("/demo/login", data={"user": "notenwart"})

    restored = db_session.scalar(select(Membership).where(Membership.user_id == notenwart.id))
    assert restored is not None
    assert "editor" in {role.key for role in restored.roles}


def test_ensure_demo_users_runs_twice_without_doubles(
    db_session: Session, demo_group: Group
) -> None:
    """Running it again changes nothing."""
    ensure_demo_users(db_session)
    ensure_demo_users(db_session)

    memberships = db_session.scalar(
        select(func.count()).select_from(Membership).where(Membership.group_id == demo_group.id)
    )
    assert memberships == len(DEMO_USERS)


def test_logout_in_the_demo_returns_to_the_demo_page(
    demo_client: TestClient, demo_group: Group
) -> None:
    """Nobody is signed in at the IdP, so the logout skips it."""
    demo_client.post("/demo/login", data={"user": "mitglied"})

    response = demo_client.post("/auth/logout", data=page_csrf(demo_client), follow_redirects=False)

    assert response.headers["location"] == "/demo"
    assert sent_to_login(demo_client.get("/g/beispielstadt", follow_redirects=False))


def test_app_gets_a_token_and_uses_the_api(demo_client: TestClient, demo_group: Group) -> None:
    """The app lists the users, takes a token and reaches the group with it."""
    api = anonymous(demo_client)
    users = api.get("/api/v1/demo/users").json()
    assert [user["key"] for user in users] == [demo.key for demo in DEMO_USERS]

    answer = api.post("/api/v1/demo/token", json={"user": "inventarwart"})
    assert answer.status_code == 200
    body = answer.json()
    assert body["token_type"] == "Bearer"
    assert body["user"]["name"] == "Ina Inventarwart"

    me = api.get("/api/v1/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["display_name"] == "Ina Inventarwart"


def test_api_refuses_forged_and_unknown_demo_tokens(
    demo_client: TestClient, demo_settings: Settings, db_session: Session, demo_group: Group
) -> None:
    """A token signed with another key, or for a user that is gone, opens nothing."""
    api = anonymous(demo_client)
    other = Settings(**{**demo_settings.model_dump(), "secret_key": "other", "_env_file": None})
    forged, _ = issue_token(other, USERS_BY_KEY["vorstand"])
    assert api.get("/api/v1/me", headers=bearer(forged)).status_code == 401

    gone, _ = issue_token(demo_settings, USERS_BY_KEY["vorstand"])
    assert api.get("/api/v1/me", headers=bearer(gone)).status_code == 401


def test_unknown_user_for_a_token_is_refused(demo_client: TestClient) -> None:
    """Only the listed demo users get a token."""
    response = anonymous(demo_client).post("/api/v1/demo/token", json={"user": "root"})

    assert response.status_code == 422
    assert [error["field"] for error in response.json()["detail"]["errors"]] == ["user"]


def test_server_names_the_demo(demo_client: TestClient) -> None:
    """The app learns from /api/v1/server that it talks to a demo."""
    features = anonymous(demo_client).get("/api/v1/server").json()["features"]

    assert "demo" in features


def test_demo_limits_apply_without_quotas(demo_settings: Settings, db_session: Session) -> None:
    """The demo limits uploads and storage even without QUOTAS_ENABLED."""
    assert not demo_settings.quotas_enabled
    assert limits_enforced(demo_settings)
    assert demo_settings.max_upload_mb <= demo_settings.demo_max_upload_mb
    limits = entitlements_for(demo_settings).limits_for(db_session, uuid.uuid4())
    assert limits.limit(QuotaMetric.STORAGE) == demo_settings.demo_storage_mb * 1024 * 1024
    assert limits.limit(QuotaMetric.VISION_PAGES) == 0


def test_reset_refuses_to_run_outside_the_demo(settings: Settings) -> None:
    """A mistake can never empty a real database."""
    engine = create_engine(settings.database_url)
    try:
        with pytest.raises(RuntimeError):
            demo_reset.reset_demo(engine, settings, date(2026, 11, 26))
    finally:
        engine.dispose()


@pytest.fixture
def reset_database(database_url: str) -> Iterator[str]:
    """Creates an empty database of its own for the reset, which drops the whole schema.

    :param database_url: URL of the test database; the reset database gets a suffix.
    :return: Iterator yielding the URL, the database is dropped afterwards.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_demo").render_as_string(hide_password=False)
    recreate_database(own)
    yield own
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{make_url(own).database}" WITH (FORCE)'))
    maintenance.dispose()


@pytest.fixture
def small_demo_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lets ``prepare_demo`` seed for real and the reset after it seed empty groups.

    The test checks that the reset calls the seed again and what it deletes around it, not what
    the seed builds; that is ``tests/test_seed.py``. The first run stays real, so a seed that fails
    on a fresh schema still fails here; a second full run took about 40 s of the suite (#781).

    :param monkeypatch: Replaces ``seed`` in ``tutti.demo.reset`` after its first call.
    """
    calls: list[int] = []
    real_seed = demo_reset.seed

    def seed_once_for_real(db: Session, settings: Settings) -> int:
        """Runs the real seed the first time, then creates the same groups without content.

        :param db: Database session, committed here.
        :param settings: Settings naming the file store.
        :return: Number of groups created.
        """
        calls.append(1)
        if len(calls) == 1:
            return real_seed(db, settings)
        for slug, name in GROUPS:
            make_group(db, slug, name)
        db.commit()
        return len(GROUPS)

    monkeypatch.setattr("tutti.demo.reset.seed", seed_once_for_real)


# Builds the schema from all migrations twice and seeds twice: more than the default 120 s when
# several CI runs share the machine
@pytest.mark.timeout(400)
@pytest.mark.usefixtures("small_demo_seed")
def test_reset_deletes_everything_and_seeds_again(
    demo_settings: Settings, reset_database: str
) -> None:
    """The reset builds the schema anew, removes the files and runs once per day."""
    own_settings = Settings(
        **{**demo_settings.model_dump(), "database_url": reset_database, "_env_file": None}
    )
    engine: Engine = create_engine(reset_database)
    try:
        demo_reset._migrate(own_settings)
        demo_reset.prepare_demo(engine, own_settings)
        with Session(engine) as db:
            # The stand-in for the second seed below knows only the full groups (#1390)
            seeded = set(db.scalars(select(Group.slug))) - {FRIENDS_SLUG}
            assert seeded
            memberships_before = set(db.scalars(select(Membership.id)))
            make_user(db, "Besucher")
            visitor_group = make_group(db, "besuchergruppe")
            db.commit()
            visitor_group_id = visitor_group.id
        store = file_store(own_settings)
        for key in (f"{visitor_group_id}/upload.pdf", "users/someone/avatar.png"):
            # Sources must lie below DATA_DIR; save moves them to the key
            staged = own_settings.data_dir / f"staged-{uuid.uuid4()}"
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(b"%PDF-1.4 demo")
            store.save(key, staged)

        # prepare_demo marks the real day; a fixed date would match it on that day only
        next_day = today() + timedelta(days=1)
        assert demo_reset.reset_demo(engine, own_settings, next_day)

        with Session(engine) as db:
            assert set(db.scalars(select(Group.slug))) == seeded
            assert db.scalar(select(User).where(User.display_name == "Besucher")) is None
            demo_users = db.scalar(
                select(func.count()).select_from(User).where(User.oidc_subject.like("demo:%"))
            )
            assert demo_users == len(DEMO_USERS)
            # The rights cache keys on membership id and rights_version, which the reset starts
            # anew; only ids that never come back keep old cache entries from matching (#333)
            memberships_after = set(db.scalars(select(Membership.id)))
            assert memberships_after
            assert not memberships_before & memberships_after
        assert store.size(f"{visitor_group_id}/upload.pdf") is None
        assert store.size("users/someone/avatar.png") is None
        with engine.connect() as connection:
            assert demo_reset.reset_on(connection) == next_day

        assert not demo_reset.reset_demo(engine, own_settings, next_day)
    finally:
        engine.dispose()


def _claims(settings: Settings, **overrides: Any) -> dict[str, Any]:
    """Builds the claims of a valid demo token, with single claims replaced.

    :param settings: Settings naming the issuer.
    :param overrides: Claims to replace.
    :return: The claims.
    """
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": _issuer(settings),
        "aud": AUDIENCE,
        "sub": f"{SUBJECT_PREFIX}vorstand",
        "iat": now,
        "exp": now + 3600,
    }
    return {**claims, **overrides}


def _sign(settings: Settings, claims: dict[str, Any]) -> str:
    """Signs claims with the demo key, as ``issue_token`` does.

    :param settings: Settings with the secret key.
    :param claims: Claims of the token.
    :return: The compact JWT.
    """
    return jwt.encode({"alg": ALGORITHM}, claims, _key(settings), algorithms=[ALGORITHM])


BAD_CLAIMS = {
    "expired": {"exp": int(time.time()) - 3600},
    "wrong issuer": {"iss": "https://elsewhere.example/demo"},
    "wrong audience": {"aud": "someone-else"},
    "no demo subject": {"sub": "oidc-user-1"},
}


def test_verify_token_accepts_a_valid_token(demo_settings: Settings) -> None:
    """Unchanged claims pass, so the refusals below are about the single claim."""
    claims = verify_token(demo_settings, _sign(demo_settings, _claims(demo_settings)))

    assert claims["sub"] == "demo:vorstand"


@pytest.mark.parametrize("case", list(BAD_CLAIMS))
def test_verify_token_rejects_tokens_with_bad_claims(
    demo_client: TestClient, demo_settings: Settings, demo_group: Group, case: str
) -> None:
    """A signed token with expired exp, wrong iss or aud, or a foreign sub is refused, API 401."""
    token = _sign(demo_settings, _claims(demo_settings, **BAD_CLAIMS[case]))

    with pytest.raises(InvalidTokenError):
        verify_token(demo_settings, token)
    response = anonymous(demo_client).get("/api/v1/me", headers=bearer(token))
    assert response.status_code == 401


def test_demo_login_without_csrf_token_is_forbidden(
    demo_client: TestClient, demo_group: Group
) -> None:
    """POST /demo/login without a CSRF token gives 403."""
    demo_client.headers.pop("X-CSRF-Token")
    demo_client.cookies.clear()

    response = demo_client.post("/demo/login", data={"user": "mitglied"}, follow_redirects=False)

    assert response.status_code == 403


def test_api_refuses_a_demo_user_who_is_app_admin(
    demo_client: TestClient, db_session: Session, demo_group: Group, demo_settings: Settings
) -> None:
    """A demo user that became app admin after the token was issued gets 401 on the API."""
    ensure_demo_users(db_session)
    db_session.commit()
    token, _ = issue_token(demo_settings, USERS_BY_KEY["vorstand"])
    api = anonymous(demo_client)
    assert api.get("/api/v1/me", headers=bearer(token)).status_code == 200
    user = db_session.scalar(select(User).where(User.oidc_subject == "demo:vorstand"))
    assert user is not None
    user.is_admin = True
    db_session.commit()

    assert api.get("/api/v1/me", headers=bearer(token)).status_code == 401


def test_ensure_demo_users_resets_is_admin(db_session: Session, demo_group: Group) -> None:
    """The next run of ensure_demo_users takes the admin flag from a demo user again."""
    ensure_demo_users(db_session)
    user = db_session.scalar(select(User).where(User.oidc_subject == "demo:mitglied"))
    assert user is not None
    user.is_admin = True
    db_session.commit()

    ensure_demo_users(db_session)

    assert user.is_admin is False


def test_reset_refuses_a_database_without_the_marker(
    demo_settings: Settings, reset_database: str
) -> None:
    """reset_demo raises RuntimeError on an unmarked database and leaves its data alone."""
    own_settings = Settings(
        **{**demo_settings.model_dump(), "database_url": reset_database, "_env_file": None}
    )
    engine: Engine = create_engine(reset_database)
    try:
        demo_reset._migrate(own_settings)
        with Session(engine) as db:
            make_group(db, "echtegruppe")
            db.commit()

        with pytest.raises(RuntimeError):
            demo_reset.reset_demo(engine, own_settings, date(2026, 11, 27))

        with Session(engine) as db:
            assert db.scalar(select(Group).where(Group.slug == "echtegruppe")) is not None
    finally:
        engine.dispose()


def test_prepare_demo_refuses_a_database_with_data_and_no_marker(
    demo_settings: Settings, reset_database: str
) -> None:
    """prepare_demo raises RuntimeError on a database holding data and does not mark it."""
    own_settings = Settings(
        **{**demo_settings.model_dump(), "database_url": reset_database, "_env_file": None}
    )
    engine: Engine = create_engine(reset_database)
    try:
        demo_reset._migrate(own_settings)
        with Session(engine) as db:
            make_group(db, "echtegruppe")
            db.commit()

        with pytest.raises(RuntimeError):
            demo_reset.prepare_demo(engine, own_settings)

        with engine.connect() as connection:
            assert demo_reset.reset_on(connection) is None
    finally:
        engine.dispose()


def test_server_features_name_quotas_in_the_demo(
    settings: Settings, demo_settings: Settings
) -> None:
    """The demo lists "quotas" without QUOTAS_ENABLED, a normal installation does not."""
    assert not demo_settings.quotas_enabled
    assert "quotas" in server_features(demo_settings)
    assert "quotas" not in server_features(settings)
