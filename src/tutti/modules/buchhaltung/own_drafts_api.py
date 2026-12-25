# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the drafts of "Meine Auslagen" below ``…/accounting/my-expenses/drafts`` (#707).

The API of ``own_draft_routes.py``: a member, their app or their assistant keeps a claim that misses
something, also the receipt, and hands it in later. Only the member reaches their drafts, those of
somebody else answer 404. The router comes before the one of ``own_expenses_api.py``, which would
take ``drafts`` for the id of a claim.
"""

import uuid
from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Form, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.answers import UPLOADED, file_answer, repeated_answer
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.api.versions import SeenNumber
from tutti.clock import to_local
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import AccountingExpenseDraft
from tutti.modules.buchhaltung import expense_drafts, expenses
from tutti.modules.buchhaltung.access import account_scope, refuse_bank_data
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import api_upload, send_receipt
from tutti.modules.buchhaltung.own_expenses_api import (
    Amount,
    Iban,
    MyExpenseOut,
    OwnAccess,
    ReceiptFile,
    own_claim_out,
)
from tutti.modules.buchhaltung.setup import lock_books
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/my-expenses/drafts", tags=["accounting"])


# ---- models --------------------------------------------------------------------------------


class MyExpenseDraftOut(ResponseModel):
    """A claim of the member that is not handed in yet."""

    id: uuid.UUID
    version: int = Field(description="Send it with a change; another one by now is a 409")
    amount: Decimal | None
    spent_on: date | None = Field(description="Day on the receipt")
    purpose: OptionalText
    cost_center_id: uuid.UUID | None = Field(description="Group or project it was for")
    cost_center_name: OptionalText
    donate: bool = Field(description="The member does without the money and donates it")
    filename: OptionalText = Field(description="`null` without a receipt, like `content_type`")
    content_type: OptionalText
    size_bytes: int
    missing: list[Literal["receipt", "amount", "spent_on", "purpose"]] = Field(
        description="What it needs before it can be handed in"
    )
    created_at: datetime
    updated_at: datetime
    deleted_on: date = Field(description="Day it is deleted unless somebody changes it")


class MyExpenseDraftsOut(ResponseModel):
    """The drafts of the member, the last changed first."""

    drafts: list[MyExpenseDraftOut]


class ExpenseDraftIn(RequestModel):
    """What is known of a claim so far, everything may be missing."""

    amount: Amount | None = None
    spent_on: date | None = None
    purpose: str = Field("", max_length=expenses.MAX_PURPOSE)
    cost_center_id: uuid.UUID | None = None
    donate: bool = False


class ExpenseDraftPatch(RequestModel):
    """Changes of a draft; fields left out stay, `null` empties amount, day and cost center."""

    version: Omittable[SeenNumber] = Field(None, description="`version` the client saw")
    amount: Amount | None = None
    spent_on: date | None = None
    purpose: BlankText = Field(None, max_length=expenses.MAX_PURPOSE)
    cost_center_id: uuid.UUID | None = None
    donate: Omittable[bool] = None


class ExpenseDraftSubmitIn(RequestModel):
    """Hands a draft in. Bank data are never kept in a draft, so they come here."""

    version: SeenNumber | None = Field(None, description="`version` the client saw")
    iban: Iban = Field("", description="Empty takes the one kept for the member")
    account_holder: str = Field("", max_length=expenses.MAX_HOLDER)
    remember: bool = Field(False, description="Keep the bank data for the next claim")


# ---- shared --------------------------------------------------------------------------------


def draft_out(
    draft: AccountingExpenseDraft, hidden: Collection[uuid.UUID] = ()
) -> MyExpenseDraftOut:
    """Builds the answer for the member.

    :param draft: The draft.
    :param hidden: Cost centers whose name the member may not know any more.
    :return: The answer.
    """
    center = draft.cost_center
    return MyExpenseDraftOut(
        id=draft.id,
        version=draft.version,
        amount=draft.amount,
        spent_on=draft.spent_on,
        purpose=draft.purpose,
        cost_center_id=draft.cost_center_id,
        cost_center_name=center.name if center and center.id not in hidden else "",
        donate=draft.donate,
        filename=draft.filename,
        content_type=draft.content_type,
        size_bytes=draft.size,
        missing=expense_drafts.missing(draft),  # type: ignore[arg-type]
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        deleted_on=to_local(draft.updated_at + expense_drafts.DELETE_AFTER).date(),
    )


def load_draft(db: Session, ctx: GroupContext, draft_id: uuid.UUID) -> AccountingExpenseDraft:
    """Loads a draft of the member.

    :param db: Database session.
    :param ctx: Group context.
    :param draft_id: Id from the path.
    :return: The draft.
    :raises HTTPException: 404 for a draft of somebody else.
    """
    try:
        return expense_drafts.own_draft(db, account_scope(ctx), draft_id, ctx.user.id)
    except UnknownObjectError as error:
        raise not_found() from error


def own_draft_out(ctx: GroupContext, db: Session, draft_id: uuid.UUID) -> MyExpenseDraftOut:
    """Loads a draft of the member and builds the answer.

    :param ctx: Group context.
    :param db: Database session.
    :param draft_id: The draft.
    :return: The answer.
    """
    draft = load_draft(db, ctx, draft_id)
    return draft_out(draft, expenses.hidden_centers(db, ctx.user, [draft]))


# ---- routes --------------------------------------------------------------------------------


@router.get("")
def list_my_expense_drafts(ctx: OwnAccess, db: DbSession) -> MyExpenseDraftsOut:
    """Lists the drafts of the member, at most 50, the last changed first.

    :param ctx: Group context.
    :param db: Database session.
    :return: The drafts.
    """
    drafts = expense_drafts.list_drafts(db, account_scope(ctx), ctx.user.id)
    hidden = expenses.hidden_centers(db, ctx.user, drafts)
    return MyExpenseDraftsOut(drafts=[draft_out(draft, hidden) for draft in drafts])


@router.post("", status_code=status.HTTP_201_CREATED)
def add_my_expense_draft(
    request: Request, ctx: OwnAccess, db: DbSession, body: ExpenseDraftIn
) -> MyExpenseDraftOut:
    """Keeps a claim that is not ready yet; the receipt follows with ``PUT …/file``.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param body: What is known so far.
    :return: The draft.
    :raises HTTPException: 409 with 50 drafts already, 422 for a bad value.
    """
    with api_change(db):
        draft = expense_drafts.create_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            ctx.user,
            expense_drafts.DraftValues(**body.model_dump()),
        )
    return own_draft_out(ctx, db, draft.id)


@router.get("/{accounting_expense_draft_id}")
def get_my_expense_draft(
    ctx: OwnAccess, db: DbSession, accounting_expense_draft_id: uuid.UUID
) -> MyExpenseDraftOut:
    """Reads a draft of the member.

    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :return: The draft.
    """
    return own_draft_out(ctx, db, accounting_expense_draft_id)


@router.patch("/{accounting_expense_draft_id}")
def patch_my_expense_draft(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    body: ExpenseDraftPatch,
) -> MyExpenseDraftOut:
    """Changes a draft.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :param body: The changes.
    :return: The draft.
    """
    draft = load_draft(db, ctx, accounting_expense_draft_id)
    now = {name: getattr(draft, name) for name in ExpenseDraftIn.model_fields}
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    with api_change(db):
        expense_drafts.change_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            draft.id,
            ctx.user,
            expense_drafts.DraftValues(**(now | changes)),
            version=body.version if body.version is not None else draft.version,
        )
    return own_draft_out(ctx, db, accounting_expense_draft_id)


@router.delete("/{accounting_expense_draft_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_expense_draft(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_draft_id: uuid.UUID
) -> Response:
    """Deletes a draft with its receipt.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :return: Empty answer.
    """
    with api_change(db):
        expense_drafts.delete_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            accounting_expense_draft_id,
            ctx.user,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{accounting_expense_draft_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_my_expense_draft_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the receipt of a draft, answering ``Range`` with 206.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :param download: ``Content-Disposition: attachment`` instead of ``inline``.
    :return: The file.
    """
    return send_receipt(request, load_draft(db, ctx, accounting_expense_draft_id), download)


