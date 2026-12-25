# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the entries of the books (#692): lines, tax, numbers, versions, history."""

import threading
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from tests.accounting_helpers import Books, make_books
from tests.factories import make_user
from tests.race_helpers import wait_for_locks
from tutti.config import Settings
from tutti.groups.account_deletion import ACCOUNTING_MODELS
from tutti.groups.accounts import create_account
from tutti.groups.retention import allow_deletion
from tutti.models import (
    Account,
    AccountingEntry,
    AccountingEntryLine,
    AccountingFiscalYear,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    Group,
    ObjectEvent,
    Sphere,
    TaxKey,
    User,
    VatStatus,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung.entries import book_entry, create_entry, delete_draft, update_entry
from tutti.modules.buchhaltung.errors import AccountingError, EntryConflictError
from tutti.modules.buchhaltung.setup import set_vat_status
from tutti.modules.buchhaltung.years import create_fiscal_year


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates the books of a club.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The books.
    """
    return make_books(db_session, settings)


def events_of(db: Session, entry_id: object) -> list[ObjectEvent]:
    """Reads the history of an entry.

    :param db: Database session.
    :param entry_id: Its id.
    :return: Events, the oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.kind == "buchhaltung.entry", ObjectEvent.object_id == entry_id)
            .order_by(ObjectEvent.seq)
        )
    )


# --- lines and tax


def test_entry_with_three_lines_two_cost_centers_and_two_tax_keys(books: Books) -> None:
    """The lines keep their own account, cost center and tax and add up to the entry."""
    set_vat_status(books.db, books.group.account_id, VatStatus.STANDARD, date(2026, 1, 1))
    entry = books.booked(
        "310.00",
        books.line("42051", "107.00", cost_center_id=books.festival.id),
        books.line("42052", "119.00", cost_center_id=books.festival.id),
        books.line("40000", "84.00", cost_center_id=books.band.id),
        direction=EntryDirection.IN,
        money_account_id=books.cash.id,
    )
    books.db.commit()
    books.db.expire_all()

    food, drinks, fee = entry.lines
    assert (food.tax_key, food.net_amount, food.tax_amount) == (
        TaxKey.OUTPUT_REDUCED,
        Decimal("100.00"),
        Decimal("7.00"),
    )
    assert (drinks.tax_key, drinks.net_amount, drinks.tax_amount) == (
        TaxKey.OUTPUT_STANDARD,
        Decimal("100.00"),
        Decimal("19.00"),
    )
    assert (fee.tax_key, fee.tax_amount) == (TaxKey.NOT_TAXABLE, Decimal("0.00"))
    assert {line.cost_center.code for line in entry.lines} == {"FEST", books.band.code}
    assert [line.sphere for line in entry.lines] == [
        Sphere.COMMERCIAL,
        Sphere.COMMERCIAL,
        Sphere.IDEAL,
    ]


def test_service_date_decides_the_vat_status(books: Books) -> None:
    """The club leaves the small business in July; what was done before keeps the old status."""
    set_vat_status(books.db, books.group.account_id, VatStatus.STANDARD, date(2026, 7, 1))
    income = {"direction": EntryDirection.IN, "booked_on": date(2026, 7, 20)}

    before = books.draft("107.00", books.line("42010", "107.00"), **income)
    late_payment = books.draft(
        "107.00", books.line("42010", "107.00"), service_date=date(2026, 6, 30), **income
    )
    invoice_day = books.draft(
        "107.00", books.line("42010", "107.00"), document_date=date(2026, 6, 30), **income
    )

    assert before.lines[0].tax_key == TaxKey.OUTPUT_REDUCED
    assert late_payment.lines[0].tax_key == TaxKey.SMALL_BUSINESS
    assert late_payment.lines[0].tax_amount == 0
    assert invoice_day.lines[0].tax_key == TaxKey.SMALL_BUSINESS


def test_small_business_may_not_charge_vat_but_owes_reverse_charge(books: Books) -> None:
    """A key with VAT is refused, the tax of an invoice from abroad comes on top."""
    with pytest.raises(AccountingError, match="Steuerschlüssel"):
        books.draft(
            "10.00",
            books.line("42010", "10.00", tax_key=TaxKey.OUTPUT_REDUCED),
            direction=EntryDirection.IN,
        )

    entry = books.draft("24.00", books.line("64950", "24.00", tax_key=TaxKey.REVERSE_CHARGE))

    line = entry.lines[0]
    assert (line.net_amount, line.tax_amount) == (Decimal("24.00"), Decimal("4.56"))


def test_a_negative_line_keeps_a_fee_back(books: Books) -> None:
    """100 euros income minus 2 euros fee are 98 euros on the bank account."""
    entry = books.booked(
        "98.00",
        books.line("42010", "100.00"),
        books.line("68550", "-2.00"),
        direction=EntryDirection.IN,
    )

    assert sum(line.amount for line in entry.lines) == entry.amount == Decimal("98.00")


