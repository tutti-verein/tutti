# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages of maintenance, repairs and inspections of the inventory (#212).

Covers the list "Wartung" with its costs, the record forms of one item, the badge "In Reparatur"
and the section on the detail page, the item list filter, the inspection interval in the item
form and the categories page, and the figure "Prüfung überfällig" of the start page. The groups
are invented (Beispielstadt, Musterhausen).
"""

import csv
import io
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, inspect_item, make_group, make_inventory_item, make_user
from tests.helpers import HTMX, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.maintenance import MONTH_NAMES, MaintenanceValues, create_record
from tutti.modules.inventar.service import create_category
from tutti.modules.inventar.sharing import set_grant

BASE = "/g/beispiel/inventory"
LIST = f"{BASE}/instruments"
MAINTENANCE = f"{BASE}/maintenance"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt) with the inventory switched on.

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


def member_with(db: Session, group: Group, permissions: list[str], name: str) -> User:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: Group to join.
    :param permissions: Permission keys of the role.
    :param name: Display name.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


def other_group(db: Session, group: Group) -> Group:
    """Creates the second group of the account (Brassband Musterhausen) with the inventory on.

    :param db: Database session of the test.
    :param group: The first group.
    :return: The second group, slug ``musterhausen``.
    """
    other = make_group(db, "musterhausen", account=group.account)
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    db.commit()
    return other


def values(**changes: object) -> MaintenanceValues:
    """Builds the values of a record, an open repair unless changed.

    :param changes: Values that differ from the defaults.
    :return: The values.
    """
    base: dict[str, object] = {
        "kind": MaintenanceKind.REPAIR,
        "status": MaintenanceStatus.OPEN,
        "description": "Ventil klemmt",
        "reported_on": today(),
    }
    return MaintenanceValues(**(base | changes))  # type: ignore[arg-type]


def add_record(db: Session, item: InventoryItem, **changes: object) -> InventoryMaintenance:
    """Adds a record through the service and commits.

    :param db: Database session of the test.
    :param item: The item.
    :param changes: Values that differ from an open repair.
    :return: The record.
    """
    record = create_record(db, item, values(**changes))
    db.commit()
    return record


def item_form(item: InventoryItem, **changes: str) -> dict[str, str]:
    """Builds the filled item form as a browser sends it.

    :param item: The item to edit.
    :param changes: Values that differ.
    :return: Form data.
    """
    data = {"name": item.name, "number": item.number, "quantity": "1", "category_id": ""}
    return data | changes


def record_form(**changes: str) -> dict[str, str]:
    """Builds the filled record form.

    :param changes: Values that differ from an open repair.
    :return: Form data.
    """
    data = {
        "kind": "repair",
        "status": "open",
        "description": "Zug verbogen",
        "reported_on": today().isoformat(),
    }
    return data | changes


# --- list "Wartung" -------------------------------------------------------------------------


def test_list_shows_overdue_never_checked_and_repair_items(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Overdue, never checked and repaired items are listed, the repair with its description."""
    overdue = make_inventory_item(db_session, group, "Altsaxophon")
    overdue.check_interval_months = 12
    inspect_item(db_session, overdue)
    overdue.last_checked_on = today() - timedelta(days=400)
    never = make_inventory_item(db_session, group, "Basstrommel")
    never.check_interval_months = 6
    inspect_item(db_session, never)
    repaired = make_inventory_item(db_session, group, "Euphonium")
    add_record(
        db_session, repaired, description="Ventil klemmt", status=MaintenanceStatus.IN_PROGRESS
    )
    reported = make_inventory_item(db_session, group, "Zugposaune")
    add_record(db_session, reported, description="Zug verbogen")
    fine = make_inventory_item(db_session, group, "Piccoloflöte")
    db_session.commit()

    response = client.get(MAINTENANCE)

    assert response.status_code == 200
    assert "Altsaxophon" in response.text
    assert "überfällig" in response.text
    assert "Basstrommel" in response.text
    assert "noch nie geprüft" in response.text
    assert "Euphonium" in response.text
    assert "Ventil klemmt" in response.text
    assert "in Reparatur" in response.text
    assert "Reparatur offen" in response.text
    assert fine.name not in response.text
    assert "Nichts fällig." not in response.text


