# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of "Meine Auslagen" below ``/api/v1/g/{slug}/accounting/my-expenses`` (#699).

The API of ``own_expense_routes.py``: a member hands in what they paid for the club, sees where it
stands and changes or deletes it until somebody approves it. Needs ``buchhaltung.auslagen``, not
the right to read the books. The claim of somebody else answers 404. A new claim may bring a
``client_id`` (#706): sent again, because the answer got lost, it is handed in once and answers 200
instead of 201; one of somebody else answers 409 with the code ``client_id_taken``. The module of
the treasurer is ``expenses_api.py``, which shares the models of this one.
"""

import uuid
from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.answers import UPLOADED, file_answer, repeated_answer
from tutti.api.models import (
    BlankText,
    DecimalText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
)
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.config import Settings
from tutti.date_limits import DAY_RULE
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import AccountingExpenseClaim, CostCenterKind, ExpenseStatus
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.access import (
    ApiExpensesAccess,
    account_scope,
    refuse_bank_data,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import api_upload, send_receipt
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/my-expenses", tags=["accounting"])

Amount = Annotated[Decimal, Field(max_digits=10, decimal_places=2, gt=0)]
FormAmount = Annotated[DecimalText, Field(max_digits=10, decimal_places=2, gt=0)]
Iban = Annotated[str, Field(max_length=100)]
ReceiptFile = Annotated[UploadFile, File(description="Receipt: PDF, JPEG or PNG, at most 10 MB")]


# ---- models --------------------------------------------------------------------------------


class ExpenseBaseOut(ResponseModel):
    """What the member and the treasurer both see of an expense claim."""

    id: uuid.UUID
    number: str = Field(description="For example `AL-00017`, also in the purpose of the transfer")
    version: int = Field(description="Send it with a change; another one by now is a 409")
    status: ExpenseStatus
    amount: Decimal
    spent_on: date = Field(description="Day on the receipt")
    purpose: OptionalText
    cost_center_id: uuid.UUID | None = Field(description="Group or project it was for")
    cost_center_name: OptionalText
    donate: bool = Field(description="The member does without the money and donates it")
    iban: str | None = Field(
        description="In full only for the member and for `buchhaltung.buchen`, never for an AI "
        "assistant; `null` when there is none, it was forgotten or the caller may not see it"
    )
    iban_hint: OptionalText = Field(
        description="Masked, for example `DE•• •••• 3000`; `null` without one"
    )
    account_holder: OptionalText = Field(description="`null` for who may not see the bank data")
    has_iban: bool = Field(description="Whether it can go into a payment file")
    filename: str
    content_type: str
    size_bytes: int
    question: OptionalText = Field(description="Last question of the treasurer")
    answer: OptionalText = Field(
        description="Answer of the member to it, `null` while it is missing"
    )
    reason: OptionalText = Field(description="Why it was rejected")
    approved_at: datetime | None
    done_at: datetime | None = Field(description="When it was reimbursed, rejected or donated")
    paid_on: date | None = Field(description="Day of the transfer once it is `reimbursed`")
    created_at: datetime
    updated_at: datetime


class MyExpenseOut(ExpenseBaseOut):
    """An expense claim of the member."""

    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured the claim")
    can_change: bool = Field(description="Until somebody approves it")
    can_delete: bool = Field(description="Until somebody approves it, and once it is rejected")


class MyExpensesOut(PageOut[MyExpenseOut]):
    """One page of the claims of the member, the newest first."""


class ExpenseCenterOut(ResponseModel):
    """A group or project an expense can be for."""

    id: uuid.UUID
    name: str
    kind: CostCenterKind


class ExpenseCentersOut(ResponseModel):
    """What the member can choose; projects they may not see are missing."""

    cost_centers: list[ExpenseCenterOut]


class PayoutDetailsOut(ResponseModel):
    """The bank data the server keeps for the next claim of the member."""

    iban_hint: OptionalText = Field(description="Masked, `null` when nothing is kept")
    account_holder: OptionalText
    updated_at: datetime | None = Field(description="`null` when nothing is kept")


class ExpensePatch(RequestModel):
    """Changes of an expense claim; fields left out stay."""

    version: Omittable[SeenNumber] = Field(None, description="`version` the client saw")
    amount: Omittable[Amount] = None
    spent_on: Omittable[date] = None
    purpose: Omittable[str] = Field(None, min_length=1, max_length=expenses.MAX_PURPOSE)
    cost_center_id: uuid.UUID | None = Field(None, description="`null` empties it")
    donate: Omittable[bool] = None
    iban: Omittable[Iban] = Field(None, description="A claim keeps the one it has")
    account_holder: BlankText = Field(None, max_length=expenses.MAX_HOLDER)


class MyExpensePatch(ExpensePatch):
    """Changes of a claim by the member, and the answer to a question."""

    remember: bool = Field(False, description="Keep IBAN and account holder for the next claim")
    answer: str = Field(
        "",
        max_length=expenses.MAX_TEXT,
        description="Needed while the claim is in `question`; it is `submitted` again then",
    )


# ---- shared --------------------------------------------------------------------------------


def base_values(
    settings: Settings,
    row: expenses.ClaimRow,
    *,
    full_iban: bool,
    bank_data: bool,
    hint: bool = True,
) -> dict[str, Any]:
    """Reads what ``ExpenseBaseOut`` needs.

    :param settings: Settings with the key for the bank data.
    :param row: The claim.
    :param full_iban: Whether the caller may see the whole IBAN.
    :param bank_data: Whether the caller may see the account holder.
    :param hint: Whether the caller may see the masked IBAN.
    :return: The values by name.
    """
    claim = row.claim
    same = (
        "id",
        "status",
        "amount",
        "spent_on",
        "purpose",
        "cost_center_id",
        "donate",
        "filename",
        "content_type",
        "question",
        "answer",
        "reason",
        "approved_at",
        "done_at",
        "created_at",
        "updated_at",
    )
    return {
        **{name: getattr(claim, name) for name in same},
        "number": claim.label,
        "size_bytes": claim.size,
        "version": claim.change_seq,
        "cost_center_name": claim.cost_center.name if claim.cost_center else "",
        "iban": (expenses.iban_of(settings, claim) or None) if full_iban else None,
        "iban_hint": claim.iban_hint if hint else "",
        "account_holder": claim.account_holder if bank_data else "",
        "has_iban": bool(claim.iban_token),
        "paid_on": row.entry.booked_on if row.entry else None,
    }


def patched_values(
    claim: AccountingExpenseClaim, body: ExpensePatch, *, remember: bool = False
) -> expenses.ClaimValues:
    """Applies the changes of a request to the values of a claim.

    :param claim: The claim.
    :param body: The changes.
    :param remember: Whether to keep the bank data for the next claim.
    :return: All values, for ``expenses.change``.
    """
    now = expenses.values_of(claim)
    changes = body.model_dump(
        exclude_unset=True, include=set(ExpensePatch.model_fields) - {"version"}
    )
    return expenses.ClaimValues(**{**now.__dict__, **changes, "remember": remember})


def own_context(ctx: ApiExpensesAccess) -> GroupContext:
    """Lets only members of the group through: an app admin without membership has no own claims.

    :param ctx: Group context with ``buchhaltung.auslagen``.
    :return: The same context.
    :raises HTTPException: 404 without membership.
    """
    if not ctx.is_member:
        raise not_found()
    return ctx


OwnAccess = Annotated[GroupContext, Depends(own_context)]


def load_own(db: Session, ctx: GroupContext, claim_id: uuid.UUID) -> expenses.ClaimRow:
    """Loads a claim of the member.

    :param db: Database session.
    :param ctx: Group context.
    :param claim_id: Id from the path.
    :return: The claim.
    :raises HTTPException: 404 for a claim of somebody else.
    """
    try:
        return expenses.own_claim(db, account_scope(ctx), claim_id, ctx.user.id)
    except UnknownObjectError as error:
        raise not_found() from error


def own_out(
    request: Request, ctx: GroupContext, row: expenses.ClaimRow, hidden: Collection[uuid.UUID]
) -> MyExpenseOut:
    """Builds the answer for the member.

    :param request: Current request.
    :param ctx: Group context.
    :param row: The claim.
    :param hidden: Cost centers whose name the member may not know.
    :return: The answer, with the IBAN unless an assistant asks.
    """
    values = base_values(
        request.app.state.settings, row, full_iban=not ctx.assistant, bank_data=True
    )
    if row.claim.cost_center_id in hidden:
        values["cost_center_name"] = ""
    return MyExpenseOut(
        **values,
        client_id=row.claim.client_id,
        can_change=row.claim.status in expenses.OPEN,
        can_delete=row.claim.status in (*expenses.OPEN, ExpenseStatus.REJECTED),
    )


def own_claim_out(
    request: Request, ctx: GroupContext, db: Session, claim_id: uuid.UUID
) -> MyExpenseOut:
    """Loads a claim of the member and builds the answer.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param claim_id: The claim.
    :return: The answer.
    :raises HTTPException: 404 for a claim of somebody else.
    """
    row = load_own(db, ctx, claim_id)
    return own_out(request, ctx, row, expenses.hidden_centers(db, ctx.user, [row.claim]))


# ---- list, choices, bank data --------------------------------------------------------------


@router.get("")
def list_my_expenses(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    paging: Paging,
) -> MyExpensesOut:
    """Lists the expense claims of the member, the newest first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :return: The page.
    """
    found = expenses.list_claims(
        db, account_scope(ctx), user_id=ctx.user.id, page=paging.page, page_size=paging.per_page
    )
    hidden = expenses.hidden_centers(db, ctx.user, [row.claim for row in found.rows])
    return MyExpensesOut(
        **paging.of(found.rows, found.total, lambda row: own_out(request, ctx, row, hidden)),
    )


@router.get("/cost-centers")
def list_my_expense_centers(ctx: OwnAccess, db: DbSession) -> ExpenseCentersOut:
    """Lists the groups and projects a claim can be for.

    :param ctx: Group context.
    :param db: Database session.
    :return: The choices.
    """
    rows = expenses.center_choices(db, account_scope(ctx), ctx.user)
    return ExpenseCentersOut(
        cost_centers=[ExpenseCenterOut(id=row.id, name=row.name, kind=row.kind) for row in rows]
    )


@router.get("/payout-details")
def get_my_payout_details(ctx: OwnAccess, db: DbSession) -> PayoutDetailsOut:
    """Reads the bank data kept for the next claim, the IBAN masked.

    :param ctx: Group context.
    :param db: Database session.
    :return: The data, empty when nothing is kept.
    """
    kept = expenses.payout_details(db, account_scope(ctx), ctx.user.id)
    return PayoutDetailsOut(
        iban_hint=kept.iban_hint if kept else "",
        account_holder=kept.account_holder if kept else "",
        updated_at=kept.updated_at if kept else None,
    )


@router.delete("/payout-details", status_code=status.HTTP_204_NO_CONTENT)
def forget_my_payout_details(ctx: OwnAccess, db: DbSession) -> Response:
    """Forgets the bank data kept for the next claim; the claims keep theirs.

    :param ctx: Group context.
    :param db: Database session.
    :return: Empty answer, also when nothing was kept.
    """
    with api_change(db):
        expenses.forget_payout_details(db, account_scope(ctx), ctx.user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- hand in, change, delete ---------------------------------------------------------------


@router.post("", status_code=status.HTTP_201_CREATED, responses=repeated_answer(MyExpenseOut))
def add_my_expense(
    request: Request,
    response: Response,
    ctx: OwnAccess,
    db: DbSession,
    file: ReceiptFile,
    amount: Annotated[FormAmount, Form()],
    spent_on: Annotated[date, Form(description=DAY_RULE)],
    purpose: Annotated[str, Form(max_length=expenses.MAX_PURPOSE)],
    cost_center_id: Annotated[uuid.UUID | None, Form()] = None,
    iban: Annotated[Iban, Form(description="Empty takes the one kept for the member")] = "",
    account_holder: Annotated[str, Form(max_length=expenses.MAX_HOLDER)] = "",
    donate: Annotated[bool, Form()] = False,
    remember: Annotated[bool, Form(description="Keep the bank data for the next claim")] = False,
    client_id: Annotated[
        uuid.UUID | None,
        Form(description="Id the app chose when it captured the claim; repeating it is harmless"),
    ] = None,
) -> MyExpenseOut:
    """Hands in a claim with its receipt, once for every ``client_id``.

    :param request: Current request.
    :param response: Answer, 200 instead of 201 for a repeated ``client_id``.
    :param ctx: Group context.
    :param db: Database session.
    :param file: The receipt.
    :param amount: Amount in euros.
    :param spent_on: Day on the receipt.
    :param purpose: What it was for.
    :param cost_center_id: Group or project.
    :param iban: Where the money goes.
    :param account_holder: Whose bank account it is, empty for the member.
    :param donate: Do without the money.
    :param remember: Keep the bank data.
    :param client_id: Id the app chose.
    :return: The claim.
    :raises HTTPException: 409 for a full storage, a server without key for bank data or a
        ``client_id`` of somebody else, 422 for a bad value or file.
    """
    enforce(request, "upload", str(ctx.user.id))
    values = expenses.ClaimValues(
        amount, spent_on, purpose, cost_center_id, iban, account_holder, donate, remember
    )
    with api_upload(db):
        claim = expenses.sent_before(db, account_scope(ctx), ctx.user, client_id)
        if claim is not None:
            response.status_code = status.HTTP_200_OK
        else:
            claim = expenses.submit(
                db,
                request.app.state.settings,
                account_scope(ctx),
                ctx.user,
                values,
                expenses.Upload(file.file, file.filename),
                ctx.user,
                client_id,
            )
    return own_claim_out(request, ctx, db, claim.id)


@router.get("/{accounting_expense_claim_id}")
def get_my_expense(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> MyExpenseOut:
    """Reads a claim of the member.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :return: The claim.
    """
    return own_claim_out(request, ctx, db, accounting_expense_claim_id)


@router.patch("/{accounting_expense_claim_id}")
def patch_my_expense(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    body: MyExpensePatch,
) -> MyExpenseOut:
    """Changes a claim nobody has approved yet, or answers the question about it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :param body: The changes.
    :return: The claim.
    :raises HTTPException: 403 for bank data from an assistant.
    """
    claim = load_own(db, ctx, accounting_expense_claim_id).claim
    refuse_bank_data(ctx, body, claim)
    with api_change(db):
        expenses.change(
            db,
            request.app.state.settings,
            account_scope(ctx),
            claim.id,
            patched_values(claim, body, remember=body.remember),
            member=ctx.user,
            answer=body.answer,
            version=body.version if body.version is not None else claim.change_seq,
        )
    return own_claim_out(request, ctx, db, accounting_expense_claim_id)


@router.delete("/{accounting_expense_claim_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_expense(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> Response:
    """Deletes a claim that is not approved yet, or was rejected, with its receipt.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :return: Empty answer.
    """
    with api_change(db):
        expenses.delete_claim(
            db,
            request.app.state.settings,
            account_scope(ctx),
            accounting_expense_claim_id,
            ctx.user,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{accounting_expense_claim_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_my_expense_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the receipt, answering ``Range`` with 206.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :param download: ``Content-Disposition: attachment`` instead of ``inline``.
    :return: The file.
    """
    return send_receipt(request, load_own(db, ctx, accounting_expense_claim_id).claim, download)


@router.put("/{accounting_expense_claim_id}/file")
def replace_my_expense_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    file: ReceiptFile,
    version: Annotated[SeenNumber | None, Form(description="`version` the client saw")] = None,
) -> MyExpenseOut:
    """Gives a claim nobody has approved yet another receipt; a question stays open.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :param file: The receipt.
    :param version: Change number the client saw.
    :return: The claim.
    :raises HTTPException: As for a new claim.
    """
    enforce(request, "upload", str(ctx.user.id))
    with api_upload(db):
        expenses.replace_receipt(
            db,
            request.app.state.settings,
            account_scope(ctx),
            accounting_expense_claim_id,
            expenses.Upload(file.file, file.filename),
            ctx.user,
            version,
        )
    return own_claim_out(request, ctx, db, accounting_expense_claim_id)
