# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expense claims as a source of the books, and what an entry does to them (#699).

An approved claim is proposed for an entry like a purchase of another module
(``tutti.accounting_sources``): the proposal follows the claim, the receipt is referred to. The
other way round **an entry made from the proposal means that the money has gone out**, because the
books only know payments. So whatever books the claim, the treasurer by hand, a payment from the
list or the import of a statement, makes it ``reimbursed`` (``follow``), and deleting or reversing
that entry opens it again. No other place sets this state.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.accounting_sources.kinds import (
    AccountingSource,
    SourceFacts,
    SourceFile,
    SourceLine,
    Touch,
)
from tutti.accounting_sources.rows import matters
from tutti.clock import to_local
from tutti.groups.accounts import remaining_group
from tutti.history.service import record_event
from tutti.i18n import N_
from tutti.models import (
    Account,
    AccountingExpenseClaim,
    AccountingProposal,
    AccountModuleGroup,
    ExpenseStatus,
    ProposalStatus,
    ProposalTopic,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung.access import MODULE_KEY, READ, WRITE

EXPENSE_KIND = "buchhaltung.expense"
# Approved, the money is still to come
TO_PAY = (ExpenseStatus.APPROVED, ExpenseStatus.HANDED_OVER)
# The club owes the money, or has paid it
OWED = (*TO_PAY, ExpenseStatus.REIMBURSED)
# What of a claim the proposal shows
FACT_FIELDS = (
    "status",
    "amount",
    "spent_on",
    "purpose",
    "cost_center_id",
    "ledger_account_id",
    "account_holder",
    "member_name",
    "storage_key",
)
# Mails that wait for the member, see ``expense_mail.py``
NOTICE_REIMBURSED = "reimbursed"


def leading_group_ids(
    db: Session, account_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the groups that lead the books; also called while a flush runs, so on its connection.

    :param db: Database session.
    :param account_ids: The accounts.
    :return: Id of the leading group by account.
    """
    lead = AccountModuleGroup
    return dict(
        db.connection()
        .execute(
            select(lead.account_id, lead.group_id).where(
                lead.module_key == MODULE_KEY, lead.account_id.in_(account_ids)
            )
        )
        .tuples()
        .all()
    )


def group_of_books(db: Session, account_id: uuid.UUID) -> uuid.UUID | None:
    """Finds the group that what happens to a claim hangs on.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :return: Id of the leading group. When it has just moved to another account, the one of a
        group that stayed: the claim remains with the club (#1204). ``None`` without any group.
    """
    leading = leading_group_ids(db, [account_id]).get(account_id)
    return leading or remaining_group(db, account_id, None, MODULE_KEY)


def approval_day(claim: AccountingExpenseClaim) -> date | None:
    """Finds the day the club owes the money from.

    :param claim: The claim.
    :return: Local day of the last approval, ``None`` before.
    """
    moment = claim.second_approved_at or claim.approved_at
    return to_local(moment).date() if moment else None


def _touched(db: Session, row: object) -> Iterable[Touch]:
    """Tells that a claim changed.

    :param db: Session being flushed.
    :param row: The claim.
    :return: The claim when something changed that the proposal shows.
    """
    assert isinstance(row, AccountingExpenseClaim)
    if not matters(db, row, FACT_FIELDS):
        return ()
    group_id = leading_group_ids(db, [row.account_id]).get(row.account_id)
    return (Touch(group_id, row),) if group_id else ()


def _load(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Reads claims as the books see them.

    :param db: Database session.
    :param ids: Their ids.
    :return: Facts by id; without an amount while the club does not owe the money.
    """
    claims = db.scalars(
        select(AccountingExpenseClaim).where(AccountingExpenseClaim.id.in_(ids))
    ).all()
    leaders = leading_group_ids(db, {claim.account_id for claim in claims})
    return {
        claim.id: SourceFacts(
            id=claim.id,
            group_id=leaders[claim.account_id],
            title=claim.purpose,
            path=f"/accounting/expenses/{claim.id}",
            amount=claim.amount if claim.status in OWED else None,
            occurred_on=approval_day(claim),
            document_date=claim.spent_on,
            counterparty=claim.account_holder or claim.member_name,
            reference=claim.label,
            file=SourceFile(claim.storage_key, claim.filename, claim.content_type),
            lines=(
                SourceLine(claim.amount, ledger_account_id=claim.ledger_account_id, usual=True),
            ),
            cost_center_id=claim.cost_center_id,
        )
        for claim in claims
        if claim.account_id in leaders
    }


def _find(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the claims that were approved in a period and wait for their money.

    A reimbursed one is in the books already; without its proposal it must not get another.

    :param db: Database session.
    :param group_ids: Groups of the club with the module on.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    lead, claim = AccountModuleGroup, AccountingExpenseClaim
    rows = db.scalars(
        select(claim)
        .join(Account, Account.id == claim.account_id)
        .join(lead, (lead.account_id == claim.account_id) & (lead.module_key == MODULE_KEY))
        .where(lead.group_id.in_(group_ids), claim.status.in_(TO_PAY))
    ).all()
    return {row.id for row in rows if (day := approval_day(row)) and first <= day <= last}


EXPENSES_SOURCE = AccountingSource(
    kind=EXPENSE_KIND,
    topic=ProposalTopic.EXPENSE,
    label=N_("Auslage"),
    permission=WRITE,
    read_permission=READ,
    models=(AccountingExpenseClaim,),
    touched=_touched,
    load=_load,
    find=_find,
    of_account=True,
)


def record(
    db: Session, claim: AccountingExpenseClaim, event: str, data: dict[str, Any] | None = None
) -> None:
    """Writes an event into the history of a claim; never with bank data.

    :param db: Database session.
    :param claim: The claim.
    :param event: What happened.
    :param data: Details.
    """
    group_id = group_of_books(db, claim.account_id)
    if group_id is not None:
        record_event(
            db,
            group_id=group_id,
            kind=EXPENSE_KIND,
            object_id=claim.id,
            event=event,
            data={"number": claim.label, **(data or {})},
        )


def finish(claim: AccountingExpenseClaim, status: ExpenseStatus) -> None:
    """Puts a claim into a state nothing follows on.

    :param claim: The claim.
    :param status: The state.
    """
    claim.status = status
    claim.done_at = claim.done_at or utc_now()


def follow(db: Session, proposal: AccountingProposal) -> None:
    """Brings a claim in line with its proposal: paid with an entry, open without one.

    :param db: Database session with the books locked.
    :param proposal: A proposal that was decided or opened again; one of another source is ignored.
    """
    if proposal.source_kind != EXPENSE_KIND:
        return
    claim = db.scalar(
        select(AccountingExpenseClaim)
        .where(AccountingExpenseClaim.id == proposal.source_id)
        .with_for_update()
    )
    if claim is None:
        return
    booked = proposal.status in (ProposalStatus.ACCEPTED, ProposalStatus.CHANGED)
    if booked and claim.status in TO_PAY:
        if claim.done_at is None:
            # Only once, also when the entry is corrected later
            claim.notice, claim.notice_tries = NOTICE_REIMBURSED, 0
        finish(claim, ExpenseStatus.REIMBURSED)
        record(db, claim, "reimbursed", {"amount": claim.amount})
    elif not booked and claim.status == ExpenseStatus.REIMBURSED:
        claim.status = (
            ExpenseStatus.HANDED_OVER if claim.payment_id is not None else ExpenseStatus.APPROVED
        )
        if claim.notice == NOTICE_REIMBURSED:
            claim.notice, claim.done_at = "", None
        record(db, claim, "reopened")
    db.flush()
