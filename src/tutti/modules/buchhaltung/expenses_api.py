# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the expense claims below ``/api/v1/g/{slug}/accounting/expenses`` (#699).

The API of ``expense_routes.py``. Reading needs ``buchhaltung.lesen``, ``.buchen`` or
``.freigeben`` (who has only the last one sees what waits for the second approval), deciding and
paying ``buchhaltung.buchen``, the second approval ``buchhaltung.freigeben``. The full IBAN is only
for who pays and never for an AI assistant. Payment files are at ``/accounting/expense-payments``.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext, refuse_assistant
from tutti.api.answers import UPLOADED, XML, file_answer
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.date_limits import DAY_RULE
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import AccountingExpenseClaim
from tutti.modules.buchhaltung import expense_payments, expenses
from tutti.modules.buchhaltung.access import (
    READ,
    WRITE,
    ApiAccountingWriteAccess,
    ApiClaimDecisionAccess,
    ApiClaimsAccess,
    ApiSecondApprovalAccess,
    ApiSheetAccess,
    book_group_ids,
    books_scope,
    refuse_bank_data,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import (
    api_upload,
    reject_states,
    send_payment,
    send_receipt,
    visible_states,
)
from tutti.modules.buchhaltung.expense_sheet_pdf import send_expense_sheet
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.own_expenses_api import (
    ExpenseBaseOut,
    ExpensePatch,
    FormAmount,
    Iban,
    ReceiptFile,
    base_values,
    patched_values,
)
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


# ---- models --------------------------------------------------------------------------------


class ExpenseTab(StrEnum):
    """Which claims to list."""

    OPEN = "open"
    PAY = "pay"
    DONE = "done"
    ALL = "all"


class ExpenseOut(ExpenseBaseOut):
    """An expense claim of a member, for the treasurer."""

    user_id: uuid.UUID | None = Field(description="The member, `null` once they are gone")
    member_name: str
    created_by_name: str = Field(description="Who entered it, the member or the treasurer")
    old_receipt: bool = Field(
        description="The receipt was older than three months when it was handed in, only a hint"
    )
    ledger_account_id: uuid.UUID | None = Field(description="What it is booked on, once approved")
    ledger_account_number: str
    ledger_account_name: str
    approved_by_name: str
    second_approved_at: datetime | None
    second_approved_by_name: str
    payment_id: uuid.UUID | None = Field(description="Payment file it is or was in")
    proposal_id: uuid.UUID | None = Field(
        description="Its open proposal, to book it together with a transaction of the bank"
    )
    entry_id: uuid.UUID | None = Field(description="Its entry once it is `reimbursed`")


class ExpensesOut(PageOut[ExpenseOut]):
    """One page of the claims of the club; what waits for something oldest first, else newest."""

    amount: Decimal = Field(description="Sum of all claims that match, not only of this page")
    open: int = Field(description="Claims of the club that wait for a decision or an answer")
    to_pay: int = Field(description="Approved claims whose money has not gone out")


class ExpenseMemberOut(ResponseModel):
    """A member a claim can be entered for."""

    id: uuid.UUID
    name: str


class ExpenseMembersOut(ResponseModel):
    """The members of all groups of the club by name."""

    members: list[ExpenseMemberOut]


class ExpenseVersionIn(RequestModel):
    """A decision about what the client saw."""

    version: SeenNumber = Field(description="`version` it saw; another one by now is a 409")


class ExpenseQuestionIn(ExpenseVersionIn):
    """A question to the member."""

    question: str = Field(min_length=1, max_length=expenses.MAX_TEXT)


class ExpenseApproveIn(ExpenseVersionIn):
    """The approval of the treasurer."""

    ledger_account_id: uuid.UUID = Field(description="Ledger account of an expense or asset")
    cost_center_id: uuid.UUID | None = Field(
        None, description="Left out keeps the one of the member, `null` empties it"
    )


class ExpenseRejectIn(ExpenseVersionIn):
    """Rejecting a claim."""

    reason: str = Field(
        min_length=1, max_length=expenses.MAX_TEXT, description="The member reads it"
    )


class ExpensePayIn(ExpenseVersionIn):
    """A transfer the treasurer has made by hand."""

    money_account_id: uuid.UUID = Field(description="Where the money came from")
    paid_on: date


class ExpensePaymentIn(RequestModel):
    """What goes into a payment file."""

    expense_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=expense_payments.MAX_CLAIMS,
        description="Claims in `approved` with an IBAN",
    )
    money_account_id: uuid.UUID = Field(description="Bank account with an IBAN")
    execute_on: date = Field(description="Today or up to 15 days ahead")


