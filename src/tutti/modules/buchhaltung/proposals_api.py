# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the proposals below ``/api/v1/g/{slug}/accounting/proposals`` (#697).

Reading needs ``buchhaltung.lesen`` (checked by the registry), every decision
``buchhaltung.buchen``. An entry is made from a proposal with ``POST /accounting/entries`` and
``proposal_id``. A proposal of another club answers 404.
"""

import uuid
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import (
    AccountingEntry,
    AccountingProposal,
    EntryDirection,
    EntryStatus,
    ProposalStatus,
    ProposalTopic,
    Sphere,
    TaxKey,
)
from tutti.modules.buchhaltung import journal, proposal_list, proposals, sources
from tutti.modules.buchhaltung.access import ApiAccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import DryRun, api_change
from tutti.modules.buchhaltung.bank_api import SuggestionLevel
from tutti.modules.buchhaltung.entries_api import EntryDocumentOut
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.setup import lock_books

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/proposals", tags=["accounting"])


# ---- models --------------------------------------------------------------------------------


class ProposalTab(StrEnum):
    """Which proposals to list."""

    OPEN = "open"
    CHANGED = "changed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ProposalSourceOut(ResponseModel):
    """The object of another module a proposal comes from."""

    kind: str = Field(
        description="`noten.score_set`, `inventar.item`, `inventar.maintenance`, "
        "`organisation.cash_register`, `buchhaltung.expense` or `mitglieder.fee_run`; more may "
        "follow"
    )
    topic: ProposalTopic | None = Field(description="`null` for a kind the server does not know")
    id: uuid.UUID
    group_id: uuid.UUID | None = Field(description="Group of the club that spent the money")
    group_name: str
    exists: bool = Field(description="`false` once it was deleted")
    path: OptionalText = Field(
        description="Its page on this server, `null` when it is gone or the caller may not open it"
    )


class ProposalLineOut(ResponseModel):
    """What a line of the entry starts with; everything but the amount may be missing."""

    ledger_account_id: uuid.UUID | None
    ledger_account_number: str
    ledger_account_name: str
    cost_center_id: uuid.UUID | None
    cost_center_code: OptionalText
    cost_center_name: OptionalText
    sphere: Sphere | None = Field(description="`null` for the usual one of the account")
    tax_key: TaxKey | None = Field(description="`null` for the usual one of the account")
    amount: Decimal
    text: OptionalText


class ProposalEntryOut(ResponseModel):
    """An entry in short, as it stands beside a proposal."""

    id: uuid.UUID
    number: OptionalText = Field(description="`null` for a draft")
    status: EntryStatus
    booked_on: date
    amount: Decimal
    counterparty: OptionalText
    text: OptionalText


class ProposalPaymentOut(ResponseModel):
    """An open transaction of the bank with the amount of the proposal."""

    bank_transaction_id: uuid.UUID = Field(
        description="Send it in `bank_transaction_ids` together with `proposal_id`"
    )
    money_account_id: uuid.UUID
    money_account_name: str
    booked_on: date
    amount: Decimal = Field(description="Negative for money out")
    counterparty: OptionalText
    purpose: OptionalText
    level: SuggestionLevel
    score: int = Field(description="0 to 99")


class ProposalOut(ResponseModel):
    """A purchase, repair or cash register of another module that is to be booked."""

    id: uuid.UUID
    version: int = Field(description="Send it with the decision, it changes with the source")
    status: ProposalStatus = Field(
        description="`changed`: the source has changed after an entry was made, the entry has not"
    )
    source: ProposalSourceOut
    direction: EntryDirection
    amount: Decimal
    occurred_on: date | None = Field(description="Day of the purchase, not of the payment")
    text: OptionalText
    counterparty: OptionalText
    external_reference: OptionalText = Field(description="Invoice number")
    may_be_asset: bool = Field(
        description="`true` when the purchase may be too dear to be written off at once "
        "(invoice amount over 800 €); only a hint"
    )
    document: EntryDocumentOut | None = Field(description="Receipt of the source")
    money_account_id: uuid.UUID | None = Field(
        description="Where the money went, when the source knows it (a cash register)"
    )
    lines: list[ProposalLineOut]
    entry: ProposalEntryOut | None = Field(
        description="Entry made from it. While the proposal is open, the reversed entry it was in"
    )
    reason: OptionalText = Field(description="Why it was rejected")
    decided_at: datetime | None
    decided_by_name: OptionalText = Field(
        description="`null` before a decision and once the user is gone"
    )
    payments: list[ProposalPaymentOut] = Field(
        description="At most five, the best first; empty unless it is open"
    )
    created_at: datetime
    updated_at: datetime


class ProposalsOut(PageOut[ProposalOut]):
    """One page of the proposals, changed ones first, then the newest purchases."""


class ProposalDecisionIn(RequestModel):
    """A decision about what the client saw."""

    version: SeenNumber | None = Field(
        None, description="`version` it saw; another one by now is a 409"
    )


class ProposalRejectIn(ProposalDecisionIn):
    """Rejecting a proposal."""

    reason: str = Field(min_length=1, max_length=proposals.MAX_REASON)


class ProposalConfirmIn(ProposalDecisionIn):
    """Having looked at a change."""

    attach_document: bool = Field(
        False, description="Adds the receipt the source has now to the entry"
    )


class ProposalLinkIn(ProposalDecisionIn):
    """Linking a proposal with an entry that is there already."""

    entry_id: uuid.UUID


class CatchUpIn(RequestModel):
    """A period to look for purchases in."""

    starts_on: date
    ends_on: date
    dry_run: DryRun = False


class CaughtUpOut(ResponseModel):
    """A proposal catching up made, changed or took back."""

    text: OptionalText
    counterparty: OptionalText
    occurred_on: date | None
    direction: EntryDirection
    amount: Decimal
    status: ProposalStatus = Field(
        description="`changed` when it is booked already and somebody has to look at the entry"
    )


class CatchUpOut(ResponseModel):
    """What catching up did."""

    created: int = Field(description="New proposals")
    skipped: int = Field(description="Purchases whose day is in no open fiscal year")
    left: int = Field(description="Purchases beyond the 500 of one call; send the same again")
    failed: int = Field(description="Purchases that could not be proposed or compared, try later")
    proposals: list[CaughtUpOut] = Field(description="The new ones, the oldest first")
    updated: list[CaughtUpOut] = Field(
        description="Those that were there and changed with their purchase, as they are now; one "
        "that is booked stays here as `changed` when the purchase is gone"
    )
    removed: list[CaughtUpOut] = Field(
        description="Those taken back because the purchase is gone or costs nothing any more"
    )


# ---- helpers -------------------------------------------------------------------------------


def get_proposal(
    accounting_proposal_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingProposal:
    """Loads the proposal of the path from the books of the club.

    :param accounting_proposal_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The proposal.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return proposal_list.find_proposal(db, account_scope(ctx), accounting_proposal_id)
    except UnknownObjectError as error:
        raise not_found() from error