@pytest.mark.parametrize("amount", ["0", "-5.00", "1.005", "NaN", "100000000.00"])
def test_bad_amounts_are_refused(books: Books, amount: str) -> None:
    """Zero, negative, fractions of a cent and too large amounts never reach the database."""
    with pytest.raises(AccountingError):
        books.draft(amount, lines=())


# --- completeness and numbers


def test_a_draft_may_be_incomplete_but_not_booked(books: Books) -> None:
    """Without lines, or with lines that do not add up, booking is refused and takes no number."""
    empty = books.draft("30.00", lines=())
    short = books.draft("30.00", books.line("68200", "20.00"))

    with pytest.raises(AccountingError, match="wofür"):
        book_entry(books.db, books.group, empty)
    with pytest.raises(AccountingError, match="20,00 €.*30,00 €"):
        book_entry(books.db, books.group, short)
    assert books.year.last_number == 0


def test_numbers_have_no_gap_after_deleting_a_draft(books: Books) -> None:
    """A deleted draft never had a number, so the booked ones follow each other."""
    first = books.booked()
    dropped = books.draft()
    dropped_id = dropped.id
    delete_draft(books.db, books.group, dropped)
    second = books.booked()
    books.db.commit()

    assert [first.display_number, second.display_number] == ["2026-0001", "2026-0002"]
    assert books.db.get(AccountingEntry, dropped_id) is None
    assert events_of(books.db, dropped_id)[-1].event == "deleted"


def test_each_fiscal_year_counts_on_its_own(books: Books) -> None:
    """The first entry of the next year starts at one again."""
    create_fiscal_year(books.db, books.group.account_id, 2027)
    books.booked()

    assert books.booked(booked_on=date(2027, 1, 2)).display_number == "2027-0001"


def test_booking_needs_an_open_fiscal_year(books: Books) -> None:
    """No year for the day, or a closed one, refuses the booking."""
    with pytest.raises(AccountingError, match="noch kein Geschäftsjahr"):
        books.booked(booked_on=date(2030, 1, 1))
    draft = books.draft()
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()

    with pytest.raises(AccountingError, match="abgeschlossen"):
        book_entry(books.db, books.group, draft)


def test_booked_entries_cannot_be_deleted(books: Books) -> None:
    """Only a reversal takes a booked entry back."""
    entry = books.booked()

    with pytest.raises(AccountingError, match="stornieren") as error:
        delete_draft(books.db, books.group, entry)
    assert error.value.status == 409


def test_two_bookings_at_once_get_different_numbers(
    migrated_engine: Engine, settings: Settings
) -> None:
    """The second booking waits for the year of the first one.

    Uses real commits on two connections, so it cleans up after itself.
    """
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        owner = make_user(setup, "Olivia Wettlauf")
        account = create_account(setup, "Musikverein", [owner])
        books = make_books(setup, settings, "wettlauf-buchung", account)
        entry_ids = [books.draft().id, books.draft().id]
        setup.commit()
        account_id, group_id, owner_id = account.id, books.group.id, owner.id
    numbers: list[int] = []

    def book_second() -> None:
        """Books the second draft while the first booking is not committed yet."""
        with factory() as late:
            entry = book_entry(
                late, late.get_one(Group, group_id), late.get_one(AccountingEntry, entry_ids[1])
            )
            late.commit()
            numbers.append(entry.number)

    try:
        with factory() as first:
            entry = book_entry(
                first, first.get_one(Group, group_id), first.get_one(AccountingEntry, entry_ids[0])
            )
            numbers.append(entry.number)
            thread = threading.Thread(target=book_second)
            thread.start()
            wait_for_locks(factory, thread)  # waits for the year
            first.commit()
        thread.join(timeout=15)
        assert numbers == [1, 2]
    finally:
        with factory() as cleanup:
            allow_deletion(cleanup)
            for model in ACCOUNTING_MODELS:
                for row in cleanup.scalars(select(model).where(model.account_id == account_id)):
                    cleanup.delete(row)
                cleanup.flush()
            cleanup.delete(cleanup.get_one(Group, group_id))
            cleanup.flush()
            cleanup.delete(cleanup.get_one(Account, account_id))
            cleanup.delete(cleanup.get_one(User, owner_id))
            cleanup.commit()


# --- changes


def test_changing_a_booked_entry_is_recorded_with_old_and_new_value(books: Books) -> None:
    """The history names what changed, the number stays."""
    entry = books.booked("25.00", text="Marsch")
    version = entry.version

    update_entry(books.db, books.group, entry, books.values("27.50", text="Marsch"), version)

    assert (entry.version, entry.number) == (version + 1, 1)
    event = events_of(books.db, entry.id)[-1]
    assert event.event == "updated"
    assert set(event.data["changes"]) == {"amount", "lines"}
    assert event.data["changes"]["amount"] == ["25.00", "27.50"]


