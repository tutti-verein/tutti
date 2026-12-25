# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a request does once the other one is through that it had to wait for (#1259).

What it wanted to change may be gone by then, that is a page not found and no failure. And two
requests that need the same rows take them in the order of ``change_seq.py``, so neither ends as
the victim of a deadlock: groups that share their inventory with each other, and a donor who is a
person of the card index. All people and clubs are invented.
"""

import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session, sessionmaker

from tests.accounting_helpers import make_books
from tests.api_helpers import api_member
from tests.expense_helpers import hand_in, join, make_expense_books
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.race_helpers import race
from tests.register_link_helpers import make_person
from tests.test_lock_order import signed_in
from tests.test_races import SLUG, context, factory, make_club  # noqa: F401 - with a fixture
from tutti.access import GroupContext, load_group_context
from tutti.change_seq import lock_groups_on
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.membership import remove_member
from tutti.groups.role_admin import Actor, create_role, delete_role
from tutti.loans.kinds import LoanKind
from tutti.loans.service import issue_companions, issue_loan, loan_in_group, return_loan
from tutti.loans.slip import HandoverLine, return_handover
from tutti.models import (
    AccountingDocument,
    AccountingDonation,
    AccountingDonor,
    AccountingSettings,
    ExpenseStatus,
    Group,
    GroupRole,
    InventoryCategory,
    InventoryCount,
    InventoryItem,
    InventoryShare,
    Loan,
    Membership,
    RegisterPerson,
    Role,
    ShareLevel,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import documents, donors, expenses, years
from tutti.modules.buchhaltung.donors import DonorValues
from tutti.modules.inventar.attachments import lock_item
from tutti.modules.inventar.batch import ReturnLine, return_batch
from tutti.modules.inventar.counts import (
    EntryValues,
    check_entry,
    finish_count,
    retire_missing,
    start_count,
)
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOANS
from tutti.modules.inventar.loans import write_off_units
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
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import revoke_grant, set_grant
from tutti.modules.mitglieder.people import delete_person

# ruff: noqa: F811 - the fixtures are parameters of the tests

# One worker for all of them, they share the migrated template with ``test_races.py``
pytestmark = pytest.mark.xdist_group("races")

# The first statement that locks a group: on its own, or with its next change number
LOCKS_A_GROUP = ("SELECT groups.id \nFROM groups", "UPDATE groups SET change_seq")
# The last statement of ``lock_books``
LOCKS_THE_BOOKS = "SELECT accounts.id \nFROM accounts"


# --- What was deleted during the wait -------------------------------------------------------------


@pytest.mark.parametrize(
    ("gone", "way", "method", "path", "body"),
    [
        ("member", "api", "PUT", "members/{member}/roles", {"role_ids": ["{role}"]}),
        ("member", "web", "POST", "admin/members/{member}/roles", {"role": "{role}"}),
        ("member", "api", "PUT", "roles/{role}/members/{member}", None),
        ("member", "web", "POST", "admin/roles/{role}/members", {"membership_id": "{member}"}),
        ("member", "api", "DELETE", "roles/{role}/members/{member}", None),
        ("role", "api", "PUT", "roles/{role}", {"name": "Neu", "permissions": []}),
        ("role", "web", "POST", "admin/roles/{role}", {"name": "Neu"}),
        ("main", "api", "POST", "inventory/items/{main}/parts", {"item_ids": ["{part}"]}),
        ("main", "api", "PATCH", "inventory/items/{part}", {"parent_id": "{main}"}),
        ("part", "api", "PATCH", "inventory/items/{part}", {"parent_id": "{main}"}),
    ],
)
def test_what_was_deleted_during_the_wait_is_not_found(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    gone: str,
    way: str,
    method: str,
    path: str,
    body: dict[str, object] | None,
) -> None:
    """A member, a role or an item that is gone answers 404, not with a failure of the server."""
    with factory() as db:
        group, iris = make_club(db, "inventar")
        caller = api_member(db, group, Role.EDITOR)
        # Else the request may wait there already, before it has read anything
        caller.last_seen_on = today()
        member = add_member(db, group, make_user(db, "Dora"), Role.MEMBER)
        role = create_role(db, group, "Eigene", [], Actor.of(iris))
        rows = {"member": member, "role": role}
        for name in ("main", "part"):
            rows[name] = make_inventory_item(db, group, name)
        db.commit()
        ids = {name: row.id for name, row in rows.items()}
        group_id, iris_id, user_id = group.id, iris.id, caller.user_id

    def delete(db: Session) -> None:
        """Deletes the object a moment earlier.

        :param db: Session of the other request.
        """
        group, actor = db.get_one(Group, group_id), Actor.of(db.get_one(User, iris_id))
        if gone == "member":
            remove_member(db, group, db.get_one(Membership, ids["member"]), actor)
        elif gone == "role":
            delete_role(db, group, db.get_one(GroupRole, ids["role"]), actor)
        else:
            delete_item(db, db.get_one(InventoryItem, ids[gone]))

    def filled(value: object) -> object:
        """Puts the ids into what is sent.

        :param value: A text, or a list of them.
        :return: The same with the ids.
        """
        if isinstance(value, list):
            return [filled(each) for each in value]
        return value.format(**ids) if isinstance(value, str) else value

    client, headers = signed_in(app, factory, settings, user_id, way)
    sent = None if body is None else {name: filled(value) for name, value in body.items()}
    url = f"/{'api/v1/' if way == 'api' else ''}g/{SLUG}/{filled(path)}"

    def change(db: Session) -> int:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code of the answer.
        """
        kept = {"json": sent} if way == "api" else {"data": sent}
        return client.request(method, url, headers=headers, **kept).status_code

    _first, second = race(factory, delete, change)

    assert second == 404, second


