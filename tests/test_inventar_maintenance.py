# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for maintenance, repairs and inspections of inventory items (#212).

Covers the service in ``tutti.modules.inventar.maintenance`` (records, validation, history events,
the last inspection of the item, derived check states, moving an item, the repair filter, the
offline change number) and the JSON routes in ``maintenance_api.py`` below
``/api/v1/g/{slug}/inventory`` (records, due list, the new fields of items and categories, rights
and tenant isolation). Dates are computed from ``tutti.stats.daily.today``. Groups are invented
(Beispielstadt, Musterhausen).
"""

import uuid
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    inspect_item,
    list_values,
    make_group,
    make_inventory_item,
    make_user,
)
from tests.helpers import count_queries, log_in
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    ObjectEvent,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.access import READ, WRITE
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.maintenance import (
    CheckState,
    MaintenanceValues,
    add_months,
    check_states,
    costs_of_year,
    create_record,
    delete_record,
    update_record,
)
from tutti.modules.inventar.service import InventoryError, create_category
from tutti.modules.inventar.sharing import (
    ItemFilters,
    move_item,
    search_items,
    set_grant,
    visible_items,
)
from tutti.modules.inventar.stats import overview_figures, stat_snapshot

WEB = "/g/beispiel"
API = "/api/v1/g/beispiel/inventory"
YOUTH_API = "/api/v1/g/musterhausen/inventory"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The first group, which fixes the account.
    :return: The group ``musterhausen``.
    """
    created = make_group(
        db_session, "musterhausen", "Brassband Musterhausen", account=group.account
    )
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart, a member with ``inventar.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Ida Inventarwart")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("inventar",))
    return user


