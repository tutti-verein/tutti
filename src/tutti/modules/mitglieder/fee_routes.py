# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of fee kinds, fees and bank data of the card index (#719).

The page **Beitragsarten** in the administration (``/g/{slug}/register/fee-kinds``, setup right)
lists the kinds the club charges with their use and holds the creditor identifier and the account
of each legal entity for direct debits; kinds are
created, changed and deleted in dialogs. On the sheet of a person the section "Beiträge und
Bankdaten" (fees right only) assigns fees (``…/people/{id}/fees``) and saves the bank data
(``…/people/{id}/bank``, a mandate for a further legal entity below ``…/mandates``). A refused
entry goes back with a red toast and reopens its dialog
(``modal-retry.js``); a person or object of another club is a 404. The IBAN is never rendered.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from tutti import data_crypto
from tutti.access import GroupAccess
from tutti.clock import today
from tutti.config import Settings
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import read_day
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import FeeRhythm, PaymentMethod, RegisterPerson, ValueKind
from tutti.modules.mitglieder import fee_entities, values
from tutti.modules.mitglieder import fees as service
from tutti.modules.mitglieder.access import (
    RegisterFeesAccess,
    RegisterSetupAccess,
    account_scope,
)
from tutti.modules.mitglieder.fee_charges import person_account
from tutti.modules.mitglieder.fee_periods import period_label
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.templating import templates

kind_router = APIRouter(prefix="/g/{slug}/register/fee-kinds", tags=["register"])
fee_router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/fees", tags=["register"])
bank_router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/bank", tags=["register"])

RHYTHM_LABELS = {
    FeeRhythm.YEARLY: _l("jährlich"),
    FeeRhythm.HALF_YEARLY: _l("halbjährlich"),
    FeeRhythm.QUARTERLY: _l("vierteljährlich"),
    FeeRhythm.MONTHLY: _l("monatlich"),
}
METHOD_LABELS = {
    PaymentMethod.DIRECT_DEBIT: _l("Lastschrift"),
    PaymentMethod.TRANSFER: _l("Überweisung"),
    PaymentMethod.CASH: _l("bar"),
}
MANDATE_LABELS = {
    service.MandateState.NONE: _l("kein Mandat"),
    service.MandateState.ACTIVE: _l("Mandat gültig"),
    service.MandateState.EXPIRED: _l("Mandat verfallen (36 Monate nicht benutzt)"),
    service.MandateState.IBAN_CHANGED: _l("IBAN geändert, neues Mandat nötig"),
}


