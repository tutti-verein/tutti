# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the audit of the books below ``/api/v1/g/{slug}/accounting/audits`` (#704).

They do what the pages do (``audit_routes.py``). Everybody who reads the books sees an audit.
Starting one, drawing samples and marking entries need ``buchhaltung.pruefen`` and being one of its
auditors, answering a question ``buchhaltung.buchen``. An assistant may prepare an audit, draw a
sample, ask and answer; saying that an entry is right or wrong, closing and deleting stay with the
person who signs the report.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext, refuse_assistant
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    AccountingAudit,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingEntry,
    AuditAdvice,
    AuditMarkState,
    AuditSampleKind,
    EntryDirection,
    MoneyAccountKind,
)
from tutti.modules.buchhaltung import audit, audit_report, audit_view, audits
from tutti.modules.buchhaltung.access import (
    AUDIT,
    ApiAccountingWriteAccess,
    ApiAuditorAccess,
    account_scope,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.audit_routes import receipts_answer
from tutti.modules.buchhaltung.donation_receipt_routes import send_pdf
from tutti.modules.buchhaltung.expense_answers import api_upload
from tutti.modules.buchhaltung.locking_api import IntegrityOut, integrity_out
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/audits", tags=["accounting"])

# Missing numbers an answer names; more are only counted
MAX_MISSING = 1000


# ---- models --------------------------------------------------------------------------------


class AccountingAuditorOut(ResponseModel):
    """A person who audits or can audit."""

    user_id: uuid.UUID | None = Field(description="`null` once the user is deleted")
    display_name: str


class AccountingAuditOut(ResponseModel):
    """An audit of the books."""

    id: uuid.UUID
    label: str = Field(description="Name of the fiscal year, or the days for a part of it")
    fiscal_year_id: uuid.UUID
    starts_on: date
    ends_on: date
    auditors: list[AccountingAuditorOut] = Field(description="One or two")
    closed_at: datetime | None = Field(description="From then on nothing can be changed")
    advice: AuditAdvice | None = Field(description="`null` while it is open")
    findings: OptionalText = Field(description="What the auditors wrote themselves")
    report_sha256: OptionalText = Field(description="Checksum of the PDF, `null` while it is open")
    created_at: datetime


class AccountingAuditNoteOut(ResponseModel):
    """Something the auditors or the treasurer noted about an entry."""

    kind: AuditMarkState = Field(
        description="State it led to: `question`, `answered`, `finding`, `checked`, or `open` when "
        "the mark was taken back"
    )
    at: datetime
    by_name: str
    text: str


class AccountingAuditMarkOut(ResponseModel):
    """What was noted about an entry in an audit."""

    state: AuditMarkState = Field(
        description="`open` was drawn and nobody has looked at it, `question` waits for the "
        "treasurer, `answered` for the auditors"
    )
    sampled: bool = Field(description="Whether it is part of a sample")
    changed_since: bool = Field(
        description="The entry was changed after an auditor looked at it; `false` once the audit "
        "is closed"
    )
    version: int = Field(description="Number of notes, send it with the next one")
    notes: list[AccountingAuditNoteOut] = Field(description="The oldest first")


class AccountingAuditEntryOut(ResponseModel):
    """An entry of the period; everything about it is at `/accounting/entries/{id}`."""

    entry_id: uuid.UUID
    number: str
    booked_on: date
    direction: EntryDirection
    counterparty: OptionalText
    text: OptionalText
    amount: Decimal = Field(description="Positive, only a reversal is negative")
    entry_digest: str = Field(
        description="Checksum of what the entry says now, send it with a mark"
    )
    documents: int = Field(description="Number of receipts")
    no_document_reason: OptionalText
    reversal_of_id: uuid.UUID | None
    mark: AccountingAuditMarkOut | None = Field(description="`null` when nothing was noted")


class AccountingAuditQuestionOut(ResponseModel):
    """A question that waits for the treasurer."""

    audit_id: uuid.UUID
    entry_id: uuid.UUID
    entry_number: str
    asked_at: datetime
    asked_by_name: str
    text: str
    version: int = Field(description="Send it with the answer")


class AccountingAuditsOut(ResponseModel):
    """The audits of the club."""

    audits: list[AccountingAuditOut] = Field(description="The newest period first")
    questions: list[AccountingAuditQuestionOut] = Field(description="Open ones of open audits")
    candidates: list[AccountingAuditorOut] = Field(
        description="Who can audit: holds `buchhaltung.pruefen` and not `buchhaltung.buchen` in "
        "this group. Empty without `buchhaltung.pruefen`"
    )


class AccountingAuditSampleOut(ResponseModel):
    """A sample the auditors drew."""

    id: uuid.UUID
    kind: AuditSampleKind
    seed: int | None = Field(
        description="For `random`: the entries with the smallest SHA-256 of `<seed>:<running "
        "number>` were drawn, so the draw can be repeated"
    )
    size: int | None = Field(description="Number that was asked for, for `random`")
    min_amount: Decimal | None = Field(description="For `amount`: all entries from it on")
    population: int = Field(description="Booked entries of the period at that moment")
    drawn: int
    created_at: datetime


class AccountingAuditMoneyOut(ResponseModel):
    """A money account at the end of the period beside the bank."""

    money_account_id: uuid.UUID
    name: str
    kind: MoneyAccountKind
    balance: Decimal = Field(description="What the books say on the last day of the period")
    statement_on: date | None = Field(
        description="Day of the newest statement with a balance up to then, `null` without one"
    )
    statement_balance: Decimal | None
    difference: Decimal | None = Field(
        description="Statement minus books on the day of the statement"
    )


class AccountingAuditCountOut(ResponseModel):
    """A count of an event cash register."""

    document_id: uuid.UUID
    filename: str
    document_date: date | None
    entry_numbers: list[str] = Field(description="Empty while it is not booked")


class AccountingAuditCheckOut(ResponseModel):
    """What stands out in the books of the period, as they are now."""

    entries: int = Field(description="Booked entries")
    income: Decimal
    expenses: Decimal = Field(description="As a positive amount")
    last_number: str = Field(description="Highest number of the fiscal year")
    missing_numbers: list[str] = Field(
        description="Numbers of the fiscal year without an entry, at most 1000. There must be none"
    )
    missing_numbers_total: int
    without_document: int
    reversals: int
    changed_after_booking: int
    drafts: int = Field(description="Drafts with a day in the period")
    open_proposals: int = Field(description="Purchases of other modules nobody decided on")
    moved_numbers: list[str] = Field(
        description="Drawn or noted entries that were moved out of the period since"
    )
    locked: bool = Field(description="Whether the whole period is locked")
    locked_until: date | None
    money_accounts: list[AccountingAuditMoneyOut]
    cash_counts: list[AccountingAuditCountOut]
    integrity: IntegrityOut = Field(description="Last check of the log and the locked entries")


class AccountingAuditProgressOut(ResponseModel):
    """How far the auditors are."""

    sampled: int
    checked: int = Field(description="Looked at and not changed since")
    checked_amount: Decimal | None = Field(
        description="What those entries move, without signs; `null` once the audit is closed, the "
        "amount is in the report"
    )
    to_check: int = Field(description="Drawn and not looked at, or changed since")
    questions: int = Field(description="Waiting for the treasurer")
    answered: int = Field(description="Waiting for the auditors")
    findings: int
    version: int = Field(description="Number of notes in the audit, send it when closing it")


class AccountingAuditDetailOut(AccountingAuditOut):
    """An audit with everything about it."""

    progress: AccountingAuditProgressOut
    samples: list[AccountingAuditSampleOut] = Field(description="The oldest first")
    talked_about: list[AccountingAuditEntryOut] = Field(
        description="Entries with a question or an objection, whatever became of it"
    )
    check: AccountingAuditCheckOut | None = Field(
        description="`null` once it is closed: the figures of that day are in the report"
    )


class AccountingAuditEntriesOut(PageOut[AccountingAuditEntryOut]):
    """One page of the entries of the period, by number."""


class AccountingAuditIn(RequestModel):
    """A new audit."""

    fiscal_year_id: uuid.UUID
    auditor_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=audits.MAX_AUDITORS, description="See `candidates`"
    )
    starts_on: date | None = Field(None, description="`null` for the start of the fiscal year")
    ends_on: date | None = Field(
        None, description="At most today; `null` for the end of the year, or today before that"
    )


