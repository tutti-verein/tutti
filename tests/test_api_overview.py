# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for GET /api/v1/g/{slug}/overview, the overview tiles for the native apps (#668)."""

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_inventory_item
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import GroupRole, Role, RolePermission
from tutti.modules import ModuleSpec, OverviewTile
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.service import ITEM_LOAN_KIND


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


def keys(body: list[dict]) -> dict[str, list[str]]:
    """Maps the area keys of an answer to the keys of their tiles.

    :param body: JSON list of areas.
    :return: Tile keys per area key, in answer order.
    """
    return {area["key"]: [tile["key"] for tile in area["tiles"]] for area in body}


def test_overview_needs_a_token(client: TestClient, idp: FakeIdp) -> None:
    assert client.get("/api/v1/g/beispielstadt/overview").status_code == 401


def test_foreign_group_answers_404(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    make_group(db_session, "fremd")

    response = client.get("/api/v1/g/fremd/overview", headers=bearer(idp.token()))

    assert response.status_code == 404


def test_member_gets_areas_with_stable_keys_and_relative_paths(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)

    response = client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token()))

    assert response.status_code == 200
    body = response.json()
    music = body[0]
    assert (music["key"], music["title"], music["icon"]) == (
        "music",
        "Noten und Musik",
        "file-music",
    )
    scores = music["tiles"][0]
    assert scores == {
        "key": "scores",
        "title": "Noten",
        "description": "Notensätze suchen, ansehen und herunterladen.",
        "icon": "file-music",
        "path": "/music",
        "hidden": False,
    }
    assert [area["order"] for area in body] == sorted(area["order"] for area in body)


def test_member_without_own_things_has_no_mine_area(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)

    body = client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token())).json()

    # Personal tiles (issued equipment, own tasks) appear only when there is something
    assert "mine" not in keys(body)
    assert keys(body)["music"] == [
        "scores",
        "setlists",
        "repertoire",
        "folder",
        "incomplete-scores",
    ]


def test_switched_off_module_has_no_tiles(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["inventar"]
    db_session.commit()
    api_member(db_session, group, Role.EDITOR)

    body = client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token())).json()

    assert "music" not in keys(body)
    assert keys(body)["inventory"] == ["inventory"]


def test_titles_follow_the_language_of_the_request(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)

    response = client.get(
        "/api/v1/g/beispielstadt/overview",
        headers={**bearer(idp.token()), "Accept-Language": "en"},
    )

    music = response.json()[0]
    assert music["title"] == "Music and scores"
    assert music["tiles"][0]["title"] == "Sheet music"
    assert music["tiles"][0]["description"] == "Find, view and download score sets."
    assert response.headers["Content-Language"] == "en"


def test_issued_equipment_shows_under_mine_after_the_module_areas(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    membership = api_member(db_session, group, Role.MEMBER)
    # "Meine Ausrüstung" needs the permission for own equipment, a plain member lacks it
    role = GroupRole(group_id=group.id, name="Ausrüstung")
    role.permissions = [RolePermission(permission=OWN)]
    membership.roles = [*membership.roles, role]
    db_session.commit()
    item = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        recipient="Api User",
        membership_id=membership.id,
        issued_on=today() - timedelta(days=30),
    )
    db_session.commit()

    body = client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token())).json()

    assert keys(body)["mine"] == ["my-equipment"]
    assert list(keys(body))[-1] == "mine"
    assert "music" in keys(body)


