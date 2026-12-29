# SPDX-License-Identifier: AGPL-3.0-or-later
"""The history of the books while a group moves to another account (#1204).

The books stay with the club when a group leaves it, and so does what happened to them. Every test
lets somebody change the books at the moment the leading group moves: whoever comes first, the
event ends up with a group that stayed. All people and amounts are invented.
"""
# ruff: noqa: F811

import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from tests.accounting_helpers import PDF, YEAR, Books
from tests.donation_helpers import (
    GIVEN,
    HORN,
    confirm,
    give,
    machine_made,
    make_donation_books,
    make_donor,
)
from tests.expense_helpers import TODAY, approve, approved, hand_in, join, upload, values
from tests.factories import make_group, make_score_set
from tests.race_helpers import race
from tests.test_mail import relay
from tests.test_races import MORNING, SLUG
from tests.test_races import factory as factory  # Fixture with sessions that really commit
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.groups.accounts import create_account, move_group
from tutti.history.service import add_correction, history_kind_for
from tutti.models import (
    Account,
    AccountingBooks,
    AccountingDonation,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingProposal,
    AccountModuleGroup,
    DonationKind,
    ExpenseStatus,
    Group,
    ObjectEvent,
    ScoreSet,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import (
    donation_mail,
    donation_receipts,
    donations,
    entries,
    expense_payments,
    expenses,
    locking,
)
from tutti.modules.buchhaltung.assignment import assign_group
from tutti.modules.buchhaltung.documents import DocumentValues, store_document
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance
from tutti.modules.leading import account_history_kinds, set_leading_group

# One worker for all races, they share the migrated template
pytestmark = pytest.mark.xdist_group("races")


@dataclass
class Club:
    """A club with books whose leading group is about to move, and another group that stays."""

    books: Books
    settings: Settings
    stays: Group
    target: Account
    kim: User

    def leading(self, db: Session) -> Group:
        """Loads the group as a request of its own does.

        :param db: Session of the request.
        :return: The leading group.
        """
        return db.get_one(Group, self.books.group.id)

    def move(self, db: Session) -> None:
        """Moves the leading group to the other club.

        :param db: Session of the request.
        """
        move_group(db, self.leading(db), db.get_one(Account, self.target.id))


@pytest.fixture
def club(factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Creates the club.

    :param factory: Sessions that really commit.
    :param settings: Settings of the app, they get a mail relay.
    :param monkeypatch: Moves the clock and keeps the mails.
    :return: The club; its session stays open for what a test needs.
    """
    sending = relay(settings)
    monkeypatch.setattr(donation_mail, "send_mail", lambda *_values: None)
    db = factory()
    books = make_donation_books(db, sending, monkeypatch, SLUG)
    kim = join(books, "Kim Muster", "kassier")
    stays = make_group(db, "jugend", "Jugendkapelle Beispielstadt", books.group.account)
    target = create_account(db, "Brassband Musterhausen", [kim])
    db.commit()
    return Club(books, sending, stays, target, kim)


Change = Callable[[Session], Any]


def new_entry(club: Club) -> Change:
    """Writes a draft."""
    entered = club.books.values()
    return lambda db: entries.create_entry(db, club.leading(db), entered)


def new_document(club: Club) -> Change:
    """Files a receipt."""
    return lambda db: store_document(
        db, club.settings, club.leading(db), io.BytesIO(PDF), "rechnung.pdf", DocumentValues()
    )


def new_donation(club: Club) -> Change:
    """Enters a donation in kind."""
    donor = make_donor(club.books, club.kim)
    entered = donations.DonationValues(
        donor.id, DonationKind.IN_KIND, Decimal("80.00"), GIVEN, **HORN
    )
    return lambda db: donations.create_donation(db, club.leading(db), entered)


def new_claim(club: Club) -> Change:
    """Hands in a claim."""

    def submit(db: Session) -> None:
        """Hands it in.

        :param db: Session of the request.
        """
        kim, books_id = db.get_one(User, club.kim.id), club.leading(db).books_id
        expenses.submit(db, club.settings, books_id, kim, values(), upload(), kim)

    return submit


def paid(club: Club) -> Change:
    """Puts a claim into a file for the bank."""
    claim = approve(club.books, hand_in(club.books, club.kim), club.kim)
    bank = club.books.bank.id
    return lambda db: expense_payments.create_payment(
        db, club.settings, club.leading(db), [claim.id], bank, TODAY + timedelta(days=1)
    )


def locked(club: Club) -> Change:
    """Locks the entries of a month."""
    set_opening_balance(club.books.db, club.books.year, club.books.cash, Decimal("50.00"))
    club.books.booked(booked_on=date(YEAR, 4, 2))
    club.books.db.commit()
    return lambda db: locking.lock_until(db, club.settings, club.leading(db), date(YEAR, 4, 30))


def corrected(club: Club) -> Change:
    """Adds a correction to the history of an entry."""
    entry = club.books.draft()
    club.books.db.commit()

    def correct(db: Session) -> None:
        """Adds it.

        :param db: Session of the request.
        """
        ctx = load_group_context(SLUG, db.get_one(User, club.kim.id), db)
        kind = history_kind_for(ctx, entries.ENTRY_KIND, write=True)
        add_correction(db, ctx, kind, entry.id, "Betrag laut Kontoauszug")

    return correct


def mailed(club: Club) -> Change:
    """Sends a receipt to a donor, as the worker does."""
    machine_made(club.books)
    donor = make_donor(club.books, club.kim)
    receipt = confirm(club.books, give(club.books, donor), club.kim)
    donation_receipts.queue_mail(
        club.books.db, club.settings, club.books.group.books_id, receipt.id
    )
    club.books.db.commit()
    return lambda db: donation_mail.send_receipt_mails(db, club.settings, MORNING)


WAYS = [new_entry, new_document, new_donation, new_claim, paid, locked, corrected, mailed]


def events_by_group(db: Session) -> dict[uuid.UUID, int]:
    """Counts the events of the books.

    :param db: Database session.
    :return: Number by group.
    """
    kinds = account_history_kinds()["buchhaltung"]
    found: dict[uuid.UUID, int] = {}
    for group_id in db.scalars(select(ObjectEvent.group_id).where(ObjectEvent.kind.in_(kinds))):
        found[group_id] = found.get(group_id, 0) + 1
    return found


@pytest.mark.parametrize(
    ("way", "move_first"),
    [
        pytest.param(
            way, move_first, id=f"{way.__name__}-{'move' if move_first else 'books'}_first"
        )
        for way in WAYS
        for move_first in (True, False)
        # The worker commits every mail itself, nothing of it is open when the move comes
        if move_first or way is not mailed
    ],
)
def test_what_happens_to_the_books_stays_in_the_club(
    factory: sessionmaker,
    club: Club,
    way: Callable[[Club], Change],
    move_first: bool,
) -> None:
    """Whoever is first: the event is there, and with the group that stayed."""
    change = way(club)
    with factory() as db:
        before = sum(events_by_group(db).values())

    first, second = (club.move, change) if move_first else (change, club.move)
    _, outcome = race(factory, first, second)

    assert not isinstance(outcome, Exception), outcome
    with factory() as db:
        assert events_by_group(db) == {club.stays.id: before + 1}


def test_a_claim_given_as_a_donation_is_not_lost(factory: sessionmaker, club: Club) -> None:
    """The member does without the money while the leading group leaves: the donation is there."""
    claim = hand_in(club.books, club.kim, donate=True)
    ledger = club.books.ledger("68200").id

    def approve_it(db: Session) -> None:
        """Approves the claim.

        :param db: Session of the request.
        """
        kim, books_id = db.get_one(User, club.kim.id), club.leading(db).books_id
        expenses.approve(db, books_id, claim.id, ledger, claim.cost_center_id, kim)

    _, outcome = race(factory, club.move, approve_it)

    assert not isinstance(outcome, Exception), outcome
    with factory() as db:
        assert db.get_one(AccountingExpenseClaim, claim.id).status == ExpenseStatus.DONATED
        assert db.scalars(select(AccountingDonation.claim_id)).all() == [claim.id]
        assert set(events_by_group(db)) == {club.stays.id}


def test_two_claims_leave_a_file_at_the_same_time(factory: sessionmaker, club: Club) -> None:
    """The second one counts on from the first one, so every file has an id of its own (#1261)."""
    books = club.books
    claims = approved(books, club.kim, club.kim, "10.00", "20.00", "40.00")
    ids, books_id = [claim.id for claim in claims], books.group.books_id
    payment = expense_payments.create_payment(
        books.db, club.settings, books.group, ids, books.bank.id, TODAY + timedelta(days=1)
    )
    books.db.commit()
    payment_id, reference = payment.id, payment.reference

    def leaves(claim_id: uuid.UUID) -> Change:
        """Takes a claim out in a request that has read the file before."""

        def take_out(db: Session) -> None:
            """Reads the file, then takes the claim out.

            :param db: Session of the request.
            """
            assert expense_payments.find_payment(db, books_id, payment_id).payment.reference
            expense_payments.take_out(db, books_id, claim_id)

        return take_out

    _, outcome = race(factory, leaves(ids[0]), leaves(ids[1]))

    assert outcome is None
    with factory() as db:
        assert db.get_one(AccountingExpensePayment, payment_id).reference == f"{reference}-3"


def test_a_download_never_mixes_two_files(factory: sessionmaker, club: Club) -> None:
    """A claim leaves between two statements: old id with old content, or new with new (#1261)."""
    books = club.books
    claims = approved(books, club.kim, club.kim, "10.00", "20.00")
    books_id = books.group.books_id
    payment = expense_payments.create_payment(
        books.db,
        club.settings,
        books.group,
        [claim.id for claim in claims],
        books.bank.id,
        TODAY + timedelta(days=1),
    )
    books.db.commit()
    payment_id, reference = payment.id, payment.reference

    gone: list[bool] = []

    def leave(*_statement: object) -> None:
        """Takes a claim out in another request, once, right after a statement of the download."""
        if gone:
            return
        gone.append(True)
        with factory() as other:
            expense_payments.take_out(other, books_id, claims[0].id)
            other.commit()

    with factory() as db:
        assert expense_payments.find_payment(db, books_id, payment_id).count == 2
        event.listen(db.connection(), "after_cursor_execute", leave)
        before = expense_payments.payment_file(db, club.settings, books_id, payment_id)
        after = expense_payments.payment_file(db, club.settings, books_id, payment_id)

    for (name, content), file_id, count in ((before, reference, 2), (after, f"{reference}-2", 1)):
        assert name == f"{file_id}.xml"
        assert f"<MsgId>{file_id}</MsgId>".encode() in content
        assert content.count(b"<CdtTrfTxInf>") == count


@pytest.fixture
def friends(club: Club) -> AccountingBooks:
    """Gives the club books of its friends' association, led by a group of their own.

    :param club: The club.
    :return: The books.
    """
    db, account = club.books.db, club.books.group.account
    books = AccountingBooks(
        id=uuid.uuid4(), account_id=account.id, name="Förderverein Beispielstadt"
    )
    db.add(books)
    group = make_group(db, "foerderverein", "Förderverein", account)
    assign_group(db, club.settings, group, books)
    switch_modules(db, group, [*group.enabled_modules, "buchhaltung"])
    create_fiscal_year(db, group.books_id, YEAR)
    db.commit()
    return books


def assigning(club: Club, books: AccountingBooks) -> Change:
    """Gives the group that stays in the club other books.

    :param club: The club.
    :param books: The books.
    :return: The request.
    """
    return lambda db: assign_group(
        db,
        club.settings,
        db.get_one(Group, club.stays.id),
        db.get_one(AccountingBooks, books.id),
    )


def test_a_purchase_during_an_assignment_goes_to_the_new_books(
    factory: sessionmaker, club: Club, friends: AccountingBooks
) -> None:
    """The purchase waits for the books and then sees where its group belongs."""
    score_set = make_score_set(club.books.db, club.stays, "Böhmischer Traum")
    club.books.db.commit()

    def buying(db: Session) -> None:
        """Enters what the score set cost.

        :param db: Session of the request.
        """
        db.info[SETTINGS] = club.settings
        row = db.get_one(ScoreSet, score_set.id)
        row.purchase_cost, row.purchase_date = Decimal("12.00"), date(YEAR, 3, 1)

    _done, outcome = race(factory, assigning(club, friends), buying)

    assert outcome is None
    with factory() as db:
        found = db.scalars(select(AccountingProposal.books_id)).all()
    assert found == [friends.id]


def test_a_new_leading_group_is_looked_up_in_its_new_books(
    factory: sessionmaker, club: Club, friends: AccountingBooks
) -> None:
    """Whoever waited for the assignment takes the place there, the main books keep their group."""

    def leading(db: Session) -> None:
        """Makes the group lead the bookkeeping.

        :param db: Session of the request.
        """
        group = db.get_one(Group, club.stays.id)
        set_leading_group(db, club.settings, group.account, "buchhaltung", group)

    _done, outcome = race(factory, assigning(club, friends), leading)

    assert outcome is None
    with factory() as db:
        leaders = dict(
            db.execute(select(AccountModuleGroup.books_id, AccountModuleGroup.group_id))
            .tuples()
            .all()
        )
    assert leaders == {
        club.books.group.account_id: club.books.group.id,
        friends.id: club.stays.id,
    }