class AccountingAuditSampleIn(RequestModel):
    """What to draw; exactly one of the two."""

    size: int | None = Field(
        None, ge=1, le=audits.MAX_SAMPLE, description="Number of random entries"
    )
    min_amount: Decimal | None = Field(
        None, gt=0, max_digits=10, decimal_places=2, description="All entries from this amount on"
    )


class AccountingAuditMarkIn(RequestModel):
    """What an auditor thinks of an entry."""

    state: AuditMarkState = Field(
        description="`question` (needs a text), `checked`, `finding` (an objection, needs a text) "
        "or `open` to take it back. An assistant may only ask"
    )
    text: str = Field("", max_length=audits.MAX_TEXT)
    version: SeenNumber | None = Field(
        None, description="Refused with 409 when something new was noted"
    )
    entry_digest: str | None = Field(
        None,
        max_length=64,
        description="`entry_digest` of the entry the auditor saw; refused with 409 when it was "
        "changed since",
    )


class AccountingAuditAnswerIn(RequestModel):
    """The answer to a question."""

    text: str = Field(min_length=1, max_length=audits.MAX_TEXT)
    version: SeenNumber | None = Field(
        None, description="Refused with 409 when something new was noted"
    )


class AccountingAuditCloseIn(RequestModel):
    """The result of an audit."""

    advice: AuditAdvice = Field(description="What the auditors recommend to the assembly")
    findings: str = Field(
        "", max_length=audit_report.MAX_FINDINGS, description="Required for `no_discharge`"
    )
    version: SeenNumber | None = Field(
        None, description="`progress.version`; refused with 409 when something new was noted"
    )


