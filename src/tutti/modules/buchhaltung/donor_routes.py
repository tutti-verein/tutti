# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the donors below ``/g/{slug}/accounting/donors`` (#700).

Name and address of a donor show to whoever reads the books, also those that come from the member
register: the receipts carry them anyway. Choosing a person from the register needs the right to
read it (``donors.register_people``). The API does the same (``donors_api.py``).
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.error_codes import is_outdated
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.buchhaltung import (
    donation_form,
    donation_receipts,
    donation_setup,
    donations,
    donors,
)
from tutti.modules.buchhaltung.access import AccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.donation_form import DonorForm
from tutti.modules.buchhaltung.donors import DonorRow
from tutti.modules.buchhaltung.entry_routes import books_path, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.expense_form import read_version

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

DonorFields = Annotated[DonorForm, Form()]


def donors_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the donors.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/donors…``.
    """
    return books_path(ctx, f"/donors{page}")


def load_donor(db: Session, ctx: GroupContext, donor_id: uuid.UUID) -> DonorRow:
    """Loads a donor of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param donor_id: Id from the path.
    :return: The donor.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donors.find_donor(db, account_scope(ctx), donor_id)
    except UnknownObjectError as error:
        raise not_found() from error


@router.get("/donors", response_class=HTMLResponse)
def donors_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the donors of the club.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param q: Search text.
    :param page: Page from 1.
    :return: The page.
    """
    q = q.strip()
    return render(
        request,
        ctx,
        "donors.html",
        path=donors_path(ctx),
        result=donors.list_donors(db, account_scope(ctx), text=q, page=page),
        q=q,
        query=urlencode({"q": q}) if q else "",
        missing_address=donors.missing_address,
    )


def _form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: DonorForm,
    row: DonorRow | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the form of a donor.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What the fields show.
    :param row: The donor to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :return: The page, with the status of the refusal.
    """
    return render(
        request,
        ctx,
        "donor_form.html",
        error.status if error else 200,
        form=form,
        donor=row.donor if row else None,
        path=donors_path(ctx),
        people=donors.register_people(db, account_scope(ctx), ctx.user),
        donor_limits=donors.TEXT_LIMITS,
        errors=errors_at(error),
        outdated=bool(error and is_outdated(error)),
    )


@router.get("/donors/new", response_class=HTMLResponse)
def new_donor(request: Request, ctx: AccountingWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the form for a new donor.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :return: The page.
    """
    return _form_page(request, ctx, db, DonorForm())


@router.post("/donors", response_model=None)
def add_donor(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, form: DonorFields
) -> Response:
    """Enters a donor.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the donor, or the form again with what is wrong.
    """
    with refusal_of(db) as refused:
        donor = donors.create_donor(
            db, account_scope(ctx), donation_form.read_donor(form), ctx.user
        )
    if refused:
        return _form_page(request, ctx, db, form, error=refused[0])
    flash(request, _("%(name)s eingetragen.") % {"name": donor.name})
    return redirect_to(donors_path(ctx, f"/{donor.id}"))


@router.get("/donors/{accounting_donor_id}", response_class=HTMLResponse)
def donor_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_donor_id: uuid.UUID
) -> HTMLResponse:
    """Shows a donor with the donations and receipts.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_donor_id: The donor.
    :return: The page.
    """
    row, account_id = load_donor(db, ctx, accounting_donor_id), account_scope(ctx)
    gifts = donations.list_donations(db, account_id, donor_id=row.donor.id, page_size=200)
    ready = [each for each in gifts.rows if not donation_receipts.blocked(each)]
    return render(
        request,
        ctx,
        "donor.html",
        row=row,
        donor=row.donor,
        path=donors_path(ctx),
        gifts=gifts,
        receipts=donation_receipts.list_receipts(
            db, account_id, donor_id=row.donor.id, page_size=200
        ).rows,
        # Years with something to confirm, the newest first
        open_years=sorted({each.donation.donated_on.year for each in ready}, reverse=True),
        problems=donation_setup.problems(donation_setup.read_setup(db, account_id)),
        address_missing=donors.missing_address(row.donor),
        this_year=today().year,
    )


@router.get("/donors/{accounting_donor_id}/edit", response_class=HTMLResponse)
def edit_donor(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, accounting_donor_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form of a donor.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donor_id: The donor.
    :return: The page.
    """
    row = load_donor(db, ctx, accounting_donor_id)
    return _form_page(request, ctx, db, donation_form.donor_form_of(row.donor), row)


@router.post("/donors/{accounting_donor_id}", response_model=None)
def change_donor(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donor_id: uuid.UUID,
    form: DonorFields,
) -> Response:
    """Changes a donor; receipts issued before keep the former name and address.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donor_id: The donor.
    :param form: The form.
    :return: Redirect to the donor, or the form again with what is wrong.
    """
    donor_id = load_donor(db, ctx, accounting_donor_id).donor.id
    with refusal_of(db) as refused:
        donors.update_donor(
            db,
            account_scope(ctx),
            donor_id,
            donation_form.read_donor(form),
            ctx.user,
            read_version(form.version),
        )
    if refused:
        return _form_page(request, ctx, db, form, load_donor(db, ctx, donor_id), refused[0])
    flash(request, _("Gespeichert."))
    return redirect_to(donors_path(ctx, f"/{donor_id}"))


@router.post("/donors/{accounting_donor_id}/delete", response_model=None)
def delete_donor(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donor_id: uuid.UUID,
    version: Annotated[str, Form(max_length=100)] = "",
) -> RedirectResponse:
    """Deletes a donor without donations.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donor_id: The donor.
    :param version: Change number the page showed.
    :return: Redirect to the list, or to the donor when it has to stay.
    """
    donor_id = load_donor(db, ctx, accounting_donor_id).donor.id
    with refusal_of(db) as refused:
        donors.delete_donor(db, account_scope(ctx), donor_id, read_version(version))
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(donors_path(ctx, f"/{donor_id}"))
    flash(request, _("Spender gelöscht."))
    return redirect_to(donors_path(ctx))
