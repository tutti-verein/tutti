# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sample books for the tests of the module Buchhaltung (#692 and later issues)."""

import io
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, NamedTuple

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.groups.accounts import create_account
from tutti.models import (
    Account,
    AccountingBooks,
    AccountingCostCenter,
    AccountingDocument,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    EntryDirection,
    Group,
    MoneyAccountKind,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import (
    audit,
    audit_report,
    audits,
    donation_receipts,
    donation_setup,
    donations,
    expense_drafts,
    expense_payments,
    expense_state,
    expenses,
    expiry,
    locking,
    recurring,
    recurring_form,
)
from tutti.modules.buchhaltung.assignment import assign_group
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.cost_centers import create_cost_center
from tutti.modules.buchhaltung.documents import DocumentValues, store_document
from tutti.modules.buchhaltung.entries import EntryValues, LineValues, book_entry, create_entry
from tutti.modules.buchhaltung.ledgers import load_chart
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance

YEAR = 2026
DAY = date(YEAR, 5, 4)
# Why the entries of the tests have no receipt, unless a test is about that
REASON = "Steht auf dem Kontoauszug"
PDF = b"%PDF-1.4\n%%EOF\n"


def move_clock(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    """Moves the clock of locking, log, retention, recurring entries and expenses to a day.

    Tokens and cookies keep the real time.

    :param monkeypatch: Patches the clock.
    :param day: The new today.
    """
    moment = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    for module in (
        locking,
        expiry,
        recurring,
        recurring_form,
        expenses,
        expense_drafts,
        expense_payments,
        donations,
        donation_setup,
        donation_receipts,
        audits,
        audit_report,
    ):
        monkeypatch.setattr(module, "today", lambda: day)
    for module in (
        locking,
        audit,
        expenses,
        expense_state,
        donation_receipts,
        audits,
        audit_report,
    ):
        monkeypatch.setattr(module, "utc_now", lambda: moment)


@dataclass
class Books:
    """The books of one club, ready for entries in the fiscal year ``YEAR``."""

    db: Session
    settings: Settings
    group: Group
    year: AccountingFiscalYear
    bank: AccountingMoneyAccount
    cash: AccountingMoneyAccount
    band: AccountingCostCenter
    festival: AccountingCostCenter

    def ledger(self, number: str) -> AccountingLedgerAccount:
        """Finds a ledger account.

        :param number: Its number.
        :return: The account.
        """
        return self.db.scalars(
            select(AccountingLedgerAccount).where(
                AccountingLedgerAccount.books_id == self.group.books_id,
                AccountingLedgerAccount.number == number,
            )
        ).one()

    def line(self, number: str, amount: str, **values: Any) -> LineValues:
        """Builds a line.

        :param number: Number of the ledger account.
        :param amount: Gross amount.
        :param values: Further values of ``LineValues``.
        :return: The line.
        """
        return LineValues(self.ledger(number).id, Decimal(amount), **values)

    def values(self, amount: str = "25.00", *lines: LineValues, **values: Any) -> EntryValues:
        """Builds the values of an entry, an expense from the bank account unless told otherwise.

        :param amount: Amount.
        :param lines: Lines, one for sheet music over the whole amount when left out.
        :param values: Further values of ``EntryValues``.
        :return: The values.
        """
        values.setdefault("booked_on", DAY)
        values.setdefault("direction", EntryDirection.OUT)
        values.setdefault("money_account_id", self.bank.id)
        values.setdefault("lines", lines or (self.line("68200", amount),))
        values.setdefault("no_document_reason", REASON)
        return EntryValues(amount=Decimal(amount), **values)

    def draft(self, amount: str = "25.00", *lines: LineValues, **values: Any) -> AccountingEntry:
        """Creates a draft, see ``values``.

        :param amount: Amount.
        :param lines: Lines.
        :param values: Further values.
        :return: The draft.
        """
        return create_entry(self.db, self.group, self.values(amount, *lines, **values))

    def booked(self, amount: str = "25.00", *lines: LineValues, **values: Any) -> AccountingEntry:
        """Creates and books an entry, see ``values``.

        :param amount: Amount.
        :param lines: Lines.
        :param values: Further values.
        :return: The entry.
        """
        return book_entry(self.db, self.group, self.draft(amount, *lines, **values))

    def document(self, filename: str = "rechnung.pdf", **values: Any) -> AccountingDocument:
        """Stores a receipt.

        :param filename: Name of the upload.
        :param values: Values of ``DocumentValues``.
        :return: The receipt.
        """
        return store_document(
            self.db,
            self.settings,
            self.group,
            io.BytesIO(PDF),
            filename,
            DocumentValues(**values),
        )


def make_books(
    db: Session, settings: Settings, slug: str = "beispiel", account: Account | None = None
) -> Books:
    """Creates a group that leads the bookkeeping, with chart, money accounts and cost centers.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :param slug: Slug of the group.
    :param account: Account of the group, the default one when left out.
    :return: The books.
    """
    db.info[SETTINGS] = settings
    group = make_group(db, slug, "Stadtkapelle Beispielstadt", account)
    switch_modules(db, group, [*group.enabled_modules, "buchhaltung"])
    # Switching the module on gave the group its cost center
    centers = select(AccountingCostCenter).where(AccountingCostCenter.group_id == group.id)
    return fill_books(db, settings, group, db.scalars(centers).one())


def fill_books(db: Session, settings: Settings, group: Group, band: AccountingCostCenter) -> Books:
    """Fills empty books with chart, fiscal year, money accounts and a cost center.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :param group: Group that leads the books.
    :param band: Its cost center.
    :return: The books.
    """
    books_id = group.books_id
    load_chart(db, books_id, SKR42)
    books = Books(
        db,
        settings,
        group,
        create_fiscal_year(db, books_id, YEAR),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        band,
        create_cost_center(db, books_id, name="Sommerfest", code="FEST"),
    )
    books.bank = create_money_account(
        db,
        settings,
        books_id,
        name="Vereinskonto",
        kind=MoneyAccountKind.BANK,
        ledger_account_id=books.ledger("18000").id,
    )
    books.cash = create_money_account(
        db,
        settings,
        books_id,
        name="Barkasse",
        kind=MoneyAccountKind.CASH,
        ledger_account_id=books.ledger("16000").id,
    )
    db.commit()
    return books


class Two(NamedTuple):
    """The books of the club and those of its friends' association."""

    club: Books
    friends: Books


def make_two_books(db: Session, settings: Settings) -> Two:
    """Creates an account whose friends' association keeps books of its own (#1389).

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :return: Both books, filled alike and each led by a group of its own.
    """
    owner = make_user(db, "Kim")
    account = create_account(db, "Musikverein Beispielstadt", [owner])
    club = make_books(db, settings, account=account)
    books = AccountingBooks(
        id=uuid.uuid4(), account_id=account.id, name="Förderverein Beispielstadt"
    )
    db.add(books)
    group = make_group(db, "foerderverein", "Förderverein", account)
    assign_group(db, settings, group, books)
    switch_modules(db, group, [*group.enabled_modules, "buchhaltung"])
    # The one in the books of the club, from before the group was assigned, is archived
    centers = select(AccountingCostCenter).where(
        AccountingCostCenter.group_id == group.id, AccountingCostCenter.books_id == group.books_id
    )
    return Two(club, fill_books(db, settings, group, db.scalars(centers).one()))


def make_lockable_books(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, slug: str = "beispiel"
) -> Books:
    """Creates books with opening balances and moves the clock to February of the next year.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :param slug: Slug of the group.
    :return: The books.
    """
    move_clock(monkeypatch, date(YEAR + 1, 2, 1))
    books = make_books(db, settings, slug)
    for money, amount in ((books.bank, "1000.00"), (books.cash, "50.00")):
        set_opening_balance(db, books.year, money, Decimal(amount))
    db.commit()
    return books
