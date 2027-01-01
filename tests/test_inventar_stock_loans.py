# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for stocks that go out in parts (#483).

An inventory item with a quantity above 1 (20 ties) goes out to several recipients at once, each
loan with its own quantity, at most the free units. A partial return closes a copy of the loan and
leaves the rest open, a write-off closes lost units and lowers the stock. The tests cover the
services of the core with the kind ``inventar.item``, the web forms, the pages "Mehrere ausgeben"
and "Ausgabe per Scan", the JSON routes, rights and separation of groups for the new routes,
stocktaking, sizes, the account transfer and the lock that keeps two issues from going beyond the
stock. Groups are invented (Beispielstadt, Musterhausen).
"""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, event, func, select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_account_inventory import import_groups, item_entry
from tutti.access import GroupContext, load_group_context
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import _loan_data
from tutti.loans.many import IssueLine, issue_many
from tutti.loans.receipt import build_receipt
from tutti.loans.service import (
    AlreadyLentError,
    LoanError,
    free_units,
    issue_loan,
    return_loan,
    write_off_loan,
)
from tutti.loans.terms import terms_digest
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    Loan,
    Membership,
    ObjectEvent,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.batch import RETURN_MODE, SEVERAL_OUT, find_scanned
from tutti.modules.inventar.counts import (
    EntryValues,
    check_entry,
    count_figures,
    deviation,
    entry_state,
    finish_count,
    list_entries,
    missing_entries,
    start_count,
    summary,
    target,
)
from tutti.modules.inventar.export import build_export
from tutti.modules.inventar.history_text import present_item_event
from tutti.modules.inventar.loans import LOAN_KIND, write_off_units
from tutti.modules.inventar.service import InventoryError, ItemValues, update_item
from tutti.modules.inventar.sharing import ItemFilters, grant_in_group, set_grant
from tutti.modules.inventar.sizes import size_overview

WEB = "/g/stadt"
API = "/api/v1/g/stadt"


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


@pytest.fixture
def group(db_session: Session) -> Group:
    """The group of the stock, with the module Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group ``stadt``.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every right of the group, including ``inventar.ausgeben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """A member who may only read the inventory, without ``inventar.ausgeben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name="Nur lesen")
    role.permissions = [RolePermission(permission="inventar.lesen")]
    db_session.add(role)
    user = make_user(db_session, "Lena")
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles = [role]
    db_session.commit()
    return user


@pytest.fixture
def ties(db_session: Session, group: Group) -> InventoryItem:
    """A stock of 20 ties.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Krawatte", area="clothing", quantity=20)


@pytest.fixture
def ctx(db_session: Session, group: Group, keeper: User) -> GroupContext:
    """The group context of the keeper, for calling the services.

    :param db_session: Database session of the test.
    :param group: The group.
    :param keeper: The keeper.
    :return: The context.
    """
    return load_group_context(group.slug, keeper, db_session)


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def issue(db: Session, ctx: GroupContext, item: InventoryItem, units: int, name: str) -> Loan:
    """Issues units of a stock through the service and commits.

    :param db: Database session.
    :param ctx: Group context.
    :param item: The stock.
    :param units: Units to issue.
    :param name: Recipient.
    :return: The loan.
    """
    loan = issue_loan(db, ctx, LOAN_KIND, item.id, recipient=name, quantity=units)
    db.commit()
    return loan


def open_loans(db: Session, item: InventoryItem) -> list[Loan]:
    """Reads the open loans of an item, oldest first.

    :param db: Database session.
    :param item: The item.
    :return: Its open loans.
    """
    return list(
        db.scalars(
            select(Loan)
            .where(Loan.object_id == item.id, Loan.returned_on.is_(None))
            .order_by(Loan.created_at, Loan.id)
        )
    )


# --- services --------------------------------------------------------------------------------


def test_a_stock_goes_out_to_several_recipients_up_to_its_free_units(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """Two loans of 12 and 8 use up 20 ties; the 21st unit is refused."""
    issue(db_session, ctx, ties, 12, "Frieda Muster")
    issue(db_session, ctx, ties, 8, "Max Muster")

    free = free_units(db_session, LOAN_KIND, ties.id)
    assert free is not None and free.free == 0
    assert sorted(loan.quantity for loan in open_loans(db_session, ties)) == [8, 12]
    with pytest.raises(AlreadyLentError, match="Alle Einheiten"):
        issue_loan(db_session, ctx, LOAN_KIND, ties.id, recipient="Erika Muster")


def test_more_units_than_are_free_are_refused(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """With 15 out, 6 more do not go; the message names the 5 free ones."""
    issue(db_session, ctx, ties, 15, "Frieda Muster")

    with pytest.raises(LoanError, match="nur noch 5"):
        issue_loan(db_session, ctx, LOAN_KIND, ties.id, recipient="Max Muster", quantity=6)


def test_a_single_item_takes_only_one_unit(
    db_session: Session, ctx: GroupContext, group: Group
) -> None:
    """A single item refuses a quantity of 2 and keeps one open loan at most."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")

    with pytest.raises(LoanError):
        issue_loan(db_session, ctx, LOAN_KIND, horn.id, recipient="Frieda Muster", quantity=2)
    issue(db_session, ctx, horn, 1, "Frieda Muster")
    with pytest.raises(AlreadyLentError):
        issue_loan(db_session, ctx, LOAN_KIND, horn.id, recipient="Max Muster")


def test_a_partial_return_keeps_the_rest_open_and_the_receipt_names_the_part(
    db_session: Session, ctx: GroupContext, ties: InventoryItem, settings: Settings
) -> None:
    """3 of 5 come back: the rest of 2 stays open, the receipt lists "3 × …" back."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")

    back = return_loan(db_session, ctx, loan, quantity=3)
    db_session.commit()

    assert back.returned_on is not None and back.quantity == 3
    rest = open_loans(db_session, ties)
    assert [(entry.id, entry.quantity) for entry in rest] == [(loan.id, 2)]
    receipt = build_receipt(db_session, ctx, file_store(settings), back.id)
    assert [line.label for line in receipt.lines] == [f"3 × {ties.number} Krawatte"]
    assert [line.label for line in receipt.open_lines] == [f"2 × {ties.number} Krawatte"]
    returned = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == ties.id, ObjectEvent.event == "returned")
    ).one()
    assert returned.data["quantity"] == 3 and returned.data["remaining"] == 2


