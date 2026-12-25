# SPDX-License-Identifier: AGPL-3.0-or-later
"""Chart of accounts of the club and the usual accounts of proposals (#692, #693).

A chart is loaded from the shipped excerpt (``charts/``) and changed freely afterwards. What a line
already names keeps its number and its kind; it can be archived, never deleted. Nothing here
commits, the caller has checked the rights in the leading group.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import (
    AccountingBankRule,
    AccountingBudgetLine,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingProposalAccount,
    AccountingProposalLine,
    AccountingRecurringLine,
    LedgerKind,
    PlanningCashLine,
    ProposalTopic,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.charts import chart_accounts, chart_groups
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.ledger_groups import check_group, groups_for_chart, side_of
from tutti.modules.buchhaltung.setup import clean_name, lock_books, settings_of
from tutti.modules.buchhaltung.tax import keys_for

# Longest name of a ledger account, as the column holds it
NAME_LENGTH = 100


def _check_number(db: Session, account_id: uuid.UUID, number: str) -> None:
    """Checks the number of a ledger account.

    :param db: Database session.
    :param account_id: The account.
    :param number: The number.
    :raises AccountingError: When it is no number, has the wrong length or is taken.
    """
    length = settings_of(db, account_id).account_number_length
    if not re.fullmatch(r"[0-9]+", number) or len(number) != length:
        raise AccountingError(
            _("Die Kontonummer muss aus %(length)s Ziffern bestehen.") % {"length": length},
            field="number",
        )
    taken = db.scalar(
        select(AccountingLedgerAccount.id).where(
            AccountingLedgerAccount.account_id == account_id,
            AccountingLedgerAccount.number == number,
        )
    )
    if taken is not None:
        raise AccountingError(
            _("Das Konto %(number)s gibt es schon.") % {"number": number},
            409,
            "number",
            api_code="already_exists",
        )


def _check_tax_key(key: TaxKey | None, kind: LedgerKind) -> None:
    """Checks the usual tax key of a ledger account.

    :param key: The key, ``None`` for none.
    :param kind: Kind of the ledger account.
    :raises AccountingError: When it fits the kind in no VAT status.
    """
    if key is not None and not any(key in keys_for(kind, status) for status in VatStatus):
        raise AccountingError(
            _("Dieser Steuerschlüssel passt nicht zur Art des Kontos."), field="default_tax_key"
        )


def create_ledger_account(
    db: Session,
    account_id: uuid.UUID,
    *,
    number: str,
    name: str,
    kind: LedgerKind,
    sphere: Sphere | None = None,
    default_tax_key: TaxKey | None = None,
    ledger_group_id: uuid.UUID | None = None,
) -> AccountingLedgerAccount:
    """Adds a ledger account to the chart of the club.

    :param db: Database session.
    :param account_id: The account.
    :param number: Number with the length of the settings, unique.
    :param name: Name.
    :param kind: What it stands for.
    :param sphere: Usual sphere.
    :param default_tax_key: Usual tax key, as for a club that charges VAT.
    :param ledger_group_id: Group it is planned and reported with.
    :return: The new ledger account, flushed.
    :raises AccountingError: For a bad number, no name or a tax key or a group that does not fit
        the kind.
    """
    lock_books(db, account_id)
    number, name = number.strip(), clean_name(name, NAME_LENGTH)
    _check_number(db, account_id, number)
    _check_tax_key(default_tax_key, kind)
    check_group(db, account_id, ledger_group_id, kind)
    row = AccountingLedgerAccount(
        account_id=account_id,
        number=number,
        name=name,
        kind=kind,
        sphere=sphere,
        default_tax_key=default_tax_key,
        ledger_group_id=ledger_group_id,
    )
    db.add(row)
    db.flush()
    return row


def load_chart(db: Session, account_id: uuid.UUID, chart: str) -> int:
    """Copies the accounts of a shipped chart into the books; numbers that exist stay as they are.

    The groups of the chart come along as long as the club has none; then its accounts from the
    chart that are in no group yet get theirs. Later only new accounts are put into a group.

    :param db: Database session.
    :param account_id: The account.
    :param chart: Key of the chart.
    :return: How many accounts were added.
    :raises LookupError: For an unknown chart.
    :raises AccountingError: When the number length of the settings does not fit the chart.
    """
    lock_books(db, account_id)
    settings = settings_of(db, account_id)
    accounts = chart_accounts(chart)
    length = len(accounts[0].number)
    if settings.account_number_length != length:
        raise AccountingError(
            _("Dieser Kontenrahmen hat Kontonummern mit %(length)s Stellen.") % {"length": length},
            409,
        )
    present = {row.number: row for row in ledger_accounts(db, account_id)}
    missing = [account for account in accounts if account.number not in present]
    groups, new_groups = groups_for_chart(db, account_id, chart_groups(chart))

    def group_of(name: str | None, kind: LedgerKind) -> uuid.UUID | None:
        """Finds the group of an account of the chart.

        :param name: Name of the group in the chart.
        :param kind: Kind the account has in the books.
        :return: Its id, ``None`` when the club has no such group for this kind.
        """
        side = side_of(kind)
        return groups.get((side, name)) if side is not None and name is not None else None

    for account in accounts if new_groups else ():
        known = present.get(account.number)
        if known is not None and known.ledger_group_id is None:
            known.ledger_group_id = group_of(account.group, known.kind)
    db.add_all(
        AccountingLedgerAccount(
            account_id=account_id,
            number=account.number,
            name=account.name,
            kind=account.kind,
            sphere=account.sphere,
            default_tax_key=account.tax_key,
            ledger_group_id=group_of(account.group, account.kind),
            from_chart=True,
        )
        for account in missing
    )
    first, settings.chart = not settings.chart, chart
    db.flush()
    if not first:
        # Whoever completes the chart later may have left a proposal without an account on purpose
        return len(missing)
    chosen = proposal_accounts(db, account_id)
    ledgers = {row.number: row for row in ledger_accounts(db, account_id)}
    for topic, number in SKR42_TOPICS.items() if chart == "skr42" else ():
        ledger = ledgers.get(number)
        if chosen[topic] is None and ledger is not None and not ledger.archived:
            db.add(
                AccountingProposalAccount(
                    account_id=account_id, topic=topic, ledger_account_id=ledger.id
                )
            )
    db.flush()
    return len(missing)


def ledger_accounts(db: Session, account_id: uuid.UUID) -> list[AccountingLedgerAccount]:
    """Loads the ledger accounts of the club without their use, e.g. for a choice.

    :param db: Database session.
    :param account_id: The account.
    :return: Ledger accounts by number, archived ones included.
    """
    return list(
        db.scalars(
            select(AccountingLedgerAccount)
            .where(AccountingLedgerAccount.account_id == account_id)
            .order_by(AccountingLedgerAccount.number)
        )
    )


# ---- list, change, delete ------------------------------------------------------------------


@dataclass(frozen=True)
class LedgerRow:
    """A ledger account with its use.

    :param entries: How many lines of entries name it; then number and kind are fixed.
    :param in_use: Whether anything refers to it, so it can only be archived.
    """

    ledger: AccountingLedgerAccount
    entries: int
    in_use: bool


def list_ledgers(
    db: Session, account_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[LedgerRow]:
    """Lists the chart of accounts.

    :param db: Database session.
    :param account_id: The account.
    :param only: Id of the one account wanted.
    :return: Ledger accounts by number, archived ones included.
    """
    model = AccountingLedgerAccount
    entries = (
        select(func.count())
        .select_from(AccountingEntryLine)
        .where(AccountingEntryLine.ledger_account_id == model.id)
        .correlate(model)
        .scalar_subquery()
    )
    referred = or_(
        exists().where(AccountingProposalLine.ledger_account_id == model.id),
        exists().where(AccountingRecurringLine.ledger_account_id == model.id),
        exists().where(AccountingBankRule.ledger_account_id == model.id),
        exists().where(AccountingMoneyAccount.ledger_account_id == model.id),
        exists().where(AccountingExpenseClaim.ledger_account_id == model.id),
        exists().where(AccountingBudgetLine.ledger_account_id == model.id),
        exists().where(PlanningCashLine.ledger_account_id == model.id),
    )
    query = select(model, entries, referred).where(model.account_id == account_id)
    if only is not None:
        query = query.where(model.id == only)
    return [
        LedgerRow(ledger, count, bool(count or used))
        for ledger, count, used in db.execute(query.order_by(model.number))
    ]


def find_ledger(db: Session, account_id: uuid.UUID, ledger_id: uuid.UUID) -> LedgerRow:
    """Loads a ledger account of the club with its use.

    :param db: Database session.
    :param account_id: The account.
    :param ledger_id: Its id.
    :return: The ledger account.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rows = list_ledgers(db, account_id, ledger_id)
    if not rows:
        raise UnknownObjectError
    return rows[0]


