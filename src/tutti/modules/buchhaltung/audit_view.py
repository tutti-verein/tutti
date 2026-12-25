# SPDX-License-Identifier: AGPL-3.0-or-later
"""What an audit (#704) shows of the books: the checks of the period and the list of its entries.

``check_period`` collects what auditors look for first: missing numbers, entries without a receipt,
reversals, changes after booking, what is not finished, the money accounts beside the newest
statement of the bank, the counts of the event cash registers and whether the locked books are
still what was locked. ``list_rows`` lists the entries of the period with the marks of the audit.

Nothing here writes, and nothing here checks rights.
"""

import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import ColumnElement, and_, exists, func, not_, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingFiscalYear,
    AccountingMoneyAccount,
    AccountingProposal,
    AuditMarkState,
    EntryStatus,
    ProposalStatus,
)
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.audits import DECIDED, in_period
from tutti.modules.buchhaltung.bank_matching import MoneyCheck, importable, money_checks
from tutti.modules.buchhaltung.documents import DocumentRow, with_entries
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.journal import EntryFilter, Sums, has_document, list_entries, loaded
from tutti.modules.buchhaltung.locking import LockState, lock_state
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import movements, start_balances

PAGE_SIZE = 50


class AuditShow(StrEnum):
    """Which entries of the period a list shows."""

    ALL = "all"
    SAMPLE = "sample"
    TO_CHECK = "to_check"
    QUESTIONS = "questions"
    FINDINGS = "findings"
    WITHOUT_DOCUMENT = "without_document"
    REVERSALS = "reversals"
    CHANGED = "changed"


# ---- checks of the period ------------------------------------------------------------------


@dataclass(frozen=True)
class MoneyRow:
    """A money account at the end of the period.

    :param money: The money account.
    :param balance: What the books say it holds on the last day.
    :param check: The newest statement of the bank up to that day beside the books, ``None`` for a
        cash box.
    :param unproven: Whether it is an account of a bank without a statement that names a balance.
    """

    money: AccountingMoneyAccount
    balance: Decimal
    check: MoneyCheck | None
    unproven: bool


@dataclass(frozen=True)
class PeriodCheck:
    """What stands out in the period of an audit.

    :param entries: Booked entries.
    :param sums: What they add up to, transfers not counted.
    :param first_number: Smallest number of the fiscal year, ``None`` without any.
    :param last_number: Largest number that was given out in the fiscal year.
    :param missing: Numbers of the fiscal year without an entry.
    :param without_document: Entries without a receipt.
    :param reversals: Entries that take another one back.
    :param changed: Entries that were changed after they were booked.
    :param drafts: Drafts with a day in the period.
    :param proposals: Purchases of other modules in the period nobody decided on.
    :param moved: Numbers of drawn or noted entries that were moved out of the period since.
    :param money: The money accounts.
    :param counts: Counts of event cash registers, with their entries.
    :param lock: State of the locking and the last check of the locked books.
    :param locked: Whether the whole period is locked.
    """

    entries: int
    sums: Sums
    first_number: int | None
    last_number: int
    missing: Sequence[int]
    without_document: int
    reversals: int
    changed: int
    drafts: int
    proposals: int
    moved: Sequence[int]
    money: Sequence[MoneyRow]
    counts: Sequence[DocumentRow]
    lock: LockState
    locked: bool


def missing_numbers(db: Session, year: AccountingFiscalYear) -> list[int]:
    """Finds the numbers of a fiscal year without an entry.

    :param db: Database session.
    :param year: The year; numbers are given out without gaps, so each one is a booked entry.
    :return: The missing ones in order, also those cut off at the end.
    """
    entry = AccountingEntry
    there = set(
        db.scalars(
            select(entry.number).where(entry.fiscal_year_id == year.id, entry.number.is_not(None))
        )
    )
    last = max(max(there, default=0), year.last_number)
    return [number for number in range(1, last + 1) if number not in there]


def was_changed() -> ColumnElement[bool]:
    """Builds the condition that an entry was changed after it was booked.

    :return: ``EXISTS`` clause on ``AccountingEntry`` that asks the audit log.
    """
    row, entry = AccountingAuditLog, AccountingEntry
    return (
        exists()
        .where(
            row.account_id == entry.account_id,
            row.object_id == entry.id,
            row.object_kind == ENTRY_KIND,
            row.action == "updated",
        )
        .correlate(entry)
    )


