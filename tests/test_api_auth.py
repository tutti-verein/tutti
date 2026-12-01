# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the Bearer token login of the API: token checks, admin flag and admission."""

import logging
import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc.jwk import RSAKey
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, anonymous, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.helpers import log_in
from tutti.config import Settings
from tutti.db import get_db
from tutti.main import create_app
from tutti.models import Membership, Role, User


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP that signs tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def test_valid_token_is_accepted_and_creates_the_user(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    response = client.get("/api/v1/ping", headers=bearer(idp.token()))

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "sub": "sub-api-user"}
    user = db_session.scalar(select(User).where(User.oidc_subject == "sub-api-user"))
    assert user is not None and user.email == "api@example.org"


def test_missing_header_is_401_with_challenge(client: TestClient, idp: FakeIdp) -> None:
    response = client.get("/api/v1/ping")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "detail" in response.json()


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer ", "token abc"])
def test_other_authorization_headers_are_401(client: TestClient, idp: FakeIdp, header: str) -> None:
    assert client.get("/api/v1/ping", headers={"Authorization": header}).status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": 1},
        {"aud": "another-api"},
        {"iss": "http://evil.test"},
        {"exp": None},
        {"sub": None},
    ],
    ids=["expired", "wrong-audience", "wrong-issuer", "no-expiry", "no-subject"],
)
def test_bad_claims_are_401(client: TestClient, idp: FakeIdp, overrides: dict) -> None:
    response = client.get("/api/v1/ping", headers=bearer(idp.token(**overrides)))

    assert response.status_code == 401


def test_forged_signature_is_401(client: TestClient, idp: FakeIdp) -> None:
    attacker = RSAKey.generate_key(2048, parameters={"kid": "key-1"})

    response = client.get("/api/v1/ping", headers=bearer(idp.token(key=attacker)))

    assert response.status_code == 401


def test_tampered_payload_is_401(client: TestClient, idp: FakeIdp) -> None:
    header, payload, signature = idp.token().split(".")
    tampered = ".".join(
        [header, payload[:-2] + ("AA" if payload[-2:] != "AA" else "BB"), signature]
    )

    assert client.get("/api/v1/ping", headers=bearer(tampered)).status_code == 401


def test_garbage_token_is_401(client: TestClient, idp: FakeIdp) -> None:
    assert client.get("/api/v1/ping", headers=bearer("not.a.jwt")).status_code == 401


def test_session_cookie_does_not_open_the_api(
    client: TestClient, idp: FakeIdp, db_session: Session, settings: Settings
) -> None:
    from tests.factories import make_user

    log_in(client, make_user(db_session), settings)

    assert client.get("/api/v1/ping").status_code == 401


def test_api_is_off_without_audience(client: TestClient, idp: FakeIdp, app: FastAPI) -> None:
    app.state.settings = app.state.settings.model_copy(update={"oidc_api_audience": ""})

    assert client.get("/api/v1/ping", headers=bearer(idp.token())).status_code == 404


def test_changing_calls_need_no_csrf_token(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    anonymous(client)

    # No route below /api/v1 accepts POST yet, so 405 shows that CSRF did not answer 403 first
    response = client.post("/api/v1/ping", headers=bearer(idp.token()))

    assert response.status_code == 405


def test_groups_claim_gives_no_membership(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    token = idp.token(groups=["tutti-beispielstadt-editor", "tutti-beispielstadt"])

    response = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token))

    assert response.status_code == 404
    assert db_session.scalar(select(Membership).where(Membership.group_id == group.id)) is None


def test_membership_set_in_the_app_gives_its_role(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.EDITOR)

    response = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(idp.token()))

    assert response.json() == {"slug": "beispielstadt", "role": "editor"}


def test_foreign_group_is_404(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    make_group(db_session, "fremd")

    response = client.get("/api/v1/g/fremd/ping", headers=bearer(idp.token(groups=["tutti-x"])))

    assert response.status_code == 404
    assert client.get("/api/v1/g/gibtsnicht/ping", headers=bearer(idp.token())).status_code == 404


def test_app_admin_reaches_a_group_without_membership(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "fremd")
    token = idp.token(groups=["tutti-admins"])

    assert client.get("/api/v1/g/fremd/ping", headers=bearer(token)).status_code == 200


def test_user_without_admin_group_is_no_member_of_a_foreign_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "fremd")
    token = idp.token(groups=[])

    assert client.get("/api/v1/g/fremd/ping", headers=bearer(token)).status_code == 404