def test_an_old_version_is_refused(books: Books) -> None:
    """Whoever saves after somebody else gets a conflict and overwrites nothing."""
    entry = books.draft("25.00")
    seen = entry.version
    update_entry(books.db, books.group, entry, books.values("26.00"), seen)

    with pytest.raises(EntryConflictError) as error:
        update_entry(books.db, books.group, entry, books.values("99.00"), seen)
    with pytest.raises(EntryConflictError):
        book_entry(books.db, books.group, entry, version=seen)

    assert error.value.status == 409
    assert entry.amount == Decimal("26.00")


def test_a_booked_entry_stays_in_its_fiscal_year(books: Books) -> None:
    """Its number belongs to the year, so another year is refused; a locked one never changes."""
    create_fiscal_year(books.db, books.group.account_id, 2027)
    entry = books.booked()

    with pytest.raises(AccountingError, match="anderen Geschäftsjahr"):
        update_entry(books.db, books.group, entry, books.values(booked_on=date(2027, 1, 5)))

    entry.locked_at = utc_now()
    books.db.flush()
    with pytest.raises(AccountingError, match="festgeschrieben"):
        update_entry(books.db, books.group, entry, books.values("1.00"))


def test_changing_an_entry_removes_the_old_lines(books: Books) -> None:
    """The lines are replaced, none is left behind."""
    entry = books.draft("30.00", books.line("68200", "10.00"), books.line("68150", "20.00"))

    update_entry(books.db, books.group, entry, books.values("30.00"))

    left = books.db.scalars(
        select(AccountingEntryLine).where(AccountingEntryLine.entry_id == entry.id)
    ).all()
    assert [line.amount for line in left] == [Decimal("30.00")]


# --- transfers and other clubs


def test_transfer_needs_two_money_accounts_and_no_lines(books: Books) -> None:
    """Cash brought to the bank is neither income nor cost."""
    transfer = {"direction": EntryDirection.TRANSFER, "money_account_id": books.cash.id}
    entry = books.booked("50.00", lines=(), transfer_money_account_id=books.bank.id, **transfer)

    assert (entry.status, entry.lines) == (EntryStatus.BOOKED, [])
    for wrong in (
        {"lines": ()},
        {"lines": (), "transfer_money_account_id": books.cash.id},
        {"transfer_money_account_id": books.bank.id},
    ):
        with pytest.raises(AccountingError):
            books.draft("50.00", **transfer, **wrong)


def test_accounts_of_another_club_are_unknown(
    books: Books, db_session: Session, settings: Settings
) -> None:
    """Money account, ledger account and cost center must belong to the same club."""
    foreign_owner = make_user(db_session, "Fremd")
    other = make_books(
        db_session, settings, "fremd", create_account(db_session, "Fremdverein", [foreign_owner])
    )

    with pytest.raises(AccountingError, match="Geldkonto"):
        books.draft(money_account_id=other.bank.id)
    with pytest.raises(AccountingError, match="Sachkonto"):
        books.draft("25.00", other.line("68200", "25.00"))
    with pytest.raises(AccountingError, match="Kostenstelle"):
        books.draft("25.00", books.line("68200", "25.00", cost_center_id=other.band.id))
    assert other.booked().number == 1
    assert books.booked().number == 1


def test_archived_accounts_stay_on_old_entries_only(books: Books) -> None:
    """An archived account cannot be chosen anew, an entry that uses it can still be changed."""
    entry = books.draft()
    books.ledger("68200").archived = True
    books.bank.archived = True
    books.db.flush()

    update_entry(books.db, books.group, entry, books.values("26.00"))

    with pytest.raises(AccountingError, match="archiviert"):
        books.draft()


def test_changes_raise_the_change_number_of_the_entry(books: Books) -> None:
    """The sync of the apps sees a changed line as a change of the entry."""
    entry = books.draft()
    books.db.refresh(entry)
    first = entry.change_seq

    update_entry(books.db, books.group, entry, books.values("26.00"))
    books.db.refresh(entry)

    account = books.db.get_one(Account, books.group.account_id)
    books.db.refresh(account)
    assert first < entry.change_seq <= account.accounting_change_seq


def test_the_creator_is_kept_and_leaves_with_the_user(books: Books) -> None:
    """Deleting a user keeps the entry."""
    user = make_user(books.db, "Kassier")
    entry = create_entry(books.db, books.group, books.values(), user)
    books.db.commit()
    books.db.delete(user)
    books.db.commit()
    books.db.refresh(entry)

    assert entry.created_by_id is None
    assert books.db.scalar(select(AccountingFiscalYear.id)) is not None
