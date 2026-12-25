# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the offline sync of the inventory, GET /api/v1/g/{slug}/inventory/sync (#208).

Covers the full sync with pages, the delta after item, category, loan and maintenance changes,
items shared with a partner group (changes, narrowed grants, moves, forced full sync), the
parts of a set, expired and damaged cursors, purging of deleted rows and the rights of callers.
Every test talks to the API with a fake IdP; changes are made through the services, so the
mapper events of ``tutti.modules.inventar.events`` write the sync rows.
"""

import uuid
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_inventory_item
from tests.test_inventar_pages import member_with
from tutti.change_sync import CHANGES_RETENTION, Cursor
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY, standard_role
from tutti.links.service import links_for
from tutti.loans.service import record_loan
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventorySyncEntry,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    Role,
    ShareLevel,
)
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import (
    ItemValues,
    create_category,
    delete_category,
    delete_item,
    ensure_default_categories,
    retire_item,
    update_category,
    update_item,
)
from tutti.modules.inventar.sets import add_part, remove_part
from tutti.modules.inventar.sharing import move_item, revoke_grant, set_grant
from tutti.modules.inventar.sync import purge_deleted

URL = "/api/v1/g/stadt/inventory/sync"
YOUTH_URL = "/api/v1/g/jugend/inventory/sync"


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
    """Creates a partner group of the same account with the inventory switched on.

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


@pytest.fixture
def youth_keeper(db_session: Session, youth: Group, keeper: None) -> None:
    """Makes the user of the default token a member with every right in ``jugend`` too.

    :param db_session: Database session of the test.
    :param youth: The partner group.
    :param keeper: Ensures the user exists.
    """
    api_member(db_session, youth, Role.EDITOR)


def pull(
    client: TestClient,
    headers: dict[str, str],
    since: str | None = None,
    url: str = URL,
    **params,
) -> dict:
    """Calls the changes endpoint and expects 200.

    :param client: Test client.
    :param headers: Token header.
    :param since: Cursor or ``None`` for a full sync.
    :param url: Endpoint, ``stadt`` by default.
    :param params: Further query parameters.
    :return: The JSON answer.
    """
    query = {**params, **({"since": since} if since else {})}
    response = client.get(url, headers=headers, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def item_ids(body: dict) -> set[str]:
    """Collects the ids of the items in an answer.

    :param body: JSON answer.
    :return: Item ids as text.
    """
    return {item["id"] for item in body["items"]}


def deleted_of(body: dict) -> set[tuple[str, str]]:
    """Collects the deletions of an answer.

    :param body: JSON answer.
    :return: Pairs of kind and id as text.
    """
    return {(entry["kind"], entry["id"]) for entry in body["deleted"]}


def settle(client: TestClient, headers: dict[str, str], url: str = URL) -> str:
    """Runs a full sync to its end and returns the cursor for deltas.

    :param client: Test client.
    :param headers: Token header.
    :param url: Endpoint.
    :return: Cursor after the last page.
    """
    body = pull(client, headers, url=url)
    while body["has_more"]:
        body = pull(client, headers, body["cursor"], url=url)
    return body["cursor"]


def category_named(db: Session, group: Group, name: str) -> InventoryCategory:
    """Finds a default category of a group by name.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the category.
    :return: The category.
    """
    ensure_default_categories(db, group)
    db.commit()
    return db.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == name
        )
    ).first()


def expect_expired(client: TestClient, headers: dict[str, str], since: str, url: str = URL) -> None:
    """Expects 410 with the code that makes the app sync in full.

    :param client: Test client.
    :param headers: Token header.
    :param since: The cursor to send.
    :param url: Endpoint.
    """
    response = client.get(url, headers=headers, params={"since": since})
    assert response.status_code == 410, response.text
    assert response.json()["detail"]["code"] == "cursor_expired"


# --- full sync ----------------------------------------------------------------------------------