def test_missing_groups_claim_counts_as_no_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "beispielstadt")
    # Without a userinfo answer there is nowhere else to learn the groups
    token = idp.token(groups=None)

    assert client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token)).status_code == 404


def test_groups_come_from_userinfo_when_the_token_has_none(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "beispielstadt")
    token = idp.token(groups=None)
    idp.userinfo[token] = {"sub": "sub-api-user", "groups": ["tutti-admins"]}

    first = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token))
    second = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token))

    # The admin group from userinfo opens the group, as it would from the token
    assert first.json()["role"] == second.json()["role"] == "editor"
    assert idp.requests.count("/userinfo") == 1  # cached for the second call


def test_userinfo_of_another_subject_is_ignored(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "beispielstadt")
    token = idp.token(groups=None)
    idp.userinfo[token] = {"sub": "someone-else", "groups": ["tutti-admins"]}

    assert client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token)).status_code == 404


def test_rotated_signing_key_is_fetched_again(
    client: TestClient, idp: FakeIdp, app: FastAPI, settings: Settings
) -> None:
    assert client.get("/api/v1/ping", headers=bearer(idp.token())).status_code == 200
    verifier = app.state.token_verifier
    idp.key = RSAKey.generate_key(2048, parameters={"kid": "key-2"})
    verifier._keys_fetched_at -= 120  # the retry pause for unknown keys has passed

    assert client.get("/api/v1/ping", headers=bearer(idp.token())).status_code == 200


def test_unknown_key_does_not_hammer_the_idp(client: TestClient, idp: FakeIdp) -> None:
    client.get("/api/v1/ping", headers=bearer(idp.token()))
    attacker = RSAKey.generate_key(2048, parameters={"kid": "other"})

    for _ in range(3):
        client.get("/api/v1/ping", headers=bearer(idp.token(key=attacker)))

    assert idp.requests.count("/jwks") == 1


ENTRA_TENANT = "11111111-2222-3333-4444-555555555555"
ENTRA_ISSUER = f"https://login.microsoftonline.com/{ENTRA_TENANT}/v2.0"
# Object id of the user, the same in every token of the tenant
ENTRA_OID = "99999999-8888-7777-6666-555555555555"


def _client_with(
    settings: Settings, db_session: Session, idp: FakeIdp, **changes: object
) -> Iterator[TestClient]:
    """Yields a client of a fresh app whose settings are validated again.

    :param settings: Base settings of the tests.
    :param db_session: Session every request uses.
    :param idp: Fake IdP that answers the verifier.
    :param changes: Settings that replace the base values.
    :return: Iterator yielding the test client.
    """
    new_settings = Settings(_env_file=None, **{**settings.model_dump(), **changes})
    application = create_app(new_settings)
    application.dependency_overrides[get_db] = lambda: db_session
    use_fake_idp(application, new_settings, idp)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture
def entra_idp() -> FakeIdp:
    """Provides a fake IdP with an Entra v2.0 issuer.

    :return: The fake IdP.
    """
    return FakeIdp(ENTRA_ISSUER)


@pytest.fixture
def entra_client(
    settings: Settings, db_session: Session, entra_idp: FakeIdp
) -> Iterator[TestClient]:
    """Provides a client of an app configured for Entra (roles claim, no userinfo).

    :param settings: Base settings of the tests.
    :param db_session: Session every request uses.
    :param entra_idp: Fake IdP with the Entra issuer.
    :return: Iterator yielding the test client.
    """
    yield from _client_with(
        settings,
        db_session,
        entra_idp,
        oidc_provider="entra",
        oidc_issuer=ENTRA_ISSUER,
        oidc_groups_claim="",
        oidc_scopes=[],
        oidc_api_scopes=["openid", "api://abc/access_as_user"],
    )


