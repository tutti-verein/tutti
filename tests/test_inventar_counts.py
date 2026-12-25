# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for stocktaking ("Inventur") of the inventory, service and JSON API (#241).

Covers ``tutti.modules.inventar.counts`` (start, check off, scan, finish, retire missing, delete,
the figures of ``count_figures``, the history event ``counted``) and the routes in
``counts_api.py`` below ``/api/v1/g/{slug}/inventory/counts`` (status codes, rights, tenant
isolation). Groups and names are invented (Beispielstadt, Musterhausen).
"""

import itertools
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, inspect_item, make_group, make_inventory_item, make_user
from tests.helpers import count_queries
from tests.test_inventar_loans import put_loan
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    InventorySyncEntry,
    ItemCondition,
    ObjectEvent,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.counts import (
    SCAN_ADDED,
    SCAN_ALREADY,
    SCAN_FOUND,
    SCAN_QUANTITY,
    EntryValues,
    check_entry,
    count_figures,
    delete_count,
    entry_in_count,
    entry_state,
    finish_count,
    finished_on,
    list_entries,
    missing_entries,
    retire_missing,
    scan,
    start_count,
    summary,
)
from tutti.modules.inventar.events import numbered_together
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import InventoryConflict, InventoryError, retire_item
from tutti.modules.inventar.sharing import move_item, set_grant

API = "/api/v1/g/beispiel/inventory/counts"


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


def entry_of(count: InventoryCount, number: str) -> InventoryCountEntry:
    """Finds the entry with an inventory number.

    :param count: The count.
    :param number: Inventory number as stored.
    :return: The entry.
    """
    return next(entry for entry in count.entries if entry.number == number)


def counted_events(db: Session, item: InventoryItem) -> list[ObjectEvent]:
    """Reads the ``counted`` events of an item.

    :param db: Database session of the test.
    :param item: The item.
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(
                ObjectEvent.kind == ITEM_KIND,
                ObjectEvent.object_id == item.id,
                ObjectEvent.event == "counted",
            )
            .order_by(ObjectEvent.seq)
        )
    )


def entries_of(client: TestClient, headers: dict[str, str], count_id: str) -> list[dict]:
    """Reads the entries of a count over the API.

    :param client: Test client.
    :param headers: Token of the member.
    :param count_id: Id of the count.
    :return: The entries of the first page, by number.
    """
    answer = client.get(f"{API}/{count_id}/entries", headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


def finished_count(db: Session, group: Group, **checks: int) -> InventoryCount:
    """Starts a count of everything, checks entries by number and finishes it.

    :param db: Database session of the test.
    :param group: The group.
    :param checks: Counted quantity by inventory number; others stay unchecked.
    :return: The finished count.
    """
    count = start_count(db, group, None, None, None)
    for number, quantity in checks.items():
        check_entry(db, entry_of(count, number), EntryValues(quantity), None)
    # finish_count reloads the entries under a row lock, so pending changes must be flushed first
    db.flush()
    finish_count(db, count, None)
    db.commit()
    return count


# --- service: start_count -----------------------------------------------------------------------


def test_start_count_copies_items_with_quantity_as_target(
    db_session: Session, group: Group
) -> None:
    """Entries copy number, name and unit; single means quantity 1, target is the quantity."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=12
    )

    count = start_count(db_session, group, None, None, None)

    assert count.finished_at is None
    tuba, stands = entry_of(count, "I-1"), entry_of(count, "T-1")
    assert (tuba.name, tuba.unit, tuba.single, tuba.expected_quantity) == ("Tuba", "Stück", True, 1)
    assert (stands.name, stands.single, stands.expected_quantity) == ("Notenpulte", False, 12)
    assert tuba.counted_quantity is None


def test_start_count_filters_by_area(db_session: Session, group: Group) -> None:
    """An area limits the entries to items of that area."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Mischpult", area="technology", number="T-1")

    count = start_count(db_session, group, None, "technology", None)

    assert [entry.number for entry in count.entries] == ["T-1"]
    assert count.area == "technology"


def test_start_count_filters_by_location_ignoring_case(db_session: Session, group: Group) -> None:
    """The location matches without regard to case and blanks around it."""
    here = make_inventory_item(db_session, group, "Tuba", number="I-1")
    there = make_inventory_item(db_session, group, "Horn", number="I-2")
    here.location = "Probenraum"
    there.location = "Lager"
    db_session.commit()

    count = start_count(db_session, group, None, None, "  PROBENRAUM ")

    assert [entry.number for entry in count.entries] == ["I-1"]
    assert count.location == "PROBENRAUM"


def test_start_count_skips_retired_and_shared_items(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Retired items and items shared by another group are not counted."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    gone = make_inventory_item(db_session, group, "Horn", number="I-2")
    retire_item(db_session, gone, today(), "verkauft")
    make_inventory_item(db_session, youth, "Trompete", number="J-1")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    count = start_count(db_session, group, None, None, None)

    assert [entry.number for entry in count.entries] == ["I-1"]


def test_start_count_rejects_unknown_area(db_session: Session, group: Group) -> None:
    """An unknown area is an error at the field ``area``."""
    make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(InventoryError) as error:
        start_count(db_session, group, None, "boats", None)

    assert error.value.field == "area"


def test_start_count_rejects_nothing_to_count(db_session: Session, group: Group) -> None:
    """An empty selection is an error and creates no count."""
    make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(InventoryError):
        start_count(db_session, group, None, None, "Keller")

    assert db_session.scalars(select(InventoryCount)).all() == []


# --- service: check_entry -----------------------------------------------------------------------


def test_check_entry_stores_quantity_condition_and_note(db_session: Session, group: Group) -> None:
    """A checked entry keeps quantity, condition, remark and when it was checked."""
    make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=12)
    count = start_count(db_session, group, None, None, None)
    entry = count.entries[0]

    check_entry(db_session, entry, EntryValues(10, ItemCondition.USED, " zwei fehlen "), None)

    assert entry.counted_quantity == 10
    assert entry.condition == ItemCondition.USED
    assert entry.note == "zwei fehlen"
    assert entry.checked_at is not None