class ExpensePaymentBookIn(RequestModel):
    """A payment file the bank has carried out."""

    paid_on: date = Field(description="Day of the debit")


class ExpensePaymentOut(ResponseModel):
    """A payment file (`pain.001`) with claims."""

    id: uuid.UUID
    reference: OptionalText = Field(
        description="Message id of the file, the bank shows it at the debit; another one as soon as"
        " a claim is taken out"
    )
    money_account_id: uuid.UUID
    money_account_name: str
    execute_on: date
    count: int = Field(description="Claims still on their way")
    amount: Decimal = Field(description="Sum of these claims")
    settled: int = Field(description="Claims whose debit is in the books already")
    created_at: datetime = Field(
        description="When the file got its content: made, or a claim was taken out"
    )


class ExpensePaymentsOut(ResponseModel):
    """The payment files with claims on their way, the oldest first."""

    payments: list[ExpensePaymentOut]


# ---- shared --------------------------------------------------------------------------------


def load_claim(db: Session, ctx: GroupContext, claim_id: uuid.UUID) -> expenses.ClaimRow:
    """Loads a claim of the club the user may see.

    :param db: Database session.
    :param ctx: Group context.
    :param claim_id: Id from the path.
    :return: The claim.
    :raises HTTPException: 404 for one of another club, or in a state they do not see.
    """
    try:
        return expenses.find_claim(db, books_scope(ctx), claim_id, visible_states(ctx))
    except UnknownObjectError as error:
        raise not_found() from error


def get_claim(
    accounting_expense_claim_id: uuid.UUID, ctx: ApiClaimsAccess, db: DbSession
) -> AccountingExpenseClaim:
    """Loads the claim of the path.

    :param accounting_expense_claim_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The claim.
    """
    return load_claim(db, ctx, accounting_expense_claim_id).claim


ClaimByPath = Annotated[AccountingExpenseClaim, Depends(get_claim)]


def expense_out(request: Request, ctx: GroupContext, row: expenses.ClaimRow) -> ExpenseOut:
    """Builds the answer for the treasurer.

    :param request: Current request.
    :param ctx: Group context; who does not pay gets no bank data.
    :param row: The claim.
    :return: The answer.
    """
    claim, pays = row.claim, ctx.can(WRITE)
    ledger = claim.ledger_account

    def name_of(user: object) -> str:
        """Reads the name of a user who may be gone."""
        return getattr(user, "display_name", "")

    return ExpenseOut(
        **base_values(
            request.app.state.settings,
            row,
            full_iban=pays and not ctx.assistant,
            bank_data=pays,
            hint=pays or ctx.can(READ),
        ),
        user_id=claim.user_id,
        member_name=claim.member_name,
        created_by_name=name_of(claim.created_by),
        old_receipt=expenses.is_old(claim),
        ledger_account_id=claim.ledger_account_id,
        ledger_account_number=ledger.number if ledger else "",
        ledger_account_name=ledger.name if ledger else "",
        approved_by_name=name_of(claim.approved_by),
        second_approved_at=claim.second_approved_at,
        second_approved_by_name=name_of(claim.second_approved_by),
        payment_id=claim.payment_id,
        proposal_id=row.proposal_id,
        entry_id=row.entry.id if row.entry else None,
    )


def changed_out(
    request: Request, ctx: GroupContext, db: Session, claim_id: uuid.UUID
) -> ExpenseOut:
    """Reads a claim again after a change; who decided may see it although it left their list.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session, committed.
    :param claim_id: The claim.
    :return: The answer.
    """
    return expense_out(request, ctx, expenses.find_claim(db, books_scope(ctx), claim_id))


# ---- list, enter, change -------------------------------------------------------------------


@router.get("/expense-sheet.pdf", response_class=Response, responses=file_answer("application/pdf"))
def get_expense_sheet(request: Request, ctx: ApiSheetAccess, db: DbSession) -> Response:
    """Draws the blank sheet for expenses on paper, for members who do not use the app.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.auslagen`` or a right to see the claims.
    :param db: Database session.
    :return: The PDF.
    """
    return send_expense_sheet(request, ctx, db)


