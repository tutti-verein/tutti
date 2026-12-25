# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages of stocktaking ("Inventur") of the inventory (#241).

Covers the list of counts with its start form, the checklist of an open count (filters, scan,
entry buttons, finishing, deleting), the page of a finished count (deviations, retiring missing
items), rights (403 without ``inventar.schreiben``), tenant isolation (404) and the navigation
entry. Groups and names are invented (Beispielstadt, Musterhausen).
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, InventoryCount, InventoryItem, Role, User
from tutti.modules.inventar.counts import (
    EntryValues,
    check_entry,
    finish_count,
    start_count,
)
from tutti.modules.inventar.service import retire_item

BASE = "/g/beispiel/inventory"
COUNTS = f"{BASE}/counts"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt) with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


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


def new_count(db: Session, group: Group, **checks: int) -> InventoryCount:
    """Starts a count of everything and checks entries by inventory number, then commits.

    :param db: Database session of the test.
    :param group: The group.
    :param checks: Counted quantity by inventory number.
    :return: The open count.
    """
    count = start_count(db, group, None, None, None)
    for number, quantity in checks.items():
        entry = next(e for e in count.entries if e.number == number)
        check_entry(db, entry, EntryValues(quantity), None)
    db.commit()
    return count


def entry_id(count: InventoryCount, number: str) -> str:
    """Gives the id of the entry with an inventory number.

    :param count: The count.
    :param number: Inventory number.
    :return: The entry id as text.
    """
    return str(next(e for e in count.entries if e.number == number).id)


def stored(db: Session, item: InventoryItem) -> InventoryItem:
    """Reloads an item from the database.

    :param db: Database session of the test.
    :param item: The item.
    :return: The refreshed item.
    """
    db.expire_all()
    return item


# --- list and start form ------------------------------------------------------------------------


def test_list_page_renders_empty(client: TestClient, keeper: User) -> None:
    """Without counts the page shows both empty states and the start form."""
    response = client.get(COUNTS)

    assert response.status_code == 200
    assert "Keine offene Inventur." in response.text
    assert "Noch keine abgeschlossene Inventur." in response.text
    assert "Inventur beginnen" in response.text


