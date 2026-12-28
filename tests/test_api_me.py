# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for /api/v1/me: profile, groups with roles, modules, accent and the profile picture."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti.avatars import store_picture
from tutti.config import Settings
from tutti.models import Instrument, Role
from tutti.modules import all_permissions

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def test_me_needs_a_token(client: TestClient, idp: FakeIdp) -> None:
    assert client.get("/api/v1/me").status_code == 401


def test_me_lists_profile_groups_roles_and_modules(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    first = make_group(db_session, "beispielstadt", "Beispielstadt")
    api_member(db_session, first, Role.EDITOR)
    second = make_group(db_session, "musterhausen", "Musterhausen")
    api_member(db_session, second)
    token = idp.token(groups=["tutti-admins"])

    body = client.get("/api/v1/me", headers=bearer(token)).json()

    assert body["display_name"] == "Api User"
    assert body["email"] == "api@example.org"
    assert body["is_admin"] is True
    assert body["accent"] == "petrol"
    assert body["avatar_path"] is None
    assert body["score_columns"] is None
    assert [(g["slug"], g["role"]) for g in body["groups"]] == [
        ("beispielstadt", "editor"),
        ("musterhausen", "member"),
    ]
    assert body["groups"][0]["modules"] == [{"key": "noten", "label": "Noten"}]
    assert {g["slug"]: g["id"] for g in body["groups"]} == {
        group.slug: str(group.id) for group in (first, second)
    }


def test_switched_off_module_is_not_listed(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = []
    db_session.commit()

    api_member(db_session, group)

    body = client.get("/api/v1/me", headers=bearer(idp.token()))

    assert body.json()["groups"][0]["modules"] == []


def test_foreign_group_is_invisible(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    make_group(db_session, "fremd")

    body = client.get("/api/v1/me", headers=bearer(idp.token())).json()

    assert body["groups"] == []


def test_app_admin_sees_every_group_with_every_permission(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "fremd", "Fremd")

    body = client.get("/api/v1/me", headers=bearer(idp.token(groups=["tutti-admins"]))).json()

    assert [(g["slug"], g["role"]) for g in body["groups"]] == [("fremd", "editor")]
    assert set(body["groups"][0]["permissions"]) == {p.key for p in all_permissions()}


def test_membership_set_in_the_app_stays_visible(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.EDITOR)

    token = idp.token(sub=user.oidc_subject, email=user.email)
    body = client.get("/api/v1/me", headers=bearer(token)).json()

    assert [(g["slug"], g["role"]) for g in body["groups"]] == [("beispielstadt", "editor")]


def test_own_accent_and_columns_are_reported(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    user = make_user(db_session, "Max")
    user.accent = "blue"
    user.score_columns = ["composer", "genre"]
    db_session.commit()

    body = client.get("/api/v1/me", headers=bearer(idp.token(sub=user.oidc_subject))).json()

    assert body["accent"] == "blue"
    assert body["score_columns"] == ["composer", "genre"]


def test_unknown_stored_accent_falls_back_to_petrol(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    user = make_user(db_session, "Max")
    user.accent = "chartreuse"
    db_session.commit()

    body = client.get("/api/v1/me", headers=bearer(idp.token(sub=user.oidc_subject))).json()

    assert body["accent"] == "petrol"


def test_avatar_is_served_through_the_token(
    client: TestClient, idp: FakeIdp, db_session: Session, settings: Settings
) -> None:
    user = make_user(db_session, "Max")
    store_picture(settings, user, PNG, "png", "idp")
    db_session.commit()
    headers = bearer(idp.token(sub=user.oidc_subject))

    me = client.get("/api/v1/me", headers=headers).json()
    picture = client.get(me["avatar_path"], headers=headers)

    assert me["avatar_path"].startswith("/api/v1/me/avatar?v=")
    assert picture.status_code == 200
    assert picture.headers["content-type"] == "image/png"
    assert picture.content == PNG
    assert client.get("/api/v1/me/avatar").status_code == 401


def test_avatar_without_picture_is_404(client: TestClient, idp: FakeIdp) -> None:
    assert client.get("/api/v1/me/avatar", headers=bearer(idp.token())).status_code == 404


def test_own_instrument_added_twice_answers_200_as_documented(
    client: TestClient, app: FastAPI, idp: FakeIdp, db_session: Session
) -> None:
    """The entry the member has already comes with 200, and the schema names that answer (#1338)."""
    api_member(db_session, make_group(db_session, "beispielstadt"))
    instrument = db_session.scalars(select(Instrument).where(Instrument.name == "Tenorhorn")).one()
    headers = bearer(idp.token())
    path = "/api/v1/g/beispielstadt/profile/instruments"
    body = {"instrument_id": str(instrument.id), "part": "1"}

    first = client.post(path, headers=headers, json=body)
    again = client.post(path, headers=headers, json=body)

    assert (first.status_code, again.status_code) == (201, 200), again.text
    assert again.json() == first.json()
    operation = app.openapi()["paths"]["/api/v1/g/{slug}/profile/instruments"]["post"]
    schemas = [operation["responses"][code]["content"] for code in ("200", "201")]
    assert schemas[0] == schemas[1]


def test_me_names_the_own_membership_of_each_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """The app finds the own entry in lists by it; an admin outside a group has none (#1347)."""
    group = make_group(db_session, "beispielstadt")
    make_group(db_session, "fremd")
    own = api_member(db_session, group)
    other = add_member(db_session, group, make_user(db_session, "Max"))
    db_session.commit()

    def memberships(**claims: list[str]) -> dict[str, str | None]:
        body = client.get("/api/v1/me", headers=bearer(idp.token(**claims))).json()
        return {each["slug"]: each["membership_id"] for each in body["groups"]}

    assert own.id != other.id
    assert memberships() == {"beispielstadt": str(own.id)}
    assert memberships(groups=["tutti-admins"]) == {"beispielstadt": str(own.id), "fremd": None}
