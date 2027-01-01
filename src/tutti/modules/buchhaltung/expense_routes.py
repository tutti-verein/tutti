# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the expense claims below ``/g/{slug}/accounting/expenses`` (#699).

Whoever reads the books sees all claims; asking, approving, rejecting and paying need
``buchhaltung.buchen``. Somebody with ``buchhaltung.freigeben`` alone gives the second approval
and sees nothing but the claims that wait for it. That is why this is a personal router
(``ModuleSpec.load_personal_routers``): every route names its right. Full bank data show only to
who pays. Payment files are at ``/accounting/expense-payments``. The API does the same
(``expenses_api.py``).
"""

import uuid
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.error_codes import is_outdated
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.models import ExpenseStatus, LedgerKind, ProposalTopic
from tutti.modules.buchhaltung import donations, expense_form, expense_payments, expenses
from tutti.modules.buchhaltung.access import (
    APPROVE,
    READ,
    WRITE,
    AccountingWriteAccess,
    ClaimDecisionAccess,
    ClaimsAccess,
    SecondApprovalAccess,
    SheetAccess,
    book_group_ids,
    books_scope,
)
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.entry_routes import books_path, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import (
    refusal_of,
    reject_states,
    send_payment,
    send_receipt,
    visible_states,
)
from tutti.modules.buchhaltung.expense_sheet_pdf import send_expense_sheet
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import expense_history_kind
from tutti.modules.buchhaltung.ledgers import ledger_accounts, proposal_accounts
from tutti.modules.buchhaltung.money_accounts import list_money_accounts
from tutti.modules.buchhaltung.reading import read_day, read_id
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

FormValues = Annotated[expense_form.ExpenseForm, Depends(expense_form.posted_form)]
Receipt = Annotated[expenses.Upload | None, Depends(expense_form.posted_receipt)]
Short = Annotated[str, Form(max_length=100)]
Text = Annotated[str, Form(max_length=2000)]


def expenses_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the claims.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/expenses…``.
    """
    return books_path(ctx, f"/expenses{page}")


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


# ---- list and form -------------------------------------------------------------------------


