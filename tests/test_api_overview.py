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
from tutti.modules.ausschuss.access import SATZUNG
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
    music = next(area for area in body if area["key"] == "music")
    assert (music["key"], music["title"], music["icon"]) == (
        "music",
        "Noten",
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
    assert [area["position"] for area in body] == sorted(area["position"] for area in body)


def test_member_without_own_things_has_no_mine_area(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)

    body = client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token())).json()

    # Personal tiles with figures (issued equipment, own tasks) appear only when there is something;
    # the plain tile of each entry of "Für mich" is always there (#735)
    assert keys(body)["mine"] == ["folder", "my-part-requests"]
    assert keys(body)["music"] == [
        "scores",
        "score-sets",
        "setlists",
        "repertoire",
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
    assert keys(body)["mine"] == ["inventory-mine"]
    assert keys(body)["inventory"] == [
        "inventory",
        "inventory-stock",
        "inventory-scan",
        "inventory-maintenance",
        "inventory-counts",
    ]


def test_titles_follow_the_language_of_the_request(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)

    response = client.get(
        "/api/v1/g/beispielstadt/overview",
        headers={**bearer(idp.token()), "Accept-Language": "en"},
    )

    music = next(area for area in response.json() if area["key"] == "music")
    assert music["title"] == "Sheet music"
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

    # The tile with the count replaces the plain "Meine Ausrüstung" tile, no duplicate (#735)
    assert keys(body)["mine"] == ["folder", "my-part-requests", "inventory-mine"]
    assert list(keys(body))[0] == "mine"
    assert "music" in keys(body)


def test_hidden_equipment_tile_stays_hidden_with_and_without_count(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """The counted tile has the key of the menu entry, so a hidden setting survives the count."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    membership = api_member(db_session, group, Role.MEMBER)
    role = GroupRole(group_id=group.id, name="Ausrüstung")
    role.permissions = [RolePermission(permission=OWN)]
    membership.roles = [*membership.roles, role]
    # A layout saved before the keys were shared names the tile as "my-equipment"
    membership.overview_prefs = {"hidden": ["my-equipment"]}
    db_session.commit()

    def mine() -> list[str]:
        return keys(
            client.get("/api/v1/g/beispielstadt/overview", headers=bearer(idp.token())).json()
        ).get("mine", [])

    assert mine() == ["folder", "my-part-requests"]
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
    assert mine() == ["folder", "my-part-requests"]


def test_tile_without_description_has_none_in_english(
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

    assert response.json()[0]["tiles"][0]["description"] is None


PREFS = "/api/v1/g/beispielstadt/overview/preferences"


def test_get_marks_hidden_tiles_and_follows_the_personal_order(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())

    response = client.put(
        PREFS,
        headers=headers,
        json={"tiles": {"music": ["setlists", "scores"]}, "hidden": ["folder"]},
    )

    assert response.status_code == 200
    music = next(area for area in response.json() if area["key"] == "music")
    assert [tile["key"] for tile in music["tiles"]] == [
        "setlists",
        "repertoire",
        "incomplete-scores",
        "scores",
        "score-sets",
    ]  # tiles missing from the saved list sit behind their default predecessor
    mine = next(area for area in response.json() if area["key"] == "mine")
    assert {tile["key"]: tile["hidden"] for tile in mine["tiles"]}["folder"] is True
    assert music["tiles"][0]["hidden"] is False
    # The next GET with the hidden tiles shows the same, in the order of the answer
    url = "/api/v1/g/beispielstadt/overview"
    again = client.get(url, headers=headers, params={"include_hidden": "true"}).json()
    assert again == response.json()
    assert [area["position"] for area in again] == list(range(len(again)))
    # Without the parameter the hidden tile is gone and nothing is marked
    plain = client.get(url, headers=headers).json()
    plain_music = next(area for area in plain if area["key"] == "music")
    assert [tile["key"] for tile in plain_music["tiles"]] == [
        "setlists",
        "repertoire",
        "incomplete-scores",
        "scores",
        "score-sets",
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


def test_bylaws_holder_gets_the_statute_tile_and_can_hide_it(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    if "ausschuss" not in group.enabled_modules:
        group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    membership = api_member(db_session, group, Role.MEMBER)
    role = GroupRole(group_id=group.id, name="Satzung")
    role.permissions = [RolePermission(permission=SATZUNG)]
    membership.roles = [*membership.roles, role]
    db_session.commit()
    headers = bearer(idp.token())
    url = "/api/v1/g/beispielstadt/overview"

    def committee_tiles(**params: str) -> dict[str, bool]:
        body = client.get(url, headers=headers, params=params).json()
        return {
            tile["key"]: tile["hidden"]
            for area in body
            for tile in area["tiles"]
            if tile["key"].startswith("ausschuss")
        }

    assert "ausschuss-satzung" in committee_tiles()
    # "ausschuss-mine" is the personal tile of "Für mich", not a committee tile
    assert set(committee_tiles()) - {"ausschuss-mine"} == {
        "ausschuss-satzung",
        "ausschuss-assemblies",
    }

    assert (
        client.put(PREFS, headers=headers, json={"hidden": ["ausschuss-satzung"]}).status_code
        == 200
    )

    assert "ausschuss-satzung" not in committee_tiles()
    assert committee_tiles(include_hidden="true")["ausschuss-satzung"] is True


def test_area_order_is_the_order_of_the_sidebar(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    default = keys(client.get("/api/v1/g/beispielstadt/overview", headers=headers).json())
    assert list(default)[0] == "mine"
    me = client.get("/api/v1/me", headers=headers).json()
    modules = [m["key"] for g in me["groups"] if g["slug"] == "beispielstadt" for m in g["modules"]]
    sidebar = [key for key in ("noten", "inventar") if key in modules]
    assert sidebar == ["noten", "inventar"]
    # "Für mich" first, then the modules in sidebar order, then "Ausleihe"
    assert list(default)[:1] + [k for k in default if k in ("music", "inventory")] == [
        "mine",
        "music",
        "inventory",
    ]
    assert list(default)[-1] == "loans"
    last = list(default)[-1]

    # The order cannot be sent, a client that still does is told so
    refused = client.put(PREFS, headers=headers, json={"areas": [last, "music"]})

    assert refused.status_code == 422
    after = client.get("/api/v1/g/beispielstadt/overview", headers=headers).json()
    assert list(keys(after)) == list(default)
    assert [area["position"] for area in after] == list(range(len(default)))


def test_delete_restores_the_default(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    headers = bearer(idp.token())
    default = client.get("/api/v1/g/beispielstadt/overview", headers=headers).json()
    client.put(PREFS, headers=headers, json={"hidden": ["scores"]})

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
        {"hidden": ["x" * 41]},
        {"tiles": {"music": ["ok", "BAD"]}},
        {"tiles": "music"},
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


def test_calendar_tile_stays_in_the_api_and_follows_the_switch(
    client: TestClient, app: FastAPI, idp: FakeIdp, db_session: Session
) -> None:
    """The web links the subscription from the profile only, the apps keep their tile (#1364)."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten", "organisation"]
    api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    body = client.get("/api/v1/g/beispielstadt/overview", headers=headers).json()

    mine = next(area for area in body if area["key"] == "mine")
    assert mine["tiles"][-1]["key"] == "calendar"
    assert mine["tiles"][-1]["path"] == "/profile/calendar"

    app.state.settings = app.state.settings.model_copy(update={"calendar_feeds_enabled": False})
    body = client.get("/api/v1/g/beispielstadt/overview", headers=headers).json()
    assert "calendar" not in keys(body).get("mine", [])