# ---- answers -------------------------------------------------------------------------------


def _head(row: AccountingAudit) -> dict[str, object]:
    """Builds the fields every answer about an audit has.

    :param row: The audit with its fiscal year.
    :return: Values of ``AccountingAuditOut``.
    """
    pairs = (
        (row.first_auditor_id, row.first_auditor_name),
        (row.second_auditor_id, row.second_auditor_name),
    )
    return {
        "id": row.id,
        "label": audits.label_of(row),
        "fiscal_year_id": row.fiscal_year_id,
        "starts_on": row.starts_on,
        "ends_on": row.ends_on,
        "auditors": [
            AccountingAuditorOut(user_id=user_id, display_name=name)
            for user_id, name in pairs
            if name
        ],
        "closed_at": row.closed_at,
        "advice": row.advice,
        "findings": row.findings,
        "report_sha256": row.sha256,
        "created_at": row.created_at,
    }


def _mark_out(mark: AccountingAuditMark, stale: bool) -> AccountingAuditMarkOut:
    """Builds a mark for an answer.

    :param mark: The mark.
    :param stale: Whether the entry was changed since.
    :return: The answer.
    """
    return AccountingAuditMarkOut(
        state=mark.state,
        sampled=mark.sampled,
        changed_since=stale,
        version=audits.version_of(mark),
        notes=[
            AccountingAuditNoteOut(kind=note.kind, at=note.at, by_name=note.by_name, text=note.text)
            for note in audits.notes_of(mark)
        ],
    )


