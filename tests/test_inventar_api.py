# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the inventory API below ``/api/v1/g/{slug}/inventory`` (#202).

Item list with pages and filters, detail, lookup by label number, create, partial update,
retiring, restoring, deleting, categories, shared items of another group, and the rights of
non-members and readers.
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import list_values, make_group, make_inventory_item
from tests.test_inventar_pages import member_with
from tests.test_inventar_statistics import counted
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import Group, InventoryCategory, InventoryItem, Role, ShareLevel
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import ADDED_METRIC, RETIRED_METRIC, ensure_default_categories
from tutti.modules.inventar.sharing import set_grant

BASE = "/api/v1/g/stadt/inventory"
YOUTH_BASE = "/api/v1/g/jugend/inventory"


def future_day() -> str:
    """Returns a day three days ahead as ISO text, computed at call time, not while collecting."""
    return (today() + timedelta(days=3)).isoformat()


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the owner group ``stadt`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The owner group, which fixes the account.
    :return: The group.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake IdP.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def api(idp: FakeIdp) -> dict[str, str]:
    """Returns the header of the default token.

    :param idp: The fake IdP.
    :return: Authorization header.
    """
    return bearer(idp.token())


@pytest.fixture
def keeper(db_session: Session, group: Group, api: dict[str, str]) -> None:
    """Makes the user of the default token a member with every right in ``stadt``.

    :param db_session: Database session of the test.
    :param group: The group.
    :param api: Ensures the fake IdP is in place.
    """
    api_member(db_session, group, Role.EDITOR)


def reader_header(db: Session, group: Group, idp: FakeIdp, permissions: list[str]) -> dict:
    """Creates a member with exactly the given permissions and signs a token for them.

    :param db: Database session of the test.
    :param group: Group to join.
    :param idp: The fake IdP.
    :param permissions: Permission keys of the member's only role.
    :return: Authorization header of that member.
    """
    user = member_with(db, group, permissions, "Lena")
    return bearer(idp.token(sub=user.oidc_subject))


def category_of(db: Session, group: Group, area: str, name: str) -> InventoryCategory:
    """Finds a default category of a group by area and name.

    :param db: Database session of the test.
    :param group: The group.
    :param area: Key of the area.
    :param name: Name of the category.
    :return: The category.
    """
    ensure_default_categories(db, group)
    db.commit()
    return db.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id,
            InventoryCategory.area == area,
            InventoryCategory.name == name,
        )
    ).one()


# --- list ---------------------------------------------------------------------------------------


def test_list_pages_through_the_items(client, db_session, group, keeper, api):
    """The list reports total and per_page and gives the rest on the second page."""
    for index in range(12):
        make_inventory_item(db_session, group, f"Tuba {index}")

    first = client.get(f"{BASE}/items", params={"per_page": 10}, headers=api).json()
    second = client.get(f"{BASE}/items", params={"per_page": 10, "page": 2}, headers=api).json()

    assert (first["total"], first["per_page"], first["page"]) == (12, 10, 1)
    assert len(first["items"]) == 10
    assert len(second["items"]) == 2
    assert {i["id"] for i in first["items"]}.isdisjoint(i["id"] for i in second["items"])


def test_list_filters_by_area_and_query(client, db_session, group, keeper, api):
    """Without area all areas are listed; area and q narrow the list."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Posaune")
    make_inventory_item(db_session, group, "Mischpult", area="technology")

    everything = client.get(f"{BASE}/items", headers=api).json()
    technology = client.get(f"{BASE}/items", params={"area": "technology"}, headers=api).json()
    found = client.get(f"{BASE}/items", params={"q": "posau"}, headers=api).json()

    assert everything["total"] == 3
    assert [i["name"] for i in technology["items"]] == ["Mischpult"]
    assert [i["name"] for i in found["items"]] == ["Posaune"]


def test_list_shows_retired_items_only_with_status_retired(client, db_session, group, keeper, api):
    """Retired items are hidden by default and listed with ``status=retired``."""
    make_inventory_item(db_session, group, "Tuba")
    old = make_inventory_item(db_session, group, "Alte Trommel")
    old.retired_on = today()
    db_session.commit()

    default = client.get(f"{BASE}/items", headers=api).json()
    retired = client.get(f"{BASE}/items", params={"status": "retired"}, headers=api).json()

    assert [i["name"] for i in default["items"]] == ["Tuba"]
    assert [i["name"] for i in retired["items"]] == ["Alte Trommel"]


def test_list_filters_by_origin_shared(client, db_session, group, youth, idp):
    """``origin=shared`` lists only what other groups share, ``own`` only the own items."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, youth, "Flöte")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)
    header = bearer(idp.token())

    shared = client.get(f"{YOUTH_BASE}/items", params={"origin": "shared"}, headers=header).json()
    own = client.get(f"{YOUTH_BASE}/items", params={"origin": "own"}, headers=header).json()

    assert [(i["name"], i["shared"]) for i in shared["items"]] == [("Tuba", True)]
    assert [(i["name"], i["shared"]) for i in own["items"]] == [("Flöte", False)]


@pytest.mark.parametrize(
    "params",
    [
        {"area": "boats"},
        # The key before #494 is refused like any unknown one (breaking change in the alpha)
        {"area": "uniform"},
        {"sort": "colour"},
        {"per_page": 201},
        {"origin": "foreign"},
        {"status": "x"},
    ],
)
def test_list_rejects_unknown_values_with_422(client, group, keeper, api, params):
    """An unknown or former area, sort order, page size, origin or status answers 422."""
    response = client.get(f"{BASE}/items", params=params, headers=api)

    assert response.status_code == 422


# --- detail -------------------------------------------------------------------------------------


def test_get_item_returns_an_own_item(client, db_session, group, keeper, api):
    """An own item is not shared, has no owner name or level and carries all permissions."""
    item = make_inventory_item(db_session, group, "Tuba", details={"tuning": "B"})

    body = client.get(f"{BASE}/items/{item.id}", headers=api).json()

    assert body["name"] == "Tuba"
    assert body["details"] == {"tuning": "B"}
    assert body["shared"] is False
    assert body["owner_name"] is None and body["share_level"] is None
    assert "inventar.schreiben" in body["permissions"]


def test_get_item_returns_a_shared_item_with_owner_level_and_permissions(
    client, db_session, group, youth, idp
):
    """A shared item names its owner and level; permissions are cut to the level."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    body = client.get(f"{YOUTH_BASE}/items/{item.id}", headers=bearer(idp.token())).json()

    assert body["shared"] is True
    assert body["owner_name"] == "Stadtkapelle Beispielstadt"
    assert body["share_level"] == "read"
    assert body["permissions"] == ["inventar.lesen"]
    assert body["purchase"] is None


def test_purchase_data_only_with_the_write_permission(client, db_session, group, keeper, api, idp):
    """A keeper sees the purchase data, a reader gets ``purchase`` null."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_shop = "Musikhaus Beispiel"
    db_session.commit()
    reader = reader_header(db_session, group, idp, ["inventar.lesen"])

    as_keeper = client.get(f"{BASE}/items/{item.id}", headers=api).json()
    as_reader = client.get(f"{BASE}/items/{item.id}", headers=reader).json()

    assert as_keeper["purchase"]["purchase_shop"] == "Musikhaus Beispiel"
    assert as_reader["purchase"] is None


def test_get_item_of_another_group_answers_404(client, db_session, group, youth, keeper, api):
    """An item of a group that shares nothing is unknown, like a random id."""
    foreign = make_inventory_item(db_session, youth, "Flöte")

    assert client.get(f"{BASE}/items/{foreign.id}", headers=api).status_code == 404
    assert client.get(f"{BASE}/items/{uuid.uuid4()}", headers=api).status_code == 404


# --- by number ----------------------------------------------------------------------------------


def test_by_number_ignores_the_case(client, db_session, group, keeper, api):
    """The label number matches whatever the case."""
    item = make_inventory_item(db_session, group, "Tuba", number="BL-0012")

    response = client.get(f"{BASE}/items/by-number/bl-0012", headers=api)

    assert response.status_code == 200
    assert response.json()["id"] == str(item.id)


def test_by_number_unknown_answers_404(client, group, keeper, api):
    """A number nobody has answers 404."""
    assert client.get(f"{BASE}/items/by-number/NOPE-1", headers=api).status_code == 404


def test_by_number_prefers_the_own_item_over_a_shared_one(client, db_session, group, youth, idp):
    """With the same number in both groups, the own item answers."""
    make_inventory_item(db_session, group, "Tuba der Stadt", number="X-1")
    own = make_inventory_item(db_session, youth, "Flöte der Jugend", number="X-1")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    response = client.get(f"{YOUTH_BASE}/items/by-number/X-1", headers=bearer(idp.token()))

    assert response.status_code == 200
    assert response.json()["id"] == str(own.id)


def test_by_number_of_two_sharing_groups_answers_409(client, db_session, group, youth, idp):
    """Only shared items of two groups with the same number are ambiguous: 409."""
    heimat = make_group(db_session, "heimat", "Heimatkapelle Musterhausen", account=group.account)
    heimat.enabled_modules = [*heimat.enabled_modules, "inventar"]
    make_inventory_item(db_session, group, "Tuba", number="X-1")
    make_inventory_item(db_session, heimat, "Horn", number="X-1")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    set_grant(db_session, heimat, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    response = client.get(f"{YOUTH_BASE}/items/by-number/X-1", headers=bearer(idp.token()))

    assert response.status_code == 409


# --- create -------------------------------------------------------------------------------------


def test_post_item_creates_it_with_the_next_number(client, db_session, group, keeper, api):
    """POST answers 201 with an automatic number and stores the item."""
    response = client.post(
        f"{BASE}/items", json={"area": "instrument", "name": "Tuba", "quantity": 2}, headers=api
    )

    assert response.status_code == 201
    body = response.json()
    assert body["number"].endswith("-0001")
    assert (body["name"], body["quantity"], body["shared"]) == ("Tuba", 2, False)
    stored = db_session.get(InventoryItem, uuid.UUID(body["id"]))
    assert stored is not None and stored.group_id == group.id


def test_post_item_counts_one_addition_in_the_statistics(client, db_session, group, keeper, api):
    """Creating an item through the API bumps the added figure of the group once (#207)."""
    response = client.post(
        f"{BASE}/items", json={"area": "instrument", "name": "Tuba"}, headers=api
    )

    assert response.status_code == 201
    assert counted(db_session, group, ADDED_METRIC) == 1


def test_post_retire_counts_one_retirement_in_the_statistics(
    client, db_session, group, keeper, api
):
    """Retiring an item through the API bumps the retired figure of the group once (#207)."""
    item = make_inventory_item(db_session, group, "Tuba")
    db_session.commit()

    response = client.post(
        f"{BASE}/items/{item.id}/retire", json={"reason": "verkauft"}, headers=api
    )

    assert response.status_code == 200
    assert counted(db_session, group, RETIRED_METRIC) == 1


def test_post_item_numbers_count_up(client, group, keeper, api):
    """A second item without a number gets the next one."""
    payload = {"area": "instrument", "name": "Tuba"}

    first = client.post(f"{BASE}/items", json=payload, headers=api).json()
    second = client.post(f"{BASE}/items", json=payload, headers=api).json()

    assert first["number"].endswith("-0001")
    assert second["number"].endswith("-0002")


def test_post_item_with_a_category_of_another_area_answers_422(
    client, db_session, group, keeper, api
):
    """A category of the area technology cannot take an instrument."""
    category = category_of(db_session, group, "technology", "EDV")

    response = client.post(
        f"{BASE}/items",
        json={"area": "instrument", "name": "Tuba", "category_id": str(category.id)},
        headers=api,
    )

    assert response.status_code == 422
    assert db_session.scalars(select(InventoryItem)).all() == []


@pytest.mark.parametrize(
    "make_payload",
    [
        lambda: {"area": "instrument", "name": ""},
        lambda: {"area": "instrument", "name": "   "},
        lambda: {"area": "boats", "name": "Kahn"},
        lambda: {"area": "instrument", "name": "Tuba", "last_checked_on": future_day()},
        lambda: {"area": "instrument", "name": "Tuba", "purchase": {"purchase_date": future_day()}},
    ],
    ids=["empty-name", "blank-name", "unknown-area", "checked-in-future", "purchase-in-future"],
)
def test_post_item_rejects_invalid_values_with_422(
    client, db_session, group, keeper, api, make_payload
):
    """A missing name, unknown area or a day in the future answers 422 and stores nothing."""
    response = client.post(f"{BASE}/items", json=make_payload(), headers=api)

    assert response.status_code == 422
    assert db_session.scalars(select(InventoryItem)).all() == []


@pytest.mark.parametrize("day", [None, "0026-01-01"], ids=["future", "year"])
def test_a_wrong_day_of_the_purchase_names_its_field(client, group, keeper, api, day):
    """The path leads into ``purchase``, for a day of the future and one of a wrong year (#1260)."""
    purchase = {"purchase_date": day or future_day()}
    body = {"area": "instrument", "name": "Tuba", "purchase": purchase}

    response = client.post(f"{BASE}/items", json=body, headers=api)

    assert response.status_code == 422
    [error] = response.json()["detail"]["errors"]
    assert error["field"] == "purchase.purchase_date"


def test_post_item_without_a_name_answers_422(client, group, keeper, api):
    """A body without ``name`` is refused as well."""
    response = client.post(f"{BASE}/items", json={"area": "instrument"}, headers=api)

    assert response.status_code == 422


# --- patch --------------------------------------------------------------------------------------


def test_patch_changes_only_the_sent_fields(client, db_session, group, keeper, api):
    """Sending ``location`` changes it; name, number and quantity stay."""
    item = make_inventory_item(db_session, group, "Tuba", quantity=3)
    number = item.number
    list_values(db_session, group, location="Proberaum")

    response = client.patch(f"{BASE}/items/{item.id}", json={"location": "Proberaum"}, headers=api)

    assert response.status_code == 200
    body = response.json()
    assert (body["location"], body["name"], body["number"], body["quantity"]) == (
        "Proberaum",
        "Tuba",
        number,
        3,
    )
    db_session.refresh(item)
    assert item.location == "Proberaum"


def test_patch_with_null_clears_a_field(client, db_session, group, keeper, api):
    """``null`` clears the field, while a field left out stays."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Proberaum")
    client.patch(
        f"{BASE}/items/{item.id}", json={"location": "Proberaum", "note": "Beule"}, headers=api
    )

    response = client.patch(f"{BASE}/items/{item.id}", json={"location": None}, headers=api)

    body = response.json()
    assert body["location"] is None
    assert body["note"] == "Beule"


def test_patch_details_replaces_all_extra_fields(client, db_session, group, keeper, api):
    """``details`` is replaced as a whole; an empty one removes the stored values."""
    item = make_inventory_item(db_session, group, "Tuba", details={"tuning": "B"})

    replaced = client.patch(
        f"{BASE}/items/{item.id}", json={"details": {"tuning": "Es"}}, headers=api
    )
    emptied = client.patch(f"{BASE}/items/{item.id}", json={"details": {}}, headers=api)

    assert replaced.json()["details"] == {"tuning": "Es"}
    assert emptied.json()["details"] == {}


def test_patch_of_a_read_shared_item_answers_403(client, db_session, group, youth, idp):
    """A grant at level read does not allow changing the item."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    response = client.patch(
        f"{YOUTH_BASE}/items/{item.id}", json={"location": "Keller"}, headers=bearer(idp.token())
    )

    assert response.status_code == 403
    db_session.refresh(item)
    assert item.location is None


def test_patch_of_a_write_shared_item_works_but_not_into_a_category_outside_the_grant(
    client, db_session, group, youth, idp
):
    """At level write the item can be changed; a category outside the grant answers 422."""
    brass = category_of(db_session, group, "instrument", "Blechblasinstrument")
    wood = category_of(db_session, group, "instrument", "Holzblasinstrument")
    item = make_inventory_item(db_session, group, "Tuba")
    item.category_id = brass.id
    set_grant(db_session, group, youth.id, ShareLevel.WRITE, brass.id)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)
    header = bearer(idp.token())
    # The lists of the owner apply to a shared item (#490)
    list_values(db_session, group, location="Keller")

    allowed = client.patch(
        f"{YOUTH_BASE}/items/{item.id}", json={"location": "Keller"}, headers=header
    )
    refused = client.patch(
        f"{YOUTH_BASE}/items/{item.id}", json={"category_id": str(wood.id)}, headers=header
    )

    assert allowed.status_code == 200
    assert refused.status_code == 422
    db_session.refresh(item)
    assert (item.location, item.category_id) == ("Keller", brass.id)


# --- retire and restore -------------------------------------------------------------------------


def test_retire_and_restore_an_item(client, db_session, group, keeper, api):
    """Retiring sets the day and reason, restoring clears them."""
    item = make_inventory_item(db_session, group, "Tuba")

    retired = client.post(
        f"{BASE}/items/{item.id}/retire", json={"reason": "verkauft"}, headers=api
    )
    restored = client.post(f"{BASE}/items/{item.id}/restore", headers=api)

    assert retired.status_code == 200
    assert retired.json()["retired_on"] == today().isoformat()
    assert retired.json()["retired_reason"] == "verkauft"
    assert restored.status_code == 200
    assert restored.json()["retired_on"] is None


def test_retire_twice_and_restore_of_an_active_item_answer_409(
    client, db_session, group, keeper, api
):
    """Retiring a retired item and restoring an item in use are conflicts."""
    item = make_inventory_item(db_session, group, "Tuba")

    assert client.post(f"{BASE}/items/{item.id}/restore", headers=api).status_code == 409
    client.post(f"{BASE}/items/{item.id}/retire", json={}, headers=api)
    assert client.post(f"{BASE}/items/{item.id}/retire", json={}, headers=api).status_code == 409


def test_retire_of_an_issued_item_answers_409_and_works_after_the_return(
    client, db_session, group, keeper, api
):
    """An open loan blocks retiring with 409; once returned the item can be retired."""
    item = make_inventory_item(db_session, group, "Tuba")
    loan = record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.commit()

    blocked = client.post(f"{BASE}/items/{item.id}/retire", json={}, headers=api)

    assert blocked.status_code == 409
    assert "ausgegeben" in blocked.json()["detail"]["message"]
    db_session.refresh(item)
    assert item.retired_on is None
    loan.returned_on = date(2026, 1, 20)
    db_session.commit()
    assert client.post(f"{BASE}/items/{item.id}/retire", json={}, headers=api).status_code == 200


def test_retire_with_a_day_in_the_future_answers_422(client, db_session, group, keeper, api):
    """A retirement date after today is refused and the item stays in use."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{BASE}/items/{item.id}/retire", json={"retired_on": future_day()}, headers=api
    )

    assert response.status_code == 422
    db_session.refresh(item)
    assert item.retired_on is None


# --- delete -------------------------------------------------------------------------------------


def test_delete_removes_an_own_item(client, db_session, group, keeper, api):
    """DELETE of an own item answers 204 and the item is gone."""
    item = make_inventory_item(db_session, group, "Tuba")
    item_id = item.id

    response = client.delete(f"{BASE}/items/{item_id}", headers=api)

    assert response.status_code == 204
    db_session.expire_all()
    assert db_session.get(InventoryItem, item_id) is None


def test_delete_of_a_shared_item_answers_403(client, db_session, group, youth, idp):
    """Even with level write only the owner group deletes an item."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)
    item_id = item.id

    response = client.delete(f"{YOUTH_BASE}/items/{item_id}", headers=bearer(idp.token()))

    assert response.status_code == 403
    db_session.expire_all()
    assert db_session.get(InventoryItem, item_id) is not None


# --- categories ---------------------------------------------------------------------------------


def test_get_categories_creates_the_defaults_and_lists_areas_with_fields(
    client, db_session, group, keeper, api
):
    """The first GET stores the default categories and lists the areas with their fields."""
    body = client.get(f"{BASE}/categories", headers=api).json()

    instrument = next(a for a in body["areas"] if a["key"] == "instrument")
    assert [f["key"] for f in instrument["fields"]] == ["tuning"]
    assert "Blechblasinstrument" in {c["name"] for c in body["categories"]}
    stored = db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    ).all()
    assert len(stored) == len(body["categories"]) > 0


def test_post_category_creates_it_and_refuses_a_name_in_use(client, db_session, group, keeper, api):
    """POST answers 201 with the prefix; the same name in the area again answers 409."""
    payload = {"area": "instrument", "name": "Streicher", "number_prefix": "ST"}

    created = client.post(f"{BASE}/categories", json=payload, headers=api)
    again = client.post(f"{BASE}/categories", json=payload, headers=api)

    assert created.status_code == 201
    assert (created.json()["name"], created.json()["number_prefix"]) == ("Streicher", "ST")
    assert again.status_code == 409


def test_patch_category_renames_it_and_keeps_the_prefix(client, db_session, group, keeper, api):
    """Only the sent name changes."""
    category = category_of(db_session, group, "instrument", "Schlagwerk")
    prefix = category.number_prefix

    response = client.patch(
        f"{BASE}/categories/{category.id}", json={"name": "Percussion"}, headers=api
    )

    assert response.status_code == 200
    assert (response.json()["name"], response.json()["number_prefix"]) == ("Percussion", prefix)


def test_delete_category_works_when_empty_and_answers_409_when_in_use(
    client, db_session, group, keeper, api
):
    """An empty category is deleted with 204, one with an item stays and answers 409."""
    used = category_of(db_session, group, "instrument", "Schlagwerk")
    empty = category_of(db_session, group, "instrument", "Holzblasinstrument")
    item = make_inventory_item(db_session, group, "Pauke")
    item.category_id = used.id
    db_session.commit()
    used_id, empty_id = used.id, empty.id

    refused = client.delete(f"{BASE}/categories/{used_id}", headers=api)
    deleted = client.delete(f"{BASE}/categories/{empty_id}", headers=api)

    assert refused.status_code == 409
    assert deleted.status_code == 204
    db_session.expire_all()
    assert db_session.get(InventoryCategory, used_id) is not None
    assert db_session.get(InventoryCategory, empty_id) is None


# --- rights -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/items"),
        ("get", "/items/by-number/X-1"),
        ("get", "/categories"),
        ("post", "/items"),
    ],
)
def test_non_member_answers_404(client, group, api, method, path):
    """Someone without membership in the group gets 404, also for writing."""
    response = getattr(client, method)(f"{BASE}{path}", headers=api)

    assert response.status_code == 404


@pytest.mark.parametrize("path", ["/items", "/items/by-number/X-1", "/categories"])
def test_member_without_read_permission_answers_403(client, db_session, group, api, path):
    """A plain member does not hold ``inventar.lesen`` and may not read."""
    api_member(db_session, group, Role.MEMBER)

    assert client.get(f"{BASE}{path}", headers=api).status_code == 403


def test_reader_cannot_write_items_or_categories(client, db_session, group, idp):
    """With ``inventar.lesen`` only, POST, PATCH and DELETE answer 403 and change nothing."""
    item = make_inventory_item(db_session, group, "Tuba")
    category = category_of(db_session, group, "instrument", "Schlagwerk")
    header = reader_header(db_session, group, idp, ["inventar.lesen"])
    item_id, category_id = item.id, category.id

    assert client.get(f"{BASE}/items/{item_id}", headers=header).status_code == 200
    created = client.post(f"{BASE}/items", json={"area": "other", "name": "X"}, headers=header)
    patched = client.patch(f"{BASE}/items/{item_id}", json={"name": "Neu"}, headers=header)
    deleted = client.delete(f"{BASE}/items/{item_id}", headers=header)
    category_created = client.post(
        f"{BASE}/categories", json={"area": "other", "name": "Neu"}, headers=header
    )
    category_deleted = client.delete(f"{BASE}/categories/{category_id}", headers=header)
    category_patched = client.patch(
        f"{BASE}/categories/{category_id}", json={"name": "Neu"}, headers=header
    )

    assert [
        created.status_code,
        patched.status_code,
        deleted.status_code,
        category_created.status_code,
        category_deleted.status_code,
        category_patched.status_code,
    ] == [403] * 6
    db_session.expire_all()
    stored = db_session.get(InventoryItem, item_id)
    assert stored is not None and stored.name == "Tuba"
    kept = db_session.get(InventoryCategory, category_id)
    assert kept is not None and kept.name == "Schlagwerk"


# --- conflicts, numbers with a slash, partial update details ------------------------------------


def test_post_item_with_a_number_in_use_answers_409(client, db_session, group, keeper, api):
    """A number another item of the group carries answers 409, whatever the case."""
    make_inventory_item(db_session, group, "Tuba", number="BL-1")

    response = client.post(
        f"{BASE}/items", json={"area": "instrument", "name": "Horn", "number": "bl-1"}, headers=api
    )

    assert response.status_code == 409
    assert len(db_session.scalars(select(InventoryItem)).all()) == 1


def test_patch_to_a_number_of_another_item_answers_409(client, db_session, group, keeper, api):
    """Changing the number to one another item has answers 409 and keeps the old number."""
    make_inventory_item(db_session, group, "Tuba", number="BL-1")
    other = make_inventory_item(db_session, group, "Horn", number="BL-2")

    response = client.patch(f"{BASE}/items/{other.id}", json={"number": "BL-1"}, headers=api)

    assert response.status_code == 409
    db_session.refresh(other)
    assert other.number == "BL-2"


@pytest.mark.parametrize("path", ["BL%2F12", "BL/12"], ids=["encoded", "raw"])
def test_by_number_finds_a_number_with_a_slash(client, db_session, group, keeper, api, path):
    """A label number such as ``BL/12`` is found, URL-encoded or raw."""
    item = make_inventory_item(db_session, group, "Tuba", number="BL/12")

    response = client.get(f"{BASE}/items/by-number/{path}", headers=api)

    assert response.status_code == 200
    assert response.json()["id"] == str(item.id)


def test_by_number_longer_than_32_characters_answers_404(client, group, keeper, api):
    """A number over the maximum length cannot exist, so it answers 404 and not an error."""
    assert client.get(f"{BASE}/items/by-number/{'A' * 33}", headers=api).status_code == 404


def test_patch_without_purchase_keeps_the_purchase_data(client, db_session, group, keeper, api):
    """Leaving ``purchase`` out leaves all four purchase fields as they are."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Keller", shop="Musikhaus Beispiel")
    client.patch(
        f"{BASE}/items/{item.id}",
        json={"purchase": {"purchase_shop": "Musikhaus Beispiel", "purchase_cost": "120.50"}},
        headers=api,
    )

    body = client.patch(f"{BASE}/items/{item.id}", json={"location": "Keller"}, headers=api).json()

    assert body["purchase"]["purchase_shop"] == "Musikhaus Beispiel"
    assert body["purchase"]["purchase_cost"] == "120.50"


def test_patch_with_purchase_replaces_all_four_fields(client, db_session, group, keeper, api):
    """Sending ``purchase`` replaces all four fields; those left out become empty."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, shop="Musikhaus Beispiel")
    list_values(db_session, group, shop="Notenladen")
    client.patch(
        f"{BASE}/items/{item.id}",
        json={
            "purchase": {
                "purchase_date": "2024-05-01",
                "purchase_shop": "Musikhaus Beispiel",
                "invoice_number": "R-1",
                "purchase_cost": "120.50",
            }
        },
        headers=api,
    )

    body = client.patch(
        f"{BASE}/items/{item.id}", json={"purchase": {"purchase_shop": "Notenladen"}}, headers=api
    ).json()

    purchase = body["purchase"]
    assert purchase["purchase_shop"] == "Notenladen"
    assert purchase["purchase_date"] is None
    assert purchase["invoice_number"] is None
    assert purchase["purchase_cost"] is None


@pytest.mark.parametrize("number", [None, ""], ids=["null", "empty"])
def test_patch_with_an_empty_number_answers_422(client, db_session, group, keeper, api, number):
    """``number: null`` and ``number: ""`` are refused, the item keeps its label number."""
    item = make_inventory_item(db_session, group, "Tuba", number="BL-7")

    response = client.patch(f"{BASE}/items/{item.id}", json={"number": number}, headers=api)

    assert response.status_code == 422
    db_session.refresh(item)
    assert item.number == "BL-7"


@pytest.mark.parametrize("field", ["name", "quantity"])
def test_patch_clearing_a_required_field_answers_422(client, db_session, group, keeper, api, field):
    """``null`` for the name or the quantity is refused and the item stays."""
    item = make_inventory_item(db_session, group, "Tuba", quantity=2)

    response = client.patch(f"{BASE}/items/{item.id}", json={field: None}, headers=api)

    assert response.status_code == 422
    db_session.refresh(item)
    assert (item.name, item.quantity) == ("Tuba", 2)


def test_patch_cannot_take_a_shared_item_out_of_a_category_grant(
    client, db_session, group, youth, idp
):
    """With a grant on one category, ``category_id: null`` would hide the item: 422."""
    brass = category_of(db_session, group, "instrument", "Blechblasinstrument")
    item = make_inventory_item(db_session, group, "Tuba")
    item.category_id = brass.id
    set_grant(db_session, group, youth.id, ShareLevel.WRITE, brass.id)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    response = client.patch(
        f"{YOUTH_BASE}/items/{item.id}", json={"category_id": None}, headers=bearer(idp.token())
    )

    assert response.status_code == 422
    db_session.refresh(item)
    assert item.category_id == brass.id


def test_api_answers_in_german_for_values_stored_as_keys(client, db_session, group, keeper, api):
    """Anonymised recipients and stocktaking reasons are stored as keys but read German (#586).

    The API keeps the texts it answered before, whatever the language of the request, so apps
    never show a raw key.
    """
    from tutti.modules.inventar.counts import (
        EntryValues,
        check_entry,
        finish_count,
        retire_missing,
        start_count,
    )

    english = {**api, "Accept-Language": "en"}
    tuba = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=tuba.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
        returned_on=date(2026, 1, 20),
    )
    from tutti.modules.inventar.service import retire_item

    retire_item(db_session, tuba, date(2026, 3, 1), None)
    horn = make_inventory_item(db_session, group, "Horn", number="I-9")
    count = start_count(db_session, group, None, None, None)
    for entry in count.entries:
        check_entry(db_session, entry, EntryValues(0), None)
    db_session.flush()
    finish_count(db_session, count, None)
    retire_missing(db_session, count)
    db_session.commit()

    loans = client.get(f"{BASE}/loans?returned=true", headers=english).json()
    events = client.get(f"{BASE}/items/{tuba.id}/events", headers=english).json()
    detail = client.get(f"{BASE}/items/{horn.id}", headers=english).json()
    horn_events = client.get(f"{BASE}/items/{horn.id}/events", headers=english).json()

    assert horn.retired_reason.startswith("inventory-count:")
    assert [loan["recipient_name"] for loan in loans["items"]] == ["Anonymisiert"]
    assert [
        event["data"]["recipient_name"] for event in events["items"] if event["event"] == "loaned"
    ] == ["Anonymisiert"]
    assert detail["retired_reason"].startswith("Bei der Inventur am ")
    assert detail["retired_reason"].endswith(" nicht gefunden")
    retired = [event for event in horn_events["items"] if event["event"] == "retired"]
    assert retired[0]["data"]["reason"] == detail["retired_reason"]