def test_returning_more_than_the_loan_holds_is_refused(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """A return of 6 from a loan of 5 fails and changes nothing."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")

    with pytest.raises(LoanError):
        return_loan(db_session, ctx, loan, quantity=6)


def test_write_off_closes_lost_units_and_lowers_the_stock(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """2 of 5 lost: the stock shrinks to 18, 3 stay open, the history has the event."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")

    lost = write_off_loan(db_session, ctx, LOAN_KIND, loan, quantity=2, note="Verloren beim Umzug")
    db_session.commit()

    db_session.refresh(ties)
    assert ties.quantity == 18
    assert lost.written_off and lost.quantity == 2 and lost.returned_on is not None
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [3]
    written = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == ties.id, ObjectEvent.event == "written_off"
        )
    ).one()
    assert written.data["quantity"] == 2
    free = free_units(db_session, LOAN_KIND, ties.id)
    assert free is not None and (free.free, free.stock.quantity) == (15, 18)


def test_write_off_is_only_for_stocks(db_session: Session, ctx: GroupContext, group: Group) -> None:
    """A single item cannot be written off this way; it is retired instead."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    loan = issue(db_session, ctx, horn, 1, "Frieda Muster")

    with pytest.raises(LoanError):
        write_off_loan(db_session, ctx, LOAN_KIND, loan)


def test_the_quantity_of_a_stock_cannot_drop_below_its_units_out(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """With 12 out, the form refuses a quantity of 10 at the field."""
    issue(db_session, ctx, ties, 12, "Frieda Muster")
    values = ItemValues(name="Krawatte", quantity=10, number=ties.number)

    with pytest.raises(InventoryError) as raised:
        update_item(db_session, ties, values)
    assert raised.value.field == "quantity"


def test_issuing_a_stock_locks_the_item_row(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """The free units are counted under FOR UPDATE on the item, so two issues wait in turn."""
    statements: list[str] = []
    bind = db_session.get_bind()

    def remember(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        """Notes every statement sent.

        :param _conn: Connection.
        :param _cursor: Cursor.
        :param statement: SQL text.
        :param _args: Parameters, context, executemany flag.
        """
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", remember)
    try:
        issue_loan(db_session, ctx, LOAN_KIND, ties.id, recipient="Frieda Muster", quantity=2)
    finally:
        event.remove(bind, "before_cursor_execute", remember)

    assert any(
        "FROM inventory_items" in statement and "FOR UPDATE" in statement
        for statement in statements
    )


def test_stocktaking_expects_the_units_that_are_not_out(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User, ties: InventoryItem
) -> None:
    """With 7 ties out, the count expects 13."""
    issue(db_session, ctx, ties, 7, "Frieda Muster")

    count = start_count(db_session, group, keeper.id, "clothing", None)

    entry = next(entry for entry in count.entries if entry.item_id == ties.id)
    assert entry.expected_quantity == 13


def test_sizes_count_free_and_issued_units_of_a_stock(
    db_session: Session, ctx: GroupContext, group: Group
) -> None:
    """A stock of 10 shirts in size M with 4 out shows 6 free and 4 issued."""
    shirts = make_inventory_item(
        db_session, group, "Poloshirt", area="clothing", quantity=10, details={"size": "M"}
    )
    issue(db_session, ctx, shirts, 4, "Frieda Muster")

    row = size_overview(db_session, group, "clothing")[0].rows[0]

    assert (row.total, row.free, row.issued) == (10, 6, 4)


def test_issue_many_takes_a_quantity_per_row(
    db_session: Session, ctx: GroupContext, group: Group, ties: InventoryItem
) -> None:
    """Several objects at once: 3 ties and a single horn go out in one handover."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")

    result = issue_many(
        db_session,
        ctx,
        LOAN_KIND,
        [IssueLine(ties.id, None, 3), IssueLine(horn.id)],
        recipient="Frieda Muster",
    )

    assert [(loan.object_id, loan.quantity) for loan in result.loans] == [
        (ties.id, 3),
        (horn.id, 1),
    ]
    assert not result.skipped


def test_issue_many_skips_a_stock_beyond_its_free_units(
    db_session: Session, ctx: GroupContext, group: Group, ties: InventoryItem
) -> None:
    """25 ties of 20 are skipped with the reason, the horn still goes."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")

    result = issue_many(
        db_session,
        ctx,
        LOAN_KIND,
        [IssueLine(ties.id, None, 25), IssueLine(horn.id)],
        recipient="Frieda Muster",
    )

    assert [loan.object_id for loan in result.loans] == [horn.id]
    assert [line.object_id for line in result.skipped] == [ties.id]
    assert "nur noch 20" in result.skipped[0].reason


# --- web -------------------------------------------------------------------------------------


def test_web_issues_part_of_a_stock_and_shows_the_free_units(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """The form shows "frei: 20 von 20", issuing 4 leaves 16 free on the detail page."""
    log_in(client, keeper, settings)
    form = client.get(f"{WEB}/loans/new", params={"kind": "inventar.item", "object_id": ties.id})
    assert "frei: 20 von 20" in " ".join(form.text.split())

    response = client.post(
        f"{WEB}/loans",
        data={
            "kind": "inventar.item",
            "object_id": str(ties.id),
            "recipient": "Frieda Muster",
            "quantity": "4",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert [loan.quantity for loan in open_loans(db_session, ties)] == [4]
    detail = client.get(f"{WEB}/inventory/clothing/{ties.id}")
    assert "4 von 20 ausgegeben" in " ".join(detail.text.split())


def test_web_takes_back_part_and_writes_off_the_rest(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """Of 5 ties, 3 come back on the form, the 2 left are written off as lost."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")
    log_in(client, keeper, settings)

    back = client.post(
        f"{WEB}/loans/{loan.id}/return", data={"quantity": "3"}, follow_redirects=False
    )
    without_box = client.post(
        f"{WEB}/loans/{loan.id}/write-off", data={"lost_quantity": "2"}, follow_redirects=False
    )
    lost = client.post(
        f"{WEB}/loans/{loan.id}/write-off",
        data={"lost_quantity": "", "lost_note": "Verloren", "confirm": "true"},
        follow_redirects=False,
    )

    assert back.status_code == 303
    assert without_box.status_code == 422
    assert lost.status_code == 303
    assert open_loans(db_session, ties) == []
    db_session.refresh(ties)
    assert ties.quantity == 18


