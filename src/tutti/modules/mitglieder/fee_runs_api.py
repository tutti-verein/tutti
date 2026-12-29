# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the fee runs below ``/api/v1/g/{slug}/register/fee-runs`` (#720).

A run starts as a draft; ``…/preview`` says what it would charge and collect at this moment.
``…/close`` needs the ``fingerprint`` of that preview, so an app never closes something else than
it showed, and a request sent twice is refused the second time. Afterwards ``…/debits`` lists the
direct debits and ``…/file`` sends the file for the bank, the same bytes every time.

All of it needs ``mitglieder.beitraege``. No answer has an IBAN, not even masked; only the file
does. An AI assistant prepares runs but neither closes nor takes back one nor gets the file.
"""

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import refuse_assistant
from tutti.api.answers import XML, file_answer
from tutti.api.models import Omittable, OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    DebitSequence,
    FeeRunStatus,
    PaymentMethod,
    RegisterFeeDebit,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterPerson,
)
from tutti.modules.mitglieder import fee_charges, fee_runs
from tutti.modules.mitglieder.access import ApiRegisterFeesAccess, account_scope
from tutti.modules.mitglieder.fee_entities import entity_names
from tutti.modules.mitglieder.fee_preview import (
    Blocker,
    Caution,
    Item,
    Position,
    Problem,
    Skipped,
    SkippedFee,
    build,
    earliest_collection,
)
from tutti.modules.mitglieder.fees import MAX_AMOUNT, RegisterFeeError
from tutti.modules.mitglieder.fees_api import refuse, service_name

router = APIRouter(prefix="/api/v1/g/{slug}/register/fee-runs", tags=["register"])

# What a request calls the due days, by their columns and form fields (#1285)
REQUEST_NAMES = {"due_from": "starts_on", "due_to": "ends_on"}


@contextmanager
def fee_change(db: Session) -> Iterator[None]:
    """Commits what the block changes and turns a refusal into an answer of the API.

    :param db: Database session of the request.
    :raises HTTPException: 404, 409 or 422 with the message of the service.
    """
    try:
        yield
    except RegisterFeeError as error:
        db.rollback()
        if error.field is not None:
            error.field = REQUEST_NAMES.get(error.field, error.field)
        raise refuse(error) from error
    db.commit()


def send_file(name: str, content: bytes) -> Response:
    """Sends the file for the bank.

    :param name: File name.
    :param content: The XML.
    :return: The download; no cache keeps the bank data in it.
    """
    return Response(
        content,
        media_type=XML,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


# ---- bodies --------------------------------------------------------------------------------


class FeeRunOut(ResponseModel):
    """A fee run."""

    id: uuid.UUID
    title: str
    starts_on: date = Field(description="First due day it charges")
    ends_on: date = Field(description="Last due day it charges")
    collect_on: date = Field(description="Day the bank debits")
    fee_kind_ids: list[uuid.UUID]
    books_id: uuid.UUID = Field(
        description="Books of the legal entity it collects for, for the club itself the id of the "
        "account"
    )
    legal_entity: str = Field(description="Name of that legal entity")
    status: FeeRunStatus = Field(description="`draft`, `closed` or `cancelled`")
    reference: str | None = Field(description="Message id of the file, `null` for a draft")
    charge_count: int | None = Field(description="Number of charges, `null` for a draft")
    charge_total: Decimal | None = Field(description="Sum of the charges in euros")
    debit_count: int | None = Field(description="Number of direct debits, `null` for a draft")
    debit_total: Decimal | None = Field(description="Sum of the direct debits in euros")
    has_file: bool = Field(description="Whether `…/file` has a file for the bank")
    created_at: datetime
    closed_at: datetime | None
    cancelled_at: datetime | None


class FeeRunsOut(PageOut[FeeRunOut]):
    """A page of the fee runs of the club, the newest first."""


class FeeRunIn(RequestModel):
    """A fee run to prepare."""

    title: str = Field(min_length=1, max_length=fee_runs.MAX_TITLE)
    starts_on: date | None = Field(
        None, description="First due day, 1 January of the year of `ends_on` when left out"
    )
    ends_on: date = Field(description="Last due day")
    collect_on: date = Field(
        description="A day banks work, at least two such days ahead and not before `ends_on`"
    )
    fee_kind_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=200, description="All of the same legal entity"
    )


class FeeRunPatch(RequestModel):
    """Changes of a draft; fields left out stay."""

    title: Omittable[str] = Field(None, min_length=1, max_length=fee_runs.MAX_TITLE)
    starts_on: Omittable[date] = None
    ends_on: Omittable[date] = None
    collect_on: Omittable[date] = None
    fee_kind_ids: Omittable[list[uuid.UUID]] = Field(None, min_length=1, max_length=200)


class FeeTotalsOut(ResponseModel):
    """Number and sum of positions."""

    count: int
    amount: Decimal


class FeeItemOut(ResponseModel):
    """A charge of a position."""

    person_id: uuid.UUID | None = Field(description="Who the fee is for")
    person_name: str
    title: str = Field(description="Name of the fee kind, or what is charged")
    fee_kind_id: uuid.UUID | None = Field(description="`null` for the fee of a returned debit")
    starts_on: date | None = Field(description="First day of the period it is for")
    ends_on: date | None = Field(description="Last day of that period")
    due_on: date
    amount: Decimal
    fee_charge_id: uuid.UUID | None = Field(
        description="The open charge of an earlier run that is collected now, `null` for a new one"
    )
    other_kind: OptionalText = Field(
        description="Another kind already charged for the same period and no longer assigned"
    )


class FeePositionOut(ResponseModel):
    """What one payer owes in a run."""

    payer_person_id: uuid.UUID
    payer_name: str
    payer_number: str = Field(description="Member number")
    amount: Decimal
    method: PaymentMethod
    debited: bool = Field(description="Whether the run collects it by direct debit")
    sequence: DebitSequence | None = Field(
        description="`first` for the first debit of a mandate, `null` without a debit"
    )
    excluded: bool = Field(description="Taken out of the run by hand")
    problems: list[Problem] = Field(description="Why nothing is debited, the charges stay open")
    items: list[FeeItemOut]


class SkippedFeeOut(ResponseModel):
    """An assigned fee the run does not charge."""

    person_id: uuid.UUID
    person_name: str
    title: str
    due_on: date
    reason: Skipped
    payer_name: str = Field(description="Who would pay")
    charged_to: str | None = Field(
        description="With `other_family`: who pays for part of the connected families already"
    )


class FeeRunPreviewOut(ResponseModel):
    """What a draft would charge and collect now."""

    fingerprint: str = Field(description="Send it with `…/close`")
    earliest_collect_on: date = Field(description="First day the bank could debit")
    blockers: list[Blocker] = Field(description="Why it cannot be closed, empty when it can")
    warnings: list[Caution] = Field(
        description="What has to be confirmed with `…/close`: `creditor_id_changed` asks for "
        "`confirm_creditor_id`"
    )
    debits: FeeTotalsOut = Field(description="What is collected by direct debit")
    others: FeeTotalsOut = Field(description="What stays open until it is paid otherwise")
    positions: list[FeePositionOut]
    skipped: list[SkippedFeeOut]


class FeeRunCloseIn(RequestModel):
    """Closes a run."""

    fingerprint: str = Field(
        min_length=1, max_length=64, description="`fingerprint` of the preview that was shown"
    )
    confirm_creditor_id: bool = Field(
        False,
        description="The mandates also hold for the new creditor identifier; without it `409 "
        "creditor_id_changed` when the preview warns of it",
    )


class FeeRunCancelIn(RequestModel):
    """Takes a run back."""

    confirm_not_collected: bool = Field(
        False,
        description="The bank did not collect the money; without it `409 collection_due` from "
        "`collect_on` on",
    )


class FeeDebitOut(ResponseModel):
    """A direct debit of a closed run."""

    id: uuid.UUID
    payer_person_id: uuid.UUID | None = Field(description="`null` once the person was deleted")
    payer_name: str
    payer_number: str
    amount: Decimal
    sequence: DebitSequence
    mandate_reference: str
    end_to_end_id: str = Field(description="Reference of the debit on the statement")
    purpose: str
    returned_on: date | None = Field(description="Day the bank gave the money back")
    return_reason: OptionalText
    return_fee: Decimal | None = Field(description="What the bank charged the club for it")


class FeeDebitReturnIn(RequestModel):
    """The bank gave a direct debit back."""

    returned_on: date
    reason: str = Field("", max_length=fee_charges.MAX_REASON)
    fee: Decimal | None = Field(
        None, ge=0, le=MAX_AMOUNT, decimal_places=2, description="What the bank charged the club"
    )
    charge_fee: bool = Field(False, description="Whether the payer owes that fee")
    collect_again: bool = Field(False, description="Whether the next run tries again")
    confirm_refused: bool = Field(
        False,
        description="The bank refused the debit and will not carry it out; without it `409 "
        "collection_ahead` before `collect_on`",
    )


# ---- answers -------------------------------------------------------------------------------


def runs_out(db: Session, runs: list[RegisterFeeRun]) -> list[FeeRunOut]:
    """Builds the answers for runs.

    :param db: Database session.
    :param runs: The runs, all of one club.
    :return: One each, in the same order.
    """
    ids = [run.id for run in runs]
    kinds, files = fee_runs.run_kinds(db, ids), fee_runs.runs_with_file(db, ids)
    names = entity_names(db, runs[0].account_id) if runs else {}
    return [_run_out(names, run, kinds[run.id], run.id in files) for run in runs]


def _run_out(
    names: Mapping[uuid.UUID, str],
    run: RegisterFeeRun,
    kinds: list[RegisterFeeKind],
    has_file: bool,
) -> FeeRunOut:
    """Builds the answer for a run.

    :param names: Names of the legal entities by their books.
    :param run: The run.
    :param kinds: Its fee kinds.
    :param has_file: Whether there is a file for the bank.
    :return: The answer; a draft has no figures yet.
    """
    draft = run.status == FeeRunStatus.DRAFT
    return FeeRunOut(
        id=run.id,
        title=run.title,
        starts_on=run.due_from,
        ends_on=run.due_to,
        collect_on=run.collect_on,
        fee_kind_ids=[kind.id for kind in kinds],
        books_id=run.books_id,
        legal_entity=names[run.books_id],
        status=run.status,
        reference=run.reference,
        charge_count=None if draft else run.charge_count,
        charge_total=None if draft else run.charge_total,
        debit_count=None if draft else run.debit_count,
        debit_total=None if draft else run.debit_total,
        has_file=has_file,
        created_at=run.created_at,
        closed_at=run.closed_at,
        cancelled_at=run.cancelled_at,
    )


def _name(person: RegisterPerson | None, item: Item) -> str:
    """Names who a charge is for.

    :param person: The person, ``None`` once they were deleted.
    :param item: The charge.
    :return: The name.
    """
    if person is not None:
        return service_name(person)
    return item.charge.person_name if item.charge else ""


def _position_out(position: Position) -> FeePositionOut:
    """Builds the answer for a position of the preview.

    :param position: The position.
    :return: The answer.
    """
    return FeePositionOut(
        payer_person_id=position.payer.id,
        payer_name=service_name(position.payer),
        payer_number=position.payer.member_number,
        amount=position.amount,
        method=position.method,
        debited=position.debited,
        sequence=position.sequence,
        excluded=position.excluded,
        problems=list(position.problems),
        items=[
            FeeItemOut(
                person_id=item.person.id if item.person else None,
                person_name=_name(item.person, item),
                title=item.title,
                fee_kind_id=item.kind_id,
                starts_on=item.period.first if item.period else None,
                ends_on=item.period.last if item.period else None,
                due_on=item.due_on,
                amount=item.amount,
                fee_charge_id=item.charge.id if item.charge else None,
                other_kind=item.other_kind,
            )
            for item in position.items
        ],
    )


def _skipped_out(fee: SkippedFee) -> SkippedFeeOut:
    """Builds the answer for a fee that is left out.

    :param fee: The fee.
    :return: The answer.
    """
    return SkippedFeeOut(
        person_id=fee.person.id,
        person_name=service_name(fee.person),
        title=fee.title,
        due_on=fee.due_on,
        reason=fee.reason,
        payer_name=service_name(fee.payer),
        charged_to=fee.charged_to or None,
    )


def debit_out(debit: RegisterFeeDebit) -> FeeDebitOut:
    """Builds the answer for a direct debit.

    :param debit: The debit.
    :return: The answer.
    """
    return FeeDebitOut(
        id=debit.id,
        payer_person_id=debit.payer_person_id,
        payer_name=debit.payer_name,
        payer_number=debit.payer_number,
        amount=debit.amount,
        sequence=debit.sequence,
        mandate_reference=debit.mandate_reference,
        end_to_end_id=debit.end_to_end_id,
        purpose=debit.purpose,
        returned_on=debit.returned_on,
        return_reason=debit.return_reason,
        return_fee=debit.return_fee,
    )


def load_run(db: Session, ctx: ApiRegisterFeesAccess, run_id: uuid.UUID) -> RegisterFeeRun:
    """Loads a run of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param run_id: Id from the path.
    :return: The run.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return fee_runs.find_run(db, account_scope(ctx), run_id)
    except RegisterFeeError as error:
        raise refuse(error) from error