@router.get("/expenses", response_class=HTMLResponse)
def expenses_page(
    request: Request,
    ctx: ClaimsAccess,
    db: DbSession,
    tab: Annotated[str, Query(max_length=16)] = "open",
    q: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the claims of the club in tabs; the one to pay also holds the payment files.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param tab: Key of ``expenses.TABS``; an unknown one shows what is open.
    :param q: Search text.
    :param page: Page from 1.
    :return: The page.
    """
    books_id, only = books_scope(ctx), visible_states(ctx)
    tab = tab if tab in expenses.TABS and only is None else "open"
    counts = expenses.count_by_status(db, books_id)
    paying = tab == "pay" and ctx.can(WRITE)
    return render(
        request,
        ctx,
        "expenses.html",
        path=expenses_path(ctx),
        tab=tab,
        tabs=expenses.TABS if only is None else (),
        counts={
            key: sum(counts.get(status, 0) for status in states)
            for key, states in expenses.TABS.items()
        },
        result=expenses.list_claims(
            db, books_id, states=only or expenses.TABS[tab], text=q, page=page
        ),
        q=q.strip(),
        query=urlencode({"tab": tab, **({"q": q.strip()} if q.strip() else {})}),
        payments=expense_payments.list_payments(db, books_id) if tab == "pay" else [],
        payable_from=expense_payments.payable_from(db, books_id) if paying else [],
        today=today(),
        last_day=today() + timedelta(days=expense_payments.MAX_DAYS_AHEAD),
    )


@router.get("/expense-sheet.pdf", response_class=Response)
def expense_sheet(request: Request, ctx: SheetAccess, db: DbSession) -> Response:
    """Draws the blank sheet for expenses on paper (#1429).

    :param request: Current request.
    :param ctx: Group context; whoever hands in expenses or sees those of the club.
    :param db: Database session of the request.
    :return: The PDF, shown in the browser.
    """
    return send_expense_sheet(request, ctx, db)


def _form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: expense_form.ExpenseForm,
    row: expenses.ClaimRow | None = None,
    error: AccountingError | None = None,
    choose_again: bool = False,
) -> HTMLResponse:
    """Renders the form for the treasurer.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What the fields show.
    :param row: The claim to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :param choose_again: Whether a receipt was sent with a refused form.
    :return: The page, with the status of the refusal.
    """
    books_id, claim = books_scope(ctx), row.claim if row else None
    return render(
        request,
        ctx,
        "expense_form.html",
        error.status if error else 200,
        form=form,
        claim=claim,
        draft=None,
        choose_again=choose_again,
        path=expenses_path(ctx),
        own=False,
        people=[] if claim else expenses.members(db, books_id),
        centers=expense_form.center_groups(db, books_id, None, claim),
        iban_hint=claim.iban_hint if claim and claim.iban_token else "",
        kept=None,
        can_store=data_crypto.available(request.app.state.settings),
        errors=errors_at(error),
        outdated=bool(error and is_outdated(error)),
        today=today(),
        limits=expenses,
    )


@router.get("/expenses/new", response_class=HTMLResponse)
def new_expense(request: Request, ctx: AccountingWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the form to enter a claim for a member who brought the receipt on paper.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :return: The page.
    """
    return _form_page(request, ctx, db, expense_form.ExpenseForm(spent_on=today().isoformat()))


@router.post("/expenses", response_model=None)
def add_expense(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, form: FormValues, receipt: Receipt
) -> Response:
    """Enters a claim for a member.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :param receipt: The receipt.
    :return: Redirect to the claim, or the form again with what is wrong.
    """
    with refusal_of(db) as refused:
        member = expenses.find_member(db, books_scope(ctx), read_id(form.user_id, "user_id"))
        values = expense_form.read_form(form)
        if receipt is None:
            raise AccountingError(_("Bitte wähle den Beleg aus."), field="receipt")
        enforce(request, "upload", str(ctx.user.id))
        claim = expenses.submit(
            db,
            request.app.state.settings,
            books_scope(ctx),
            member,
            values,
            receipt,
            ctx.user,
        )
    if refused:
        return _form_page(
            request, ctx, db, form, error=refused[0], choose_again=receipt is not None
        )
    flash(request, _("%(claim)s eingetragen.") % {"claim": claim.label})
    return redirect_to(expenses_path(ctx, f"/{claim.id}"))


# ---- one claim -----------------------------------------------------------------------------


@router.get("/expenses/{accounting_expense_claim_id}", response_class=HTMLResponse)
def expense_page(
    request: Request, ctx: ClaimsAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> HTMLResponse:
    """Shows a claim with its receipt and what can be done with it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :return: The page.
    """
    books_id = books_scope(ctx)
    row = load_claim(db, ctx, accounting_expense_claim_id)
    claim, writes = row.claim, ctx.can(WRITE)
    waits_for_second = claim.status == ExpenseStatus.SECOND_APPROVAL
    usual = proposal_accounts(db, books_id).get(ProposalTopic.EXPENSE)
    return render(
        request,
        ctx,
        "expense.html",
        row=row,
        claim=claim,
        path=expenses_path(ctx),
        iban=expense_form.shown_iban(request.app.state.settings, claim) if writes else "",
        old=expenses.is_old(claim),
        old_after=expenses.OLD_AFTER_MONTHS,
        limit=expenses.second_approval_from(db, books_id),
        open=claim.status in expenses.OPEN,
        to_pay=claim.status in expenses.TO_PAY,
        may_second=waits_for_second
        and ctx.can(APPROVE)
        and expenses.may_approve_second(claim, ctx.user),
        second_blocked=waits_for_second
        and ctx.can(APPROVE)
        and not expenses.may_approve_second(claim, ctx.user),
        may_reject=(writes or ctx.can(APPROVE)) and claim.status in reject_states(ctx),
        ledgers={
            kind: found
            for kind in (LedgerKind.EXPENSE, LedgerKind.ASSET)
            if (
                found := [
                    each
                    for each in ledger_accounts(db, books_id)
                    if each.kind == kind and not each.archived
                ]
            )
        }
        if writes
        else {},
        chosen_ledger=claim.ledger_account_id or usual,
        centers=expense_form.center_groups(db, books_id, None, claim) if writes else {},
        money=[each.money for each in list_money_accounts(db, books_id) if not each.money.archived]
        if writes
        else [],
        today=today(),
        limits=expenses,
        sees_books=ctx.can(READ),
        donation_id=donations.by_claims(db, [claim.id]).get(claim.id),
    )


@router.get(
    "/expenses/{accounting_expense_claim_id}/edit",
    response_class=HTMLResponse,
    response_model=None,
)
def edit_expense(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
) -> Response:
    """Shows the form of a claim that is not approved yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :return: The page, or a redirect to the claim once it is approved.
    """
    row = load_claim(db, ctx, accounting_expense_claim_id)
    if row.claim.status not in expenses.OPEN:
        return redirect_to(expenses_path(ctx, f"/{row.claim.id}"))
    return _form_page(request, ctx, db, expense_form.form_of(row.claim), row)


@router.post("/expenses/{accounting_expense_claim_id}", response_model=None)
def change_expense(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    form: FormValues,
    receipt: Receipt,
) -> Response:
    """Changes a claim that is not approved yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param form: The form.
    :param receipt: Another receipt, ``None`` keeps the stored one.
    :return: Redirect to the claim, or the form again with what is wrong.
    """
    row = load_claim(db, ctx, accounting_expense_claim_id)
    if receipt is not None:
        enforce(request, "upload", str(ctx.user.id))
    with refusal_of(db) as refused:
        expenses.change(
            db,
            request.app.state.settings,
            books_scope(ctx),
            row.claim.id,
            expense_form.read_form(form),
            member=None,
            upload=receipt,
            version=expense_form.read_version(form.version),
        )
    target = expenses_path(ctx, f"/{row.claim.id}")
    if refused:
        row = load_claim(db, ctx, accounting_expense_claim_id)
        if row.claim.status not in expenses.OPEN:
            flash(request, str(refused[0]), "danger")
            return redirect_to(target)
        return _form_page(request, ctx, db, form, row, refused[0])
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.get("/expenses/{accounting_expense_claim_id}/file")
def expense_file(
    request: Request,
    ctx: ClaimsAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the receipt of a claim.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param download: Save instead of showing it.
    :return: The file.
    """
    return send_receipt(request, load_claim(db, ctx, accounting_expense_claim_id).claim, download)


# ---- decide --------------------------------------------------------------------------------


@router.post("/expenses/{accounting_expense_claim_id}/ask", response_model=None)
def ask_about_expense(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    question: Text = "",
    version: Short = "",
) -> RedirectResponse:
    """Sends a claim back to the member with a question.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param question: What the treasurer wants to know.
    :param version: Change number the page showed.
    :return: Redirect to the claim with a toast.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx, f"/{claim.id}"),
        lambda: expenses.ask(
            db, books_scope(ctx), claim.id, question, expense_form.read_version(version)
        ),
        _("Rückfrage gestellt."),
        keep_text=True,
    )


@router.post("/expenses/{accounting_expense_claim_id}/approve", response_model=None)
def approve_expense(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    ledger_account_id: Short = "",
    cost_center_id: Short = "",
    version: Short = "",
) -> RedirectResponse:
    """Approves a claim and says what it is booked on.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param ledger_account_id: Ledger account.
    :param cost_center_id: Group or project, may be empty.
    :param version: Change number the page showed.
    :return: Redirect to the claim with a toast.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx, f"/{claim.id}"),
        lambda: expenses.approve(
            db,
            books_scope(ctx),
            claim.id,
            read_id(ledger_account_id, "ledger_account_id"),
            read_id(cost_center_id, "cost_center_id") if cost_center_id else None,
            ctx.user,
            expense_form.read_version(version),
        ),
        _("Freigegeben."),
    )


@router.post("/expenses/{accounting_expense_claim_id}/approve-second", response_model=None)
def approve_expense_second(
    request: Request,
    ctx: SecondApprovalAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    version: Short = "",
) -> RedirectResponse:
    """Gives the second approval.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.freigeben``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param version: Change number the page showed.
    :return: Redirect to the list with a toast, the claim may be out of sight now.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx),
        lambda: expenses.approve_second(
            db, books_scope(ctx), claim.id, ctx.user, expense_form.read_version(version)
        ),
        _("%(claim)s freigegeben.") % {"claim": claim.label},
    )