def test_check_entry_rejects_single_item_counted_twice(db_session: Session, group: Group) -> None:
    """A single item is 1 or 0, more is an error and changes nothing."""
    make_inventory_item(db_session, group, "Tuba")
    entry = start_count(db_session, group, None, None, None).entries[0]

    with pytest.raises(InventoryError):
        check_entry(db_session, entry, EntryValues(2), None)

    assert entry.counted_quantity is None


def test_check_entry_rejects_negative_quantity(db_session: Session, group: Group) -> None:
    """A negative quantity is an error."""
    make_inventory_item(db_session, group, "Notenpulte", quantity=5)
    entry = start_count(db_session, group, None, None, None).entries[0]

    with pytest.raises(InventoryError) as error:
        check_entry(db_session, entry, EntryValues(-1), None)

    assert error.value.field == "counted_quantity"


def test_check_entry_none_undoes_the_check(db_session: Session, group: Group) -> None:
    """``None`` as quantity makes the entry open again and clears who and when."""
    make_inventory_item(db_session, group, "Tuba")
    entry = start_count(db_session, group, None, None, None).entries[0]
    check_entry(db_session, entry, EntryValues(1), None)

    check_entry(db_session, entry, EntryValues(None), None)

    assert entry.counted_quantity is None
    assert entry.checked_at is None
    assert entry.checked_by_id is None


def test_check_entry_rejects_explicit_condition_when_nothing_was_found(
    db_session: Session, group: Group
) -> None:
    """An explicit condition with quantity 0 or open is an error at the field ``condition``."""
    make_inventory_item(db_session, group, "Tuba")
    entry = start_count(db_session, group, None, None, None).entries[0]

    for counted in (0, None):
        with pytest.raises(InventoryError) as error:
            check_entry(db_session, entry, EntryValues(counted, ItemCondition.GOOD), None)
        assert error.value.field == "condition"
        assert str(error.value) == "Einen Zustand gibt es nur für gefundene Gegenstände."

    assert entry.counted_quantity is None
    assert entry.condition is None


def test_check_entry_keep_condition_drops_it_when_nothing_was_found(
    db_session: Session, group: Group
) -> None:
    """With ``keep_condition`` a stored condition is dropped for a missing item, no error."""
    make_inventory_item(db_session, group, "Tuba")
    entry = start_count(db_session, group, None, None, None).entries[0]
    check_entry(db_session, entry, EntryValues(1, ItemCondition.GOOD, "laut"), None)

    check_entry(db_session, entry, EntryValues(0, keep_condition=True, keep_note=True), None)

    assert entry.counted_quantity == 0
    assert entry.condition is None
    assert entry.note == "laut"


def test_check_entry_keep_flags_keep_condition_and_note_of_a_found_item(
    db_session: Session, group: Group
) -> None:
    """With the keep flags a new result leaves condition and remark as they were."""
    make_inventory_item(db_session, group, "Tuba")
    entry = start_count(db_session, group, None, None, None).entries[0]
    check_entry(db_session, entry, EntryValues(1, ItemCondition.USED, "kratzer"), None)

    check_entry(db_session, entry, EntryValues(1, keep_condition=True, keep_note=True), None)

    assert entry.condition == ItemCondition.USED
    assert entry.note == "kratzer"


def test_check_entry_of_finished_count_is_a_conflict(db_session: Session, group: Group) -> None:
    """A finished count cannot be changed."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = finished_count(db_session, group)

    with pytest.raises(InventoryConflict):
        check_entry(db_session, count.entries[0], EntryValues(1), None)


# --- service: scan ------------------------------------------------------------------------------


def test_scan_finds_single_item_ignoring_case(db_session: Session, group: Group) -> None:
    """A single item on the list is checked off with quantity 1."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = start_count(db_session, group, None, None, None)

    entry, outcome = scan(db_session, count, " i-1 ", None)

    assert outcome == SCAN_FOUND
    assert entry.counted_quantity == 1


def test_scan_of_a_stock_asks_for_the_quantity(db_session: Session, group: Group) -> None:
    """A stock is not checked off by a scan; the answer says the quantity is missing."""
    make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=12)
    count = start_count(db_session, group, None, None, None)

    entry, outcome = scan(db_session, count, "T-1", None)

    assert outcome == SCAN_QUANTITY
    assert entry.counted_quantity is None


def test_scan_twice_answers_already_and_keeps_the_result(db_session: Session, group: Group) -> None:
    """A second scan of a found item answers ``already`` and changes nothing."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = start_count(db_session, group, None, None, None)
    scan(db_session, count, "I-1", None)
    db_session.flush()

    entry, outcome = scan(db_session, count, "I-1", None)

    assert outcome == SCAN_ALREADY
    assert entry.counted_quantity == 1


def test_scan_finds_single_item_marked_missing_before(db_session: Session, group: Group) -> None:
    """A single item marked missing is found by a scan (quantity 1)."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, count.entries[0], EntryValues(0), None)
    db_session.flush()

    entry, outcome = scan(db_session, count, "I-1", None)

    assert outcome == SCAN_FOUND
    assert entry.counted_quantity == 1