@router.get("/expenses")
def list_expenses(
    request: Request,
    ctx: ApiClaimsAccess,
    db: DbSession,
    paging: Paging,
    tab: ExpenseTab = ExpenseTab.ALL,
    q: Annotated[str, Query(max_length=100, description="Member, purpose or number")] = "",
) -> ExpensesOut:
    """Lists the expense claims of the club.

    :param request: Current request.
    :param ctx: Group context; with ``buchhaltung.freigeben`` alone only what waits for it.
    :param db: Database session.
    :param paging: Wanted page.
    :param tab: Which claims.
    :param q: Search text.
    :return: The page.
    """
    books_id, only = books_scope(ctx), visible_states(ctx)
    found = expenses.list_claims(
        db,
        books_id,
        states=[each for each in expenses.TABS[tab.value] if only is None or each in only],
        text=q,
        page=paging.page,
        page_size=paging.per_page,
    )
    counts = {
        state: number
        for state, number in expenses.count_by_status(db, books_id).items()
        if only is None or state in only
    }
    return ExpensesOut(
        **paging.of(found.rows, found.total, lambda row: expense_out(request, ctx, row)),
        amount=found.amount,
        open=sum(counts.get(state, 0) for state in expenses.TABS["open"]),
        to_pay=sum(counts.get(state, 0) for state in expenses.TO_PAY),
    )


@router.get("/expenses/members")
def list_expense_members(ctx: ApiAccountingWriteAccess, db: DbSession) -> ExpenseMembersOut:
    """Lists who a claim can be entered for.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :return: The members of all groups of the club.
    """
    return ExpenseMembersOut(
        members=[
            ExpenseMemberOut(id=user.id, name=user.display_name)
            for user in expenses.members(db, books_scope(ctx))
        ]
    )


@router.post("/expenses", status_code=status.HTTP_201_CREATED)
def add_expense(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    file: ReceiptFile,
    user_id: Annotated[uuid.UUID, Form(description="Member who gets the money")],
    amount: Annotated[FormAmount, Form()],
    spent_on: Annotated[date, Form(description=DAY_RULE)],
    purpose: Annotated[str, Form(max_length=expenses.MAX_PURPOSE)],
    cost_center_id: Annotated[uuid.UUID | None, Form()] = None,
    iban: Annotated[Iban, Form(description="Empty takes the one kept for the member")] = "",
    account_holder: Annotated[str, Form(max_length=expenses.MAX_HOLDER)] = "",
    donate: Annotated[bool, Form()] = False,
) -> ExpenseOut:
    """Enters a claim for a member who brought the receipt on paper.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param file: The receipt.
    :param user_id: The member.
    :param amount: Amount in euros.
    :param spent_on: Day on the receipt.
    :param purpose: What it was for.
    :param cost_center_id: Group or project.
    :param iban: Where the money goes.
    :param account_holder: Whose bank account it is, empty for the member.
    :param donate: The member does without the money.
    :return: The claim.
    :raises HTTPException: 409 for a full storage or a server without key for bank data, 422 for
        a bad value or file.
    """
    enforce(request, "upload", str(ctx.user.id))
    values = expenses.ClaimValues(
        amount, spent_on, purpose, cost_center_id, iban, account_holder, donate
    )
    with api_upload(db):
        claim = expenses.submit(
            db,
            request.app.state.settings,
            books_scope(ctx),
            expenses.find_member(db, books_scope(ctx), user_id),
            values,
            expenses.Upload(file.file, file.filename),
            ctx.user,
        )
    return changed_out(request, ctx, db, claim.id)