def refuse(request: Request, error: service.RegisterFeeError, target: str) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path to go back to.
    :return: Redirect with 303.
    :raises HTTPException: 404 for an error without a message (an unknown object).
    """
    if error.status == 404:
        raise not_found() from error
    # The dialog asks for the member number of the payer, not for the id
    field = "payer_number" if error.field == "payer_person_id" else error.field
    flash(request, str(error), "danger", field=field)
    return redirect_to(target)


def form_day(text: str, field: str) -> date:
    """Reads a day from a form.

    :param text: ISO date as a date field sends it.
    :param field: Form field for the message.
    :return: The day.
    :raises RegisterFeeError: 422 for an empty field or no date.
    """
    return read_day(
        text.strip(),
        service.RegisterFeeError(_("Bitte ein gültiges Datum eingeben."), 422, field),
    )


def kinds_path(ctx: GroupAccess) -> str:
    """Builds the path of the fee kinds page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/fee-kinds``.
    """
    return f"/g/{ctx.group.slug}/register/fee-kinds"


def sheet_path(ctx: GroupAccess, person_id: uuid.UUID) -> str:
    """Builds the path of the fees section on a sheet.

    :param ctx: Group context.
    :param person_id: The person.
    :return: ``/g/<slug>/register/people/<id>#beitraege``.
    """
    return f"/g/{ctx.group.slug}/register/people/{person_id}#beitraege"


# ---- fee kinds in the administration -------------------------------------------------------


@kind_router.get("", response_class=HTMLResponse)
def kinds_page(request: Request, ctx: RegisterSetupAccess, db: DbSession) -> HTMLResponse:
    """Shows the fee kinds of the club with their use and what it needs for direct debits.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The page.
    """
    account_id = account_scope(ctx)
    kinds = service.list_kinds(db, account_id)
    usage = service.kind_usage(db, [kind.id for kind in kinds])
    statuses = [
        row.value
        for row in values.list_values(db, account_id, ValueKind.STATUS)
        if not row.value.archived
    ]
    return templates.TemplateResponse(
        request,
        "mitglieder/fee_kinds.html",
        {
            "ctx": ctx,
            "kinds": kinds,
            "usage": usage,
            "statuses": statuses,
            "status_names": {value.id: value.name for value in statuses},
            "base": kinds_path(ctx),
            "rhythm_labels": RHYTHM_LABELS,
            # Creditor identifier and account of each legal entity, the IBAN only masked
            "creditors": [
                (entity, fee_entities.creditor_of(db, account_id, entity.id))
                for entity in fee_entities.entities(db, account_id)
            ],
            "entity_names": fee_entities.shown_names(db, account_id),
            "bank_available": data_crypto.available(request.app.state.settings),
        },
    )


@kind_router.post("/settings", response_model=None)
def save_settings_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    creditor_id: Annotated[str, Form(max_length=60)] = "",
    iban: Annotated[str, Form()] = "",
    clear_iban: Annotated[str, Form(max_length=4)] = "",
    account_holder: Annotated[str, Form(max_length=300)] = "",
    books_id: Annotated[str, Form(max_length=40)] = "",
) -> RedirectResponse:
    """Saves creditor identifier and account of a legal entity; an empty IBAN keeps the stored.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param creditor_id: As entered, empty removes it.
    :param iban: A new IBAN, empty for the stored one.
    :param clear_iban: Set to remove the stored IBAN.
    :param account_holder: Holder of the account, empty for the name of the legal entity.
    :param books_id: Books of the legal entity, empty for the club itself.
    :return: Redirect to the page with a toast.
    """
    target = kinds_path(ctx)
    try:
        service.set_creditor_id(db, account_scope(ctx), creditor_id, books_id)
        service.set_club_account(
            db,
            request.app.state.settings,
            account_scope(ctx),
            {"iban": iban, "clear_iban": bool(clear_iban), "account_holder": account_holder},
            books_id,
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@kind_router.post("/honorary", response_model=None)
def save_honorary_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    exempt: Annotated[list[str], Form(max_length=1000)] = [],  # noqa: B006
) -> RedirectResponse:
    """Saves which legal entities honorary members pay no fee.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param exempt: Books of the entities that were ticked, the others charge them like anybody.
    :return: Redirect to the page with a toast.
    """
    account_id = account_scope(ctx)
    for entity in fee_entities.entities(db, account_id):
        service.set_honorary_exempt(db, account_id, str(entity.id) in exempt, entity.id)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{kinds_path(ctx)}#ehrenmitglieder")


@kind_router.post("", response_model=None)
def create_kind_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    name: Annotated[str, Form(max_length=300)] = "",
    amount: Annotated[str, Form(max_length=20)] = "",
    rhythm: Annotated[str, Form(max_length=20)] = "yearly",
    due_month: Annotated[str, Form(max_length=4)] = "1",
    due_day: Annotated[str, Form(max_length=4)] = "1",
    suggest_max_age: Annotated[str, Form(max_length=4)] = "",
    suggest_status_id: Annotated[str, Form(max_length=40)] = "",
    family: Annotated[str, Form(max_length=4)] = "",
    books_id: Annotated[str, Form(max_length=40)] = "",
) -> RedirectResponse:
    """Adds a fee kind at the end of the list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param name: Name as entered.
    :param amount: Euros per payment.
    :param rhythm: How often it is due.
    :param due_month: Month it falls due.
    :param due_day: Day it falls due.
    :param suggest_max_age: Suggested up to this age, empty for none.
    :param suggest_status_id: Suggested for this status, empty for none.
    :param family: Set for a family fee.
    :param books_id: Books of the legal entity it goes to, empty for the club itself.
    :return: Redirect to the page with a toast.
    """
    target = kinds_path(ctx)
    try:
        service.create_kind(
            db,
            account_scope(ctx),
            {
                "name": name,
                "amount": amount,
                "rhythm": rhythm,
                "due_month": due_month,
                "due_day": due_day,
                "suggest_max_age": suggest_max_age,
                "suggest_status_id": suggest_status_id,
                "family": bool(family),
                "books_id": books_id,
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Beitragsart angelegt."))
    return redirect_to(target)


@kind_router.post("/{fee_kind_id}", response_model=None)
def update_kind_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    fee_kind_id: uuid.UUID,
    name: Annotated[str, Form(max_length=300)] = "",
    amount: Annotated[str, Form(max_length=20)] = "",
    rhythm: Annotated[str, Form(max_length=20)] = "yearly",
    due_month: Annotated[str, Form(max_length=4)] = "1",
    due_day: Annotated[str, Form(max_length=4)] = "1",
    suggest_max_age: Annotated[str, Form(max_length=4)] = "",
    suggest_status_id: Annotated[str, Form(max_length=40)] = "",
    family: Annotated[str, Form(max_length=4)] = "",
    archived: Annotated[str, Form(max_length=4)] = "",
    books_id: Annotated[str, Form(max_length=40)] = "",
) -> RedirectResponse:
    """Changes a fee kind; the checkboxes count as off when missing.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param fee_kind_id: The kind.
    :param name: Name as entered.
    :param amount: Euros per payment.
    :param rhythm: How often it is due.
    :param due_month: Month it falls due.
    :param due_day: Day it falls due.
    :param suggest_max_age: Suggested up to this age, empty for none.
    :param suggest_status_id: Suggested for this status, empty for none.
    :param family: Set for a family fee.
    :param archived: Set for an archived kind.
    :param books_id: Books of the legal entity it goes to; empty, as while the club is the only
        one, leaves it.
    :return: Redirect to the page with a toast.
    """
    target = kinds_path(ctx)
    try:
        kind = service.find_kind(db, account_scope(ctx), fee_kind_id)
        service.update_kind(
            db,
            account_scope(ctx),
            kind,
            {
                "name": name,
                "amount": amount,
                "rhythm": rhythm,
                "due_month": due_month,
                "due_day": due_day,
                "suggest_max_age": suggest_max_age,
                "suggest_status_id": suggest_status_id,
                "family": bool(family),
                "archived": bool(archived),
                **({"books_id": books_id} if books_id else {}),
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@kind_router.post("/{fee_kind_id}/delete", response_model=None)
def delete_kind_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, fee_kind_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a fee kind nobody uses.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param fee_kind_id: The kind.
    :return: Redirect to the page with a toast.
    """
    target = kinds_path(ctx)
    try:
        kind = service.find_kind(db, account_scope(ctx), fee_kind_id)
        service.delete_kind(db, account_scope(ctx), kind)
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Beitragsart gelöscht."))
    return redirect_to(target)