def test_tile_without_description_has_an_empty_one_in_english(
    client: TestClient, idp: FakeIdp, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        tiles=(OverviewTile("Ohne Text", "/x", key="no-text"),),
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["test"]
    db_session.commit()
    api_member(db_session, group, Role.MEMBER)

    response = client.get(
        "/api/v1/g/beispielstadt/overview",
        headers={**bearer(idp.token()), "Accept-Language": "en"},
    )

    assert response.json()[0]["tiles"][0]["description"] == ""


PREFS = "/api/v1/g/beispielstadt/overview/preferences"


def test_get_marks_hidden_tiles_and_follows_the_personal_order(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())

    response = client.put(
        PREFS,
        headers=headers,
        json={"areas": [], "tiles": {"music": ["setlists", "scores"]}, "hidden": ["folder"]},
    )

    assert response.status_code == 200
    music = next(area for area in response.json() if area["key"] == "music")
    assert [tile["key"] for tile in music["tiles"]] == [
        "setlists",
        "repertoire",
        "folder",
        "incomplete-scores",
        "scores",
    ]  # tiles missing from the saved list sit behind their default predecessor
    assert {tile["key"]: tile["hidden"] for tile in music["tiles"]}["folder"] is True
    assert music["tiles"][0]["hidden"] is False
    # The next GET with the hidden tiles shows the same, in the order of the answer
    url = "/api/v1/g/beispielstadt/overview"
    again = client.get(url, headers=headers, params={"include_hidden": "true"}).json()
    assert again == response.json()
    assert [area["order"] for area in again] == list(range(len(again)))
    # Without the parameter the hidden tile is gone and nothing is marked
    plain = client.get(url, headers=headers).json()
    plain_music = next(area for area in plain if area["key"] == "music")
    assert [tile["key"] for tile in plain_music["tiles"]] == [
        "setlists",
        "repertoire",
        "incomplete-scores",
        "scores",
    ]
    assert not any(tile["hidden"] for area in plain for tile in area["tiles"])


def test_get_drops_an_area_whose_tiles_are_all_hidden_unless_asked_for(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())
    url = "/api/v1/g/beispielstadt/overview"
    music = keys(client.get(url, headers=headers).json())["music"]

    client.put(PREFS, headers=headers, json={"hidden": music})

    assert "music" not in keys(client.get(url, headers=headers).json())
    full = client.get(url, headers=headers, params={"include_hidden": "true"}).json()
    assert keys(full)["music"] == music


def test_put_moves_an_area_to_the_front(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())
    default = keys(client.get("/api/v1/g/beispielstadt/overview", headers=headers).json())
    last = list(default)[-1]

    body = client.put(PREFS, headers=headers, json={"areas": [last]}).json()

    assert list(keys(body))[0] == last
    assert sorted(keys(body)) == sorted(default)


def test_delete_restores_the_default(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())
    default = client.get("/api/v1/g/beispielstadt/overview", headers=headers).json()
    client.put(PREFS, headers=headers, json={"hidden": ["scores"], "areas": ["music"]})

    response = client.delete(PREFS, headers=headers)

    assert response.status_code == 200
    assert response.json() == default
    assert not any(tile["hidden"] for area in default for tile in area["tiles"])
    # A second reset without a stored layout is fine
    assert client.delete(PREFS, headers=headers).status_code == 200


def test_layout_is_separate_for_every_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    api_member(db_session, make_group(db_session, "musterhausen"), Role.MEMBER)
    headers = bearer(idp.token())

    client.put(PREFS, headers=headers, json={"hidden": ["scores"]})

    other = client.get(
        "/api/v1/g/musterhausen/overview", headers=headers, params={"include_hidden": "true"}
    ).json()
    assert not any(tile["hidden"] for area in other for tile in area["tiles"])


@pytest.mark.parametrize(
    "body",
    [
        {"areas": ["Not A Key"]},
        {"hidden": ["x" * 41]},
        {"tiles": {"music": ["ok", "BAD"]}},
        {"areas": [f"a{i}" for i in range(51)]},
        {"areas": "music"},
    ],
)
def test_malformed_layout_is_422_and_stores_nothing(
    client: TestClient, idp: FakeIdp, db_session: Session, body: dict
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())

    response = client.put(PREFS, headers=headers, json=body)

    assert response.status_code == 422
    after = client.get(
        "/api/v1/g/beispielstadt/overview", headers=headers, params={"include_hidden": "true"}
    ).json()
    assert not any(tile["hidden"] for area in after for tile in area["tiles"])


def test_preferences_need_a_token_and_a_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    make_group(db_session, "fremd")

    assert client.put(PREFS, json={}).status_code == 401
    assert client.delete(PREFS).status_code == 401
    foreign = "/api/v1/g/fremd/overview/preferences"
    assert client.put(foreign, headers=bearer(idp.token()), json={}).status_code == 404
    assert client.delete(foreign, headers=bearer(idp.token())).status_code == 404
