# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bank accounts, cash boxes and other places the money of the club is in (#692, #693).

Every money account has a ledger account of its own, so that the balance of one is the balance of
the other. The IBAN is stored encrypted, everybody else sees its last digits. Nothing here commits.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from tutti import data_crypto
from tutti.access import refuse_assistant_call
from tutti.config import Settings
from tutti.i18n import N_, _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    AccountingBankImport,
    AccountingEntry,
    AccountingExpensePayment,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingRecurringEntry,
    FiscalYearStatus,
    LedgerKind,
    MoneyAccountKind,
    PlanningCashRegister,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import clean_name, lock_books, locked_until

# Longest name of a money account, as the column holds it
NAME_LENGTH = 100
# Why a money account with entries stays, also for the dry run of the MCP tool
BOOKED = N_("Auf diesem Geldkonto ist schon gebucht. Archiviere es, statt es zu löschen.")


def _money_ledger(
    db: Session, account_id: uuid.UUID, ledger_id: uuid.UUID
) -> AccountingLedgerAccount:
    """Loads the ledger account a money account is to get.

    :param db: Database session.
    :param account_id: The account.
    :param ledger_id: Id of the ledger account.
    :return: The ledger account.
    :raises AccountingError: When the club has none of kind ``money`` with this id, or another money
        account has it.
    """
    ledger = db.get(AccountingLedgerAccount, ledger_id)
    if (
        ledger is None
        or ledger.account_id != account_id
        or ledger.kind != LedgerKind.MONEY
        or ledger.archived
    ):
        raise AccountingError(
            _("Bitte wähle ein Finanzkonto aus dem Kontenplan."), field="ledger_account_id"
        )
    if db.scalar(select(exists().where(AccountingMoneyAccount.ledger_account_id == ledger.id))):
        raise AccountingError(
            _("Das Konto %(number)s gehört schon zu einem Geldkonto.") % {"number": ledger.number},
            409,
            "ledger_account_id",
            api_code="already_exists",
        )
    return ledger


def _clean_iban(iban: str, kind: MoneyAccountKind) -> str:
    """Checks the IBAN of a money account.

    :param iban: IBAN as entered, empty for none.
    :param kind: Kind of the money account.
    :return: The IBAN without spaces.
    :raises AccountingError: When it is wrong or the account is none of a bank.
    """
    iban = normalize_iban(iban)
    if iban and kind != MoneyAccountKind.BANK:
        raise AccountingError(_("Eine IBAN gehört nur zu einem Bankkonto."), field="iban")
    if iban and not valid_iban(iban):
        raise AccountingError(_("Die IBAN ist ungültig. Bitte prüfe sie."), field="iban")
    return iban


def create_money_account(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    *,
    name: str,
    kind: MoneyAccountKind,
    ledger_account_id: uuid.UUID,
    iban: str = "",
) -> AccountingMoneyAccount:
    """Adds a bank account, a cash box or another place for money.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param account_id: The account.
    :param name: Name.
    :param kind: Kind.
    :param ledger_account_id: Its account in the chart, of kind ``money`` and not taken yet.
    :param iban: IBAN of a bank account, stored encrypted.
    :return: The new money account, flushed.
    :raises AccountingError: For no name, a wrong ledger account or a wrong IBAN.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    """
    lock_books(db, account_id)
    name = clean_name(name, NAME_LENGTH)
    ledger_account = _money_ledger(db, account_id, ledger_account_id)
    iban = _clean_iban(iban, kind)
    row = AccountingMoneyAccount(
        account_id=account_id,
        name=name,
        kind=kind,
        ledger_account=ledger_account,
        iban_token=data_crypto.encrypt(settings, iban) if iban else "",
        iban_hint=iban_hint(iban) if iban else "",
    )
    db.add(row)
    db.flush()
    return row


# ---- list, change, delete ------------------------------------------------------------------


@dataclass(frozen=True)
class MoneyRow:
    """A money account with its use.

    :param entries: How many entries move money on it; then it can only be archived.
    """

    money: AccountingMoneyAccount
    entries: int


