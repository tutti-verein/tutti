# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for locking the books, reversals, the audit log and the retention (#695).

Most of them move the clock into 2027 (``make_lockable_books``), so the whole fiscal year 2026 can
be locked. What the triggers of the database refuse is tested with plain SQL, past the
services. Names and numbers are invented.
"""

import sys
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from tests.accounting_helpers import (
    DAY,
    REASON,
    YEAR,
    Books,
    make_books,
    make_lockable_books,
    move_clock,
)
from tests.factories import make_group, make_user
from tests.test_buchhaltung_sources import buy, proposal_of, stored, take_over
from tutti.admin.factory_reset import ResetError, check_retention, reset_content
from tutti.config import Settings
from tutti.filestore import FileStore, file_store
from tutti.groups.account_deletion import delete_account
from tutti.groups.accounts import AccountError, create_account, set_state
from tutti.groups.retention import allow_deletion, refusal, retentions, set_lifted
from tutti.models import (
    Account,
    AccountingAuditLog,
    AccountingDocument,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingSettings,
    AccountState,
    CostCenterKind,
    EntryDirection,
    FiscalYearStatus,
    MoneyAccountKind,
    ObjectEvent,
    PlanningProject,
    ProjectKind,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import audit, bank_matching, documents, expiry, locking, setup
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.documents import (
    DocumentValues,
    link_document,
    unlink_document,
    update_document,
)
from tutti.modules.buchhaltung.entries import create_entry, delete_draft, documents_of, update_entry
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, ENTRY_KIND
from tutti.modules.buchhaltung.money_accounts import create_money_account, delete_money_account
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.start import checklist
from tutti.modules.buchhaltung.years import (
    closing_balances,
    create_fiscal_year,
    delete_year,
    opening_balances,
    set_opening_balance,
)
from tutti.modules.noten.scores.receipt import remove_receipt
from tutti.seed import buchhaltung as demo

MAY = date(YEAR, 5, 31)
YEAR_END = date(YEAR, 12, 31)


@pytest.fixture
def move_to(monkeypatch: pytest.MonkeyPatch) -> Callable[[date], None]:
    """Gives a function that moves the clock of the module to another day.

    :param monkeypatch: Patches the clock.
    :return: The function.
    """

    return lambda day: move_clock(monkeypatch, day)


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with opening balances and moves the clock to February 2027.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    return make_lockable_books(db_session, settings, monkeypatch)


def lock(books: Books, day: date = MAY) -> int:
    """Locks the books and commits.

    :param books: The books.
    :param day: Last day.
    :return: Number of locked entries.
    """
    count = locking.lock_until(books.db, books.settings, books.group, day)
    books.db.commit()
    return count


def log_of(books: Books) -> list[tuple[str, str]]:
    """Reads the audit log.

    :param books: The books.
    :return: Action and label of every row, the oldest first.
    """
    row = AccountingAuditLog
    return [
        (action, label)
        for action, label in books.db.execute(
            select(row.action, row.label)
            .where(row.account_id == books.group.account_id)
            .order_by(row.seq)
        )
    ]


def check(books: Books) -> dict[str, Any] | None:
    """Checks the books.

    :param books: The books.
    :return: The findings.
    """
    return audit.check_books(books.db, books.group.account_id)


def past_the_triggers(books: Books, statement: str, **values: Any) -> None:
    """Runs SQL the way somebody with the rights of the owner of the database could.

    :param books: The books.
    :param statement: The statement.
    :param values: Its parameters.
    """
    books.db.commit()
    books.db.execute(text("SET LOCAL session_replication_role = replica"))
    books.db.execute(text(statement), values)
    books.db.execute(text("SET LOCAL session_replication_role = origin"))
    books.db.commit()


# --- locking


def test_locking_marks_everything_up_to_the_day(books: Books) -> None:
    """Entries up to the day are locked, later ones stay open, and the log names both steps."""
    first, later = books.booked(), books.booked(booked_on=date(YEAR, 6, 1))

    assert lock(books) == 1

    assert first.locked_at and later.locked_at is None
    state = locking.lock_state(books.db, books.group.account_id)
    assert state.locked_until == MAY
    assert log_of(books)[-2:] == [
        ("locked", first.display_number),
        ("period_locked", "2026-01-01 – 2026-05-31"),
    ]
    events = select(ObjectEvent.event).where(ObjectEvent.object_id == first.id)
    assert "locked" in books.db.scalars(events).all()
    assert lock(books, date(YEAR, 6, 30)) == 1


@pytest.mark.parametrize(
    ("day", "message"),
    [
        (date(YEAR + 1, 2, 1), "vergangenen"),
        (date(YEAR - 1, 12, 31), "schon"),
        (date(YEAR + 1, 1, 31), "Geschäftsjahr"),
        (MAY, "schon"),
    ],
)
def test_a_day_that_cannot_be_locked_is_refused(books: Books, day: date, message: str) -> None:
    """Today, days without a fiscal year and days locked already are refused."""
    lock(books)
    with pytest.raises(AccountingError, match=message) as error:
        locking.lock_until(books.db, books.settings, books.group, day)
    assert error.value.field == "day"


def test_drafts_keep_a_period_open(books: Books) -> None:
    """A draft in the period refuses the locking, one after it does not."""
    draft = books.draft()
    with pytest.raises(AccountingError, match="1 Entwurf"):
        locking.lock_until(books.db, books.settings, books.group, MAY)
    lock(books, date(YEAR, 4, 30))
    delete_draft(books.db, books.group, draft)
    lock(books)


def test_an_opening_balance_has_to_be_entered_first(
    db_session: Session, settings: Settings
) -> None:
    """Without the opening balance of the first year nothing is locked."""
    books = make_books(db_session, settings)
    with pytest.raises(AccountingError, match="Anfangsbestand"):
        locking.lock_until(books.db, books.settings, books.group, date(YEAR, 1, 31))


@pytest.mark.parametrize("missing", [True, False])
def test_a_damaged_receipt_keeps_a_period_open(books: Books, missing: bool) -> None:
    """A missing or changed file refuses the locking and stays marked until it is back."""
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    books.db.commit()
    store = file_store(books.settings)
    path = books.settings.data_dir / document.storage_key
    content = path.read_bytes()
    if missing:
        store.delete(document.storage_key)
    else:
        path.write_bytes(b"%PDF-1.4 other")

    with pytest.raises(AccountingError, match="1 Beleg"):
        locking.lock_until(books.db, books.settings, books.group, MAY)
    books.db.rollback()

    assert document.file_error_at is not None
    assert locking.lock_state(books.db, books.group.account_id).damaged == 1
    assert entry.locked_at is None
    path.write_bytes(content)
    lock(books)
    assert document.file_error_at is None


def lock_marks(books: Books, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Notes for every file that is read whether the books are locked at that moment.

    :param books: The books.
    :param monkeypatch: Wraps the reading.
    :return: The list that fills up.
    """
    read, marks = documents._digest, []

    def noted(store: FileStore, key: str) -> tuple[str, int]:
        held = books.db.info.get(setup.LOCKED, {}).get(books.group.account_id)
        marks.append(held is not None and held.is_active)
        return read(store, key)

    monkeypatch.setattr(documents, "_digest", noted)
    return marks