def test_web_write_off_needs_the_right_to_issue_and_the_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    ctx: GroupContext,
    member: User,
    ties: InventoryItem,
) -> None:
    """A member without ``inventar.ausgeben`` gets 403, a stranger 404."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")
    stranger = make_user(db_session, "Otto")
    other = make_group(db_session, "muster", "Brassband Musterhausen")
    add_member(db_session, other, stranger, Role.EDITOR)
    data = {"lost_quantity": "1", "confirm": "true"}

    log_in(client, member, settings)
    forbidden = client.post(f"{WEB}/loans/{loan.id}/write-off", data=data)
    log_in(client, stranger, settings)
    hidden = client.post(f"{WEB}/loans/{loan.id}/write-off", data=data)

    assert forbidden.status_code == 403
    assert hidden.status_code == 404
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [5]


def test_scan_page_issues_a_quantity_per_row(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """The scan list issues 6 ties with the field "Menge" of their row."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/inventory/scan",
        data={
            "mode": "issue",
            "step": "confirm",
            "item": str(ties.id),
            "condition": "",
            "line_note": "",
            "line_quantity": "6",
            "recipient": "Frieda Muster",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303, response.text
    assert [loan.quantity for loan in open_loans(db_session, ties)] == [6]


def test_batch_page_issues_a_quantity_per_row(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """ "Mehrere ausgeben" shows the free units and issues the quantity of the row."""
    log_in(client, keeper, settings)
    page = client.get(f"{WEB}/loans/batch", params={"kind": "inventar.item", "id": ties.id})
    assert "frei: 20 von 20" in " ".join(page.text.split())

    response = client.post(
        f"{WEB}/loans/batch",
        data={
            "kind": "inventar.item",
            "step": "confirm",
            "object_id": str(ties.id),
            "condition": "",
            "quantity": "7",
            "recipient": "Frieda Muster",
            "issued_on": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert [loan.quantity for loan in open_loans(db_session, ties)] == [7]


# --- API -------------------------------------------------------------------------------------


def test_api_issues_returns_and_writes_off_units(
    client: TestClient, idp: FakeIdp, db_session: Session, keeper: User, ties: InventoryItem
) -> None:
    """Issue 5, take 2 back, write 1 off; ItemOut shows the units out, free and the loans."""
    headers = auth(idp, keeper)

    issued = client.post(
        f"{API}/inventory/items/{ties.id}/loans",
        json={"recipient": "Frieda Muster", "quantity": 5},
        headers=headers,
    )
    assert issued.status_code == 201, issued.text
    loan_id = issued.json()["id"]
    assert issued.json()["quantity"] == 5
    back = client.post(
        f"{API}/inventory/loans/{loan_id}/return", json={"quantity": 2}, headers=headers
    )
    lost = client.post(
        f"{API}/loans/{loan_id}/write-off",
        json={"quantity": 1, "note": "Verloren"},
        headers=headers,
    )
    item = client.get(f"{API}/inventory/items/{ties.id}", headers=headers).json()

    assert back.status_code == 200, back.text
    assert lost.status_code == 200, lost.text
    assert lost.json()["written_off"] is True
    assert (item["quantity"], item["issued_quantity"], item["free_quantity"]) == (19, 2, 17)
    assert [entry["quantity"] for entry in item["loans"]] == [2]
    assert item["loan"] is None


def test_api_write_off_refuses_without_right_and_in_another_group(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    member: User,
    ties: InventoryItem,
) -> None:
    """Both write-off routes answer 403 without ``inventar.ausgeben`` and 404 to a stranger."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")
    stranger = make_user(db_session, "Otto")
    other = make_group(db_session, "muster", "Brassband Musterhausen")
    add_member(db_session, other, stranger, Role.EDITOR)
    paths = [f"{API}/loans/{loan.id}/write-off", f"{API}/inventory/loans/{loan.id}/write-off"]

    for path in paths:
        assert client.post(path, json={}, headers=auth(idp, member)).status_code == 403
        assert client.post(path, json={}, headers=auth(idp, stranger)).status_code == 404
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [5]


def test_api_refuses_more_than_free_with_422(
    client: TestClient, idp: FakeIdp, keeper: User, ties: InventoryItem
) -> None:
    """The core route refuses 21 ties of 20."""
    response = client.post(
        f"{API}/loans",
        json={
            "kind": "inventar.item",
            "object_id": str(ties.id),
            "recipient": "Frieda Muster",
            "quantity": 21,
        },
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    assert "nur noch 20" in response.json()["detail"]["message"]


# --- writing off the whole stock (quantity 0) ------------------------------------------------


def write_off_everything(
    client: TestClient, headers: dict[str, str], db: Session, ctx: GroupContext, item: InventoryItem
) -> Any:
    """Issues all units of a stock to one person and writes them all off through the API.

    :param client: Test client.
    :param headers: Authorization header.
    :param db: Database session.
    :param ctx: Group context.
    :param item: The stock.
    :return: The response of the write-off route.
    """
    loan = issue(db, ctx, item, item.quantity, "Frieda Muster")
    return client.post(
        f"{API}/loans/{loan.id}/write-off", json={"quantity": loan.quantity}, headers=headers
    )


@pytest.fixture
def three_ties(db_session: Session, group: Group) -> InventoryItem:
    """A small stock of 3 bow ties.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Schleife", area="clothing", quantity=3)


def test_api_write_off_of_all_units_empties_the_stock_to_zero(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    three_ties: InventoryItem,
) -> None:
    """Writing off all 3 units answers 200, leaves quantity 0, no open loan and nothing free."""
    headers = auth(idp, keeper)

    response = write_off_everything(client, headers, db_session, ctx, three_ties)
    item = client.get(f"{API}/inventory/items/{three_ties.id}", headers=headers)

    assert response.status_code == 200, response.text
    assert open_loans(db_session, three_ties) == []
    assert item.status_code == 200, item.text
    assert (item.json()["quantity"], item.json()["free_quantity"]) == (0, 0)


def test_api_refuses_to_issue_from_an_empty_stock(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    three_ties: InventoryItem,
) -> None:
    """An emptied stock refuses an issue with its own message (422) and stores no loan."""
    headers = auth(idp, keeper)
    assert write_off_everything(client, headers, db_session, ctx, three_ties).status_code == 200

    response = client.post(
        f"{API}/inventory/items/{three_ties.id}/loans",
        json={"recipient": "Otto Muster", "quantity": 1},
        headers=headers,
    )

    assert response.status_code == 409, response.text
    assert "Der Bestand ist leer" in response.text
    assert open_loans(db_session, three_ties) == []


def test_web_detail_page_of_an_empty_stock_renders_the_stock_section(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    three_ties: InventoryItem,
) -> None:
    """A stock with quantity 0 renders (200) and says it is empty instead of "0 von 0"."""
    headers = auth(idp, keeper)
    assert write_off_everything(client, headers, db_session, ctx, three_ties).status_code == 200
    log_in(client, keeper, settings)

    detail = client.get(f"{WEB}/inventory/clothing/{three_ties.id}")

    assert detail.status_code == 200
    text = " ".join(detail.text.split())
    assert "Der Bestand ist leer." in text
    assert "0 von 0" not in text


def test_api_patch_refills_an_empty_stock_and_may_set_zero_without_loans(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    three_ties: InventoryItem,
    ties: InventoryItem,
) -> None:
    """PATCH quantity 5 refills an emptied stock, PATCH quantity 0 empties one without loans."""
    headers = auth(idp, keeper)
    assert write_off_everything(client, headers, db_session, ctx, three_ties).status_code == 200

    refilled = client.patch(
        f"{API}/inventory/items/{three_ties.id}", json={"quantity": 5}, headers=headers
    )
    emptied = client.patch(
        f"{API}/inventory/items/{ties.id}", json={"quantity": 0}, headers=headers
    )

    assert refilled.status_code == 200, refilled.text
    assert refilled.json()["quantity"] == 5
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["quantity"] == 0


# --- account transfer ------------------------------------------------------------------------


def test_account_transfer_keeps_quantity_stock_and_write_off(
    db_session: Session,
    settings: Settings,
    tmp_path: Path,
    ctx: GroupContext,
    group: Group,
    ties: InventoryItem,
) -> None:
    """Two open loans of a stock and a written-off part arrive with their units."""
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")
    issue(db_session, ctx, ties, 3, "Max Muster")
    write_off_loan(db_session, ctx, LOAN_KIND, loan, quantity=1)
    db_session.commit()
    loans = _loan_data(db_session, group)
    assert sorted((entry["quantity"], entry["stock"], entry["written_off"]) for entry in loans) == [
        (1, True, True),
        (3, True, False),
        (4, True, False),
    ]
    entry = item_entry("K-1", "Krawatte", id=str(ties.id), quantity=19)

    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "neu",
                "name": "Brassband Musterhausen",
                "modules": {"inventar": {"items": [entry]}},
                "loans": loans,
            }
        ],
    )

    arrived = db_session.scalars(select(Loan).where(Loan.object_id != ties.id)).all()
    assert not any("zweite offene" in note for note in notes)
    assert sorted((a.quantity, a.stock, a.written_off, a.returned_on is None) for a in arrived) == [
        (1, True, True, False),
        (3, True, False, True),
        (4, True, False, True),
    ]


def test_loans_count_against_the_stock_in_the_database(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """The sum of open quantities never exceeds the stock after several issues."""
    for units in (6, 6, 6):
        issue(db_session, ctx, ties, units, "Frieda Muster")
    with pytest.raises(LoanError):
        issue_loan(db_session, ctx, LOAN_KIND, ties.id, recipient="Max Muster", quantity=3)

    total = db_session.scalar(
        select(func.sum(Loan.quantity)).where(Loan.object_id == ties.id, Loan.returned_on.is_(None))
    )
    assert total == 18


# --- write-off needs the right to change the stock (#483) ------------------------------------


def role_member(db: Session, group: Group, name: str, *permissions: str) -> User:
    """Creates a member whose only role grants exactly the given permissions.

    :param db: Database session of the test.
    :param group: The group the user joins.
    :param name: Display name of the user.
    :param permissions: Permissions of the role, e.g. ``inventar.ausgeben``.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=entry) for entry in permissions]
    db.add(role)
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """A second group of the same account with the inventory switched on, the partner group.

    :param db_session: Database session of the test.
    :param group: The owner group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def partner(db_session: Session, youth: Group) -> User:
    """A member of the partner group who may read, issue and write in that group.

    :param db_session: Database session of the test.
    :param youth: The partner group.
    :return: The user.
    """
    return role_member(
        db_session, youth, "Jonas", "inventar.lesen", "inventar.ausgeben", "inventar.schreiben"
    )


def partner_loan(db: Session, youth: Group, user: User, ties: InventoryItem, units: int) -> Loan:
    """Issues units of the shared stock from the partner group and commits.

    :param db: Database session.
    :param youth: The partner group.
    :param user: The partner member who issues.
    :param ties: The stock of the owner group.
    :param units: Units to issue.
    :return: The loan, owned by the partner group.
    """
    ctx = load_group_context(youth.slug, user, db)
    return issue(db, ctx, ties, units, "Frieda Muster")


def test_api_write_off_of_a_partner_at_level_issue_answers_403(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    partner: User,
    ties: InventoryItem,
) -> None:
    """At level ``issue`` both write-off routes answer 403 even with ``inventar.schreiben``."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    loan = partner_loan(db_session, youth, partner, ties, 5)
    base = "/api/v1/g/jugend"

    core = client.post(
        f"{base}/loans/{loan.id}/write-off", json={"quantity": 1}, headers=auth(idp, partner)
    )
    inventory = client.post(
        f"{base}/inventory/loans/{loan.id}/write-off",
        json={"quantity": 1},
        headers=auth(idp, partner),
    )

    assert (core.status_code, inventory.status_code) == (403, 403)
    assert "bearbeiten" in core.json()["detail"]["message"]
    db_session.refresh(ties)
    assert ties.quantity == 20
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [5]


def test_web_return_form_of_a_partner_at_level_issue_has_no_write_off_section(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    partner: User,
    ties: InventoryItem,
) -> None:
    """The return form offers no "Als verloren ausbuchen"; a POST gets 403, the stock stays."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    loan = partner_loan(db_session, youth, partner, ties, 5)
    log_in(client, partner, settings)

    form = client.get(f"/g/jugend/loans/{loan.id}/return")
    refused = client.post(
        f"/g/jugend/loans/{loan.id}/write-off",
        data={"lost_quantity": "1", "confirm": "true"},
        follow_redirects=False,
    )

    assert form.status_code == 200
    assert 'id="verloren"' not in form.text
    assert refused.status_code == 403
    db_session.refresh(ties)
    assert ties.quantity == 20
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [5]


def test_a_partner_at_level_write_may_write_off(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    partner: User,
    ties: InventoryItem,
) -> None:
    """At level ``write`` the form shows the section and the API lowers the stock of the owner."""
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    loan = partner_loan(db_session, youth, partner, ties, 5)
    log_in(client, partner, settings)

    form = client.get(f"/g/jugend/loans/{loan.id}/return")
    lost = client.post(
        f"/api/v1/g/jugend/loans/{loan.id}/write-off",
        json={"quantity": 2},
        headers=auth(idp, partner),
    )

    assert 'id="verloren"' in form.text
    assert lost.status_code == 200, lost.text
    db_session.refresh(ties)
    assert ties.quantity == 18
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [3]


def test_write_off_after_the_grant_is_gone_answers_403_but_the_return_still_works(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    partner: User,
    ties: InventoryItem,
) -> None:
    """A grant that vanished with the loan open (as a move across accounts does) stops write-off."""
    share = set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    loan = partner_loan(db_session, youth, partner, ties, 5)
    # ``revoke_grant`` refuses while loans are open, so the row goes the way a listener removes it
    db_session.delete(grant_in_group(db_session, group, share.id))
    db_session.commit()
    headers = auth(idp, partner)

    lost = client.post(
        f"/api/v1/g/jugend/inventory/loans/{loan.id}/write-off", json={}, headers=headers
    )
    back = client.post(
        f"/api/v1/g/jugend/inventory/loans/{loan.id}/return", json={"quantity": 2}, headers=headers
    )

    assert lost.status_code == 403
    assert back.status_code == 200, back.text
    db_session.refresh(ties)
    assert ties.quantity == 20
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [3]


def test_own_member_with_issue_but_without_write_may_not_write_off(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    db_session: Session,
    group: Group,
    ctx: GroupContext,
    ties: InventoryItem,
) -> None:
    """In the owner group ``inventar.ausgeben`` alone is not enough: API 403, no section."""
    clerk = role_member(db_session, group, "Karl", "inventar.lesen", "inventar.ausgeben")
    loan = issue(db_session, ctx, ties, 5, "Frieda Muster")

    lost = client.post(
        f"{API}/loans/{loan.id}/write-off", json={"quantity": 1}, headers=auth(idp, clerk)
    )
    log_in(client, clerk, settings)
    form = client.get(f"{WEB}/loans/{loan.id}/return")

    assert lost.status_code == 403
    assert form.status_code == 200 and 'id="verloren"' not in form.text
    db_session.refresh(ties)
    assert ties.quantity == 20


# --- account import does not trust "stock" (#483) ---------------------------------------------


def stock_loan(object_id: str, name: str, units: int, kind: str = "inventar.item") -> dict:
    """Builds an open loan entry of a hand-made archive that claims to be one of a stock.

    :param object_id: Id of the object in the archive.
    :param name: Recipient.
    :param units: Units of the loan.
    :param kind: Loan kind of the object.
    :return: The entry.
    """
    return {
        "kind": kind,
        "object": object_id,
        "recipient_name": name,
        "issued_on": "2025-03-01",
        "returned_on": None,
        "stock": True,
        "quantity": units,
    }


def test_import_treats_a_single_item_with_stock_loans_as_single(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A single item (quantity 1) with two open ``stock`` loans keeps one and notes the other."""
    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "neu",
                "name": "Brassband Musterhausen",
                "modules": {"inventar": {"items": [item_entry("T-1", "Tenorhorn", id="i1")]}},
                "loans": [stock_loan("i1", "Frieda Muster", 1), stock_loan("i1", "Max Muster", 1)],
            }
        ],
    )

    loans = db_session.scalars(select(Loan)).all()
    assert [(entry.recipient_name, entry.stock) for entry in loans] == [("Frieda Muster", False)]
    assert notes.count("Eine zweite offene Ausleihe desselben Eintrags wurde übersprungen.") == 1


def test_import_skips_open_units_beyond_the_stock(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A stock of 5 with open loans of 3 and 3 keeps the first and skips the second with a note."""
    entry = item_entry("K-1", "Krawatte", id="i1", quantity=5)

    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "neu",
                "name": "Brassband Musterhausen",
                "modules": {"inventar": {"items": [entry]}},
                "loans": [stock_loan("i1", "Frieda Muster", 3), stock_loan("i1", "Max Muster", 3)],
            }
        ],
    )

    loans = db_session.scalars(select(Loan)).all()
    assert [(a.recipient_name, a.quantity, a.stock) for a in loans] == [("Frieda Muster", 3, True)]
    assert "Eine offene Ausgabe mit mehr Einheiten als der Bestand wurde übersprungen." in notes


