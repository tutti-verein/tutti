# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the OIDC login, admin and group sync, session lifetime and CSRF protection.

The identity provider is replaced by mocks, so no network access is needed.
"""

import asyncio
import base64
import json
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from authlib.integrations.base_client import OAuthError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from joserfc.errors import BadSignatureError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import CSRF_TOKEN, log_in, sent_to_login, sign_session
from tests.test_profile_picture import ENTRA_GRAPH_PHOTO, PNG, serving
from tutti.auth import routes as auth_routes
from tutti.auth.oidc import (
    LOGIN_TIMEOUT_SECONDS,
    METADATA_TTL_SECONDS,
    LoginNotAllowedError,
    PartialClaims,
    apply_claims,
    build_oauth,
    expire_old_metadata,
    read_claims,
    read_groups,
)
from tutti.auth.routes import IDP_UNREACHABLE, LOGIN_FAILED
from tutti.auth.session import LOGIN_MAX_AGE_SECONDS
from tutti.config import Settings
from tutti.main import SESSION_COOKIE_NAME, create_app
from tutti.models import Membership, Role, User
from tutti.observability import REGISTRY

IDP_METADATA = {
    "issuer": "http://idp.test",
    "authorization_endpoint": "http://idp.test/authorize",
    "token_endpoint": "http://idp.test/token",
    "jwks_uri": "http://idp.test/jwks",
}
END_SESSION_METADATA = {"end_session_endpoint": "http://idp.test/end-session"}


@pytest.fixture
def idp(app: FastAPI) -> Any:
    """Replaces the metadata lookup of the OAuth client with fixed endpoints.

    :param app: App under test.
    :return: The OAuth client of the identity provider.
    """
    client = app.state.oauth.idp
    client.load_server_metadata = AsyncMock(return_value=IDP_METADATA)
    return client


def finish_login(client: TestClient, idp: Any, claims: dict[str, Any]) -> Any:
    """Completes a login with the given claims, as if the IdP had returned them.

    :param client: Test client.
    :param idp: Mocked OAuth client of the identity provider.
    :param claims: Claims of the ID token, ``groups`` defaults to an empty list.
    :return: Response of the callback, without following the redirect.
    """
    idp.authorize_access_token = AsyncMock(return_value={"userinfo": {"groups": [], **claims}})
    return client.get("/auth/callback", follow_redirects=False)


def test_anonymous_visitor_goes_straight_to_the_login(client: TestClient) -> None:
    """The start page sends visitors without session to the login."""
    response = client.get("/", follow_redirects=False)

    # The interim page (#589) forwards at once, tags for crawlers included
    assert response.status_code == 200
    assert 'href="/auth/login?next=%2F"' in response.text
    assert "data-login-redirect" in response.text


def test_login_redirects_with_pkce_and_nonce(client: TestClient, idp: Any) -> None:
    """The login redirect uses PKCE, a nonce and asks for the groups scope."""
    response = client.get("/auth/login", follow_redirects=False)

    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert location.netloc == "idp.test"
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"]
    assert query["state"]
    assert query["nonce"]
    assert query["redirect_uri"] == ["http://testserver/auth/callback"]
    assert "groups" in query["scope"][0].split()


def test_first_login_creates_user_from_subject(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """The first login creates a user with normalized email and no admin rights."""
    claims = {"sub": "abc", "email": "Max@Example.org", "email_verified": True, "name": "Max"}

    response = finish_login(client, idp, claims)

    user = db_session.scalar(select(User).where(User.oidc_subject == "abc"))
    assert response.status_code == 303
    assert user is not None
    assert user.email == "max@example.org"
    assert user.display_name == "Max"
    assert user.is_admin is False


def test_repeated_login_updates_the_same_user(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """Users are identified by subject, a changed email updates them."""
    finish_login(client, idp, {"sub": "abc", "email": "old@example.org", "email_verified": True})
    finish_login(client, idp, {"sub": "abc", "email": "new@example.org", "email_verified": True})

    user_count = db_session.scalar(select(func.count()).select_from(User))
    user = db_session.scalar(select(User).where(User.oidc_subject == "abc"))
    assert user_count == 1
    assert user.email == "new@example.org"


def user_with_subject(db: Session, subject: str) -> User:
    """Looks up a user by OIDC subject.

    :param db: Database session.
    :param subject: Subject from the ID token.
    :return: The user.
    """
    return db.scalar(select(User).where(User.oidc_subject == subject))


def memberships_of(db: Session, subject: str) -> dict[str, Membership]:
    """Lists the memberships of a user by group slug.

    :param db: Database session.
    :param subject: Subject of the user.
    :return: Membership per group slug.
    """
    memberships = db.scalars(
        select(Membership).where(Membership.user_id == user_with_subject(db, subject).id)
    ).all()
    return {membership.group.slug: membership for membership in memberships}


def graph_callback(
    client: TestClient,
    idp: Any,
    app: FastAPI,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    access_token: object,
) -> Any:
    """Runs an Entra callback whose token answer carries the given access token.

    The picture fetch of the sign-in goes to a fake that serves a PNG for every request.

    :param client: Test client.
    :param idp: Mocked OAuth client of the identity provider.
    :param app: App under test, receives the Entra settings.
    :param settings: Settings of the app under test.
    :param monkeypatch: Replaces the sign-in used by the callback with one that has the fake client.
    :param access_token: Value of ``access_token`` in the token answer.
    :return: The fake whose ``requests`` list holds what the callback asked for.
    """
    fake = serving(PNG)
    real_sign_in = auth_routes.sign_in
    monkeypatch.setattr(
        auth_routes,
        "sign_in",
        lambda db, claims, cfg, _client, token: real_sign_in(db, claims, cfg, fake.client, token),
    )
    app.state.settings = settings.model_copy(update={"oidc_provider": "entra"})
    claims = {"sub": "abc", "oid": "abc", "email": "ada@example.org", "picture": ENTRA_GRAPH_PHOTO}
    idp.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"groups": [], **claims}, "access_token": access_token}
    )
    response = client.get("/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    return fake


def test_entra_callback_fetches_the_graph_photo_with_the_access_token(
    client: TestClient,
    idp: Any,
    app: FastAPI,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The access token of the token answer reaches Graph as a bearer token (#611)."""
    fake = graph_callback(client, idp, app, settings, monkeypatch, "graph-token-value")

    assert [str(request.url) for request in fake.requests] == [ENTRA_GRAPH_PHOTO]
    assert fake.requests[0].headers["authorization"] == "Bearer graph-token-value"