def test_full_sync_lists_categories_and_all_visible_items_in_pages(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """A full sync pages through categories, own, retired and shared items without gaps or twins."""
    ensure_default_categories(db_session, group)
    own = make_inventory_item(db_session, group, "Tuba")
    retired = make_inventory_item(db_session, group, "Alte Trommel")
    retire_item(db_session, retired, date(2026, 1, 1), "Defekt")
    shared = make_inventory_item(db_session, youth, "Geliehene Posaune")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    foreign = make_inventory_item(db_session, youth, "Nur Jugend")
    also_shared = {str(foreign.id)}
    db_session.commit()
    categories = {
        str(c.id)
        for c in db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == group.id)
        )
    }
    expected_items = {str(own.id), str(retired.id), str(shared.id)}
    # The whole-inventory grant covers every item of youth, so the foreign one is visible too
    expected_items |= also_shared

    seen_items: list[str] = []
    seen_categories: list[str] = []
    body = pull(client, api, limit=2)
    pages = 1
    while True:
        assert body["full"] is True
        assert body["deleted"] == []
        assert len(body["items"]) + len(body["categories"]) <= 2
        seen_items += [i["id"] for i in body["items"]]
        seen_categories += [c["id"] for c in body["categories"]]
        if not body["has_more"]:
            break
        body = pull(client, api, body["cursor"], limit=2)
        pages += 1

    assert pages > 2
    assert len(seen_items) == len(set(seen_items))
    assert len(seen_categories) == len(set(seen_categories))
    assert set(seen_items) == expected_items
    assert set(seen_categories) == categories
    delta = pull(client, api, body["cursor"])
    assert delta["full"] is False
    assert delta["items"] == [] and delta["categories"] == [] and delta["deleted"] == []
    assert delta["has_more"] is False


def test_full_sync_without_grant_hides_items_of_the_partner_group(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """Without a grant an item of the partner group is not part of the full sync."""
    own = make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, youth, "Nur Jugend")

    body = pull(client, api)

    assert item_ids(body) == {str(own.id)}


# --- delta: items and categories ----------------------------------------------------------------


def test_delta_lists_a_new_and_a_changed_item(client, db_session, group, keeper, api):
    """A new item and a changed one show up in the delta, nothing else does."""
    old = make_inventory_item(db_session, group, "Tuba")
    quiet = make_inventory_item(db_session, group, "Horn")
    cursor = settle(client, api)
    new = make_inventory_item(db_session, group, "Trompete")
    update_item(db_session, old, ItemValues(name="Tuba groß", number=old.number))
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(new.id), str(old.id)}
    assert str(quiet.id) not in item_ids(body)
    assert {i["name"] for i in body["items"]} == {"Trompete", "Tuba groß"}
    assert body["full"] is False
    assert pull(client, api, body["cursor"])["items"] == []


def test_delta_lists_an_item_after_a_loan(client, db_session, group, keeper, api):
    """Issuing an item changes it for the app (loan state), so the delta brings it again."""
    item = make_inventory_item(db_session, group, "Tuba")
    cursor = settle(client, api)
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(item.id)}


def test_delta_lists_an_item_after_a_maintenance_record(client, db_session, group, keeper, api):
    """A maintenance record changes the check state of its item, so the delta brings it."""
    item = make_inventory_item(db_session, group, "Tuba")
    cursor = settle(client, api)
    create_record(
        db_session,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.OPEN,
            description="Ventil klemmt",
        ),
    )
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(item.id)}


def test_delta_reports_a_deleted_item(client, db_session, group, keeper, api):
    """A deleted item comes under ``deleted`` with kind item and not under items."""
    item = make_inventory_item(db_session, group, "Irrtum")
    cursor = settle(client, api)
    item_id = str(item.id)
    delete_item(db_session, item)
    db_session.commit()

    body = pull(client, api, cursor)

    assert deleted_of(body) == {("item", item_id)}
    assert body["items"] == []


