# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the loans for the app: list, lend, extend, take back, print slip and receipt.

The same rules as the pages: membership via the Bearer token, the permission comes from the kind
of the object, foreign ids answer 404. Errors of a step answer 422 with a German ``detail``, an
object that is lent already (a stock without a free unit, #483) 409. Stocks go out and come back
in parts (``quantity``), lost units are written off (``/write-off``).
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.conditions import Condition, ConditionInput
from tutti.db import DbSession
from tutti.history.anonymous import api_recipient
from tutti.loans.reservations import ReservedError
from tutti.loans.routes import receipt_response, require_some_kind, slip_response
from tutti.loans.service import (
    MAX_QUANTITY,
    AlreadyLentError,
    LoanError,
    LoanRow,
    WriteOffDeniedError,
    extend_loan,
    group_loans,
    is_overdue,
    issue_loan,
    loan_in_group,
    loan_kind_for,
    member_left,
    object_for,
    return_loan,
    write_off_loan,
)
from tutti.loans.slip import MAX_LINES, HandoverLine, open_handover, return_handover
from tutti.models import Loan, RecipientKind

router = APIRouter(prefix="/api/v1/g/{slug}/loans", tags=["loans"])


def group_loan(ctx: ApiGroupAccess, db: DbSession, loan_id: uuid.UUID) -> Loan:
    """Loads the loan from the path before the body is read, so foreign ids answer 404 first.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan from the path.
    :return: The loan of the group.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of its kind.
    """
    loan, _kind = loan_in_group(db, ctx, loan_id)
    return loan


def handover_loan(ctx: ApiGroupAccess, db: DbSession, loan_id: uuid.UUID) -> Loan:
    """Loads the loan a slip was printed for, without locking it: what comes back is locked later.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan from the path.
    :return: The loan of the group.
    :raises HTTPException: See ``group_loan``.
    """
    loan, _kind = loan_in_group(db, ctx, loan_id, lock=False)
    return loan


GroupLoan = Annotated[Loan, Depends(group_loan)]
HandoverLoan = Annotated[Loan, Depends(handover_loan)]


class LoanOut(ResponseModel):
    """A loan of an object."""

    id: uuid.UUID
    kind: str = Field(description="Kind of the object, <module>.<object>, e.g. noten.score_set")
    object_id: uuid.UUID
    object_label: str | None = Field(description="Name of the object; empty once it is deleted")
    recipient_name: str
    recipient_kind: RecipientKind = Field(
        description="member, register (person of the member register) or text (no account)"
    )
    recipient_membership_id: uuid.UUID | None
    recipient_register_person_id: uuid.UUID | None = Field(
        description="Person of the member register the loan went to (#721), also of a member who "
        "has left the group since (#1152); empty otherwise and once the person was erased"
    )
    member_left: bool = Field(description="Went to a member who is no longer in the group")
    recipient_contact: str | None
    issued_on: date
    due_on: date | None
    returned_on: date | None
    overdue: bool
    condition_out: Condition | None = Field(
        description="Condition at issue, a key of the list (new, very_good, good, used, "
        "needs_repair, defective); empty without one"
    )
    condition_in: Condition | None = Field(
        description="Condition at return, a key of the list like condition_out; empty without one"
    )
    note: str | None
    confirmed_at: datetime | None = Field(
        description="When the recipient member confirmed receipt and loan terms in the app (#421), "
        "empty before and for kinds members do not confirm"
    )
    confirmed_terms: str | None = Field(
        description="Text of the loan terms the member confirmed, as it read then; empty without"
    )
    quantity: int = Field(description="Units that went out; 1 for a single object (#483)")
    stock: bool = Field(description="Whether the loan is of a stock, which goes out in parts")
    written_off: bool = Field(
        description="Closed because the units were lost and written off the stock, not returned"
    )


class LoanPage(PageOut[LoanOut]):
    """One page of loans."""


# Units of a loan; the service refuses more than are there (#1233)
Units = Annotated[int, Shown(maximum=MAX_QUANTITY)]


class LoanInput(RequestModel):
    """Lending an object."""

    kind: str = Field(max_length=64, description="Kind of the object, e.g. noten.score_set")
    object_id: uuid.UUID
    recipient: str = Field(
        "",
        max_length=200,
        description="Name; matches exactly one member by display name, otherwise free text. "
        "Required unless register_person_id is given",
    )
    register_person_id: uuid.UUID | None = Field(
        None,
        description="Person of the member register who gets it (#721), e.g. a child without "
        "login; needs the module Mitgliederverwaltung, 422 for a person of another club. "
        "Replaces recipient; a name that exactly one register person has is taken as well",
    )
    contact: str | None = Field(None, max_length=200, description="Only for free-text recipients")
    issued_on: date | None = Field(None, description="Today when empty, not in the future")
    due_on: date | None = None
    condition: ConditionInput = Field(
        None,
        description="Condition at issue: key (good) or German label (Gut) of the list, "
        "case ignored; any other value is refused with 422. Stored and returned as the key",
    )
    note: str | None = Field(None, max_length=2000)
    quantity: Units = Field(
        1, ge=1, description="Units to lend; above 1 only for a stock, at most its free units"
    )
    override_reservation: bool = Field(
        False,
        description="Issue even though a project reserved the object for the period (#453); only "
        "for those who may change the project or the object in the group that reserved it, "
        "otherwise 409",
    )


class ExtendInput(RequestModel):
    """New planned return of an open loan."""

    due_on: date | None = Field(description="Empty for open-ended")
    note: str | None = Field(None, max_length=2000)
    override_reservation: bool = Field(
        False,
        description="Move the return into a period a project reserved the object for (#453); "
        "only for those who may change the project or the object in the group that reserved it, "
        "otherwise 409",
    )


class ReturnInput(RequestModel):
    """Taking an object back."""

    returned_on: date | None = Field(None, description="Today when empty, not in the future")
    condition: ConditionInput = Field(
        None,
        description="Condition at return: key (good) or German label (Gut) of the list, "
        "case ignored; any other value is refused with 422. Stored and returned as the key",
    )
    note: str | None = Field(None, max_length=2000)
    quantity: Units | None = Field(
        None,
        ge=1,
        description="Units that come back, all when empty; fewer leave the rest open on the loan "
        "(#483)",
    )


class WriteOffInput(RequestModel):
    """Writing lost units of a stock off (#483)."""

    quantity: Units | None = Field(
        None, ge=1, description="Lost units, all units of the loan when empty"
    )
    note: str | None = Field(None, max_length=2000)


def loan_out(loan: Loan, label: str | None) -> LoanOut:
    """Describes a loan for the API.

    :param loan: The loan.
    :param label: Name of its object.
    :return: The model.
    """
    return LoanOut(
        id=loan.id,
        kind=loan.kind,
        object_id=loan.object_id,
        object_label=label,
        recipient_name=api_recipient(loan.recipient_name) or loan.recipient_name,
        recipient_kind=loan.recipient_kind,
        recipient_membership_id=loan.recipient_membership_id,
        recipient_register_person_id=loan.recipient_register_person_id,
        member_left=member_left(loan),
        recipient_contact=loan.recipient_contact,
        issued_on=loan.issued_on,
        due_on=loan.due_on,
        returned_on=loan.returned_on,
        overdue=is_overdue(loan),
        condition_out=loan.condition_out,
        condition_in=loan.condition_in,
        note=loan.note,
        confirmed_at=loan.confirmed_at,
        confirmed_terms=loan.confirmed_terms,
        quantity=loan.quantity,
        stock=loan.stock,
        written_off=loan.written_off,
    )


def row_out(row: LoanRow) -> LoanOut:
    """Describes a row of the list.

    :param row: The row.
    :return: The model.
    """
    return loan_out(row.loan, row.target.label if row.target else None)


def _label(db: DbSession, ctx: GroupContext, loan: Loan) -> str | None:
    """Names the object of a loan.

    :param db: Database session.
    :param ctx: Group context.
    :param loan: The loan.
    :return: The label, ``None`` when the object is gone.
    """
    kind = loan_kind_for(ctx, loan.kind)
    target = kind.describe(db, ctx.group.id, [loan.object_id]).get(loan.object_id)
    return target.label if target else None


def _unprocessable(error: LoanError) -> HTTPException:
    """Turns a failed step into the answer of the API.

    :param error: The error.
    :return: 409 for an object lent already or reserved by a project in the period (#453), 422
        otherwise.
    """
    code = (
        status.HTTP_409_CONFLICT
        if isinstance(error, AlreadyLentError | ReservedError)
        else status.HTTP_422_UNPROCESSABLE_CONTENT
    )
    return refusal(code, error)


@router.get("")
def list_loans(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    module: Annotated[str | None, Query(max_length=64, description="Only this module")] = None,
    recipient: Annotated[str | None, Query(max_length=200)] = None,
    overdue: bool = False,
    returned: bool = False,
) -> LoanPage:
    """Lists open loans of the group (or returned ones) over all modules the user may lend from.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param module: Only this module.
    :param recipient: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones, newest first.
    :return: The page and the number of all matching loans.
    """
    require_some_kind(ctx)
    rows, total = group_loans(
        db,
        ctx,
        module=module,
        recipient=recipient,
        overdue=overdue,
        returned=returned,
        limit=paging.per_page,
        offset=paging.offset,
    )
    return LoanPage(**paging.of(rows, total, row_out))


@router.post("", status_code=status.HTTP_201_CREATED)
def create_loan(ctx: ApiGroupAccess, db: DbSession, data: LoanInput) -> LoanOut:
    """Lends an object.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param data: The loan.
    :return: The new loan.
    :raises HTTPException: 404 for objects of other groups, 403 without the permission of the
        kind, 409 when it is lent already or reserved in the period (#453), 422 for wrong values.
    """
    kind = loan_kind_for(ctx, data.kind)
    target = object_for(db, ctx, kind, data.object_id)
    try:
        loan = issue_loan(
            db,
            ctx,
            kind,
            data.object_id,
            recipient=data.recipient,
            register_person_id=data.register_person_id,
            contact=data.contact,
            issued_on=data.issued_on,
            due_on=data.due_on,
            condition=data.condition,
            note=data.note,
            quantity=data.quantity,
            override_reservation=data.override_reservation,
        )
    except LoanError as error:
        db.rollback()
        raise _unprocessable(error) from error
    db.commit()
    return loan_out(loan, target.label)


@router.get("/{loan_id}")
def get_loan(ctx: ApiGroupAccess, db: DbSession, loan: GroupLoan) -> LoanOut:
    """Returns one loan of the group.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Loan from the path, already checked against the group.
    :return: The loan.
    """
    return loan_out(loan, _label(db, ctx, loan))


@router.post("/{loan_id}/extend")
def extend(ctx: ApiGroupAccess, db: DbSession, loan: GroupLoan, data: ExtendInput) -> LoanOut:
    """Changes the planned return of an open loan.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Loan from the path, already checked against the group.
    :param data: New return date.
    :return: The loan.
    :raises HTTPException: 422 when it is returned already or the date is wrong, 409 when the
        new return reaches into a reservation of a project (#453) not overridden.
    """
    try:
        extend_loan(
            db,
            ctx,
            loan,
            due_on=data.due_on,
            note=data.note,
            override_reservation=data.override_reservation,
        )
    except LoanError as error:
        db.rollback()
        raise _unprocessable(error) from error
    db.commit()
    return loan_out(loan, _label(db, ctx, loan))


@router.post("/{loan_id}/return")
def take_back(ctx: ApiGroupAccess, db: DbSession, loan: GroupLoan, data: ReturnInput) -> LoanOut:
    """Takes an object back.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Loan from the path, already checked against the group.
    :param data: Day, state and, for a stock, the quantity of the return.
    :return: The returned loan; after a partial return the new closed loan with the units that
        came back, the rest stays open under the id from the path.
    :raises HTTPException: 422 when it is returned already, the day or the quantity is wrong.
    """
    try:
        back = return_loan(
            db,
            ctx,
            loan,
            returned_on=data.returned_on,
            condition=data.condition,
            note=data.note,
            quantity=data.quantity,
        )
    except LoanError as error:
        db.rollback()
        raise _unprocessable(error) from error
    db.commit()
    return loan_out(back, _label(db, ctx, back))


class HandoverLineInput(RequestModel):
    """One object of a handover to take back, with its own state (#925)."""

    loan_id: uuid.UUID = Field(description="Loan of the object, one of `GET …/handover`")
    condition: ConditionInput = Field(
        None, description="Condition at return, as for `…/return`; empty keeps it unset"
    )
    quantity: Units | None = Field(
        None, ge=1, description="Units that come back, all when empty (stocks only)"
    )


class HandoverReturnInput(RequestModel):
    """Taking back the chosen objects of a handover (#925)."""

    returned_on: date | None = Field(None, description="Today when empty, not in the future")
    note: str | None = Field(
        None, max_length=2000, description="Free text, added to every loan taken back"
    )
    lines: list[HandoverLineInput] = Field(
        min_length=1, max_length=MAX_LINES, description="The objects to take back"
    )


@router.get("/{loan_id}/handover")
def get_handover(ctx: ApiGroupAccess, db: DbSession, loan: HandoverLoan) -> list[LoanOut]:
    """Lists what of a handover is still out (#925), the page the QR code of a slip opens.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: The loan the slip was printed for, open or taken back, already checked against
        the group.
    :return: The loans still open in the handover in the order they were made, empty once
        everything is back.
    """
    return [loan_out(entry, _label(db, ctx, entry)) for entry in open_handover(db, ctx, loan)]


@router.post("/{loan_id}/handover")
def take_back_handover_objects(
    ctx: ApiGroupAccess, db: DbSession, loan: HandoverLoan, data: HandoverReturnInput
) -> list[LoanOut]:
    """Takes back the chosen objects of a handover, each with its own state (#925).

    Only loans still open in the handover count, the others are ignored. Nothing is taken back
    when one return is refused.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: The loan the slip was printed for, already checked against the group.
    :param data: Day, note and the objects with state and units.
    :return: The loans taken back; after a partial return the new closed loan with the units that
        came back.
    :raises HTTPException: 422 when no line names an open loan of the handover, a day, a
        condition or a quantity is wrong.
    """
    try:
        lines = [
            HandoverLine(line.loan_id, condition=line.condition, quantity=line.quantity)
            for line in data.lines
        ]
        taken = return_handover(db, ctx, loan, lines, returned_on=data.returned_on, note=data.note)
    except LoanError as error:
        db.rollback()
        raise _unprocessable(error) from error
    db.commit()
    return [loan_out(entry, _label(db, ctx, entry)) for entry in taken]


@router.post("/{loan_id}/write-off")
def write_off(ctx: ApiGroupAccess, db: DbSession, loan: GroupLoan, data: WriteOffInput) -> LoanOut:
    """Writes lost units of a stock off: closes them and lowers the stock (#483).

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Loan from the path, already checked against the group.
    :param data: Lost units and a note.
    :return: The closed loan; for some units the new closed loan, the rest stays open under the
        id from the path.
    :raises HTTPException: 403 when the user may not change the stock (``may_write_off``),
        422 for a closed loan, a loan of a single object, a wrong quantity or more units than
        the stock has.
    """
    kind = loan_kind_for(ctx, loan.kind)
    try:
        lost = write_off_loan(db, ctx, kind, loan, quantity=data.quantity, note=data.note)
    except WriteOffDeniedError as error:
        db.rollback()
        raise refusal(status.HTTP_403_FORBIDDEN, error) from error
    except LoanError as error:
        db.rollback()
        raise _unprocessable(error) from error
    db.commit()
    return loan_out(lost, _label(db, ctx, lost))


@router.get(
    "/{loan_id}/slip",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The slip as PDF"}},
)
def get_slip(request: Request, ctx: ApiGroupAccess, db: DbSession, loan_id: uuid.UUID) -> Response:
    """Draws the slip of the handover a loan belongs to (#340), printed for the recipient.

    The slip lists every open loan of the same kind that went to the same recipient on the same
    day from the same person, so the parts of a set and items issued by scan stand on one sheet.

    :param request: Current request.
    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan; checked without locking it, the slip only reads.
    :return: The PDF.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the
        kind, 409 for a loan taken back already, 429 above the limit.
    """
    return slip_response(request, ctx, db, loan_id)


@router.get(
    "/{loan_id}/receipt",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The receipt as PDF"}},
)
def get_receipt(
    request: Request, ctx: ApiGroupAccess, db: DbSession, loan_id: uuid.UUID
) -> Response:
    """Draws the receipt of the return a loan belongs to (#423).

    The receipt lists every loan of the same handover that was taken back on the same day by the
    same person, with the state at issue and at return, and the objects of the handover that are
    still out.

    :param request: Current request.
    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan_id: Id of the returned loan; checked without locking it, the receipt only reads.
    :return: The PDF.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the
        kind, 409 for a loan that is still open, 429 above the limit.
    """
    return receipt_response(request, ctx, db, loan_id)
