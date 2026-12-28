# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the planned books of another program (#1377), all or nothing.

Accounts, cost centers, fiscal years and opening balances go through the usual services. The
entries are written in bulk: a club brings thousands of them, and the mapper events of
``events.py`` cost several statements per row. What the events and ``entries.book_entry`` do is
done here for all of them at once: number, change number of the offline sync, history and audit log.

Nothing here commits.
"""

import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import insert, update
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.history.actor import ACTOR_KEY
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountingCostCenter,
    AccountingEntry,
    AccountingEntryLine,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    EntryStatus,
    Group,
    LedgerKind,
    ObjectEvent,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.books_import.planning import (
    CENTER,
    LEDGER,
    MONEY,
    NEW,
    SKIP,
    BooksReport,
    PlannedEntry,
    usual_key,
)
from tutti.modules.buchhaltung.center_codes import free_code
from tutti.modules.buchhaltung.cost_centers import create_cost_center, list_cost_centers
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.ledgers import create_ledger_account
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.years import (
    create_fiscal_year,
    find_year,
    set_opening_balance,
)

# Rows of one statement
BATCH = 1000


@dataclass(frozen=True)
class BooksOutcome:
    """What was written."""

    entries: int
    years: int
    money_accounts: int
    ledger_accounts: int
    cost_centers: int


def apply_books(
    db: Session, settings: Settings, group: Group, report: BooksReport, user: User
) -> BooksOutcome:
    """Writes what a report has planned.

    :param db: Database session with the books locked since before ``analyze``.
    :param settings: Settings of the app, for the money accounts.
    :param group: The leading group, for the history.
    :param report: A report that is ``ready``.
    :param user: Who imports.
    :return: What was written.
    :raises AccountingError: When a service refuses something the report did not foresee.
    :raises ValueError: For a report that is not ready.
    """
    if not report.ready:
        raise ValueError("a report with open points cannot be written")
    account_id = group.account_id
    lock_books(db, account_id)
    money = _money_accounts(db, settings, account_id, report)
    ledgers = _ledger_accounts(db, account_id, report)
    centers = _cost_centers(db, account_id, report)
    years = _fiscal_years(db, account_id, report)
    for opening in report.openings:
        account = (
            db.get(AccountingMoneyAccount, opening.money_id)
            if opening.money_id is not None
            else money[opening.money]
        )
        set_opening_balance(db, years[opening.year], account, opening.amount)
    _write_entries(db, group, report, user, years, _Ids.of(money, ledgers, centers))
    if report.archive:
        for choice in report.choices:
            if choice.target == NEW and choice.kind != MONEY:
                found = ledgers if choice.kind == LEDGER else centers
                found[choice.source].archived = True
        db.flush()
    new = Counter(choice.kind for choice in report.choices if choice.target == NEW)
    outcome = BooksOutcome(
        entries=len(report.entries),
        years=sum(span.year_id is None for span in report.spans),
        money_accounts=new[MONEY],
        ledger_accounts=new[LEDGER],
        cost_centers=new[CENTER],
    )
    audit.log(
        db,
        account_id,
        "books_imported",
        audit.BOOKS_KIND,
        None,
        report.options.program,
        {
            "entries": outcome.entries,
            "years": [row.label for row in report.years],
            "differences": len(report.differences),
        },
    )
    return outcome


# ---- accounts and years ------------------------------------------------------------------------


def _money_accounts(
    db: Session, settings: Settings, account_id: uuid.UUID, report: BooksReport
) -> dict[str, AccountingMoneyAccount]:
    """Finds or creates the money accounts, a new one with its ledger account.

    :param db: Database session with the books locked.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param report: The report.
    :return: Money account by its number in the file.
    """
    found = {}
    for choice in report.of_kind(MONEY):
        if choice.target != NEW:
            found[choice.source] = db.get(AccountingMoneyAccount, uuid.UUID(choice.target))
            continue
        ledger = create_ledger_account(
            db, account_id, number=choice.number, name=choice.label, kind=LedgerKind.MONEY
        )
        found[choice.source] = create_money_account(
            db,
            settings,
            account_id,
            name=choice.label,
            kind=report.reading.money[choice.source].kind,
            ledger_account_id=ledger.id,
        )
    return found


def _ledger_accounts(
    db: Session, account_id: uuid.UUID, report: BooksReport
) -> dict[str, AccountingLedgerAccount]:
    """Finds or creates the ledger accounts.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param report: The report.
    :return: Ledger account by its number in the file.
    """
    found = {}
    for choice in report.of_kind(LEDGER):
        if choice.target != NEW:
            found[choice.source] = db.get(AccountingLedgerAccount, uuid.UUID(choice.target))
            continue
        source = report.reading.ledgers[choice.source]
        found[choice.source] = create_ledger_account(
            db,
            account_id,
            number=choice.number,
            name=source.name,
            kind=source.kind,
            sphere=source.sphere,
            default_tax_key=usual_key(source.kind, source.sphere),
        )
    return found


def _cost_centers(
    db: Session, account_id: uuid.UUID, report: BooksReport
) -> dict[str, AccountingCostCenter]:
    """Finds or creates the cost centers.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param report: The report.
    :return: Cost center by its key in the file, without those the user leaves out.
    """
    codes = {row.center.code for row in list_cost_centers(db, account_id)}
    found = {}
    for choice in report.of_kind(CENTER):
        if choice.target == SKIP:
            continue
        if choice.target != NEW:
            found[choice.source] = db.get(AccountingCostCenter, uuid.UUID(choice.target))
            continue
        code = free_code(codes, choice.label)
        codes.add(code)
        found[choice.source] = create_cost_center(db, account_id, name=choice.label, code=code)
    return found


def _fiscal_years(
    db: Session, account_id: uuid.UUID, report: BooksReport
) -> list[AccountingFiscalYear]:
    """Finds or creates the fiscal years, always next to one that exists.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param report: The report.
    :return: The years in the order of the report.
    """
    spans = report.spans
    found = {
        index: find_year(db, account_id, span.year_id)
        for index, span in enumerate(spans)
        if span.year_id is not None
    }
    # Backwards from the first one there is, then on from the last one
    first = min(found, default=0)
    for index in [*range(first - 1, -1, -1), *range(first, len(spans))]:
        if index not in found:
            found[index] = create_fiscal_year(db, account_id, spans[index].starts_on.year)
    return [found[index] for index in range(len(spans))]


# ---- entries -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Ids:
    """Ids by the keys of the file."""

    money: Mapping[str, uuid.UUID]
    ledgers: Mapping[str, uuid.UUID]
    centers: Mapping[str, uuid.UUID]

    @classmethod
    def of(cls, *found: Mapping[str, object]) -> "_Ids":
        """Takes the ids of the objects.

        :param found: Money accounts, ledger accounts and cost centers by key.
        :return: Their ids.
        """
        return cls(*({key: row.id for key, row in rows.items()} for rows in found))


def _reason(program: str, document: str) -> str:
    """Says why an imported entry has no receipt in Tutti.

    :param program: Name of the other program, may be empty.
    :param document: Number of the document there, may be empty.
    :return: The reason.
    """
    program = program or _("einem anderen Programm")
    if document:
        return _("Übernommen aus {program}, Beleg {number}").format(
            program=program, number=document
        )
    return _("Übernommen aus {program}").format(program=program)


def _write_entries(
    db: Session,
    group: Group,
    report: BooksReport,
    user: User,
    years: list[AccountingFiscalYear],
    ids: _Ids,
) -> None:
    """Writes the entries as booked, with their lines, history and rows of the audit log.

    :param db: Database session with the books locked.
    :param group: The leading group.
    :param report: The report.
    :param user: Who imports.
    :param years: The fiscal years in the order of the report.
    :param ids: Ids by the keys of the file.
    """
    account_id, count = group.account_id, len(report.entries)
    actor_id, actor_name = db.info.get(ACTOR_KEY, (None, None))
    last_seq = db.execute(
        update(Account)
        .where(Account.id == account_id)
        .values(accounting_change_seq=Account.accounting_change_seq + count)
        .returning(Account.accounting_change_seq)
    ).scalar_one()
    now = utc_now()
    entries, lines, events, log = [], [], [], []
    for seq, planned in enumerate(report.entries, start=last_seq - count + 1):
        year = years[planned.year]
        year.last_number += 1
        entry_id, number = uuid.uuid4(), f"{year.name}-{year.last_number:04d}"
        entries.append(
            {
                "id": entry_id,
                "account_id": account_id,
                "fiscal_year_id": year.id,
                "number": year.last_number,
                "status": EntryStatus.BOOKED,
                "booked_on": planned.day,
                "document_number": planned.document,
                "counterparty": planned.counterparty,
                "text": planned.text,
                "no_document_reason": _reason(report.options.program, planned.document),
                "money_account_id": ids.money[planned.money],
                "direction": planned.direction,
                "transfer_money_account_id": (
                    ids.money[planned.transfer] if planned.transfer else None
                ),
                "amount": planned.amount,
                "booked_at": now,
                "booked_by_id": user.id,
                "created_by_id": user.id,
                "version": 1,
                "change_seq": seq,
            }
        )
        lines += _lines(planned, account_id, entry_id, ids)
        events.append(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "kind": ENTRY_KIND,
                "object_id": entry_id,
                "event": "taken_over",
                "occurred_at": now,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "data": {"number": number},
            }
        )
        log.append(audit.LogRow("booked", ENTRY_KIND, entry_id, number, {"number": number}))
    # The numbers of the years before the entries that use them
    db.flush()
    for table, rows in (
        (AccountingEntry, entries),
        (AccountingEntryLine, lines),
        (ObjectEvent, events),
    ):
        for start in range(0, len(rows), BATCH):
            db.execute(insert(table), rows[start : start + BATCH])
    audit.log_rows(db, account_id, log)


def _lines(
    planned: PlannedEntry, account_id: uuid.UUID, entry_id: uuid.UUID, ids: _Ids
) -> list[dict[str, object]]:
    """Builds the rows of the lines of an entry.

    :param planned: The entry.
    :param account_id: The account.
    :param entry_id: Id of the entry.
    :param ids: Ids by the keys of the file.
    :return: Values by column.
    """
    return [
        {
            "id": uuid.uuid4(),
            "account_id": account_id,
            "entry_id": entry_id,
            "position": position,
            "ledger_account_id": ids.ledgers[line.ledger],
            "cost_center_id": ids.centers[line.center] if line.center else None,
            "sphere": line.sphere,
            "tax_key": line.tax_key,
            "tax_rate": line.tax_rate,
            "amount": line.amount,
            "net_amount": line.net_amount,
            "tax_amount": line.tax_amount,
            "text": line.text,
        }
        for position, line in enumerate(planned.lines, start=1)
    ]