# ---- routes --------------------------------------------------------------------------------


@router.get("", response_model=FeeRunsOut)
def list_fee_runs(ctx: ApiRegisterFeesAccess, db: DbSession, paging: Paging) -> FeeRunsOut:
    """Lists the fee runs of the club, the newest first.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param paging: The page.
    :return: The runs.
    """
    rows, total = fee_runs.list_runs(db, account_scope(ctx), paging.per_page, paging.offset)
    return FeeRunsOut(**paging.of(runs_out(db, rows), total))


@router.post("", response_model=FeeRunOut, status_code=status.HTTP_201_CREATED)
def create_fee_run(ctx: ApiRegisterFeesAccess, db: DbSession, body: FeeRunIn) -> FeeRunOut:
    """Prepares a fee run; nothing is charged before it is closed.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param body: Name, days and fee kinds.
    :return: The draft.
    :raises HTTPException: 404 for a fee kind of another club, 422 for a wrong day.
    """
    with fee_change(db):
        run = fee_runs.create_run(
            db,
            ctx,
            fee_runs.RunFields(
                body.title, body.starts_on, body.ends_on, body.collect_on, body.fee_kind_ids
            ),
        )
    return runs_out(db, [run])[0]


@router.get("/{fee_run_id}", response_model=FeeRunOut)
def get_fee_run(ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID) -> FeeRunOut:
    """Reads a fee run.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :return: The run.
    :raises HTTPException: 404 for a run of another club.
    """
    return runs_out(db, [load_run(db, ctx, fee_run_id)])[0]