def _entry_out(
    entry: AccountingEntry, mark: AccountingAuditMark | None, stale: bool
) -> AccountingAuditEntryOut:
    """Builds an entry of the period for an answer.

    :param entry: The entry with its receipts.
    :param mark: Its mark, ``None`` without one.
    :param stale: Whether it was changed since an auditor looked at it.
    :return: The answer.
    """
    return AccountingAuditEntryOut(
        entry_id=entry.id,
        number=entry.display_number,
        booked_on=entry.booked_on,
        direction=entry.direction,
        counterparty=entry.counterparty,
        text=entry.text,
        amount=entry.amount,
        entry_digest=audit.entry_digest(entry),
        documents=len(entry.documents),
        no_document_reason=entry.no_document_reason,
        reversal_of_id=entry.reversal_of_id,
        mark=_mark_out(mark, stale) if mark is not None else None,
    )


def _check_out(row: AccountingAudit, check: audit_view.PeriodCheck) -> AccountingAuditCheckOut:
    """Builds the checks of the period for an answer.

    :param row: The audit.
    :param check: The figures.
    :return: The answer.
    """

    def number(value: int) -> str:
        """Writes a running number like the number of an entry.

        :param value: The running number.
        :return: For example ``2027-0042``.
        """
        return f"{row.fiscal_year.name}-{value:04d}"

    return AccountingAuditCheckOut(
        entries=check.entries,
        income=check.sums.income,
        expenses=check.sums.expenses,
        last_number=number(check.last_number),
        missing_numbers=[number(value) for value in check.missing[:MAX_MISSING]],
        missing_numbers_total=len(check.missing),
        without_document=check.without_document,
        reversals=check.reversals,
        changed_after_booking=check.changed,
        drafts=check.drafts,
        open_proposals=check.proposals,
        moved_numbers=[number(value) for value in check.moved],
        locked=check.locked,
        locked_until=check.lock.locked_until,
        money_accounts=[
            AccountingAuditMoneyOut(
                money_account_id=each.money.id,
                name=each.money.name,
                kind=each.money.kind,
                balance=each.balance,
                statement_on=each.check.balance_on if each.check else None,
                statement_balance=each.check.balance if each.check else None,
                difference=each.check.difference if each.check else None,
            )
            for each in check.money
        ],
        cash_counts=[
            AccountingAuditCountOut(
                document_id=each.document.id,
                filename=each.document.filename,
                document_date=each.document.document_date,
                entry_numbers=[entry.display_number for entry in each.entries],
            )
            for each in check.counts
        ],
        integrity=integrity_out(check.lock),
    )


def _detail(db: DbSession, row: AccountingAudit) -> AccountingAuditDetailOut:
    """Builds an audit with everything about it.

    :param db: Database session.
    :param row: The audit.
    :return: The answer.
    """
    is_open = row.closed_at is None
    figures, samples = audit_view.mark_figures(db, row), row.samples
    state = AuditMarkState
    return AccountingAuditDetailOut(
        **_head(row),
        progress=AccountingAuditProgressOut(
            sampled=figures.sampled,
            checked=figures.checked,
            checked_amount=figures.checked_amount,
            to_check=figures.to_check,
            questions=figures.marks.get(state.QUESTION, 0),
            answered=figures.marks.get(state.ANSWERED, 0),
            findings=figures.marks.get(state.FINDING, 0),
            version=figures.notes,
        ),
        samples=[_sample_out(sample) for sample in samples],
        talked_about=[
            _entry_out(mark.entry, mark, is_open and mark.entry_id in figures.stale)
            for mark in audit_view.talked_about(db, row)
        ],
        check=_check_out(row, audit_view.check_period(db, row)) if is_open else None,
    )


def _sample_out(sample: AccountingAuditSample) -> AccountingAuditSampleOut:
    """Builds a sample for an answer.

    :param sample: The sample.
    :return: The answer.
    """
    return AccountingAuditSampleOut(
        **{name: getattr(sample, name) for name in AccountingAuditSampleOut.model_fields}
    )


def _load(db: DbSession, ctx: GroupContext, accounting_audit_id: uuid.UUID) -> AccountingAudit:
    """Loads the audit of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param accounting_audit_id: Id from the path.
    :return: The audit.
    :raises HTTPException: 404 for an audit of another club.
    """
    with api_change(db):
        return audits.find_audit(db, account_scope(ctx), accounting_audit_id)


# ---- routes --------------------------------------------------------------------------------


