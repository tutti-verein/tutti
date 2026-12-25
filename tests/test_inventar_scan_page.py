# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web page "Ausgabe per Scan" of the inventory (#219).

``GET/POST /g/{slug}/inventory/scan`` (``scan_routes.py``): the page keeps no state, the scanned
items travel as hidden ``item`` fields. The tests cover the empty page and its rights, adding by
number and by QR address, removing a row, confirming an issue (redirect, htmx redirect, missing
recipient, item issued in the meantime) and a return with state and note per row. The service
layer is tested in ``test_inventar_scan_batch.py``. Groups and people are invented (Beispielstadt).
"""

import re
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.links.service import link_url, links_for
from tutti.models import (
    Group,
    InventoryItem,
    ItemCondition,
    Loan,
    RecipientKind,
    Role,
    User,
)
from tutti.modules.inventar.links import ITEM_LINK_KIND

BASE = "/g/beispiel/inventory"
SCAN = f"{BASE}/scan"
KIND = "inventar.item"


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
    """Logs in a member with every right of the group, including ``inventar.schreiben``.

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


@pytest.fixture
def items(db_session: Session, group: Group) -> list[InventoryItem]:
    """Two single instruments of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The items in creation order.
    """
    return [make_inventory_item(db_session, group, name) for name in ("Tuba", "Horn")]


def listed(response_text: str) -> list[str]:
    """Reads the ids of the hidden ``item`` fields of the page in their order.

    :param response_text: HTML of the page.
    :return: The ids.
    """
    return re.findall(r'<input type="hidden" name="item" value="([^"]+)"', response_text)


def put_loan(db: Session, group: Group, item: InventoryItem) -> Loan:
    """Creates an open loan directly in the database.

    :param db: Database session, committed at the end.
    :param group: Group that issued the item.
    :param item: The item.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=KIND,
        object_id=item.id,
        recipient_kind=RecipientKind.TEXT,
        recipient_name="Frieda Muster",
        issued_on=today() - timedelta(days=3),
    )
    db.add(loan)
    db.commit()
    return loan


def loans(db: Session) -> list[Loan]:
    """Reads all loans fresh from the database.

    :param db: Database session of the test.
    :return: The loans.
    """
    db.expire_all()
    return list(db.scalars(select(Loan)))


# --- the empty page, rights, navigation -----------------------------------------------------------


def test_member_with_issue_right_sees_the_empty_page(client: TestClient, keeper: User) -> None:
    """The page has the scan field, the camera panel and the script; the mode switches the title."""
    response = client.get(SCAN)

    assert response.status_code == 200
    assert 'id="scan-code"' in response.text
    assert "data-scan-camera" in response.text
    assert "inventory-scan.js" in response.text
    assert "Ausgabe per Scan" in response.text
    assert "Rücknahme per Scan" not in response.text

    returning = client.get(f"{SCAN}?mode=return")

    assert returning.status_code == 200
    assert "Rücknahme per Scan" in returning.text


def test_non_member_gets_404(client: TestClient, settings: Settings, db_session: Session) -> None:
    """A user outside the group sees nothing of the page, neither by GET nor by POST."""
    make_group(db_session, "beispiel").enabled_modules = ["inventar"]
    db_session.commit()
    log_in(client, make_user(db_session, "Frieda Fremd"), settings)

    assert client.get(SCAN).status_code == 404
    assert client.post(SCAN, data={"code": "x"}).status_code == 404


def test_member_without_issue_right_gets_403_and_no_navigation_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader gets 403 on both methods and does not see the entry in the navigation."""
    reader = member_with(db_session, group, ["inventar.lesen"], "Max Mitglied")
    log_in(client, reader, settings)

    assert client.get(SCAN).status_code == 403
    assert client.post(SCAN, data={"code": "x"}).status_code == 403
    assert "Ausgabe per Scan" not in client.get(BASE).text