@pytest.mark.parametrize("what", ["receipt", "balances"])
def test_books_that_were_deleted_during_the_wait_are_not_found(
    app: FastAPI, factory: sessionmaker, settings: Settings, what: str
) -> None:
    """The same for a receipt and for the fiscal year whose opening balances are entered."""
    with factory() as db:
        books = make_books(db, settings, SLUG)
        caller = api_member(db, books.group, Role.EDITOR)
        caller.last_seen_on = today()
        document_id = books.document().id
        db.commit()
        group_id, account_id, year_id = books.group.id, books.group.account_id, books.year.id
        bank_id, user_id = books.bank.id, caller.user_id

    def delete(db: Session) -> None:
        """Deletes the receipt or the year a moment earlier.

        :param db: Session of the other request.
        """
        if what == "receipt":
            document = db.get_one(AccountingDocument, document_id)
            documents.delete_document(db, settings, db.get_one(Group, group_id), document)
        else:
            years.delete_year(db, account_id, year_id)

    client, headers = signed_in(app, factory, settings, user_id, "api")

    def change(db: Session) -> int:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code of the answer.
        """
        base = f"/api/v1/g/{SLUG}/accounting"
        if what == "receipt":
            path, sent = f"{base}/documents/{document_id}", {"issuer": "Musikhaus"}
            return client.patch(path, headers=headers, json=sent).status_code
        path = f"{base}/setup/fiscal-years/{year_id}/opening-balances"
        row = {"money_account_id": str(bank_id), "amount": "5.00"}
        return client.put(path, headers=headers, json={"balances": [row]}).status_code

    _first, second = race(factory, delete, change)

    assert second == 404, second


# --- Lending to somebody who is gone --------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "way", "expected", "message"),
    [
        ("member", "api", 422, "Dieses Mitglied gibt es in der Gruppe nicht."),
        ("member", "web", 422, "Dieses Mitglied gibt es in der Gruppe nicht."),
        ("person", "api", 422, "Diese Person steht nicht in der Mitgliederkartei."),
    ],
)
def test_a_loan_to_somebody_just_gone_says_so(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    who: str,
    way: str,
    expected: int,
    message: str,
) -> None:
    """The item is free, so nobody is told that it is lent already."""
    with factory() as db:
        group, iris = make_club(db)
        switch_modules(db, group, {"mitglieder", "inventar"})
        caller = api_member(db, group, Role.EDITOR)
        caller.last_seen_on = today()
        member = add_member(db, group, make_user(db, "Dora Beispiel"), Role.MEMBER)
        person = make_person(db, group.account, "7")
        item_id = make_inventory_item(db, group).id
        db.commit()
        group_id, iris_id, user_id = group.id, iris.id, caller.user_id
        member_id, person_id = member.id, person.id

    def leave(db: Session) -> None:
        """The recipient goes a moment earlier.

        :param db: Session of the other request.
        """
        if who == "member":
            actor = Actor.of(db.get_one(User, iris_id))
            remove_member(db, db.get_one(Group, group_id), db.get_one(Membership, member_id), actor)
        else:
            delete_person(db, context(db, iris_id), db.get_one(RegisterPerson, person_id))

    client, headers = signed_in(app, factory, settings, user_id, way)

    def lend(db: Session) -> tuple[int, str]:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code and text of the answer.
        """
        recipient = {"recipient": "Dora Beispiel"}
        if who == "person":
            recipient = {"recipient": "", "register_person_id": str(person_id)}
        if way == "api":
            path = f"/api/v1/g/{SLUG}/inventory/items/{item_id}/loans"
            answer = client.post(path, headers=headers, json=recipient)
        else:
            sent = {"kind": ITEM_LOANS.key, "object_id": str(item_id), **recipient}
            answer = client.post(f"/g/{SLUG}/loans", data=sent)
        return answer.status_code, answer.text

    _first, second = race(factory, leave, lend)

    assert not isinstance(second, Exception), second
    assert second[0] == expected, second
    assert message in second[1]
    with factory() as db:
        assert db.scalars(select(Loan)).all() == []


