# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for issuing inventory items (#209): issue, take back, extend, list.

Thin routes over the loans of the core (``tutti.loans.service``) with the paths of the module, so
the app works with items instead of loan kinds. The item comes from the path through
``item_for_group`` (own or shared, foreign ids answer 404 before the body is read); issuing needs
``inventar.ausgeben`` and, for a shared item, a grant at the level "issue" or "write". A loan
belongs to the group that issued the item, only that group lists it and takes the item back.
With ``with_parts`` the parts of a set (#211) go out and come back with their main item, each
with a loan of its own. A stock (#483) goes out and comes back with ``quantity``, lost units are
written off (``/write-off``). A project may have reserved the item for a period (#453): issuing
then answers 409 naming project and period unless ``override_reservation`` is set by somebody who
may; ``/items/{id}/reservations`` lists and cancels the reservations.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.api.paging import Paging
from tutti.clock import today
from tutti.conditions import ConditionInput
from tutti.db import DbSession
from tutti.i18n import _
from tutti.loans.api import (
    ExtendInput,
    LoanOut,
    LoanPage,
    ReturnInput,
    Units,
    WriteOffInput,
    loan_out,
    row_out,
)
from tutti.loans.kinds import LoanKind
from tutti.loans.reservations import ReservationLine, ReservedError, object_lines
from tutti.loans.reservations import cancel as cancel_reservation
from tutti.loans.service import (
    AlreadyLentError,
    LoanError,
    WriteOffDeniedError,
    extend_loan,
    group_loans,
    issue_companions,
    issue_loan,
    loan_kind_for,
    lock_returning,
    return_companions,
    return_loan,
    write_off_loan,
)
from tutti.models import Loan
from tutti.modules.inventar.access import ISSUE
from tutti.modules.inventar.items_api import ItemByPath
from tutti.modules.inventar.loans import LOAN_KIND, NO_ISSUE_GRANT, label_of
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import allowed_permissions, item_for_group

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class IssueInput(RequestModel):
    """Issuing an item."""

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
    due_on: date | None = Field(None, description="Planned return, empty for open-ended")
    condition: ConditionInput = Field(
        None,
        description="Condition at issue: key (good) or German label (Gut) of the list, case "
        "ignored; any other value is refused with 422. Stored and returned as the key",
    )
    note: str | None = Field(None, max_length=2000)
    with_parts: bool = Field(
        False,
        description="Issue the parts of the set too (#211), each with its own loan; parts "
        "that cannot go out are named in `skipped`",
    )
    quantity: Units = Field(
        1,
        ge=1,
        description="Units to issue (#483); above 1 only for a stock, at most its free units",
    )
    override_reservation: bool = Field(
        False,
        description="Issue even though a project reserved the object for the period (#453); only "
        "for those who may change the project or the object in the group that reserved it, "
        "otherwise 409",
    )


class ItemReturnInput(ReturnInput):
    """Taking an issued item back."""

    with_parts: bool = Field(
        False,
        description="Take back the parts of the set that are still out with the same recipient "
        "(#211), on the same day",
    )


class ItemLoanOut(LoanOut):
    """A loan of an item, with the loans of its parts issued or taken back with it."""

    parts: list[LoanOut] = Field(
        default_factory=list,
        description="Loans of the parts issued or taken back in the same request (#211)",
    )
    skipped: list[str] = Field(
        default_factory=list,
        description="Parts that could not go out, each with the German reason",
    )


def item_kind(ctx: GroupContext) -> LoanKind:
    """Returns the loan kind of items, checking the permission to issue.

    :param ctx: Group context of the request.
    :return: The kind.
    :raises HTTPException: 403 without ``inventar.ausgeben``.
    """
    return loan_kind_for(ctx, ITEM_LOAN_KIND)


def item_loan(ctx: ApiGroupAccess, db: DbSession, item_loan_id: uuid.UUID) -> Loan:
    """Loads a loan of an item the group made, before the body is read.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item_loan_id: Id of the loan from the path (its own name, so the route sweep
        tests it with a loan of an item).
    :return: The loan.
    :raises HTTPException: 404 for loans of other groups or of other kinds, 403 without
        ``inventar.ausgeben``.
    """
    # Locked like in the core, so two returns at once cannot both pass
    return _find_loan(ctx, db, item_loan_id, lock=True)


def returned_item_loan(ctx: ApiGroupAccess, db: DbSession, item_loan_id: uuid.UUID) -> Loan:
    """Loads the loan of a return without a lock: with its parts it is locked later, in one go.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item_loan_id: Id of the loan from the path.
    :return: The loan.
    :raises HTTPException: See ``item_loan``.
    """
    return _find_loan(ctx, db, item_loan_id, lock=False)


def _find_loan(ctx: GroupContext, db: Session, loan_id: uuid.UUID, *, lock: bool) -> Loan:
    """Does the work of ``item_loan`` and ``returned_item_loan``.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :param lock: Whether to lock it, and to read it again if it is loaded already.
    :return: The loan.
    :raises HTTPException: See ``item_loan``.
    """
    query = select(Loan).where(
        Loan.id == loan_id, Loan.group_id == ctx.group.id, Loan.kind == ITEM_LOAN_KIND
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    # The kind first: a loan of another kind answers 404, whatever the permissions for it
    loan = db.scalar(query)
    if loan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    item_kind(ctx)
    return loan


ItemLoan = Annotated[Loan, Depends(item_loan)]
ReturnedItemLoan = Annotated[Loan, Depends(returned_item_loan)]


def _failed(error: LoanError) -> HTTPException:
    """Turns a failed step into the answer of the API.

    :param error: The error.
    :return: 409 for an item issued already or reserved by a project in the period (#453), 422
        otherwise.
    """
    code = (
        status.HTTP_409_CONFLICT
        if isinstance(error, AlreadyLentError | ReservedError)
        else status.HTTP_422_UNPROCESSABLE_CONTENT
    )
    return refusal(code, error)


def _label(db: DbSession, ctx: GroupContext, loan: Loan) -> str | None:
    """Names the item of a loan.

    :param db: Database session.
    :param ctx: Group context.
    :param loan: The loan.
    :return: Number and name, ``None`` when the group no longer sees the item.
    """
    try:
        return label_of(item_for_group(db, ctx.group, loan.object_id).item)
    except LookupError:
        return None


@router.get("/loans")
def list_item_loans(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    recipient: Annotated[str | None, Query(max_length=200)] = None,
    overdue: bool = False,
    returned: bool = False,
) -> LoanPage:
    """Lists the items the group has issued (or got back), by return date.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param recipient: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones, newest first.
    :return: The page and the number of all matching loans.
    :raises HTTPException: 403 without ``inventar.ausgeben``.
    """
    item_kind(ctx)
    rows, total = group_loans(
        db,
        ctx,
        module="inventar",
        recipient=recipient,
        overdue=overdue and not returned,
        returned=returned,
        limit=paging.per_page,
        offset=paging.offset,
    )
    return LoanPage(**paging.of(rows, total, row_out))


def loans_out(db: DbSession, ctx: GroupContext, loans: list[Loan]) -> list[LoanOut]:
    """Turns the loans of parts into their JSON form.

    :param db: Database session.
    :param ctx: Group context.
    :param loans: Loans of parts.
    :return: Response models.
    """
    return [loan_out(loan, _label(db, ctx, loan)) for loan in loans]


@router.post("/items/{item_id}/loans", status_code=status.HTTP_201_CREATED)
def post_item_loan(
    data: IssueInput, ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath
) -> ItemLoanOut:
    """Issues an item, or units of a stock, to a member or a person without account.

    :param data: Recipient, dates, state and note.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: The new loan, with the loans of the parts and those skipped.
    :raises HTTPException: 403 without ``inventar.ausgeben`` or without a grant to issue, 409
        when the item is issued already (a stock without a free unit) or a project reserved it in
        the period (#453), 422 for a retired item, a
        quantity above the free units (above 1 for a single item) or wrong dates.
    """
    kind = item_kind(ctx)
    if ISSUE not in allowed_permissions(visible, ctx.permissions):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(NO_ISSUE_GRANT))
    try:
        loan = issue_loan(
            db,
            ctx,
            kind,
            visible.item.id,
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
        raise _failed(error) from error
    parts, skipped = (
        issue_companions(db, ctx, kind, loan, override_reservation=data.override_reservation)
        if data.with_parts
        else ([], [])
    )
    db.commit()
    return ItemLoanOut(
        **loan_out(loan, label_of(visible.item)).model_dump(),
        parts=loans_out(db, ctx, parts),
        skipped=skipped,
    )


@router.post("/loans/{item_loan_id}/return")
def post_item_return(
    data: ItemReturnInput, ctx: ApiGroupAccess, db: DbSession, loan: ReturnedItemLoan
) -> ItemLoanOut:
    """Takes an issued item back, with the parts still out with the same recipient if asked.

    :param data: Day, state and, for a stock, the units of the return.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan: Loan from the path, made by this group.
    :return: The closed loan, with the loans of the parts taken back; after a partial return of
        a stock the new closed loan with the units that came back, the rest stays open under the
        id from the path.
    :raises HTTPException: 422 when it is returned already, the day lies before the issue or the
        quantity does not fit.
    """
    if data.with_parts:
        lock_returning(db, ctx, item_kind(ctx), [loan], with_companions=True)
    loan = _find_loan(ctx, db, loan.id, lock=True)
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
        raise _failed(error) from error
    parts = return_companions(db, ctx, item_kind(ctx), back) if data.with_parts else []
    db.commit()
    return ItemLoanOut(
        **loan_out(back, _label(db, ctx, back)).model_dump(), parts=loans_out(db, ctx, parts)
    )


@router.post("/loans/{item_loan_id}/write-off")
def post_item_write_off(
    data: WriteOffInput, ctx: ApiGroupAccess, db: DbSession, loan: ItemLoan
) -> LoanOut:
    """Writes lost units of a stock off: closes them on the loan and lowers the stock (#483).

    :param data: Lost units (all units of the loan when empty) and a note.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan: Loan from the path, made by this group.
    :return: The closed loan; for some units the new closed loan, the rest stays open under the
        id from the path.
    :raises HTTPException: 403 when the user may not change the stock (``may_write_off``),
        422 for a closed loan, a loan of a single item, a wrong quantity or more units than the
        stock has.
    """
    try:
        lost = write_off_loan(db, ctx, item_kind(ctx), loan, quantity=data.quantity, note=data.note)
    except WriteOffDeniedError as error:
        db.rollback()
        raise refusal(status.HTTP_403_FORBIDDEN, error) from error
    except LoanError as error:
        db.rollback()
        raise _failed(error) from error
    db.commit()
    return loan_out(lost, _label(db, ctx, lost))


@router.post("/loans/{item_loan_id}/extend")
def post_item_extend(
    data: ExtendInput, ctx: ApiGroupAccess, db: DbSession, loan: ItemLoan
) -> LoanOut:
    """Changes the planned return of an issued item.

    :param data: New return date, empty for open-ended.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan: Loan from the path, made by this group.
    :return: The loan.
    :raises HTTPException: 422 when it is returned already or the date lies before the issue,
        409 when the new return reaches into a reservation of a project (#453) not overridden.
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
        raise _failed(error) from error
    db.commit()
    return loan_out(loan, _label(db, ctx, loan))


class ItemReservationOut(ResponseModel):
    """A reservation of a project for an item (#453): in its period the item does not go out."""

    id: uuid.UUID
    starts_on: date
    ends_on: date
    quantity: int = Field(description="Units reserved, 1 for a single item")
    project_id: uuid.UUID | None = Field(
        description="Project that reserved it; empty for a reservation of another group or "
        "without the read permission of the organisation"
    )
    project_name: str | None = Field(
        description="Its name, empty under the same conditions as project_id"
    )
    text: str = Field(description="German line naming project (where allowed) and period")
    may_cancel: bool = Field(
        description="Whether the user may cancel it or issue despite it (inventar.schreiben or "
        "organisation.schreiben, in the group that reserved it)"
    )


def reservation_out(line: ReservationLine) -> ItemReservationOut:
    """Turns a reservation of an item into its JSON form.

    :param line: The reservation as the page of the item shows it.
    :return: The response model; the project only where the page would link it.
    """
    item = line.held.reservation
    project_id = item.owner_id if line.url else None
    return ItemReservationOut(
        id=item.id,
        starts_on=item.starts_on,
        ends_on=item.ends_on,
        quantity=item.quantity,
        project_id=project_id,
        project_name=item.title if line.url else None,
        text=line.text,
        may_cancel=line.may_cancel,
    )


@router.get("/items/{item_id}/reservations")
def list_item_reservations(
    ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath
) -> list[ItemReservationOut]:
    """Lists the reservations of projects for an item that are not over yet (#453).

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: Reservations by first day.
    """
    return [
        reservation_out(line) for line in object_lines(db, ctx, LOAN_KIND, visible.item.id, today())
    ]


@router.delete(
    "/items/{item_id}/reservations/{reservation_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_item_reservation(
    ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath, reservation_id: uuid.UUID
) -> None:
    """Cancels a reservation of a project for an item, from the side of the inventory (#453).

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :param reservation_id: The reservation.
    :raises HTTPException: 404 for a reservation the item does not have in this group, 403
        without ``inventar.schreiben`` or ``organisation.schreiben``.
    """
    try:
        cancel_reservation(db, ctx, LOAN_KIND, visible.item.id, reservation_id, today())
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PermissionError as error:
        raise refusal(status.HTTP_403_FORBIDDEN, error) from error
    db.commit()
