# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the journal, the ledger of a money account and the start page figures (#694).

They work on the services of ``tutti.modules.buchhaltung.journal``; the routes on top of them are
tested in ``test_buchhaltung_entries_api.py`` and ``test_buchhaltung_entry_pages.py``. Names and
numbers are invented.
"""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, Books, make_books
from tests.helpers import count_queries
from tutti.config import Settings
from tutti.models import (
    AccountingEntry,
    AccountingMoneyAccount,
    EntryDirection,
    EntryStatus,
    Sphere,
    VatStatus,
)
from tutti.modules.buchhaltung import journal
from tutti.modules.buchhaltung.entries import book_entry, update_entry, values_of
from tutti.modules.buchhaltung.setup import set_vat_status
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


@pytest.fixture(autouse=True)
def rows(books: Books) -> dict[str, AccountingEntry]:
    """Books takings of a festival, a purchase with receipt and a transfer, and leaves a draft.

    :param books: The books.
    :return: The entries by name.
    """
    takings = books.booked(
        "400.00",
        books.line("42051", "250.00", cost_center_id=books.festival.id),
        books.line("42052", "150.00", cost_center_id=books.festival.id),
        booked_on=date(2026, 7, 5),
        direction=EntryDirection.IN,
        money_account_id=books.cash.id,
        text="Einnahmen am Sommerfest",
    )
    purchase = books.booked(
        "25.50", counterparty="Notenversand Muster", document_ids=[books.document().id]
    )
    transfer = books.booked(
        "300.00",
        lines=(),
        booked_on=date(2026, 7, 6),
        direction=EntryDirection.TRANSFER,
        money_account_id=books.cash.id,
        transfer_money_account_id=books.bank.id,
        text="Eingezahlt",
    )
    draft = books.draft("12.00", text="Kuchen 100%")
    books.db.commit()
    return {"takings": takings, "purchase": purchase, "transfer": transfer, "draft": draft}


def listed(books: Books, **wanted: Any) -> tuple[list[str], str, str]:
    """Lists with a filter.

    :param books: The books.
    :param wanted: Values of ``EntryFilter``.
    :return: Text or payment partner of each entry, income and expenses.
    """
    page = journal.list_entries(books.db, books.group.account_id, journal.EntryFilter(**wanted))
    names = [entry.text or entry.counterparty for entry in page.entries]
    return names, str(page.sums.income), str(page.sums.expenses)


def test_the_journal_lists_the_newest_first_and_leaves_drafts_out_of_the_sums(books: Books) -> None:
    """Transfers move money within the club, so they are neither income nor expense."""
    assert listed(books) == (
        ["Eingezahlt", "Einnahmen am Sommerfest", "Kuchen 100%", "Notenversand Muster"],
        "400.00",
        "25.50",
    )


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("sommerfest", ["Einnahmen am Sommerfest"]),
        ("notenversand", ["Notenversand Muster"]),
        ("2026-0002", ["Notenversand Muster"]),
        # Digits alone are the running number, not a part of 2026-0002
        ("2", ["Notenversand Muster"]),
        ("20", []),
        ("2026", []),
        ("25,50", ["Notenversand Muster"]),
        ("-25,50", ["Notenversand Muster"]),
        ("1e200000", []),
        ("99999999999999999999", []),
        ("100%", ["Kuchen 100%"]),
        ("%", ["Kuchen 100%"]),
        ("gibt es nicht", []),
    ],
)
def test_search(books: Books, text: str, found: list[str]) -> None:
    """Text, partner, number and amount are found; wildcards of the database stay plain text."""
    assert listed(books, text=text)[0] == found


def test_filters_on_lines_add_up_only_the_matching_lines(books: Books) -> None:
    """An entry split over accounts counts with the part the filter is about."""
    drinks = books.ledger("42052").id
    assert listed(books, ledger_account_id=drinks)[:2] == (["Einnahmen am Sommerfest"], "150.00")
    assert listed(books, cost_center_id=books.festival.id)[1] == "400.00"
    assert listed(books, sphere=Sphere.COMMERCIAL)[0] == ["Einnahmen am Sommerfest"]


def test_filters_on_the_entry(books: Books) -> None:
    """Days, status, direction, money account and missing receipts."""
    assert listed(books, starts_on=date(2026, 7, 5), ends_on=date(2026, 7, 5))[0] == [
        "Einnahmen am Sommerfest"
    ]
    assert listed(books, status=EntryStatus.DRAFT)[2] == "12.00"
    assert listed(books, direction=EntryDirection.TRANSFER)[0] == ["Eingezahlt"]
    assert "Notenversand Muster" not in listed(books, without_document=True)[0]
    # The bank sees the transfer as money that came in
    names, income, expenses = listed(books, money_account_id=books.bank.id)
    assert "Eingezahlt" in names
    assert (income, expenses) == ("300.00", "25.50")


def test_entries_that_do_not_fit_the_vat_status(books: Books) -> None:
    """Once the club charges VAT from the start of the year on, its takings need another key."""
    assert listed(books, tax_misfit=True)[0] == []
    set_vat_status(
        books.db, books.group.account_id, valid_from=date(2026, 1, 1), status=VatStatus.STANDARD
    )
    assert listed(books, tax_misfit=True)[0] == ["Einnahmen am Sommerfest"]


def test_the_ledger_runs_with_every_entry_and_every_change(
    books: Books, rows: dict[str, AccountingEntry]
) -> None:
    """Opening balance, booking, transfer and a changed amount all show in the balance at once."""
    set_opening_balance(books.db, books.year, books.cash, Decimal("100.00"))

    def balances(money: AccountingMoneyAccount) -> list[str]:
        """Reads the running balance of a money account."""
        ledger = journal.money_ledger(books.db, money, books.year)
        assert ledger.closing == (ledger.lines[-1].balance if ledger.lines else ledger.opening)
        return [str(line.balance) for line in ledger.lines]

    assert balances(books.cash) == ["500.00", "200.00"]
    assert balances(books.bank) == ["-25.50", "274.50"]
    assert journal.money_ledger(books.db, books.bank, books.year).drafts == 1

    purchase = rows["purchase"]
    changed = books.values("30.00", document_ids=values_of(purchase).document_ids)
    update_entry(books.db, books.group, purchase, changed)
    book_entry(books.db, books.group, rows["draft"])
    assert balances(books.bank) == ["-30.00", "-42.00", "258.00"]


def test_the_next_year_starts_with_the_balance_of_the_last(books: Books) -> None:
    """Nobody has to enter an opening balance after the first year."""
    following = create_fiscal_year(books.db, books.group.account_id, 2027)
    ledger = journal.money_ledger(books.db, books.cash, following)
    assert (str(ledger.opening), ledger.opening_entered, ledger.total) == ("100.00", False, 0)


def test_the_overview_adds_up_money_and_year(books: Books) -> None:
    """Balances and sums of the year; what is still to do is in ``todo.py``."""
    found = journal.overview(books.db, books.group.account_id)

    assert [(row.money.name, str(row.amount)) for row in found.balances] == [
        ("Barkasse", "100.00"),
        ("Vereinskonto", "274.50"),
    ]
    assert found.total == Decimal("374.50")
    assert found.sums.difference == Decimal("374.50")


def test_the_balance_of_today_leaves_out_later_days(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is booked ahead stands next to the balance, also when it is in the next year."""
    monkeypatch.setattr(journal, "today", lambda: date(2026, 7, 5))
    following = create_fiscal_year(books.db, books.group.account_id, 2027)
    books.booked("40.00", booked_on=following.starts_on)
    books.db.commit()

    found = journal.overview(books.db, books.group.account_id)

    # The transfer is of 6 July
    assert [(row.money.name, str(row.amount), str(row.upcoming)) for row in found.balances] == [
        ("Barkasse", "400.00", "-300.00"),
        ("Vereinskonto", "-25.50", "260.00"),
    ]
    assert (found.total, found.upcoming) == (Decimal("374.50"), Decimal("-40.00"))
    monkeypatch.setattr(journal, "today", lambda: date(2026, 7, 6))
    found = journal.overview(books.db, books.group.account_id)
    assert [row.upcoming for row in found.balances] == [0, Decimal("-40.00")]