@router.patch("/{fee_run_id}", response_model=FeeRunOut)
def update_fee_run(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID, body: FeeRunPatch
) -> FeeRunOut:
    """Changes a draft.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param body: The changes.
    :return: The draft.
    :raises HTTPException: 404, 409 once it is closed, 422 for a wrong day.
    """
    with fee_change(db):
        run = fee_runs.update_run(
            db,
            account_scope(ctx),
            fee_run_id,
            fee_runs.RunFields(
                body.title, body.starts_on, body.ends_on, body.collect_on, body.fee_kind_ids
            ),
        )
    return runs_out(db, [run])[0]


@router.delete("/{fee_run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_fee_run(ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID) -> Response:
    """Deletes a draft; a closed run stays as a record.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :return: Empty answer.
    :raises HTTPException: 404, 409 once it is closed.
    """
    with fee_change(db):
        fee_runs.delete_run(db, account_scope(ctx), fee_run_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{fee_run_id}/preview", response_model=FeeRunPreviewOut)
def preview_fee_run(
    request: Request, ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> FeeRunPreviewOut:
    """Works out what a draft would charge and collect now.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :return: The positions by payer, what is left out and what stands in the way.
    :raises HTTPException: 404, 409 once it is closed.
    """
    run = load_run(db, ctx, fee_run_id)
    if run.status != FeeRunStatus.DRAFT:
        raise refuse(fee_runs.closed_error())
    preview = build(db, request.app.state.settings, run)
    return FeeRunPreviewOut(
        fingerprint=preview.fingerprint,
        earliest_collect_on=earliest_collection(),
        blockers=list(preview.blockers),
        warnings=list(preview.warnings),
        debits=FeeTotalsOut(**vars(preview.debits)),
        others=FeeTotalsOut(**vars(preview.others)),
        positions=[_position_out(each) for each in preview.positions],
        skipped=[_skipped_out(each) for each in preview.skipped],
    )


@router.put("/{fee_run_id}/exclusions/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def exclude_from_fee_run(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID, person_id: uuid.UUID
) -> Response:
    """Takes a payer out of a draft: the run neither charges nor collects anything of theirs.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param person_id: The payer.
    :return: Empty answer.
    :raises HTTPException: 404, 409 once it is closed.
    """
    with fee_change(db):
        fee_runs.set_excluded(db, account_scope(ctx), fee_run_id, person_id, True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{fee_run_id}/exclusions/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def include_in_fee_run(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID, person_id: uuid.UUID
) -> Response:
    """Takes a payer back into a draft.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param person_id: The payer.
    :return: Empty answer.
    :raises HTTPException: 404, 409 once it is closed.
    """
    with fee_change(db):
        fee_runs.set_excluded(db, account_scope(ctx), fee_run_id, person_id, False)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{fee_run_id}/close", response_model=FeeRunOut)
def close_fee_run(
    request: Request,
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    body: FeeRunCloseIn,
) -> FeeRunOut:
    """Closes a run for good: charges the fees and makes the file for the bank.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param body: Fingerprint of the preview and what was confirmed.
    :return: The run.
    :raises HTTPException: 403 for an AI assistant, 404, 409 when it is closed, when something
        changed since the preview, stands in the way or needs to be confirmed.
    """
    refuse_assistant(ctx, _("Das Abschließen eines Beitragslaufs"))
    with fee_change(db):
        run = fee_runs.close_run(
            db,
            request.app.state.settings,
            ctx,
            fee_run_id,
            body.fingerprint,
            confirm_creditor_id=body.confirm_creditor_id,
        )
    return runs_out(db, [run])[0]


@router.post("/{fee_run_id}/cancel", response_model=FeeRunOut)
def cancel_fee_run(
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    body: FeeRunCancelIn | None = None,
) -> FeeRunOut:
    """Takes back a closed run whose file the bank did not carry out.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param body: Needed from the day of the debit on, to confirm that nothing was collected.
    :return: The run, ``cancelled``.
    :raises HTTPException: 403 for an AI assistant, 404, 409 when it is not closed, the bank did
        carry it out or the confirmation is missing.
    """
    refuse_assistant(ctx, _("Das Zurücknehmen eines Beitragslaufs"))
    with fee_change(db):
        run = fee_runs.cancel_run(
            db,
            ctx,
            fee_run_id,
            confirm_not_collected=body is not None and body.confirm_not_collected,
        )
    return runs_out(db, [run])[0]


@router.get("/{fee_run_id}/file", response_class=Response, responses=file_answer(XML))
def get_fee_run_file(
    request: Request, ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> Response:
    """Sends the ``pain.008.001.08`` file; the look at the bank data is logged for every payer.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of a closed run.
    :return: The file, the same one every time.
    :raises HTTPException: 403 for an AI assistant, 404, 409 for a run without a file.
    """
    refuse_assistant(ctx, _("Das Herunterladen einer Lastschriftdatei"))
    with fee_change(db):
        name, content = fee_runs.run_file(db, request.app.state.settings, ctx, fee_run_id)
    return send_file(name, content)


@router.get("/{fee_run_id}/debits", response_model=list[FeeDebitOut])
def list_fee_debits(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> list[FeeDebitOut]:
    """Lists the direct debits of a run, by name of the payer.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :return: The debits, none for a draft.
    :raises HTTPException: 404 for a run of another club.
    """
    run = load_run(db, ctx, fee_run_id)
    return [debit_out(each) for each in fee_runs.run_debits(db, run)]


@router.post("/{fee_run_id}/debits/{fee_debit_id}/return", response_model=FeeDebitOut)
def return_fee_debit(
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    fee_debit_id: uuid.UUID,
    body: FeeDebitReturnIn,
) -> FeeDebitOut:
    """Writes down that the bank gave a direct debit back; its charges are open again.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_run_id: Id of the run.
    :param fee_debit_id: Id of the debit.
    :param body: Day, reason and fee of the bank.
    :return: The debit.
    :raises HTTPException: 404, 409 when it came back already or the day of the debit is still
        ahead and nobody confirmed that the bank refused it, 422 for a wrong day.
    """
    with fee_change(db):
        debit = fee_charges.return_debit(
            db,
            ctx,
            load_run(db, ctx, fee_run_id),
            fee_debit_id,
            fee_charges.ReturnedDebit(
                body.returned_on,
                body.reason,
                body.fee,
                body.charge_fee,
                body.collect_again,
                body.confirm_refused,
            ),
        )
    return debit_out(debit)