# --- Groups that share their inventory with each other --------------------------------------------


@dataclass(frozen=True)
class Shared:
    """Two groups of a club, each of which shows its inventory to the other one.

    :param low: The group with the lower id, which has to be locked first.
    :param high: The other group.
    :param low_stock: Several equal things of the lower group.
    :param stock: The same of the higher group.
    :param main: An item of the higher group.
    :param other: Another one of it, with a category.
    :param category: The category.
    :param user: Somebody with every right in both groups.
    """

    low: uuid.UUID
    high: uuid.UUID
    low_stock: uuid.UUID
    stock: uuid.UUID
    main: uuid.UUID
    other: uuid.UUID
    category: uuid.UUID
    user: uuid.UUID


@pytest.fixture
def shared(factory: sessionmaker) -> Shared:
    """Creates the two groups.

    :param factory: Sessions that really commit.
    :return: The ids.
    """
    with factory() as db:
        one, user = make_club(db, "inventar")
        two = make_group(db, "stadt", "Stadtkapelle Musterstadt", account=one.account)
        two.enabled_modules = [*two.enabled_modules, "inventar"]
        add_member(db, two, user, Role.EDITOR)
        low, high = sorted((one, two), key=lambda group: group.id)
        low.slug, high.slug = "low", "high"
        set_grant(db, low, high.id, ShareLevel.READ)
        set_grant(db, high, low.id, ShareLevel.READ)
        category = create_category(db, high, "instrument", "Blech")
        other = make_inventory_item(db, high, "Mundstück")
        other.category_id = category.id
        found = Shared(
            low=low.id,
            high=high.id,
            low_stock=make_inventory_item(db, low, "Notenpult", quantity=5).id,
            stock=make_inventory_item(db, high, "Notenpult", quantity=5).id,
            main=make_inventory_item(db, high, "Horn").id,
            other=other.id,
            category=category.id,
            user=user.id,
        )
        db.commit()
        return found