def test_scan_of_stock_marked_missing_asks_for_the_quantity(
    db_session: Session, group: Group
) -> None:
    """A stock marked missing before answers ``quantity`` again, not ``already``."""
    make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=12)
    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, count.entries[0], EntryValues(0), None)
    db_session.flush()

    _, outcome = scan(db_session, count, "T-1", None)

    assert outcome == SCAN_QUANTITY


def test_scan_adds_own_item_not_on_the_list_with_target_zero(
    db_session: Session, group: Group
) -> None:
    """An own item outside the selection joins the count with target 0 and is found."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Mischpult", area="technology", number="T-1")
    count = start_count(db_session, group, None, "instrument", None)

    entry, outcome = scan(db_session, count, "t-1", None)

    assert outcome == SCAN_ADDED
    assert (entry.expected_quantity, entry.counted_quantity) == (0, 1)
    assert not entry.listed
    assert len(count.entries) == 2


def test_scan_unknown_retired_and_foreign_numbers_give_the_same_error(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Unknown, retired and other groups' numbers are not told apart."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    gone = make_inventory_item(db_session, group, "Horn", number="I-2")
    make_inventory_item(db_session, youth, "Trompete", number="J-1")
    retire_item(db_session, gone, today(), None)
    count = start_count(db_session, group, None, None, None)
    messages = []

    for number in ("X-9", "I-2", "J-1"):
        with pytest.raises(InventoryError) as error:
            scan(db_session, count, number, None)
        messages.append(str(error.value).replace(number, "N"))

    assert len(set(messages)) == 1


def test_scan_of_empty_number_is_an_error(db_session: Session, group: Group) -> None:
    """An empty number is an error at the field ``number``."""
    make_inventory_item(db_session, group, "Tuba")
    count = start_count(db_session, group, None, None, None)

    with pytest.raises(InventoryError) as error:
        scan(db_session, count, "  ", None)

    assert error.value.field == "number"


# --- service: finish_count ----------------------------------------------------------------------


def test_finish_sets_last_checked_on_and_condition_of_found_items(
    db_session: Session, group: Group
) -> None:
    """A found item gets today as last check and the condition seen."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, count.entries[0], EntryValues(1, ItemCondition.NEEDS_REPAIR), None)
    db_session.flush()

    finish_count(db_session, count, None)

    assert item.last_checked_on == today()
    assert item.condition == ItemCondition.NEEDS_REPAIR
    assert count.finished_at is not None


def test_finish_keeps_last_checked_on_of_item_with_interval(
    db_session: Session, group: Group
) -> None:
    """An item with its own inspection interval is not inspected by a count."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    item.check_interval_months = 12
    inspect_item(db_session, item)
    db_session.commit()

    finished_count(db_session, group, **{"I-1": 1})

    assert item.last_checked_on is None


def test_finish_keeps_last_checked_on_of_item_with_category_interval(
    db_session: Session, group: Group
) -> None:
    """An interval inherited from the category counts as well; the condition is still taken."""
    category = InventoryCategory(
        id=uuid.uuid4(),
        group_id=group.id,
        area="instrument",
        name="Blech",
        number_prefix="B",
        check_interval_months=6,
        check_intervals=[6],
    )
    db_session.add(category)
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    old = today() - timedelta(days=100)
    item.category = category
    item.last_checked_on = old
    db_session.commit()
    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, count.entries[0], EntryValues(1, ItemCondition.USED), None)
    db_session.flush()

    finish_count(db_session, count, None)

    assert item.last_checked_on == old
    assert item.condition == ItemCondition.USED


def test_finish_keeps_last_checked_on_of_inspected_item_without_interval(
    db_session: Session, group: Group
) -> None:
    """A category with kinds of inspection but no interval still inspects its items (#488)."""
    item = make_inventory_item(db_session, group, "Verstärker", number="I-1")
    inspect_item(db_session, item, intervals=(), kinds=("Elektroprüfung",))
    assert item.check_interval_months is None
    assert item.category.check_intervals == []

    finished_count(db_session, group, **{"I-1": 1})

    assert item.last_checked_on is None


def test_finish_sets_last_checked_on_of_item_whose_category_does_not_inspect(
    db_session: Session, group: Group
) -> None:
    """An old interval of an item outside inspection does not stop the count (#488)."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    # An interval from before #488, left on an item without category
    item.check_interval_months = 12
    db_session.commit()

    finished_count(db_session, group, **{"I-1": 1})

    assert item.last_checked_on == today()


def test_finish_does_not_move_last_checked_on_back(db_session: Session, group: Group) -> None:
    """A later "zuletzt geprüft" stays as it is."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    later = today() + timedelta(days=5)
    item.last_checked_on = later
    db_session.commit()

    finished_count(db_session, group, **{"I-1": 1})

    assert item.last_checked_on == later


def test_finish_adopts_quantity_only_when_asked(db_session: Session, group: Group) -> None:
    """The counted quantity replaces the stock only with ``adopt_quantities``."""
    kept = make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=12)
    taken = make_inventory_item(db_session, group, "Kabel", number="T-2", quantity=20)
    for adopt, number in ((False, "T-1"), (True, "T-2")):
        count = start_count(db_session, group, None, None, None)
        check_entry(db_session, entry_of(count, number), EntryValues(7), None)
        db_session.flush()
        finish_count(db_session, count, None, adopt_quantities=adopt)

    assert (kept.quantity, taken.quantity) == (12, 7)


