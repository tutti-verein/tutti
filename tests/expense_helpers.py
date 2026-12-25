# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sample expense claims for the tests of #699. Names, IBANs and amounts are invented."""

import io
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, YEAR, Books, make_books, move_clock
from tests.bank_helpers import MEMBER_IBAN, OWN_IBAN
from tests.factories import add_member, make_user
from tutti import data_crypto
from tutti.config import Settings
from tutti.models import AccountingExpenseClaim, AccountingSettings, Role, User
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.money_accounts import update_money_account
from tutti.modules.buchhaltung.years import set_opening_balance

# Day of the receipt, and the day the tests take for today
SPENT = date(YEAR, 5, 4)
TODAY = date(YEAR, 5, 20)


def make_expense_books(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, slug: str = "beispiel"
) -> Books:
    """Creates books that can pay: a key for bank data, a bank account with IBAN, money on it.

    :param db: Database session, committed.
    :param settings: Settings of the app, they get the key.
    :param monkeypatch: Moves the clock to ``TODAY``.
    :param slug: Slug of the group.
    :return: The books.
    """
    move_clock(monkeypatch, TODAY)
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books = make_books(db, settings, slug)
    account_id = books.group.account_id
    update_money_account(db, settings, account_id, books.bank.id, {"iban": OWN_IBAN})
    set_opening_balance(db, books.year, books.bank, Decimal("1000.00"))
    db.commit()
    return books


def join(books: Books, name: str, *roles: str) -> User:
    """Creates a member of the leading group.

    :param books: The books.
    :param name: Their name.
    :param roles: Further standard roles, e.g. ``kassier``.
    :return: The user.
    """
    user = make_user(books.db, name)
    add_member(books.db, books.group, user, Role.MEMBER, extra_roles=roles)
    return user


def upload(name: str = "bon.pdf", content: bytes = PDF) -> expenses.Upload:
    """Builds a receipt as it is sent.

    :param name: File name.
    :param content: The file.
    :return: The upload.
    """
    return expenses.Upload(io.BytesIO(content), name)


def values(amount: str = "25.00", **changes: Any) -> expenses.ClaimValues:
    """Builds what is entered for a claim.

    :param amount: Amount.
    :param changes: Other values of ``ClaimValues``.
    :return: The values.
    """
    entered = {
        "spent_on": SPENT,
        "purpose": "Kaffee für die Probe",
        "iban": MEMBER_IBAN,
        "account_holder": "",
        **changes,
    }
    return expenses.ClaimValues(amount=Decimal(amount), **entered)


def hand_in(
    books: Books, member: User, amount: str = "25.00", *, by: User | None = None, **changes: Any
) -> AccountingExpenseClaim:
    """Hands in a claim and commits.

    :param books: The books.
    :param member: Who gets the money.
    :param amount: Amount.
    :param by: Who enters it, the member when left out.
    :param changes: Other values of ``ClaimValues``.
    :return: The claim.
    """
    claim = expenses.submit(
        books.db,
        books.settings,
        books.group.account_id,
        member,
        values(amount, **changes),
        upload(),
        by or member,
    )
    books.db.commit()
    # The change number is written past the object
    books.db.refresh(claim)
    return claim


def approve(books: Books, claim: AccountingExpenseClaim, user: User) -> AccountingExpenseClaim:
    """Approves a claim on the ledger account for other costs and commits.

    :param books: The books.
    :param claim: The claim.
    :param user: The treasurer.
    :return: The claim, freshly read.
    """
    expenses.approve(
        books.db,
        books.group.account_id,
        claim.id,
        books.ledger("68200").id,
        claim.cost_center_id,
        user,
    )
    books.db.commit()
    books.db.refresh(claim)
    return claim


def approved(books: Books, member: User, treasurer: User, *amounts: str) -> list:
    """Hands in and approves several claims.

    :param books: The books.
    :param member: Who gets the money.
    :param treasurer: Who approves.
    :param amounts: Amount of each.
    :return: The claims.
    """
    return [approve(books, hand_in(books, member, each), treasurer) for each in amounts]


def ask_twice_from(books: Books, amount: str | None) -> None:
    """Sets the amount from which a second approval is needed.

    :param books: The books.
    :param amount: The amount, ``None`` for never.
    """
    row = books.db.get_one(AccountingSettings, books.group.account_id)
    row.second_approval_from = Decimal(amount) if amount else None
    books.db.commit()