def _money_rows(db: Session, row: AccountingAudit) -> list[MoneyRow]:
    """Reads the money accounts at the end of the period.

    :param db: Database session.
    :param row: The audit.
    :return: Money accounts in use or with a balance, by name.
    """
    money, year = AccountingMoneyAccount, row.fiscal_year
    starts = start_balances(db, year)
    moved = movements(db, year, row.ends_on)
    checks = {check.money.id: check for check in money_checks(db, row.account_id, row.ends_on)}
    found = []
    for each in db.scalars(
        select(money).where(money.account_id == row.account_id).order_by(money.name, money.id)
    ):
        balance = starts.get(each.id, (ZERO, False))[0] + moved.get(each.id, ZERO)
        if balance or each.id in moved or not each.archived:
            check = checks.get(each.id)
            unproven = importable(each) and (check is None or check.balance_on is None)
            found.append(MoneyRow(each, balance, check, unproven))
    return found


def _cash_counts(db: Session, row: AccountingAudit) -> list[DocumentRow]:
    """Finds the counts of event cash registers that belong to the period (#698).

    :param db: Database session.
    :param row: The audit.
    :return: The sheets with their entries, the oldest first; one without an entry waits in the
        proposals.
    """
    document, link, entry = AccountingDocument, AccountingEntryDocument, AccountingEntry
    mine = exists().where(
        link.document_id == document.id, link.entry_id == entry.id, *in_period(row)
    )
    documents = db.scalars(
        select(document)
        .where(
            document.account_id == row.account_id,
            document.kind == AccountingDocumentKind.CASH_COUNT,
            or_(mine, document.document_date.between(row.starts_on, row.ends_on)),
        )
        .order_by(document.document_date.nulls_last(), document.created_at, document.id)
    ).all()
    return with_entries(db, documents)


def _moved_numbers(db: Session, row: AccountingAudit) -> list[int]:
    """Finds the drawn or noted entries the treasurer has moved to a day outside the period.

    :param db: Database session.
    :param row: The audit.
    :return: Their numbers in order.
    """
    mark, entry = AccountingAuditMark, AccountingEntry
    return [
        number or 0
        for number in db.scalars(
            select(entry.number)
            .join(mark, mark.entry_id == entry.id)
            .where(mark.audit_id == row.id, not_(and_(*in_period(row))))
            .order_by(entry.number)
        )
    ]


def check_period(db: Session, row: AccountingAudit) -> PeriodCheck:
    """Collects what auditors look for in a period.

    :param db: Database session.
    :param row: The audit.
    :return: The figures, as the books are now.
    """
    entry, proposal, year = AccountingEntry, AccountingProposal, row.fiscal_year
    period = in_period(row)
    counts = db.execute(
        select(
            func.count(),
            func.count().filter(~has_document()),
            func.count().filter(entry.reversal_of_id.is_not(None)),
            func.count().filter(was_changed()),
        )
        .select_from(entry)
        .where(*period)
    ).one()
    drafts = db.scalar(
        select(func.count()).where(
            entry.account_id == row.account_id,
            entry.status == EntryStatus.DRAFT,
            entry.booked_on.between(row.starts_on, row.ends_on),
        )
    )
    proposals = db.scalar(
        select(func.count()).where(
            proposal.account_id == row.account_id,
            proposal.status == ProposalStatus.OPEN,
            proposal.occurred_on.between(row.starts_on, row.ends_on),
        )
    )
    first, last = db.execute(
        select(func.min(entry.number), func.max(entry.number)).where(
            entry.fiscal_year_id == year.id
        )
    ).one()
    sums = list_entries(
        db,
        row.account_id,
        EntryFilter(starts_on=row.starts_on, ends_on=row.ends_on, status=EntryStatus.BOOKED),
        page_size=1,
    ).sums
    lock = lock_state(db, row.account_id)
    return PeriodCheck(
        entries=counts[0],
        sums=sums,
        first_number=first,
        last_number=max(last or 0, year.last_number),
        missing=missing_numbers(db, year),
        without_document=counts[1],
        reversals=counts[2],
        changed=counts[3],
        drafts=drafts or 0,
        proposals=proposals or 0,
        moved=_moved_numbers(db, row),
        money=_money_rows(db, row),
        counts=_cash_counts(db, row),
        lock=lock,
        locked=lock.locked_until is not None and lock.locked_until >= row.ends_on,
    )