def test_navigation_shows_the_entry_with_the_issue_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who may issue sees "Ausgabe per Scan" in the navigation."""
    issuer = member_with(
        db_session, group, ["inventar.lesen", "inventar.ausgeben"], "Gerda Ausgeber"
    )
    log_in(client, issuer, settings)

    assert "Ausgabe per Scan" in client.get(BASE).text


# --- adding and removing --------------------------------------------------------------------------


def test_scan_adds_items_in_order(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """Each scan adds a hidden ``item`` field and the name; the earlier ones stay first."""
    first = client.post(SCAN, data={"code": items[0].number, "step": "add", "mode": "issue"})

    assert first.status_code == 200
    assert listed(first.text) == [str(items[0].id)]
    assert "Tuba" in first.text

    second = client.post(
        SCAN,
        data={
            "code": items[1].number,
            "step": "add",
            "mode": "issue",
            "item": [str(items[0].id)],
        },
    )

    assert second.status_code == 200
    assert listed(second.text) == [str(items[0].id), str(items[1].id)]
    assert "Horn" in second.text


def test_scan_of_the_qr_address_finds_the_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    group: Group,
    items: list[InventoryItem],
) -> None:
    """The printed QR address of a label works like the inventory number."""
    code = links_for(db_session, group.id, ITEM_LINK_KIND, [items[1].id])[items[1].id]
    db_session.commit()

    response = client.post(
        SCAN, data={"code": link_url(settings, code), "step": "add", "mode": "issue"}
    )

    assert response.status_code == 200
    assert listed(response.text) == [str(items[1].id)]


def test_scanning_the_same_number_twice_is_refused_and_keeps_the_list(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """A second scan of a listed item answers 422 "Steht schon in der Liste" without a duplicate."""
    response = client.post(
        SCAN,
        data={
            "code": items[0].number,
            "step": "add",
            "mode": "issue",
            "item": [str(items[0].id)],
        },
    )

    assert response.status_code == 422
    assert "Steht schon in der Liste" in response.text
    assert listed(response.text) == [str(items[0].id)]


def test_unknown_number_is_refused_with_a_message(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """An unknown number answers 422 with the reason and does not touch the list."""
    response = client.post(
        SCAN,
        data={
            "code": "XX-9999",
            "step": "add",
            "mode": "issue",
            "item": [str(items[0].id)],
        },
    )

    assert response.status_code == 422
    assert "Kein Gegenstand mit dieser Nummer" in response.text
    assert listed(response.text) == [str(items[0].id)]


def test_item_issued_already_is_refused_when_issuing(
    client: TestClient,
    db_session: Session,
    keeper: User,
    group: Group,
    items: list[InventoryItem],
) -> None:
    """An item with an open loan cannot be added in the issue mode."""
    put_loan(db_session, group, items[0])

    response = client.post(SCAN, data={"code": items[0].number, "step": "add", "mode": "issue"})

    assert response.status_code == 422
    assert "Ist schon ausgegeben" in response.text
    assert listed(response.text) == []


def test_remove_drops_only_that_row(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """``drop`` takes one item out of the list and keeps the other."""
    response = client.post(
        SCAN,
        data={
            "drop": str(items[0].id),
            "mode": "issue",
            "item": [str(items[0].id), str(items[1].id)],
        },
    )

    assert response.status_code == 200
    assert listed(response.text) == [str(items[1].id)]


def test_invalid_item_values_are_ignored(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """A value that is no UUID is dropped without an error."""
    response = client.post(
        SCAN,
        data={
            "code": items[0].number,
            "step": "add",
            "mode": "issue",
            "item": ["kein-uuid", "", str(items[1].id)],
        },
    )

    assert response.status_code == 200
    assert listed(response.text) == [str(items[1].id), str(items[0].id)]


# --- confirming an issue --------------------------------------------------------------------------


def confirm_data(items: list[InventoryItem], **extra: object) -> dict[str, object]:
    """Builds the form of a confirmed issue.

    :param items: The scanned items in order.
    :param extra: Fields that replace or add to the defaults.
    :return: Form data.
    """
    data: dict[str, object] = {
        "step": "confirm",
        "mode": "issue",
        "item": [str(item.id) for item in items],
        "recipient": "Frieda Muster",
        "issued_on": today().isoformat(),
    }
    return data | extra


def test_confirm_issue_redirects_and_writes_the_loans(
    client: TestClient, db_session: Session, keeper: User, items: list[InventoryItem]
) -> None:
    """Confirming answers 303 to the empty page and writes one loan per item."""
    response = client.post(SCAN, data=confirm_data(items), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith(f"{SCAN}?mode=issue&slip=")
    written = loans(db_session)
    assert {loan.object_id for loan in written} == {item.id for item in items}
    assert {loan.recipient_name for loan in written} == {"Frieda Muster"}


def test_issue_condition_is_a_select_and_the_chosen_key_is_stored(
    client: TestClient, db_session: Session, keeper: User, items: list[InventoryItem]
) -> None:
    """The state at issue is chosen from the list (#492) and kept on the page and the loans."""
    page = client.post(
        SCAN,
        data={
            "code": items[1].number,
            "step": "add",
            "mode": "issue",
            "item": [str(items[0].id)],
            "issue_condition": "good",
        },
    )
    response = client.post(
        SCAN, data=confirm_data(items, issue_condition="good"), follow_redirects=False
    )

    assert '<select class="form-select" id="issue_condition" name="issue_condition">' in page.text
    assert '<option value="good" selected>Gut</option>' in page.text
    assert response.status_code == 303
    assert {loan.condition_out for loan in loans(db_session)} == {ItemCondition.GOOD}


def test_confirm_issue_by_htmx_answers_with_an_hx_redirect(
    client: TestClient, db_session: Session, keeper: User, items: list[InventoryItem]
) -> None:
    """An htmx request gets 200 with ``HX-Redirect`` instead of a redirect."""
    response = client.post(
        SCAN,
        data=confirm_data(items),
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"].startswith(f"{SCAN}?mode=issue&slip=")
    assert len(loans(db_session)) == 2


def test_confirm_issue_without_recipient_writes_nothing(
    client: TestClient, db_session: Session, keeper: User, items: list[InventoryItem]
) -> None:
    """A missing recipient answers 422 with the reason, the list stays, nothing is saved."""
    response = client.post(SCAN, data=confirm_data(items, recipient=" "))

    assert response.status_code == 422
    assert "Bitte den Empfänger angeben" in response.text
    assert listed(response.text) == [str(item.id) for item in items]
    assert loans(db_session) == []


def test_confirm_issue_with_an_item_issued_meanwhile_writes_nothing(
    client: TestClient,
    db_session: Session,
    keeper: User,
    group: Group,
    items: list[InventoryItem],
) -> None:
    """An item issued elsewhere after the scan shows its reason; nothing else is saved either."""
    put_loan(db_session, group, items[1])

    response = client.post(SCAN, data=confirm_data(items))

    assert response.status_code == 422
    assert "Nichts gespeichert" in response.text
    assert "nw-scan-error" in response.text
    assert len(loans(db_session)) == 1


def test_confirm_without_items_is_refused(client: TestClient, db_session: Session, keeper: User):
    """Confirming an empty list answers 422 "Bitte zuerst etwas scannen"."""
    response = client.post(SCAN, data=confirm_data([]))

    assert response.status_code == 422
    assert "Bitte zuerst etwas scannen" in response.text
    assert loans(db_session) == []


# --- confirming a return --------------------------------------------------------------------------


def test_confirm_return_closes_loans_with_state_and_note_per_row(
    client: TestClient,
    db_session: Session,
    keeper: User,
    group: Group,
    items: list[InventoryItem],
) -> None:
    """The state and note of a row land on its loan; the item takes the state, the other none."""
    for item in items:
        put_loan(db_session, group, item)

    response = client.post(
        SCAN,
        data={
            "step": "confirm",
            "mode": "return",
            "item": [str(item.id) for item in items],
            "condition": ["used", ""],
            "line_note": ["Mundstück fehlt", ""],
            "returned_on": today().isoformat(),
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{SCAN}?mode=return"
    by_item = {loan.object_id: loan for loan in loans(db_session)}
    assert all(loan.returned_on is not None for loan in by_item.values())
    first = by_item[items[0].id]
    assert first.condition_in == ItemCondition.USED
    assert "Mundstück fehlt" in (first.note or "")
    assert by_item[items[1].id].condition_in is None
    assert items[0].condition == ItemCondition.USED
    assert items[1].condition is None


def selected_state(page: str, item: InventoryItem) -> str:
    """Reads the preselected state of a row of the return list.

    :param page: HTML of the page.
    :param item: The item of the row.
    :return: Value of the selected option, empty when none is selected.
    """
    select = re.search(rf'id="condition-{item.id}".*?</select>', page, re.DOTALL)
    assert select is not None, "row has no state field"
    chosen = re.search(r'<option value="([^"]*)"\s+selected', select.group(0))
    return chosen.group(1) if chosen else ""


def test_return_drop_of_the_middle_row_keeps_state_and_note_of_the_others(
    client: TestClient, db_session: Session, keeper: User, group: Group
) -> None:
    """Dropping the middle of three rows keeps the values of the others; confirming then
    writes state and note to the right items and leaves the dropped one issued."""
    three = [make_inventory_item(db_session, group, name) for name in ("Tuba", "Horn", "Posaune")]
    for item in three:
        put_loan(db_session, group, item)

    dropped = client.post(
        SCAN,
        data={
            "drop": str(three[1].id),
            "mode": "return",
            "item": [str(item.id) for item in three],
            "condition": ["used", "defective", "good"],
            "line_note": ["a", "b", "c"],
        },
    )

    assert dropped.status_code == 200
    assert listed(dropped.text) == [str(three[0].id), str(three[2].id)]
    assert selected_state(dropped.text, three[0]) == "used"
    assert selected_state(dropped.text, three[2]) == "good"
    assert 'value="a"' in dropped.text
    assert 'value="c"' in dropped.text
    assert 'value="b"' not in dropped.text

    response = client.post(
        SCAN,
        data={
            "step": "confirm",
            "mode": "return",
            "item": [str(three[0].id), str(three[2].id)],
            "condition": ["used", "good"],
            "line_note": ["a", "c"],
            "returned_on": today().isoformat(),
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    by_item = {loan.object_id: loan for loan in loans(db_session)}
    assert by_item[three[0].id].condition_in == ItemCondition.USED
    assert by_item[three[0].id].note == "a"
    assert by_item[three[2].id].condition_in == ItemCondition.GOOD
    assert by_item[three[2].id].note == "c"
    assert by_item[three[1].id].returned_on is None
    assert three[0].condition == ItemCondition.USED
    assert three[2].condition == ItemCondition.GOOD
    assert three[1].condition is None


@pytest.mark.parametrize("bad_date", ["31.02.2026", "kein-datum"])
def test_confirm_with_an_invalid_date_answers_422_and_writes_nothing(
    client: TestClient,
    db_session: Session,
    keeper: User,
    items: list[InventoryItem],
    bad_date: str,
) -> None:
    """An unreadable issue date answers 422 "Bitte ein gültiges Datum eingeben.", the list stays."""
    response = client.post(SCAN, data=confirm_data(items, issued_on=bad_date))

    assert response.status_code == 422
    assert "Bitte ein gültiges Datum eingeben." in response.text
    assert listed(response.text) == [str(item.id) for item in items]
    assert loans(db_session) == []


def test_scan_of_a_text_with_400_characters_is_refused_and_keeps_the_list(
    client: TestClient, keeper: User, items: list[InventoryItem]
) -> None:
    """A long text (e.g. a foreign QR code) answers 422 as unknown and does not lose the list."""
    response = client.post(
        SCAN,
        data={
            "code": "x" * 400,
            "step": "add",
            "mode": "issue",
            "item": [str(items[0].id)],
        },
    )

    assert response.status_code == 422
    assert "Kein Gegenstand mit dieser Nummer oder diesem QR-Code." in response.text
    assert listed(response.text) == [str(items[0].id)]