@router.post("/expenses/{accounting_expense_claim_id}/take-back", response_model=None)
def take_expense_back(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    version: Short = "",
) -> RedirectResponse:
    """Takes the approval back while nothing is paid.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param version: Change number the page showed.
    :return: Redirect to the claim with a toast.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx, f"/{claim.id}"),
        lambda: expenses.take_back(
            db, books_scope(ctx), claim.id, expense_form.read_version(version)
        ),
        _("Freigabe zurückgenommen."),
    )


@router.post("/expenses/{accounting_expense_claim_id}/reject", response_model=None)
def reject_expense(
    request: Request,
    ctx: ClaimDecisionAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    reason: Text = "",
    version: Short = "",
) -> RedirectResponse:
    """Rejects a claim.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen`` or ``buchhaltung.freigeben``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param reason: Why, the member reads it.
    :param version: Change number the page showed.
    :return: Redirect to the claim, or to the list for who sees it no longer.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    states = reject_states(ctx)
    target = expenses_path(ctx, "" if visible_states(ctx) else f"/{claim.id}")
    return page_change(
        request,
        db,
        target,
        lambda: expenses.reject(
            db, books_scope(ctx), claim.id, reason, states, expense_form.read_version(version)
        ),
        _("%(claim)s abgelehnt.") % {"claim": claim.label},
        keep_text=True,
    )