# ---- marks ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class MarkFigures:
    """How far an audit is.

    :param marks: Number of marks by state.
    :param sampled: Drawn entries.
    :param to_check: Drawn entries nobody has looked at, or that were changed since.
    :param checked: Entries an auditor has looked at and that are still the same.
    :param checked_amount: What those move, without signs; ``None`` once the audit is closed, the
        entries may have been changed since and the report has the amount.
    :param stale: Ids of the entries that were changed after an auditor looked at them, empty once
        the audit is closed.
    :param notes: Number of notes of all marks.
    """

    marks: Mapping[AuditMarkState, int]
    sampled: int
    to_check: int
    checked: int
    checked_amount: Decimal | None
    stale: frozenset[uuid.UUID]
    notes: int


def _loaded_marks(db: Session, conditions: Sequence[ColumnElement[bool]]) -> list:
    """Reads marks with what the checksum of their entries needs.

    :param db: Database session.
    :param conditions: Conditions on the marks.
    :return: The marks in the order of the numbers.
    """
    mark, entry = AccountingAuditMark, AccountingEntry
    return list(
        db.scalars(
            select(mark)
            .join(entry, entry.id == mark.entry_id)
            .where(*conditions)
            .options(
                joinedload(mark.entry).options(
                    joinedload(entry.fiscal_year),
                    selectinload(entry.lines),
                    selectinload(entry.documents),
                )
            )
            .order_by(entry.number)
            .execution_options(populate_existing=True)
        )
    )


def is_stale(mark: AccountingAuditMark) -> bool:
    """Tells whether an entry was changed after an auditor looked at it.

    :param mark: The mark, its entry loaded with lines and receipts.
    :return: Whether the checksum differs.
    """
    return bool(mark.entry_digest) and mark.entry_digest != audit.entry_digest(mark.entry)


def mark_figures(db: Session, row: AccountingAudit) -> MarkFigures:
    """Counts the marks of an audit.

    :param db: Database session.
    :param row: The audit.
    :return: The figures.
    """
    marks = _loaded_marks(db, [AccountingAuditMark.audit_id == row.id])
    is_open = row.closed_at is None
    stale = frozenset(mark.entry_id for mark in marks if is_open and is_stale(mark))
    done = [mark for mark in marks if mark.state in DECIDED and mark.entry_id not in stale]
    return MarkFigures(
        marks=Counter(mark.state for mark in marks),
        sampled=sum(1 for mark in marks if mark.sampled),
        to_check=sum(1 for mark in marks if _to_check(mark, stale)),
        checked=len(done),
        checked_amount=sum((abs(mark.entry.amount) for mark in done), ZERO) if is_open else None,
        stale=stale,
        notes=sum(len(mark.notes) for mark in marks),
    )


def _to_check(mark: AccountingAuditMark, stale: frozenset[uuid.UUID]) -> bool:
    """Tells whether an auditor still has to look at an entry.

    :param mark: The mark.
    :param stale: Entries changed since somebody looked.
    :return: Whether nobody has looked, or something changed after it was checked.
    """
    return mark.state == AuditMarkState.OPEN or (
        mark.state == AuditMarkState.CHECKED and mark.entry_id in stale
    )


def talked_about(db: Session, row: AccountingAudit) -> list[AccountingAuditMark]:
    """Lists the entries the report has to name.

    :param db: Database session.
    :param row: The audit.
    :return: Marks with a question or an objection, whatever became of it, by number.
    """
    asked = {AuditMarkState.QUESTION.value, AuditMarkState.FINDING.value}
    return [
        mark
        for mark in _loaded_marks(db, [AccountingAuditMark.audit_id == row.id])
        if any(note["kind"] in asked for note in mark.notes)
    ]


def next_to_check(
    db: Session, row: AccountingAudit, after: AccountingEntry
) -> AccountingEntry | None:
    """Finds the entry an auditor looks at next.

    :param db: Database session.
    :param row: The audit.
    :param after: The entry they are done with.
    :return: The next drawn entry nobody has looked at, starting over at the end; ``None`` when all
        are done.
    """
    marks = _loaded_marks(
        db,
        [
            AccountingAuditMark.audit_id == row.id,
            AccountingAuditMark.state == AuditMarkState.OPEN,
            AccountingAuditMark.entry_id != after.id,
        ],
    )
    entries = [mark.entry for mark in marks]
    later = (each for each in entries if (each.number or 0) > (after.number or 0))
    return next(later, entries[0] if entries else None)


# ---- entries -------------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditRow:
    """An entry of the period with what the auditors noted.

    :param entry: The entry, loaded as for the journal.
    :param mark: The mark, ``None`` without one.
    :param stale: Whether the entry was changed after an auditor looked at it.
    :param missing_before: Missing numbers right before this one.
    """

    entry: AccountingEntry
    mark: AccountingAuditMark | None
    stale: bool
    missing_before: Sequence[int]