# ---- fees on the sheet ---------------------------------------------------------------------


def person_id_by_number(db: DbSession, account_id: uuid.UUID, number: str, field: str) -> str:
    """Finds a person of the club by member number for a form field.

    :param db: Database session.
    :param account_id: The club.
    :param number: Member number as typed, empty for none.
    :param field: Form field for the message.
    :return: The id as text, empty for no number.
    :raises RegisterFeeError: 422 when no person has that number.
    """
    text = number.strip().lstrip("#")
    if not text:
        return ""
    found = db.scalar(
        select(RegisterPerson.id).where(
            RegisterPerson.account_id == account_id, RegisterPerson.member_number == text
        )
    )
    if found is None:
        raise service.RegisterFeeError(_("Keine Person mit dieser Nummer gefunden."), 422, field)
    return str(found)


def load_person(ctx: GroupAccess, db: DbSession, person_id: uuid.UUID):  # noqa: ANN201
    """Loads a person of the club of the group.

    :param ctx: Group context.
    :param db: Database session.
    :param person_id: Id from the path.
    :return: The person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        return find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error


@fee_router.post("", response_model=None)
def add_fee_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    fee_kind_id: Annotated[str, Form(max_length=40)] = "",
    valid_from: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    amount: Annotated[str, Form(max_length=20)] = "",
    exempt: Annotated[str, Form(max_length=4)] = "",
    payer_number: Annotated[str, Form(max_length=40)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Assigns a fee kind to a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param fee_kind_id: The kind.
    :param valid_from: First day.
    :param valid_to: Last day, empty for open.
    :param amount: Own amount, empty for the one of the kind.
    :param exempt: Set when the person is free of the fee.
    :param payer_number: Member number of who pays for a family fee, empty for the person.
    :param remark: Free remark.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    target = sheet_path(ctx, person.id)
    try:
        service.add_fee(
            db,
            ctx,
            person,
            {
                "fee_kind_id": fee_kind_id,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "amount": amount,
                "exempt": bool(exempt),
                "payer_person_id": person_id_by_number(
                    db, person.account_id, payer_number, "payer_person_id"
                ),
                "remark": remark,
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Beitrag eingetragen."))
    return redirect_to(target)


@fee_router.post("/{fee_id}", response_model=None)
def update_fee_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    fee_id: uuid.UUID,
    fee_kind_id: Annotated[str, Form(max_length=40)] = "",
    valid_from: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    amount: Annotated[str, Form(max_length=20)] = "",
    exempt: Annotated[str, Form(max_length=4)] = "",
    payer_number: Annotated[str, Form(max_length=40)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Changes a fee of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param fee_id: The fee.
    :param fee_kind_id: The kind.
    :param valid_from: First day.
    :param valid_to: Last day, empty for open.
    :param amount: Own amount, empty for the one of the kind.
    :param exempt: Set when the person is free of the fee.
    :param payer_number: Member number of who pays for a family fee, empty for the person.
    :param remark: Free remark.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    target = sheet_path(ctx, person.id)
    try:
        entry = service.find_fee(db, person, fee_id)
        service.update_fee(
            db,
            ctx,
            person,
            entry,
            {
                "fee_kind_id": fee_kind_id or str(entry.fee_kind_id),
                "valid_from": valid_from,
                "valid_to": valid_to,
                "amount": amount,
                "exempt": bool(exempt),
                "payer_person_id": person_id_by_number(
                    db, person.account_id, payer_number, "payer_person_id"
                ),
                "remark": remark,
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@fee_router.post("/{fee_id}/delete", response_model=None)
def delete_fee_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    fee_id: uuid.UUID,
) -> RedirectResponse:
    """Removes a fee of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param fee_id: The fee.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    try:
        service.delete_fee(db, ctx, person, service.find_fee(db, person, fee_id))
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, sheet_path(ctx, person_id))
    db.commit()
    flash(request, _("Beitrag entfernt."))
    return redirect_to(sheet_path(ctx, person.id))


