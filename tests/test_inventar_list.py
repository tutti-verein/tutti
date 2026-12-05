# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the sorting, filtering and malformed input of the inventory item list (#201).

The list of one area (``/g/beispiel/inventory/instruments``) sorts by every entry of ``SORTS``,
filters by category, location, origin and status, and must never answer with a server error for
broken query strings. Set-up follows ``tests/test_inventar_pages.py``.
"""

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    ItemCondition,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.service import ItemValues, create_category, create_item
from tutti.modules.inventar.sharing import SORTS, set_grant

LIST = "/g/beispiel/inventory/instruments"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    return group


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of the group.

    :param client: Test client.
    :param settings: App settings.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def order_of(text: str, names: list[str]) -> list[str]:
    """Returns the given item names in the order they appear in the page.

    :param text: HTML of the page.
    :param names: Item names that each occur in the page.
    :return: The names sorted by their first position in the text.
    """
    assert all(name in text for name in names), f"missing names in page: {names}"
    return sorted(names, key=text.index)


def category(db: Session, group: Group, name: str) -> InventoryCategory:
    """Creates a category in the instrument area.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the category.
    :return: The category.
    """
    created = create_category(db, group, "instrument", name)
    db.commit()
    return created


def fill(
    db: Session,
    item: InventoryItem,
    *,
    cat: InventoryCategory | None = None,
    location: str | None = None,
    condition: ItemCondition | None = None,
    checked: dt.date | None = None,
) -> InventoryItem:
    """Sets the sortable fields of an item and commits.

    :param db: Database session of the test.
    :param item: The item.
    :param cat: Its category.
    :param location: Where it is kept.
    :param condition: Its condition.
    :param checked: Day of the last check.
    :return: The item.
    """
    item.category_id = cat.id if cat else None
    item.location = location
    item.condition = condition
    item.last_checked_on = checked
    db.commit()
    return item


@pytest.fixture
def four_items(db_session: Session, group: Group) -> list[str]:
    """Creates four instruments whose order differs for every sort key.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The four names, to be searched in the page.
    """
    alpha = category(db_session, group, "Kategorie-Alpha")
    zeta = category(db_session, group, "Kategorie-Zeta")
    bugle = make_inventory_item(db_session, group, "Bugle", number="N-3")
    cornet = make_inventory_item(db_session, group, "Cornet", number="N-1")
    alto = make_inventory_item(db_session, group, "Alto", number="N-2")
    dulcian = make_inventory_item(db_session, group, "Dulcian", number="N-4")
    fill(
        db_session,
        bugle,
        cat=zeta,
        location="Raum B",
        condition=ItemCondition.GOOD,
        checked=dt.date(2026, 1, 1),
    )
    fill(db_session, cornet, cat=alpha, condition=ItemCondition.NEW)
    fill(
        db_session,
        alto,
        location="Raum A",
        condition=ItemCondition.DEFECTIVE,
        checked=dt.date(2025, 1, 1),
    )
    fill(
        db_session,
        dulcian,
        cat=alpha,
        location="raum a",
        condition=ItemCondition.NEEDS_REPAIR,
        checked=dt.date(2024, 1, 1),
    )
    return ["Bugle", "Cornet", "Alto", "Dulcian"]


# Expected order of the four items per sort key (ties by inventory number, empty values last
# except "checked", which puts never-checked items on top)
EXPECTED_ORDER = {
    "number": ["Cornet", "Alto", "Bugle", "Dulcian"],
    "name": ["Alto", "Bugle", "Cornet", "Dulcian"],
    "category": ["Cornet", "Dulcian", "Bugle", "Alto"],
    "condition": ["Cornet", "Bugle", "Dulcian", "Alto"],
    "location": ["Alto", "Dulcian", "Bugle", "Cornet"],
    "checked": ["Cornet", "Dulcian", "Alto", "Bugle"],
}


def test_list_offers_every_area_as_a_tab(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The list names all areas as tabs and marks its own, the sidebar has one entry (#466)."""
    page = client.get("/g/beispiel/inventory/clothing").text

    tabs = page.split('aria-label="Bereiche"', 1)[1].split("</nav>", 1)[0]
    paths = ("instruments", "clothing", "office-supplies", "technology", "event-equipment", "other")
    for path in paths:
        assert f'href="/g/beispiel/inventory/{path}"' in tabs
    assert tabs.count('aria-current="page"') == 1
    assert 'href="/g/beispiel/inventory/clothing" aria-current="page"' in tabs
    # The sidebar leads to the areas through "Bestand" only, not one entry per area
    assert '<span class="nw-side-label">Bestand</span>' in page
    assert '<span class="nw-side-label">Bekleidung</span>' not in page