def test_import_treats_a_score_set_with_stock_loans_as_single(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A score set has no stocks: two open ``stock`` loans give one single loan and a note."""
    score_set = {"id": "s1", "piece": {"title": "Polka"}, "status": "complete", "files": []}
    loans = [
        stock_loan("s1", "Frieda Muster", 4, "noten.score_set"),
        stock_loan("s1", "Max Muster", 4, "noten.score_set"),
    ]

    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "neu",
                "name": "Brassband Musterhausen",
                "score_sets": [score_set],
                "loans": loans,
            }
        ],
    )

    arrived = db_session.scalars(select(Loan)).all()
    assert [(a.recipient_name, a.quantity, a.stock) for a in arrived] == [
        ("Frieda Muster", 1, False)
    ]
    assert "Eine zweite offene Ausleihe desselben Eintrags wurde übersprungen." in notes


# --- quantity 0 in the form ---------------------------------------------------------------------


def test_web_issue_with_quantity_zero_is_refused_not_turned_into_one(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """A quantity of 0 gives 422 with the message of the form and stores no loan."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/loans",
        data={
            "kind": "inventar.item",
            "object_id": str(ties.id),
            "recipient": "Frieda Muster",
            "quantity": "0",
        },
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert "mindestens 1" in response.text
    assert open_loans(db_session, ties) == []


# --- review: handover page, scan return, confirmation, list filter ---------------------------


def test_handover_page_takes_back_part_of_a_stock(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    group: Group,
    ties: InventoryItem,
) -> None:
    """In a handover of ties and a horn, 2 of 5 ties come back, the horn stays out."""
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    result = issue_many(
        db_session,
        ctx,
        LOAN_KIND,
        [IssueLine(ties.id, None, 5), IssueLine(horn.id)],
        recipient="Frieda Muster",
    )
    db_session.commit()
    tie_loan, horn_loan = result.loans
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/loans/{tie_loan.id}/handover")
    response = client.post(
        f"{WEB}/loans/{tie_loan.id}/handover",
        data={
            "row": [str(tie_loan.id), str(horn_loan.id)],
            "take": [str(tie_loan.id)],
            "condition": ["", ""],
            "quantity": ["2", ""],
        },
        follow_redirects=False,
    )

    assert page.status_code == 200
    assert response.status_code == 303
    assert [entry.quantity for entry in open_loans(db_session, ties)] == [3]
    assert len(open_loans(db_session, horn)) == 1
    closed = db_session.scalars(
        select(Loan).where(Loan.object_id == ties.id, Loan.returned_on.is_not(None))
    ).one()
    assert closed.quantity == 2


def test_scan_return_refuses_a_stock_out_to_several_recipients(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """With two open loans of the stock the scan names ``SEVERAL_OUT``; with one it fits."""
    first = issue(db_session, ctx, ties, 5, "Frieda Muster")
    issue(db_session, ctx, ties, 3, "Max Muster")

    _found, problem = find_scanned(db_session, ctx, ties.number, RETURN_MODE)
    return_loan(db_session, ctx, first)
    db_session.commit()
    _found, after = find_scanned(db_session, ctx, ties.number, RETURN_MODE)

    assert problem == SEVERAL_OUT
    assert after is None


def test_confirming_the_list_confirms_every_loan_of_a_stock(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    ctx: GroupContext,
    ties: InventoryItem,
) -> None:
    """A member with two loans of the stock confirms both with one click on the list."""
    holder = role_member(db_session, group, "Erika", "inventar.eigene")
    membership_id = db_session.scalars(
        select(Membership.id).where(
            Membership.group_id == group.id, Membership.user_id == holder.id
        )
    ).one()
    for units in (3, 2):
        issue_loan(
            db_session,
            ctx,
            LOAN_KIND,
            ties.id,
            recipient="",
            membership_id=membership_id,
            quantity=units,
        )
    db_session.commit()
    log_in(client, holder, settings)

    response = client.post(
        f"{WEB}/inventory/mine/confirm",
        data={"item": [str(ties.id)], "terms": [terms_digest(None)]},
        follow_redirects=False,
    )

    assert response.status_code == 303
    loans = open_loans(db_session, ties)
    assert sorted(entry.quantity for entry in loans) == [2, 3]
    assert all(entry.confirmed_at is not None for entry in loans)


def test_api_shows_a_second_handover_as_open_until_confirmed(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    ctx: GroupContext,
    ties: InventoryItem,
) -> None:
    """After a confirmed first loan a second one of the same stock is open again (#1444)."""
    holder = role_member(db_session, group, "Erika", "inventar.eigene")
    membership_id = db_session.scalars(
        select(Membership.id).where(
            Membership.group_id == group.id, Membership.user_id == holder.id
        )
    ).one()
    headers = auth(idp, holder)
    mine = f"{API}/inventory/mine"

    def hand_over(units: int) -> dict:
        """Issues units to the member and reads the item as the app does.

        :param units: Units of the stock.
        :return: The only item of the list.
        """
        issue_loan(
            db_session,
            ctx,
            LOAN_KIND,
            ties.id,
            recipient="",
            membership_id=membership_id,
            quantity=units,
        )
        db_session.commit()
        [item] = client.get(mine, headers=headers).json()
        return item

    def confirm(item: dict) -> dict:
        """Confirms the item with the terms just read.

        :param item: The item as listed.
        :return: The item of the answer.
        """
        line = {"item_id": item["item_id"], "terms_digest": item["terms_digest"]}
        answer = client.post(f"{mine}/confirm", headers=headers, json={"items": [line]})
        assert answer.status_code == 200
        [confirmed] = answer.json()
        return confirmed

    assert confirm(hand_over(3))["confirmed_at"] is not None

    second = hand_over(2)
    assert (second["quantity"], second["confirmed_at"]) == (5, None)
    assert confirm(second)["confirmed_at"] is not None


def test_list_filter_shows_a_partly_issued_stock_as_issued_and_available(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    ctx: GroupContext,
    keeper: User,
    ties: InventoryItem,
) -> None:
    """5 of 20 out: ``issued`` and ``available`` both list it; with all 20 out only ``issued``."""
    issue(db_session, ctx, ties, 5, "Frieda Muster")
    headers = auth(idp, keeper)

    def names(status: str) -> list[str]:
        """Names of the items the API list shows for a status.

        :param status: ``issued`` or ``available``.
        :return: The names.
        """
        rows = client.get(f"{API}/inventory/items", params={"status": status}, headers=headers)
        return [row["name"] for row in rows.json()["items"]]

    partly = (names("issued"), names("available"))
    issue(db_session, ctx, ties, 15, "Max Muster")
    fully = (names("issued"), names("available"))

    assert partly == (["Krawatte"], ["Krawatte"])
    assert fully == (["Krawatte"], [])


# --- finishing a count and the export with units out (#483) ----------------------------------


def counted_entry_of(
    db: Session, group: Group, keeper: User, item: InventoryItem, counted: int
) -> Any:
    """Starts a count and ticks off the entry of one stock with a counted quantity.

    :param db: Database session.
    :param group: The group.
    :param keeper: Who counts.
    :param item: The stock.
    :param counted: Quantity found in the store.
    :return: The open count.
    """
    count = start_count(db, group, keeper.id, None, None)
    entry = next(entry for entry in count.entries if entry.item_id == item.id)
    check_entry(db, entry, EntryValues(counted_quantity=counted), keeper.id)
    return count


def test_finish_count_adopting_quantities_adds_the_units_out_to_the_counted_ones(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User
) -> None:
    """Stock 10 with 3 out expects 7; counted 6 and adopted gives a quantity of 6 + 3 = 9."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=10)
    issue(db_session, ctx, stock, 3, "Frieda Muster")
    count = counted_entry_of(db_session, group, keeper, stock, 6)
    entry = next(entry for entry in count.entries if entry.item_id == stock.id)
    assert entry.expected_quantity == 7

    finish_count(db_session, count, keeper.id, adopt_quantities=True)
    db_session.refresh(stock)

    assert count.finished_at is not None
    assert stock.quantity == 9


@pytest.mark.parametrize(
    ("move", "counted", "quantity"),
    [
        ("issue", 30, 40),
        ("return", 30, 40),
        ("lose", 30, 38),
        ("nothing", 0, 10),
        ("issue", 0, 15),
        ("issue", 28, 38),
    ],
)
def test_units_that_move_after_counting_leave_the_stock_right(
    db_session: Session,
    ctx: GroupContext,
    group: Group,
    keeper: User,
    move: str,
    counted: int,
    quantity: int,
) -> None:
    """Of 40 units 10 are out, 30 should lie in the store; a count is open for days (#1075)."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=40)
    loan = issue(db_session, ctx, stock, 10, "Frieda Muster")
    count = counted_entry_of(db_session, group, keeper, stock, counted)
    if move == "issue":
        issue(db_session, ctx, stock, 5, "Max Muster")
    elif move == "return":
        return_loan(db_session, ctx, loan)
    elif move == "lose":
        write_off_loan(db_session, ctx, LOAN_KIND, loan, quantity=2, note="weg")

    finish_count(db_session, count, keeper.id, adopt_quantities=True)
    db_session.refresh(stock)

    assert stock.quantity == quantity
    assert deviation(count.entries[0]) == counted - 30


def test_the_target_follows_what_was_issued_before_counting(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User
) -> None:
    """Units issued between the start and the counting are no deviation; a note counts nothing."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=40)
    count = start_count(db_session, group, keeper.id, None, None)
    entry = count.entries[0]
    issue(db_session, ctx, stock, 5, "Max Muster")
    check_entry(db_session, entry, EntryValues(35), keeper.id)
    assert (entry.expected_quantity, target(entry), entry_state(entry)) == (40, 35, "found")

    issue(db_session, ctx, stock, 5, "Frieda Muster")
    check_entry(
        db_session, entry, EntryValues(35, note="oben im Schrank", recounted=False), keeper.id
    )
    assert target(entry) == 35
    check_entry(db_session, entry, EntryValues(35), keeper.id)
    assert target(entry) == 30
    check_entry(db_session, entry, EntryValues(None), keeper.id)
    assert (entry.shelf_quantity, target(entry)) == (None, 40)


def test_a_stock_that_was_out_completely_is_on_the_list(
    db_session: Session,
    ctx: GroupContext,
    group: Group,
    keeper: User,
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
) -> None:
    """Every unit is out at the start and comes back before the counting: nothing is off (#1148)."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=10)
    loan = issue(db_session, ctx, stock, 10, "Frieda Muster")
    count = start_count(db_session, group, keeper.id, None, None)
    entry = count.entries[0]
    assert (entry.listed, entry.expected_quantity, summary(db_session, count).added) == (True, 0, 0)
    return_loan(db_session, ctx, loan)
    check_entry(db_session, entry, EntryValues(10), keeper.id)
    db_session.commit()

    assert (target(entry), deviation(entry), entry_state(entry)) == (10, 0, "found")
    assert list_entries(db_session, count, "deviation") == ([], 0)
    log_in(client, keeper, settings)
    page = client.get(f"{WEB}/inventory/counts/{count.id}").text
    assert "Soll: 10 Stück" in page
    assert "nicht auf der Liste" not in page
    answer = client.get(
        f"{API}/inventory/counts/{count.id}/entries", headers=auth(idp, keeper)
    ).json()
    shown = answer["items"][0]
    assert (shown["listed"], shown["expected_quantity"], shown["state"]) == (True, 10, "found")

    finish_count(db_session, count, keeper.id)
    db_session.commit()
    told = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == stock.id, ObjectEvent.event == "counted")
    ).one()
    assert (told.data["counted"], told.data["expected"]) == (10, 10)


def test_nothing_is_missing_of_a_stock_that_is_out(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User
) -> None:
    """An empty shelf is right when every unit is out, it is not offered for retiring."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=4)
    count = start_count(db_session, group, keeper.id, None, None)
    issue(db_session, ctx, stock, 4, "Max Muster")
    check_entry(db_session, count.entries[0], EntryValues(0), keeper.id)
    finish_count(db_session, count, keeper.id, adopt_quantities=True)
    db_session.refresh(stock)

    assert (stock.quantity, entry_state(count.entries[0])) == (4, "found")
    assert missing_entries(db_session, count) == []
    assert count_figures(db_session, group)["inventar.count_missing"] == 0
    # The history says the same as the count, not that the stock is missing
    told = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == stock.id, ObjectEvent.event == "counted")
    ).one()
    assert present_item_event("counted", told.data)["result"] == "0 von 0 Stück"


def test_a_stock_that_came_back_and_is_not_found_is_missing_everywhere(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User
) -> None:
    """All out at the start, back before the counting, nothing there: list and figure agree."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=4)
    loan = issue(db_session, ctx, stock, 4, "Frieda Muster")
    count = start_count(db_session, group, keeper.id, None, None)
    return_loan(db_session, ctx, loan)
    check_entry(db_session, count.entries[0], EntryValues(0), keeper.id)
    finish_count(db_session, count, keeper.id)

    assert missing_entries(db_session, count) == [count.entries[0]]
    assert count_figures(db_session, group)["inventar.count_missing"] == 1


@pytest.mark.parametrize("counted", [6, 0])
def test_a_result_from_before_the_update_is_adopted_as_before(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User, counted: int
) -> None:
    """Without the units of that moment the counted ones and those out now make the stock."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=10)
    issue(db_session, ctx, stock, 3, "Frieda Muster")
    count = counted_entry_of(db_session, group, keeper, stock, counted)
    count.entries[0].shelf_quantity = None

    finish_count(db_session, count, keeper.id, adopt_quantities=True)
    db_session.refresh(stock)

    assert stock.quantity == counted + 3


def test_two_write_offs_of_one_stock_add_up(
    db_session: Session, db_connection: Connection, ctx: GroupContext, group: Group
) -> None:
    """The session knows the item from before the other write-off and reads it again (#1075)."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=40)
    db_session.flush()
    # The other request, past this session
    db_connection.execute(
        update(InventoryItem).where(InventoryItem.id == stock.id).values(quantity=38)
    )
    assert stock.quantity == 40

    write_off_units(db_session, stock.id, 3)
    db_session.flush()
    db_session.refresh(stock)

    assert stock.quantity == 35


def test_finish_count_without_adopting_keeps_the_quantity(
    db_session: Session, ctx: GroupContext, group: Group, keeper: User
) -> None:
    """The same count finished without ``adopt_quantities`` leaves the quantity at 10."""
    stock = make_inventory_item(db_session, group, "Notenmappe", area="clothing", quantity=10)
    issue(db_session, ctx, stock, 3, "Frieda Muster")
    count = counted_entry_of(db_session, group, keeper, stock, 6)

    finish_count(db_session, count, keeper.id, adopt_quantities=False)
    db_session.refresh(stock)

    assert count.finished_at is not None
    assert stock.quantity == 10


def export_status(db: Session, ctx: GroupContext, item: InventoryItem) -> object:
    """Builds the export of the group and reads the status cell of one item.

    :param db: Database session.
    :param ctx: Group context.
    :param item: The item.
    :return: Its status text.
    """
    export = build_export(db, ctx, None, ItemFilters())
    name_at, status_at = export.keys.index("name"), export.keys.index("status")
    rows = [row for row in export.rows if row[name_at] == item.name]
    assert len(rows) == 1
    return rows[0][status_at]


def test_export_names_an_emptied_stock_without_loans_empty(
    db_session: Session, ctx: GroupContext, group: Group
) -> None:
    """A stock of quantity 0 without open loans has the status Leer."""
    empty = make_inventory_item(db_session, group, "Leere Kiste", area="clothing", quantity=0)

    assert export_status(db_session, ctx, empty) == "Leer"


def test_export_names_a_stock_with_free_and_issued_units_partly_issued(
    db_session: Session, ctx: GroupContext, ties: InventoryItem
) -> None:
    """20 ties with 5 out have the status Teilweise ausgegeben, all 20 out Ausgegeben."""
    issue(db_session, ctx, ties, 5, "Frieda Muster")
    assert export_status(db_session, ctx, ties) == "Teilweise ausgegeben"

    issue(db_session, ctx, ties, 15, "Otto Muster")
    assert export_status(db_session, ctx, ties) == "Ausgegeben"