def test_files_are_read_before_the_books_are_locked(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A year of receipts takes a while, meanwhile the others go on booking."""
    for _index in range(2):
        books.booked(document_ids=[books.document().id], no_document_reason="")
    books.db.commit()
    marks = lock_marks(books, monkeypatch)

    lock(books)
    assert marks == [False, False]
    locking.check_integrity(books.db, books.settings, books.group.account_id, books.year.id)
    assert marks == [False] * 4


def test_a_receipt_that_comes_before_the_lock_is_read_too(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody books a damaged one after the files were read."""
    books.booked(document_ids=[books.document().id], no_document_reason="")
    books.db.commit()
    marks, lock_now = lock_marks(books, monkeypatch), locking.lock_books

    def lock_late(db: Session, account_id: uuid.UUID) -> None:
        late = books.document()
        books.booked(document_ids=[late.id], no_document_reason="")
        file_store(books.settings).delete(late.storage_key)
        books.db.commit()
        marks.clear()
        lock_now(db, account_id)

    monkeypatch.setattr(locking, "lock_books", lock_late)
    with pytest.raises(AccountingError, match="1 Beleg"):
        locking.lock_until(books.db, books.settings, books.group, MAY)
    assert marks == [True]


def test_no_file_is_read_while_a_draft_is_in_the_way(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal comes at once."""
    books.booked(document_ids=[books.document().id], no_document_reason="")
    books.draft()
    books.db.commit()
    marks = lock_marks(books, monkeypatch)
    with pytest.raises(AccountingError, match="Entwurf"):
        locking.lock_until(books.db, books.settings, books.group, MAY)
    assert marks == []


def test_nothing_changes_in_a_locked_period(books: Books) -> None:
    """Services refuse new entries, changes, receipts and opening balances there."""
    entry, document = books.booked(), books.document()
    lock(books)

    with pytest.raises(AccountingError, match="festgeschrieben"):
        books.draft()
    with pytest.raises(AccountingError, match="festgeschrieben"):
        update_entry(books.db, books.group, entry, books.values("30.00"))
    with pytest.raises(AccountingError, match="festgeschrieben"):
        link_document(books.db, books.group, entry, document)
    with pytest.raises(AccountingError):
        set_opening_balance(books.db, books.year, books.bank, Decimal("1.00"))
    with pytest.raises(AccountingError):
        create_fiscal_year(books.db, books.group.account_id, YEAR - 1)
    with pytest.raises(AccountingError):
        delete_year(books.db, books.group.account_id, books.year.id)
    # A new money account still works, it starts at 0
    assert checklist(books.db, books.group.account_id).opening_balances


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accounting_entries SET amount = 1 WHERE id = :entry",
        "UPDATE accounting_entries SET locked_at = NULL WHERE id = :entry",
        "DELETE FROM accounting_entries WHERE id = :entry",
        "UPDATE accounting_entry_lines SET net_amount = 1 WHERE entry_id = :entry",
        "DELETE FROM accounting_entry_lines WHERE entry_id = :entry",
        "DELETE FROM accounting_entry_documents WHERE entry_id = :entry",
        "UPDATE accounting_documents SET sha256 = 'x' WHERE id = :document",
        "DELETE FROM accounting_documents WHERE id = :document",
        "UPDATE accounting_audit_log SET label = 'x'",
        "DELETE FROM accounting_audit_log",
        "UPDATE accounting_opening_balances SET amount = 1",
        "DELETE FROM accounting_opening_balances",
        "UPDATE accounting_settings SET locked_until = NULL",
        "UPDATE accounting_settings SET locked_until = locked_until - 1",
        "DELETE FROM accounting_settings",
        "UPDATE accounting_entries SET booked_on = :day WHERE locked_at IS NULL",
        "TRUNCATE accounting_entries CASCADE",
        "TRUNCATE accounting_audit_log",
    ],
)
def test_the_database_refuses_changes_of_what_is_locked(books: Books, statement: str) -> None:
    """Plain SQL fails at the triggers."""
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    lock(books)
    books.booked(booked_on=date(YEAR, 6, 10))
    values = {"entry": entry.id, "document": document.id, "day": DAY}
    with pytest.raises(DatabaseError, match="books are|only takes new"), books.db.begin_nested():
        books.db.execute(text(statement), values)


def test_a_money_account_with_a_locked_opening_balance_stays(books: Books) -> None:
    """Deleting it would take the balance along, although nothing was ever booked there."""
    db, account_id = books.db, books.group.account_id
    savings = create_money_account(
        db,
        books.settings,
        account_id,
        name="Sparbuch",
        kind=MoneyAccountKind.BANK,
        ledger_account_id=books.ledger("18100").id,
    )
    set_opening_balance(db, books.year, savings, Decimal("500.00"))
    lock(books)
    with pytest.raises(AccountingError, match="festgeschriebenen Anfangsbestand"):
        delete_money_account(db, account_id, savings.id)


# --- months and hints


def test_open_months_end_where_drafts_begin(books: Books) -> None:
    """The form suggests the last finished month, old months are overdue."""
    books.booked()
    books.draft(booked_on=date(YEAR, 7, 10))
    account_id = books.group.account_id

    months = locking.open_months(books.db, account_id)
    assert len(months) == 12
    assert (months[4].entries, months[6].drafts) == (1, 1)
    assert locking.suggested_day(months) == date(YEAR, 6, 30)
    assert locking.lock_state(books.db, account_id).overdue == date(YEAR, 5, 1)

    lock(books)
    assert locking.open_months(books.db, account_id)[0].starts_on == date(YEAR, 6, 1)
    assert locking.lock_state(books.db, account_id).overdue == date(YEAR, 7, 1)


def test_a_draft_before_the_first_year_makes_no_month_overdue(books: Books) -> None:
    """No page could lock that month, so the hint would never go away."""
    books.draft(booked_on=date(YEAR - 1, 7, 10))
    account_id = books.group.account_id
    assert locking.overdue_months(books.db, account_id) == []
    assert locking.lock_state(books.db, account_id).overdue is None


def test_a_recent_month_is_not_overdue(books: Books, move_to: Callable[[date], None]) -> None:
    """The hint comes sixty days after the end of the month."""
    books.booked()
    move_to(date(YEAR, 7, 30))
    assert locking.lock_state(books.db, books.group.account_id).overdue is None
    move_to(date(YEAR, 7, 31))
    assert locking.lock_state(books.db, books.group.account_id).overdue == date(YEAR, 5, 1)


# --- reversals


def test_a_reversal_turns_a_locked_entry_around(books: Books) -> None:
    """Both stay, their sum is zero, they name each other and share the receipt."""
    document = books.document()
    entry = books.booked(
        "119.00",
        books.line("68200", "100.00", cost_center_id=books.festival.id),
        books.line("68501", "19.00"),
        document_ids=[document.id],
        no_document_reason="",
        text="Noten",
    )
    lock(books)
    user = make_user(books.db, "Kim Kassier")

    day = date(YEAR, 6, 2)
    reversal = reverse_entry(books.db, books.group, entry, day, "falsches Konto", user)
    books.db.commit()

    assert (reversal.amount, reversal.booked_on) == (Decimal("-119.00"), day)
    assert reversal.text == f"Storno zu {entry.display_number}: falsches Konto"
    assert [line.amount for line in reversal.lines] == [Decimal("-100.00"), Decimal("-19.00")]
    assert reversal.lines[0].cost_center_id == books.festival.id
    assert [row.id for row in reversal.documents] == [document.id]
    # The VAT follows the original day
    assert reversal.service_date == entry.booked_on
    books.db.refresh(entry, ["reversed_by"])
    assert entry.reversed_by is reversal and reversal.reversal_of is entry
    assert closing_balances(books.db, books.year)[books.bank.id] == Decimal("1000.00")
    assert log_of(books)[-2:] == [
        ("booked", reversal.display_number),
        ("reversed", entry.display_number),
    ]
    assert check(books) is None
    lock(books, date(YEAR, 6, 30))
    assert check(books) is None


def test_a_transfer_can_be_reversed(books: Books) -> None:
    """The money is back where it came from."""
    transfer = books.booked(
        "200.00",
        lines=(),
        direction=EntryDirection.TRANSFER,
        transfer_money_account_id=books.cash.id,
    )
    reverse_entry(books.db, books.group, transfer, DAY, "nie passiert")
    totals = closing_balances(books.db, books.year)
    assert (totals[books.bank.id], totals[books.cash.id]) == (Decimal("1000.00"), Decimal("50.00"))


def test_what_cannot_be_reversed(books: Books) -> None:
    """Drafts, reversals, reversed entries, a missing reason and wrong days are refused."""
    entry = books.booked()

    def refused(
        entry: AccountingEntry, message: str, day: date = DAY, reason: str = "falsch"
    ) -> AccountingError:
        """Expects a refusal.

        :param entry: Entry to reverse.
        :param message: Part of the message.
        :param day: Day of the reversal.
        :param reason: Why.
        :return: The refusal.
        """
        with pytest.raises(AccountingError, match=message) as error:
            reverse_entry(books.db, books.group, entry, day, reason)
        return error.value

    refused(books.draft(booked_on=date(YEAR, 8, 1)), "Entwurf")
    assert refused(entry, "warum", reason="  ").field == "reason"
    refused(entry, "höchstens", reason="x" * 201)
    assert refused(entry, "vor der Buchung", day=date(YEAR, 5, 3)).field == "booked_on"
    refused(entry, "Geschäftsjahr", day=date(YEAR + 1, 1, 2))
    lock(books)
    assert refused(entry, "festgeschrieben").field == "booked_on"
    reversal = reverse_entry(books.db, books.group, entry, date(YEAR, 6, 1), "falsch")
    refused(entry, "schon storniert", day=date(YEAR, 6, 1))
    refused(reversal, "Stornobuchung", day=date(YEAR, 6, 1))


def test_a_reversed_entry_stays_as_it_is(books: Books) -> None:
    """An open entry that was reversed cannot be changed, the sum would not be zero any more."""
    entry = books.booked()
    reverse_entry(books.db, books.group, entry, DAY, "doppelt")
    with pytest.raises(AccountingError, match="storniert"):
        update_entry(books.db, books.group, entry, books.values("30.00"))


def test_the_receipts_of_a_reversed_entry_and_its_reversal_stay(books: Books) -> None:
    """The two are a pair with the same receipts, also while they are open."""
    first, second = books.document(), books.document("zweite.pdf")
    entry = books.booked(document_ids=[first.id], no_document_reason="")
    reversal = reverse_entry(books.db, books.group, entry, DAY, "doppelt")
    for row in (entry, reversal):
        with pytest.raises(AccountingError, match="storniert|Stornobuchung"):
            link_document(books.db, books.group, row, second)
        with pytest.raises(AccountingError, match="storniert|Stornobuchung"):
            unlink_document(books.db, books.group, row, first)


def test_a_reversal_keeps_an_archived_ledger_account(books: Books) -> None:
    """An account that was archived meanwhile does not stand in the way."""
    entry = books.booked()
    books.ledger("68200").archived = True
    books.db.flush()
    assert reverse_entry(books.db, books.group, entry, DAY, "falsch").amount == Decimal("-25.00")


# --- audit log and check


def test_only_what_is_booked_gets_into_the_log(books: Books) -> None:
    """Drafts stay out; a change of a booked entry or of its receipt is there with both values."""
    document = books.document()
    draft = books.draft()
    update_entry(books.db, books.group, draft, books.values("26.00"))
    update_document(books.db, books.group, document, DocumentValues(issuer="Musikhaus Muster"))
    assert log_of(books) == []

    entry = books.booked(document_ids=[document.id], no_document_reason="")
    update_entry(books.db, books.group, entry, books.values("30.00", document_ids=[document.id]))
    row = books.db.scalars(
        select(AccountingAuditLog).order_by(AccountingAuditLog.seq.desc()).limit(1)
    ).one()
    assert (row.action, row.object_kind, row.object_id) == ("updated", ENTRY_KIND, entry.id)
    assert row.data["changes"]["amount"] == ["25.00", "30.00"]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accounting_entries SET amount = 1 WHERE id = :entry",
        "UPDATE accounting_entry_lines SET sphere = 'commercial' WHERE entry_id = :entry",
        "DELETE FROM accounting_entry_documents WHERE entry_id = :entry",
        "DELETE FROM accounting_entry_lines WHERE entry_id = :entry",
        "UPDATE accounting_entries SET locked_at = NULL WHERE id = :entry",
    ],
)
def test_the_check_finds_an_entry_changed_behind_the_triggers(books: Books, statement: str) -> None:
    """The digest in the log no longer fits; the start page and the log of the server tell."""
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    lock(books)
    assert check(books) is None

    past_the_triggers(books, statement, entry=entry.id)

    findings = check(books)
    assert findings == {"chain": None, "entries": [entry.display_number], "count": 1}
    state = locking.lock_state(books.db, books.group.account_id)
    assert not state.intact and state.findings == findings and state.checked_at


@pytest.mark.parametrize(
    ("statement", "row"),
    [
        ("UPDATE accounting_audit_log SET label = 'x' WHERE seq = 2", 2),
        ("DELETE FROM accounting_audit_log WHERE seq = 2", 3),
        ("DELETE FROM accounting_audit_log WHERE seq = 1", 2),
    ],
)
def test_the_check_finds_a_changed_or_missing_row(books: Books, statement: str, row: int) -> None:
    """The hashes of the rows no longer fit together."""
    for _index in range(3):
        books.booked()
    assert check(books) is None
    past_the_triggers(books, statement)
    findings = check(books)
    assert findings is not None and findings["chain"] == row


def test_the_check_reads_the_files_of_a_year_on_request(books: Books) -> None:
    """A changed file is only found when its year is asked for."""
    document = books.document()
    books.booked(document_ids=[document.id], no_document_reason="")
    lock(books)
    (books.settings.data_dir / document.storage_key).write_bytes(b"other")
    account_id = books.group.account_id

    locking.check_integrity(books.db, books.settings, account_id)
    assert locking.lock_state(books.db, account_id).intact
    locking.check_integrity(books.db, books.settings, account_id, books.year.id)
    assert locking.lock_state(books.db, account_id).damaged == 1


def test_the_nightly_check_looks_at_every_club(books: Books) -> None:
    """The housekeeping of the module counts the clubs whose books were changed."""
    entry = books.booked()
    lock(books)
    assert expiry.nightly(books.db, books.settings) == 0
    past_the_triggers(
        books, "UPDATE accounting_entries SET text = 'x' WHERE id = :entry", entry=entry.id
    )
    assert expiry.nightly(books.db, books.settings) == 1


# --- closing a year


def test_closing_a_year_carries_the_balances_over(books: Books) -> None:
    """The next year is opened with the closing balances, and nothing changes any more."""
    books.booked("25.00")
    account_id = books.group.account_id
    with pytest.raises(AccountingError, match="fest"):
        locking.close_year(books.db, books.group, books.year.id)
    lock(books, YEAR_END)
    assert locking.year_rows(books.db, account_id)[0].closable

    user = make_user(books.db, "Kim Kassier")
    locking.close_year(books.db, books.group, books.year.id, user)
    books.db.commit()

    assert (books.year.status, books.year.closed_by_id) == (FiscalYearStatus.CLOSED, user.id)
    following = books.db.scalars(
        select(AccountingFiscalYear).where(AccountingFiscalYear.starts_on == date(YEAR + 1, 1, 1))
    ).one()
    assert opening_balances(books.db, following) == {
        books.bank.id: Decimal("975.00"),
        books.cash.id: Decimal("50.00"),
    }
    assert log_of(books)[-1] == ("year_closed", str(YEAR))
    with pytest.raises(AccountingError, match="abgeschlossen"):
        locking.close_year(books.db, books.group, books.year.id)
    with pytest.raises(DatabaseError), books.db.begin_nested():
        books.db.execute(text("UPDATE accounting_fiscal_years SET status = 'open'"))
    assert check(books) is None


def test_a_wrong_opening_balance_of_the_next_year_is_refused(books: Books) -> None:
    """Somebody typed another balance: it has to be put right before closing."""
    following = create_fiscal_year(books.db, books.group.account_id)
    set_opening_balance(books.db, following, books.bank, Decimal("1.00"))
    lock(books, YEAR_END)
    with pytest.raises(AccountingError, match="Endbestand"):
        locking.close_year(books.db, books.group, books.year.id)
    with pytest.raises(AccountingError, match="Endbestand"):
        locking.lock_until(books.db, books.settings, books.group, date(YEAR + 1, 1, 31))


def test_years_are_closed_in_their_order(books: Books, move_to: Callable[[date], None]) -> None:
    """The second year waits for the first one."""
    following = create_fiscal_year(books.db, books.group.account_id)
    move_to(date(YEAR + 2, 1, 10))
    lock(books, following.ends_on)
    rows = {
        row.year.name: row.closable for row in locking.year_rows(books.db, books.group.account_id)
    }
    assert rows == {str(YEAR): True, str(YEAR + 1): False}
    with pytest.raises(AccountingError, match=str(YEAR)):
        locking.close_year(books.db, books.group, following.id)


# --- retention


def test_books_in_use_keep_the_account(books: Books, move_to: Callable[[date], None]) -> None:
    """Something booked counts for ten years after the end of the year, a draft does not."""
    account = books.group.account
    books.draft()
    assert retentions(books.db, account) == []
    books.booked()
    message = refusal(books.db, account)
    assert message and "Geschäftsjahr 2026" in message and "31.12.2036" in message
    move_to(date(YEAR + 11, 1, 1))
    assert refusal(books.db, account) is None


def test_an_account_with_books_is_only_deleted_after_the_lock_is_lifted(books: Books) -> None:
    """The app admin types the name to lift it, the log says so, and then everything goes."""
    db, account = books.db, books.group.account
    create_account(db, "Anderer Verein", [make_user(db, "Olivia Andere")])
    books.booked()
    lock(books)
    set_state(db, account, AccountState.DELETION)
    db.commit()
    account_id, name = account.id, account.name

    with pytest.raises(AccountError, match="aufbewahrt"):
        delete_account(db, books.settings, account, name)
    with pytest.raises(AccountError, match="stimmt nicht"):
        set_lifted(db, account, True, "falsch")
    set_lifted(db, account, True, name)
    assert log_of(books)[-1][0] == "retention_lifted"
    set_lifted(db, account, False)
    assert log_of(books)[-1][0] == "retention_restored"
    with pytest.raises(AccountError, match="aufbewahrt"):
        delete_account(db, books.settings, account, name)
    set_lifted(db, account, True, name)

    delete_account(db, books.settings, account, name)
    assert db.get(Account, account_id) is None
    assert db.scalar(select(func.count()).select_from(AccountingAuditLog)) == 0


def close_first_year(books: Books) -> None:
    """Locks and closes the year ``YEAR`` and commits.

    :param books: The books.
    """
    lock(books, YEAR_END)
    locking.close_year(books.db, books.group, books.year.id)
    books.db.commit()


def test_an_expired_year_is_deleted_with_what_only_it_needed(
    books: Books, move_to: Callable[[date], None]
) -> None:
    """Shared receipts and later reversals stay, the rest of the chain is still whole."""
    db, account_id = books.db, books.group.account_id
    document = books.document()
    old = books.booked(document_ids=[document.id], no_document_reason="")
    close_first_year(books)
    reversal = reverse_entry(db, books.group, old, date(YEAR + 1, 1, 5), "zu spät bemerkt")
    db.commit()
    ids = {"entry": old.id, "document": document.id, "reversal": reversal.id}
    # The reversal carries the receipt along, so it does not belong to the old year alone
    move_to(date(YEAR + 11, 1, 1))
    assert expiry.expired_years(db, account_id) == [books.year]
    with pytest.raises(AccountingError, match="Stornobuchungen"):
        expiry.delete_expired_year(db, books.settings, account_id, books.year.id, str(YEAR))
    lock(books, date(YEAR + 1, 1, 31))

    name = expiry.delete_expired_year(db, books.settings, account_id, books.year.id, f" {YEAR} ")
    db.commit()

    assert name == str(YEAR)
    assert db.get(AccountingEntry, ids["entry"]) is None
    assert db.get(AccountingDocument, ids["document"]) is not None
    # No row of the log was old enough to go; the start of the chain is checked all the same
    with db.begin_nested() as savepoint:
        db.execute(text("SET LOCAL session_replication_role = replica"))
        db.execute(text("DELETE FROM accounting_audit_log WHERE seq = 1"))
        assert audit.chain_error(db, account_id) == 2
        savepoint.rollback()
    kept = db.get_one(AccountingEntry, ids["reversal"])
    db.refresh(kept)
    assert kept.reversal_of_id is None and "Storno zu" in kept.text
    assert check(books) is None
    assert log_of(books)[-1] == ("year_deleted", str(YEAR))
    # The guard is back
    with pytest.raises(DatabaseError), db.begin_nested():
        db.execute(text("DELETE FROM accounting_entries WHERE locked_at IS NOT NULL"))


def test_a_shared_receipt_of_a_purchase_gets_its_own_file(
    books: Books, move_to: Callable[[date], None]
) -> None:
    """The proposal goes with the year; the source may delete the file, the reversal keeps it."""
    db, account_id = books.db, books.group.account_id
    score_set = buy(books)
    old = take_over(books, proposal_of(books, score_set))
    [document] = documents_of(db, old)
    close_first_year(books)
    reverse_entry(db, books.group, old, date(YEAR + 1, 1, 5), "zu spät bemerkt")
    db.commit()
    move_to(date(YEAR + 11, 1, 1))
    lock(books, date(YEAR + 1, 1, 31))
    expiry.delete_expired_year(db, books.settings, account_id, books.year.id, str(YEAR))
    db.commit()
    remove_receipt(db, books.settings, account_id, score_set)
    db.refresh(document)
    assert document.storage_key is not None and stored(books, document)


def test_the_files_and_the_old_log_go_with_the_year(
    books: Books, move_to: Callable[[date], None]
) -> None:
    """Receipts of the year alone, their files, history and log rows are gone, the chain holds."""
    db, account_id = books.db, books.group.account_id
    move_to(date(YEAR, 12, 31))
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    move_to(date(YEAR + 1, 2, 1))
    close_first_year(books)
    key, ids = document.storage_key, (entry.id, document.id)
    store = file_store(books.settings)
    assert store.size(key)
    move_to(date(YEAR + 11, 1, 1))

    expiry.delete_expired_year(db, books.settings, account_id, books.year.id, str(YEAR))
    db.commit()

    assert store.size(key) is None
    assert db.get(AccountingDocument, ids[1]) is None
    events = select(func.count()).where(
        ObjectEvent.kind.in_((ENTRY_KIND, DOCUMENT_KIND)), ObjectEvent.object_id.in_(ids)
    )
    assert db.scalar(events) == 0
    first = db.scalar(select(func.min(AccountingAuditLog.seq)))
    assert first and first > 1
    assert check(books) is None


def test_which_year_can_be_deleted(books: Books, move_to: Callable[[date], None]) -> None:
    """Only the oldest one, closed, over ten years old and with its name typed."""
    db, account_id = books.db, books.group.account_id
    books.booked()

    def refused(year: AccountingFiscalYear, message: str, name: str = "") -> None:
        """Expects a refusal.

        :param year: The year.
        :param message: Part of the message.
        :param name: Typed name, the right one when left out.
        """
        with pytest.raises(AccountingError, match=message):
            expiry.delete_expired_year(db, books.settings, account_id, year.id, name or year.name)

    following = create_fiscal_year(db, account_id)
    refused(books.year, "aufbewahrt")
    move_to(date(YEAR + 12, 1, 1))
    refused(following, f"zuerst das Geschäftsjahr {YEAR}")
    refused(books.year, "Schließe")
    close_first_year(books)
    refused(books.year, "stimmt nicht", "2025")


# --- cost centers


def test_a_deleted_project_leaves_an_archived_cost_center(books: Books) -> None:
    """Entries keep their cost center when the project or group behind it is gone."""
    project = PlanningProject(group_id=books.group.id, name="Herbstkonzert", kind=ProjectKind.EVENT)
    books.db.add(project)
    books.db.flush()
    books.festival.kind = CostCenterKind.PROJECT
    books.festival.planning_project_id = project.id
    entry = books.booked("25.00", books.line("68200", "25.00", cost_center_id=books.festival.id))
    lock(books)

    books.db.delete(project)
    books.db.commit()

    books.db.refresh(books.festival)
    assert books.festival.archived and books.festival.planning_project_id is None
    assert entry.lines[0].cost_center_id == books.festival.id
    assert check(books) is None


def test_a_new_entry_after_locking_gets_the_next_number(books: Books) -> None:
    """Locking does not disturb the numbers of the year."""
    first = books.booked()
    lock(books)
    second = books.booked(booked_on=date(YEAR, 6, 1))
    assert second.number == first.number + 1
    draft = create_entry(
        books.db, books.group, books.values(booked_on=date(YEAR, 6, 2), no_document_reason=REASON)
    )
    assert draft.number is None


def test_settings_of_other_clubs_are_untouched(books: Books, settings: Settings) -> None:
    """Locking and log belong to one club."""
    account = create_account(books.db, "Zweitverein", [make_user(books.db, "Zoe Zweite")])
    other = make_books(books.db, settings, "zweitverein", account)
    books.booked()
    lock(books)
    assert setup.locked_until(books.db, other.group.account_id) is None
    assert audit.list_log(books.db, other.group.account_id).total == 0
    assert books.db.get_one(AccountingSettings, books.group.account_id).locked_until == MAY
    entry_id = uuid.uuid4()
    assert audit.list_log(books.db, books.group.account_id, object_id=entry_id).rows == []


def test_the_switch_opens_the_triggers_only_for_the_transaction(books: Books) -> None:
    """``allow_deletion`` ends with the transaction."""
    books.booked()
    lock(books)
    allow_deletion(books.db)
    books.db.execute(text("DELETE FROM accounting_audit_log WHERE seq = 0"))
    assert books.db.scalar(text("SELECT current_setting('tutti.retention_lifted', true)")) == "on"
    assert list_cost_centers(books.db, books.group.account_id)


def test_a_factory_reset_waits_for_the_lifted_lock(books: Books) -> None:
    """Both variants are refused while a club has to keep its books, then the content goes."""
    db, settings = books.db, books.settings
    admin = make_user(db, "Alex Admin", is_admin=True)
    entry = books.booked()
    lock(books)
    reverse_entry(db, books.group, entry, date(YEAR, 6, 1), "falsch")
    db.commit()
    with pytest.raises(ResetError, match="Löschsperre"):
        check_retention(db)
    with pytest.raises(ResetError, match="Löschsperre"):
        reset_content(db, settings, admin, settings.instance_name)
    db.rollback()

    account = books.group.account
    set_lifted(db, account, True, account.name)
    db.commit()
    assert reset_content(db, settings, admin, settings.instance_name) == 1
    for model in (AccountingAuditLog, AccountingEntry, AccountingDocument):
        assert db.scalar(select(func.count()).select_from(model)) == 0


# ---- demo data -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "day",
    [date(2027, 1, 5), date(2027, 1, 31), date(2027, 3, 1), date(2027, 3, 31), date(2028, 2, 29)],
)
def test_the_demo_books_have_a_locked_month_and_a_reversal_on_every_day(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, day: date
) -> None:
    """The entries count back from today, so the turn of a month or year moves through them."""
    move_clock(monkeypatch, day)
    for name, module in list(sys.modules.items()):
        if name.startswith("tutti.modules.buchhaltung") and hasattr(module, "today"):
            monkeypatch.setattr(module, "today", lambda: day)
    monkeypatch.setattr(demo, "today", lambda: day)
    group = make_group(db_session, "demo-verein", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, [*group.enabled_modules, "buchhaltung"])

    demo.seed_accounting(db_session, settings, group)

    state = locking.lock_state(db_session, group.account_id)
    assert state.locked_until is not None
    assert state.locked_until < day - timedelta(days=49)
    entries = db_session.scalars(
        select(AccountingEntry).where(AccountingEntry.account_id == group.account_id)
    ).all()
    reversal = next(entry for entry in entries if entry.reversal_of_id)
    original = next(entry for entry in entries if entry.id == reversal.reversal_of_id)
    assert original.locked_at is not None
    assert reversal.locked_at is None
    assert audit.check_books(db_session, group.account_id) is None
    # The statement of the bank (#696) fits the books, whatever the year is
    check = next(
        row
        for row in bank_matching.money_checks(db_session, group.account_id)
        if row.money.name == "Vereinskonto"
    )
    assert (check.unexplained, check.open_count) == (0, 7)
