# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of what members owe the club (#720).

``/g/{slug}/register/fee-charges`` lists the charges of the closed fee runs in tabs (open, paid,
all) with search and sum. Payments by transfer or in cash are written down for one or several of
them; when the club keeps its books in Tutti, transactions of the bank statement are suggested.
Everything needs ``mitglieder.beitraege``.
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.models import FeeChargeStatus, PaymentMethod
from tutti.modules.mitglieder import fee_charges as service
from tutti.modules.mitglieder import fee_runs
from tutti.modules.mitglieder.access import RegisterFeesAccess, account_scope
from tutti.modules.mitglieder.fee_entities import shown_names
from tutti.modules.mitglieder.fee_periods import period_label
from tutti.modules.mitglieder.fee_routes import METHOD_LABELS, form_day, refuse
from tutti.modules.mitglieder.fees import RegisterFeeError
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/fee-charges", tags=["register"])

PER_PAGE = 50
TABS = {
    "open": FeeChargeStatus.OPEN,
    "paid": FeeChargeStatus.PAID,
    "waived": FeeChargeStatus.WAIVED,
    "all": None,
}


def charges_path(ctx: GroupAccess) -> str:
    """Builds the path of the list.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/fee-charges``.
    """
    return f"/g/{ctx.group.slug}/register/fee-charges"


@router.get("", response_model=None)
def charges_page(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    tab: Annotated[str, Query(max_length=10)] = "open",
    q: Annotated[str, Query(max_length=100)] = "",
    run: Annotated[uuid.UUID | None, Query()] = None,
    entity: Annotated[str, Query(max_length=40)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse | RedirectResponse:
    """Lists what members owe or paid.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param tab: ``open``, ``paid``, ``waived`` or ``all``; anything else counts as ``open``.
    :param q: Part of a name or member number.
    :param run: Only what this run charged or collected.
    :param entity: Books of a legal entity, only what is owed to it; anything unknown counts as
        all.
    :param page: Page of the list.
    :return: The page.
    """
    tab = tab if tab in TABS else "open"
    chosen = None
    if run is not None:
        try:
            chosen = fee_runs.find_run(db, account_scope(ctx), run)
        except RegisterFeeError as error:
            return refuse(request, error, charges_path(ctx))
    names = shown_names(db, account_scope(ctx))
    books_id = next((each for each in names if str(each) == entity), None)
    rows, total, amount = service.list_charges(
        db,
        account_scope(ctx),
        status=TABS[tab],
        run_id=run,
        books_id=books_id,
        search=q,
        limit=PER_PAGE,
        offset=(page - 1) * PER_PAGE,
    )
    filters = {"q": q.strip(), "run": str(run or ""), "entity": str(books_id or "")}
    kept = {name: value for name, value in filters.items() if value}
    return templates.TemplateResponse(
        request,
        "mitglieder/fee_charges.html",
        {
            "ctx": ctx,
            "charges": rows,
            "total": total,
            "amount": amount,
            "debit_payers": service.debit_payers(db, rows),
            # Only where they help: on the first page of what is open
            "matches": service.matches(db, ctx) if tab == "open" and not kept else [],
            "tab": tab,
            "q": q,
            "run": chosen,
            "entity_names": names,
            "entity": books_id,
            "page": page,
            "pages": max(1, -(-total // PER_PAGE)),
            "query": urlencode({"tab": tab} | kept),
            "kept": f"&{urlencode(kept)}" if kept else "",
            "path": charges_path(ctx),
            "runs_url": f"/g/{ctx.group.slug}/register/fee-runs",
            "people_url": f"/g/{ctx.group.slug}/register/people",
            "method_labels": METHOD_LABELS,
            "period_label": period_label,
            "today": today(),
            "reason_length": service.MAX_REASON,
        },
    )


@router.post("/payments", response_model=None)
def record_payment_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    charge_id: Annotated[list[uuid.UUID] | None, Form()] = None,
    paid_on: Annotated[str, Form(max_length=20)] = "",
    method: Annotated[str, Form(max_length=20)] = "transfer",
    bank_transaction_id: Annotated[str, Form(max_length=40)] = "",
) -> RedirectResponse:
    """Writes down that charges were paid by transfer or in cash.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param charge_id: The ticked charges.
    :param paid_on: Day the money came; not needed with a transaction.
    :param method: Transfer or cash.
    :param bank_transaction_id: The suggested transaction, empty for a payment by hand.
    :return: Redirect to the list with a toast.
    """
    try:
        charges = service.record_payment(
            db,
            ctx,
            charge_id or [],
            paid_on=None if bank_transaction_id else form_day(paid_on, "paid_on"),
            method=PaymentMethod.CASH if method == "cash" else PaymentMethod.TRANSFER,
            transaction_id=_transaction(bank_transaction_id),
        )
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, charges_path(ctx))
    db.commit()
    flash(
        request,
        _("Zahlung eingetragen.")
        if len(charges) == 1
        else _("{count} Zahlungen eingetragen.").format(count=len(charges)),
    )
    return redirect_to(charges_path(ctx))


def _transaction(text: str) -> uuid.UUID | None:
    """Reads the id of a transaction from a hidden field.

    :param text: The field.
    :return: The id, ``None`` for an empty field.
    :raises RegisterFeeError: 404 for anything else.
    """
    if not text:
        return None
    try:
        return uuid.UUID(text)
    except ValueError as error:
        raise RegisterFeeError("", 404) from error


@router.post("/{fee_charge_id}/undo", response_model=None)
def undo_payment_route(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID
) -> RedirectResponse:
    """Opens a charge again whose payment was written down by mistake.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_charge_id: Id of the charge.
    :return: Redirect to the list with a toast.
    """
    try:
        service.undo_payment(db, ctx, fee_charge_id)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, charges_path(ctx))
    db.commit()
    flash(request, _("Der Beitrag ist wieder offen."))
    return redirect_to(charges_path(ctx))


@router.post("/{fee_charge_id}/waive", response_model=None)
def waive_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_charge_id: uuid.UUID,
    reason: Annotated[str, Form(max_length=2000)] = "",
) -> RedirectResponse:
    """Does without an open charge (#1225).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_charge_id: Id of the charge.
    :param reason: Why.
    :return: Redirect to the list with a toast.
    """
    try:
        service.waive_charge(db, ctx, fee_charge_id, reason)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, charges_path(ctx))
    db.commit()
    flash(request, _("Beitrag erlassen."))
    return redirect_to(charges_path(ctx))


@router.post("/{fee_charge_id}/unwaive", response_model=None)
def undo_waiver_route(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID
) -> RedirectResponse:
    """Opens a waived charge again.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_charge_id: Id of the charge.
    :return: Redirect to the list with a toast.
    """
    try:
        service.undo_waiver(db, ctx, fee_charge_id)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, charges_path(ctx))
    db.commit()
    flash(request, _("Der Beitrag ist wieder offen."))
    return redirect_to(charges_path(ctx))


@router.post("/{fee_charge_id}/collect", response_model=None)
def collect_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_charge_id: uuid.UUID,
    to_collect: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Decides whether the next run collects an open charge.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_charge_id: Id of the charge.
    :param to_collect: Set to collect it.
    :return: Redirect to the list with a toast.
    """
    try:
        service.set_to_collect(db, account_scope(ctx), fee_charge_id, bool(to_collect))
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, charges_path(ctx))
    db.commit()
    flash(
        request,
        _("Der nächste Beitragslauf zieht den Betrag ein.")
        if to_collect
        else _("Der Betrag wird nicht mehr eingezogen."),
    )
    return redirect_to(charges_path(ctx))