@pytest.fixture
def reader(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``inventar.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def values(**changes: object) -> MaintenanceValues:
    """Builds the values of an open repair, apart from the given changes.

    :param changes: Values that differ.
    :return: Values for ``create_record``.
    """
    base: dict[str, object] = {
        "kind": MaintenanceKind.REPAIR,
        "status": MaintenanceStatus.OPEN,
        "description": "Ventil klemmt",
    }
    return MaintenanceValues(**{**base, **changes})  # type: ignore[arg-type]


def done_values(kind: MaintenanceKind, done_on: date, **changes: object) -> MaintenanceValues:
    """Builds the values of a finished record.

    :param kind: Kind of the record.
    :param done_on: Day it was finished; also the day it was reported.
    :param changes: Values that differ.
    :return: Values for ``create_record``.
    """
    return values(
        kind=kind,
        status=MaintenanceStatus.DONE,
        description="Jahresprüfung",
        reported_on=done_on,
        done_on=done_on,
        **changes,
    )


def values_from(record: InventoryMaintenance, **changes: object) -> MaintenanceValues:
    """Builds the values that keep a record as it is, apart from the given changes.

    :param record: The record.
    :param changes: Values that differ.
    :return: Values for ``update_record``.
    """
    base = {
        name: getattr(record, name)
        for name in (
            "kind",
            "status",
            "description",
            "reported_on",
            "done_on",
            "result",
            "provider",
            "invoice_number",
            "cost",
            "next_due_on",
            "note",
        )
    }
    return MaintenanceValues(**{**base, **changes})


def events_of(db: Session, item: InventoryItem, event: str) -> list[ObjectEvent]:
    """Reads the stored events of one name in the history of an item.

    :param db: Database session of the test.
    :param item: The item.
    :param event: Event name, e.g. ``maintenance_added``.
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(
                ObjectEvent.kind == ITEM_KIND,
                ObjectEvent.object_id == item.id,
                ObjectEvent.event == event,
            )
            .order_by(ObjectEvent.seq)
        )
    )


def add_repair(db: Session, item: InventoryItem, status: MaintenanceStatus) -> InventoryMaintenance:
    """Adds a repair in a given status and commits.

    :param db: Database session of the test.
    :param item: The item.
    :param status: Status of the repair.
    :return: The record.
    """
    done_on = today() if status == MaintenanceStatus.DONE else None
    record = create_record(db, item, values(status=status, done_on=done_on))
    db.commit()
    return record


# --- service: create_record -------------------------------------------------------------------


def test_create_record_stores_it_and_adds_a_maintenance_added_event(
    db_session: Session, group: Group
) -> None:
    """A new record is stored with its values and the history of the item gets one event."""
    item = make_inventory_item(db_session, group, "Tuba")

    record = create_record(db_session, item, values(provider="Musik Muster", cost=Decimal("45.50")))
    db_session.commit()

    stored = db_session.get(InventoryMaintenance, record.id)
    assert stored is not None
    assert (stored.item_id, stored.group_id) == (item.id, group.id)
    assert stored.reported_on == today()
    assert stored.cost == Decimal("45.50")
    added = events_of(db_session, item, "maintenance_added")
    assert len(added) == 1
    assert added[0].group_id == group.id
    assert added[0].data["description"] == "Ventil klemmt"
    assert added[0].data["kind"] == "repair"


@pytest.mark.parametrize("kind", [MaintenanceKind.INSPECTION, MaintenanceKind.MAINTENANCE])
def test_finished_check_moves_last_checked_on_forward(
    db_session: Session, group: Group, kind: MaintenanceKind
) -> None:
    """A finished inspection or maintenance sets ``last_checked_on`` to its day."""
    item = make_inventory_item(db_session, group, "Tuba")
    done_on = today() - timedelta(days=3)

    create_record(db_session, item, done_values(kind, done_on))
    db_session.commit()

    assert item.last_checked_on == done_on


def test_finished_check_never_moves_last_checked_on_back(db_session: Session, group: Group) -> None:
    """An older finished inspection leaves a later ``last_checked_on`` as it is."""
    item = make_inventory_item(db_session, group, "Tuba")
    recent = today() - timedelta(days=2)
    item.last_checked_on = recent
    db_session.commit()

    create_record(
        db_session, item, done_values(MaintenanceKind.INSPECTION, today() - timedelta(days=40))
    )
    db_session.commit()

    assert item.last_checked_on == recent


def test_finished_repair_does_not_touch_last_checked_on(db_session: Session, group: Group) -> None:
    """A finished repair is no inspection, ``last_checked_on`` stays empty."""
    item = make_inventory_item(db_session, group, "Tuba")

    create_record(db_session, item, done_values(MaintenanceKind.REPAIR, today()))
    db_session.commit()

    assert item.last_checked_on is None


# --- service: validation ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("make_changes", "field"),
    [
        (lambda: {"description": "   "}, "description"),
        (lambda: {"reported_on": today() + timedelta(days=1)}, "reported_on"),
        (lambda: {"status": MaintenanceStatus.DONE}, "done_on"),
        (lambda: {"status": MaintenanceStatus.OPEN, "done_on": today()}, "done_on"),
        (
            lambda: {
                "status": MaintenanceStatus.DONE,
                "reported_on": today() - timedelta(days=2),
                "done_on": today() - timedelta(days=5),
            },
            "done_on",
        ),
        (lambda: {"cost": Decimal("-0.01")}, "cost"),
    ],
    ids=[
        "empty-description",
        "reported-in-future",
        "done-without-day",
        "day-without-done",
        "done-before-reported",
        "negative-cost",
    ],
)
def test_create_record_rejects_invalid_values_naming_the_field(
    db_session: Session, group: Group, make_changes: Callable[[], dict[str, object]], field: str
) -> None:
    """Each invalid value raises ``InventoryError`` for its field and stores nothing.

    The changes are built per test run, not while collecting, so a run across midnight stays valid.
    """
    item = make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(InventoryError) as raised:
        create_record(db_session, item, values(**make_changes()))

    assert raised.value.field == field
    assert db_session.scalars(select(InventoryMaintenance)).all() == []
    assert events_of(db_session, item, "maintenance_added") == []


def test_create_record_rejects_a_retired_item(db_session: Session, group: Group) -> None:
    """A retired item takes no more records."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.retired_on = today()
    db_session.commit()

    with pytest.raises(InventoryError):
        create_record(db_session, item, values())

    assert db_session.scalars(select(InventoryMaintenance)).all() == []


# --- service: update and delete ---------------------------------------------------------------


def test_update_record_records_changed_fields_with_maintenance_prefix(
    db_session: Session, group: Group
) -> None:
    """Changing status and provider records ``maintenance_changed`` with exactly those keys."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    update_record(
        db_session,
        record,
        values_from(record, status=MaintenanceStatus.IN_PROGRESS, provider="Musik Muster"),
    )
    db_session.commit()

    changed = events_of(db_session, item, "maintenance_changed")
    assert len(changed) == 1
    assert set(changed[0].data["changes"]) == {"maintenance.status", "maintenance.provider"}
    assert changed[0].data["changes"]["maintenance.status"] == ["open", "in_progress"]
    assert record.status == MaintenanceStatus.IN_PROGRESS


def test_update_record_without_changes_records_no_event(db_session: Session, group: Group) -> None:
    """Saving the same values again adds no ``maintenance_changed`` event."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    update_record(db_session, record, values_from(record))
    db_session.commit()

    assert events_of(db_session, item, "maintenance_changed") == []


def test_update_record_rejects_invalid_values(db_session: Session, group: Group) -> None:
    """Clearing the description raises an error for the field and keeps the record."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    with pytest.raises(InventoryError) as raised:
        update_record(db_session, record, values_from(record, description=""))

    assert raised.value.field == "description"


def test_delete_record_removes_it_and_records_maintenance_deleted(
    db_session: Session, group: Group
) -> None:
    """Deleting removes the record and the history keeps a ``maintenance_deleted`` event."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    record_id = record.id

    delete_record(db_session, record)
    db_session.commit()

    assert db_session.get(InventoryMaintenance, record_id) is None
    deleted = events_of(db_session, item, "maintenance_deleted")
    assert len(deleted) == 1
    assert deleted[0].data["description"] == "Ventil klemmt"


# --- service: check states --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (MaintenanceStatus.OPEN, True),
        (MaintenanceStatus.IN_PROGRESS, True),
        (MaintenanceStatus.DEFERRED, False),
        (MaintenanceStatus.DONE, False),
    ],
)
def test_repair_puts_item_in_repair_only_while_open_or_in_progress(
    db_session: Session, group: Group, status: MaintenanceStatus, expected: bool
) -> None:
    """Open and in-progress repairs mean ``in_repair``; deferred and done ones do not."""
    item = make_inventory_item(db_session, group, "Tuba")
    add_repair(db_session, item, status)

    assert check_states(db_session, [item])[item.id].in_repair is expected