@pytest.mark.parametrize("access_token", [None, 12345, ["graph-token-value"], b"graph-token-value"])
def test_entra_callback_ignores_an_access_token_that_is_no_string(
    client: TestClient,
    idp: Any,
    app: FastAPI,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    access_token: object,
) -> None:
    """A token that is not a string starts no Graph request."""
    fake = graph_callback(client, idp, app, settings, monkeypatch, access_token)

    assert fake.requests == []


def test_admin_group_grants_admin(client: TestClient, idp: Any, db_session: Session) -> None:
    """Membership in the admin group grants admin rights."""
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": ["tutti-admins"]})

    assert user_with_subject(db_session, "abc").is_admin is True


@pytest.mark.parametrize("group", ["Tutti-Admins", "tutti-admins-2", "admins"])
def test_similar_group_name_grants_nothing(
    client: TestClient, idp: Any, db_session: Session, group: str
) -> None:
    """Only the exact admin group name counts.

    :param group: Group name that resembles the admin group.
    """
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": [group]})

    assert user_with_subject(db_session, "abc").is_admin is False


def test_changed_address_never_grants_admin(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """The email address never grants admin rights."""
    claims = {"sub": "abc", "email": "tutti-admins@a.test", "email_verified": True}

    finish_login(client, idp, claims)

    assert user_with_subject(db_session, "abc").is_admin is False


def test_admin_ends_with_the_admin_group(client: TestClient, idp: Any, db_session: Session) -> None:
    """Leaving the admin group removes the rights on the next login."""
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": ["tutti-admins"]})
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": []})

    assert user_with_subject(db_session, "abc").is_admin is False


@pytest.mark.parametrize(
    "groups",
    [
        ["tutti-beispiel"],
        ["tutti-beispiel-editor"],
        ["beispiel"],
        ["Tutti Beispiel", "tutti-admins"],
    ],
)
def test_idp_groups_grant_no_membership(
    client: TestClient, idp: Any, db_session: Session, groups: list[str]
) -> None:
    """Memberships and roles are kept in the app, a group named like a Tutti group gives none.

    :param groups: Groups claim of the login.
    """
    make_group(db_session, "beispiel")

    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": groups})

    assert memberships_of(db_session, "abc") == {}


def test_login_keeps_memberships_and_roles_set_in_the_app(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """Neither a missing group nor an empty claim touches what the app holds."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR, extra_roles=("board",))

    finish_login(client, idp, {"sub": user.oidc_subject, "email": "x@a.test", "groups": []})

    membership = memberships_of(db_session, user.oidc_subject)["beispiel"]
    assert {role.key for role in membership.roles} == {"editor", "board"}


def test_missing_groups_claim_takes_the_admin_flag(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """Without groups claim nothing is guessed: no admin, the memberships stay."""
    group = make_group(db_session, "beispiel")
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test", "groups": ["tutti-admins"]})
    add_member(db_session, group, user_with_subject(db_session, "abc"))
    idp.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"sub": "abc", "email": "x@a.test"}}
    )
    idp.userinfo = AsyncMock(return_value={"sub": "abc", "email": "x@a.test"})

    client.get("/auth/callback", follow_redirects=False)

    db_session.expire_all()
    assert user_with_subject(db_session, "abc").is_admin is False
    assert memberships_of(db_session, "abc").keys() == {"beispiel"}


@pytest.mark.parametrize(
    ("groups", "expected"),
    [(None, set()), ("beispiel", {"beispiel"}), (["a", 1, None], {"a"}), ({"a": 1}, set())],
)
def test_read_groups_accepts_only_group_names(groups: Any, expected: set[str]) -> None:
    """Strings and lists of strings count, every other claim value is ignored.

    :param groups: Raw value of the groups claim.
    :param expected: Expected group names.
    """
    assert read_groups({"groups": groups}) == expected


def test_login_returns_to_requested_page(client: TestClient, idp: Any) -> None:
    """After the login the user lands on the page asked for."""
    client.get("/auth/login", params={"next": "/g/mv?tab=1"}, follow_redirects=False)

    response = finish_login(
        client, idp, {"sub": "abc", "email": "x@example.org", "email_verified": False}
    )

    assert response.headers["location"] == "/g/mv?tab=1"


@pytest.mark.parametrize(
    "target",
    [
        "//evil.test",
        "/\\evil.test",
        "https://evil.test",
        "evil",
        "/\t/evil.test",
        "/\r\n/evil.test",
    ],
)
def test_login_ignores_external_return_targets(client: TestClient, idp: Any, target: str) -> None:
    """Return targets outside the app lead to the start page instead.

    :param target: Return target that must not be followed.
    """
    client.get("/auth/login", params={"next": target}, follow_redirects=False)

    response = finish_login(
        client, idp, {"sub": "abc", "email": "x@example.org", "email_verified": False}
    )

    assert response.headers["location"] == "/"


def test_callback_checks_the_stored_return_target_again(
    client: TestClient, idp: Any, settings: Settings
) -> None:
    """A target that reached the session unchecked still leads to the start page.

    :param settings: Settings of the app, their key signs the forged session.
    """
    client.cookies.set(SESSION_COOKIE_NAME, sign_session({"login_next": "//evil.test"}, settings))

    response = finish_login(
        client, idp, {"sub": "abc", "email": "x@example.org", "email_verified": False}
    )

    assert response.headers["location"] == "/"


def test_failed_login_shows_german_error_and_keeps_user_out(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """An error from the IdP shows a German message and creates no user."""
    idp.authorize_access_token = AsyncMock(side_effect=OAuthError(error="access_denied"))

    response = client.get("/auth/callback")

    assert response.status_code == 400
    assert "Anmeldung ist fehlgeschlagen" in response.text
    assert db_session.scalar(select(func.count()).select_from(User)) == 0


def start_login(client: TestClient, next_path: str = "/") -> str:
    """Starts a login like the browser does and returns the state sent to the IdP.

    :param client: test client, keeps the session cookie
    :param next_path: path to return to after the login
    :return: the state parameter of the authorization redirect
    """
    response = client.get("/auth/login", params={"next": next_path}, follow_redirects=False)
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def return_from_idp(client: TestClient, state: str) -> Any:
    """Calls the callback like the IdP redirect does, without following redirects.

    :param client: test client with the session cookie
    :param state: state the IdP sends back
    :return: the response of the callback
    """
    return client.get(
        "/auth/callback", params={"code": "c", "state": state}, follow_redirects=False
    )


def test_answer_to_an_overtaken_login_starts_the_login_again(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """Safari loads the start page twice, the IdP answers the login the session no longer knows."""
    earlier_state = start_login(client, "/g/mv")
    start_login(client, "/g/mv")

    response = return_from_idp(client, earlier_state)

    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2Fg%2Fmv"
    assert db_session.scalar(select(func.count()).select_from(User)) == 0


def test_login_after_a_retry_succeeds(client: TestClient, idp: Any) -> None:
    """The restarted login completes and returns to the remembered page."""
    earlier_state = start_login(client, "/g/mv")
    start_login(client, "/g/mv")
    return_from_idp(client, earlier_state)
    start_login(client, "/g/mv")

    response = finish_login(client, idp, {"sub": "abc", "email": "x@example.org"})

    assert response.status_code == 303
    assert response.headers["location"] == "/g/mv"


def test_retry_checks_the_stored_return_target_again(
    client: TestClient, idp: Any, settings: Settings
) -> None:
    """A target that reached the session unchecked is not carried into the restarted login.

    :param settings: Settings of the app, their key signs the changed session.
    """
    earlier_state = start_login(client)
    start_login(client)
    signer = TimestampSigner(settings.secret_key.get_secret_value())
    stored = signer.unsign(client.cookies[SESSION_COOKIE_NAME])
    session = json.loads(base64.b64decode(stored))
    session["login_next"] = "//evil.test"
    # Replace, not add: a second cookie of the same name would leave the real one in use
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE_NAME, sign_session(session, settings))

    response = return_from_idp(client, earlier_state)

    assert response.headers["location"] == "/auth/login?next=%2F"


def test_overtaken_login_is_retried_only_once(client: TestClient, idp: Any) -> None:
    """A second mismatch in the same attempt ends with the error instead of a loop."""
    earlier_state = start_login(client)
    start_login(client)
    return_from_idp(client, earlier_state)
    start_login(client)

    response = return_from_idp(client, earlier_state)

    assert response.status_code == 400
    assert "Anmeldung ist fehlgeschlagen" in response.text


def test_callback_without_a_pending_login_fails(client: TestClient, idp: Any) -> None:
    """Without any pending login (cookie missing or blocked) there is nothing to retry."""
    response = return_from_idp(client, "unknown")

    assert response.status_code == 400
    assert "Anmeldung ist fehlgeschlagen" in response.text


def test_read_claims_rejects_mismatching_userinfo() -> None:
    """Userinfo for another subject must not be merged into the claims."""
    idp = AsyncMock()
    idp.userinfo.return_value = {"sub": "other", "email": "x@example.org"}

    with pytest.raises(OAuthError):
        asyncio.run(read_claims(idp, {"userinfo": {"sub": "abc"}}))


def test_read_claims_adds_missing_claims_from_userinfo() -> None:
    """Claims missing in the ID token are fetched from the userinfo endpoint."""
    idp = AsyncMock()
    idp.userinfo.return_value = {"sub": "abc", "email": "x@example.org", "groups": ["beispiel"]}

    claims = asyncio.run(read_claims(idp, {"userinfo": {"sub": "abc"}}))

    assert claims["email"] == "x@example.org"
    assert claims["groups"] == ["beispiel"]


def test_logout_clears_session(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """After logout the start page requires a login again."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)
    assert "Abmelden" in client.get("/").text

    response = client.post("/auth/logout", follow_redirects=False)

    assert response.status_code == 303
    assert sent_to_login(client.get("/", follow_redirects=False))


def test_logout_without_end_session_endpoint_stays_in_the_app(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """Without an end session endpoint the logout shows a page in the app, not the login."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)

    response = client.post("/auth/logout")

    assert response.status_code == 200
    assert "Wieder anmelden" in response.text
    assert "Abmelden" not in response.text


def post_logout_with_page_token(client: TestClient) -> Any:
    """Posts the logout with the CSRF token a rendered page hands out, as a browser would.

    :param client: Test client signed in through the callback, so without the test token.
    :return: Response of the logout, without following the redirect.
    """
    page = client.get("/auth/logged-out").text
    token = page.split('"X-CSRF-Token": "', 1)[1].split('"', 1)[0]
    return client.post("/auth/logout", headers={"X-CSRF-Token": token}, follow_redirects=False)


def test_logout_ends_the_session_at_the_idp(client: TestClient, idp: Any) -> None:
    """Logout sends the browser to the end session endpoint with the ID token as hint."""
    idp.load_server_metadata.return_value = {**IDP_METADATA, **END_SESSION_METADATA}
    client.get("/auth/login", follow_redirects=False)
    idp.authorize_access_token = AsyncMock(
        return_value={
            "id_token": "header.payload.signature",
            "userinfo": {"sub": "abc", "email": "max@example.org", "groups": []},
        }
    )
    client.get("/auth/callback", follow_redirects=False)

    response = post_logout_with_page_token(client)

    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert response.status_code == 303
    assert f"{location.scheme}://{location.netloc}{location.path}" == "http://idp.test/end-session"
    assert query["id_token_hint"] == ["header.payload.signature"]
    assert query["client_id"] == ["tutti"]
    assert query["post_logout_redirect_uri"] == ["http://testserver/auth/logged-out"]
    assert sent_to_login(client.get("/", follow_redirects=False))


def test_logout_without_id_token_names_the_client(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """Without a stored ID token the IdP learns the app from the client id alone."""
    idp.load_server_metadata.return_value = {**IDP_METADATA, **END_SESSION_METADATA}
    user = make_user(db_session)
    log_in(client, user, settings)

    response = client.post("/auth/logout", follow_redirects=False)

    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert "id_token_hint" not in query
    assert query["client_id"] == ["tutti"]


def test_oversized_id_token_stays_out_of_the_session_cookie(client: TestClient, idp: Any) -> None:
    """A huge ID token would push the cookie past the browser limit, so it is not stored."""
    idp.load_server_metadata.return_value = {**IDP_METADATA, **END_SESSION_METADATA}
    client.get("/auth/login", follow_redirects=False)
    idp.authorize_access_token = AsyncMock(
        return_value={
            "id_token": "x" * 5000,
            "userinfo": {"sub": "abc", "email": "max@example.org", "groups": []},
        }
    )
    client.get("/auth/callback", follow_redirects=False)

    response = post_logout_with_page_token(client)

    assert "id_token_hint" not in parse_qs(urlsplit(response.headers["location"]).query)


def test_logout_falls_back_to_the_app_when_the_idp_is_unreachable(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """An unreachable IdP must not keep the user signed in to the app."""
    idp.load_server_metadata.side_effect = httpx2.ConnectError("unreachable")
    user = make_user(db_session)
    log_in(client, user, settings)

    response = client.post("/auth/logout", follow_redirects=False)

    assert response.headers["location"] == "/auth/logged-out"
    assert sent_to_login(client.get("/", follow_redirects=False))


def test_first_login_after_logout_asks_for_a_new_authentication(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """After an explicit logout the IdP gets ``prompt=login``, later logins stay silent."""
    user = make_user(db_session)
    log_in(client, user, settings)
    client.post("/auth/logout")

    first = client.get("/auth/login", follow_redirects=False)
    second = client.get("/auth/login", follow_redirects=False)

    assert parse_qs(urlsplit(first.headers["location"]).query)["prompt"] == ["login"]
    assert "prompt" not in parse_qs(urlsplit(second.headers["location"]).query)


def test_login_without_logout_stays_silent(client: TestClient, idp: Any) -> None:
    """A normal login does not force the IdP to ask again."""
    response = client.get("/auth/login", follow_redirects=False)

    assert "prompt" not in parse_qs(urlsplit(response.headers["location"]).query)


def test_forms_may_redirect_to_the_idp(client: TestClient) -> None:
    """The CSP lets the logout form redirect to the IdP, but to no other site."""
    csp = client.get("/auth/logged-out").headers["content-security-policy"]

    assert "form-action 'self' http://idp.test" in csp


def test_stale_login_is_renewed_so_that_groups_are_read_again(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An old login is sent through the IdP again so group changes take effect."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    log_in(client, user, settings, login_age_seconds=LOGIN_MAX_AGE_SECONDS + 1)

    response = client.get("/g/beispiel?tab=1", follow_redirects=False)

    assert response.status_code == 200
    assert 'href="/auth/login?next=%2Fg%2Fbeispiel%3Ftab%3D1"' in response.text


def test_stale_login_does_not_return_to_a_form_target(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A stale form post returns to the start page, not to the POST-only route."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    log_in(client, user, settings, login_age_seconds=LOGIN_MAX_AGE_SECONDS + 1)

    response = client.post("/g/beispiel/profile/instruments", data={}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2F"


def test_session_from_before_the_login_time_counts_as_stale(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Sessions without login time, from older versions, count as stale."""
    user = make_user(db_session)
    client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session({"user_id": str(user.id)}, settings),
        domain="testserver.local",
    )

    assert sent_to_login(client.get("/", follow_redirects=False))


def test_fresh_login_stays_signed_in(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """A fresh login keeps the user signed in."""
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test"})

    assert client.get("/", follow_redirects=False).status_code == 200


def test_post_without_csrf_token_is_rejected(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Posts without CSRF token answer 403."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)
    del client.headers["X-CSRF-Token"]

    response = client.post("/auth/logout")

    assert response.status_code == 403
    assert "Abmelden" in client.get("/").text


def test_post_with_wrong_csrf_token_is_rejected(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Posts with a wrong CSRF token answer 403."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)

    response = client.post("/auth/logout", headers={"X-CSRF-Token": "wrong"})

    assert response.status_code == 403


def test_post_accepts_csrf_token_from_form_field(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """Plain HTML forms send the token as a field instead of a header."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)
    del client.headers["X-CSRF-Token"]

    response = client.post("/auth/logout", data={"csrf_token": CSRF_TOKEN}, follow_redirects=False)

    assert response.status_code == 303


def test_post_from_foreign_origin_is_rejected(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A foreign Origin is rejected even with a valid token."""
    user = User(oidc_subject="abc", display_name="Max")
    db_session.add(user)
    db_session.commit()
    log_in(client, user, settings)

    response = client.post("/auth/logout", headers={"Origin": "https://evil.test"})

    assert response.status_code == 403


def test_session_cookie_is_http_only_and_lax(client: TestClient, idp: Any) -> None:
    """The session cookie is HttpOnly, SameSite=Lax and not Secure over plain HTTP."""
    response = client.get("/auth/login", follow_redirects=False)

    cookie = response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE_NAME}=" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie


def test_session_cookie_is_secure_behind_https(settings: Settings) -> None:
    """With an https base URL the session cookie is marked Secure."""
    https_settings = settings.model_copy(update={"base_url": "https://tutti.example"})
    https_app = create_app(https_settings)
    https_app.state.oauth.idp.load_server_metadata = AsyncMock(return_value=IDP_METADATA)

    with TestClient(https_app, base_url="https://tutti.example") as client:
        response = client.get("/auth/login", follow_redirects=False)

    assert "secure" in response.headers["set-cookie"].lower()


def finish_login_with_raw_claims(client: TestClient, idp: Any, claims: dict[str, Any]) -> Any:
    """Completes a login with exactly these ID token claims, without a default ``groups`` claim.

    :param client: Test client.
    :param idp: Mocked OAuth client of the identity provider.
    :param claims: Claims of the ID token, used as they are.
    :return: Response of the callback, without following the redirect.
    """
    idp.authorize_access_token = AsyncMock(return_value={"userinfo": claims})
    return client.get("/auth/callback", follow_redirects=False)


def test_configured_groups_claim_grants_admin_but_no_membership(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """With ``oidc_groups_claim="roles"`` the ``roles`` claim grants admin, never a membership."""
    settings.oidc_groups_claim = "roles"
    make_group(db_session, "beispiel")

    finish_login_with_raw_claims(
        client,
        idp,
        {"sub": "abc", "email": "x@a.test", "roles": ["tutti-admins", "tutti-beispiel"]},
    )

    assert user_with_subject(db_session, "abc").is_admin is True
    assert memberships_of(db_session, "abc") == {}


def test_other_claim_than_the_configured_one_grants_nothing(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """With ``oidc_groups_claim="roles"`` the same values in ``groups`` grant nothing."""
    settings.oidc_groups_claim = "roles"
    make_group(db_session, "beispiel")

    finish_login_with_raw_claims(
        client,
        idp,
        {
            "sub": "abc",
            "email": "x@a.test",
            "groups": ["tutti-admins", "tutti-beispiel"],
            "roles": [],
        },
    )

    assert user_with_subject(db_session, "abc").is_admin is False
    assert memberships_of(db_session, "abc") == {}


def test_read_groups_reads_the_named_claim() -> None:
    """``read_groups`` takes the groups from the claim it is told to, not from ``groups``."""
    claims = {"groups": ["a"], "roles": ["b"]}

    assert read_groups(claims, "roles") == {"b"}


def test_read_claims_asks_userinfo_for_a_missing_email() -> None:
    """With the configured claim in the ID token, userinfo still completes the missing email."""
    idp = AsyncMock()
    idp.userinfo.return_value = {"sub": "abc", "email": "x@example.org"}

    claims = asyncio.run(
        read_claims(idp, {"userinfo": {"sub": "abc", "roles": ["r"]}}, groups_claim="roles")
    )

    assert claims["email"] == "x@example.org"
    assert claims["roles"] == ["r"]


@pytest.mark.parametrize(
    ("error", "partial"),
    [(KeyError("userinfo_endpoint"), False), (httpx2.ConnectError("down"), True)],
    ids=["no userinfo endpoint", "unreachable"],
)
def test_read_claims_goes_on_when_userinfo_fails_but_the_groups_are_there(
    error: Exception, partial: bool
) -> None:
    """Email is optional: a failing userinfo call keeps the ID token claims and the login.

    :param error: What the call raises; Authlib raises a KeyError without an endpoint.
    :param partial: Whether a missing claim says nothing about the user (#1043).
    """
    idp = AsyncMock()
    idp.userinfo.side_effect = error

    claims = asyncio.run(
        read_claims(idp, {"userinfo": {"sub": "abc", "roles": ["r"]}}, groups_claim="roles")
    )

    assert claims == {"sub": "abc", "roles": ["r"]}
    assert isinstance(claims, PartialClaims) is partial


def test_read_claims_ignores_userinfo_of_another_subject_when_groups_are_there() -> None:
    """Userinfo naming another subject is dropped silently and nothing of it is mixed in."""
    idp = AsyncMock()
    idp.userinfo.return_value = {"sub": "other", "email": "evil@example.org", "name": "Other"}

    claims = asyncio.run(
        read_claims(idp, {"userinfo": {"sub": "abc", "roles": ["r"]}}, groups_claim="roles")
    )

    assert claims == {"sub": "abc", "roles": ["r"]}
    assert isinstance(claims, PartialClaims)


def test_read_claims_fails_when_groups_are_missing_and_userinfo_fails() -> None:
    """Without the groups claim a failing userinfo call ends the login instead of guessing."""
    idp = AsyncMock()
    idp.userinfo.side_effect = KeyError("userinfo_endpoint")

    with pytest.raises(KeyError):
        asyncio.run(read_claims(idp, {"userinfo": {"sub": "abc"}}, groups_claim="roles"))


def test_login_without_a_required_group_is_refused(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """Without a group from ``oidc_required_groups`` the login answers 403 and creates no user."""
    settings.oidc_required_groups = ["tutti-zugang"]

    response = finish_login(
        client, idp, {"sub": "abc", "email": "x@a.test", "groups": ["tutti-andere"]}
    )

    assert response.status_code == 403
    assert "keine Anmeldung" in response.text
    assert user_with_subject(db_session, "abc") is None
    assert sent_to_login(client.get("/", follow_redirects=False))


def test_refused_login_asks_the_idp_for_a_new_authentication(
    client: TestClient, idp: Any, settings: Settings
) -> None:
    """After a refused login the next login sends ``prompt=login``, so another account fits."""
    settings.oidc_required_groups = ["tutti-zugang"]
    finish_login(client, idp, {"sub": "abc", "email": "x@a.test"})

    response = client.get("/auth/login", follow_redirects=False)

    assert parse_qs(urlsplit(response.headers["location"]).query)["prompt"] == ["login"]


def test_login_with_a_required_group_creates_the_user(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """A user holding one of the required groups logs in and is created."""
    settings.oidc_required_groups = ["tutti-zugang", "tutti-anderer"]

    response = finish_login(
        client, idp, {"sub": "abc", "email": "x@a.test", "groups": ["tutti-zugang"]}
    )

    assert response.status_code == 303
    assert user_with_subject(db_session, "abc") is not None


def test_login_without_groups_claim_is_refused_when_groups_are_required(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """A missing groups claim counts as no group, so the login is refused."""
    settings.oidc_required_groups = ["tutti-zugang"]
    idp.userinfo = AsyncMock(return_value={"sub": "abc", "email": "x@a.test"})

    response = finish_login_with_raw_claims(client, idp, {"sub": "abc", "email": "x@a.test"})

    assert response.status_code == 403
    assert user_with_subject(db_session, "abc") is None


def test_refused_login_leaves_an_existing_user_unchanged(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """A user who lost the required group is refused and their record is not touched."""
    user = make_user(db_session)
    user.display_name = "Alter Name"
    db_session.commit()
    settings.oidc_required_groups = ["tutti-zugang"]

    response = finish_login(
        client, idp, {"sub": user.oidc_subject, "email": "neu@a.test", "name": "Neuer Name"}
    )

    refreshed = user_with_subject(db_session, user.oidc_subject)
    assert response.status_code == 403
    assert refreshed.display_name == "Alter Name"
    assert refreshed.email == user.email


def test_authorize_redirect_follows_the_configured_scopes(settings: Settings) -> None:
    """The scope of the authorize redirect is the one from ``oidc_scopes``."""
    own_settings = settings.model_copy(update={"oidc_scopes": ["openid", "profile", "email"]})
    own_app = create_app(own_settings)
    own_app.state.oauth.idp.load_server_metadata = AsyncMock(return_value=IDP_METADATA)

    with TestClient(own_app) as own_client:
        response = own_client.get("/auth/login", follow_redirects=False)

    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["scope"] == ["openid profile email"]
    assert "scope=openid+profile+email" in response.headers["location"]


def test_entra_login_stores_the_object_id_as_subject(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """With Entra the web login keys the user on ``oid``, like the API tokens do."""
    settings.oidc_provider = "entra"
    settings.oidc_groups_claim = "roles"

    response = finish_login_with_raw_claims(
        client, idp, {"sub": "pairwise", "oid": "object-id", "email": "x@a.test", "roles": []}
    )

    assert response.status_code == 303
    assert user_with_subject(db_session, "object-id").email == "x@a.test"
    assert db_session.scalar(select(User).where(User.oidc_subject == "pairwise")) is None


def test_entra_login_without_object_id_is_refused(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """Without ``oid`` an Entra login has no stable identity and creates no user."""
    settings.oidc_provider = "entra"
    settings.oidc_groups_claim = "roles"

    response = finish_login_with_raw_claims(client, idp, {"sub": "pairwise", "roles": []})

    assert response.status_code == 403
    assert db_session.scalar(select(User).where(User.oidc_subject == "pairwise")) is None


def test_admin_group_passes_the_required_groups(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """An admin without any of OIDC_REQUIRED_GROUPS can still log in."""
    settings.oidc_required_groups = ["tutti-zugang"]

    response = finish_login(client, idp, {"sub": "admin", "groups": ["tutti-admins"]})

    assert response.status_code == 303
    assert user_with_subject(db_session, "admin").is_admin is True


def test_service_subject_cannot_log_in(settings: Settings, db_session: Session) -> None:
    """A subject with the prefix of MCP service users is refused and creates no user."""
    with pytest.raises(LoginNotAllowedError):
        apply_claims(db_session, {"sub": "mcp:assistent", "name": "Falscher Assistent"}, settings)

    assert db_session.scalar(select(User).where(User.oidc_subject == "mcp:assistent")) is None


def test_retired_settings_are_named_at_the_start(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An operator still setting MEMBERSHIP_SOURCE learns that it has no effect."""
    from tutti.main import warn_about_retired_settings

    monkeypatch.setenv("MEMBERSHIP_SOURCE", "oidc")
    monkeypatch.delenv("OIDC_GROUP_PREFIX", raising=False)

    with caplog.at_level("WARNING"):
        warn_about_retired_settings()

    assert "MEMBERSHIP_SOURCE is set but has no effect" in caplog.text
    assert "OIDC_GROUP_PREFIX" not in caplog.text


def idp_status_error(status_code: int) -> httpx2.HTTPStatusError:
    """Builds the error Authlib raises when the IdP answers with an HTTP status.

    :param status_code: Status of the invented answer.
    :return: Status error carrying a response with that status.
    """
    request = httpx2.Request("GET", "http://idp.test/.well-known/openid-configuration")
    return httpx2.HTTPStatusError(
        "bad status", request=request, response=httpx2.Response(status_code, request=request)
    )


def login_calls(outcome: str) -> float:
    """Reads the counter of web logins with an outcome.

    :param outcome: ``ok``, ``error`` or ``timeout``.
    :return: Current value, zero if never counted.
    """
    value = REGISTRY.get_sample_value(
        "tutti_idp_calls_total", {"source": "web", "purpose": "login", "outcome": outcome}
    )
    return value or 0.0


def test_login_with_unreachable_idp_answers_503_with_retry_after(
    client: TestClient, idp: Any
) -> None:
    """A refused connection gives the unreachable page (503) and tells when to retry."""
    idp.load_server_metadata.side_effect = httpx2.ConnectError("refused")

    response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 503
    assert IDP_UNREACHABLE in response.text
    assert response.headers["Retry-After"]


def test_login_with_idp_timeout_answers_503(client: TestClient, idp: Any) -> None:
    """A timeout of the IdP counts as unreachable, not as a failed login."""
    idp.load_server_metadata.side_effect = httpx2.ReadTimeout("too slow")

    response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 503
    assert IDP_UNREACHABLE in response.text


def test_login_with_idp_server_error_answers_503(client: TestClient, idp: Any) -> None:
    """A 502 from the discovery endpoint means the IdP is down, so the answer is 503."""
    idp.load_server_metadata.side_effect = idp_status_error(502)

    response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 503
    assert IDP_UNREACHABLE in response.text


def test_login_with_unusable_discovery_document_answers_502(client: TestClient, idp: Any) -> None:
    """A discovery answer that is no JSON is a broken setup: 502 with the login error text."""
    idp.load_server_metadata.side_effect = ValueError("no json")

    response = client.get("/auth/login", follow_redirects=False)

    assert response.status_code == 502
    assert LOGIN_FAILED in response.text
    assert IDP_UNREACHABLE not in response.text


def test_callback_with_unreachable_idp_answers_503(client: TestClient, idp: Any) -> None:
    """If the IdP is down while the token is fetched, the callback answers 503, not 500."""
    idp.authorize_access_token = AsyncMock(side_effect=httpx2.ConnectError("refused"))

    response = client.get("/auth/callback", follow_redirects=False)

    assert response.status_code == 503
    assert IDP_UNREACHABLE in response.text
    assert response.headers["Retry-After"]


def test_callback_with_invalid_signature_answers_400(
    client: TestClient, idp: Any, db_session: Session
) -> None:
    """An ID token with a bad signature ends in the login error (400) and creates no user."""
    idp.authorize_access_token = AsyncMock(side_effect=BadSignatureError("bad signature"))

    response = client.get("/auth/callback", follow_redirects=False)

    assert response.status_code == 400
    assert LOGIN_FAILED in response.text
    assert db_session.scalar(select(func.count()).select_from(User)) == 0


def callback_calls(outcome: str) -> float:
    """Reads the counter of web callbacks with an outcome.

    :param outcome: ``ok``, ``error``, ``timeout`` or ``rejected``.
    :return: Current value, zero if never counted.
    """
    value = REGISTRY.get_sample_value(
        "tutti_idp_calls_total", {"source": "web", "purpose": "callback", "outcome": outcome}
    )
    return value or 0.0


def test_callback_with_busy_idp_answers_503(client: TestClient, idp: Any) -> None:
    """A 429 of the IdP while the token is fetched means "try later": 503, not a failed login."""
    idp.authorize_access_token = AsyncMock(side_effect=idp_status_error(429))

    response = client.get("/auth/callback", follow_redirects=False)

    assert response.status_code == 503
    assert IDP_UNREACHABLE in response.text
    assert response.headers["Retry-After"]


def test_callback_refused_by_the_idp_is_400_and_counted_as_rejected(
    client: TestClient, idp: Any
) -> None:
    """A 400 of the token endpoint is the answer's fault: 400 and outcome=rejected, not error."""
    idp.authorize_access_token = AsyncMock(side_effect=idp_status_error(400))
    rejected = callback_calls("rejected")
    errors = callback_calls("error")

    response = client.get("/auth/callback", follow_redirects=False)

    assert response.status_code == 400
    assert LOGIN_FAILED in response.text
    assert callback_calls("rejected") == rejected + 1
    assert callback_calls("error") == errors


def test_existing_session_works_while_the_idp_is_down(
    client: TestClient, idp: Any, settings: Settings, db_session: Session
) -> None:
    """A signed-in user keeps working during an IdP outage, only new logins fail."""
    idp.load_server_metadata.side_effect = httpx2.ConnectError("refused")
    user = make_user(db_session)
    log_in(client, user, settings)

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200


class FakeClient:
    """Stands in for the OAuth client: only the metadata dict matters to the expiry."""

    def __init__(self, metadata: dict[str, Any]) -> None:
        """Keeps the metadata.

        :param metadata: Content of ``server_metadata``.
        """
        self.server_metadata = metadata


def test_old_metadata_is_dropped_but_endpoints_stay() -> None:
    """Past the TTL discovery marker and keys go, other values stay."""
    client = FakeClient(
        {"_loaded_at": 1000.0, "jwks": {"keys": []}, "authorization_endpoint": "http://idp.test/a"}
    )

    expire_old_metadata(client, now=1000.0 + METADATA_TTL_SECONDS + 1)

    assert client.server_metadata == {"authorization_endpoint": "http://idp.test/a"}


def test_young_metadata_is_kept() -> None:
    """Within the TTL nothing is removed."""
    metadata = {"_loaded_at": 1000.0, "jwks": {"keys": []}, "issuer": "http://idp.test"}
    client = FakeClient(dict(metadata))

    expire_old_metadata(client, now=1000.0 + METADATA_TTL_SECONDS - 1)

    assert client.server_metadata == metadata


def test_oauth_client_has_a_timeout(settings: Settings) -> None:
    """Calls to the IdP carry the login timeout, so a slow IdP cannot hang the login."""
    oauth = build_oauth(settings)

    assert oauth.idp.client_kwargs["timeout"] == LOGIN_TIMEOUT_SECONDS


def test_unreachable_idp_is_counted_as_login_error(client: TestClient, idp: Any) -> None:
    """A failed login call raises tutti_idp_calls_total{purpose=login,outcome=error} by one."""
    idp.load_server_metadata.side_effect = httpx2.ConnectError("refused")
    before = login_calls("error")

    client.get("/auth/login", follow_redirects=False)

    assert login_calls("error") == before + 1