def test_delta_reports_new_renamed_and_deleted_categories(client, db_session, group, keeper, api):
    """A new and a renamed category are listed, a deleted one comes under deleted."""
    ensure_default_categories(db_session, group)
    doomed = create_category(db_session, group, "other", "Wegwerfen")
    renamed = create_category(db_session, group, "other", "Alt")
    db_session.commit()
    cursor = settle(client, api)
    fresh = create_category(db_session, group, "other", "Neu")
    update_category(db_session, renamed, "Umbenannt", renamed.number_prefix, None)
    doomed_id = str(doomed.id)
    delete_category(db_session, doomed)
    db_session.commit()

    body = pull(client, api, cursor)

    assert {c["id"] for c in body["categories"]} == {str(fresh.id), str(renamed.id)}
    assert {c["name"] for c in body["categories"]} == {"Neu", "Umbenannt"}
    assert deleted_of(body) == {("category", doomed_id)}


def test_renaming_a_category_brings_its_items_again(client, db_session, group, keeper, api):
    """Items carry the category name, so renaming it lists the items in it again."""
    category = category_named(db_session, group, "Blechblasinstrument")
    inside = make_inventory_item(db_session, group, "Tuba")
    outside = make_inventory_item(db_session, group, "Horn")
    inside.category_id = category.id
    db_session.commit()
    cursor = settle(client, api)
    update_category(db_session, category, "Blech", category.number_prefix, None)
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(inside.id)}
    assert str(outside.id) not in item_ids(body)
    assert [c["id"] for c in body["categories"]] == [str(category.id)]


def test_delta_pages_with_limit_without_gaps(client, db_session, group, keeper, api):
    """A delta larger than the limit continues with the cursor and misses nothing."""
    cursor = settle(client, api)
    made = {str(make_inventory_item(db_session, group, f"Teil {n}").id) for n in range(5)}

    seen: list[str] = []
    body = pull(client, api, cursor, limit=2)
    while True:
        seen += [i["id"] for i in body["items"]]
        if not body["has_more"]:
            break
        body = pull(client, api, body["cursor"], limit=2)

    assert len(seen) == len(set(seen))
    assert set(seen) == made


def test_delta_pages_split_items_with_the_same_number(client, db_session, group, keeper, api):
    """A renamed category gives its items one number; a page may end between them (#1091)."""
    category = category_named(db_session, group, "Blechblasinstrument")
    inside = [make_inventory_item(db_session, group, f"Tuba {n}") for n in range(5)]
    for item in inside:
        item.category_id = category.id
    db_session.commit()
    cursor = settle(client, api)
    update_category(db_session, category, "Blech", category.number_prefix, None)
    db_session.commit()
    db_session.expire_all()
    assert len({item.change_seq for item in inside}) == 1

    seen: list[str] = []
    body = pull(client, api, cursor, limit=2)
    while True:
        seen += [i["id"] for i in body["items"]]
        if not body["has_more"]:
            break
        body = pull(client, api, body["cursor"], limit=2)

    assert sorted(seen) == sorted(str(item.id) for item in inside)


# --- sharing ------------------------------------------------------------------------------------


