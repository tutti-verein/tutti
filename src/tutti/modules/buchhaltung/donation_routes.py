# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the donations below ``/g/{slug}/accounting/donations`` (#700).

Reading needs ``buchhaltung.lesen``, everything else ``buchhaltung.buchen``. The menu has one entry
"Spenden" with three tabs; the other two are the receipts (``donation_receipt_routes.py``) and the
donors (``donor_routes.py``). The API does the same (``donations_api.py``).
"""

import uuid
from datetime import MINYEAR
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
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import (
    AccountingBankTransaction,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntry,
    BankTransactionStatus,
    CostCenterKind,
    DonationKind,
)
from tutti.modules.buchhaltung import (
    bank_matching,
    cost_centers,
    documents,
    donation_form,
    donation_receipts,
    donation_setup,
    donations,
    donors,
)
from tutti.modules.buchhaltung.access import (
    AccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.donation_form import NEW_DONOR, DonationForm, DonationUpload
from tutti.modules.buchhaltung.donations import DonationRow, DonationState
from tutti.modules.buchhaltung.entry_routes import books_path, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.expense_form import read_version
from tutti.modules.buchhaltung.history import DONATION_KIND
from tutti.modules.buchhaltung.reading import read_id
from tutti.modules.buchhaltung.tax import tax_values
from tutti.purchase import RECEIPT_FIELD
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

Short = Annotated[str, Form(max_length=100)]
DonationFields = Annotated[DonationUpload, Form(media_type="multipart/form-data")]
# Value of the filter "Jahr" for every year
ALL_YEARS = "all"


def donations_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the donations.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/donations…``.
    """
    return books_path(ctx, f"/donations{page}")


def load_donation(db: Session, ctx: GroupContext, donation_id: uuid.UUID) -> DonationRow:
    """Loads a donation of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param donation_id: Id from the path.
    :return: The donation.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donations.find_donation(db, account_scope(ctx), donation_id)
    except UnknownObjectError as error:
        raise not_found() from error


def chosen_year(db: Session, account_id: uuid.UUID, year: str) -> int | None:
    """Reads the filter "Jahr".

    :param db: Database session.
    :param account_id: The account.
    :param year: What the address says.
    :return: The year, ``None`` for all; ``donations.usual_year`` for anything unknown.
    """
    if year == ALL_YEARS:
        return None
    if year.isascii() and year.isdigit() and len(year) == 4 and int(year) >= MINYEAR:
        return int(year)
    return donations.usual_year(db, account_id)


def _state_of(state: str) -> DonationState | None:
    """Reads the filter "Stand".

    :param state: What the address says.
    :return: The state, ``None`` for all.
    """
    return DonationState(state) if state in DonationState else None


# ---- list ----------------------------------------------------------------------------------


@router.get("/donations", response_class=HTMLResponse)
def donations_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=8)] = "",
    state: Annotated[str, Query(max_length=16)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the donations of a calendar year.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: Year or ``all``, ``donations.usual_year`` by default.
    :param state: Only in this state.
    :param q: Search text.
    :param page: Page from 1.
    :return: The page.
    """
    account_id, only = account_scope(ctx), _state_of(state)
    wanted = chosen_year(db, account_id, year)
    q = q.strip()
    setup = donation_setup.read_setup(db, account_id)
    filters = {"year": wanted or ALL_YEARS, "state": only or "", "q": q}
    return render(
        request,
        ctx,
        "donations.html",
        path=donations_path(ctx),
        result=donations.list_donations(db, account_id, year=wanted, state=only, text=q, page=page),
        year=wanted,
        years=donations.years(db, account_id),
        state=only,
        q=q,
        query=urlencode({name: value for name, value in filters.items() if value}),
        problems=donation_setup.problems(setup),
        expires=donation_setup.valid_until(setup.donations)
        if donation_setup.expires_soon(setup.donations)
        else None,
        missing_address=donors.missing_address,
    )


# ---- form ----------------------------------------------------------------------------------