def test_finish_leaves_missing_and_unchecked_items_alone(db_session: Session, group: Group) -> None:
    """Missing and unchecked entries change neither check day nor condition."""
    lost = make_inventory_item(db_session, group, "Tuba", number="I-1")
    open_ = make_inventory_item(db_session, group, "Horn", number="I-2")

    finished_count(db_session, group, **{"I-1": 0})

    for item in (lost, open_):
        assert item.last_checked_on is None
        assert item.condition is None
        assert item.retired_on is None


def test_finish_writes_counted_event_for_checked_entries_only(
    db_session: Session, group: Group
) -> None:
    """Every checked item gets a ``counted`` event with the result; unchecked ones get none."""
    found = make_inventory_item(db_session, group, "Tuba", number="I-1")
    lost = make_inventory_item(db_session, group, "Horn", number="I-2")
    unchecked = make_inventory_item(db_session, group, "Posaune", number="I-3")

    finished_count(db_session, group, **{"I-1": 1, "I-2": 0})

    assert [(e.data["counted"], e.data["single"]) for e in counted_events(db_session, found)] == [
        (1, True)
    ]
    assert [e.data["counted"] for e in counted_events(db_session, lost)] == [0]
    assert counted_events(db_session, unchecked) == []


def test_finish_skips_item_moved_or_retired_meanwhile(
    db_session: Session, group: Group, youth: Group
) -> None:
    """An item that left the group or was retired during the count is not touched."""
    moved = make_inventory_item(db_session, group, "Tuba", number="I-1")
    retired = make_inventory_item(db_session, group, "Horn", number="I-2")
    count = start_count(db_session, group, None, None, None)
    for entry in count.entries:
        check_entry(db_session, entry, EntryValues(1), None)
    db_session.flush()
    move_item(db_session, group, moved, youth)
    retire_item(db_session, retired, today(), None)

    finish_count(db_session, count, None)

    assert moved.last_checked_on is None
    assert retired.last_checked_on is None
    assert counted_events(db_session, moved) == []
    assert counted_events(db_session, retired) == []


def test_finish_twice_is_a_conflict(db_session: Session, group: Group) -> None:
    """A finished count cannot be finished again."""
    make_inventory_item(db_session, group, "Tuba")
    count = finished_count(db_session, group)

    with pytest.raises(InventoryConflict):
        finish_count(db_session, count, None)


# --- service: retire_missing --------------------------------------------------------------------


def test_retire_missing_retires_with_reason(db_session: Session, group: Group) -> None:
    """Missing items are retired with the reason of the count; found ones stay."""
    lost = make_inventory_item(db_session, group, "Tuba", number="I-1")
    found = make_inventory_item(db_session, group, "Horn", number="I-2")
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 1})

    retired, problems = retire_missing(db_session, count)

    assert [entry.number for entry in retired] == ["I-1"]
    assert problems == []
    assert lost.retired_on is not None
    assert lost.retired_reason is not None
    # Key and ISO day, the page writes the sentence in the language of the reader (#586)
    assert lost.retired_reason == f"inventory-count:{(finished_on(count) or today()).isoformat()}"
    assert found.retired_on is None


def test_retire_missing_before_finish_is_refused(db_session: Session, group: Group) -> None:
    """While the count is open nothing can be retired."""
    item = make_inventory_item(db_session, group, "Tuba")
    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, count.entries[0], EntryValues(0), None)

    with pytest.raises(InventoryError):
        retire_missing(db_session, count)

    assert item.retired_on is None


def test_retire_missing_leaves_issued_item_as_problem(db_session: Session, group: Group) -> None:
    """An item with an open loan is not retired and ends up in the problems."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = finished_count(db_session, group, **{"I-1": 0})
    put_loan(db_session, group, item)

    retired, problems = retire_missing(db_session, count)

    assert retired == []
    assert [problem.entry.number for problem in problems] == ["I-1"]
    assert item.retired_on is None


def test_retire_missing_unknown_entry_id_is_an_error(db_session: Session, group: Group) -> None:
    """An id that is no missing entry of the count is an error and retires nothing."""
    lost = make_inventory_item(db_session, group, "Tuba", number="I-1")
    found = make_inventory_item(db_session, group, "Horn", number="I-2")
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 1})

    with pytest.raises(InventoryError):
        retire_missing(db_session, count, {entry_of(count, "I-2").id})
    with pytest.raises(InventoryError):
        retire_missing(db_session, count, {uuid.uuid4()})

    assert lost.retired_on is None
    assert found.retired_on is None


def test_missing_entries_skips_retired_items(db_session: Session, group: Group) -> None:
    """Items retired after the count no longer show up as missing."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    gone = make_inventory_item(db_session, group, "Horn", number="I-2")
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 0})

    retire_item(db_session, gone, today(), None)

    assert [entry.number for entry in missing_entries(db_session, count)] == ["I-1"]


def test_missing_entries_skips_moved_items(db_session: Session, group: Group, youth: Group) -> None:
    """Items moved to another group no longer show up as missing."""
    moved = make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = finished_count(db_session, group, **{"I-1": 0})

    move_item(db_session, group, moved, youth)

    assert missing_entries(db_session, count) == []


# --- service: delete_count and figures ----------------------------------------------------------


def test_delete_count_removes_open_count_and_refuses_finished(
    db_session: Session, group: Group
) -> None:
    """Only an open count can be deleted."""
    make_inventory_item(db_session, group, "Tuba")
    open_count = start_count(db_session, group, None, None, None)
    delete_count(db_session, open_count)
    done = finished_count(db_session, group)

    with pytest.raises(InventoryConflict):
        delete_count(db_session, done)

    assert db_session.scalars(select(InventoryCount.id)).all() == [done.id]