def test_list_shows_the_costs_of_the_year_by_month_and_category(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The costs of a finished record appear under its month and its category."""
    category = create_category(db_session, group, "instrument", "Blechblasinstrument", None, None)
    item = make_inventory_item(db_session, group, "Posaune")
    item.category_id = category.id
    add_record(
        db_session,
        item,
        status=MaintenanceStatus.DONE,
        done_on=today(),
        cost=Decimal("120.00"),
    )

    response = client.get(MAINTENANCE)

    assert f"{MONTH_NAMES[today().month - 1]} {today().year}" in response.text
    assert "Blechblasinstrument" in response.text
    assert "120,00 €" in response.text


def test_list_without_anything_due_shows_the_empty_state(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Without due items and repairs the page says "Nichts fällig."."""
    make_inventory_item(db_session, group, "Piccoloflöte")

    response = client.get(MAINTENANCE)

    assert response.status_code == 200
    assert "Nichts fällig." in response.text
    assert "Noch keine Kosten in diesem Jahr." in response.text


def test_list_leaves_out_items_another_group_shares(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An item of Musterhausen in repair, shared with Beispielstadt, is not listed there."""
    other = other_group(db_session, group)
    foreign = make_inventory_item(db_session, other, "Fremde Posaune")
    add_record(db_session, foreign, description="Fremder Schaden")
    set_grant(db_session, other, group.id, ShareLevel.READ)
    db_session.commit()

    response = client.get(MAINTENANCE)

    assert response.status_code == 200
    assert "Fremde Posaune" not in response.text
    assert "Nichts fällig." in response.text


def test_list_is_not_found_for_a_non_member(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Someone outside the group gets 404."""
    log_in(client, make_user(db_session, "Fremder"), settings)

    assert client.get(MAINTENANCE).status_code == 404


def test_list_is_forbidden_without_the_write_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who may only read the inventory gets 403."""
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lena"), settings)

    assert client.get(MAINTENANCE).status_code == 403


# --- records of one item --------------------------------------------------------------------


def test_new_record_form_opens(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The form for a new record opens for an own item."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.get(f"{LIST}/{item.id}/maintenance/new")

    assert response.status_code == 200
    assert 'name="description"' in response.text


def test_post_creates_the_record_and_redirects_to_the_section(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A valid form stores the record, redirects with 303 to ``#wartung`` and shows it there."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{LIST}/{item.id}/maintenance", data=record_form(), follow_redirects=False
    )

    record = db_session.query(InventoryMaintenance).filter_by(item_id=item.id).one()
    assert response.status_code == 303
    assert response.headers["location"] == f"{LIST}/{item.id}#wartung"
    assert (record.description, record.kind, record.status) == (
        "Zug verbogen",
        MaintenanceKind.REPAIR,
        MaintenanceStatus.OPEN,
    )
    detail = client.get(f"{LIST}/{item.id}")
    assert "Wartung und Reparaturen" in detail.text
    assert "Zug verbogen" in detail.text
    assert "Reparatur offen" in detail.text


def test_a_too_long_invoice_number_shows_the_error_at_the_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The field of a record is not the one of the purchase of an item (#1260)."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{LIST}/{item.id}/maintenance", data=record_form(invoice_number="1" * 201)
    )

    assert response.status_code == 400
    assert 'id="invoice_number-error"' in response.text


def test_post_with_done_status_but_no_done_day_shows_the_error_at_the_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Status "done" without a day is refused with 400 and nothing is stored."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{LIST}/{item.id}/maintenance", data=record_form(status="done", done_on="")
    )

    assert response.status_code == 400
    assert "is-invalid" in response.text
    assert db_session.query(InventoryMaintenance).filter_by(item_id=item.id).count() == 0


def test_edit_form_is_prefilled_and_post_updates_the_record(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The edit form shows the stored values, saving changes them."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_record(
        db_session, item, description="Ventil klemmt", provider="Werkstatt Beispiel"
    )
    url = f"{LIST}/{item.id}/maintenance/{record.id}"

    page = client.get(url)
    saved = client.post(
        url,
        data=record_form(description="Ventil gängig", status="done", done_on=today().isoformat()),
        follow_redirects=False,
    )

    db_session.refresh(record)
    assert page.status_code == 200
    assert "Ventil klemmt" in page.text
    assert "Werkstatt Beispiel" in page.text
    assert saved.status_code == 303
    assert saved.headers["location"] == f"{LIST}/{item.id}#wartung"
    assert record.description == "Ventil gängig"
    assert record.status == MaintenanceStatus.DONE


def test_delete_removes_the_record(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Deleting a record removes it and redirects to the item."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_record(db_session, item)

    response = client.post(
        f"{LIST}/{item.id}/maintenance/{record.id}/delete", follow_redirects=False
    )

    assert response.status_code == 303
    assert db_session.get(InventoryMaintenance, record.id) is None


def test_record_of_another_item_is_not_found_under_the_wrong_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A record of the tuba cannot be read, changed or deleted through the trumpet's path."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    trumpet = make_inventory_item(db_session, group, "Trompete")
    record = add_record(db_session, tuba)
    wrong = f"{LIST}/{trumpet.id}/maintenance/{record.id}"

    assert client.get(wrong).status_code == 404
    assert client.post(wrong, data=record_form()).status_code == 404
    assert client.post(f"{wrong}/delete").status_code == 404
    assert db_session.get(InventoryMaintenance, record.id) is not None


def test_history_part_shows_the_added_record(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The history of the item names the new record as "Wartung eingetragen"."""
    item = make_inventory_item(db_session, group, "Tuba")
    client.post(f"{LIST}/{item.id}/maintenance", data=record_form())

    response = client.get(f"{LIST}/{item.id}/history", headers=HTMX)

    assert response.status_code == 200
    assert "Wartung eingetragen" in response.text


def test_member_without_write_permission_gets_403_on_the_record_pages(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader may neither open the form nor add a record."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lena"), settings)

    assert client.get(f"{LIST}/{item.id}/maintenance/new").status_code == 403
    assert client.post(f"{LIST}/{item.id}/maintenance", data=record_form()).status_code == 403
    assert db_session.query(InventoryMaintenance).count() == 0


def test_group_with_a_grant_sees_the_repair_badge_but_not_the_records(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A group with a grant sees the repair badge, not the section, and gets 404 on the form."""
    other = other_group(db_session, group)
    item = make_inventory_item(db_session, group, "Tuba")
    add_record(db_session, item, description="Geheimer Schaden")
    set_grant(db_session, group, other.id, ShareLevel.READ)
    user = make_user(db_session, "Jana")
    add_member(db_session, other, user, Role.EDITOR)
    db_session.commit()
    log_in(client, user, settings)
    url = f"/g/musterhausen/inventory/instruments/{item.id}"

    detail = client.get(url)

    assert detail.status_code == 200
    assert "Reparatur offen" in detail.text
    assert "Wartung und Reparaturen" not in detail.text
    assert "Geheimer Schaden" not in detail.text
    assert client.get(f"{url}/maintenance/new").status_code == 404


# --- item list ------------------------------------------------------------------------------


def test_list_filter_repair_shows_only_items_in_repair_with_badge(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``status=repair`` keeps the items with an open repair; the list marks them."""
    broken = make_inventory_item(db_session, group, "Kaputtes Horn")
    make_inventory_item(db_session, group, "Ganzes Horn")
    add_record(db_session, broken)

    filtered = client.get(f"{LIST}?status=repair")
    everything = client.get(LIST)

    assert "Kaputtes Horn" in filtered.text
    assert "Ganzes Horn" not in filtered.text
    assert "Reparatur offen" in filtered.text
    assert "Ganzes Horn" in everything.text
    assert "Reparatur offen" in everything.text


# Badge by status of the repair: (statuses of the records, badge text or None) (#654)
REPAIR_BADGES = [
    pytest.param([MaintenanceStatus.OPEN], "Reparatur offen", id="open"),
    pytest.param([MaintenanceStatus.IN_PROGRESS], "In Reparatur", id="in-progress"),
    pytest.param(
        [MaintenanceStatus.OPEN, MaintenanceStatus.IN_PROGRESS], "In Reparatur", id="both"
    ),
    pytest.param([MaintenanceStatus.DONE], None, id="done"),
]


def badges_in(text: str) -> set[str]:
    """Tells which of the two repair badges a page shows.

    :param text: HTML of the page.
    :return: The badge texts found.
    """
    return {badge for badge in ("Reparatur offen", "In Reparatur") if f">{badge}</span>" in text}


@pytest.mark.parametrize(("statuses", "badge"), REPAIR_BADGES)
def test_list_and_detail_badge_follows_the_status_of_the_repair(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    statuses: list[MaintenanceStatus],
    badge: str | None,
) -> None:
    """Open says "Reparatur offen", in progress wins with "In Reparatur", done shows none (#654)."""
    item = make_inventory_item(db_session, group, "Waldhorn")
    for status in statuses:
        done_on = today() if status is MaintenanceStatus.DONE else None
        add_record(db_session, item, status=status, done_on=done_on)

    listing = client.get(LIST)
    detail = client.get(f"{LIST}/{item.id}")

    expected = {badge} if badge else set()
    assert badges_in(listing.text) == expected
    assert badges_in(detail.text) == expected


@pytest.mark.parametrize(("statuses", "badge"), REPAIR_BADGES)
def test_export_status_follows_the_status_of_the_repair(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    statuses: list[MaintenanceStatus],
    badge: str | None,
) -> None:
    """The column "Status" of the CSV tells "Reparatur offen" and "In Reparatur" apart (#654)."""
    item = make_inventory_item(db_session, group, "Waldhorn")
    for status in statuses:
        done_on = today() if status is MaintenanceStatus.DONE else None
        add_record(db_session, item, status=status, done_on=done_on)

    response = client.get(f"{BASE}/export", params={"format": "csv"})

    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))
    assert rows[0]["Status"] == (badge or "Verfügbar")