def test_an_archived_account_shows_what_is_still_to_come(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty today, but money goes in later: both together would lack it."""
    monkeypatch.setattr(journal, "today", lambda: date(2026, 1, 1))
    books.cash.archived = True
    books.db.commit()
    found = journal.overview(books.db, books.group.account_id)
    assert [(row.money.name, row.amount) for row in found.balances] == [
        ("Barkasse", 0),
        ("Vereinskonto", 0),
    ]
    assert found.upcoming == Decimal("374.50")


def test_money_on_an_archived_account_still_counts(books: Books) -> None:
    """The total would be wrong without it; an empty archived account is left out."""
    books.cash.archived = True
    books.db.commit()
    assert journal.overview(books.db, books.group.account_id).total == Decimal("374.50")
    books.cash.archived = False
    books.booked(
        "100.00",
        lines=(),
        direction=EntryDirection.TRANSFER,
        money_account_id=books.cash.id,
        transfer_money_account_id=books.bank.id,
    )
    books.cash.archived = True
    books.db.commit()
    found = journal.overview(books.db, books.group.account_id)
    assert [row.money.name for row in found.balances] == ["Vereinskonto"]


def test_reading_the_journal_does_not_ask_more_for_more_entries(books: Books) -> None:
    """The lines, accounts and receipts of a page come with a fixed number of queries."""
    account_id = books.group.account_id
    books.db.expire_all()
    with count_queries(books.db.connection()) as few:
        journal.list_entries(books.db, account_id, journal.EntryFilter())
    for _count in range(5):
        books.booked("5.00", document_ids=[books.document().id], booked_on=DAY)
    books.db.commit()
    books.db.expire_all()
    with count_queries(books.db.connection()) as many:
        journal.list_entries(books.db, account_id, journal.EntryFilter())
    assert len(many) <= len(few) + 1