# ---- bank data on the sheet ----------------------------------------------------------------


@bank_router.post("", response_model=None)
def save_bank_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    payment_method: Annotated[str, Form(max_length=20)] = "transfer",
    iban: Annotated[str, Form()] = "",
    clear_iban: Annotated[str, Form(max_length=4)] = "",
    bic: Annotated[str, Form(max_length=20)] = "",
    holder_name: Annotated[str, Form(max_length=300)] = "",
    holder_number: Annotated[str, Form(max_length=40)] = "",
    mandate_reference: Annotated[str, Form(max_length=60)] = "",
    mandate_date: Annotated[str, Form(max_length=20)] = "",
    mandate_first_used: Annotated[str, Form(max_length=20)] = "",
    mandate_last_used: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Saves the bank data of a person; an empty IBAN field leaves the stored one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param payment_method: Direct debit, transfer or cash.
    :param iban: A new IBAN, empty for the stored one.
    :param clear_iban: Set to remove the stored IBAN.
    :param bic: BIC, may be empty.
    :param holder_name: Account holder as text.
    :param holder_number: Member number of the holder when a person of the card index, or empty.
    :param mandate_reference: Mandate reference, empty to make it from the member number.
    :param mandate_date: Day the mandate was signed.
    :param mandate_first_used: Day of the first direct debit.
    :param mandate_last_used: Day of the last direct debit.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    target = sheet_path(ctx, person.id)
    try:
        service.set_bank(
            db,
            request.app.state.settings,
            ctx,
            person,
            {
                "payment_method": payment_method,
                "iban": iban,
                "clear_iban": bool(clear_iban),
                "bic": bic,
                "holder_name": holder_name,
                "holder_person_id": person_id_by_number(
                    db, person.account_id, holder_number, "holder_person_id"
                ),
                "mandate_reference": mandate_reference,
                "mandate_date": mandate_date,
                "mandate_first_used": mandate_first_used,
                "mandate_last_used": mandate_last_used,
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Bankdaten gespeichert."))
    return redirect_to(target)


@bank_router.post("/mandates/{books_id}", response_model=None)
def save_mandate_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    books_id: uuid.UUID,
    mandate_reference: Annotated[str, Form(max_length=60)] = "",
    mandate_date: Annotated[str, Form(max_length=20)] = "",
    mandate_first_used: Annotated[str, Form(max_length=20)] = "",
    mandate_last_used: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Saves the mandate a person gave to a further legal entity (#1391).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param books_id: Books of the legal entity.
    :param mandate_reference: Mandate reference, empty to make it from the member number.
    :param mandate_date: Day the mandate was signed.
    :param mandate_first_used: Day of the first direct debit.
    :param mandate_last_used: Day of the last direct debit.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    target = sheet_path(ctx, person.id)
    try:
        service.set_mandate(
            db,
            request.app.state.settings,
            ctx,
            person,
            books_id,
            {
                "mandate_reference": mandate_reference,
                "mandate_date": mandate_date,
                "mandate_first_used": mandate_first_used,
                "mandate_last_used": mandate_last_used,
            },
        )
    except service.RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Mandat gespeichert."))
    return redirect_to(target)


@bank_router.post("/delete", response_model=None)
def delete_bank_route(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, person_id: uuid.UUID
) -> RedirectResponse:
    """Removes all bank data of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :return: Redirect to the section on the sheet, with a toast.
    """
    person = load_person(ctx, db, person_id)
    if service.delete_bank(db, ctx, person):
        db.commit()
        flash(request, _("Bankdaten entfernt."))
    return redirect_to(sheet_path(ctx, person.id))


def fee_context(
    db: DbSession, settings: Settings, person: RegisterPerson, today_: date | None = None
) -> dict:
    """Builds the template values of the section "Beiträge und Bankdaten" on the master sheet.

    The IBAN is never part of it, only its masked hint (``bank.iban_hint``).

    :param db: Database session.
    :param settings: Settings of the app (the data encryption key).
    :param person: The person of the sheet.
    :param today_: The day that counts as today, ``today()`` when left out.
    :return: The values for ``_fee_section.html``, ``_fee_account.html`` and ``_fee_dialogs.html``.
    """
    day = today_ or today()
    bank = service.get_bank(db, person)
    holder = (
        db.get(RegisterPerson, bank.holder_person_id) if bank and bank.holder_person_id else None
    )
    if holder is not None and holder.account_id != person.account_id:
        holder = None
    given = fee_entities.further_mandates(db, [person.id])[person.id]
    further = [
        (entity, given.get(entity.id), service.mandate_state(given.get(entity.id), day))
        for entity in fee_entities.entities(db, person.account_id)[1:]
    ]
    return {
        "fee_rows": service.person_fees(db, person, day),
        "fee_choices": service.list_kinds(db, person.account_id, include_archived=False),
        "fee_suggested": service.suggested_kinds(db, person, day),
        "bank": bank,
        "holder": holder,
        "bank_available": data_crypto.available(settings),
        "mandate_state": service.mandate_state(bank, day),
        # Legal entity, mandate or none and its state, for each but the club itself
        "further_mandates": further,
        "entity_names": fee_entities.shown_names(db, person.account_id),
        "mandate_labels": MANDATE_LABELS,
        "method_labels": METHOD_LABELS,
        "rhythm_labels": RHYTHM_LABELS,
        "fee_account": person_account(db, person),
        "period_label": period_label,
        "today": day,
    }