def test_list_page_shows_open_and_finished_counts(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Open and finished counts are listed with a link to their page."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    done = new_count(db_session, group)
    finish_count(db_session, done, None)
    open_count = new_count(db_session, group)
    db_session.commit()

    response = client.get(COUNTS)

    assert response.status_code == 200
    assert "Keine offene Inventur." not in response.text
    assert "Noch keine abgeschlossene Inventur." not in response.text
    assert f"{COUNTS}/{open_count.id}" in response.text
    assert f"{COUNTS}/{done.id}" in response.text


def test_start_form_creates_count_and_redirects(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Starting copies the items and redirects to the checklist."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Mischpult", area="technology", number="T-1")

    response = client.post(
        COUNTS,
        data={"area": "technology", "location": "", "note": "Technik"},
        follow_redirects=False,
    )

    count = db_session.scalars(select(InventoryCount)).one()
    assert response.status_code in (302, 303)
    assert response.headers["location"] == f"{COUNTS}/{count.id}"
    assert [e.number for e in count.entries] == ["T-1"]
    assert (count.area, count.note) == ("technology", "Technik")


def test_start_form_with_nothing_to_count_shows_error_at_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An empty selection answers 400 with the message and creates no count."""
    make_inventory_item(db_session, group, "Tuba")

    response = client.post(COUNTS, data={"area": "", "location": "Keller", "note": ""})

    assert response.status_code == 400
    assert "In dieser Auswahl gibt es keine Gegenstände." in response.text
    assert "is-invalid" in response.text
    assert db_session.scalars(select(InventoryCount)).all() == []


# --- checklist of an open count -----------------------------------------------------------------


@pytest.mark.parametrize("shown", ["all", "open", "found", "missing", "deviation", "bogus"])
def test_open_count_page_renders_with_every_filter(
    client: TestClient, db_session: Session, group: Group, keeper: User, shown: str
) -> None:
    """The checklist renders with each filter; an unknown filter shows everything."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    count = new_count(db_session, group, **{"I-1": 1, "I-2": 0, "T-1": 3})

    response = client.get(f"{COUNTS}/{count.id}?show={shown}")

    assert response.status_code == 200
    expected = {
        "all": {"I-1", "I-2", "T-1"},
        "bogus": {"I-1", "I-2", "T-1"},
        "open": set(),
        "found": {"I-1", "T-1"},
        "missing": {"I-2"},
        "deviation": {"I-2", "T-1"},
    }[shown]
    for number in ("I-1", "I-2", "T-1"):
        assert (f"/entries/{entry_id(count, number)}" in response.text) is (number in expected)
    assert "Inventur abschließen" in response.text
    assert "Fehlende Gegenstände aussondern" not in response.text


def test_open_count_filter_lists_only_matching_entries(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The filter ``missing`` keeps only entries without a find, as seen by their forms."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    count = new_count(db_session, group, **{"I-1": 1, "I-2": 0})

    response = client.get(f"{COUNTS}/{count.id}?show=missing")

    assert f"/entries/{entry_id(count, 'I-2')}" in response.text
    assert f"/entries/{entry_id(count, 'I-1')}" not in response.text


def test_scan_form_finds_item_and_redirects(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Scanning a number on the list checks the entry off and redirects to it."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)

    response = client.post(
        f"{COUNTS}/{count.id}/scan", data={"number": "i-1", "show": "open"}, follow_redirects=False
    )

    assert response.status_code in (302, 303)
    # A found single item sends no entry anchor: the scan input keeps the focus for the next scan
    assert response.headers["location"] == f"{COUNTS}/{count.id}?show=open"
    db_session.expire_all()
    assert count.entries[0].counted_quantity == 1


def test_scan_form_of_a_stock_redirects_to_its_entry(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A scanned stock still needs its quantity, so the redirect jumps to the entry."""
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    count = new_count(db_session, group)

    response = client.post(
        f"{COUNTS}/{count.id}/scan", data={"number": "T-1"}, follow_redirects=False
    )

    assert response.headers["location"] == (
        f"{COUNTS}/{count.id}?at=entry#e-{entry_id(count, 'T-1')}"
    )


def test_scan_form_finds_single_item_marked_missing_before(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A single item marked missing is found by a scan and has quantity 1 afterwards."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group, **{"I-1": 0})

    client.post(f"{COUNTS}/{count.id}/scan", data={"number": "I-1"}, follow_redirects=False)

    db_session.expire_all()
    assert count.entries[0].counted_quantity == 1


def test_count_page_scan_input_has_autofocus_only_without_at_entry(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """After an entry action (``at=entry``) the scan input does not take the focus."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)

    plain = client.get(f"{COUNTS}/{count.id}")
    after_entry = client.get(f"{COUNTS}/{count.id}?at=entry")

    # The dialog of the entries has an autofocus field too, so look at the scan input only
    def scan_input(page: str) -> str:
        return re.search(r"<input[^>]*name=\"number\"[^>]*>", page).group(0)

    assert " autofocus" in scan_input(plain.text)
    assert " autofocus" not in scan_input(after_entry.text)


def test_scan_form_with_unknown_number_redirects_with_a_toast(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An unknown number redirects (303) to the checklist with a toast that reopens no dialog."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)
    path = f"{COUNTS}/{count.id}"

    response = client.post(
        f"{path}/scan", data={"number": "Z-9", "show": "open"}, follow_redirects=False
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["location"] == f"{path}?show=open"
    assert "Kein Gegenstand mit der Nummer" in page.text
    assert "Z-9" in page.text
    assert "nw-toast-danger" in page.text
    assert "data-nw-refused" not in page.text
    assert " autofocus" in page.text
    db_session.expire_all()
    assert count.entries[0].counted_quantity is None


def test_scan_form_adds_own_item_not_on_the_list(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An own item outside the selection is added with target 0."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Mischpult", area="technology", number="T-1")
    count = start_count(db_session, group, keeper.id, "instrument", None)
    db_session.commit()

    response = client.post(
        f"{COUNTS}/{count.id}/scan", data={"number": "T-1"}, follow_redirects=False
    )

    assert response.status_code in (302, 303)
    db_session.expire_all()
    added = next(e for e in count.entries if e.number == "T-1")
    assert (added.expected_quantity, added.counted_quantity) == (0, 1)
    assert "nicht auf der Liste" in client.get(f"{COUNTS}/{count.id}").text


def _post_entry(
    client: TestClient, count: InventoryCount, number: str, **data: str
) -> "tuple[int, str]":
    """Posts the form of one entry.

    :param client: Test client.
    :param count: The count.
    :param number: Inventory number of the entry.
    :param data: Form fields (``action``, ``counted``, ...).
    :return: Status code and the ``location`` header (empty when none).
    """
    response = client.post(
        f"{COUNTS}/{count.id}/entries/{entry_id(count, number)}", data=data, follow_redirects=False
    )
    return response.status_code, response.headers.get("location", "")


def test_entry_form_found_missing_and_reset(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The buttons found and missing check off, reset makes the entry open again."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    count = new_count(db_session, group)
    single = next(e for e in count.entries if e.number == "I-1")
    stock = next(e for e in count.entries if e.number == "T-1")

    _post_entry(client, count, "I-1", action="found")
    _post_entry(client, count, "T-1", action="found")
    db_session.expire_all()
    assert (single.counted_quantity, stock.counted_quantity) == (1, 5)

    _post_entry(client, count, "I-1", action="missing")
    db_session.expire_all()
    assert single.counted_quantity == 0

    _post_entry(client, count, "I-1", action="reset")
    db_session.expire_all()
    assert single.counted_quantity is None
    assert single.checked_at is None


def test_entry_form_save_takes_quantity_condition_and_note(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Save stores the quantity as entered with condition and remark; empty quantity stays open."""
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    count = new_count(db_session, group)
    entry = count.entries[0]

    status, location = _post_entry(
        client,
        count,
        "T-1",
        action="save",
        counted="3",
        condition="used",
        note="zwei kaputt",
        show="deviation",
    )

    assert status in (302, 303)
    assert location == f"{COUNTS}/{count.id}?show=deviation&at=entry#e-{entry.id}"
    db_session.expire_all()
    assert (entry.counted_quantity, entry.condition.value, entry.note) == (3, "used", "zwei kaputt")

    _post_entry(client, count, "T-1", action="save", counted="")
    db_session.expire_all()
    assert entry.counted_quantity is None


def test_entry_form_refuses_a_digit_that_is_no_number(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A superscript two counts as a digit in Python, but it is not a quantity (#1189)."""
    make_inventory_item(db_session, group, "Notenpulte", number="T-1", quantity=5)
    count = new_count(db_session, group)

    status, location = _post_entry(client, count, "T-1", action="save", counted="²")

    assert status == 303
    assert "Die Menge bitte als ganze Zahl angeben." in client.get(location).text
    db_session.expire_all()
    assert count.entries[0].counted_quantity is None


def test_entry_form_quick_buttons_keep_note_and_condition(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Missing keeps the remark (condition drops); found afterwards brings both back."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)
    entry = count.entries[0]
    _post_entry(client, count, "I-1", action="save", counted="1", condition="used", note="Beule")

    status, location = _post_entry(client, count, "I-1", action="missing")

    assert status in (302, 303)
    assert location == f"{COUNTS}/{count.id}?at=entry#e-{entry.id}"
    db_session.expire_all()
    assert (entry.counted_quantity, entry.note) == (0, "Beule")
    assert entry.condition is None

    _post_entry(client, count, "I-1", action="found")
    db_session.expire_all()
    assert entry.counted_quantity == 1
    assert entry.note == "Beule"
    # The condition was dropped while the item was missing and is not restored
    assert entry.condition is None


def test_entry_form_found_button_keeps_note_and_condition(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Pressing found after saving details leaves remark and condition as entered."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)
    entry = count.entries[0]
    _post_entry(client, count, "I-1", action="save", counted="1", condition="used", note="Beule")

    _post_entry(client, count, "I-1", action="found")

    db_session.expire_all()
    assert entry.counted_quantity == 1
    assert (entry.condition.value, entry.note) == ("used", "Beule")


def test_entry_form_explicit_condition_for_missing_is_refused_with_a_toast_at_the_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A condition sent with quantity 0 is refused, a toast leads back (#763)."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)
    target = entry_id(count, "I-1")
    path = f"{COUNTS}/{count.id}"

    response = client.post(
        f"{path}/entries/{target}",
        data={"action": "save", "counted": "0", "condition": "used", "note": ""},
        follow_redirects=False,
    )
    page = client.get(response.headers["location"].split("#")[0])

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"#e-{target}")
    assert "I-1: Einen Zustand gibt es nur für gefundene Gegenstände." in page.text
    assert "data-nw-refused" in page.text
    db_session.expire_all()
    assert count.entries[0].counted_quantity is None


def test_entry_form_with_invalid_quantity_is_refused_with_the_number_in_the_toast(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A quick button without a dialog names the entry in the toast, the field is ``counted``."""
    make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    count = new_count(db_session, group)

    response = client.post(
        f"{COUNTS}/{count.id}/entries/{entry_id(count, 'T-1')}",
        data={"action": "save", "counted": "abc"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "T-1: Die Menge bitte als ganze Zahl angeben." in response.text
    assert 'data-field="counted"' in response.text
    db_session.expire_all()
    assert count.entries[0].counted_quantity is None


def test_refused_dialog_entry_leads_back_to_the_page_it_was_sent_from(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """modal-retry.js reopens the dialog on the same path and query, so ``return_to`` is kept."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group)
    target = entry_id(count, "I-1")
    path = f"{COUNTS}/{count.id}"
    data = {"action": "save", "counted": "0", "condition": "used", "note": ""}

    own = client.post(
        f"{path}/entries/{target}",
        data={**data, "return_to": f"{path}?show=open&at=entry"},
        follow_redirects=False,
    )
    foreign = client.post(
        f"{path}/entries/{target}",
        data={**data, "return_to": "//evil.example/x", "show": "open"},
        follow_redirects=False,
    )

    assert own.headers["location"] == f"{path}?show=open&at=entry#e-{target}"
    assert foreign.headers["location"] == f"{path}?show=open&at=entry#e-{target}"


def test_open_count_has_one_dialog_and_a_trigger_per_entry(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The checklist holds one shared dialog; each entry has a button with its data (#763)."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    count = new_count(db_session, group, **{"I-1": 1})

    page = client.get(f"{COUNTS}/{count.id}").text

    assert page.count('id="count-entry-modal"') == 1
    assert page.count('data-bs-target="#count-entry-modal"') == 2
    assert "nw-count-more" in page and '<details class="nw-count-more"' not in page
    assert f'data-entry-action="{COUNTS}/{count.id}/entries/{entry_id(count, "I-2")}"' in page
    assert 'name="return_to"' in page and "inventory-count.js" in page
    assert 'name="condition"' in page and "autofocus" in page


def test_finished_count_has_no_dialog(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Only an open count can be edited, so a finished one has neither dialog nor trigger."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group, **{"I-1": 1})
    client.post(f"{COUNTS}/{count.id}/finish")

    page = client.get(f"{COUNTS}/{count.id}").text

    assert "count-entry-modal" not in page


def test_finish_without_adopt_keeps_stock_and_with_adopt_takes_it(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Finishing writes the count to the items; the quantity changes only with the checkbox."""
    kept = make_inventory_item(
        db_session, group, "Notenpulte", area="technology", number="T-1", quantity=5
    )
    taken = make_inventory_item(
        db_session, group, "Kabel", area="technology", number="T-2", quantity=9
    )
    first = new_count(db_session, group, **{"T-1": 2, "T-2": 4})

    response = client.post(f"{COUNTS}/{first.id}/finish", follow_redirects=False)

    assert response.status_code in (302, 303)
    assert response.headers["location"] == f"{COUNTS}/{first.id}?show=deviation"
    db_session.expire_all()
    assert first.finished_at is not None
    assert (kept.quantity, taken.quantity) == (5, 9)
    assert kept.last_checked_on is not None

    second = new_count(db_session, group, **{"T-1": 2, "T-2": 4})
    client.post(f"{COUNTS}/{second.id}/finish", data={"adopt_quantities": "true"})
    db_session.expire_all()
    assert (stored(db_session, kept).quantity, taken.quantity) == (2, 4)


def test_delete_removes_open_count_and_finished_count_stays(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An open count is deleted and redirects to the list; a finished one is refused and stays."""
    make_inventory_item(db_session, group, "Tuba")
    open_count = new_count(db_session, group)
    done = new_count(db_session, group)
    finish_count(db_session, done, None)
    db_session.commit()
    open_id, done_id = open_count.id, done.id

    deleted = client.post(f"{COUNTS}/{open_id}/delete", follow_redirects=False)
    refused = client.post(f"{COUNTS}/{done_id}/delete", follow_redirects=False)

    assert deleted.status_code in (302, 303)
    assert deleted.headers["location"] == COUNTS
    assert refused.status_code in (400, 409)
    db_session.expire_all()
    assert db_session.get(InventoryCount, open_id) is None
    assert db_session.get(InventoryCount, done_id) is not None


# --- finished count -----------------------------------------------------------------------------


def test_finished_count_page_shows_deviations_and_retire_card(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A finished count has no scan form; it offers the missing items to retire."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    count = new_count(db_session, group, **{"I-1": 0, "I-2": 1})
    finish_count(db_session, count, None)
    db_session.commit()

    response = client.get(f"{COUNTS}/{count.id}?show=deviation")

    assert response.status_code == 200
    assert "Fehlende Gegenstände aussondern" in response.text
    assert f'value="{entry_id(count, "I-1")}"' in response.text
    assert f'value="{entry_id(count, "I-2")}"' not in response.text
    assert "Inventarnummer scannen oder eingeben" not in response.text
    assert "Inventur abschließen" not in response.text


def test_finished_count_page_does_not_offer_items_retired_meanwhile(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """After retiring an item the retire card no longer lists its entry."""
    gone = make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    count = new_count(db_session, group, **{"I-1": 0, "I-2": 0})
    finish_count(db_session, count, None)
    retire_item(db_session, gone, today(), None)
    db_session.commit()

    response = client.get(f"{COUNTS}/{count.id}?show=deviation")

    assert f'value="{entry_id(count, "I-1")}"' not in response.text
    assert f'value="{entry_id(count, "I-2")}"' in response.text


def test_retire_form_retires_picked_entries(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The picked missing items are retired; the others stay in use."""
    lost = make_inventory_item(db_session, group, "Tuba", number="I-1")
    other = make_inventory_item(db_session, group, "Horn", number="I-2")
    count = new_count(db_session, group, **{"I-1": 0, "I-2": 0})
    finish_count(db_session, count, None)
    db_session.commit()

    response = client.post(
        f"{COUNTS}/{count.id}/retire",
        data={"entry": [entry_id(count, "I-1")]},
        follow_redirects=False,
    )

    assert response.status_code in (302, 303)
    assert response.headers["location"] == f"{COUNTS}/{count.id}?show=deviation"
    db_session.expire_all()
    assert lost.retired_on is not None
    assert lost.retired_reason is not None
    assert lost.retired_reason.startswith("inventory-count:")
    assert other.retired_on is None


def test_retire_form_without_pick_shows_error(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Without a picked entry the page answers 400 and nothing is retired."""
    item = make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = new_count(db_session, group, **{"I-1": 0})
    finish_count(db_session, count, None)
    db_session.commit()

    response = client.post(f"{COUNTS}/{count.id}/retire", data={})

    assert response.status_code == 400
    assert "Bitte mindestens einen Gegenstand auswählen." in response.text
    db_session.expire_all()
    assert item.retired_on is None


# --- rights, tenants, navigation ----------------------------------------------------------------


def test_member_without_write_right_gets_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with only read rights may neither see nor change counts."""
    make_inventory_item(db_session, group, "Tuba")
    count = new_count(db_session, group)
    reader = member_with(db_session, group, ["inventar.lesen"], "Max Mitglied")
    log_in(client, reader, settings)
    path = f"{COUNTS}/{count.id}"

    codes = [
        client.get(COUNTS).status_code,
        client.post(COUNTS, data={}).status_code,
        client.get(path).status_code,
        client.post(f"{path}/scan", data={"number": "x"}).status_code,
        client.post(f"{path}/finish").status_code,
        client.post(f"{path}/retire", data={}).status_code,
        client.post(f"{path}/delete").status_code,
    ]

    assert codes == [403] * 7
    db_session.expire_all()
    assert count.finished_at is None
    assert db_session.get(InventoryCount, count.id) is not None


def test_non_member_gets_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A user outside the group sees nothing of the counts."""
    make_inventory_item(db_session, group, "Tuba")
    count = new_count(db_session, group)
    log_in(client, make_user(db_session, "Frieda Fremd"), settings)
    path = f"{COUNTS}/{count.id}"

    codes = [
        client.get(COUNTS).status_code,
        client.get(path).status_code,
        client.post(f"{path}/finish").status_code,
        client.post(f"{path}/delete").status_code,
    ]

    assert codes == [404] * 4
    assert db_session.get(InventoryCount, count.id) is not None


def test_count_of_another_group_is_404(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A count of another group answers 404 on every route and stays unchanged."""
    other = make_group(db_session, "musterhausen", account=group.account)
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    make_inventory_item(db_session, other, "Trompete", number="J-1")
    foreign = new_count(db_session, other)
    path = f"{COUNTS}/{foreign.id}"

    codes = [
        client.get(path).status_code,
        client.post(f"{path}/scan", data={"number": "J-1"}).status_code,
        client.post(
            f"{path}/entries/{foreign.entries[0].id}", data={"action": "found"}
        ).status_code,
        client.post(f"{path}/finish").status_code,
        client.post(f"{path}/retire", data={}).status_code,
        client.post(f"{path}/delete").status_code,
    ]

    assert codes == [404] * 6
    db_session.expire_all()
    assert foreign.finished_at is None
    assert foreign.entries[0].counted_quantity is None


def test_entry_of_another_count_is_404(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An entry id of a different count answers 404 and is not changed."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    one = new_count(db_session, group)
    two = new_count(db_session, group)

    response = client.post(
        f"{COUNTS}/{one.id}/entries/{two.entries[0].id}", data={"action": "found"}
    )

    assert response.status_code == 404
    db_session.expire_all()
    assert two.entries[0].counted_quantity is None


def test_navigation_shows_inventur_with_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The entry "Inventur" is in the navigation for a keeper, not for a reader."""
    assert f'href="{COUNTS}"' in client.get(BASE).text

    reader = member_with(db_session, group, ["inventar.lesen"], "Max Mitglied")
    log_in(client, reader, settings)

    assert f'href="{COUNTS}"' not in client.get(BASE).text


def test_a_long_list_comes_in_pages_and_checking_off_leads_back_to_the_page_of_the_entry(
    client: TestClient, db_session: Session, keeper: User, group: Group
) -> None:
    """Fifty entries a page; a checked entry is jumped to on its page, in every filter."""
    for index in range(1, 103):
        make_inventory_item(db_session, group, "Pult", number=f"P-{index:03}")
    stock = make_inventory_item(db_session, group, "Kabel", number="P-103", quantity=4)
    count = new_count(db_session, group)
    base = f"/g/{group.slug}/inventory/counts/{count.id}"

    first = client.get(base).text
    last = client.get(f"{base}?page=3").text
    beyond = client.get(f"{base}?show=open&page=9").text

    assert "P-050 ·" in first and "P-051 ·" not in first
    assert "Seite 1 von 3" in first and f'href="{base}?page=2"' in first
    assert "P-101 ·" in last and "P-100 ·" not in last
    assert "Seite 3 von 3" in beyond and f'href="{base}?show=open&amp;page=2"' in beyond
    # Whether there is a stock to adopt does not hang on the page shown
    assert 'name="adopt_quantities"' in first

    sixtieth = entry_id(count, "P-060")
    checked = client.post(
        f"{base}/entries/{sixtieth}", data={"action": "found"}, follow_redirects=False
    )
    kept = client.post(
        f"{base}/entries/{entry_id(count, 'P-102')}",
        data={"action": "found", "show": "open"},
        follow_redirects=False,
    )
    scanned = client.post(f"{base}/scan", data={"number": stock.number}, follow_redirects=False)

    assert checked.headers["location"] == f"{base}?page=2&at=entry#e-{sixtieth}"
    assert kept.headers["location"].startswith(f"{base}?show=open&page=3&at=entry#e-")
    assert scanned.headers["location"].startswith(f"{base}?page=3&at=entry#e-")