def test_open_inspection_does_not_put_item_in_repair(db_session: Session, group: Group) -> None:
    """Only repairs count for ``in_repair``, not an open inspection."""
    item = make_inventory_item(db_session, group, "Tuba")
    create_record(db_session, item, values(kind=MaintenanceKind.INSPECTION))
    db_session.commit()

    assert check_states(db_session, [item])[item.id].in_repair is False


def test_interval_of_the_item_gives_next_check_day(db_session: Session, group: Group) -> None:
    """The next check is the last one plus the interval of the item."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 6
    inspect_item(db_session, item)
    item.last_checked_on = date(2026, 1, 15)
    db_session.commit()

    state = check_states(db_session, [item])[item.id]

    assert state.next_check_on == date(2026, 7, 15)
    assert state.never_checked is False


def test_interval_of_the_category_is_used_and_the_item_wins(
    db_session: Session, group: Group
) -> None:
    """Without an own interval the category's applies; an own one overrides it."""
    category = create_category(db_session, group, "instrument", "Blechblasinstrument", None, 12)
    item = make_inventory_item(db_session, group, "Tuba")
    item.category_id = category.id
    item.last_checked_on = date(2026, 1, 15)
    db_session.commit()

    from_category = check_states(db_session, [item])[item.id].next_check_on
    item.check_interval_months = 3
    inspect_item(db_session, item)
    db_session.commit()
    from_item = check_states(db_session, [item])[item.id].next_check_on

    assert from_category == date(2027, 1, 15)
    assert from_item == date(2026, 4, 15)


def test_never_checked_item_with_interval_is_due(db_session: Session, group: Group) -> None:
    """An item with an interval but no inspection is ``never_checked`` and due."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    db_session.commit()

    state = check_states(db_session, [item])[item.id]

    assert state.never_checked is True
    assert state.next_check_on is None
    assert state.due() == "due"


def test_item_without_interval_is_never_due(db_session: Session, group: Group) -> None:
    """Without interval and agreed date there is nothing to check."""
    item = make_inventory_item(db_session, group, "Tuba")

    state = check_states(db_session, [item])[item.id]

    assert (state.next_check_on, state.never_checked, state.due()) == (None, False, None)


@pytest.mark.parametrize(
    ("offset_days", "expected"),
    [(-1, "overdue"), (0, "due"), (30, "due"), (31, None)],
)
def test_due_depends_on_the_day_of_the_next_check(offset_days: int, expected: str | None) -> None:
    """Past days are overdue, up to 30 days ahead due, later days not due."""
    state = CheckState(next_check_on=today() + timedelta(days=offset_days))

    assert state.due(today()) == expected


def test_agreed_next_due_day_wins_over_the_interval(db_session: Session, group: Group) -> None:
    """The ``next_due_on`` of the latest finished inspection replaces interval arithmetic."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    db_session.commit()
    agreed = today() + timedelta(days=100)

    create_record(
        db_session,
        item,
        done_values(MaintenanceKind.INSPECTION, today() - timedelta(days=5), next_due_on=agreed),
    )
    db_session.commit()

    assert check_states(db_session, [item])[item.id].next_check_on == agreed


