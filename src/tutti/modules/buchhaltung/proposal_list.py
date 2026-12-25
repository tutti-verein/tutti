# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the treasurer sees of the proposals of other modules (#697): lists, sources, payments.

``proposals.py`` decides about proposals, this file only reads them, for the pages and the API
alike. A proposal knows its source by kind and id; what the source is right now comes from the
module it belongs to (``describe``). A payment is found with the suggestions of the bank
statements turned around (``payments``), so both pages always agree on what fits.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, func, select, true
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.access import GroupContext
from tutti.accounting_sources.kinds import AccountingSource, SourceFacts
from tutti.accounting_sources.service import page_urls, source_of
from tutti.clock import today
from tutti.models import (
    AccountingBankTransaction,
    AccountingEntry,
    AccountingProposal,
    AccountingProposalLine,
    BankTransactionStatus,
    EntryDirection,
    ProposalStatus,
    ProposalTopic,
)
from tutti.modules.buchhaltung import bank_matching, tax
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.journal import loaded

PAGE_SIZE = 50
# What the tabs of the page and the filter of the API show; a changed one waits as well
TABS = {
    "open": (ProposalStatus.OPEN,),
    "changed": (ProposalStatus.CHANGED,),
    "accepted": (ProposalStatus.ACCEPTED,),
    "rejected": (ProposalStatus.REJECTED,),
}
# An invoice is usually paid after it was written, sometimes a little before
DAYS_BEFORE, DAYS_AFTER = 30, 90
MAX_CANDIDATES = 100
MAX_PAYMENTS = 5
# Open transactions looked at for a page of proposals
MAX_TRANSACTIONS = 200
# What the club buys to keep; a repair is never an asset of its own
PURCHASES = (ProposalTopic.SCORE_PURCHASE, ProposalTopic.ITEM_PURCHASE)