def change_quantity(db: Session, shared: Shared) -> None:
    """Changes how many of a thing there are."""
    item = db.get_one(InventoryItem, shared.stock)
    update_item(db, item, ItemValues(name=item.name, number=item.number, quantity=4))


def rename_item(db: Session, shared: Shared) -> None:
    """Renames a single item, for which the quantity needs no lock."""
    item = db.get_one(InventoryItem, shared.main)
    update_item(db, item, ItemValues(name="Waldhorn", number=item.number))


def new_item(db: Session, shared: Shared) -> None:
    """Enters an item."""
    make_inventory_item(db, db.get_one(Group, shared.high), "Flöte")


def note_an_attachment(db: Session, shared: Shared) -> None:
    """Changes an item under the lock of its attachments."""
    lock_item(db, shared.main)
    db.get_one(InventoryItem, shared.main).note = "Mit Koffer"


def rename_category(db: Session, shared: Shared) -> None:
    """Renames a category, whose items carry the name."""
    update_category(db, db.get_one(InventoryCategory, shared.category), "Blechbläser", "BLB", None)


CHANGES: dict[str, Callable[[Session, Shared], object]] = {
    "write off": lambda db, shared: write_off_units(db, shared.stock, 1),
    "quantity": change_quantity,
    "rename": rename_item,
    "new": new_item,
    "set": lambda db, shared: add_part(
        db, db.get_one(InventoryItem, shared.main), db.get_one(InventoryItem, shared.other)
    ),
    "attachment": note_an_attachment,
    "retire": lambda db, shared: retire_item(
        db, db.get_one(InventoryItem, shared.main), today(), None
    ),
    "delete": lambda db, shared: delete_item(db, db.get_one(InventoryItem, shared.main)),
    "category": rename_category,
    "grant": lambda db, shared: set_grant(
        db, db.get_one(Group, shared.high), shared.low, ShareLevel.ISSUE
    ),
    # Taken back before the race: the other group still has to hear of the change
    "grant gone": lambda db, shared: write_off_units(db, shared.stock, 1),
}


@pytest.mark.parametrize("what", CHANGES)
def test_groups_that_share_with_each_other_change_items_at_once(
    factory: sessionmaker, shared: Shared, what: str
) -> None:
    """Each change numbers both groups, whichever owns the item, so it locks both by their ids."""
    if what == "grant gone":
        with factory() as db:
            grant = db.scalars(select(InventoryShare).filter_by(group_id=shared.high)).one()
            revoke_grant(db, grant)
            db.commit()

    _first, second = race(
        factory,
        lambda db: CHANGES[what](db, shared),
        lambda db: write_off_units(db, shared.low_stock, 1),
        during=LOCKS_A_GROUP,
    )

    assert second is None, second
    with factory() as db:
        assert db.get_one(InventoryItem, shared.low_stock).quantity == 4


def test_a_grant_made_during_the_wait_counts(factory: sessionmaker) -> None:
    """Who sees the item is read again after the wait, and then locked in one go with the owner."""
    locked: list[set[uuid.UUID]] = []
    with factory() as db:
        one, _user = make_club(db, "inventar")
        two = make_group(db, "stadt", "Stadtkapelle Musterstadt", account=one.account)
        two.enabled_modules = [*two.enabled_modules, "inventar"]
        low, high = sorted((one, two), key=lambda group: group.id)
        stock_id = make_inventory_item(db, high, "Notenpult", quantity=5).id
        db.commit()
        low_id, high_id = low.id, high.id

    def noted(connection: Connection, group_ids: Collection[uuid.UUID]) -> None:
        """Notes the groups a statement locks and locks them.

        :param connection: Connection of the transaction.
        :param group_ids: The groups.
        """
        locked.append(set(group_ids))
        lock_groups_on(connection, group_ids)

    def write_off(db: Session) -> None:
        """Writes a unit off, once the other request is through.

        :param db: Session of the request.
        """
        with patch("tutti.change_seq.lock_groups_on", noted):
            write_off_units(db, stock_id, 1)
            db.flush()

    _first, second = race(
        factory,
        lambda db: set_grant(db, db.get_one(Group, high_id), low_id, ShareLevel.READ),
        write_off,
    )

    assert second is None, second
    assert locked[0] == {high_id}
    assert all(groups == {low_id, high_id} for groups in locked[1:]), locked
    assert len(locked) > 1


