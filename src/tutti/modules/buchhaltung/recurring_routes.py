# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the recurring entries below ``/g/{slug}/accounting/setup/recurring-entries`` (#1004).

They are part of the administration (``admin_nav``). Whoever reads the books sees the list; a
template only makes drafts, so changing one needs ``buchhaltung.buchen`` like the draft itself. The
form is a page as the one of an entry (``entry_routes.py``) and shown again when it is refused. The
API does the same (``recurring_api.py``).
"""

import uuid
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import AccountingRecurringEntry
from tutti.modules.buchhaltung import entry_form, recurring
from tutti.modules.buchhaltung.access import AccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.entries import TEXT_LIMITS
from tutti.modules.buchhaltung.entry_routes import books_path, load_entry, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.reading import read_day
from tutti.modules.buchhaltung.recurring import RecurringValues
from tutti.modules.buchhaltung.recurring_form import (
    RecurringForm,
    form_from,
    form_of,
    posted_recurring,
    read_recurring,
)

PAGE = "/setup/recurring-entries"

router = APIRouter(prefix=f"/g/{{slug}}/accounting{PAGE}", tags=["accounting"])


def load_recurring(
    db: Session, ctx: GroupContext, recurring_entry_id: uuid.UUID
) -> AccountingRecurringEntry:
    """Loads the recurring entry of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param recurring_entry_id: Id from the path.
    :return: The template with its lines.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return recurring.find_recurring(db, account_scope(ctx), recurring_entry_id)
    except UnknownObjectError as error:
        raise not_found() from error


def saved_message(drafts: int) -> str:
    """Words the toast after a change that may have made drafts at once.

    :param drafts: How many.
    :return: The text.
    """
    if not drafts:
        return _("Gespeichert.")
    return ngettext(
        "Gespeichert. %(num)s fälliger Entwurf wurde angelegt.",
        "Gespeichert. %(num)s fällige Entwürfe wurden angelegt.",
        drafts,
    ) % {"num": drafts}


@router.get("", response_class=HTMLResponse)
def recurring_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    blocked: Annotated[str, Query(max_length=8)] = "",
) -> HTMLResponse:
    """Lists the recurring entries with their next date and what is in its way.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param blocked: Not empty to list only those that could not get their draft.
    :return: The page.
    """
    account_id = account_scope(ctx)
    rows = recurring.list_recurring(db, account_id)
    reasons = recurring.obstacles(db, account_id, rows)
    return render(
        request,
        ctx,
        "recurring.html",
        rows=[row for row in rows if row.id in reasons] if blocked else rows,
        blocked=reasons,
        only_blocked=bool(blocked),
        path=books_path(ctx, PAGE),
    )


# ---- form ----------------------------------------------------------------------------------


def _form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: RecurringForm,
    row: AccountingRecurringEntry | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the form of a recurring entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What the fields show.
    :param row: The template to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :return: The page, with the status of the refusal.
    """
    return render(
        request,
        ctx,
        "recurring_form.html",
        error.status if error else 200,
        recurring=form,
        form=form.entry,
        row=row,
        errors=entry_form.errors_of(form.entry, error),
        choices=entry_form.choices(db, account_scope(ctx), form.entry, with_documents=False),
        limits={**TEXT_LIMITS, "name": recurring.NAME_LENGTH},
        path=books_path(ctx, PAGE),
    )


def _save(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: RecurringForm,
    row_id: uuid.UUID | None = None,
) -> HTMLResponse | RedirectResponse:
    """Saves the form.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What was typed.
    :param row_id: Id of the template to change, ``None`` for a new one.
    :return: Redirect to the list, or the form again with the reason.
    :raises HTTPException: 404 for a template of another club.
    """
    try:
        values = read_recurring(form)
        if row_id is None:
            _row, drafts = recurring.create_recurring(db, ctx.group, values, ctx.user)
        else:

            def change(now: RecurringValues) -> RecurringValues:
                """Leaves the next date alone when the user did not touch it.

                The form may have been open while the nightly run moved it on.

                :param now: The current values.
                :return: The new ones.
                """
                if form.entry.booked_on != form.seen_on:
                    return values
                kept = replace(values.entry, booked_on=now.entry.booked_on)
                return replace(values, entry=kept)

            _row, drafts = recurring.update_recurring(db, ctx.group, row_id, change)
    except UnknownObjectError as error:
        db.rollback()
        raise not_found() from error
    except AccountingError as error:
        db.rollback()
        current = load_recurring(db, ctx, row_id) if row_id else None
        return _form_page(request, ctx, db, form, current, error)
    db.commit()
    flash(request, saved_message(drafts))
    return redirect_to(books_path(ctx, PAGE))


@router.get("/new", response_class=HTMLResponse)
def new_recurring(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, entry: uuid.UUID | None = None
) -> HTMLResponse:
    """Shows the form for a new recurring entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param entry: Entry to start from.
    :return: The form.
    """
    if entry:
        form = form_from(db, load_entry(db, ctx, entry))
    else:
        form = RecurringForm(entry=entry_form.new_form(db, account_scope(ctx)))
    return _form_page(request, ctx, db, form)


@router.post("", response_model=None)
def add_recurring(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    form: Annotated[RecurringForm, Depends(posted_recurring)],
) -> HTMLResponse | RedirectResponse:
    """Creates a recurring entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the list, or the form again.
    """
    return _save(request, ctx, db, form)


@router.get("/{recurring_entry_id}", response_class=HTMLResponse)
def edit_recurring(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, recurring_entry_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form of a recurring entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param recurring_entry_id: The template.
    :return: The form.
    """
    row = load_recurring(db, ctx, recurring_entry_id)
    return _form_page(request, ctx, db, form_of(row), row)


@router.post("/{recurring_entry_id}", response_model=None)
def change_recurring(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    recurring_entry_id: uuid.UUID,
    form: Annotated[RecurringForm, Depends(posted_recurring)],
) -> HTMLResponse | RedirectResponse:
    """Changes a recurring entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param recurring_entry_id: The template.
    :param form: The form.
    :return: Redirect to the list, or the form again.
    """
    return _save(request, ctx, db, form, recurring_entry_id)


# ---- skip, delete --------------------------------------------------------------------------


@router.post("/{recurring_entry_id}/skip", response_model=None)
def skip_recurring(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    recurring_entry_id: uuid.UUID,
    next_on: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Leaves the next date of a recurring entry out.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param recurring_entry_id: The template.
    :param next_on: The date the page showed.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, PAGE),
        lambda: recurring.skip_date(
            db, ctx.group, recurring_entry_id, read_day(next_on, "next_on")
        ),
        _("Der Termin wird ausgelassen."),
    )


@router.post("/{recurring_entry_id}/delete", response_model=None)
def delete_recurring(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, recurring_entry_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a recurring entry; the entries made from it stay.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param recurring_entry_id: The template.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, PAGE),
        lambda: recurring.delete_recurring(db, ctx.group, recurring_entry_id),
        _("Wiederkehrende Buchung gelöscht."),
    )