def list_money_accounts(
    db: Session, account_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[MoneyRow]:
    """Lists the money accounts of the club.

    :param db: Database session.
    :param account_id: The account.
    :param only: Id of the one account wanted.
    :return: Money accounts by name, archived ones last.
    """
    model = AccountingMoneyAccount
    entries = (
        select(func.count())
        .select_from(AccountingEntry)
        .where(
            or_(
                AccountingEntry.money_account_id == model.id,
                AccountingEntry.transfer_money_account_id == model.id,
            )
        )
        .correlate(model)
        .scalar_subquery()
    )
    query = (
        select(model, entries)
        .where(model.account_id == account_id)
        .options(joinedload(model.ledger_account))
    )
    if only is not None:
        query = query.where(model.id == only)
    return [
        MoneyRow(money, count)
        for money, count in db.execute(query.order_by(model.archived, model.name, model.id))
    ]


def find_money_account(db: Session, account_id: uuid.UUID, money_account_id: uuid.UUID) -> MoneyRow:
    """Loads a money account of the club with its use.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: Its id.
    :return: The money account.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rows = list_money_accounts(db, account_id, money_account_id)
    if not rows:
        raise UnknownObjectError
    return rows[0]


def free_ledgers(db: Session, account_id: uuid.UUID) -> list[AccountingLedgerAccount]:
    """Lists the ledger accounts for money that no money account has yet.

    :param db: Database session.
    :param account_id: The account.
    :return: Ledger accounts by number, without archived ones.
    """
    return list(
        db.scalars(
            select(AccountingLedgerAccount)
            .where(
                AccountingLedgerAccount.account_id == account_id,
                AccountingLedgerAccount.kind == LedgerKind.MONEY,
                AccountingLedgerAccount.archived.is_(False),
                ~exists().where(
                    AccountingMoneyAccount.ledger_account_id == AccountingLedgerAccount.id
                ),
            )
            .order_by(AccountingLedgerAccount.number)
        )
    )


def update_money_account(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    money_account_id: uuid.UUID,
    changes: Mapping[str, Any],
    *,
    assistant: bool = False,
) -> AccountingMoneyAccount:
    """Changes a money account.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param account_id: The account.
    :param money_account_id: Its id.
    :param changes: New values: ``name``, ``kind``, ``ledger_account_id``, ``archived``, ``iban``
        (an empty one keeps the stored one) and ``clear_iban``; what is left out stays.
    :param assistant: Whether an AI assistant asks (``ctx.assistant``).
    :return: The changed account, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad value or another ledger account once there are entries.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    :raises HTTPException: 403 for an assistant when another kind would remove the IBAN (#1124).
    """
    lock_books(db, account_id)
    found = find_money_account(db, account_id, money_account_id)
    row = found.money
    if row.iban_token and changes.get("kind", row.kind) != MoneyAccountKind.BANK:
        refuse_assistant_call(assistant, _("Das Ändern der Art eines Geldkontos mit IBAN"))
    if "name" in changes:
        row.name = clean_name(changes["name"], NAME_LENGTH)
    ledger_id = changes.get("ledger_account_id", row.ledger_account_id)
    if ledger_id != row.ledger_account_id:
        if found.entries:
            raise AccountingError(
                _("Auf diesem Geldkonto ist schon gebucht. Sein Finanzkonto bleibt."),
                409,
                "ledger_account_id",
                api_code="in_use",
            )
        row.ledger_account = _money_ledger(db, account_id, ledger_id)
    kind = changes.get("kind", row.kind)
    iban = _clean_iban(changes.get("iban") or "", kind)
    if iban:
        row.iban_token, row.iban_hint = data_crypto.encrypt(settings, iban), iban_hint(iban)
    elif changes.get("clear_iban") or kind != MoneyAccountKind.BANK:
        row.iban_token, row.iban_hint = "", ""
    row.kind = kind
    if "archived" in changes:
        if row.archived and not changes["archived"] and row.ledger_account.archived:
            row.ledger_account.archived = False
        row.archived = changes["archived"]
    db.flush()
    return row


def delete_money_account(
    db: Session, account_id: uuid.UUID, money_account_id: uuid.UUID, *, assistant: bool = False
) -> None:
    """Deletes a money account without entries, with its opening balances.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: Its id.
    :param assistant: Whether an AI assistant asks (``ctx.assistant``).
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When there are entries or imported statements, a recurring entry or a
        cash register of an event uses it or an opening balance of it is locked.
    :raises HTTPException: 403 for an assistant when it has an IBAN: a person takes bank data away
        (#1078, #1124).
    """
    lock_books(db, account_id)
    found = find_money_account(db, account_id, money_account_id)
    if found.entries:
        raise AccountingError(_(BOOKED), 409, api_code="in_use")
    if db.scalar(select(exists().where(AccountingBankImport.money_account_id == found.money.id))):
        raise AccountingError(
            _(
                "Zu diesem Geldkonto sind Kontoauszüge eingelesen. "
                "Archiviere es, statt es zu löschen."
            ),
            409,
            api_code="in_use",
        )
    recurring = AccountingRecurringEntry
    template = db.scalar(
        select(recurring.name)
        .where(
            or_(
                recurring.money_account_id == found.money.id,
                recurring.transfer_money_account_id == found.money.id,
            )
        )
        .limit(1)
    )
    if template is not None:
        raise AccountingError(
            _("Die wiederkehrende Buchung „%(name)s“ nutzt dieses Geldkonto noch.")
            % {"name": template},
            409,
            api_code="in_use",
        )
    payment = AccountingExpensePayment
    if db.scalar(select(exists().where(payment.money_account_id == found.money.id))):
        raise AccountingError(
            _("Von diesem Geldkonto sind Auslagen überwiesen. Archiviere es, statt es zu löschen."),
            409,
            api_code="in_use",
        )
    if db.scalar(select(exists().where(PlanningCashRegister.money_account_id == found.money.id))):
        raise AccountingError(
            _(
                "Die Kasse einer Veranstaltung nutzt dieses Geldkonto. "
                "Archiviere es, statt es zu löschen."
            ),
            409,
            api_code="in_use",
        )
    balances = db.execute(
        select(AccountingOpeningBalance, AccountingFiscalYear)
        .join(
            AccountingFiscalYear, AccountingFiscalYear.id == AccountingOpeningBalance.fiscal_year_id
        )
        .where(AccountingOpeningBalance.money_account_id == found.money.id)
    ).all()
    last = locked_until(db, account_id)
    if any(
        year.status != FiscalYearStatus.OPEN or (last is not None and year.starts_on <= last)
        for _balance, year in balances
    ):
        raise AccountingError(
            _(
                "Dieses Geldkonto hat einen festgeschriebenen Anfangsbestand. "
                "Archiviere es, statt es zu löschen."
            ),
            409,
            api_code="in_use",
        )
    # Last, so nobody is sent to Tutti for an account that a person cannot delete there either
    if found.money.iban_token:
        refuse_assistant_call(assistant, _("Das Löschen eines Geldkontos mit IBAN"))
    for balance, _year in balances:
        db.delete(balance)
    db.flush()
    db.delete(found.money)
    db.flush()