@pytest.mark.parametrize("step", ["finish", "retire"])
def test_a_count_numbers_items_another_group_once_saw(
    factory: sessionmaker, shared: Shared, step: str
) -> None:
    """The group still has to hear of the change, so it is locked with the owner of the count."""
    with factory() as db:
        grant = db.scalars(select(InventoryShare).filter_by(group_id=shared.high)).one()
        revoke_grant(db, grant)
        count = start_count(db, db.get_one(Group, shared.high), None, None, None)
        for entry in count.entries:
            # The stock has a unit too few, everything else is missing
            check_entry(db, entry, EntryValues(4 if entry.item_id == shared.stock else 0), None)
        db.commit()
        count_id = count.id
        if step == "retire":
            finish_count(db, count, None)
            db.commit()

    def write_down(db: Session) -> int:
        """Finishes the count with its quantities, or retires what is missing.

        :param db: Session of the request.
        :return: How many items were retired.
        """
        count = db.get_one(InventoryCount, count_id)
        if step == "finish":
            finish_count(db, count, None, adopt_quantities=True)
            return 0
        retired, problems = retire_missing(db, count)
        assert problems == []
        return len(retired)

    first, second = race(
        factory,
        write_down,
        lambda db: write_off_units(db, shared.low_stock, 1),
        during=LOCKS_A_GROUP,
    )

    assert (first, second) == (0 if step == "finish" else 2, None), second
    with factory() as db:
        stock = db.get_one(InventoryItem, shared.stock)
        assert stock.quantity == (4 if step == "finish" else 5)
        assert db.get_one(InventoryItem, shared.main).retired_on == (
            None if step == "finish" else today()
        )


def test_a_category_with_several_grants_is_deleted(factory: sessionmaker, shared: Shared) -> None:
    """Its grants end one after the other, the owner is locked before the first of them."""
    with factory() as db:
        low = db.get_one(Group, shared.low)
        third = make_group(db, "jugend", "Jugendkapelle Musterstadt", account=low.account)
        third.enabled_modules = [*third.enabled_modules, "inventar"]
        category = create_category(db, low, "instrument", "Holz")
        for receiver in (db.get_one(Group, shared.high), third):
            set_grant(db, low, receiver.id, ShareLevel.READ, category.id)
        db.commit()
        category_id = category.id

    _first, second = race(
        factory,
        lambda db: delete_category(db, db.get_one(InventoryCategory, category_id)),
        lambda db: write_off_units(db, shared.low_stock, 1),
        during=LOCKS_A_GROUP,
    )

    assert second is None, second
    with factory() as db:
        assert db.get(InventoryCategory, category_id) is None
        left = db.scalars(select(InventoryShare).filter_by(group_id=shared.low)).all()
        assert [grant.category_id for grant in left] == [None]


def test_the_first_visit_brings_the_default_categories(
    factory: sessionmaker, shared: Shared
) -> None:
    """New categories concern whoever sees the inventory, all of them are locked in one go."""
    with factory() as db:
        db.get_one(InventoryItem, shared.other).category_id = None
        db.flush()
        delete_category(db, db.get_one(InventoryCategory, shared.category))
        db.commit()

    first, second = race(
        factory,
        lambda db: ensure_default_categories(db, db.get_one(Group, shared.high)),
        lambda db: write_off_units(db, shared.low_stock, 1),
        during=LOCKS_A_GROUP,
    )

    assert (first, second) == (True, None), second