ProposalByPath = Annotated[AccountingProposal, Depends(get_proposal)]


def _entry_out(entry: AccountingEntry) -> ProposalEntryOut:
    """Builds an entry in short.

    :param entry: The entry with its fiscal year.
    :return: The answer.
    """
    names = ("id", "status", "booked_on", "amount", "counterparty", "text")
    return ProposalEntryOut(
        number=entry.display_number, **{name: getattr(entry, name) for name in names}
    )


def _source_out(view: proposal_list.ProposalView) -> ProposalSourceOut:
    """Builds the source of a proposal.

    :param view: The proposal with what is known about its source.
    :return: The answer.
    """
    row = view.proposal
    return ProposalSourceOut(
        kind=row.source_kind,
        topic=view.topic,
        id=row.source_id,
        group_id=row.group_id,
        group_name=row.group.name if row.group else "",
        exists=view.facts is not None,
        path=view.url,
    )


def _payment_out(payment: proposal_list.Payment) -> ProposalPaymentOut:
    """Builds a transaction beside a proposal.

    :param payment: The transaction.
    :return: The answer.
    """
    row = payment.transaction
    names = ("money_account_id", "booked_on", "amount", "counterparty", "purpose")
    return ProposalPaymentOut(
        bank_transaction_id=row.id,
        money_account_name=row.money_account.name,
        level=SuggestionLevel(payment.level),
        score=payment.score,
        **{name: getattr(row, name) for name in names},
    )