def test_agreed_day_is_ignored_when_last_check_was_set_by_hand_later(
    db_session: Session, group: Group
) -> None:
    """A later ``last_checked_on`` entered by hand brings back the interval."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    db_session.commit()
    create_record(
        db_session,
        item,
        done_values(
            MaintenanceKind.INSPECTION,
            today() - timedelta(days=5),
            next_due_on=today() + timedelta(days=100),
        ),
    )
    item.last_checked_on = today()
    db_session.commit()

    state = check_states(db_session, [item])[item.id]

    assert state.next_check_on == add_months(today(), 12)


def test_add_months_uses_the_end_of_a_shorter_month() -> None:
    """The 31st plus one month lands on the last day of February, also in leap years."""
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2025, 11, 30), 3) == date(2026, 2, 28)
    assert add_months(date(2025, 12, 15), 12) == date(2026, 12, 15)


# --- service: moving, filter, change number ---------------------------------------------------


def test_moving_an_item_moves_its_records_to_the_new_group(
    db_session: Session, group: Group, youth: Group
) -> None:
    """After ``move_item`` the records belong to the new primary group."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    move_item(db_session, group, item, youth)
    db_session.commit()
    db_session.refresh(record)

    assert record.group_id == youth.id


def test_repair_filter_returns_only_items_with_an_open_repair(
    db_session: Session, group: Group
) -> None:
    """``status="repair"`` lists items with an open repair, not finished or deferred ones."""
    broken = make_inventory_item(db_session, group, "Tuba")
    in_progress = make_inventory_item(db_session, group, "Horn")
    deferred = make_inventory_item(db_session, group, "Posaune")
    fine = make_inventory_item(db_session, group, "Flöte")
    add_repair(db_session, broken, MaintenanceStatus.OPEN)
    add_repair(db_session, in_progress, MaintenanceStatus.IN_PROGRESS)
    add_repair(db_session, deferred, MaintenanceStatus.DEFERRED)
    add_repair(db_session, fine, MaintenanceStatus.DONE)

    found, total = search_items(db_session, group, None, ItemFilters(status="repair"))

    assert {entry.item.id for entry in found} == {broken.id, in_progress.id}
    assert total == 2


def test_changing_a_record_gives_the_item_a_new_change_seq(
    db_session: Session, group: Group
) -> None:
    """Adding, changing and deleting a record each number the item again for the sync."""
    item = make_inventory_item(db_session, group, "Tuba")
    seqs = [item.change_seq]

    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    db_session.refresh(item)
    seqs.append(item.change_seq)
    update_record(db_session, record, values_from(record, description="Zug klemmt"))
    db_session.commit()
    db_session.refresh(item)
    seqs.append(item.change_seq)
    delete_record(db_session, record)
    db_session.commit()
    db_session.refresh(item)
    seqs.append(item.change_seq)

    assert seqs == sorted(set(seqs))
    assert len(set(seqs)) == 4


# --- API: records -----------------------------------------------------------------------------


def post_body(**changes: object) -> dict[str, object]:
    """Builds the JSON body of an open repair, apart from the given changes.

    :param changes: Values that differ.
    :return: Body for ``POST …/maintenance``.
    """
    return {"kind": "repair", "description": "Ventil klemmt", **changes}


def test_api_post_creates_a_record_and_get_lists_it(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """POST answers 201 with the record, GET lists it, the database holds it."""
    item = make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)

    created = client.post(
        f"{API}/items/{item.id}/maintenance",
        json=post_body(provider="Musik Muster", cost="12.50"),
        headers=headers,
    )
    listed = client.get(f"{API}/items/{item.id}/maintenance", headers=headers)

    assert created.status_code == 201
    body = created.json()
    assert (body["kind"], body["status"], body["item_id"]) == ("repair", "open", str(item.id))
    assert body["reported_on"] == today().isoformat()
    assert Decimal(body["cost"]) == Decimal("12.50")
    assert [entry["id"] for entry in listed.json()["items"]] == [body["id"]]
    assert db_session.get(InventoryMaintenance, uuid.UUID(body["id"])) is not None


