# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module order of a group in the API (#738): read via /me, PUT and DELETE."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tutti.config import Settings
from tutti.models import Role

URL = "/api/v1/g/beispielstadt/modules/order"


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


def me_modules(client: TestClient, idp: FakeIdp) -> list[str]:
    """Reads the module keys of the group from ``/me``.

    :param client: Test client.
    :param idp: Fake IdP that signs the token.
    :return: Module keys in the order the app gets them.
    """
    groups = client.get("/api/v1/me", headers=bearer(idp.token())).json()["groups"]
    return [m["key"] for m in groups[0]["modules"]]


def setup_group(db: Session, role: Role = Role.EDITOR) -> None:
    """Creates the group with three modules and the token user as member.

    :param db: Database session.
    :param role: Level of the member.
    """
    group = make_group(db, "beispielstadt")
    group.enabled_modules = ["noten", "inventar", "organisation"]
    db.commit()
    api_member(db, group, role)


def test_set_changes_the_order_in_me_and_the_answer(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    setup_group(db_session)
    before = me_modules(client, idp)
    wanted = list(reversed(before))

    response = client.put(URL, headers=bearer(idp.token()), json={"modules": wanted})

    assert response.status_code == 200
    assert [m["key"] for m in response.json()["modules"]] == wanted
    assert me_modules(client, idp) == wanted


def test_delete_resets_to_the_default(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    setup_group(db_session)
    default = me_modules(client, idp)
    client.put(URL, headers=bearer(idp.token()), json={"modules": list(reversed(default))})

    response = client.delete(URL, headers=bearer(idp.token()))

    assert response.status_code == 200
    assert [m["key"] for m in response.json()["modules"]] == default
    assert me_modules(client, idp) == default


@pytest.mark.parametrize(
    "modules", [["noten", "gibt-es-nicht"], ["noten", "noten"], ["noten"] * 100]
)
def test_invalid_order_is_422_and_changes_nothing(
    client: TestClient, idp: FakeIdp, db_session: Session, modules: list[str]
) -> None:
    setup_group(db_session)
    before = me_modules(client, idp)

    response = client.put(URL, headers=bearer(idp.token()), json={"modules": modules})

    assert response.status_code == 422
    assert response.json()["detail"]["message"]
    assert me_modules(client, idp) == before


def test_member_without_the_right_is_403(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    setup_group(db_session, Role.MEMBER)

    for call in (client.put, client.delete):
        kwargs = {"json": {"modules": ["noten"]}} if call is client.put else {}
        assert call(URL, headers=bearer(idp.token()), **kwargs).status_code == 403


def test_foreign_group_is_404(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    make_group(db_session, "fremd")
    setup_group(db_session)

    url = "/api/v1/g/fremd/modules/order"

    assert client.put(url, headers=bearer(idp.token()), json={"modules": []}).status_code == 404
    assert client.delete(url, headers=bearer(idp.token())).status_code == 404