@pytest.mark.parametrize("way", ["batch", "handover"])
def test_several_items_come_back_while_their_owner_writes_off(
    factory: sessionmaker, shared: Shared, way: str
) -> None:
    """The groups of all items are locked first, not those of one item after the other."""
    with factory() as db:
        # Only the lower group shares now, so the first item concerns the higher one alone
        for grant in db.scalars(select(InventoryShare).filter_by(group_id=shared.high)).all():
            revoke_grant(db, grant)
        set_grant(db, db.get_one(Group, shared.low), shared.high, ShareLevel.ISSUE)
        db.commit()
        own = make_inventory_item(db, db.get_one(Group, shared.high), "Tenorhorn").id
        lent = make_inventory_item(db, db.get_one(Group, shared.low), "Bariton").id
        ctx = load_group_context("high", db.get_one(User, shared.user), db)
        loan_ids = []
        for item_id in (own, lent):
            loan_ids.append(issue_loan(db, ctx, ITEM_LOANS, item_id, recipient="Theaterverein").id)
            db.commit()

    def take_back(db: Session) -> int:
        """Takes both items back in one go.

        :param db: Session of the request.
        :return: How many came back.
        """
        ctx = load_group_context("high", db.get_one(User, shared.user), db)
        if way == "handover":
            lines = [HandoverLine(loan_id) for loan_id in loan_ids]
            anchor = db.get_one(Loan, loan_ids[0])
            return len(return_handover(db, ctx, anchor, lines, returned_on=None, note=None))
        found = return_batch(db, ctx, ITEM_LOANS, [ReturnLine(own), ReturnLine(lent)])
        assert found.problems == []
        return len(found.loans)

    first, second = race(
        factory,
        take_back,
        lambda db: write_off_units(db, shared.low_stock, 1),
        during=LOCKS_A_GROUP,
    )

    assert (first, second) == (2, None), second


