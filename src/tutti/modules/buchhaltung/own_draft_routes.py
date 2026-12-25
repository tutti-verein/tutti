# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the drafts of "Meine Auslagen" below ``/g/{slug}/accounting/my-expenses/drafts`` (#707).

A member keeps a claim they have only begun and hands it in once the receipt is there. The form is
the one of a claim with a second button. A personal router like ``own_expense_routes.py``, and it
comes before that one. The draft of somebody else answers 404, whichever right one has. The API does
the same (``own_drafts_api.py``).
"""

import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import AccountingExpenseDraft
from tutti.modules.buchhaltung import expense_drafts, expense_form, expenses
from tutti.modules.buchhaltung.access import account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of, send_receipt
from tutti.modules.buchhaltung.own_expense_routes import (
    FormValues,
    OwnAccess,
    Receipt,
    form_page,
    own_path,
)
from tutti.modules.buchhaltung.setup import lock_books
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting/my-expenses/drafts", tags=["accounting"])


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


@router.post("", response_model=None)
def add_own_draft(
    request: Request, ctx: OwnAccess, db: DbSession, form: FormValues, receipt: Receipt
) -> Response:
    """Keeps the form of a new claim as a draft.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param form: The form, where anything may be missing.
    :param receipt: The receipt, if it is there already.
    :return: Redirect to the draft, or the form again with what is wrong.
    """
    if receipt is not None:
        enforce(request, "upload", str(ctx.user.id))
    with refusal_of(db) as refused:
        draft = expense_drafts.create_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            ctx.user,
            expense_form.read_draft(form),
            receipt,
        )
    if refused:
        return form_page(request, ctx, db, form, error=refused[0], choose_again=receipt is not None)
    flash(request, _("Entwurf gespeichert. Nur du siehst ihn, bis du ihn einreichst."))
    return redirect_to(own_path(ctx, f"/drafts/{draft.id}"))


@router.get("/{accounting_expense_draft_id}", response_class=HTMLResponse)
def own_draft_page(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_draft_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form of a draft, with the remembered account holder.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_draft_id: The draft.
    :return: The page.
    """
    draft = load_draft(db, ctx, accounting_expense_draft_id)
    kept = expenses.payout_details(db, account_scope(ctx), ctx.user.id)
    form = expense_form.new_form(ctx.user, kept, draft)
    return form_page(request, ctx, db, form, draft=draft)


@router.post("/{accounting_expense_draft_id}", response_model=None)
def change_own_draft(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    form: FormValues,
    receipt: Receipt,
) -> Response:
    """Saves the form of a draft without handing it in.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_draft_id: The draft.
    :param form: The form.
    :param receipt: The receipt or another one, ``None`` keeps what is there.
    :return: Redirect to the draft, or the form again with what is wrong.
    """
    draft = load_draft(db, ctx, accounting_expense_draft_id)
    if receipt is not None:
        enforce(request, "upload", str(ctx.user.id))
    with refusal_of(db) as refused:
        expense_drafts.change_draft(
            db,
            request.app.state.settings,
            account_scope(ctx),
            draft.id,
            ctx.user,
            expense_form.read_draft(form),
            upload=receipt,
            version=expense_form.read_version(form.version),
        )
    if refused:
        draft = load_draft(db, ctx, accounting_expense_draft_id)
        return form_page(
            request, ctx, db, form, None, refused[0], draft, choose_again=receipt is not None
        )
    flash(request, _("Entwurf gespeichert."))
    return redirect_to(own_path(ctx, f"/drafts/{accounting_expense_draft_id}"))


@router.post("/{accounting_expense_draft_id}/submit", response_model=None)
def submit_own_draft(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    form: FormValues,
    receipt: Receipt,
) -> Response:
    """Hands in a draft with what the form says now.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_draft_id: The draft.
    :param form: The form.
    :param receipt: The receipt or another one, ``None`` takes the one of the draft.
    :return: Redirect to the claim, or the form again with what is wrong.
    """
    account_id, draft_id = account_scope(ctx), accounting_expense_draft_id
    settings = request.app.state.settings
    # Before the look, so of two at once the second finds the claim of the first
    lock_books(db, account_id)
    before = expense_drafts.handed_in(db, account_id, draft_id, ctx.user)
    if before is not None:
        # Sent twice, for example by a double click
        return redirect_to(own_path(ctx, f"/{before.id}"))
    draft = load_draft(db, ctx, draft_id)
    if receipt is not None:
        enforce(request, "upload", str(ctx.user.id))
    with refusal_of(db) as refused:
        values = expense_form.read_draft(form)
        version = expense_form.read_version(form.version)
        expense_drafts.change_draft(
            db, settings, account_id, draft_id, ctx.user, values, upload=receipt, version=version
        )
        bank = expense_drafts.BankData(form.iban, form.account_holder, bool(form.remember))
        claim = expense_drafts.submit_draft(db, settings, account_id, draft_id, ctx.user, bank)
    if refused:
        draft = load_draft(db, ctx, draft_id)
        return form_page(
            request, ctx, db, form, None, refused[0], draft, choose_again=receipt is not None
        )
    flash(
        request, _("%(claim)s eingereicht. Der Kassier sieht sie jetzt.") % {"claim": claim.label}
    )
    return redirect_to(own_path(ctx, f"/{claim.id}"))


@router.post("/{accounting_expense_draft_id}/delete", response_model=None)
def delete_own_draft(
    request: Request, ctx: OwnAccess, db: DbSession, accounting_expense_draft_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a draft with its receipt.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_draft_id: The draft.
    :return: Redirect to the list with a toast.
    """
    draft = load_draft(db, ctx, accounting_expense_draft_id)
    return page_change(
        request,
        db,
        own_path(ctx),
        lambda: expense_drafts.delete_draft(
            db, request.app.state.settings, account_scope(ctx), draft.id, ctx.user
        ),
        _("Entwurf gelöscht."),
    )


@router.get("/{accounting_expense_draft_id}/file")
def own_draft_file(
    request: Request,
    ctx: OwnAccess,
    db: DbSession,
    accounting_expense_draft_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the receipt of a draft.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_expense_draft_id: The draft.
    :param download: Save instead of showing it.
    :return: The file.
    """
    return send_receipt(request, load_draft(db, ctx, accounting_expense_draft_id), download)