def test_roles_claim_gives_admin_and_groups_are_ignored(
    settings: Settings, db_session: Session
) -> None:
    """With OIDC_GROUPS_CLAIM=roles the roles of the token count and the groups claim does not."""
    idp = FakeIdp()
    make_group(db_session, "beispielstadt")
    from_roles = idp.token(roles=["tutti-admins"], groups=[])
    from_groups = idp.token(sub="other", roles=[], groups=["tutti-admins"])

    for client in _client_with(
        settings, db_session, idp, oidc_provider="generic", oidc_groups_claim="roles"
    ):
        admin = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(from_roles))
        ignored = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(from_groups))

    assert admin.status_code == 200
    assert ignored.status_code == 404


@pytest.mark.parametrize(
    ("provider", "issuer", "claim"),
    [
        ("pocketid", "https://id.example.test", "groups"),
        ("authentik", "https://auth.example.test/application/o/tutti/", "groups"),
        ("authelia", "https://auth.example.test", "groups"),
        ("entra", ENTRA_ISSUER, "roles"),
    ],
)
def test_every_provider_sets_only_the_admin_flag(
    settings: Settings, db_session: Session, provider: str, issuer: str, claim: str
) -> None:
    """The admin group in the provider's claim opens every group, group names grant nothing.

    :param provider: Value of OIDC_PROVIDER.
    :param issuer: Issuer of the provider in its required form.
    :param claim: Claim of the preset that carries groups or app roles.
    """
    idp = FakeIdp(issuer)
    make_group(db_session, "beispielstadt")
    extra = {"oid": ENTRA_OID} if provider == "entra" else {}
    admin = idp.token(sub="admin", **extra, **{claim: ["tutti-admins"]})
    member = idp.token(
        sub="member",
        **({"oid": str(uuid.uuid4())} if extra else {}),
        **{claim: ["tutti-beispielstadt"]},
    )

    # Entra needs the scope of the exposed API for the native app, see the entra_client fixture
    entra = {"oidc_api_scopes": ["openid", "api://abc/access_as_user"]} if extra else {}
    for client in _client_with(
        settings,
        db_session,
        idp,
        oidc_provider=provider,
        oidc_issuer=issuer,
        oidc_groups_claim="",
        oidc_scopes=[],
        **entra,
    ):
        as_admin = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(admin))
        as_member = client.get("/api/v1/g/beispielstadt/ping", headers=bearer(member))
        me = client.get("/api/v1/me", headers=bearer(admin)).json()

    assert as_admin.json() == {"slug": "beispielstadt", "role": "editor"}
    assert me["is_admin"] is True
    assert as_member.status_code == 404
    assert db_session.scalar(select(Membership)) is None


def test_entra_token_without_claims_does_not_ask_userinfo(
    entra_client: TestClient, entra_idp: FakeIdp, db_session: Session
) -> None:
    """Entra tokens are never completed from userinfo; the user simply has no groups."""
    make_group(db_session, "beispielstadt")
    token = entra_idp.token(oid=ENTRA_OID, roles=None, groups=None, email=None)
    entra_idp.userinfo[token] = {"sub": "sub-api-user", "roles": ["tutti-admins"]}

    response = entra_client.get("/api/v1/ping", headers=bearer(token))
    group = entra_client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token))

    assert response.status_code == 200
    assert group.status_code == 404
    assert "/userinfo" not in entra_idp.requests


def test_entra_app_role_of_the_token_gives_admin(
    entra_client: TestClient, entra_idp: FakeIdp, db_session: Session
) -> None:
    """On Entra the admin comes from an app role in the roles claim of the token."""
    make_group(db_session, "beispielstadt")
    token = entra_idp.token(oid=ENTRA_OID, roles=["tutti-admins"])

    response = entra_client.get("/api/v1/g/beispielstadt/ping", headers=bearer(token))

    assert response.json() == {"slug": "beispielstadt", "role": "editor"}


def test_entra_identifies_the_user_by_object_id(
    entra_client: TestClient, entra_idp: FakeIdp, db_session: Session
) -> None:
    """Entra's sub differs per application, so two tokens with the same oid are one user."""
    first = entra_idp.token(oid=ENTRA_OID, sub="pairwise-for-the-app")
    second = entra_idp.token(oid=ENTRA_OID, sub="pairwise-for-another-app")

    assert entra_client.get("/api/v1/ping", headers=bearer(first)).json()["sub"] == ENTRA_OID
    assert entra_client.get("/api/v1/ping", headers=bearer(second)).json()["sub"] == ENTRA_OID
    assert db_session.scalar(select(func.count()).select_from(User)) == 1