# --- The loans of a set ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("way", "path", "body", "expected"),
    [
        ("web", "loans/{main}/return", {"with_parts": "1"}, 303),
        ("api", "inventory/loans/{main}/return", {"with_parts": True}, 200),
        (
            "api",
            "inventory/loans/batch",
            {"action": "return", "with_parts": True, "items": [{"item_id": "{item}"}]},
            201,
        ),
        # Whoever ticks the part as well hears that it is back already, and nothing is taken back
        (
            "api",
            "loans/{main}/handover",
            {"lines": [{"loan_id": "{main}"}, {"loan_id": "{part}"}]},
            409,
        ),
    ],
)
def test_a_set_comes_back_while_somebody_returns_its_part(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    way: str,
    path: str,
    body: dict[str, object],
    expected: int,
) -> None:
    """The loans of the parts are locked with that of the main item, by id and before the group."""
    with factory() as db:
        group, _iris = make_club(db, "inventar")
        caller = api_member(db, group, Role.EDITOR)
        caller.last_seen_on = today()
        main, part = (make_inventory_item(db, group, name) for name in ("Horn", "Koffer"))
        add_part(db, main, part)
        ctx = load_group_context(SLUG, caller.user, db)
        loan = issue_loan(db, ctx, ITEM_LOANS, main.id, recipient="Theaterverein")
        # The part has the lower id, so its loan has to be locked first
        loan.id = uuid.UUID(int=2)
        db.flush()
        (with_it,), _skipped = issue_companions(db, ctx, ITEM_LOANS, loan)
        with_it.id = uuid.UUID(int=1)
        db.commit()
        ids = {"main": loan.id, "part": with_it.id, "item": main.id}
        user_id = caller.user_id

    client, headers = signed_in(app, factory, settings, user_id, way)
    kept: list[tuple[Loan, LoanKind]] = []

    def hold_part(db: Session) -> None:
        """Locks the loan of the part, as its return does first.

        :param db: Session of the other request.
        """
        kept.append(loan_in_group(db, _context(db), ids["part"]))

    def return_part(db: Session) -> None:
        """Takes the part back, once the set has to wait; the main loan is still free.

        :param db: Session of the other request.
        """
        loan_in_group(db, _context(db), ids["main"])
        return_loan(db, _context(db), kept[0][0])
        db.flush()

    def _context(db: Session) -> GroupContext:
        """Loads the context of the other request.

        :param db: Its session.
        :return: The context.
        """
        return load_group_context(SLUG, db.get_one(User, user_id), db)

    def filled(value: object) -> object:
        """Puts the ids into what is sent.

        :param value: A value, a list or an object.
        :return: The same with the ids.
        """
        if isinstance(value, dict):
            return {name: filled(each) for name, each in value.items()}
        if isinstance(value, list):
            return [filled(each) for each in value]
        return value.format(**ids) if isinstance(value, str) else value

    def take_back(db: Session) -> int:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code of the answer.
        """
        url = f"/{'api/v1/' if way == 'api' else ''}g/{SLUG}/{filled(path)}"
        sent = {"json" if way == "api" else "data": filled(body)}
        return client.post(url, headers=headers, **sent).status_code

    _first, second = race(factory, hold_part, take_back, then=return_part)

    assert second == expected, second
    with factory() as db:
        assert db.get_one(Loan, ids["part"]).returned_on == today()
        still_out = db.get_one(Loan, ids["main"]).returned_on is None
        assert still_out == (expected == 409)


# --- A donor who is a person of the card index ----------------------------------------------------


@dataclass(frozen=True)
class Donors:
    """A club that keeps its books and its card index.

    :param account: The club.
    :param user: Who keeps both.
    :param person: Somebody nobody else points at.
    :param donor: A donor entered by hand.
    :param linked: A donor who is ``linked_person``.
    :param linked_person: That person.
    """

    account: uuid.UUID
    user: uuid.UUID
    person: uuid.UUID
    donor: uuid.UUID
    linked: uuid.UUID
    linked_person: uuid.UUID


@pytest.fixture
def giving(factory: sessionmaker, settings: Settings) -> Donors:
    """Creates the club.

    :param factory: Sessions that really commit.
    :param settings: Settings of the app.
    :return: The ids.
    """
    with factory() as db:
        books = make_books(db, settings, SLUG)
        group = books.group
        switch_modules(db, group, [*group.enabled_modules, "mitglieder"])
        user = api_member(db, group, Role.EDITOR).user
        person, linked = (make_person(db, group.account, number) for number in ("7", "8"))
        account_id = group.account_id
        by_hand = donors.create_donor(db, account_id, DonorValues(name="Max Muster"), user)
        by_card = donors.create_donor(db, account_id, DonorValues(person_id=linked.id), user)
        for membership in db.scalars(select(Membership)):
            membership.last_seen_on = today()
        db.commit()
        return Donors(account_id, user.id, person.id, by_hand.id, by_card.id, linked.id)


@pytest.mark.parametrize("what", ["new", "link", "unlink", "delete"])
def test_a_person_is_deleted_while_a_donor_is_entered(
    factory: sessionmaker, giving: Donors, what: str
) -> None:
    """The person comes before the books, for the donor as for whoever changes the card index."""
    person_id = giving.person if what in ("new", "link") else giving.linked_person

    def enter(db: Session) -> uuid.UUID | None:
        """Enters, changes or deletes the donor.

        :param db: Session of the request.
        :return: Id of the donor, ``None`` when it is deleted.
        """
        user, values = db.get_one(User, giving.user), DonorValues(person_id=giving.person)
        if what == "new":
            return donors.create_donor(db, giving.account, values, user).id
        if what == "link":
            return donors.update_donor(db, giving.account, giving.donor, values, user).id
        if what == "unlink":
            values = DonorValues(name="Erika Muster")
            return donors.update_donor(db, giving.account, giving.linked, values, user).id
        donors.delete_donor(db, giving.account, giving.linked)
        return None

    donor_id, second = race(
        factory,
        enter,
        lambda db: delete_person(
            db, context(db, giving.user), db.get_one(RegisterPerson, person_id)
        ),
        during=LOCKS_THE_BOOKS,
    )

    assert second is None, second
    with factory() as db:
        assert db.get(RegisterPerson, person_id) is None
        if donor_id is not None:
            donor = db.get_one(AccountingDonor, donor_id)
            # The books keep the name, only the link is gone
            assert (donor.name, donor.person_id) == ("Erika Muster", None)


@pytest.mark.parametrize("what", ["new", "link"])
def test_a_donor_who_was_deleted_from_the_card_index_is_refused(
    app: FastAPI, factory: sessionmaker, settings: Settings, giving: Donors, what: str
) -> None:
    """Whoever waits for the deletion is told that there is no such person any more."""
    client, headers = signed_in(app, factory, settings, giving.user, "api")

    def enter(db: Session) -> tuple[int, str]:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code and text of the answer.
        """
        method, path = ("POST", "") if what == "new" else ("PATCH", f"/{giving.donor}")
        answer = client.request(
            method,
            f"/api/v1/g/{SLUG}/accounting/donors{path}",
            headers=headers,
            json={"person_id": str(giving.person)},
        )
        return answer.status_code, answer.text

    _first, second = race(
        factory,
        lambda db: delete_person(
            db, context(db, giving.user), db.get_one(RegisterPerson, giving.person)
        ),
        enter,
    )

    assert not isinstance(second, Exception), second
    assert second[0] == 422, second
    assert "Diese Person steht nicht in der Mitgliederkartei." in second[1]