def test_count_figures_open_finished_and_missing(db_session: Session, group: Group) -> None:
    """The figures count open counts, counts finished this year and unretired missing items."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    assert count_figures(db_session, group) == {
        "inventar.counts_open": 0,
        "inventar.counts_finished_year": 0,
        "inventar.count_missing": 0,
    }
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 1})
    start_count(db_session, group, None, None, None)

    figures = count_figures(db_session, group)

    assert figures == {
        "inventar.counts_open": 1,
        "inventar.counts_finished_year": 1,
        "inventar.count_missing": 1,
    }
    retire_missing(db_session, count)
    assert count_figures(db_session, group)["inventar.count_missing"] == 0


def test_count_figures_ignores_item_found_by_a_later_count(
    db_session: Session, group: Group
) -> None:
    """An item missed once but found by a later finished count is not missing any more."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    finished_count(db_session, group, **{"I-1": 0})
    assert count_figures(db_session, group)["inventar.count_missing"] == 1

    finished_count(db_session, group, **{"I-1": 1})

    assert count_figures(db_session, group)["inventar.count_missing"] == 0


# --- API ----------------------------------------------------------------------------------------


def test_api_post_creates_count_with_entries(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """POST starts a count (201) with its entries; it shows up in the list and by id."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    headers = auth(idp, keeper)

    created = client.post(API, json={"location": None, "note": "Jahresinventur"}, headers=headers)

    assert created.status_code == 201
    body = created.json()
    assert body["note"] == "Jahresinventur"
    assert body["scope"] == "Gesamtes Inventar"
    assert [
        (e["number"], e["expected_quantity"], e["state"])
        for e in entries_of(client, headers, body["id"])
    ] == [("I-1", 1, "open")]
    listed = client.get(API, headers=headers).json()["items"]
    assert [c["id"] for c in listed] == [body["id"]]
    assert listed[0]["summary"]["total"] == 1
    assert client.get(f"{API}/{body['id']}", headers=headers).json()["id"] == body["id"]


def test_api_post_with_nothing_to_count_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """An empty selection answers 422 and creates no count."""
    response = client.post(API, json={}, headers=auth(idp, keeper))

    assert response.status_code == 422
    assert db_session.scalars(select(InventoryCount)).all() == []


def test_api_delete_open_is_204_and_finished_is_409(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """An open count is deleted (204), a finished one is refused (409) and stays."""
    make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)
    open_id = client.post(API, json={}, headers=headers).json()["id"]
    done_id = client.post(API, json={}, headers=headers).json()["id"]
    client.post(f"{API}/{done_id}/finish", headers=headers)

    deleted = client.delete(f"{API}/{open_id}", headers=headers)
    refused = client.delete(f"{API}/{done_id}", headers=headers)

    assert (deleted.status_code, refused.status_code) == (204, 409)
    assert client.get(f"{API}/{open_id}", headers=headers).status_code == 404
    assert client.get(f"{API}/{done_id}", headers=headers).status_code == 200


def test_api_patch_entry_changes_only_sent_fields(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """PATCH keeps quantity and condition when only the note is sent."""
    make_inventory_item(db_session, group, "Notenpulte", quantity=12)
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    url = f"{API}/{count['id']}/entries/{entries_of(client, headers, count['id'])[0]['id']}"
    first = client.patch(url, json={"counted_quantity": 10, "condition": "used"}, headers=headers)

    second = client.patch(url, json={"note": "zwei defekt"}, headers=headers)

    assert first.status_code == 200
    assert second.json()["counted_quantity"] == 10
    assert second.json()["condition"] == "used"
    assert second.json()["note"] == "zwei defekt"
    assert second.json()["state"] == "deviation"
    undone = client.patch(url, json={"counted_quantity": None}, headers=headers).json()
    assert (undone["counted_quantity"], undone["state"]) == (None, "open")


def test_api_patch_condition_for_missing_entry_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """A condition for an entry marked missing is refused and stores nothing."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    url = f"{API}/{count['id']}/entries/{entries_of(client, headers, count['id'])[0]['id']}"

    response = client.patch(url, json={"counted_quantity": 0, "condition": "used"}, headers=headers)

    assert response.status_code == 422
    after = entries_of(client, headers, count["id"])[0]
    assert (after["counted_quantity"], after["condition"]) == (None, None)


def test_api_patch_entry_single_item_more_than_one_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """A single item counted twice answers 422."""
    make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()

    response = client.patch(
        f"{API}/{count['id']}/entries/{entries_of(client, headers, count['id'])[0]['id']}",
        json={"counted_quantity": 2},
        headers=headers,
    )

    assert response.status_code == 422


def test_api_patch_entry_of_finished_count_is_409(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """A finished count answers 409 to a change."""
    make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    client.post(f"{API}/{count['id']}/finish", headers=headers)

    response = client.patch(
        f"{API}/{count['id']}/entries/{entries_of(client, headers, count['id'])[0]['id']}",
        json={"counted_quantity": 1},
        headers=headers,
    )

    assert response.status_code == 409


def test_api_scan_reports_outcome(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Scan answers found, then already; an unknown number is 422."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    url = f"{API}/{count['id']}/scan"

    first = client.post(url, json={"inventory_number": "i-1"}, headers=headers)
    second = client.post(url, json={"inventory_number": "I-1"}, headers=headers)
    unknown = client.post(url, json={"inventory_number": "Z-9"}, headers=headers)

    assert first.json()["outcome"] == "found"
    assert first.json()["entry"]["counted_quantity"] == 1
    assert second.json()["outcome"] == "already"
    assert unknown.status_code == 422


def test_api_finish_without_and_with_body(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Finish works without a body (quantities kept) and with ``adopt_quantities``."""
    kept = make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=12)
    taken = make_inventory_item(db_session, group, "Kabel", number="T-2", quantity=20)
    headers = auth(idp, keeper)
    for number, body in (("T-1", None), ("T-2", {"adopt_quantities": True})):
        count = client.post(API, json={"location": None}, headers=headers).json()
        entry = next(e for e in entries_of(client, headers, count["id"]) if e["number"] == number)
        client.patch(
            f"{API}/{count['id']}/entries/{entry['id']}",
            json={"counted_quantity": 7},
            headers=headers,
        )
        response = client.post(f"{API}/{count['id']}/finish", json=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["finished_at"] is not None

    db_session.expire_all()
    assert (kept.quantity, taken.quantity) == (12, 7)


def test_api_finish_twice_is_409(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Finishing a finished count answers 409."""
    make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    client.post(f"{API}/{count['id']}/finish", headers=headers)

    assert client.post(f"{API}/{count['id']}/finish", headers=headers).status_code == 409


def test_api_retire_without_body_and_with_entry_ids(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Retire takes all missing entries without a body, or only the listed ones."""
    first = make_inventory_item(db_session, group, "Tuba", number="I-1")
    second = make_inventory_item(db_session, group, "Horn", number="I-2")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    entries = entries_of(client, headers, count["id"])
    for entry in entries:
        client.patch(
            f"{API}/{count['id']}/entries/{entry['id']}",
            json={"counted_quantity": 0},
            headers=headers,
        )
    early = client.post(f"{API}/{count['id']}/retire", headers=headers)
    client.post(f"{API}/{count['id']}/finish", headers=headers)
    only = next(e["id"] for e in entries if e["number"] == "I-1")

    partial = client.post(
        f"{API}/{count['id']}/retire", json={"entry_ids": [only]}, headers=headers
    )
    rest = client.post(f"{API}/{count['id']}/retire", headers=headers)
    bad = client.post(
        f"{API}/{count['id']}/retire", json={"entry_ids": [str(uuid.uuid4())]}, headers=headers
    )

    assert early.status_code == 409
    assert partial.json() == {"retired": [only], "problems": []}
    assert len(rest.json()["retired"]) == 1
    assert bad.status_code == 422
    db_session.expire_all()
    assert first.retired_on is not None
    assert second.retired_on is not None


def test_api_member_without_write_right_gets_403(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, reader: User
) -> None:
    """A member without ``inventar.schreiben`` may use none of the routes."""
    make_inventory_item(db_session, group, "Tuba")
    count = start_count(db_session, group, None, None, None)
    db_session.commit()
    base = f"{API}/{count.id}"
    headers = auth(idp, reader)

    codes = [
        client.get(API, headers=headers).status_code,
        client.post(API, json={}, headers=headers).status_code,
        client.get(base, headers=headers).status_code,
        client.get(f"{base}/entries", headers=headers).status_code,
        client.get(f"{base}/entries/{count.entries[0].id}", headers=headers).status_code,
        client.delete(base, headers=headers).status_code,
        client.patch(f"{base}/entries/{count.entries[0].id}", json={}, headers=headers).status_code,
        client.post(f"{base}/scan", json={"inventory_number": "x"}, headers=headers).status_code,
        client.post(f"{base}/finish", headers=headers).status_code,
        client.post(f"{base}/retire", headers=headers).status_code,
    ]

    assert codes == [403] * 10
    assert count.finished_at is None


def test_api_non_member_gets_404_everywhere(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A user outside the group sees none of the routes."""
    outsider = make_user(db_session, "Frieda Fremd")
    make_inventory_item(db_session, group, "Tuba")
    count = start_count(db_session, group, None, None, None)
    db_session.commit()
    base = f"{API}/{count.id}"
    headers = auth(idp, outsider)

    codes = [
        client.get(API, headers=headers).status_code,
        client.post(API, json={}, headers=headers).status_code,
        client.get(base, headers=headers).status_code,
        client.get(f"{base}/entries", headers=headers).status_code,
        client.delete(base, headers=headers).status_code,
        client.post(f"{base}/finish", headers=headers).status_code,
    ]

    assert codes == [404] * 6
    assert db_session.get(InventoryCount, count.id) is not None


def test_api_count_of_another_group_is_404(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
) -> None:
    """A count of another group answers 404 on every route and stays unchanged."""
    make_inventory_item(db_session, youth, "Trompete")
    foreign = start_count(db_session, youth, None, None, None)
    db_session.commit()
    base = f"{API}/{foreign.id}"
    headers = auth(idp, keeper)

    codes = [
        client.get(base, headers=headers).status_code,
        client.get(f"{base}/entries", headers=headers).status_code,
        client.get(f"{base}/entries/{foreign.entries[0].id}", headers=headers).status_code,
        client.delete(base, headers=headers).status_code,
        client.patch(
            f"{base}/entries/{foreign.entries[0].id}", json={"counted_quantity": 1}, headers=headers
        ).status_code,
        client.post(f"{base}/scan", json={"inventory_number": "x"}, headers=headers).status_code,
        client.post(f"{base}/finish", headers=headers).status_code,
        client.post(f"{base}/retire", headers=headers).status_code,
    ]

    assert codes == [404] * 8
    assert client.get(API, headers=headers).json()["items"] == []
    db_session.expire_all()
    assert foreign.finished_at is None
    assert foreign.entries[0].counted_quantity is None


def test_api_entry_of_another_count_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """An entry id of a different count answers 404 and the entry stays unchecked."""
    make_inventory_item(db_session, group, "Tuba")
    headers = auth(idp, keeper)
    one = client.post(API, json={}, headers=headers).json()
    two = client.post(API, json={}, headers=headers).json()
    foreign = entries_of(client, headers, two["id"])[0]["id"]

    response = client.patch(
        f"{API}/{one['id']}/entries/{foreign}", json={"counted_quantity": 1}, headers=headers
    )

    assert response.status_code == 404
    assert client.get(f"{API}/{one['id']}/entries/{foreign}", headers=headers).status_code == 404
    still = client.get(f"{API}/{two['id']}/entries/{foreign}", headers=headers)
    assert still.json()["counted_quantity"] is None


def test_api_entries_come_in_pages_and_by_state_or_number(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Entries are listed page by page, filtered by state or number; the count has only figures."""
    for number in range(1, 6):
        make_inventory_item(db_session, group, f"Pult {number}", number=f"T-{number}")
    headers = auth(idp, keeper)
    count = client.post(API, json={}, headers=headers).json()
    base = f"{API}/{count['id']}"
    for number in ("T-2", "T-4"):
        client.post(f"{base}/scan", json={"inventory_number": number}, headers=headers)

    def numbers(**params: object) -> tuple[list[str], int]:
        """Reads the numbers of one page and the total."""
        body = client.get(f"{base}/entries", params=params, headers=headers).json()
        return [entry["number"] for entry in body["items"]], body["total"]

    assert "entries" not in client.get(base, headers=headers).json()
    assert numbers(per_page=2) == (["T-1", "T-2"], 5)
    assert numbers(per_page=2, page=3) == (["T-5"], 5)
    assert numbers(per_page=2, page=4) == ([], 5)
    assert numbers(state="open") == (["T-1", "T-3", "T-5"], 3)
    assert numbers(state="found", per_page=1, page=2) == (["T-4"], 2)
    assert numbers(inventory_number="t-3") == (["T-3"], 1)
    assert numbers(inventory_number="T-9") == ([], 0)
    wrong = client.get(f"{base}/entries", params={"state": "lost"}, headers=headers)
    assert wrong.status_code == 422


def test_entry_in_count_raises_lookup_error_for_foreign_entry(
    db_session: Session, group: Group
) -> None:
    """``entry_in_count`` only finds entries of the given count."""
    make_inventory_item(db_session, group, "Tuba")
    one = start_count(db_session, group, None, None, None)
    two = start_count(db_session, group, None, None, None)

    with pytest.raises(LookupError):
        entry_in_count(db_session, one, two.entries[0].id)


# --- count_figures: queries do not grow with the counts (#376) ---------------------------------


def test_count_figures_sends_as_many_queries_for_three_finished_counts_as_for_one(
    db_session: Session, group: Group
) -> None:
    """The results of all finished counts come in one query, and a later find clears the miss."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    finished_count(db_session, group, **{"I-1": 0, "I-2": 1})
    # Fresh objects, so the entries are not already in the session from creating the counts
    db_session.expire_all()
    with count_queries(db_session.get_bind()) as one:
        figures_one = count_figures(db_session, group)
    finished_count(db_session, group, **{"I-1": 0, "I-2": 1})
    finished_count(db_session, group, **{"I-1": 0, "I-2": 1})
    # Fresh objects, so the entries are not already in the session from creating the counts
    db_session.expire_all()
    with count_queries(db_session.get_bind()) as three:
        figures_three = count_figures(db_session, group)
    finished_count(db_session, group, **{"I-1": 1, "I-2": 1})

    assert len(one) == len(three)
    assert figures_one["inventar.counts_finished_year"] == 1
    assert figures_three["inventar.counts_finished_year"] == 3
    assert figures_one["inventar.count_missing"] == figures_three["inventar.count_missing"] == 1
    assert count_figures(db_session, group)["inventar.count_missing"] == 0


# --- Large counts (#1076) -----------------------------------------------------------------------


def test_filters_and_figures_in_sql_follow_the_state_of_each_entry(
    db_session: Session, group: Group
) -> None:
    """``shown_entries`` and ``summary`` agree with ``entry_state`` for every kind of entry."""
    count = InventoryCount(id=uuid.uuid4(), group_id=group.id)
    kinds = itertools.product(
        [True, False], [True, False], [0, 1, 5], [None, 0, 1, 5], [None, 0, 1, 5]
    )
    for index, (listed, single, expected, shelf, counted) in enumerate(kinds):
        count.entries.append(
            InventoryCountEntry(
                id=uuid.uuid4(),
                number=f"T-{index:03}",
                name="Pult",
                unit="Stück",
                single=single,
                listed=listed,
                expected_quantity=expected,
                shelf_quantity=shelf,
                counted_quantity=counted,
            )
        )
    db_session.add(count)
    db_session.flush()
    states = {entry.number: entry_state(entry) for entry in count.entries}
    wanted = {
        "all": {"open", "found", "missing", "deviation"},
        "open": {"open"},
        "found": {"found", "deviation"},
        "missing": {"missing"},
        "deviation": {"missing", "deviation"},
    }

    for shown, allowed in wanted.items():
        rows, total = list_entries(db_session, count, shown, limit=200)
        expected_numbers = [number for number, state in states.items() if state in allowed]
        assert [entry.number for entry in rows] == expected_numbers, shown
        assert total == len(expected_numbers) > 0

    figures = summary(db_session, count)
    values = list(states.values())
    assert figures.total == len(values) == 192
    assert figures.unchecked == values.count("open")
    assert figures.found == values.count("found") + values.count("deviation")
    assert figures.missing == values.count("missing")
    assert figures.deviations == values.count("missing") + values.count("deviation")
    assert figures.added == 96
    assert figures.stocks == 96


def test_finishing_sends_as_many_statements_for_many_items_as_for_few(
    db_session: Session, group: Group
) -> None:
    """Results go out in one flush: the statements do not grow with the items."""

    def statements(size: int) -> int:
        """Finishes a count of as many items as asked and counts the statements."""
        for index in range(size):
            item = make_inventory_item(db_session, group, "Pult", number=f"P{size}-{index:02}")
            # Every other one was looked at today: only its condition changes
            item.last_checked_on = today() if index % 2 else None
        count = start_count(db_session, group, None, None, None)
        for entry in count.entries:
            check_entry(db_session, entry, EntryValues(1, ItemCondition.USED), None)
        db_session.commit()
        db_session.expunge_all()
        count = db_session.get(InventoryCount, count.id)
        assert count is not None
        with count_queries(db_session.get_bind()) as sent:
            finish_count(db_session, count, None)
        db_session.commit()
        return len(sent)

    few = statements(3)

    assert statements(30) == few


def test_retiring_sends_as_many_statements_for_many_items_as_for_few(
    db_session: Session, group: Group
) -> None:
    """Missing items are locked, checked, written and anonymised together."""

    def statements(size: int) -> int:
        """Retires as many missing items as asked and counts the statements."""
        for index in range(size):
            make_inventory_item(db_session, group, "Pult", number=f"M{size}-{index:02}")
        count = start_count(db_session, group, None, None, None)
        for entry in count.entries:
            check_entry(db_session, entry, EntryValues(0), None)
        finish_count(db_session, count, None)
        db_session.commit()
        db_session.expunge_all()
        count = db_session.get(InventoryCount, count.id)
        assert count is not None
        with count_queries(db_session.get_bind()) as sent:
            retired, problems = retire_missing(db_session, count)
        db_session.commit()
        assert (len(retired), problems) == (size, [])
        return len(sent)

    few = statements(3)

    assert statements(30) == few


def test_numbering_together_copes_with_a_second_block_and_items_that_leave(
    db_session: Session, group: Group
) -> None:
    """The inner block leaves the numbers to the outer one; a deleted item needs none."""
    kept = make_inventory_item(db_session, group, "Tuba", number="I-1")
    gone = make_inventory_item(db_session, group, "Horn", number="I-2")
    moved = make_inventory_item(db_session, group, "Pult", number="I-3")
    category = InventoryCategory(
        group_id=group.id, area="equipment", name="Zubehör", number_prefix="Z"
    )
    db_session.add(category)
    db_session.commit()
    before = kept.change_seq

    with numbered_together(db_session, group.id, [kept.id, gone.id, moved.id]):
        for item in (kept, gone, moved):
            item.location = "Probelokal"
        with numbered_together(db_session, group.id, [moved.id]):
            moved.note = "Schraube fehlt"
        moved.category_id = category.id
        db_session.delete(gone)
    db_session.commit()

    assert kept.change_seq > before
    assert moved.change_seq > before
    entries = dict(
        db_session.execute(
            select(InventorySyncEntry.object_id, InventorySyncEntry.deleted).where(
                InventorySyncEntry.group_id == group.id, InventorySyncEntry.kind == "item"
            )
        ).all()
    )
    assert entries[kept.id] is False
    assert entries[moved.id] is False
    assert gone.id not in entries or entries[gone.id] is True


def test_finishing_and_retiring_tell_the_sync_of_every_group_that_sees_the_items(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Items written together share one new number per group; an untouched one keeps its own."""
    seen = make_inventory_item(db_session, group, "Tuba", number="I-1")
    lost = make_inventory_item(db_session, group, "Horn", number="I-2")
    idle = make_inventory_item(db_session, group, "Pult", number="I-3")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    before = {item.id: item.change_seq for item in (seen, lost, idle)}

    def rows(of: Group) -> dict[uuid.UUID, int]:
        """Reads the numbers of the live rows of a group."""
        found = select(InventorySyncEntry.object_id, InventorySyncEntry.change_seq).where(
            InventorySyncEntry.group_id == of.id,
            InventorySyncEntry.kind == "item",
            InventorySyncEntry.deleted.is_(False),
        )
        return {object_id: number for object_id, number in db_session.execute(found)}

    count = start_count(db_session, group, None, None, None)
    check_entry(db_session, entry_of(count, "I-1"), EntryValues(1, ItemCondition.USED), None)
    check_entry(db_session, entry_of(count, "I-2"), EntryValues(0), None)
    finish_count(db_session, count, None)
    db_session.commit()
    finished = seen.change_seq
    partner = rows(youth)
    retire_missing(db_session, count)
    db_session.commit()

    assert finished > before[seen.id]
    assert rows(group)[seen.id] == seen.change_seq == finished
    assert seen.id in partner
    assert lost.change_seq > finished
    assert rows(group)[lost.id] == lost.change_seq
    assert rows(youth)[lost.id] > partner[seen.id]
    assert idle.change_seq == before[idle.id]


def test_retire_missing_of_two_items_keeps_the_problem_of_the_issued_one(
    db_session: Session, group: Group
) -> None:
    """An item that cannot be retired stops neither the others nor their common number."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    issued = make_inventory_item(db_session, group, "Horn", number="I-2")
    last = make_inventory_item(db_session, group, "Pult", number="I-3")
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 0, "I-3": 0})
    put_loan(db_session, group, issued)

    retired, problems = retire_missing(db_session, count)

    assert [entry.number for entry in retired] == ["I-1", "I-3"]
    assert [problem.entry.number for problem in problems] == ["I-2"]
    assert issued.retired_on is None
    assert last.retired_on is not None