@dataclass(frozen=True)
class ProposalPage:
    """One page of proposals.

    :param rows: Proposals, changed ones first, then the newest purchases.
    :param total: Number of matching ones.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[AccountingProposal]
    total: int
    page: int
    pages: int


@dataclass(frozen=True)
class ProposalView:
    """A proposal with what is known about its source.

    :param proposal: The proposal.
    :param source: Kind of the source, ``None`` when no module knows it any more.
    :param facts: What the source is right now, ``None`` when it is gone.
    :param url: Page of the source, empty when it is gone or the viewer may not open it.
    :param may_be_asset: Whether it is so dear that it may have to be written off over years.
    """

    proposal: AccountingProposal
    source: AccountingSource | None = None
    facts: SourceFacts | None = None
    url: str = ""
    may_be_asset: bool = False

    @property
    def topic(self) -> ProposalTopic | None:
        """Names what it is for.

        :return: The topic, ``None`` for an unknown kind.
        """
        return ProposalTopic(self.source.topic) if self.source else None


@dataclass(frozen=True)
class Payment:
    """An open transaction of the bank that may have paid a proposal.

    :param transaction: The transaction.
    :param level: How sure that is, as in ``bank_matching.Suggestion``.
    :param score: 0 to 99.
    """

    transaction: AccountingBankTransaction
    level: str
    score: int


def _loaded() -> tuple:
    """Lists what every view of a proposal needs.

    :return: Loader options for a query of ``AccountingProposal``.
    """
    row, line = AccountingProposal, AccountingProposalLine
    return (
        joinedload(row.group),
        joinedload(row.document),
        joinedload(row.decided_by),
        joinedload(row.entry).options(
            joinedload(AccountingEntry.fiscal_year), selectinload(AccountingEntry.documents)
        ),
        selectinload(row.lines).options(
            joinedload(line.ledger_account), joinedload(line.cost_center)
        ),
    )


def count_by_status(db: Session, account_id: uuid.UUID) -> dict[ProposalStatus, int]:
    """Counts the proposals of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Their number by status, a missing one means none.
    """
    row = AccountingProposal
    return dict(
        db.execute(
            select(row.status, func.count())
            .where(row.account_id == account_id)
            .group_by(row.status)
        )
        .tuples()
        .all()
    )


def list_proposals(
    db: Session,
    account_id: uuid.UUID,
    states: Sequence[ProposalStatus] = (),
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> ProposalPage:
    """Lists proposals.

    :param db: Database session.
    :param account_id: The account.
    :param states: Only in these states, all without any.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Proposals per page.
    :return: The page.
    """
    row = AccountingProposal
    conditions = [row.account_id == account_id]
    if states:
        conditions.append(row.status.in_(states))
    total = db.scalar(select(func.count()).select_from(row).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(row)
        .where(*conditions)
        .options(*_loaded())
        .order_by(
            case((row.status == ProposalStatus.CHANGED, 0), else_=1),
            row.occurred_on.desc().nulls_first(),
            row.created_at.desc(),
            row.id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ProposalPage(rows, total, page, pages)


def find_proposal(db: Session, account_id: uuid.UUID, proposal_id: uuid.UUID) -> AccountingProposal:
    """Loads a proposal of the club, freshly read.

    :param db: Database session.
    :param account_id: The account.
    :param proposal_id: Its id.
    :return: The proposal with lines, entry and receipt.
    :raises UnknownObjectError: When the club has none with this id.
    """
    row = AccountingProposal
    found = db.scalar(
        select(row)
        .where(row.id == proposal_id, row.account_id == account_id)
        .options(*_loaded())
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise UnknownObjectError
    return found


def describe(
    db: Session, ctx: GroupContext, rows: Sequence[AccountingProposal]
) -> list[ProposalView]:
    """Looks up the sources of proposals, with one query per kind.

    :param db: Database session.
    :param ctx: Group context of the request; decides which sources the viewer may open.
    :param rows: The proposals.
    :return: A view for each, in the same order.
    """
    facts: dict[tuple[str, uuid.UUID], SourceFacts] = {}
    kinds = {kind: source_of(kind) for kind in {row.source_kind for row in rows}}
    for kind, source in kinds.items():
        if source is not None:
            ids = {row.source_id for row in rows if row.source_kind == kind}
            facts |= {(kind, each.id): each for each in source.load(db, ids).values()}
    urls = page_urls(db, ctx, [(kinds[kind], each) for (kind, _id), each in facts.items()])
    views = []
    for row in rows:
        source, fact = kinds[row.source_kind], facts.get((row.source_kind, row.source_id))
        views.append(
            ProposalView(
                proposal=row,
                source=source,
                facts=fact,
                url=urls.get(row.source_id, "") if fact else "",
                may_be_asset=source is not None
                and ProposalTopic(source.topic) in PURCHASES
                and row.direction == EntryDirection.OUT
                and tax.may_be_asset(row.amount, row.occurred_on or today()),
            )
        )
    return views


def payments(
    db: Session, account_id: uuid.UUID, rows: Sequence[AccountingProposal]
) -> dict[uuid.UUID, list[Payment]]:
    """Finds the open transactions of the bank that may have paid proposals.

    :param db: Database session.
    :param account_id: The account.
    :param rows: Proposals; the ones that are not open are left out.
    :return: At most five transactions by id of the proposal, the best first.
    """
    waiting = {row.id: row for row in rows if row.status == ProposalStatus.OPEN}
    if not waiting:
        return {}
    transaction = AccountingBankTransaction
    moved = {
        row.amount if row.direction == EntryDirection.IN else -row.amount
        for row in waiting.values()
    }
    found = db.scalars(
        select(transaction)
        .where(
            transaction.account_id == account_id,
            transaction.status == BankTransactionStatus.OPEN,
            transaction.amount.in_(moved),
        )
        .options(joinedload(transaction.money_account))
        .order_by(transaction.booked_on.desc(), transaction.id)
        .limit(MAX_TRANSACTIONS)
    ).all()
    by_id = {each.id: each for each in found}
    result: dict[uuid.UUID, list[Payment]] = {}
    for transaction_id, suggestions in bank_matching.suggest(db, account_id, found).items():
        for each in suggestions:
            if each.proposal is not None and each.proposal.id in waiting:
                result.setdefault(each.proposal.id, []).append(
                    Payment(by_id[transaction_id], each.level, each.score)
                )
    return {
        proposal_id: sorted(each, key=lambda payment: -payment.score)[:MAX_PAYMENTS]
        for proposal_id, each in result.items()
    }


def candidates(db: Session, proposal: AccountingProposal) -> Sequence[AccountingEntry]:
    """Lists the entries a purchase may be part of already.

    :param db: Database session.
    :param proposal: An open proposal.
    :return: At most 100 entries of the same direction around the day of the purchase, those with
        the same amount first, then the nearest day; no reversal and nothing reversed. For a
        claim only those that hold enough.
    """
    entry, other = AccountingEntry, AccountingEntry.__table__.alias("reversal")
    day = proposal.occurred_on or today()
    return db.scalars(
        select(entry)
        .where(
            entry.account_id == proposal.account_id,
            entry.direction == proposal.direction,
            entry.booked_on.between(
                day - timedelta(days=DAYS_BEFORE), day + timedelta(days=DAYS_AFTER)
            ),
            entry.reversal_of_id.is_(None),
            entry.amount >= proposal.amount if proposal.source_kind == EXPENSE_KIND else true(),
            ~select(other.c.id).where(other.c.reversal_of_id == entry.id).exists(),
        )
        .options(*loaded())
        .order_by(
            case((entry.amount == proposal.amount, 0), else_=1),
            func.abs(entry.booked_on - day),
            entry.booked_on,
            entry.id,
        )
        .limit(MAX_CANDIDATES)
    ).all()