def test_expected_order_covers_every_sort() -> None:
    """The table of expected orders names exactly the sorts the list offers."""
    assert set(EXPECTED_ORDER) == set(SORTS)


@pytest.mark.parametrize("sort", sorted(SORTS))
def test_list_sorts_by_every_sort_key(
    client: TestClient, keeper: User, four_items: list[str], sort: str
) -> None:
    """Each sort key lists the items in its documented order."""
    response = client.get(LIST, params={"sort": sort})

    assert response.status_code == 200
    assert order_of(response.text, four_items) == EXPECTED_ORDER[sort]


@pytest.mark.parametrize("sort", ["unbekannt", "NAME", "number; drop table", "²"])
def test_unknown_sort_falls_back_to_the_number(
    client: TestClient, keeper: User, four_items: list[str], sort: str
) -> None:
    """An unknown sort value sorts by inventory number instead of failing."""
    response = client.get(LIST, params={"sort": sort})

    assert response.status_code == 200
    assert order_of(response.text, four_items) == EXPECTED_ORDER["number"]


def test_list_filters_by_category(
    client: TestClient, db_session: Session, group: Group, keeper: User, four_items: list[str]
) -> None:
    """With a category id only the items of that category are listed."""
    alpha = db_session.query(InventoryCategory).filter_by(name="Kategorie-Alpha").one()

    text = client.get(LIST, params={"category": str(alpha.id)}).text

    assert "Cornet" in text and "Dulcian" in text
    assert "Bugle" not in text and "Alto" not in text


def test_list_filters_by_location_ignoring_case(
    client: TestClient, keeper: User, four_items: list[str]
) -> None:
    """The location filter matches whatever the case: ``raum a`` finds ``Raum A`` and ``raum a``."""
    text = client.get(LIST, params={"location": "RAUM a"}).text

    assert "Alto" in text and "Dulcian" in text
    assert "Bugle" not in text and "Cornet" not in text


