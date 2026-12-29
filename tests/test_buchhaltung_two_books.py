# SPDX-License-Identifier: AGPL-3.0-or-later
"""Two sets of books in one account: a club and its friends' association (#1388).

Everything of the module is found by the books and not by the account, so neither lists nor sums,
numbers, locks or the log of one legal entity show anything of the other.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, Two, make_two_books, move_clock
from tests.factories import make_group, make_user
from tutti.config import Settings
from tutti.groups.account_deletion import ACCOUNTING_MODELS, delete_account
from tutti.groups.accounts import create_account, move_group
from tutti.groups.retention import retentions, set_lifted
from tutti.models import (
    AccountingAuditLog,
    AccountingBooks,
    AccountingCostCenter,
    AccountState,
    CostCenterKind,
    QuotaMetric,
)
from tutti.modules.buchhaltung import audit, sources, sync
from tutti.modules.buchhaltung.books import account_of, legal_name
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.documents import keep_sources
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.journal import EntryFilter, find_entry, list_entries
from tutti.modules.buchhaltung.ledgers import ledger_accounts
from tutti.modules.buchhaltung.locking import lock_until
from tutti.modules.buchhaltung.money_accounts import list_money_accounts
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.start import books_set_up
from tutti.modules.buchhaltung.years import create_fiscal_year, list_years, set_opening_balance
from tutti.quotas.usage import current


@pytest.fixture
def two(db_session: Session, settings: Settings) -> Two:
    """Fills both books alike, with a group of its own leading each.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :return: Both books.
    """
    return make_two_books(db_session, settings)


def entries_of(books: Books) -> tuple[list[str], str, str]:
    """Reads the journal of some books.

    :param books: The books.
    :return: Numbers of the entries, income and expenses.
    """
    page = list_entries(books.db, books.group.books_id, EntryFilter())
    return (
        [row.display_number for row in page.entries],
        str(page.sums.income),
        str(page.sums.expenses),
    )


def test_lists_sums_and_numbers_are_those_of_one_legal_entity(two: Two) -> None:
    """Both count from one, with the same chart, and neither finds an object of the other."""
    club, friends = two
    first = club.booked("25.00")
    club.booked("30.00")
    second = friends.booked("7.00")

    assert entries_of(club) == (["2026-0002", "2026-0001"], "0.00", "55.00")
    assert entries_of(friends) == (["2026-0001"], "0.00", "7.00")
    for listed in (ledger_accounts, list_years, list_money_accounts):
        counts = [len(listed(books.db, books.group.books_id)) for books in two]
        assert counts[0] == counts[1] > 0, listed
    names = {row.center.name for row in list_cost_centers(friends.db, friends.group.books_id)}
    assert names == {"Förderverein", "Sommerfest"}
    for books, entry in ((club, second), (friends, first)):
        with pytest.raises(UnknownObjectError):
            find_entry(books.db, books.group.books_id, entry.id)
    with pytest.raises(AccountingError):
        friends.draft("5.00", money_account_id=club.bank.id)


def test_lock_and_log_are_those_of_one_legal_entity(
    two: Two, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Locking the books of the friends leaves those of the club open, each log is a chain."""
    club, friends = two
    move_clock(monkeypatch, date(YEAR, 7, 1))
    club.booked()
    friends.booked()
    for money in (friends.bank, friends.cash):
        set_opening_balance(friends.db, friends.year, money, Decimal(0))

    assert lock_until(friends.db, friends.settings, friends.group, date(YEAR, 6, 30)) == 1

    assert settings_of(club.db, club.group.books_id).locked_until is None
    club.booked()
    with pytest.raises(AccountingError):
        friends.booked()
    log = AccountingAuditLog
    for books in two:
        books_id = books.group.books_id
        starts = select(func.min(log.seq)).where(log.books_id == books_id)
        assert books.db.scalar(starts) == 1
        assert audit.chain_error(books.db, books_id) is None