def update_ledger(
    db: Session, account_id: uuid.UUID, ledger_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingLedgerAccount:
    """Changes a ledger account; entries keep the sphere and the tax they were made with.

    :param db: Database session.
    :param account_id: The account.
    :param ledger_id: Its id.
    :param changes: New values by column name; what is left out stays.
    :return: The changed account, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad value, another number or kind of an account with entries, or
        archiving the account of an active money account.
    """
    lock_books(db, account_id)
    row = find_ledger(db, account_id, ledger_id)
    ledger, values = row.ledger, dict(changes)
    if "name" in values:
        values["name"] = clean_name(values["name"], NAME_LENGTH)
    number = values.get("number", ledger.number).strip()
    if number != ledger.number:
        if row.entries:
            raise AccountingError(
                _("Auf dieses Konto ist schon gebucht. Seine Nummer bleibt."),
                409,
                "number",
                api_code="in_use",
            )
        _check_number(db, account_id, number)
    values["number"] = number
    kind = values.get("kind", ledger.kind)
    if kind != ledger.kind and row.in_use:
        raise AccountingError(
            _("Dieses Konto wird schon benutzt. Seine Art bleibt."), 409, "kind", api_code="in_use"
        )
    _check_tax_key(values.get("default_tax_key", ledger.default_tax_key), kind)
    if "ledger_group_id" in values:
        check_group(db, account_id, values["ledger_group_id"], kind)
    elif side_of(kind) != side_of(ledger.kind):
        values["ledger_group_id"] = None
    if values.get("archived") and _active_money_account(db, ledger.id):
        raise AccountingError(
            _("Dieses Konto gehört zu einem Geldkonto. Archiviere zuerst das Geldkonto."), 409
        )
    for name, value in values.items():
        setattr(ledger, name, value)
    if ledger.archived or kind == LedgerKind.MONEY:
        _forget_topics(db, ledger.id)
    db.flush()
    return ledger


def delete_ledger(db: Session, account_id: uuid.UUID, ledger_id: uuid.UUID) -> None:
    """Deletes a ledger account nothing refers to.

    :param db: Database session.
    :param account_id: The account.
    :param ledger_id: Its id.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is used.
    """
    lock_books(db, account_id)
    row = find_ledger(db, account_id, ledger_id)
    if row.in_use:
        raise AccountingError(
            _("Dieses Konto wird schon benutzt. Archiviere es, statt es zu löschen."),
            409,
            api_code="in_use",
        )
    _forget_topics(db, row.ledger.id)
    db.delete(row.ledger)
    db.flush()


def _active_money_account(db: Session, ledger_id: uuid.UUID) -> bool:
    """Tells whether a money account that is still in use has this ledger account.

    :param db: Database session.
    :param ledger_id: The ledger account.
    :return: Whether there is one.
    """
    return bool(
        db.scalar(
            select(
                exists().where(
                    AccountingMoneyAccount.ledger_account_id == ledger_id,
                    AccountingMoneyAccount.archived.is_(False),
                )
            )
        )
    )


# ---- usual accounts of proposals -----------------------------------------------------------

# What the accounts of the SKR 42 are used for; taken over when the chart is loaded
SKR42_TOPICS = {
    ProposalTopic.SCORE_PURCHASE: "68200",
    ProposalTopic.ITEM_PURCHASE: "68450",
    ProposalTopic.REPAIR: "64700",
    ProposalTopic.CASH_DESK: "42052",
    ProposalTopic.MEMBERSHIP_FEE: "40000",
    # No usual account for expenses of members: they buy anything
}


def _forget_topics(db: Session, ledger_id: uuid.UUID) -> None:
    """Removes a ledger account from the usual accounts of proposals.

    :param db: Database session.
    :param ledger_id: The ledger account.
    """
    for row in db.scalars(
        select(AccountingProposalAccount).where(
            AccountingProposalAccount.ledger_account_id == ledger_id
        )
    ):
        db.delete(row)
    db.flush()


def proposal_accounts(db: Session, account_id: uuid.UUID) -> dict[ProposalTopic, uuid.UUID | None]:
    """Reads the usual ledger account of each topic of proposals.

    :param db: Database session.
    :param account_id: The account.
    :return: Id of the ledger account by topic, ``None`` where none is chosen.
    """
    chosen = dict(
        db.execute(
            select(
                AccountingProposalAccount.topic, AccountingProposalAccount.ledger_account_id
            ).where(AccountingProposalAccount.account_id == account_id)
        ).all()
    )
    return {topic: chosen.get(topic) for topic in ProposalTopic}


def set_proposal_accounts(
    db: Session, account_id: uuid.UUID, chosen: Mapping[ProposalTopic, uuid.UUID | None]
) -> None:
    """Chooses the usual ledger accounts of proposals.

    :param db: Database session.
    :param account_id: The account.
    :param chosen: Id of the ledger account by topic, ``None`` removes it; what is left out stays.
    :raises AccountingError: For an account the club does not have, or one that is archived or
        belongs to money.
    """
    lock_books(db, account_id)
    for topic, ledger_id in chosen.items():
        row = db.get(AccountingProposalAccount, (account_id, topic))
        if ledger_id is None:
            if row is not None:
                db.delete(row)
            continue
        ledger = db.get(AccountingLedgerAccount, ledger_id)
        if (
            ledger is None
            or ledger.account_id != account_id
            or ledger.archived
            or ledger.kind == LedgerKind.MONEY
        ):
            raise AccountingError(_("Dieses Sachkonto gibt es nicht."), field=topic.value)
        if row is None:
            row = AccountingProposalAccount(account_id=account_id, topic=topic)
            db.add(row)
        row.ledger_account_id = ledger.id
    db.flush()
