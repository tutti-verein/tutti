# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page "Spendenbescheinigung" below ``/g/{slug}/accounting/setup/donations`` (#700).

Part of the administration like the other pages of the setup (``setup_routes.py``): whoever reads
the books sees it, changing needs ``buchhaltung.einrichten``. A refused form comes back with
everything that was entered. The API does the same (``donation_setup_api.py``).
"""

from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import AccountingDonationSettings, DonationReceiptKind, NoticeKind
from tutti.modules.buchhaltung import donation_receipts, donation_setup, setup
from tutti.modules.buchhaltung.access import SETUP, AccountingSetupAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.donation_receipt_routes import send_pdf
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.reading import read_day, read_optional
from tutti.modules.buchhaltung.setup_routes import render, setup_path
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting/setup/donations", tags=["accounting"])

Text = Annotated[str, Field(max_length=1000)]
PAGE = "/donations"


class DonationSetupForm(BaseModel):
    """The form of the settings; the names are those of ``AccountingDonationSettings``."""

    club_name: Text = ""
    street: Text = ""
    postal_code: Text = ""
    city: Text = ""
    notice_kind: Text = ""
    notice_date: Text = ""
    notice_period: Text = ""
    purposes: Text = ""
    fees_deductible: Text = ""
    machine_reported_on: Text = ""
    signer: Text = ""

    @classmethod
    def of(cls, row: AccountingDonationSettings) -> "DonationSetupForm":
        """Fills the form with what is stored.

        :param row: The settings.
        :return: The form.
        """
        return cls(
            club_name=row.club_name,
            street=row.street,
            postal_code=row.postal_code,
            city=row.city,
            notice_kind=row.notice_kind.value if row.notice_kind else "",
            notice_date=row.notice_date.isoformat() if row.notice_date else "",
            notice_period=row.notice_period,
            purposes=row.purposes,
            fees_deductible="1" if row.fees_deductible else "",
            machine_reported_on=row.machine_reported_on.isoformat()
            if row.machine_reported_on
            else "",
            signer=row.signer,
        )


@router.get("", response_class=HTMLResponse)
def donation_setup_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows what the receipts say about the club and whether it may issue some.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    return _setup_page(request, ctx, db)


def _setup_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: DonationSetupForm | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the page "Spendenbescheinigung".

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param form: What was entered and refused, ``None`` shows what is stored.
    :param error: Why it was refused.
    :return: The page, with the status of ``error``.
    """
    account_id = account_scope(ctx)
    found = donation_setup.read_setup(db, account_id)
    return render(
        request,
        ctx,
        "setup_donations.html",
        error=error,
        form=form or DonationSetupForm.of(found.donations),
        settings=found.donations,
        books=setup.settings_of(db, account_id),
        problems=donation_setup.problems(found),
        valid_until=donation_setup.valid_until(found.donations),
        expires=donation_setup.expires_soon(found.donations),
        machine_ready=donation_setup.machine_ready(found.donations),
        limits=donation_setup.TEXT_LIMITS,
        valid_years=donation_setup.VALID_YEARS,
        today=today(),
    )


@router.post("", response_model=None)
def save_donation_setup(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[DonationSetupForm, Form()],
) -> Response:
    """Saves the settings.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the page with a toast, or the page with what was entered and why it was
        refused.
    """
    with refusal_of(db) as refused:
        values = form.model_dump()
        for name in ("notice_date", "machine_reported_on"):
            values[name] = read_day(values[name], name) if values[name] else None
        values["notice_kind"] = read_optional(NoticeKind, form.notice_kind, "notice_kind")
        values["fees_deductible"] = bool(form.fees_deductible)
        donation_setup.update(db, account_scope(ctx), values)
    if refused:
        return _setup_page(request, ctx, db, form, refused[0])
    flash(request, _("Gespeichert."))
    return redirect_to(setup_path(ctx, PAGE))


@router.get("/signature")
def signature_file(request: Request, ctx: AccountingSetupAccess, db: DbSession) -> Response:
    """Shows the picture of the signature to who may change it.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :return: The picture.
    """
    return send_signature(request, ctx, db)


def send_signature(request: Request, ctx: GroupContext, db: Session) -> Response:
    """Builds the answer with the picture of the signature, for the page and the API.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :return: The picture.
    :raises HTTPException: 404 when there is none.
    """
    key = donation_setup.read_setup(db, account_scope(ctx)).donations.signature_key
    if key is None:
        raise not_found()
    try:
        return file_store(request.app.state.settings).response(
            request, key, "image/png", {"Cache-Control": "no-store"}
        )
    except FileNotFoundError as error:
        raise not_found() from error


@router.post("/signature", response_model=None)
def store_signature(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, picture: UploadFile | None = None
) -> RedirectResponse:
    """Stores the picture of the signature.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param picture: PNG or JPEG.
    :return: Redirect to the page with a toast.
    """

    def change() -> None:
        """Checks and stores the picture."""
        if picture is None or not picture.filename:
            raise AccountingError(_("Bitte wähle ein Bild aus."), field="picture")
        enforce(request, "upload", str(ctx.user.id))
        donation_setup.store_signature(
            db, request.app.state.settings, account_scope(ctx), picture.file
        )

    return page_change(request, db, setup_path(ctx, PAGE), change)


@router.post("/signature/delete", response_model=None)
def remove_signature(
    request: Request, ctx: AccountingSetupAccess, db: DbSession
) -> RedirectResponse:
    """Deletes the picture of the signature; from then on receipts are signed by hand.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, PAGE),
        lambda: donation_setup.remove_signature(db, request.app.state.settings, account_scope(ctx)),
        _("Unterschrift entfernt."),
    )


@router.get("/sample")
def sample_receipt(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    kind: Annotated[DonationReceiptKind, Query()] = DonationReceiptKind.MONEY,
) -> Response:
    """Shows a specimen with the settings of the club, marked "MUSTER".

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param kind: The template.
    :return: The PDF, or a redirect to the page while something is missing.
    """
    with refusal_of(db) as refused:
        content = donation_receipts.sample(
            db,
            request.app.state.settings,
            account_scope(ctx),
            kind,
            with_signature=ctx.can(SETUP),
        )
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(setup_path(ctx, PAGE))
    return send_pdf(f"muster-{kind.value}.pdf", content, download=False)
