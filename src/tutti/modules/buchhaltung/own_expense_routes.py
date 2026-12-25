# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages "Meine Auslagen" below ``/g/{slug}/accounting/my-expenses`` (#699).

A member hands in what they paid for the club: photo of the receipt, amount, purpose, bank data.
They see where it stands, answer a question and change or delete it until somebody has approved it.
What they have only begun is on the same page, its routes are in ``own_draft_routes.py`` (#707).
A personal router (``ModuleSpec.load_personal_routers``): it needs ``buchhaltung.auslagen`` and
not the right to read the books. The claim of somebody else answers 404 like an unknown one. The
API does the same (``own_expenses_api.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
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
from tutti.i18n import _
from tutti.models import AccountingExpenseDraft
from tutti.modules.buchhaltung import expense_drafts, expense_form, expenses
from tutti.modules.buchhaltung.access import ExpensesAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.entry_routes import books_path, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of, send_receipt
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting/my-expenses", tags=["accounting"])

FormValues = Annotated[expense_form.ExpenseForm, Depends(expense_form.posted_form)]
Receipt = Annotated[expenses.Upload | None, Depends(expense_form.posted_receipt)]


def own_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the member's own claims.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/my-expenses…``.
    """
    return books_path(ctx, f"/my-expenses{page}")


def own_context(ctx: ExpensesAccess) -> GroupContext:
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


@router.get("", response_class=HTMLResponse)
def own_expenses_page(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the claims of the member, the newest first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param page: Page from 1.
    :return: The page.
    """
    account_id = account_scope(ctx)
    drafts = expense_drafts.list_drafts(db, account_id, ctx.user.id)
    return render(
        request,
        ctx,
        "own_expenses.html",
        path=own_path(ctx),
        result=expenses.list_claims(db, account_id, user_id=ctx.user.id, page=page),
        kept=expenses.payout_details(db, account_id, ctx.user.id),
        drafts=drafts,
        missing=expense_drafts.missing,
    )


def form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: expense_form.ExpenseForm,
    row: expenses.ClaimRow | None = None,
    error: AccountingError | None = None,
    draft: AccountingExpenseDraft | None = None,
    choose_again: bool = False,
) -> HTMLResponse:
    """Renders the form of a claim or draft.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param form: What the fields show.
    :param row: The claim to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :param draft: The draft that is shown, also ``None`` for a new claim.
    :param choose_again: Whether a receipt was sent with a refused form, so it has to be chosen
        once more.
    :return: The page, with the status of the refusal.
    """
    account_id, claim = account_scope(ctx), row.claim if row else None
    begun = claim or draft
    kept = expenses.payout_details(db, account_id, ctx.user.id)
    stored = claim if claim is not None and claim.iban_token else kept
    return render(
        request,
        ctx,
        "expense_form.html",
        error.status if error else 200,
        form=form,
        claim=claim,
        draft=draft,
        choose_again=choose_again,
        path=own_path(ctx),
        own=True,
        people=(),
        centers=expense_form.center_groups(db, account_id, ctx.user, begun),
        hidden=expenses.hidden_centers(db, ctx.user, [begun] if begun else []),
        iban_hint=stored.iban_hint if stored else "",
        kept=kept,
        can_store=data_crypto.available(request.app.state.settings),
        errors=errors_at(error),
        outdated=bool(error and is_outdated(error)),
        today=today(),
        limits=expenses,
    )


@router.get("/new", response_class=HTMLResponse)
def new_own_expense(request: Request, ctx: OwnAccess, db: DbSession) -> HTMLResponse:
    """Shows the form of a new claim, with the remembered account holder.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    kept = expenses.payout_details(db, account_scope(ctx), ctx.user.id)
    return form_page(request, ctx, db, expense_form.new_form(ctx.user, kept))


@router.post("", response_model=None)
def add_own_expense(
    request: Request, ctx: OwnAccess, db: DbSession, form: FormValues, receipt: Receipt
) -> Response:
    """Hands in a claim.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param form: The form.
    :param receipt: The receipt.
    :return: Redirect to the claim, or the form again with what is wrong.
    """
    with refusal_of(db) as refused:
        values = expense_form.read_form(form)
        if receipt is None:
            raise AccountingError(_("Bitte wähle den Beleg aus."), field="receipt")
        enforce(request, "upload", str(ctx.user.id))
        claim = expenses.submit(
            db,
            request.app.state.settings,
            account_scope(ctx),
            ctx.user,
            values,
            receipt,
            ctx.user,
        )
    if refused:
        return form_page(request, ctx, db, form, error=refused[0], choose_again=receipt is not None)
    flash(
        request, _("%(claim)s eingereicht. Der Kassier sieht sie jetzt.") % {"claim": claim.label}
    )
    return redirect_to(own_path(ctx, f"/{claim.id}"))


@router.post("/payout-details/forget", response_model=None)
def forget_own_details(request: Request, ctx: OwnAccess, db: DbSession) -> RedirectResponse:
    """Forgets the bank data the member keeps for the next claim.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        own_path(ctx),
        lambda: expenses.forget_payout_details(db, account_scope(ctx), ctx.user.id),
        _("Bankverbindung vergessen."),
    )