def _open_transaction(
    db: Session, ctx: GroupContext, text: str
) -> AccountingBankTransaction | None:
    """Loads the credit of the bank a donation is booked from.

    :param db: Database session.
    :param ctx: Group context.
    :param text: Id as the address or the form sent it.
    :return: The transaction, ``None`` when nothing was named.
    :raises HTTPException: 404 when the club has none with this id.
    """
    if not text:
        return None
    try:
        return bank_matching.find_transaction(db, account_scope(ctx), uuid.UUID(text))
    except (ValueError, UnknownObjectError) as error:
        raise not_found() from error


def _form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: DonationForm,
    row: DonationRow | None = None,
    error: AccountingError | None = None,
    choose_again: bool = False,
) -> HTMLResponse:
    """Renders the form of a donation.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What the fields show.
    :param row: The donation to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :param choose_again: Whether a file was sent with a refused form.
    :return: The page, with the status of the refusal.
    """
    account_id, donation = account_scope(ctx), row.donation if row else None
    transaction = None if donation else _open_transaction(db, ctx, form.transaction)
    centers = (
        [
            each.center
            for each in cost_centers.list_cost_centers(db, account_id)
            if not each.center.archived
        ]
        if transaction
        else []
    )
    return render(
        request,
        ctx,
        "donation_form.html",
        error.status if error else 200,
        form=form,
        donation=donation,
        transaction=transaction,
        path=donations_path(ctx),
        donors=donors.all_donors(db, account_id),
        new_donor=NEW_DONOR,
        people=donors.register_people(db, account_id, ctx.user),
        entries=[] if transaction else donations.linkable_entries(db, account_id, donation),
        ledgers=donations.income_ledgers(db, account_id) if transaction else [],
        centers={
            kind: found
            for kind in CostCenterKind
            if (found := [each for each in centers if each.kind == kind])
        },
        limits=donations.TEXT_LIMITS,
        donor_limits=donors.TEXT_LIMITS,
        errors=errors_at(error, donations.LINE_FIELDS),
        choose_again=choose_again and not (error and error.field == "receipt"),
        outdated=bool(error and is_outdated(error)),
        today=today(),
    )


@router.get("/donations/new", response_class=HTMLResponse, response_model=None)
def new_donation(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    transaction: Annotated[str, Query(max_length=40)] = "",
    entry: uuid.UUID | None = None,
    donor: uuid.UUID | None = None,
) -> Response:
    """Shows the form for a new donation, filled from where the user comes.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param transaction: Credit of the bank to book as a donation.
    :param entry: Entry the money is booked with.
    :param donor: The donor.
    :return: The page, or a redirect to a transaction that is no open credit.
    """
    account_id = account_scope(ctx)
    form = DonationForm(donated_on=today().isoformat(), donor_id=str(donor or ""))
    credit = _open_transaction(db, ctx, transaction)
    if credit is not None:
        if credit.status != BankTransactionStatus.OPEN or credit.amount <= 0:
            flash(request, _("Nur ein offener Geldeingang kann eine Spende werden."), "danger")
            return redirect_to(books_path(ctx, f"/bank/transactions/{credit.id}"))
        form = form.model_copy(
            update={
                "transaction": transaction,
                "amount": donation_form.amount_text(credit.amount),
                "donated_on": credit.booked_on.isoformat(),
                "name": credit.counterparty[: donors.TEXT_LIMITS["name"]],
                "ledger_account_id": str(donations.usual_ledger(db, account_id) or ""),
            }
        )
    elif entry is not None:
        found = db.get(AccountingEntry, entry)
        if found is None or found.account_id != account_id:
            raise not_found()
        form = form.model_copy(
            update={
                "entry_id": str(found.id),
                "amount": donation_form.amount_text(donations.free_amount(db, found) or None),
                "donated_on": found.booked_on.isoformat(),
                "name": found.counterparty[: donors.TEXT_LIMITS["name"]],
            }
        )
    return _form_page(request, ctx, db, form)


def _sends_document(form: DonationUpload) -> bool:
    """Tells whether a file came with the form that belongs to the donation.

    :param form: The form.
    :return: ``False`` also for money: only a thing has an invoice or a report.
    """
    chosen = form.document is not None and bool(form.document.filename)
    return chosen and form.kind == DonationKind.IN_KIND


