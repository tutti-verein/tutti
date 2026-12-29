# SPDX-License-Identifier: AGPL-3.0-or-later
"""The first steps in the books of a club (#693): what is prepared and what is still missing.

Switching the module on prepares what needs no decision (``prepare_books``). The rest is a short
list the start page shows until it is done (``checklist``): chart of accounts, money accounts,
fiscal year and opening balances. Nothing here commits.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.groups.accounts import remaining_group
from tutti.models import (
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingSettings,
    AccountingVatPeriod,
    Group,
)
from tutti.modules.buchhaltung.cost_centers import ensure_group_centers
from tutti.modules.buchhaltung.setup import settings_of


def prepare_books(db: Session, group: Group) -> None:
    """Prepares the books when a group switches the module on; safe to call again.

    :param db: Database session.
    :param group: The leading group.
    """
    settings_of(db, group.books_id)
    ensure_group_centers(db, group.books_id)


def books_set_up(db: Session, books_id: uuid.UUID) -> bool:
    """Tells whether somebody has begun to set up some books.

    What ``prepare_books`` does by itself does not count, nobody would miss it.

    :param db: Database session.
    :param books_id: The books.
    :return: True when there is a ledger account, a money account or a fiscal year.
    """
    tables = (AccountingLedgerAccount, AccountingMoneyAccount, AccountingFiscalYear)
    return any(db.scalar(select(exists().where(table.books_id == books_id))) for table in tables)


def only_group_of_books(db: Session, group: Group) -> bool:
    """Tells whether nobody would reach the books any more without a group.

    :param db: Database session.
    :param group: The group.
    :return: True when no other group shares its books and somebody has begun to set them up.
    """
    if remaining_group(db, group.books_id, group.id, of_books=True) is not None:
        return False
    return books_set_up(db, group.books_id)


@dataclass(frozen=True)
class Checklist:
    """What of the setup is done.

    :param vat_status: Somebody has said whether the club is a small business.
    :param chart: There are ledger accounts.
    :param money_accounts: There is a money account in use.
    :param fiscal_year: There is a fiscal year for today.
    :param opening_balances: Every money account in use has an opening balance in the first year;
        once its start is locked (#695) none can be entered any more, a later account starts at 0.
    """

    vat_status: bool
    chart: bool
    money_accounts: bool
    fiscal_year: bool
    opening_balances: bool

    @property
    def complete(self) -> bool:
        """Tells whether entries can be made.

        :return: Whether every step is done.
        """
        return all(vars(self).values())


def checklist(db: Session, books_id: uuid.UUID) -> Checklist:
    """Finds out what of the setup is done.

    :param db: Database session.
    :param books_id: The books.
    :return: The steps.
    """
    day = today()
    year, ledger = AccountingFiscalYear, AccountingLedgerAccount
    money, balance = AccountingMoneyAccount, AccountingOpeningBalance
    active = (money.books_id == books_id, money.archived.is_(False))
    # Balances count from the first year on; later years carry them over
    first = (
        select(year.id)
        .where(year.books_id == books_id)
        .order_by(year.starts_on)
        .limit(1)
        .scalar_subquery()
    )
    start = select(func.min(year.starts_on)).where(year.books_id == books_id).scalar_subquery()
    row = db.execute(
        select(
            exists().where(AccountingVatPeriod.books_id == books_id),
            exists().where(ledger.books_id == books_id),
            exists().where(*active),
            exists().where(year.books_id == books_id, year.starts_on <= day, year.ends_on >= day),
            exists().where(
                AccountingSettings.books_id == books_id,
                AccountingSettings.locked_until >= start,
            )
            | (
                exists().where(year.books_id == books_id)
                & exists().where(*active)
                & ~exists().where(
                    *active,
                    ~exists()
                    .where(balance.money_account_id == money.id, balance.fiscal_year_id == first)
                    .correlate(money),
                )
            ),
        )
    ).one()
    return Checklist(*row)