@router.get("/expenses/{accounting_expense_claim_id}")
def get_expense(
    request: Request, ctx: ApiClaimsAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> ExpenseOut:
    """Reads a claim.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_expense_claim_id: The claim.
    :return: The claim.
    """
    return expense_out(request, ctx, load_claim(db, ctx, accounting_expense_claim_id))


@router.patch("/expenses/{accounting_expense_claim_id}")
def patch_expense(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpensePatch,
) -> ExpenseOut:
    """Changes a claim that is not approved yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: The changes.
    :return: The claim.
    :raises HTTPException: 403 for bank data from an assistant.
    """
    refuse_bank_data(ctx, body, claim)
    with api_change(db):
        expenses.change(
            db,
            request.app.state.settings,
            books_scope(ctx),
            claim.id,
            patched_values(claim, body),
            member=None,
            version=body.version if body.version is not None else claim.change_seq,
        )
    return changed_out(request, ctx, db, claim.id)


@router.get(
    "/expenses/{accounting_expense_claim_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_expense_file(request: Request, claim: ClaimByPath, download: bool = False) -> Response:
    """Sends the receipt, answering ``Range`` with 206.

    :param request: Current request.
    :param claim: Claim of the path.
    :param download: ``Content-Disposition: attachment`` instead of ``inline``.
    :return: The file.
    """
    return send_receipt(request, claim, download)


@router.put("/expenses/{accounting_expense_claim_id}/file")
def replace_expense_file(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    file: ReceiptFile,
    version: Annotated[SeenNumber | None, Form(description="`version` the client saw")] = None,
) -> ExpenseOut:
    """Gives a claim that is not approved yet another receipt.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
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
            books_scope(ctx),
            claim.id,
            expenses.Upload(file.file, file.filename),
            None,
            version,
        )
    return changed_out(request, ctx, db, claim.id)


# ---- decide --------------------------------------------------------------------------------


@router.post("/expenses/{accounting_expense_claim_id}/ask")
def ask_about_expense(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseQuestionIn,
) -> ExpenseOut:
    """Sends a claim back to the member with a question; they get a mail.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: The question.
    :return: The claim in ``question``.
    """
    with api_change(db):
        expenses.ask(db, books_scope(ctx), claim.id, body.question, body.version)
    return changed_out(request, ctx, db, claim.id)


@router.post("/expenses/{accounting_expense_claim_id}/approve")
def approve_expense(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseApproveIn,
) -> ExpenseOut:
    """Approves a claim and says what it is booked on.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: Ledger account and cost center.
    :return: The claim: ``approved``, ``second_approval`` from the amount of the setup on or
        ``donated``.
    """
    center_id = (
        body.cost_center_id if "cost_center_id" in body.model_fields_set else claim.cost_center_id
    )
    with api_change(db):
        expenses.approve(
            db,
            books_scope(ctx),
            claim.id,
            body.ledger_account_id,
            center_id,
            ctx.user,
            body.version,
        )
    return changed_out(request, ctx, db, claim.id)


@router.post("/expenses/{accounting_expense_claim_id}/approve-second")
def approve_expense_second(
    request: Request,
    ctx: ApiSecondApprovalAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseVersionIn,
) -> ExpenseOut:
    """Gives the second approval; not who approved it first and not who gets the money.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.freigeben``, closed to AI assistants.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: What the client saw.
    :return: The claim.
    """
    with api_change(db):
        expenses.approve_second(db, books_scope(ctx), claim.id, ctx.user, body.version)
    return changed_out(request, ctx, db, claim.id)


@router.post("/expenses/{accounting_expense_claim_id}/take-back")
def take_expense_back(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseVersionIn,
) -> ExpenseOut:
    """Takes the approval back while the claim is in no payment file and not paid.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: What the client saw.
    :return: The claim in ``submitted``.
    """
    with api_change(db):
        expenses.take_back(db, books_scope(ctx), claim.id, body.version)
    return changed_out(request, ctx, db, claim.id)


@router.post("/expenses/{accounting_expense_claim_id}/reject")
def reject_expense(
    request: Request,
    ctx: ApiClaimDecisionAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseRejectIn,
) -> ExpenseOut:
    """Rejects a claim before it is approved; the member gets a mail with the reason.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen`` or ``buchhaltung.freigeben``; the last
        alone only rejects what waits for the second approval.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: The reason.
    :return: The claim in ``rejected``.
    """
    with api_change(db):
        expenses.reject(
            db, books_scope(ctx), claim.id, body.reason, reject_states(ctx), body.version
        )
    return changed_out(request, ctx, db, claim.id)


# ---- pay -----------------------------------------------------------------------------------


@router.post("/expenses/{accounting_expense_claim_id}/pay")
def pay_expense(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpensePayIn,
) -> ExpenseOut:
    """Books a claim whose money was transferred by hand; the entry is a draft.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: Money account and day.
    :return: The claim in ``reimbursed``.
    """
    with api_change(db, names=expense_payments.ENTRY_FIELDS):
        expense_payments.book_by_hand(
            db,
            request.app.state.settings,
            ctx.group,
            claim.id,
            body.money_account_id,
            body.paid_on,
            ctx.user,
            body.version,
        )
    return changed_out(request, ctx, db, claim.id)


@router.post("/expenses/{accounting_expense_claim_id}/take-out")
def take_expense_out(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    claim: ClaimByPath,
    body: ExpenseVersionIn,
) -> ExpenseOut:
    """Takes a claim out of its payment file, for example when the bank refused the transfer.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param claim: Claim of the path.
    :param body: What the client saw.
    :return: The claim in ``approved``.
    """
    with api_change(db):
        expense_payments.take_out(db, books_scope(ctx), claim.id, body.version)
    return changed_out(request, ctx, db, claim.id)


# ---- payment files -------------------------------------------------------------------------


def payment_out(row: expense_payments.PaymentRow) -> ExpensePaymentOut:
    """Builds the answer for a payment file.

    :param row: The file with its totals.
    :return: The answer.
    """
    payment = row.payment
    return ExpensePaymentOut(
        id=payment.id,
        reference=payment.reference,
        money_account_id=payment.money_account_id,
        money_account_name=payment.money_account.name,
        execute_on=payment.execute_on,
        count=row.count,
        amount=row.amount,
        settled=row.settled,
        created_at=payment.created_at,
    )


def load_payment(
    db: Session, ctx: GroupContext, payment_id: uuid.UUID
) -> expense_payments.PaymentRow:
    """Loads a payment file of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param payment_id: Id from the path.
    :return: The payment.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return expense_payments.find_payment(db, books_scope(ctx), payment_id)
    except UnknownObjectError as error:
        raise not_found() from error


@router.get("/expense-payments")
def list_expense_payments(ctx: ApiAccountingWriteAccess, db: DbSession) -> ExpensePaymentsOut:
    """Lists the payment files with claims that are still on their way.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :return: The files.
    """
    rows = expense_payments.list_payments(db, books_scope(ctx))
    return ExpensePaymentsOut(payments=[payment_out(row) for row in rows])


@router.post("/expense-payments", status_code=status.HTTP_201_CREATED)
def add_expense_payment(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, body: ExpensePaymentIn
) -> ExpensePaymentOut:
    """Puts approved claims into a payment file for the online banking.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: Claims, bank account and day.
    :return: The payment; ``GET …/{id}/file`` sends its file.
    """
    with api_change(db, names={"claim_id": "expense_ids"}):
        payment = expense_payments.create_payment(
            db,
            request.app.state.settings,
            ctx.group,
            body.expense_ids,
            body.money_account_id,
            body.execute_on,
            ctx.user,
        )
    return payment_out(load_payment(db, ctx, payment.id))


@router.get("/expense-payments/{accounting_expense_payment_id}")
def get_expense_payment(
    ctx: ApiAccountingWriteAccess, db: DbSession, accounting_expense_payment_id: uuid.UUID
) -> ExpensePaymentOut:
    """Reads a payment file's facts.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_expense_payment_id: The payment.
    :return: The payment, also when it is settled.
    """
    return payment_out(load_payment(db, ctx, accounting_expense_payment_id))


@router.get(
    "/expense-payments/{accounting_expense_payment_id}/file",
    response_class=Response,
    responses=file_answer(XML),
)
def get_expense_payment_file(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    accounting_expense_payment_id: uuid.UUID,
) -> Response:
    """Sends the ``pain.001.001.09`` file; it holds the bank data of the members.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_expense_payment_id: The payment.
    :return: The file.
    :raises HTTPException: 403 for an AI assistant, 409 once the bank has carried it out.
    """
    refuse_assistant(ctx, _("Das Herunterladen einer Zahlungsdatei"))
    payment = load_payment(db, ctx, accounting_expense_payment_id).payment
    with api_change(db):
        name, content = expense_payments.payment_file(
            db, request.app.state.settings, books_scope(ctx), payment.id
        )
    return send_payment(name, content)


@router.post("/expense-payments/{accounting_expense_payment_id}/book")
def book_expense_payment(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    accounting_expense_payment_id: uuid.UUID,
    body: ExpensePaymentBookIn,
) -> ExpensePaymentOut:
    """Books a payment file the bank has carried out, for clubs without imported statements.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_expense_payment_id: The payment.
    :param body: Day of the debit.
    :return: The payment, its claims are ``reimbursed`` with a draft each.
    """
    payment = load_payment(db, ctx, accounting_expense_payment_id).payment
    with api_change(db, names=expense_payments.ENTRY_FIELDS):
        expense_payments.book_payment(
            db, request.app.state.settings, ctx.group, payment.id, body.paid_on, ctx.user
        )
    return payment_out(load_payment(db, ctx, payment.id))


@router.delete(
    "/expense-payments/{accounting_expense_payment_id}", status_code=status.HTTP_204_NO_CONTENT
)
def cancel_expense_payment(
    ctx: ApiAccountingWriteAccess, db: DbSession, accounting_expense_payment_id: uuid.UUID
) -> Response:
    """Gives a payment file up, its claims are ``approved`` again.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_expense_payment_id: The payment.
    :return: Empty answer.
    """
    payment = load_payment(db, ctx, accounting_expense_payment_id).payment
    with api_change(db):
        expense_payments.cancel_payment(db, books_scope(ctx), payment.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


add_event_routes(
    router,
    path="/expenses/{accounting_expense_claim_id}",
    kind_key=EXPENSE_KIND,
    loader=ClaimByPath,
    name="accounting_expense",
    label="an expense claim",
    group_ids=book_group_ids,
)