# ---- pay -----------------------------------------------------------------------------------


@router.post("/expenses/{accounting_expense_claim_id}/pay", response_model=None)
def pay_expense(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    money_account_id: Short = "",
    paid_on: Short = "",
    version: Short = "",
) -> RedirectResponse:
    """Books a claim the treasurer has transferred by hand.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param money_account_id: Where the money came from.
    :param paid_on: Day of the transfer.
    :param version: Change number the page showed.
    :return: Redirect to the claim with a toast.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx, f"/{claim.id}"),
        lambda: expense_payments.book_by_hand(
            db,
            request.app.state.settings,
            ctx.group,
            claim.id,
            read_id(money_account_id, "money_account_id"),
            read_day(paid_on, "paid_on"),
            ctx.user,
            expense_form.read_version(version),
        ),
        _("Als bezahlt eingetragen. Die Buchung liegt als Entwurf bereit."),
        expense_payments.ENTRY_FIELDS,
    )


@router.post("/expenses/{accounting_expense_claim_id}/take-out", response_model=None)
def take_expense_out(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    version: Short = "",
) -> RedirectResponse:
    """Takes a claim out of its payment file, it waits for its money again.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param version: Change number the page showed.
    :return: Redirect to the claim with a toast.
    """
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        expenses_path(ctx, f"/{claim.id}"),
        lambda: expense_payments.take_out(
            db, books_scope(ctx), claim.id, expense_form.read_version(version)
        ),
        _("Aus der Zahlungsdatei genommen."),
    )


@router.post("/expense-payments", response_model=None)
def add_expense_payment(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    claim_id: Annotated[list[str] | None, Form()] = None,
    money_account_id: Short = "",
    execute_on: Short = "",
) -> RedirectResponse:
    """Puts approved claims into a payment file, which the page then offers for download.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param claim_id: The ticked claims.
    :param money_account_id: Bank account the money comes from.
    :param execute_on: Day the bank is to pay.
    :return: Redirect to the claims to pay with a toast.
    """
    return page_change(
        request,
        db,
        expenses_path(ctx, "?tab=pay"),
        lambda: expense_payments.create_payment(
            db,
            request.app.state.settings,
            ctx.group,
            [read_id(each, "claim_id") for each in claim_id or ()],
            read_id(money_account_id, "money_account_id"),
            read_day(execute_on, "execute_on"),
            ctx.user,
        ),
        _("Zahlungsdatei erstellt. Lade sie herunter und gib sie im Onlinebanking frei."),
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


@router.get("/expense-payments/{accounting_expense_payment_id}/file", response_model=None)
def expense_payment_file(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_payment_id: uuid.UUID,
) -> Response:
    """Sends the ``pain.001`` file of a payment.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_payment_id: The payment.
    :return: The file, or a redirect with a toast once the bank has carried it out.
    """
    payment = load_payment(db, ctx, accounting_expense_payment_id).payment
    with refusal_of(db) as refused:
        name, content = expense_payments.payment_file(
            db, request.app.state.settings, books_scope(ctx), payment.id
        )
    if refused:
        flash(request, str(refused[0]), "danger")
        return redirect_to(expenses_path(ctx, "?tab=pay"))
    return send_payment(name, content)


@router.post("/expense-payments/{accounting_expense_payment_id}/book", response_model=None)
def book_expense_payment(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_payment_id: uuid.UUID,
    paid_on: Short = "",
) -> RedirectResponse:
    """Books a payment file the bank has carried out, for clubs without imported statements.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_payment_id: The payment.
    :param paid_on: Day of the debit.
    :return: Redirect to the claims to pay with a toast.
    """
    row = load_payment(db, ctx, accounting_expense_payment_id)
    return page_change(
        request,
        db,
        expenses_path(ctx, "?tab=pay"),
        lambda: expense_payments.book_payment(
            db,
            request.app.state.settings,
            ctx.group,
            row.payment.id,
            read_day(paid_on, "paid_on"),
            ctx.user,
        ),
        ngettext(
            "%(num)s Auslage erstattet. Die Buchung liegt als Entwurf bereit.",
            "%(num)s Auslagen erstattet. Die Buchungen liegen als Entwurf bereit.",
            row.count,
        )
        % {"num": row.count},
        expense_payments.ENTRY_FIELDS,
    )


@router.post("/expense-payments/{accounting_expense_payment_id}/cancel", response_model=None)
def cancel_expense_payment(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_payment_id: uuid.UUID,
) -> RedirectResponse:
    """Gives a payment file up, its claims wait for their money again.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_payment_id: The payment.
    :return: Redirect to the claims to pay with a toast.
    """
    payment = load_payment(db, ctx, accounting_expense_payment_id).payment
    return page_change(
        request,
        db,
        expenses_path(ctx, "?tab=pay"),
        lambda: expense_payments.cancel_payment(db, books_scope(ctx), payment.id),
        _("Zahlungsdatei verworfen."),
    )


# ---- history -------------------------------------------------------------------------------


@router.get("/expenses/{accounting_expense_claim_id}/history", response_class=HTMLResponse)
def expense_history(
    request: Request,
    ctx: ClaimsAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a claim.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page.
    :return: The part.
    """
    # The permission first: without it nobody learns whether there is such a claim
    history_kind_for(ctx, EXPENSE_KIND)
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    kind = expense_history_kind(db, ctx, claim)
    return render_history(
        request,
        db,
        ctx,
        kind,
        claim.id,
        url=expenses_path(ctx, f"/{claim.id}/history"),
        event=event,
        page=page,
        per_page=per_page,
        group_ids=book_group_ids(db, ctx),
    )


@router.post("/expenses/{accounting_expense_claim_id}/history", response_model=None)
def add_expense_correction(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a claim; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param note: Text of the correction.
    :return: Redirect to the claim.
    """
    kind = history_kind_for(ctx, EXPENSE_KIND, write=True)
    claim = load_claim(db, ctx, accounting_expense_claim_id).claim
    if note.strip():
        add_correction(db, ctx, kind, claim.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(expenses_path(ctx, f"/{claim.id}#verlauf"))
