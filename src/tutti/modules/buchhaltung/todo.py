# SPDX-License-Identifier: AGPL-3.0-or-later
"""What waits in the books: the list "Zu erledigen" of the start page (#705).

The work of a treasurer comes from many sides. ``open_tasks`` counts it in one place, for the page
and the API. Every task leads to a list that shows exactly what was counted, so its count and the
filter behind ``path`` have to stay the same query. Only what the member may do something about or
see is counted. Nothing here writes.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import (
    AccountingEntry,
    AuditMarkState,
    EntryStatus,
    ExpenseStatus,
    ProposalStatus,
)
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.access import WRITE, account_scope, may_audit
from tutti.modules.buchhaltung.audit_view import count_waiting_marks
from tutti.modules.buchhaltung.bank_imports import count_open
from tutti.modules.buchhaltung.documents import count_unlinked
from tutti.modules.buchhaltung.journal import EntryFilter, entry_conditions
from tutti.modules.buchhaltung.locking import overdue_months
from tutti.modules.buchhaltung.proposal_list import count_by_status
from tutti.modules.buchhaltung.recurring import obstacles


class TaskKind(StrEnum):
    """What can wait, in the order of the page: people first, then the bookkeeping."""

    AUDIT_QUESTIONS = "audit_questions"
    AUDIT_ANSWERS = "audit_answers"
    OPEN_EXPENSES = "open_expenses"
    EXPENSES_TO_PAY = "expenses_to_pay"
    OPEN_PROPOSALS = "open_proposals"
    CHANGED_PROPOSALS = "changed_proposals"
    OPEN_BANK_TRANSACTIONS = "open_bank_transactions"
    UNLINKED_DOCUMENTS = "unlinked_documents"
    DRAFTS = "drafts"
    ENTRIES_WITHOUT_DOCUMENT = "entries_without_document"
    BLOCKED_RECURRING_ENTRIES = "blocked_recurring_entries"
    OVERDUE_MONTHS = "overdue_months"


# The list behind a task, below the start page of the books
PATHS: Mapping[TaskKind, str] = {
    TaskKind.AUDIT_QUESTIONS: "/audit#questions",
    TaskKind.AUDIT_ANSWERS: "/audit#answers",
    TaskKind.OPEN_EXPENSES: "/expenses",
    TaskKind.EXPENSES_TO_PAY: "/expenses?tab=pay",
    TaskKind.OPEN_PROPOSALS: "/proposals",
    TaskKind.CHANGED_PROPOSALS: "/proposals?status=changed",
    TaskKind.OPEN_BANK_TRANSACTIONS: "/bank",
    TaskKind.UNLINKED_DOCUMENTS: "/documents?unlinked=1",
    TaskKind.DRAFTS: "/entries?status=draft&year=all",
    TaskKind.ENTRIES_WITHOUT_DOCUMENT: (
        "/entries?without_document=1&changeable=1&status=booked&year=all"
    ),
    TaskKind.BLOCKED_RECURRING_ENTRIES: "/setup/recurring-entries?blocked=1",
    TaskKind.OVERDUE_MONTHS: "/locking?overdue=1",
}
# A receipt can only be added until the entry is locked, so later ones are no task any more
WITHOUT_DOCUMENT = EntryFilter(status=EntryStatus.BOOKED, without_document=True, changeable=True)


@dataclass(frozen=True)
class Task:
    """Something that waits.

    :param kind: What it is.
    :param count: How many.
    """

    kind: TaskKind
    count: int

    @property
    def path(self) -> str:
        """Names the list that shows them.

        :return: Path below ``/g/<slug>/accounting``.
        """
        return PATHS[self.kind]


def _count_entries(db: Session, ctx: GroupContext, wanted: EntryFilter) -> int:
    """Counts the entries a filter of the journal finds.

    :param db: Database session.
    :param ctx: Group context.
    :param wanted: The filter.
    :return: Their number.
    """
    conditions = entry_conditions(account_scope(ctx), wanted)
    query = select(func.count()).select_from(AccountingEntry).where(*conditions)
    return db.scalar(query) or 0


def open_tasks(db: Session, ctx: GroupContext) -> list[Task]:
    """Counts what waits in the books of the club.

    :param db: Database session.
    :param ctx: Group context of somebody who may read the books. A question of the auditors is a
        task for whoever enters bookings, its answer one for the auditors of that audit.
    :return: The tasks with something to do, in the order of ``TaskKind``.
    """
    account_id = account_scope(ctx)
    claims = expenses.count_by_status(db, account_id)
    proposals = count_by_status(db, account_id)

    def claimed(states: tuple[ExpenseStatus, ...]) -> int:
        """Adds up the claims in some states.

        :param states: The states of a tab.
        :return: Their number.
        """
        return sum(claims.get(state, 0) for state in states)

    counts = {
        TaskKind.AUDIT_QUESTIONS: count_waiting_marks(db, account_id, AuditMarkState.QUESTION)
        if ctx.can(WRITE)
        else 0,
        TaskKind.AUDIT_ANSWERS: count_waiting_marks(
            db, account_id, AuditMarkState.ANSWERED, ctx.user.id
        )
        if may_audit(ctx)
        else 0,
        TaskKind.OPEN_EXPENSES: claimed(expenses.TABS["open"]),
        TaskKind.EXPENSES_TO_PAY: claimed(expenses.TABS["pay"]),
        TaskKind.OPEN_PROPOSALS: proposals.get(ProposalStatus.OPEN, 0),
        TaskKind.CHANGED_PROPOSALS: proposals.get(ProposalStatus.CHANGED, 0),
        TaskKind.OPEN_BANK_TRANSACTIONS: count_open(db, account_id),
        TaskKind.UNLINKED_DOCUMENTS: count_unlinked(db, account_id),
        TaskKind.DRAFTS: _count_entries(db, ctx, EntryFilter(status=EntryStatus.DRAFT)),
        TaskKind.ENTRIES_WITHOUT_DOCUMENT: _count_entries(db, ctx, WITHOUT_DOCUMENT),
        TaskKind.BLOCKED_RECURRING_ENTRIES: len(obstacles(db, account_id)),
        TaskKind.OVERDUE_MONTHS: len(overdue_months(db, account_id)),
    }
    return [Task(kind, counts[kind]) for kind in TaskKind if counts[kind]]