@router.get("/{accounting_expense_claim_id}", response_class=HTMLResponse)
def own_expense_page(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> HTMLResponse:
    """Shows a claim of the member with its state.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :return: The page.
    """
    row = load_own(db, ctx, accounting_expense_claim_id)
    claim = row.claim
    return render(
        request,
        ctx,
        "own_expense.html",
        row=row,
        claim=claim,
        path=own_path(ctx),
        iban=expense_form.shown_iban(request.app.state.settings, claim),
        hidden=expenses.hidden_centers(db, ctx.user, [claim]),
        can_change=claim.status in expenses.OPEN,
        can_delete=claim.status in (*expenses.OPEN, expenses.Status.REJECTED),
    )


@router.get("/{accounting_expense_claim_id}/edit", response_class=HTMLResponse, response_model=None)
def edit_own_expense(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> Response:
    """Shows the form of a claim that can still be changed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :return: The page, or a redirect to the claim once it is approved.
    """
    row = load_own(db, ctx, accounting_expense_claim_id)
    if row.claim.status not in expenses.OPEN:
        return redirect_to(own_path(ctx, f"/{row.claim.id}"))
    return form_page(request, ctx, db, expense_form.form_of(row.claim), row)


@router.post("/{accounting_expense_claim_id}", response_model=None)
def change_own_expense(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    form: FormValues,
    receipt: Receipt,
) -> Response:
    """Changes a claim, or answers the question about it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param form: The form.
    :param receipt: Another receipt, ``None`` keeps the stored one.
    :return: Redirect to the claim, or the form again with what is wrong.
    """
    row = load_own(db, ctx, accounting_expense_claim_id)
    if receipt is not None:
        enforce(request, "upload", str(ctx.user.id))
    with refusal_of(db) as refused:
        claim = expenses.change(
            db,
            request.app.state.settings,
            account_scope(ctx),
            row.claim.id,
            expense_form.read_form(form),
            member=ctx.user,
            upload=receipt,
            answer=form.answer,
            version=expense_form.read_version(form.version),
        )
    if refused:
        row = load_own(db, ctx, accounting_expense_claim_id)
        if row.claim.status not in expenses.OPEN:
            flash(request, str(refused[0]), "danger")
            return redirect_to(own_path(ctx, f"/{row.claim.id}"))
        return form_page(request, ctx, db, form, row, refused[0], choose_again=receipt is not None)
    flash(request, _("Gespeichert."))
    return redirect_to(own_path(ctx, f"/{claim.id}"))


@router.post("/{accounting_expense_claim_id}/delete", response_model=None)
def delete_own_expense(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_claim_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a claim that is not approved yet, or was rejected.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :return: Redirect to the list with a toast.
    """
    claim = load_own(db, ctx, accounting_expense_claim_id).claim
    return page_change(
        request,
        db,
        own_path(ctx),
        lambda: expenses.delete_claim(
            db, request.app.state.settings, account_scope(ctx), claim.id, ctx.user
        ),
        _("Auslage gelöscht."),
    )


@router.get("/{accounting_expense_claim_id}/file")
def own_expense_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_claim_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the receipt of a claim of the member.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_claim_id: The claim.
    :param download: Save instead of showing it.
    :return: The file.
    """
    return send_receipt(request, load_own(db, ctx, accounting_expense_claim_id).claim, download)
