# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the donation receipts below ``/g/{slug}/accounting/donation-receipts`` (#700).

Whoever reads the books sees and downloads them, issuing, cancelling and mailing need
``buchhaltung.buchen``. A single donation is confirmed on its own page (``donation_routes.py``),
here the receipts of a whole year are issued, printed and sent. The API does the same
(``donation_receipts_api.py``).
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.mail import mail_enabled
from tutti.models import AccountingDonationReceipt
from tutti.modules.buchhaltung import donation_receipts, donation_setup, donations
from tutti.modules.buchhaltung.access import AccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.donation_routes import ALL_YEARS, chosen_year
from tutti.modules.buchhaltung.donations import DonationState
from tutti.modules.buchhaltung.entry_routes import books_path, render
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.reading import read_id, read_number

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

Short = Annotated[str, Form(max_length=100)]


def receipts_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the receipts.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/donation-receipts…``.
    """
    return books_path(ctx, f"/donation-receipts{page}")


def load_receipt(
    db: Session, ctx: GroupContext, receipt_id: uuid.UUID
) -> AccountingDonationReceipt:
    """Loads a receipt of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param receipt_id: Id from the path.
    :return: The receipt.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donation_receipts.find_receipt(db, account_scope(ctx), receipt_id)
    except UnknownObjectError as error:
        raise not_found() from error


def send_pdf(name: str, content: bytes, *, download: bool = True) -> Response:
    """Sends a PDF about donations.

    :param name: File name.
    :param content: The PDF.
    :param download: Save instead of showing it in the browser.
    :return: The file; no cache keeps the name and address in it.
    """
    disposition = "attachment" if download else "inline"
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


# ---- a year --------------------------------------------------------------------------------


@router.get("/donation-receipts", response_class=HTMLResponse)
def receipts_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=8)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the receipts of a year and says what is still to confirm.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: Year of the donations or ``all``, ``donations.usual_year`` by default.
    :param q: Search text.
    :param page: Page from 1.
    :return: The page.
    """
    account_id, q = account_scope(ctx), q.strip()
    wanted = chosen_year(db, account_id, year)
    settings = request.app.state.settings
    return render(
        request,
        ctx,
        "donation_receipts.html",
        path=receipts_path(ctx),
        result=donation_receipts.list_receipts(db, account_id, year=wanted, text=q, page=page),
        year=wanted,
        years=donations.years(db, account_id),
        q=q,
        query=urlencode({"year": wanted or ALL_YEARS, **({"q": q} if q else {})}),
        to_confirm=donations.list_donations(
            db, account_id, year=wanted, state=DonationState.OPEN, page_size=1
        ),
        unsent=donation_receipts.count_unsent(db, account_id, wanted)
        if wanted and mail_enabled(settings)
        else 0,
        problems=donation_setup.problems(donation_setup.read_setup(db, account_id)),
        max_donors=donation_receipts.MAX_DONORS,
    )


@router.post("/donation-receipts", response_model=None)
def issue_receipts(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    year: Short = "",
    donor_id: Short = "",
) -> RedirectResponse:
    """Issues what is still missing for a year, for one donor or for all.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param year: Year of the donations.
    :param donor_id: The donor, empty for all.
    :return: Redirect to the list or to the donor, with what was issued and what was not.
    """
    donor = None
    with refusal_of(db) as refused:
        donor = read_id(donor_id, "donor_id") if donor_id else None
        result = donation_receipts.issue_year(
            db,
            request.app.state.settings,
            ctx.group,
            read_number(year, "year"),
            ctx.user,
            donor,
        )
    target = books_path(ctx, f"/donors/{donor}") if donor else receipts_path(ctx, f"?year={year}")
    if refused:
        flash(request, str(refused[0]), "danger", field=refused[0].field)
        return redirect_to(target if donor or refused[0].field != "year" else receipts_path(ctx))
    count = len(result.receipts)
    if count:
        flash(
            request,
            ngettext(
                "%(num)s Bestätigung ausgestellt.", "%(num)s Bestätigungen ausgestellt.", count
            )
            % {"num": count},
        )
    elif not result.skipped:
        flash(request, _("Für dieses Jahr ist alles bestätigt."))
    if result.remaining:
        flash(
            request,
            ngettext(
                "%(num)s Spender fehlt noch. Bitte stelle noch einmal aus.",
                "%(num)s Spender fehlen noch. Bitte stelle noch einmal aus.",
                result.remaining,
            )
            % {"num": result.remaining},
            "warning",
        )
    if result.skipped:
        names = sorted({each.donor.name for each in result.skipped}, key=str.casefold)
        flash(
            request,
            _("Ohne Bestätigung, weil Anschrift oder Buchung fehlt: %(names)s")
            % {"names": ", ".join(names[:5]) + (" …" if len(names) > 5 else "")},
            "warning",
        )
    return redirect_to(target)


@router.get("/donation-receipts/print")
def print_receipts(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[int, Query(ge=1900, le=2999)],
) -> Response:
    """Sends all valid receipts of a year in one PDF, for printing and signing.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: Year of the donations.
    :return: The PDF, or a redirect to the list when there is nothing to print.
    """
    with refusal_of(db) as refused:
        content = donation_receipts.merged_pdf(
            db, request.app.state.settings, account_scope(ctx), year
        )
    if refused or content is None:
        text = str(refused[0]) if refused else _("Für dieses Jahr gibt es keine Bestätigungen.")
        flash(request, text, "danger", refused=False)
        return redirect_to(receipts_path(ctx, f"?year={year}"))
    return send_pdf(f"zuwendungsbestaetigungen-{year}.pdf", content)


@router.post("/donation-receipts/mail", response_model=None)
def mail_receipts(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, year: Short = ""
) -> RedirectResponse:
    """Sends every receipt of a year that was not sent yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param year: Year of the donations.
    :return: Redirect to the list with a toast.
    """
    with refusal_of(db) as refused:
        queued, without = donation_receipts.queue_year(
            db, request.app.state.settings, account_scope(ctx), read_number(year, "year")
        )
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(receipts_path(ctx))
    flash(
        request,
        ngettext(
            "%(num)s Bestätigung wird verschickt.",
            "%(num)s Bestätigungen werden verschickt.",
            queued,
        )
        % {"num": queued},
    )
    if without:
        flash(
            request,
            ngettext(
                "Bei %(num)s Bestätigung fehlt die E-Mail-Adresse des Spenders.",
                "Bei %(num)s Bestätigungen fehlt die E-Mail-Adresse des Spenders.",
                without,
            )
            % {"num": without},
            "warning",
        )
    return redirect_to(receipts_path(ctx, f"?year={year}"))


# ---- one receipt ---------------------------------------------------------------------------


@router.get("/donation-receipts/{accounting_donation_receipt_id}", response_class=HTMLResponse)
def receipt_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
) -> HTMLResponse:
    """Shows a receipt with its PDF and what can be done with it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_donation_receipt_id: The receipt.
    :return: The page.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    return render(
        request,
        ctx,
        "donation_receipt.html",
        receipt=receipt,
        path=receipts_path(ctx),
        replaced_by=donation_receipts.replaced_by(db, receipt),
        mail_blocked=donation_receipts.mail_blocked(request.app.state.settings, receipt),
        unbooked=[
            row.donation
            for row in donations.load_rows(db, [each.id for each in receipt.donations])
            if not row.booked
        ]
        if receipt.cancelled_at is None
        else [],
        max_reason=donation_receipts.MAX_REASON,
    )