def _line_out(line: object) -> ProposalLineOut:
    """Builds a line of a proposal.

    :param line: The ``AccountingProposalLine`` with ledger account and cost center.
    :return: The answer.
    """
    ledger, center = line.ledger_account, line.cost_center  # type: ignore[attr-defined]
    names = ("ledger_account_id", "cost_center_id", "sphere", "tax_key", "amount", "text")
    return ProposalLineOut(
        ledger_account_number=ledger.number if ledger else "",
        ledger_account_name=ledger.name if ledger else "",
        cost_center_code=center.code if center else "",
        cost_center_name=center.name if center else "",
        **{name: getattr(line, name) for name in names},
    )


def proposals_out(
    db: Session, ctx: GroupContext, rows: list[AccountingProposal]
) -> list[ProposalOut]:
    """Builds proposals for an answer.

    :param db: Database session.
    :param ctx: Group context.
    :param rows: Proposals with lines, entry and receipt.
    :return: The answers in the same order.
    """
    paid = proposal_list.payments(db, account_scope(ctx), rows)
    names = (
        *("id", "status", "direction", "amount", "occurred_on", "text", "counterparty"),
        *("external_reference", "reason", "decided_at", "created_at", "updated_at"),
        "money_account_id",
    )
    return [
        ProposalOut(
            **{name: getattr(view.proposal, name) for name in names},
            version=view.proposal.change_seq,
            source=_source_out(view),
            may_be_asset=view.may_be_asset,
            document=EntryDocumentOut.model_validate(view.proposal.document, from_attributes=True)
            if view.proposal.document
            else None,
            lines=[_line_out(line) for line in view.proposal.lines],
            entry=_entry_out(view.proposal.entry) if view.proposal.entry else None,
            decided_by_name=view.proposal.decided_by.display_name
            if view.proposal.decided_by
            else "",
            payments=[_payment_out(each) for each in paid.get(view.proposal.id, [])],
        )
        for view in proposal_list.describe(db, ctx, rows)
    ]


def _saved(db: Session, ctx: GroupContext, proposal_id: uuid.UUID) -> ProposalOut:
    """Builds the answer after a decision.

    :param db: Database session, committed.
    :param ctx: Group context.
    :param proposal_id: The proposal.
    :return: The answer.
    """
    row = proposal_list.find_proposal(db, account_scope(ctx), proposal_id)
    return proposals_out(db, ctx, [row])[0]


# ---- routes --------------------------------------------------------------------------------


@router.get("")
def list_proposals_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    status: ProposalTab | None = None,
) -> ProposalsOut:
    """Lists the proposals of the club, of all its groups.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param status: ``changed`` for those whose purchase changed after booking; all without it.
    :return: The page.
    """
    states = proposal_list.TABS[status.value] if status else ()
    found = proposal_list.list_proposals(
        db, account_scope(ctx), states, paging.page, paging.per_page
    )
    return ProposalsOut(
        **paging.of(proposals_out(db, ctx, list(found.rows)), found.total),
    )


def _snapshot(db: Session, account_id: uuid.UUID) -> dict[uuid.UUID, tuple[int, CaughtUpOut]]:
    """Reads the proposals of the club, to say afterwards what catching up did to them.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :return: Change number and content by id, the oldest purchase first.
    """
    row = AccountingProposal
    names = ("text", "counterparty", "occurred_on", "direction", "amount", "status")
    return {
        found.id: (found.change_seq, CaughtUpOut(**{name: getattr(found, name) for name in names}))
        for found in db.execute(
            select(row.id, row.change_seq, *(getattr(row, name) for name in names))
            .where(row.account_id == account_id)
            .order_by(row.occurred_on, row.id)
        )
    }