def _with_document(
    request: Request, ctx: GroupContext, db: Session, form: DonationUpload
) -> AccountingDocument | None:
    """Stores the invoice or report that came with a thing.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param form: The form.
    :return: The receipt of the books, ``None`` without a file.
    :raises AccountingError: When it is no usable file.
    """
    upload = form.document
    if upload is None or not _sends_document(form):
        return None
    enforce(request, "upload", str(ctx.user.id))
    try:
        return documents.store_document(
            db,
            request.app.state.settings,
            ctx.group,
            upload.file,
            upload.filename,
            documents.DocumentValues(kind=AccountingDocumentKind.DONATION),
            ctx.user,
        )
    except AccountingError as error:
        if error.field == RECEIPT_FIELD:
            error.field = "receipt"  # what the form calls its message
        raise


@router.post("/donations", response_model=None)
def add_donation(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, form: DonationFields
) -> Response:
    """Enters a donation, with a new donor if needed; a credit of the bank is booked with it.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the donation, or the form again with what is wrong.
    """
    transaction = _open_transaction(db, ctx, form.transaction)
    with refusal_of(db) as refused:
        donor_id = donation_form.chosen_donor(db, account_scope(ctx), form, ctx.user)
        if transaction is not None:
            donation = donations.donate_transaction(
                db,
                ctx.group,
                transaction.id,
                donor_id,
                form.purpose,
                read_id(form.ledger_account_id, "ledger_account_id"),
                read_id(form.cost_center_id, "cost_center_id") if form.cost_center_id else None,
                ctx.user,
            )
        else:
            if document := _with_document(request, ctx, db, form):
                form = form.model_copy(update={"document_id": str(document.id)})
            donation = donations.create_donation(
                db, ctx.group, donation_form.read_donation(form, donor_id), ctx.user
            )
    if refused:
        return _form_page(
            request, ctx, db, _without_upload(form), None, refused[0], _sends_document(form)
        )
    flash(request, _("Spende eingetragen."))
    return redirect_to(donations_path(ctx, f"/{donation.id}"))


def _without_upload(form: DonationUpload, document_id: str = "") -> DonationForm:
    """Prepares a refused form: the file that came with it was not kept.

    :param form: The form.
    :param document_id: The receipt the donation had before.
    :return: The fields to show again.
    """
    return form.model_copy(update={"document": None, "document_id": document_id})


# ---- one donation --------------------------------------------------------------------------


@router.get("/donations/{accounting_donation_id}", response_class=HTMLResponse)
def donation_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_donation_id: uuid.UUID
) -> HTMLResponse:
    """Shows a donation with its receipts and what is still to do.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :return: The page.
    """
    row = load_donation(db, ctx, accounting_donation_id)
    donation, account_id = row.donation, account_scope(ctx)
    setup = donation_setup.read_setup(db, account_id)
    return render(
        request,
        ctx,
        "donation.html",
        row=row,
        donation=donation,
        path=donations_path(ctx),
        blocked=donation_receipts.blocked(row),
        address_missing=donors.missing_address(donation.donor),
        problems=donation_setup.problems(setup),
        by_hand=donation.kind != DonationKind.MONEY
        or not donation_setup.machine_ready(setup.donations),
        limit=tax_values(donation.donated_on.year).simplified_donation_limit,
        entries=donations.linkable_entries(db, account_id, donation)
        if donation.kind == DonationKind.MONEY
        else [],
    )


@router.get(
    "/donations/{accounting_donation_id}/edit",
    response_class=HTMLResponse,
    response_model=None,
)
def edit_donation(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, accounting_donation_id: uuid.UUID
) -> Response:
    """Shows the form of a donation that is not confirmed.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :return: The page, or a redirect to the donation while a receipt confirms it.
    """
    row = load_donation(db, ctx, accounting_donation_id)
    if row.receipt is not None:
        return redirect_to(donations_path(ctx, f"/{row.donation.id}"))
    return _form_page(request, ctx, db, donation_form.donation_form_of(row.donation), row)