def test_entra_token_without_object_id_is_401(
    entra_client: TestClient, entra_idp: FakeIdp, db_session: Session
) -> None:
    """Without oid there is no stable identity; the token is refused and no user is created."""
    response = entra_client.get("/api/v1/ping", headers=bearer(entra_idp.token()))

    assert response.status_code == 401
    assert db_session.scalar(select(func.count()).select_from(User)) == 0


def test_entra_v1_token_is_401_and_logged_with_the_fix(
    entra_client: TestClient, entra_idp: FakeIdp, caplog: pytest.LogCaptureFixture
) -> None:
    """A version 1 access token (sts.windows.net issuer) is refused and the log names the fix."""
    token = entra_idp.token(iss=f"https://sts.windows.net/{ENTRA_TENANT}/")

    with caplog.at_level(logging.INFO):
        response = entra_client.get("/api/v1/ping", headers=bearer(token))

    assert response.status_code == 401
    assert "requestedAccessTokenVersion" in caplog.text


def test_required_group_missing_is_401_and_creates_no_user(
    settings: Settings, db_session: Session
) -> None:
    """Without one of OIDC_REQUIRED_GROUPS the token is refused and no user is stored."""
    idp = FakeIdp()
    token = idp.token(groups=["tutti-beispielstadt"])

    for client in _client_with(settings, db_session, idp, oidc_required_groups=["tutti-zugang"]):
        response = client.get("/api/v1/ping", headers=bearer(token))

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert db_session.scalar(select(User).where(User.oidc_subject == "sub-api-user")) is None


def test_required_group_present_is_accepted(settings: Settings, db_session: Session) -> None:
    """A token with one of OIDC_REQUIRED_GROUPS is accepted and the user is stored."""
    idp = FakeIdp()
    token = idp.token(groups=["tutti-zugang"])

    for client in _client_with(settings, db_session, idp, oidc_required_groups=["tutti-zugang"]):
        response = client.get("/api/v1/ping", headers=bearer(token))

    assert response.status_code == 200
    assert db_session.scalar(select(User).where(User.oidc_subject == "sub-api-user")) is not None


def test_admin_group_counts_as_required_group(settings: Settings, db_session: Session) -> None:
    """OIDC_ADMIN_GROUPS always pass OIDC_REQUIRED_GROUPS, so no admin is locked out."""
    idp = FakeIdp()
    token = idp.token(groups=["tutti-admins"])

    for client in _client_with(settings, db_session, idp, oidc_required_groups=["tutti-zugang"]):
        response = client.get("/api/v1/ping", headers=bearer(token))

    assert response.status_code == 200


AUTHENTIK_WEB_ISSUER = "https://auth.example.org/application/o/tutti/"
AUTHENTIK_APP_ISSUER = "https://auth.example.org/application/o/tutti-app/"


def test_api_accepts_tokens_of_the_separate_api_issuer(
    settings: Settings, db_session: Session
) -> None:
    """With OIDC_API_ISSUER the API checks tokens of the native app's own Authentik application."""
    idp = FakeIdp(AUTHENTIK_APP_ISSUER)

    for client in _client_with(
        settings,
        db_session,
        idp,
        oidc_provider="authentik",
        oidc_issuer=AUTHENTIK_WEB_ISSUER,
        oidc_api_issuer=AUTHENTIK_APP_ISSUER,
    ):
        accepted = client.get("/api/v1/ping", headers=bearer(idp.token()))
        foreign = client.get("/api/v1/ping", headers=bearer(idp.token(iss=AUTHENTIK_WEB_ISSUER)))
        described = client.get("/api/v1/server").json()

    assert accepted.status_code == 200
    assert foreign.status_code == 401
    assert described["issuer"] == AUTHENTIK_APP_ISSUER
    assert described["discovery_url"] == (
        "https://auth.example.org/application/o/tutti-app/.well-known/openid-configuration"
    )