def test_api_get_lists_open_records_first(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """An open record comes before a newer finished one."""
    item = make_inventory_item(db_session, group, "Tuba")
    open_record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    create_record(db_session, item, done_values(MaintenanceKind.INSPECTION, today()))
    db_session.commit()

    listed = client.get(f"{API}/items/{item.id}/maintenance", headers=auth(idp, keeper))

    assert listed.json()["items"][0]["id"] == str(open_record.id)
    assert len(listed.json()["items"]) == 2


@pytest.mark.parametrize(
    "make_changes",
    [
        lambda: {"description": ""},
        lambda: {"status": "done"},
        lambda: {"cost": "-1"},
        lambda: {"reported_on": (today() + timedelta(days=2)).isoformat()},
        lambda: {"kind": "nonsense"},
    ],
    ids=["empty-description", "done-without-day", "negative-cost", "future", "unknown-kind"],
)
def test_api_post_with_invalid_values_is_422_and_stores_nothing(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    make_changes: Callable[[], dict[str, object]],
) -> None:
    """Invalid values are rejected with 422 and no record is created (dates built at run time)."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{API}/items/{item.id}/maintenance",
        json=post_body(**make_changes()),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    assert db_session.scalars(select(InventoryMaintenance)).all() == []


def test_api_refuses_a_too_long_invoice_number_at_its_own_name(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """A record has no ``purchase``, so the path must not lead there (#1260)."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{API}/items/{item.id}/maintenance",
        json=post_body(invoice_number="1" * 201),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    assert [error["field"] for error in response.json()["detail"]["errors"]] == ["invoice_number"]


def test_api_patch_changes_only_sent_fields(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """PATCH with one field keeps all others of the record."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = create_record(db_session, item, values(provider="Musik Muster", note="Eilig"))
    db_session.commit()

    response = client.patch(
        f"{API}/maintenance/{record.id}", json={"status": "in_progress"}, headers=auth(idp, keeper)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "in_progress"
    assert (body["description"], body["provider"], body["note"]) == (
        "Ventil klemmt",
        "Musik Muster",
        "Eilig",
    )


def test_api_patch_can_clear_an_optional_field_with_null(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """``null`` clears an optional field such as the provider."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = create_record(db_session, item, values(provider="Musik Muster"))
    db_session.commit()

    response = client.patch(
        f"{API}/maintenance/{record.id}", json={"provider": None}, headers=auth(idp, keeper)
    )

    assert response.status_code == 200
    assert response.json()["provider"] is None


def test_api_patch_clearing_the_description_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """The description cannot be cleared; the record keeps it."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    response = client.patch(
        f"{API}/maintenance/{record.id}", json={"description": None}, headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    db_session.refresh(record)
    assert record.description == "Ventil klemmt"


def test_api_patch_with_invalid_combination_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Setting ``done_on`` on an open record is rejected."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)

    response = client.patch(
        f"{API}/maintenance/{record.id}",
        json={"done_on": today().isoformat()},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422


def test_api_delete_removes_the_record(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """DELETE answers 204 and the record is gone."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    record_id = record.id

    response = client.delete(f"{API}/maintenance/{record_id}", headers=auth(idp, keeper))

    assert response.status_code == 204
    db_session.expire_all()
    assert db_session.get(InventoryMaintenance, record_id) is None


# --- API: due list and item fields ------------------------------------------------------------


def test_api_due_list_contains_overdue_due_and_in_repair_items(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """The due list holds overdue, due and in-repair own items, in that order, not others."""
    overdue = make_inventory_item(db_session, group, "Tuba")
    overdue.check_interval_months = 1
    inspect_item(db_session, overdue)
    overdue.last_checked_on = today() - timedelta(days=90)
    soon = make_inventory_item(db_session, group, "Horn")
    soon.check_interval_months = 1
    inspect_item(db_session, soon)
    soon.last_checked_on = today() - timedelta(days=20)
    fine = make_inventory_item(db_session, group, "Posaune")
    fine.check_interval_months = 6
    inspect_item(db_session, fine)
    fine.last_checked_on = today()
    broken = make_inventory_item(db_session, group, "Flöte")
    db_session.commit()
    add_repair(db_session, broken, MaintenanceStatus.OPEN)

    response = client.get(f"{API}/maintenance", headers=auth(idp, keeper))

    assert response.status_code == 200
    entries = response.json()["items"]
    assert [(entry["item"]["id"], entry["urgency"]) for entry in entries] == [
        (str(overdue.id), "overdue"),
        (str(soon.id), "due"),
        (str(broken.id), None),
    ]
    assert entries[0]["item"]["next_check_on"] == add_months(overdue.last_checked_on, 1).isoformat()
    assert entries[2]["item"]["in_repair"] is True
    assert entries[0]["item"]["in_repair"] is False


def test_api_item_shows_repair_and_check_fields(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """``ItemOut`` carries ``in_repair``, ``next_check_on``, ``never_checked`` and the interval."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    db_session.commit()
    add_repair(db_session, item, MaintenanceStatus.IN_PROGRESS)

    body = client.get(f"{API}/items/{item.id}", headers=auth(idp, keeper)).json()

    assert body["in_repair"] is True
    assert body["never_checked"] is True
    assert body["next_check_on"] is None
    assert body["check_interval_months"] == 12


def test_api_patch_item_sets_and_keeps_the_interval(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """PATCH sets ``check_interval_months``; a PATCH without it keeps the value."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Probenraum")
    inspect_item(db_session, item, intervals=(6,))
    headers = auth(idp, keeper)

    first = client.patch(
        f"{API}/items/{item.id}", json={"check_interval_months": 6}, headers=headers
    )
    second = client.patch(
        f"{API}/items/{item.id}", json={"location": "Probenraum"}, headers=headers
    )

    assert first.json()["check_interval_months"] == 6
    assert second.json()["check_interval_months"] == 6
    assert second.json()["location"] == "Probenraum"


def test_api_category_takes_the_interval_and_patch_keeps_or_clears_it(
    client: TestClient, idp: FakeIdp, keeper: User
) -> None:
    """POST sets the interval, PATCH without the field keeps it, ``null`` clears it."""
    headers = auth(idp, keeper)

    created = client.post(
        f"{API}/categories",
        json={"area": "instrument", "name": "Blechblasinstrument", "check_interval_months": 12},
        headers=headers,
    )
    category_id = created.json()["id"]
    renamed = client.patch(
        f"{API}/categories/{category_id}", json={"name": "Blech"}, headers=headers
    )
    cleared = client.patch(
        f"{API}/categories/{category_id}", json={"check_interval_months": None}, headers=headers
    )

    assert created.status_code == 201
    assert created.json()["check_interval_months"] == 12
    assert renamed.json()["check_interval_months"] == 12
    assert cleared.json()["check_interval_months"] is None


# --- API: rights and isolation ----------------------------------------------------------------


def test_api_non_member_gets_404_everywhere(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A user outside the group sees none of the maintenance routes."""
    outsider = make_user(db_session, "Frieda Fremd")
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    headers = auth(idp, outsider)

    codes = [
        client.get(f"{API}/maintenance", headers=headers).status_code,
        client.get(f"{API}/items/{item.id}/maintenance", headers=headers).status_code,
        client.post(
            f"{API}/items/{item.id}/maintenance", json=post_body(), headers=headers
        ).status_code,
        client.patch(
            f"{API}/maintenance/{record.id}", json={"note": "x"}, headers=headers
        ).status_code,
        client.delete(f"{API}/maintenance/{record.id}", headers=headers).status_code,
    ]

    assert codes == [404] * 5
    assert len(db_session.scalars(select(InventoryMaintenance)).all()) == 1


def test_api_member_without_write_right_gets_403(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, reader: User
) -> None:
    """A member without ``inventar.schreiben`` may neither read nor change records."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    headers = auth(idp, reader)

    codes = [
        client.get(f"{API}/maintenance", headers=headers).status_code,
        client.get(f"{API}/items/{item.id}/maintenance", headers=headers).status_code,
        client.post(
            f"{API}/items/{item.id}/maintenance", json=post_body(), headers=headers
        ).status_code,
        client.patch(
            f"{API}/maintenance/{record.id}", json={"note": "x"}, headers=headers
        ).status_code,
        client.delete(f"{API}/maintenance/{record.id}", headers=headers).status_code,
    ]

    assert codes == [403] * 5
    assert len(db_session.scalars(select(InventoryMaintenance)).all()) == 1


def test_api_record_of_another_group_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, youth: Group, keeper: User
) -> None:
    """Records and items of another group answer 404 and stay unchanged."""
    foreign_item = make_inventory_item(db_session, youth, "Posaune")
    foreign = add_repair(db_session, foreign_item, MaintenanceStatus.OPEN)
    headers = auth(idp, keeper)

    patched = client.patch(
        f"{API}/maintenance/{foreign.id}", json={"status": "done"}, headers=headers
    )
    deleted = client.delete(f"{API}/maintenance/{foreign.id}", headers=headers)
    listed = client.get(f"{API}/items/{foreign_item.id}/maintenance", headers=headers)

    assert (patched.status_code, deleted.status_code, listed.status_code) == (404, 404, 404)
    db_session.refresh(foreign)
    assert foreign.status == MaintenanceStatus.OPEN


def test_api_shared_item_is_404_for_records_in_the_receiving_group(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, youth: Group
) -> None:
    """With a grant at level write the receiving group still cannot list or add records."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    jana = member_with(db_session, youth, [READ, WRITE], "Jana Jugend")
    headers = auth(idp, jana)

    listed = client.get(f"{YOUTH_API}/items/{item.id}/maintenance", headers=headers)
    posted = client.post(
        f"{YOUTH_API}/items/{item.id}/maintenance", json=post_body(), headers=headers
    )

    assert (listed.status_code, posted.status_code) == (404, 404)
    assert db_session.scalars(select(InventoryMaintenance)).all() == []


# --- costs of the year ------------------------------------------------------------------------


def test_costs_of_year_counts_finished_in_done_month_and_open_in_reported_month(
    db_session: Session, group: Group
) -> None:
    """A finished record counts in the month of ``done_on``, an open one in that of its report."""
    item = make_inventory_item(db_session, group, "Tuba")
    create_record(
        db_session,
        item,
        values(
            status=MaintenanceStatus.DONE,
            reported_on=date(2025, 1, 5),
            done_on=date(2025, 3, 10),
            cost=Decimal("100.50"),
        ),
    )
    create_record(db_session, item, values(reported_on=date(2025, 5, 2), cost=Decimal("40")))
    db_session.commit()

    months, _, total = costs_of_year(db_session, group, 2025)

    assert [(row.label, row.total, row.count) for row in months] == [
        ("März 2025", Decimal("100.50"), 1),
        ("Mai 2025", Decimal("40"), 1),
    ]
    assert total == Decimal("140.50")


def test_costs_of_year_leaves_out_other_years_other_groups_and_records_without_cost(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Only records of the year, of the group and with a cost are counted."""
    item = make_inventory_item(db_session, group, "Tuba")
    foreign = make_inventory_item(db_session, youth, "Posaune")
    kind = MaintenanceKind.INSPECTION
    create_record(db_session, item, done_values(kind, date(2025, 2, 1), cost=Decimal("10")))
    create_record(db_session, item, done_values(kind, date(2024, 2, 1), cost=Decimal("20")))
    create_record(db_session, item, done_values(kind, date(2025, 4, 1)))
    create_record(db_session, foreign, done_values(kind, date(2025, 2, 1), cost=Decimal("30")))
    db_session.commit()

    months, categories, total = costs_of_year(db_session, group, 2025)

    assert [(row.label, row.total, row.count) for row in months] == [
        ("Februar 2025", Decimal("10"), 1)
    ]
    assert [(row.label, row.total) for row in categories] == [("Ohne Kategorie", Decimal("10"))]
    assert total == Decimal("10")


def test_costs_of_year_groups_by_category_largest_first(db_session: Session, group: Group) -> None:
    """Category rows are sorted by total descending, items without category are "Ohne Kategorie"."""
    brass = create_category(db_session, group, "instrument", "Blech")
    wood = create_category(db_session, group, "instrument", "Holz")
    tuba = make_inventory_item(db_session, group, "Tuba")
    tuba.category = brass
    flute = make_inventory_item(db_session, group, "Flöte")
    flute.category = wood
    chair = make_inventory_item(db_session, group, "Stuhl")
    db_session.commit()
    kind = MaintenanceKind.REPAIR
    create_record(db_session, tuba, done_values(kind, date(2025, 2, 1), cost=Decimal("10")))
    create_record(db_session, tuba, done_values(kind, date(2025, 3, 1), cost=Decimal("15")))
    create_record(db_session, flute, done_values(kind, date(2025, 2, 1), cost=Decimal("50")))
    create_record(db_session, chair, done_values(kind, date(2025, 2, 1), cost=Decimal("30")))
    db_session.commit()

    _, categories, total = costs_of_year(db_session, group, 2025)

    assert [(row.label, row.total, row.count) for row in categories] == [
        ("Holz", Decimal("50"), 1),
        ("Ohne Kategorie", Decimal("30"), 1),
        ("Blech", Decimal("25"), 2),
    ]
    assert total == Decimal("105")


# --- figures of the start page and the statistics ---------------------------------------------


def make_check_items(db: Session, group: Group) -> None:
    """Creates one overdue, one due, one repaired and one retired item of the group.

    :param db: Database session of the test.
    :param group: The group owning the items.
    """
    overdue = make_inventory_item(db, group, "Tuba")
    overdue.check_interval_months = 12
    inspect_item(db, overdue)
    overdue.last_checked_on = add_months(today(), -14)
    due = make_inventory_item(db, group, "Horn")
    due.check_interval_months = 12
    inspect_item(db, due)
    due.last_checked_on = add_months(today(), -12) + timedelta(days=10)
    broken = make_inventory_item(db, group, "Posaune")
    add_repair(db, broken, MaintenanceStatus.OPEN)
    retired = make_inventory_item(db, group, "Alte Trompete")
    retired.check_interval_months = 12
    inspect_item(db, retired)
    retired.last_checked_on = add_months(today(), -20)
    retired.retired_on = today()
    db.commit()


def test_stat_snapshot_counts_checks_and_repairs_of_own_items_in_use(
    db_session: Session, group: Group, youth: Group
) -> None:
    """The snapshot counts overdue, due and repaired items; retired and shared ones stay out."""
    make_check_items(db_session, group)
    shared = make_inventory_item(db_session, youth, "Klarinette")
    shared.check_interval_months = 12
    inspect_item(db_session, shared)
    shared.last_checked_on = add_months(today(), -20)
    add_repair(db_session, shared, MaintenanceStatus.OPEN)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    snapshot = stat_snapshot(db_session, group)

    assert snapshot["inventar.checks_overdue"] == 1
    assert snapshot["inventar.checks_due"] == 1
    assert snapshot["inventar.repairs_open"] == 1


def test_overview_figures_carry_maintenance_counts_with_write_permission_and_path(
    db_session: Session, group: Group
) -> None:
    """Start page figures of maintenance have the counts, ``inventar.schreiben`` and the link."""
    make_check_items(db_session, group)
    item = make_inventory_item(db_session, group, "Fagott")
    create_record(
        db_session, item, done_values(MaintenanceKind.REPAIR, today(), cost=Decimal("99.60"))
    )
    db_session.commit()

    figures = {figure.key: figure for figure in overview_figures(db_session, group)}

    keys = (
        "inventar.checks_overdue",
        "inventar.checks_due",
        "inventar.repairs_open",
        "inventar.maintenance_cost_year",
    )
    assert [figures[key].value for key in keys] == [1, 1, 1, 100]
    assert {figures[key].permission for key in keys} == {"inventar.schreiben"}
    assert {figures[key].path for key in keys} == {"/inventory/maintenance"}


# --- suggestions for the company --------------------------------------------------------------


def test_provider_suggestions_come_from_own_records_only(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
) -> None:
    """``inventar.maintenance_provider`` suggests companies of the group, not of another."""
    own = make_inventory_item(db_session, group, "Tuba")
    foreign = make_inventory_item(db_session, youth, "Posaune")
    create_record(db_session, own, values(provider="Musik Muster"))
    create_record(db_session, foreign, values(provider="Musik Fremd"))
    db_session.commit()

    log_in(client, keeper, settings)
    response = client.get(f"{WEB}/suggest/inventar.maintenance_provider", params={"q": "Musik"})

    assert response.status_code == 200
    assert 'value="Musik Muster"' in response.text
    assert "Musik Fremd" not in response.text


def test_provider_suggestions_are_403_without_the_write_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who may only read the inventory gets no suggestions of companies."""
    reading = member_with(db_session, group, [READ], "Lena Leser")
    log_in(client, reading, settings)

    response = client.get(f"{WEB}/suggest/inventar.maintenance_provider", params={"q": "Musik"})

    assert response.status_code == 403


# --- api: reported_on -------------------------------------------------------------------------


def test_api_patch_clearing_reported_on_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """The reporting day cannot be cleared; the record keeps it."""
    item = make_inventory_item(db_session, group, "Tuba")
    record = add_repair(db_session, item, MaintenanceStatus.OPEN)
    reported = record.reported_on

    response = client.patch(
        f"{API}/maintenance/{record.id}", json={"reported_on": None}, headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    db_session.refresh(record)
    assert record.reported_on == reported


# --- check_states: queries do not grow with the categories (#376) ------------------------------


def test_check_states_sends_as_many_queries_for_five_categories_as_for_one(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Categories for the fallback interval are loaded at once, and every item is overdue."""
    single = create_category(db_session, group, "instrument", "Blechblasinstrumente", None, 12)
    for number in range(5):
        item = make_inventory_item(db_session, group, f"Horn {number}")
        item.category_id = single.id
        item.last_checked_on = today() - timedelta(days=400)
    for number in range(5):
        category = create_category(db_session, youth, "instrument", f"Kategorie {number}", None, 12)
        item = make_inventory_item(db_session, youth, f"Flöte {number}")
        item.category_id = category.id
        item.last_checked_on = today() - timedelta(days=400)
    db_session.commit()
    results = {}
    for name, owner in (("one", group), ("five", youth)):
        db_session.expire_all()
        items = [v.item for v in visible_items(db_session, owner, include_retired=True)]
        with count_queries(db_session.get_bind()) as statements:
            states = check_states(db_session, items)
        results[name] = (len(statements), [s.due(today()) for s in states.values()])

    assert results["one"][0] == results["five"][0]
    assert results["one"][1] == ["overdue"] * 5
    assert results["five"][1] == ["overdue"] * 5