@router.post("/donations/{accounting_donation_id}", response_model=None)
def change_donation(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    form: DonationFields,
) -> Response:
    """Changes a donation without a valid receipt.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param form: The form.
    :return: Redirect to the donation, or the form again with what is wrong.
    """
    row = load_donation(db, ctx, accounting_donation_id)
    donation_id, kept = row.donation.id, form.document_id
    with refusal_of(db) as refused:
        donor_id = donation_form.chosen_donor(db, account_scope(ctx), form, ctx.user)
        if document := _with_document(request, ctx, db, form):
            form = form.model_copy(update={"document_id": str(document.id)})
        donations.update_donation(
            db,
            ctx.group,
            donation_id,
            donation_form.read_donation(form, donor_id),
            read_version(form.version),
        )
    target = donations_path(ctx, f"/{donation_id}")
    if refused:
        row = load_donation(db, ctx, donation_id)
        if row.receipt is not None:
            flash(request, str(refused[0]), "danger", refused=False)
            return redirect_to(target)
        return _form_page(
            request, ctx, db, _without_upload(form, kept), row, refused[0], _sends_document(form)
        )
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/donations/{accounting_donation_id}/entry", response_model=None)
def link_donation_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    entry_id: Short = "",
    version: Short = "",
) -> RedirectResponse:
    """Says with which entry the money is booked, also after a correction of the entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param entry_id: The entry, empty for none.
    :param version: Change number the page showed.
    :return: Redirect to the donation with a toast.
    """
    donation = load_donation(db, ctx, accounting_donation_id).donation
    return page_change(
        request,
        db,
        donations_path(ctx, f"/{donation.id}"),
        lambda: donations.link_entry(
            db,
            ctx.group,
            donation.id,
            read_id(entry_id, "entry_id") if entry_id else None,
            read_version(version),
        ),
    )


@router.post("/donations/{accounting_donation_id}/delete", response_model=None)
def delete_donation(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    version: Short = "",
) -> RedirectResponse:
    """Deletes a donation that was never confirmed; its entry stays.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param version: Change number the page showed.
    :return: Redirect to the list, or to the donation when it has to stay.
    """
    donation_id = load_donation(db, ctx, accounting_donation_id).donation.id
    with refusal_of(db) as refused:
        donations.delete_donation(db, ctx.group, donation_id, read_version(version))
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(donations_path(ctx, f"/{donation_id}"))
    flash(request, _("Spende gelöscht."))
    return redirect_to(donations_path(ctx))


@router.post("/donations/{accounting_donation_id}/receipt", response_model=None)
def issue_receipt(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    version: Short = "",
) -> RedirectResponse:
    """Issues the receipt for one donation.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param version: Change number the page showed.
    :return: Redirect to the receipt, or to the donation with the reason why there is none.
    """
    donation_id = load_donation(db, ctx, accounting_donation_id).donation.id
    with refusal_of(db) as refused:
        receipt = donation_receipts.issue(
            db,
            request.app.state.settings,
            ctx.group,
            donation_id,
            ctx.user,
            read_version(version),
        )
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(donations_path(ctx, f"/{donation_id}"))
    flash(request, _("%(receipt)s ausgestellt.") % {"receipt": receipt.label})
    return redirect_to(books_path(ctx, f"/donation-receipts/{receipt.id}"))


@router.get("/donations/{accounting_donation_id}/history", response_class=HTMLResponse)
def donation_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a donation.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page.
    :return: The part.
    """
    kind = history_kind_for(ctx, DONATION_KIND)
    donation = load_donation(db, ctx, accounting_donation_id).donation
    return render_history(
        request,
        db,
        ctx,
        kind,
        donation.id,
        url=donations_path(ctx, f"/{donation.id}/history"),
        event=event,
        page=page,
        per_page=per_page,
        group_ids=book_group_ids(db, ctx),
    )


@router.post("/donations/{accounting_donation_id}/history", response_model=None)
def add_donation_correction(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_id: uuid.UUID,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a donation; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_id: The donation.
    :param note: Text of the correction.
    :return: Redirect to the donation.
    """
    kind = history_kind_for(ctx, DONATION_KIND, write=True)
    donation = load_donation(db, ctx, accounting_donation_id).donation
    if note.strip():
        add_correction(db, ctx, kind, donation.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(donations_path(ctx, f"/{donation.id}#verlauf"))