@pytest.mark.parametrize("second_approval", [False, True])
def test_a_person_is_deleted_while_their_waived_claim_is_approved(
    factory: sessionmaker,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    second_approval: bool,
) -> None:
    """The approval makes a donor of the member and takes their person before the books as well."""
    with factory() as db:
        books = make_expense_books(db, settings, monkeypatch, SLUG)
        group, account_id = books.group, books.group.account_id
        switch_modules(db, group, [*group.enabled_modules, "mitglieder"])
        anna, kim, iris = join(books, "Anna"), join(books, "Kim", "kassier"), make_user(db, "Iris")
        add_member(db, group, iris, Role.EDITOR)
        person_id = make_person(db, group.account, "7", "Beispiel", anna).id
        claim_id = hand_in(books, anna, donate=True).id
        ledger_id = books.ledger("68200").id
        if second_approval:
            db.get_one(AccountingSettings, account_id).second_approval_from = Decimal("10.00")
            db.commit()
            expenses.approve(db, account_id, claim_id, ledger_id, None, kim)
        db.commit()
        kim_id, iris_id = kim.id, iris.id

    def approve(db: Session) -> ExpenseStatus:
        """Approves the claim for good.

        :param db: Session of the request.
        :return: State of the claim.
        """
        if second_approval:
            return expenses.approve_second(
                db, account_id, claim_id, db.get_one(User, iris_id)
            ).status
        return expenses.approve(
            db, account_id, claim_id, ledger_id, None, db.get_one(User, kim_id)
        ).status

    first, second = race(
        factory,
        approve,
        lambda db: delete_person(db, context(db, iris_id), db.get_one(RegisterPerson, person_id)),
        during=LOCKS_THE_BOOKS,
    )

    assert second is None, second
    assert first == ExpenseStatus.DONATED
    with factory() as db:
        assert db.scalars(select(AccountingDonation)).one().donor.name == "Erika Beispiel"