@router.get("/donation-receipts/{accounting_donation_receipt_id}/file")
def receipt_file(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the PDF exactly as it was issued.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_donation_receipt_id: The receipt.
    :param download: Save instead of showing it.
    :return: The PDF, or a redirect to the receipt when the file is missing or was changed.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    with refusal_of(db) as refused:
        content = donation_receipts.read_pdf(request.app.state.settings, receipt)
    if refused:
        flash(request, str(refused[0]), "danger", refused=False)
        return redirect_to(receipts_path(ctx, f"/{receipt.id}"))
    return send_pdf(donation_receipts.filename(receipt), content, download=download)


@router.post("/donation-receipts/{accounting_donation_receipt_id}/cancel", response_model=None)
def cancel_receipt(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
    reason: Annotated[str, Form(max_length=2000)] = "",
) -> RedirectResponse:
    """Cancels a receipt; it stays with its number.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_receipt_id: The receipt.
    :param reason: Why.
    :return: Redirect to the receipt with a toast.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    return page_change(
        request,
        db,
        receipts_path(ctx, f"/{receipt.id}"),
        lambda: donation_receipts.cancel(db, ctx.group, receipt.id, reason, ctx.user),
        _("%(receipt)s storniert.") % {"receipt": receipt.label},
    )


@router.post("/donation-receipts/{accounting_donation_receipt_id}/mail", response_model=None)
def mail_receipt(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
    email: Annotated[str, Form(max_length=300)] = "",
) -> RedirectResponse:
    """Sends a receipt to the donor by mail.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_donation_receipt_id: The receipt.
    :param email: Address, empty for the one of the donor.
    :return: Redirect to the receipt with a toast.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    return page_change(
        request,
        db,
        receipts_path(ctx, f"/{receipt.id}"),
        lambda: donation_receipts.queue_mail(
            db, request.app.state.settings, account_scope(ctx), receipt.id, email
        ),
        _("%(receipt)s wird verschickt.") % {"receipt": receipt.label},
    )