@router.get("")
def list_audits_api(ctx: ApiGroupAccess, db: DbSession) -> AccountingAuditsOut:
    """Lists the audits, the open questions and for auditors who can audit.

    :param ctx: Group context.
    :param db: Database session.
    :return: The lists.
    """
    account_id = account_scope(ctx)
    questions = []
    for mark in audit_view.waiting_marks(db, account_id, AuditMarkState.QUESTION):
        note = audits.notes_of(mark)[-1]
        questions.append(
            AccountingAuditQuestionOut(
                audit_id=mark.audit_id,
                entry_id=mark.entry_id,
                entry_number=mark.entry.display_number,
                asked_at=note.at,
                asked_by_name=note.by_name,
                text=note.text,
                version=audits.version_of(mark),
            )
        )
    able = audits.candidates(db, ctx.group) if ctx.can(AUDIT) else []
    return AccountingAuditsOut(
        audits=[AccountingAuditOut(**_head(row)) for row in audits.list_audits(db, account_id)],
        questions=questions,
        candidates=[
            AccountingAuditorOut(user_id=user.id, display_name=user.display_name) for user in able
        ],
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def start_audit_api(
    ctx: ApiAuditorAccess, db: DbSession, body: AccountingAuditIn
) -> AccountingAuditDetailOut:
    """Starts an audit of a period of a fiscal year.

    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session.
    :param body: Period and auditors.
    :return: The audit.
    """
    values = audits.AuditValues(
        fiscal_year_id=body.fiscal_year_id,
        auditor_ids=body.auditor_ids,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    names = dict.fromkeys(("first_auditor_id", "second_auditor_id"), "auditor_ids")
    with api_change(db, names=names):
        row = audits.start_audit(db, ctx.group, ctx.user, values)
    return _detail(db, _load(db, ctx, row.id))


@router.get("/{accounting_audit_id}")
def get_audit_api(
    ctx: ApiGroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> AccountingAuditDetailOut:
    """Reads an audit: what stands out in the period, samples, questions and objections.

    :param ctx: Group context.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :return: The audit.
    """
    return _detail(db, _load(db, ctx, accounting_audit_id))


@router.delete("/{accounting_audit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_audit_api(ctx: ApiAuditorAccess, db: DbSession, accounting_audit_id: uuid.UUID) -> None:
    """Deletes an open audit with its samples and marks; the audit log keeps that it existed.

    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session.
    :param accounting_audit_id: The audit; its auditors, who started it
        while nothing is noted, everybody once none of its auditors can go on.
    :raises HTTPException: 403 for an assistant, 409 for a closed audit.
    """
    refuse_assistant(ctx, _("Das Löschen einer Kassenprüfung"))
    with api_change(db):
        audits.delete_audit(db, account_scope(ctx), accounting_audit_id, ctx.user)


@router.post("/{accounting_audit_id}/samples", status_code=status.HTTP_201_CREATED)
def draw_sample_api(
    ctx: ApiAuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    body: AccountingAuditSampleIn,
) -> AccountingAuditSampleOut:
    """Draws a sample of random entries, or all entries from an amount on.

    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :param body: What to draw.
    :return: The sample; its entries are at ``/entries?show=sample``.
    """
    with api_change(db):
        sample = audits.draw_sample(
            db,
            account_scope(ctx),
            accounting_audit_id,
            ctx.user,
            size=body.size,
            min_amount=body.min_amount,
        )
    db.refresh(sample)
    return _sample_out(sample)


@router.get("/{accounting_audit_id}/entries")
def list_audit_entries_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    accounting_audit_id: uuid.UUID,
    show: Annotated[
        audit_view.AuditShow, Query(description="Which entries of the period")
    ] = audit_view.AuditShow.ALL,
) -> AccountingAuditEntriesOut:
    """Lists the entries of the period by number with their marks.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param accounting_audit_id: The audit.
    :param show: Which entries.
    :return: The page.
    """
    found = audit_view.list_rows(
        db, _load(db, ctx, accounting_audit_id), show, paging.page, paging.per_page
    )
    return AccountingAuditEntriesOut(
        **paging.of(
            found.rows, found.total, lambda row: _entry_out(row.entry, row.mark, row.stale)
        ),
    )


@router.post("/{accounting_audit_id}/entries/{accounting_entry_id}/mark")
def mark_entry_api(
    ctx: ApiAuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    accounting_entry_id: uuid.UUID,
    body: AccountingAuditMarkIn,
) -> AccountingAuditMarkOut | None:
    """Notes what an auditor thinks of an entry; the entry itself does not change.

    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :param accounting_entry_id: A booked entry of the period.
    :param body: State and text.
    :return: The mark, ``null`` when nothing is left of it.
    :raises HTTPException: 403 for an assistant that wants more than to ask, or that asks about an
        entry an auditor has decided on.
    """
    if body.state != AuditMarkState.QUESTION:
        refuse_assistant(ctx, _("Das Abhaken oder Beanstanden einer Buchung"))
    with api_change(db):
        mark = audits.mark_entry(
            db,
            account_scope(ctx),
            accounting_audit_id,
            accounting_entry_id,
            ctx.user,
            body.state,
            body.text,
            body.version,
            seen_digest=body.entry_digest,
            only_ask=ctx.assistant,
        )
    return _mark_out(mark, False) if mark is not None else None


@router.post("/{accounting_audit_id}/entries/{accounting_entry_id}/answer")
def answer_question_api(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    accounting_entry_id: uuid.UUID,
    body: AccountingAuditAnswerIn,
) -> AccountingAuditMarkOut:
    """Answers a question of the auditors.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :param accounting_entry_id: The entry the question is about.
    :param body: The answer.
    :return: The mark, now waiting for the auditors.
    """
    with api_change(db):
        mark = audits.answer_question(
            db,
            account_scope(ctx),
            accounting_audit_id,
            accounting_entry_id,
            ctx.user,
            body.text,
            body.version,
        )
    return _mark_out(mark, audit_view.is_stale(mark))


@router.post("/{accounting_audit_id}/close")
def close_audit_api(
    request: Request,
    ctx: ApiAuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    body: AccountingAuditCloseIn,
) -> AccountingAuditDetailOut:
    """Closes an audit with its report; nobody can change it afterwards.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :param body: Recommendation and findings.
    :return: The closed audit.
    :raises HTTPException: 403 for an assistant, 409 while nothing was checked.
    """
    refuse_assistant(ctx, _("Das Abschließen einer Kassenprüfung"))
    with api_upload(db):
        audit_report.close_audit(
            db,
            request.app.state.settings,
            ctx.group,
            accounting_audit_id,
            ctx.user,
            body.advice,
            body.findings,
            body.version,
        )
    return _detail(db, _load(db, ctx, accounting_audit_id))


@router.get(
    "/{accounting_audit_id}/report",
    response_class=Response,
    responses={200: {"description": "The PDF", "content": {"application/pdf": {}}}},
)
def get_audit_report_api(
    request: Request, ctx: ApiGroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> Response:
    """Sends the report of a closed audit as PDF, or a preview of an open one.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :return: The PDF.
    :raises HTTPException: 409 when the stored file is missing or was changed.
    """
    row = _load(db, ctx, accounting_audit_id)
    enforce(request, "export", str(ctx.user.id))
    with api_change(db):
        content = audit_report.report_pdf(db, request.app.state.settings, ctx.group, row)
    return send_pdf(audit_report.file_name(row), content)


@router.get(
    "/{accounting_audit_id}/receipts",
    response_class=StreamingResponse,
    responses={200: {"description": "The ZIP file", "content": {"application/zip": {}}}},
)
def get_audit_receipts_api(
    request: Request, ctx: ApiGroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> StreamingResponse:
    """Sends all receipts of the period as a ZIP file, with a list of the entries.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_audit_id: The audit.
    :return: The file.
    """
    return receipts_answer(request, ctx, db, _load(db, ctx, accounting_audit_id))