def test_shared_item_change_reaches_the_receiving_group(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """A changed item of the owner shows up in the delta of the group it is shared with."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    update_item(db_session, item, ItemValues(name="Tuba neu", number=item.number))
    db_session.commit()

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert [i["name"] for i in body["items"]] == ["Tuba neu"]
    assert body["items"][0]["shared"] is True


def test_category_change_outside_a_category_grant_deletes_it_for_the_receiver(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """When the item leaves the category a grant covers, the receiver gets it as deleted."""
    covered = category_named(db_session, group, "Blechblasinstrument")
    other = category_named(db_session, group, "Schlagwerk")
    item = make_inventory_item(db_session, group, "Tuba")
    item.category_id = covered.id
    set_grant(db_session, group, youth.id, ShareLevel.READ, covered.id)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    assert str(item.id) in item_ids(pull(client, api, url=YOUTH_URL))
    item.category_id = other.id
    db_session.commit()

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert deleted_of(body) == {("item", str(item.id))}
    assert body["items"] == []
    owner = pull(client, api, settle(client, api))
    assert owner["items"] == []


@pytest.mark.parametrize("action", ["grant", "revoke"])
def test_changing_a_grant_forces_a_full_sync_for_the_receiver(
    client, db_session, group, youth, keeper, youth_keeper, api, action
):
    """A new or removed grant makes the old cursor answer 410; the full sync shows the new state."""
    item = make_inventory_item(db_session, group, "Tuba")
    if action == "revoke":
        share = set_grant(db_session, group, youth.id, ShareLevel.READ)
        db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    if action == "grant":
        set_grant(db_session, group, youth.id, ShareLevel.READ)
    else:
        revoke_grant(db_session, share)
    db_session.commit()

    expect_expired(client, api, cursor, YOUTH_URL)

    full = pull(client, api, url=YOUTH_URL)
    assert full["full"] is True
    assert (str(item.id) in item_ids(full)) is (action == "grant")


def test_a_grant_leaves_the_cursor_of_the_owner_valid(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """Only the receiving group syncs in full, the owner keeps its cursor."""
    make_inventory_item(db_session, group, "Tuba")
    cursor = settle(client, api)
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    assert pull(client, api, cursor)["full"] is False


@pytest.mark.parametrize("change", ["module_off", "rename"])
def test_group_changes_that_alter_grants_force_a_full_sync(
    client, db_session, group, youth, keeper, youth_keeper, api, change
):
    """Switching the module off or renaming the owner makes the receiver sync in full."""
    make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    if change == "module_off":
        group.enabled_modules = [m for m in group.enabled_modules if m != "inventar"]
    else:
        group.name = "Stadtkapelle Neustadt"
    db_session.commit()

    expect_expired(client, api, cursor, YOUTH_URL)


def test_moving_an_item_deletes_it_for_the_old_group(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """Moving an item gives the old group a deletion and lets the new group list it."""
    item = make_inventory_item(db_session, group, "Tuba")
    old_cursor = settle(client, api)
    new_cursor = settle(client, api, YOUTH_URL)
    item_id = str(item.id)
    move_item(db_session, group, item, youth)
    db_session.commit()

    old = pull(client, api, old_cursor)
    new = pull(client, api, new_cursor, url=YOUTH_URL)

    assert deleted_of(old) == {("item", item_id)}
    assert old["items"] == []
    assert item_ids(new) == {item_id}
    assert new["items"][0]["shared"] is False


# --- sets ---------------------------------------------------------------------------------------


def test_main_item_is_listed_when_a_part_joins_or_leaves(client, db_session, group, keeper, api):
    """The list of parts belongs to the main item, so it comes again when a part joins or leaves."""
    parent = make_inventory_item(db_session, group, "Schlagzeug")
    part = make_inventory_item(db_session, group, "Snare")
    cursor = settle(client, api)
    add_part(db_session, parent, part)
    db_session.commit()

    joined = pull(client, api, cursor)

    assert {str(parent.id), str(part.id)} <= item_ids(joined)
    remove_part(db_session, part)
    db_session.commit()
    left = pull(client, api, joined["cursor"])
    assert str(parent.id) in item_ids(left)


def test_part_changing_its_number_brings_the_main_item_again(
    client, db_session, group, keeper, api
):
    """The main item lists its parts by number, so a renumbered part brings the main item."""
    parent = make_inventory_item(db_session, group, "Schlagzeug")
    part = make_inventory_item(db_session, group, "Snare")
    add_part(db_session, parent, part)
    db_session.commit()
    cursor = settle(client, api)
    update_item(db_session, part, ItemValues(name=part.name, number="SATZ-77"))
    db_session.commit()

    body = pull(client, api, cursor)

    assert str(parent.id) in item_ids(body)


def test_part_changing_its_category_brings_the_main_item_again(
    client, db_session, group, keeper, api
):
    """A part that changes category brings its main item, which lists the part, again."""
    category = category_named(db_session, group, "Schlagwerk")
    parent = make_inventory_item(db_session, group, "Schlagzeug")
    part = make_inventory_item(db_session, group, "Snare")
    add_part(db_session, parent, part)
    db_session.commit()
    cursor = settle(client, api)
    part.category_id = category.id
    db_session.commit()

    body = pull(client, api, cursor)

    assert str(parent.id) in item_ids(body)


def test_main_item_changing_its_category_brings_its_parts_again(
    client, db_session, group, keeper, api
):
    """Parts come again with a change of category of their main item, unrelated items do not."""
    category = category_named(db_session, group, "Schlagwerk")
    parent = make_inventory_item(db_session, group, "Schlagzeug")
    part = make_inventory_item(db_session, group, "Snare")
    other = make_inventory_item(db_session, group, "Unabhängig")
    add_part(db_session, parent, part)
    db_session.commit()
    cursor = settle(client, api)
    parent.category_id = category.id
    db_session.commit()

    body = pull(client, api, cursor)

    assert {str(parent.id), str(part.id)} <= item_ids(body)
    assert str(other.id) not in item_ids(body)


def test_main_item_changing_its_number_brings_its_parts_again(
    client, db_session, group, keeper, api
):
    """A renumbered main item brings its parts again."""
    parent = make_inventory_item(db_session, group, "Schlagzeug")
    part = make_inventory_item(db_session, group, "Snare")
    add_part(db_session, parent, part)
    db_session.commit()
    cursor = settle(client, api)
    update_item(db_session, parent, ItemValues(name=parent.name, number="HAUPT-1"))
    db_session.commit()

    body = pull(client, api, cursor)

    assert str(part.id) in item_ids(body)


# --- short links, inspection interval -----------------------------------------------------------


def test_item_getting_a_short_link_comes_again_with_its_code(
    client, db_session, group, keeper, api
):
    """An item without a code gets one when opened; the next delta lists it with short_code."""
    item = make_inventory_item(db_session, group, "Tuba")
    first = pull(client, api)
    assert first["items"][0]["short_code"] is None

    opened = client.get(f"/api/v1/g/stadt/inventory/items/{item.id}", headers=api)
    assert opened.status_code == 200, opened.text
    code = opened.json()["short_code"]
    assert code

    body = pull(client, api, first["cursor"])

    assert item_ids(body) == {str(item.id)}
    assert body["items"][0]["short_code"] == code


def test_codes_created_by_the_service_list_only_items_that_had_none(
    client, db_session, group, keeper, api
):
    """Creating codes lists the items that got a new one, an item that had one stays quiet."""
    coded = make_inventory_item(db_session, group, "Horn")
    links_for(db_session, group.id, ITEM_LINK_KIND, [coded.id], create=True)
    plain = [make_inventory_item(db_session, group, f"Flöte {n}") for n in range(2)]
    db_session.commit()
    cursor = settle(client, api)
    ids = [coded.id, *[p.id for p in plain]]
    links_for(db_session, group.id, ITEM_LINK_KIND, ids, create=True)
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(p.id) for p in plain}
    assert all(i["short_code"] for i in body["items"])


def checked_item(
    db: Session, group: Group, name: str, category: InventoryCategory
) -> InventoryItem:
    """Creates an item of a category that was inspected on a fixed day.

    :param db: Database session, committed at the end.
    :param group: Primary group.
    :param name: Name of the item.
    :param category: Its category.
    :return: The item.
    """
    item = make_inventory_item(db, group, name)
    item.category_id = category.id
    item.last_checked_on = date(2026, 1, 15)
    db.commit()
    return item


def test_category_interval_change_brings_only_its_items_with_the_new_date(
    client, db_session, group, keeper, api
):
    """A new inspection interval of a category lists its items with the new next_check_on."""
    category = category_named(db_session, group, "Blechblasinstrument")
    other = category_named(db_session, group, "Schlagwerk")
    inside = checked_item(db_session, group, "Tuba", category)
    outside = checked_item(db_session, group, "Pauke", other)
    cursor = settle(client, api)
    update_category(db_session, category, category.name, category.number_prefix, 6)
    db_session.commit()

    body = pull(client, api, cursor)

    assert item_ids(body) == {str(inside.id)}
    assert str(outside.id) not in item_ids(body)
    assert body["items"][0]["next_check_on"] == "2026-07-15"


def test_category_interval_change_reaches_the_receiver_of_a_grant(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """The group an inventory is shared with gets the items of the category after the change."""
    category = category_named(db_session, group, "Blechblasinstrument")
    other = category_named(db_session, group, "Schlagwerk")
    inside = checked_item(db_session, group, "Tuba", category)
    outside = checked_item(db_session, group, "Pauke", other)
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    update_category(db_session, category, category.name, category.number_prefix, 12)
    db_session.commit()

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert item_ids(body) == {str(inside.id)}
    assert str(outside.id) not in item_ids(body)
    assert body["items"][0]["next_check_on"] == "2027-01-15"
    assert body["categories"] == []


# --- sharing: further cases ---------------------------------------------------------------------


def test_deleting_a_shared_item_reports_it_deleted_to_the_receiver(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """The receiving group of a grant gets a deleted shared item under deleted."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    item_id = str(item.id)
    delete_item(db_session, item)
    db_session.commit()

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert deleted_of(body) == {("item", item_id)}
    assert body["items"] == []


def test_item_entering_a_granted_category_reaches_the_receiver_as_item(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """When an item moves into a category a grant covers, the receiver lists it, not deleted."""
    covered = category_named(db_session, group, "Blechblasinstrument")
    other = category_named(db_session, group, "Schlagwerk")
    item = make_inventory_item(db_session, group, "Tuba")
    item.category_id = other.id
    set_grant(db_session, group, youth.id, ShareLevel.READ, covered.id)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    assert str(item.id) not in item_ids(pull(client, api, url=YOUTH_URL))
    item.category_id = covered.id
    db_session.commit()

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert item_ids(body) == {str(item.id)}
    assert body["deleted"] == []
    assert body["items"][0]["shared"] is True


def test_group_without_grants_keeps_its_own_cursor_when_renamed(
    client, db_session, group, keeper, api
):
    """Renaming a group that shares nothing changes no item of anybody: its cursor stays valid."""
    make_inventory_item(db_session, group, "Tuba")
    cursor = settle(client, api)
    group.name = "Stadtkapelle Neustadt"
    db_session.commit()

    assert pull(client, api, cursor)["full"] is False


def test_renaming_a_sharing_group_expires_only_the_receivers_cursor(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """With a grant the new owner name reaches the receiver only through a full sync."""
    make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    owner_cursor = settle(client, api)
    receiver_cursor = settle(client, api, YOUTH_URL)
    group.name = "Stadtkapelle Neustadt"
    db_session.commit()

    assert pull(client, api, owner_cursor)["full"] is False
    expect_expired(client, api, receiver_cursor, YOUTH_URL)


# --- change during a full sync ------------------------------------------------------------------


def test_change_during_a_paged_full_sync_comes_with_the_first_delta(
    client, db_session, group, keeper, api
):
    """An item changed after page one delivered it reaches the app with the first delta."""
    for n in range(5):
        make_inventory_item(db_session, group, f"Teil {n}")
    first = pull(client, api, limit=2)
    assert first["has_more"] is True
    delivered = first["items"][0]
    changed = db_session.get(InventoryItem, uuid.UUID(delivered["id"]))
    update_item(db_session, changed, ItemValues(name="Geändert", number=changed.number))
    db_session.commit()
    body = first
    while body["has_more"]:
        body = pull(client, api, body["cursor"], limit=2)
    assert body["full"] is True

    delta = pull(client, api, body["cursor"])

    assert item_ids(delta) == {delivered["id"]}
    assert [i["name"] for i in delta["items"]] == ["Geändert"]


# --- rows of items the group no longer sees -----------------------------------------------------


def add_live_row(db: Session, group: Group, item_id: uuid.UUID) -> None:
    """Writes a live sync row for an item with the next number of the group's counter.

    Simulates a row that outlived the visibility of the item for the group.

    :param db: Database session, committed at the end.
    :param group: The group the row belongs to.
    :param item_id: The item.
    """
    db.refresh(group)
    number = group.change_seq + 1
    db.execute(update(Group).where(Group.id == group.id).values(change_seq=number))
    db.add(
        InventorySyncEntry(
            group_id=group.id, kind="item", object_id=item_id, change_seq=number, deleted=False
        )
    )
    db.commit()


def test_live_row_of_an_item_the_group_cannot_see_is_reported_deleted(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """A live row for an item outside the group's view comes under deleted, never as an item."""
    make_inventory_item(db_session, group, "Tuba")
    foreign = make_inventory_item(db_session, youth, "Nur Jugend")
    cursor = settle(client, api)
    add_live_row(db_session, group, foreign.id)

    body = pull(client, api, cursor)

    assert deleted_of(body) == {("item", str(foreign.id))}
    assert body["items"] == []


def test_stale_row_of_an_item_outside_a_category_grant_is_reported_deleted(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """A row left for an item the grant does not cover reaches the receiver as deleted."""
    covered = category_named(db_session, group, "Blechblasinstrument")
    other = category_named(db_session, group, "Schlagwerk")
    item = make_inventory_item(db_session, group, "Pauke")
    item.category_id = other.id
    set_grant(db_session, group, youth.id, ShareLevel.READ, covered.id)
    db_session.commit()
    cursor = settle(client, api, YOUTH_URL)
    add_live_row(db_session, youth, item.id)

    body = pull(client, api, cursor, url=YOUTH_URL)

    assert deleted_of(body) == {("item", str(item.id))}
    assert body["items"] == []


# --- cursors ------------------------------------------------------------------------------------


@pytest.mark.parametrize("cursor", ["kein-cursor", "e30", "!!!"])
def test_damaged_cursor_answers_410(client, db_session, group, keeper, api, cursor):
    """A cursor that is not an inventory cursor of this server answers 410 cursor_expired."""
    expect_expired(client, api, cursor)


def test_cursor_from_the_future_answers_410(client, db_session, group, keeper, api):
    """A cursor ahead of the counter of the group (e.g. from a restored database) answers 410."""
    make_inventory_item(db_session, group, "Tuba")
    now = Cursor.decode(settle(client, api))
    future = replace(now, seq=now.seq + 1000).encode()

    expect_expired(client, api, future)


def test_cursor_of_a_full_sync_from_the_future_answers_410(client, db_session, group, keeper, api):
    """The start number of a full-sync cursor is checked against the counter too."""
    now = Cursor.decode(settle(client, api))
    future = replace(
        now, mode="full", start=now.seq + 1000, kind="item", last_id=str(uuid.uuid4())
    ).encode()

    expect_expired(client, api, future)


def test_change_of_rights_expires_the_cursor(client, db_session, group, idp):
    """When a member's roles change, an old cursor answers 410: what they see may differ now."""
    user = member_with(db_session, group, ["inventar.lesen"], "Lena")
    headers = bearer(idp.token(sub=user.oidc_subject))
    make_inventory_item(db_session, group, "Tuba")
    cursor = settle(client, headers)
    membership = db_session.scalars(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    ).one()
    membership.roles.append(standard_role(db_session, group.id, BOARD_KEY))
    db_session.commit()

    expect_expired(client, headers, cursor)

    assert pull(client, headers)["full"] is True


def test_purge_removes_old_deleted_rows_and_expires_older_cursors(
    client, db_session, group, keeper, api
):
    """Deleted rows older than the retention vanish; a cursor from before them answers 410."""
    item = make_inventory_item(db_session, group, "Irrtum")
    cursor = settle(client, api)
    item_id = item.id
    delete_item(db_session, item)
    db_session.commit()
    db_session.execute(
        update(InventorySyncEntry)
        .where(InventorySyncEntry.object_id == item_id)
        .values(changed_at=InventorySyncEntry.changed_at - CHANGES_RETENTION - timedelta(days=1))
    )
    db_session.commit()

    expect_expired(client, api, cursor)

    left = db_session.scalars(
        select(InventorySyncEntry).where(InventorySyncEntry.object_id == item_id)
    ).all()
    assert left == []


def test_purge_keeps_recent_deleted_rows_and_live_rows(db_session, group):
    """Only deleted rows past the retention go; younger ones and live rows stay."""
    old_live = make_inventory_item(db_session, group, "Alt aber da")
    recent = make_inventory_item(db_session, group, "Neu weg")
    recent_id, live_id = recent.id, old_live.id
    delete_item(db_session, recent)
    db_session.commit()
    db_session.execute(
        update(InventorySyncEntry).values(
            changed_at=InventorySyncEntry.changed_at - CHANGES_RETENTION - timedelta(days=1)
        )
    )
    db_session.execute(
        update(InventorySyncEntry)
        .where(InventorySyncEntry.object_id == recent_id)
        .values(changed_at=InventorySyncEntry.changed_at + CHANGES_RETENTION)
    )
    db_session.commit()

    purge_deleted(db_session, group)
    db_session.commit()

    kept = {
        row.object_id
        for row in db_session.scalars(
            select(InventorySyncEntry).where(InventorySyncEntry.group_id == group.id)
        )
    }
    assert recent_id in kept and live_id in kept


# --- rights -------------------------------------------------------------------------------------


def test_non_member_answers_404(client, db_session, group, api):
    """Someone without membership gets 404."""
    assert client.get(URL, headers=api).status_code == 404


def test_member_without_read_permission_answers_403(client, db_session, group, api):
    """A plain member without ``inventar.lesen`` gets 403."""
    api_member(db_session, group, Role.MEMBER)

    assert client.get(URL, headers=api).status_code == 403


def test_request_without_token_answers_401(client, db_session, group):
    """Without a bearer token the endpoint answers 401."""
    assert client.get(URL).status_code == 401


def test_switched_off_module_answers_404(client, db_session, group, keeper, api):
    """A group without the module gets 404, as for the other inventory routes."""
    group.enabled_modules = [m for m in group.enabled_modules if m != "inventar"]
    db_session.commit()

    assert client.get(URL, headers=api).status_code == 404


def test_purchase_data_only_with_the_write_permission(client, db_session, group, keeper, api, idp):
    """The sync shows purchase data to a keeper and ``null`` to a reader, like the item list."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_shop = "Musikhaus Beispiel"
    db_session.commit()
    reader = member_with(db_session, group, ["inventar.lesen"], "Lena")
    reader_headers = bearer(idp.token(sub=reader.oidc_subject))

    as_keeper = pull(client, api)["items"][0]
    as_reader = pull(client, reader_headers)["items"][0]

    assert as_keeper["purchase"]["purchase_shop"] == "Musikhaus Beispiel"
    assert as_reader["purchase"] is None


def test_limit_out_of_range_answers_422(client, db_session, group, keeper, api):
    """A limit of 0 or above the maximum is refused."""
    assert client.get(URL, headers=api, params={"limit": 0}).status_code == 422
    assert client.get(URL, headers=api, params={"limit": 100000}).status_code == 422


def test_a_cursor_of_another_group_expires(
    client, db_session, group, youth, keeper, youth_keeper, api
):
    """A cursor holds for its group: one of ``stadt`` used at ``jugend`` starts over."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, youth, "Nur Jugend")
    cursor = settle(client, api)

    response = client.get(YOUTH_URL, headers=api, params={"since": cursor})

    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "cursor_expired"


def test_inventory_changes_leave_the_score_sync_working(client, db_session, group, keeper, api):
    """The change counter shared with the scores still answers a full sync after inventory edits."""
    make_inventory_item(db_session, group, "Tuba")

    response = client.get("/api/v1/g/stadt/sync", headers=api)

    assert response.status_code == 200, response.text