def test_the_sync_delivers_the_books_it_was_asked_for(two: Two) -> None:
    """They share the counter of the account, but an entry of the club is no news for the others."""
    club, friends = two
    kept = sync.Scope(friends.group.books_id)
    start = sync.changes_since(friends.db, kept, "all", None, 5000)
    assert not start.has_more
    delivered = {object_id for ids in start.changed.values() for object_id in ids}
    assert friends.bank.id in delivered
    assert club.bank.id not in delivered

    club.booked()
    page = sync.changes_since(friends.db, kept, "all", start.cursor.encode(), 100)
    assert not any(page.changed.values())
    entry = friends.booked()
    page = sync.changes_since(friends.db, kept, "all", page.cursor.encode(), 100)
    assert entry.id in page.changed["entry"]


def test_books_know_their_account_and_go_with_it(two: Two) -> None:
    """The account follows from the books, and deleting it leaves neither of them."""
    club, friends = two
    db, account = club.db, club.group.account
    friends_id = friends.group.books_id
    entry = friends.booked()
    db.refresh(entry)
    assert (entry.books_id, entry.account_id) == (friends_id, account.id)
    assert account_of(db, friends_id) == account.id
    assert legal_name(db, friends_id) == "Förderverein Beispielstadt"
    assert legal_name(db, club.group.books_id) == account.name
    assert set(sources.keeping(db, [friends_id, account.id])) == {friends_id, account.id}

    create_account(db, "Bleibt", [make_user(db, "Bea")])
    account.state = AccountState.DELETION
    set_lifted(db, account, True, account.name)
    db.commit()
    account_id = account.id
    delete_account(db, club.settings, account, account.name)

    for model in ACCOUNTING_MODELS:
        left = select(func.count()).select_from(model).where(model.account_id == account_id)
        assert db.scalar(left) == 0, model
    assert db.get(AccountingBooks, friends_id) is None


def test_receipts_of_all_books_lie_with_the_account(two: Two) -> None:
    """The path and the storage are those of the account, the deletion looks for them there."""
    _club, friends = two
    db, group = friends.db, friends.group
    before = current(db, group.account_id, QuotaMetric.STORAGE)

    document = friends.document()

    assert document.books_id == group.books_id
    assert document.storage_key.startswith(f"accounts/{group.account_id}/accounting/")
    assert current(db, group.account_id, QuotaMetric.STORAGE) == before + document.size
    assert keep_sources(db, friends.settings, [document.storage_key]) == 0


def test_a_group_that_moves_leaves_its_cost_centers_in_all_books(two: Two) -> None:
    """Those of the old account are archived, whichever books they are in."""
    club, friends = two
    db, account = club.db, club.group.account
    band = make_group(db, "jugend", "Jugendkapelle", account)
    center = AccountingCostCenter(
        books_id=friends.group.books_id,
        code="JK",
        name="Jugendkapelle",
        kind=CostCenterKind.GROUP,
        group_id=band.id,
    )
    db.add(center)
    db.flush()

    move_group(db, band, create_account(db, "Brassband Musterhausen", [make_user(db, "Bea")]))

    db.expire_all()
    centers = select(AccountingCostCenter).where(AccountingCostCenter.group_id == band.id)
    left = db.scalars(centers.where(AccountingCostCenter.account_id == account.id)).all()
    assert {each.books_id for each in left} == {account.id, friends.group.books_id}
    assert all(each.archived for each in left)


def test_every_set_of_books_keeps_the_account(two: Two, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the friends have booked, still the account must not go, and both logs tell of it."""
    club, friends = two
    db, account = club.db, club.group.account
    assert retentions(db, account) == []
    friends.booked()

    kept = retentions(db, account)
    assert [each.reason for each in kept] == [
        f"Förderverein Beispielstadt: Buchhaltung, Geschäftsjahr {YEAR}"
    ]
    club.booked()
    assert len(retentions(db, account)) == 2

    set_lifted(db, account, True, account.name)
    log = AccountingAuditLog
    lifted = db.scalars(select(log.books_id).where(log.action == "retention_lifted")).all()
    assert set(lifted) == {club.group.books_id, friends.group.books_id}


def test_books_are_set_up_one_by_one(db_session: Session) -> None:
    """What the friends' association has begun does not count for the club."""
    db = db_session
    account = create_account(db, "Musikverein Beispielstadt", [make_user(db, "Kim")])
    books = AccountingBooks(id=uuid.uuid4(), account_id=account.id, name="Förderverein")
    db.add(books)
    db.flush()
    create_fiscal_year(db, books.id, YEAR)
    assert books_set_up(db, books.id)
    assert not books_set_up(db, account.id)