# --- interval in the item form and the categories -------------------------------------------


def test_item_form_saves_the_check_interval(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The interval of the edit form is stored on the item of a category that inspects."""
    item = make_inventory_item(db_session, group, "Tuba")
    category = inspect_item(db_session, item, intervals=(6, 12))

    response = client.post(
        f"{LIST}/{item.id}/edit",
        data=item_form(item, category_id=str(category.id), check_interval_months="6"),
        follow_redirects=False,
    )

    db_session.refresh(item)
    assert response.status_code == 303
    assert item.check_interval_months == 6


def test_item_form_refuses_an_interval_that_is_no_number(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """ "abc" as interval gives 400 with the message at the field and changes nothing."""
    item = make_inventory_item(db_session, group, "Tuba")
    category = inspect_item(db_session, item)

    response = client.post(
        f"{LIST}/{item.id}/edit",
        data=item_form(item, category_id=str(category.id), check_interval_months="abc"),
    )

    db_session.refresh(item)
    assert response.status_code == 400
    assert "Das Prüfintervall bitte in ganzen Monaten angeben." in response.text
    assert item.check_interval_months is None


def test_categories_page_sets_the_interval_of_a_category(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Adding and changing a category with ``interval=12`` stores the months on it."""
    client.post(
        f"{BASE}/categories",
        data={"area": "instrument", "name": "Leihinstrumente", "prefix": "li", "interval": "12"},
    )
    category = db_session.query(InventoryCategory).filter_by(name="Leihinstrumente").one()
    assert category.check_interval_months == 12

    response = client.post(
        f"{BASE}/categories/{category.id}",
        data={"name": "Leihinstrumente", "prefix": "LI", "interval": "24"},
        follow_redirects=False,
    )

    db_session.refresh(category)
    assert response.status_code == 303
    assert category.check_interval_months == 24


def test_categories_page_shows_the_error_of_an_invalid_interval(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A wrong interval is not stored, the page shows the message."""
    response = client.post(
        f"{BASE}/categories",
        data={"area": "instrument", "name": "Leihinstrumente", "prefix": "", "interval": "abc"},
    )

    assert "Das Prüfintervall bitte in ganzen Monaten angeben." in response.text
    assert db_session.query(InventoryCategory).filter_by(name="Leihinstrumente").count() == 0


def test_editing_a_category_without_touching_the_interval_keeps_it(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The page prefills the interval, so a rename that sends it back keeps the value."""
    category = create_category(db_session, group, "instrument", "Leihinstrumente", "LI", 9)
    db_session.commit()

    page = client.get(f"{BASE}/categories/{category.id}")
    client.post(
        f"{BASE}/categories/{category.id}",
        data={"name": "Schülerinstrumente", "prefix": "LI", "interval": "9"},
    )

    db_session.refresh(category)
    assert 'value="9"' in page.text
    assert category.name == "Schülerinstrumente"
    assert category.check_interval_months == 9


# --- start page -----------------------------------------------------------------------------


def test_overview_shows_overdue_checks_to_writers_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """ "Prüfung überfällig" is on the start page for a writer, not for a pure reader."""
    item = make_inventory_item(db_session, group, "Altsaxophon")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    item.last_checked_on = today() - timedelta(days=400)
    db_session.commit()

    writer = client.get(BASE)
    client.cookies.clear()
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lena"), settings)
    reader = client.get(BASE)

    assert writer.status_code == 200
    assert "Prüfung überfällig" in writer.text
    assert reader.status_code == 200
    assert "Prüfung überfällig" not in reader.text