def test_list_filters_by_origin_own_and_shared(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``origin=own`` hides items another group shares, ``origin=shared`` shows only those."""
    youth = make_group(db_session, "jugend", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    db_session.commit()
    make_inventory_item(db_session, group, "Eigenhorn")
    make_inventory_item(db_session, youth, "Leihposaune")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    both = client.get(LIST).text
    own = client.get(LIST, params={"origin": "own"}).text
    shared = client.get(LIST, params={"origin": "shared"}).text

    assert "Eigenhorn" in both and "Leihposaune" in both
    assert "Eigenhorn" in own and "Leihposaune" not in own
    assert "Leihposaune" in shared and "Eigenhorn" not in shared


def test_unknown_origin_shows_both(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An unknown origin value is ignored and lists own and shared items."""
    youth = make_group(db_session, "jugend", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    db_session.commit()
    make_inventory_item(db_session, group, "Eigenhorn")
    make_inventory_item(db_session, youth, "Leihposaune")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    text = client.get(LIST, params={"origin": "irgendwas"}).text

    assert "Eigenhorn" in text and "Leihposaune" in text


def test_list_filters_by_status(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Default lists items in use, ``retired`` only retired ones, ``all`` both."""
    make_inventory_item(db_session, group, "Aktivtuba")
    old = make_inventory_item(db_session, group, "Altklarinette")
    old.retired_on = dt.date(2025, 5, 1)
    db_session.commit()

    in_use = client.get(LIST).text
    retired = client.get(LIST, params={"status": "retired"}).text
    everything = client.get(LIST, params={"status": "all"}).text

    assert "Aktivtuba" in in_use and "Altklarinette" not in in_use
    assert "Altklarinette" in retired and "Aktivtuba" not in retired
    assert "Aktivtuba" in everything and "Altklarinette" in everything


@pytest.mark.parametrize(
    "params",
    [
        {"per_page": "²"},
        {"per_page": "9" * 5000},
        {"per_page": "-5"},
        {"per_page": "0"},
        {"category": "keine-uuid"},
        {"category": "9" * 5000},
        {"condition": "kaputt"},
        {"origin": "²", "status": "²", "sort": "²"},
    ],
)
def test_broken_query_values_do_not_cause_a_server_error(
    client: TestClient, db_session: Session, group: Group, keeper: User, params: dict[str, str]
) -> None:
    """Malformed filter values are ignored and the list still answers 200."""
    make_inventory_item(db_session, group, "Flügelhorn")

    response = client.get(LIST, params=params)

    assert response.status_code == 200
    assert "Flügelhorn" in response.text


def test_invalid_per_page_gives_the_default_page_size(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A page size outside ``PAGE_SIZES`` falls back to 25 per page."""
    for number in range(1, 28):
        make_inventory_item(db_session, group, f"Horn {number:02d}", number=f"IN-{number:04d}")

    text = client.get(LIST, params={"per_page": "²"}).text

    assert "IN-0025" in text and "IN-0026" not in text


@pytest.mark.parametrize("page", ["100000000000000000000", "0", "-1", "²", "abc"])
def test_out_of_range_page_is_rejected_without_server_error(
    client: TestClient, keeper: User, page: str
) -> None:
    """A page number outside ``1..MAX_PAGE`` or no number is a client error (422), never a 500."""
    response = client.get(LIST, params={"page": page})

    assert response.status_code == 422


def test_search_with_wildcards_and_backslashes_does_not_cause_a_server_error(
    client: TestClient, keeper: User
) -> None:
    """Many ``%``, ``_`` and backslashes in the search are plain text and answer 200."""
    assert client.get(LIST, params={"q": "%_\\" * 100}).status_code == 200


def test_list_offers_a_shared_category_of_the_same_name_once_per_group_and_filters_by_it(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Both "Beschallung" options are in the select, the partner's with its group name, and the
    partner's id filters to the shared item only (#364)."""
    band = make_group(db_session, "musterhausen", "Brassband Musterhausen", account=group.account)
    band.enabled_modules = [*band.enabled_modules, "inventar"]
    db_session.commit()
    foreign = create_category(db_session, band, "technology", "Beschallung")
    own = create_category(db_session, group, "technology", "Beschallung")
    create_item(
        db_session, band, "technology", ItemValues(name="Mischpult", category_id=foreign.id)
    )
    create_item(
        db_session, group, "technology", ItemValues(name="Lautsprecher", category_id=own.id)
    )
    set_grant(db_session, band, group.id, ShareLevel.READ, foreign.id)
    db_session.commit()
    path = "/g/beispiel/inventory/technology"

    page = client.get(path).text
    filtered = client.get(path, params={"category": str(foreign.id)}).text

    assert page.count(f'value="{own.id}" >Beschallung</option>') == 1
    assert page.count(f'value="{foreign.id}" >Beschallung (Brassband Musterhausen)</option>') == 1
    assert page.index(str(own.id)) < page.index(str(foreign.id))
    assert "Mischpult" in filtered and "Lautsprecher" not in filtered