@router.post("/catch-up")
def catch_up_api(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, body: CatchUpIn
) -> CatchUpOut:
    """Proposes the purchases of a period that have no proposal yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The period.
    :return: The new, changed and withdrawn proposals and how many are left.
    """
    account_id = account_scope(ctx)
    with api_change(db, dry_run=body.dry_run, names={"first": "starts_on", "last": "ends_on"}):
        lock_books(db, account_id)
        before = _snapshot(db, account_id)
        done = sources.catch_up(
            db, request.app.state.settings, ctx.group, body.starts_on, body.ends_on
        )
        after = _snapshot(db, account_id)
        answer = CatchUpOut(
            **asdict(done),
            proposals=[now for key, (_seq, now) in after.items() if key not in before],
            updated=[
                now for key, (seq, now) in after.items() if key in before and seq != before[key][0]
            ],
            removed=[was for key, (_seq, was) in before.items() if key not in after],
        )
    return answer


@router.get("/{accounting_proposal_id}")
def get_proposal_api(ctx: ApiGroupAccess, db: DbSession, row: ProposalByPath) -> ProposalOut:
    """Reads a proposal.

    :param ctx: Group context.
    :param db: Database session.
    :param row: Proposal of the path.
    :return: The proposal.
    """
    return proposals_out(db, ctx, [row])[0]


@router.get("/{accounting_proposal_id}/candidates")
def get_proposal_candidates_api(db: DbSession, row: ProposalByPath) -> list[ProposalEntryOut]:
    """Lists the entries an open proposal may be part of already.

    :param db: Database session.
    :param row: Proposal of the path.
    :return: At most 100 entries from 30 days before to 90 days after the purchase, the same amount
        first; none once it is done.
    """
    if row.status != ProposalStatus.OPEN:
        return []
    return [_entry_out(entry) for entry in proposal_list.candidates(db, row)]


@router.post("/{accounting_proposal_id}/reject")
def reject_proposal_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: ProposalByPath, body: ProposalRejectIn
) -> ProposalOut:
    """Rejects an open proposal; it stays rejected when its source changes.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Proposal of the path.
    :param body: The reason.
    :return: The proposal.
    """
    with api_change(db):
        proposals.reject(db, row.account_id, row.id, body.reason, ctx.user, body.version)
    return _saved(db, ctx, row.id)


@router.post("/{accounting_proposal_id}/reopen")
def reopen_proposal_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: ProposalByPath
) -> ProposalOut:
    """Takes a rejection back.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Proposal of the path.
    :return: The proposal, open again.
    """
    with api_change(db):
        proposals.reopen(db, row.account_id, row.id, ctx.user)
    return _saved(db, ctx, row.id)


@router.post("/{accounting_proposal_id}/confirm")
def confirm_proposal_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: ProposalByPath, body: ProposalConfirmIn
) -> ProposalOut:
    """Says that somebody has looked at a changed proposal; the entry stays as it is.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Proposal of the path.
    :param body: Whether the new receipt joins the entry.
    :return: The proposal.
    """
    with api_change(db):
        proposals.confirm(
            db,
            ctx.group,
            row.id,
            ctx.user,
            attach=body.attach_document,
            version=body.version,
        )
    return _saved(db, ctx, row.id)


@router.post("/{accounting_proposal_id}/link")
def link_proposal_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: ProposalByPath, body: ProposalLinkIn
) -> ProposalOut:
    """Links an open proposal with an entry that is in the books already.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Proposal of the path.
    :param body: The entry.
    :return: The proposal.
    """
    with api_change(db):
        entry = journal.find_entry(db, account_scope(ctx), body.entry_id)
        proposals.link(db, ctx.group, row.id, entry, ctx.user, version=body.version)
    return _saved(db, ctx, row.id)