@router.put("/{accounting_expense_draft_id}/file")
def put_my_expense_draft_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    file: ReceiptFile,
    version: Annotated[SeenNumber | None, Form(description="`version` the client saw")] = None,
) -> MyExpenseDraftOut:
    """Adds the receipt to a draft or replaces it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :param file: The receipt.
    :param version: ``version`` the client saw.
    :return: The draft.
    :raises HTTPException: 409 for a full storage or another version, 422 for a bad file.
    """
    enforce(request, "upload", str(ctx.user.id))
    with api_upload(db):
        expense_drafts.change_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            accounting_expense_draft_id,
            ctx.user,
            None,
            upload=expenses.Upload(file.file, file.filename),
            version=version,
        )
    return own_draft_out(ctx, db, accounting_expense_draft_id)


@router.post(
    "/{accounting_expense_draft_id}/submit",
    status_code=status.HTTP_201_CREATED,
    responses=repeated_answer(MyExpenseOut),
)
def submit_my_expense_draft(
    request: Request,
    response: Response,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    body: ExpenseDraftSubmitIn,
) -> MyExpenseOut:
    """Hands in a draft: it becomes a claim with its receipt and is gone as a draft.

    Sent again, because the answer got lost, it answers 200 with the same claim. The claim keeps the
    id of the draft as ``client_id``.

    :param request: Current request.
    :param response: Answer, 200 instead of 201 for the second time.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_draft_id: The draft.
    :param body: Version and bank data.
    :return: The claim.
    :raises HTTPException: 422 when something is missing, first of all the receipt, 409 for another
        version or a server without key for bank data, 403 for bank data from an assistant.
    """
    account_id = account_scope(ctx)
    refuse_bank_data(ctx, body)
    with api_change(db):
        # Before the look, so of two at once the second finds the claim of the first
        lock_books(db, account_id)
        before = expense_drafts.handed_in(db, account_id, accounting_expense_draft_id, ctx.user)
        claim = before or expense_drafts.submit_draft(
            db,
            request.app.state.settings,
            account_id,
            accounting_expense_draft_id,
            ctx.user,
            expense_drafts.BankData(body.iban, body.account_holder, body.remember),
            body.version,
        )
    if before is not None:
        response.status_code = status.HTTP_200_OK
    return own_claim_out(request, ctx, db, claim.id)