@dataclass(frozen=True)
class AuditPage:
    """One page of the entries of an audit.

    :param rows: The rows, by number.
    :param total: Number of matching entries.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[AuditRow]
    total: int
    page: int
    pages: int


def _shown(
    row: AccountingAudit, show: AuditShow, stale: frozenset[uuid.UUID]
) -> list[ColumnElement[bool]]:
    """Builds the conditions of a filter.

    :param row: The audit.
    :param show: The filter.
    :param stale: Entries changed since an auditor looked at them.
    :return: Conditions on ``AccountingEntry`` joined with its mark.
    """
    entry, mark, state = AccountingEntry, AccountingAuditMark, AccountingAuditMark.state
    return {
        AuditShow.ALL: [],
        AuditShow.SAMPLE: [mark.sampled],
        AuditShow.TO_CHECK: [
            or_(
                state == AuditMarkState.OPEN,
                and_(state == AuditMarkState.CHECKED, entry.id.in_(stale)),
            )
        ],
        AuditShow.QUESTIONS: [state.in_((AuditMarkState.QUESTION, AuditMarkState.ANSWERED))],
        AuditShow.FINDINGS: [state == AuditMarkState.FINDING],
        AuditShow.WITHOUT_DOCUMENT: [~has_document()],
        AuditShow.REVERSALS: [entry.reversal_of_id.is_not(None)],
        AuditShow.CHANGED: [was_changed()],
    }[show]


def _runs(missing: Sequence[int]) -> dict[int, list[int]]:
    """Groups missing numbers by the number that follows them.

    :param missing: The missing numbers in order.
    :return: Numbers without a gap between them, by the first number after them.
    """
    runs: dict[int, list[int]] = {}
    for number in missing:
        runs[number + 1] = [*runs.pop(number, []), number]
    return runs


def list_rows(
    db: Session,
    row: AccountingAudit,
    show: AuditShow = AuditShow.ALL,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> AuditPage:
    """Lists the entries of the period by number, with noted ones that were moved out of it.

    :param db: Database session.
    :param row: The audit.
    :param show: Which ones.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Entries per page.
    :return: The page.
    """
    entry, mark = AccountingEntry, AccountingAuditMark
    stale = mark_figures(db, row).stale
    joined = and_(mark.entry_id == entry.id, mark.audit_id == row.id)
    conditions = [or_(mark.id.is_not(None), and_(*in_period(row))), *_shown(row, show, stale)]
    total = (
        db.scalar(
            select(func.count()).select_from(entry).outerjoin(mark, joined).where(*conditions)
        )
        or 0
    )
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    found = db.execute(
        select(entry, mark)
        .outerjoin(mark, joined)
        .where(*conditions)
        .options(*loaded())
        .order_by(entry.number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    runs = _runs(missing_numbers(db, row.fiscal_year))
    rows = [
        AuditRow(each, note, each.id in stale, runs.get(each.number or 0, ()))
        for each, note in found
    ]
    return AuditPage(rows, total, page, pages)


def marks_of(db: Session, entry: AccountingEntry) -> list[AccountingAuditMark]:
    """Lists what auditors noted about an entry, for its page.

    :param db: Database session.
    :param entry: The entry.
    :return: Marks with their audits, the newest audit first.
    """
    mark = AccountingAuditMark
    return list(
        db.scalars(
            select(mark)
            .join(AccountingAudit, AccountingAudit.id == mark.audit_id)
            .where(mark.entry_id == entry.id)
            .options(joinedload(mark.audit).joinedload(AccountingAudit.fiscal_year))
            .order_by(AccountingAudit.created_at.desc())
        )
    )


def open_audit_of(db: Session, entry: AccountingEntry) -> AccountingAudit | None:
    """Finds the audit an entry can be marked in.

    :param db: Database session.
    :param entry: The entry.
    :return: The open audit that has a mark on it, else the one whose period it lies in; ``None``
        for a draft.
    """
    row, mark = AccountingAudit, AccountingAuditMark
    if entry.status != EntryStatus.BOOKED:
        return None
    noted = exists().where(mark.audit_id == row.id, mark.entry_id == entry.id)
    return db.scalar(
        select(row)
        .where(
            row.account_id == entry.account_id,
            row.closed_at.is_(None),
            or_(
                noted,
                and_(
                    row.fiscal_year_id == entry.fiscal_year_id,
                    row.starts_on <= entry.booked_on,
                    row.ends_on >= entry.booked_on,
                ),
            ),
        )
        .options(joinedload(row.fiscal_year))
        .order_by(noted.desc(), row.created_at.desc())
        .limit(1)
    )


@dataclass(frozen=True)
class EntryAudit:
    """What the page of an entry shows of the audits.

    :param marks: What auditors noted about it, the newest audit first.
    :param running: The open audit it lies in, ``None`` without one.
    :param mark: Its mark in that audit.
    :param stale: Whether it was changed after an auditor of that audit looked at it.
    :param digest: Checksum of what the page shows of the entry, goes with a mark.
    :param can_mark: Whether the user is one of the auditors.
    :param can_answer: Whether the user may answer an open question.
    """

    marks: Sequence[AccountingAuditMark]
    running: AccountingAudit | None
    mark: AccountingAuditMark | None
    stale: bool
    digest: str
    can_mark: bool
    can_answer: bool


def entry_audit(
    db: Session, entry: AccountingEntry, user_id: uuid.UUID, *, can_audit: bool, can_write: bool
) -> EntryAudit | None:
    """Reads what the page of an entry shows of the audits.

    :param db: Database session.
    :param entry: The entry with lines and receipts.
    :param user_id: Who looks at it.
    :param can_audit: Whether they hold ``buchhaltung.pruefen``.
    :param can_write: Whether they enter bookings.
    :return: ``None`` when no audit is about the entry.
    """
    running, marks = open_audit_of(db, entry), marks_of(db, entry)
    if running is None and not marks:
        return None
    mark = next((each for each in marks if running and each.audit_id == running.id), None)
    # Whoever enters bookings does not audit
    is_auditor = can_audit and not can_write
    return EntryAudit(
        marks=[each for each in marks if each.notes or each is mark],
        running=running,
        mark=mark,
        stale=mark is not None and is_stale(mark),
        digest=audit.entry_digest(entry),
        can_mark=is_auditor and running is not None and user_id in running.auditor_ids,
        can_answer=can_write and mark is not None and mark.state == AuditMarkState.QUESTION,
    )


# ---- start page ----------------------------------------------------------------------------


def _waiting(
    account_id: uuid.UUID, state: AuditMarkState, auditor_id: uuid.UUID | None
) -> list[ColumnElement[bool]]:
    """Builds the conditions for the marks of open audits that wait for somebody.

    :param account_id: The account.
    :param state: The state.
    :param auditor_id: Only audits of this auditor.
    :return: Conditions on marks joined with their audit.
    """
    mark, row = AccountingAuditMark, AccountingAudit
    conditions = [mark.account_id == account_id, mark.state == state, row.closed_at.is_(None)]
    if auditor_id is not None:
        conditions.append(
            or_(row.first_auditor_id == auditor_id, row.second_auditor_id == auditor_id)
        )
    return conditions


def count_waiting_marks(
    db: Session,
    account_id: uuid.UUID,
    state: AuditMarkState,
    auditor_id: uuid.UUID | None = None,
) -> int:
    """Counts what ``waiting_marks`` lists, for the start page.

    :param db: Database session.
    :param account_id: The account.
    :param state: The state.
    :param auditor_id: Only audits of this auditor.
    :return: Number of marks.
    """
    query = (
        select(func.count())
        .select_from(AccountingAuditMark)
        .join(AccountingAudit, AccountingAudit.id == AccountingAuditMark.audit_id)
        .where(*_waiting(account_id, state, auditor_id))
    )
    return db.scalar(query) or 0


def waiting_marks(
    db: Session,
    account_id: uuid.UUID,
    state: AuditMarkState,
    auditor_id: uuid.UUID | None = None,
) -> list[AccountingAuditMark]:
    """Lists the marks of open audits that wait for somebody.

    :param db: Database session.
    :param account_id: The account.
    :param state: ``question`` for what the treasurer answers, ``answered`` for the auditors.
    :param auditor_id: Only audits of this auditor.
    :return: The marks with entry and audit, by number.
    """
    mark, row, entry = AccountingAuditMark, AccountingAudit, AccountingEntry
    return list(
        db.scalars(
            select(mark)
            .join(row, row.id == mark.audit_id)
            .join(entry, entry.id == mark.entry_id)
            .where(*_waiting(account_id, state, auditor_id))
            .options(
                joinedload(mark.audit).joinedload(row.fiscal_year),
                joinedload(mark.entry).options(
                    joinedload(entry.fiscal_year),
                    joinedload(entry.money_account),
                    joinedload(entry.transfer_money_account),
                ),
            )
            .order_by(entry.booked_on, entry.number)
        )
    )
