# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the honours (#717): the catalogue, the honours of a sheet and what falls due.

Three routers. ``router`` (``/g/{slug}/register/honours``) is the page "Ehrungen" of the daily
work: who reaches an honour on 31 December of a year, with the actions on a selection (mark as
planned, enter as awarded, take back), the order list as CSV, the "Laudatio-Spickzettel" as PDF and
the topic for the committee. Reading needs ``mitglieder.lesen`` (the registry), the actions
``mitglieder.bearbeiten``. ``person_router`` (``/g/{slug}/register/people/{id}/honours``) adds,
changes and deletes the honours of one sheet, with the certificate as a file, for
``mitglieder.bearbeiten``. ``catalogue_router`` (``/g/{slug}/register/honour-catalog``) is the
setup page "Ehrungskatalog" of the administration for ``mitglieder.einrichten``. A refused entry
comes back as a red toast and opens its modal again (``modal-retry.js``). The rules live in
``honours.py``; a person, honour or entry of another club answers 404.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import read_optional_day
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import (
    HonourBasis,
    HonourIssuer,
    HonourState,
    RegisterHonour,
    RegisterPerson,
    ValueKind,
)
from tutti.modules.mitglieder import honorary, honours_pdf, values
from tutti.modules.mitglieder import honours as service
from tutti.modules.mitglieder.access import (
    WRITE,
    RegisterSetupAccess,
    RegisterWriteAccess,
    account_scope,
)
from tutti.modules.mitglieder.honour_settings import honour_settings, set_honour_settings
from tutti.modules.mitglieder.labels import BASIS_LABELS, ISSUER_LABELS
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates
from tutti.topic_requests.kinds import TopicTargetError
from tutti.topic_requests.service import topic_target

router = APIRouter(prefix="/g/{slug}/register/honours", tags=["register"])
person_router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/honours", tags=["register"])
catalogue_router = APIRouter(prefix="/g/{slug}/register/honour-catalog", tags=["register"])

STATE_LABELS = {
    HonourState.PLANNED: _l("vorgesehen"),
    HonourState.AWARDED: _l("verliehen"),
}


def refuse(
    request: Request,
    error: service.RegisterHonourError | RegisterPersonError,
    target: str,
    field: str | None = None,
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path to go back to.
    :param field: Form field to show the message at; the error's own field when ``None``.
    :return: Redirect with 303.
    :raises HTTPException: 404 for an error without a message (an unknown object).
    """
    if error.status == 404:
        raise not_found() from error
    # The API calls the upload ``file``, the dialog of the sheet has more than one field
    named = "certificate" if error.field == "file" else error.field
    flash(request, str(error), "danger", field=field or named)
    return redirect_to(target)


def parse_pairs(raw: list[str]) -> list[service.Pair]:
    """Reads the checked boxes of the page, ``<person id>:<honour id>`` each.

    :param raw: Values of the form field ``pick``.
    :return: The pairs.
    :raises RegisterHonourError: 422 for a value that is no pair.
    """
    pairs: list[service.Pair] = []
    for item in raw:
        person_text, _sep, honour_text = item.partition(":")
        try:
            pairs.append(service.Pair(uuid.UUID(person_text), uuid.UUID(honour_text)))
        except ValueError as error:
            raise service.RegisterHonourError(_("Die Auswahl ist nicht möglich."), 422) from error
    return pairs


def parse_day(raw: str, field: str) -> date | None:
    """Reads a day from a date input.

    :param raw: Form value, ``YYYY-MM-DD`` or empty.
    :param field: Form field for the message.
    :return: The day, ``None`` for an empty value.
    :raises RegisterHonourError: 422 for text that is no day.
    """
    return read_optional_day(
        raw, service.RegisterHonourError(_("Bitte ein gültiges Datum eingeben."), 422, field)
    )


def parse_year(raw: str, field: str = "year") -> int | None:
    """Reads a year from a number input.

    :param raw: Form value or empty.
    :param field: Form field for the message.
    :return: The year, ``None`` for an empty value.
    :raises RegisterHonourError: 422 for text that is no number.
    """
    if not raw.strip():
        return None
    try:
        return int(raw.strip())
    except ValueError as error:
        raise service.RegisterHonourError(_("Das Jahr ist nicht möglich."), 422, field) from error


# ---- falling due ---------------------------------------------------------------------------


def due_path(ctx: GroupAccess, year: int | None = None) -> str:
    """Builds the path of the page "Ehrungen".

    :param ctx: Group context.
    :param year: The year to show, the default (this year) without one.
    :return: ``/g/<slug>/register/honours`` with ``?year=`` when asked.
    """
    base = f"/g/{ctx.group.slug}/register/honours"
    return f"{base}?year={year}" if year else base


@router.get("", response_class=HTMLResponse, response_model=None)
def due_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=10)] = "",
) -> Response:
    """Shows who reaches an honour on 31 December of a year and what is planned for it.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param year: The year; this year when empty.
    :return: The page; a year out of range goes back to this year with a toast.
    """
    chosen = today().year
    try:
        chosen = parse_year(year) or chosen
        result = service.due_honours(db, account_scope(ctx), chosen)
    except service.RegisterHonourError as error:
        flash(request, str(error), "danger", refused=False)
        return redirect_to(due_path(ctx))
    target = topic_target(ctx)
    groups: list[tuple[RegisterHonour, list[service.DueEntry]]] = []
    for entry in result.due:
        if not groups or groups[-1][0].id != entry.honour.id:
            groups.append((entry.honour, []))
        groups[-1][1].append(entry)
    return templates.TemplateResponse(
        request,
        "mitglieder/honours_due.html",
        {
            "ctx": ctx,
            "result": result,
            "groups": groups,
            "year": chosen,
            "can_write": ctx.can(WRITE),
            "base": f"/g/{ctx.group.slug}/register/honours",
            "catalogue_url": f"/g/{ctx.group.slug}/register/honour-catalog",
            "has_catalogue": bool(
                service.list_honours(db, account_scope(ctx), include_archived=False)
            ),
            "can_topic": target is not None,
            "topic_confidential": target is not None and ctx.can(target.confidential_permission),
            "people_names": {
                person.id: service.display_name(person)
                for person in db.scalars(
                    select(RegisterPerson).where(
                        RegisterPerson.id.in_({item.entry.person_id for item in result.planned})
                    )
                )
            },
            "issuer_labels": ISSUER_LABELS,
            "honorary_open": honorary.open_memberships(db, account_scope(ctx), today()),
            "honorary_values": honorary.honorary_values(db, account_scope(ctx)),
            "today": today(),
        },
    )


@router.get("/due.csv", response_class=Response)
def due_csv_route(
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=10)] = "",
) -> Response:
    """Sends the order list of the year as CSV: who falls due and who is planned.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: The year; this year when empty.
    :return: The CSV file (semicolon, UTF-8 with byte order mark).
    :raises HTTPException: 404 for a year out of range.
    """
    chosen, entries = _output_entries(ctx, db, year)
    return Response(
        service.due_csv(db, entries),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="honours-{chosen}.csv"'},
    )


@router.get("/laudatio.pdf", response_class=Response)
def laudatio_pdf_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=10)] = "",
) -> Response:
    """Sends the "Laudatio-Spickzettel" of the year as PDF: one block per person.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: The year; this year when empty.
    :return: The PDF file.
    :raises HTTPException: 404 for a year out of range.
    """
    chosen, entries = _output_entries(ctx, db, year)
    sheet = honours_pdf.load_sheet(
        db, ctx.group, file_store(request.app.state.settings), chosen, entries
    )
    return Response(
        honours_pdf.render_sheet(sheet),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="laudatio-{chosen}.pdf"'},
    )


def _output_entries(
    ctx: GroupAccess, db: DbSession, year: str
) -> tuple[int, list[service.DueEntry]]:
    """Finds the entries of an output: the honours falling due and the ones planned for the year.

    :param ctx: Group context.
    :param db: Database session.
    :param year: The year as typed; this year when empty.
    :return: The year and the entries.
    :raises HTTPException: 404 for a year out of range or no number.
    """
    chosen = _output_year(year)
    return chosen, service.ceremony_entries(db, account_scope(ctx), chosen)


def _output_year(year: str) -> int:
    """Reads the year of an output.

    :param year: The year as typed; this year when empty.
    :return: The year.
    :raises HTTPException: 404 for a year out of range or no number.
    """
    try:
        chosen = parse_year(year) or today().year
        if not 1900 <= chosen <= 2200:
            raise service.RegisterHonourError("", 404)
    except service.RegisterHonourError as error:
        raise not_found() from error
    return chosen


@router.post("/plan", response_model=None)
def plan_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    year: Annotated[str, Form(max_length=10)] = "",
    pick: Annotated[list[str] | None, Form()] = None,
) -> RedirectResponse:
    """Marks the selected people as planned for the ceremony of the year.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param year: The year of the page.
    :param pick: Checked boxes, ``<person id>:<honour id>``.
    :return: Redirect to the page with a toast.
    """
    target = due_path(ctx, parse_year_or_none(year))
    try:
        chosen = parse_year(year) or today().year
        done = service.plan_honours(db, ctx, account_scope(ctx), chosen, parse_pairs(pick or []))
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        _("%(count)d Ehrungen als vorgesehen markiert.") % {"count": len(done)},
    )
    return redirect_to(target)


@router.post("/award", response_model=None)
def award_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    year: Annotated[str, Form(max_length=10)] = "",
    pick: Annotated[list[str] | None, Form()] = None,
    awarded_on: Annotated[str, Form(max_length=20)] = "",
    occasion: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Enters the selected honours as awarded, planned ones and due ones alike.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param year: The year of the page.
    :param pick: Checked boxes, ``<person id>:<honour id>``.
    :param awarded_on: Day of the award.
    :param occasion: Where it was handed over.
    :return: Redirect to the page with a toast; a refused entry opens the dialog again.
    """
    target = due_path(ctx, parse_year_or_none(year))
    try:
        chosen = parse_year(year) or today().year
        day = parse_day(awarded_on, "awarded_on")
        if day is None:
            raise service.RegisterHonourError(
                _("Für eine verliehene Ehrung fehlt das Datum."), 422, "awarded_on"
            )
        done = service.award_honours(
            db, ctx, account_scope(ctx), chosen, parse_pairs(pick or []), day, occasion
        )
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("%(count)d Ehrungen als verliehen eingetragen.") % {"count": len(done)})
    return redirect_to(target)


@router.post("/unplan", response_model=None)
def unplan_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    year: Annotated[str, Form(max_length=10)] = "",
    pick: Annotated[list[str] | None, Form()] = None,
) -> RedirectResponse:
    """Takes the selected planned honours back; the people fall due again.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param year: The year of the page.
    :param pick: Checked boxes, ``<person id>:<honour id>``.
    :return: Redirect to the page with a toast.
    """
    target = due_path(ctx, parse_year_or_none(year))
    try:
        chosen = parse_year(year) or today().year
        ids = service.planned_entry_ids(db, account_scope(ctx), chosen, parse_pairs(pick or []))
        count = service.unplan_honours(db, ctx, account_scope(ctx), ids)
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("%(count)d Ehrungen nicht mehr vorgesehen.") % {"count": count})
    return redirect_to(target)


@router.post("/topic", response_model=None)
def topic_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Notes the honours of the year as a topic "Ehrungen <Jahr>" for the committee.

    The committee takes it through the interface of the core (``tutti.topic_requests``); the card
    index imports nothing of it. Without the module or the right to submit topics the route
    answers 404. A member with the right for confidential items of the committee gets a
    confidential topic with the day of joining; anyone else an open one with names, honours and
    years only, so nothing more of the card index reaches readers of the topics.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param year: The year of the page.
    :return: Redirect to the topics of the committee with a toast, back to the page when refused.
    :raises HTTPException: 404 without a committee that accepts topics.
    """
    target = topic_target(ctx)
    if target is None:
        raise not_found()
    back = due_path(ctx, parse_year_or_none(year))
    chosen = _output_year(year)
    try:
        reference, confidential = service.submit_topic(db, ctx, target, chosen)
    except TopicTargetError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
        return redirect_to(back)
    db.commit()
    flash(
        request,
        _("Als vertrauliches Thema für den Ausschuss vorgemerkt.")
        if confidential
        else _("Als Thema für den Ausschuss vorgemerkt."),
    )
    return redirect_to(f"/g/{ctx.group.slug}{reference.path}")


def parse_year_or_none(raw: str) -> int | None:
    """Reads the year of a page for a redirect, ``None`` when it is empty or not a number.

    :param raw: Form value.
    :return: The year or ``None``.
    """
    try:
        return parse_year(raw)
    except service.RegisterHonourError:
        return None


# ---- honours of a sheet --------------------------------------------------------------------


def sheet_path(ctx: GroupAccess, person_id: uuid.UUID) -> str:
    """Builds the path of the section "Ehrungen" on a sheet.

    :param ctx: Group context.
    :param person_id: The person.
    :return: ``/g/<slug>/register/people/<id>#ehrungen``.
    """
    return f"/g/{ctx.group.slug}/register/people/{person_id}#ehrungen"


def entry_changes(
    state: str, year: str, awarded_on: str, occasion: str, remark: str
) -> dict[str, object]:
    """Reads the form of an honour of a sheet into the changes the service takes.

    :param state: ``planned`` or ``awarded``.
    :param year: Year of the ceremony of a planned honour.
    :param awarded_on: Day of the award.
    :param occasion: Occasion as typed.
    :param remark: Remark as typed.
    :return: The values; the day only with ``awarded``, the year only with ``planned``.
    :raises RegisterHonourError: 422 for an unknown state, year or day.
    """
    try:
        wanted = HonourState(state)
    except ValueError as error:
        raise service.RegisterHonourError(_("Unbekannter Stand."), 422, "state") from error
    changes: dict[str, object] = {"state": wanted, "occasion": occasion, "remark": remark}
    if wanted == HonourState.PLANNED:
        changes["year"] = parse_year(year)
    else:
        changes["awarded_on"] = parse_day(awarded_on, "awarded_on")
    return changes


def store_certificate(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    found: service.HonourEntry,
    upload: UploadFile | None,
) -> None:
    """Stores the file of the form as certificate when one was chosen.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param found: The entry.
    :param upload: The file field; empty when nothing was chosen.
    :raises RegisterHonourError: 422 for a file that is no PDF or picture.
    :raises QuotaExceededError: when the storage of the account is full.
    """
    if upload is None or not upload.filename:
        return
    enforce(request, "upload", str(ctx.user.id))
    service.set_certificate(
        db,
        request.app.state.settings,
        ctx,
        found,
        service.read_certificate_upload(upload.file),
        upload.filename,
    )


@person_router.post("", response_model=None)
def add_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_id: Annotated[str, Form(max_length=40)] = "",
    state: Annotated[str, Form(max_length=20)] = "awarded",
    year: Annotated[str, Form(max_length=10)] = "",
    awarded_on: Annotated[str, Form(max_length=20)] = "",
    occasion: Annotated[str, Form(max_length=1000)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
    certificate: Annotated[UploadFile | None, File()] = None,
) -> RedirectResponse:
    """Enters an honour for a person, with an optional certificate.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param honour_id: Id of the honour of the catalogue.
    :param state: ``planned`` or ``awarded``.
    :param year: Year of the ceremony of a planned honour.
    :param awarded_on: Day of the award.
    :param occasion: Where it was or will be handed over.
    :param remark: Free remark.
    :param certificate: The certificate, a PDF or a picture.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or honour of another club, 429 over the upload limit.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = sheet_path(ctx, person.id)
    try:
        try:
            honour = service.find_honour(db, person.account_id, uuid.UUID(honour_id.strip()))
        except ValueError as error:
            raise service.RegisterHonourError(
                _("Bitte wähle eine Ehrung."), 422, "honour_id"
            ) from error
        changes = entry_changes(state, year, awarded_on, occasion, remark)
        entry = service.add_entry(
            db,
            ctx,
            person,
            honour,
            state=changes["state"],  # type: ignore[arg-type]
            year=changes.get("year"),  # type: ignore[arg-type]
            awarded_on=changes.get("awarded_on"),  # type: ignore[arg-type]
            occasion=occasion,
            remark=remark,
        )
        store_certificate(request, ctx, db, service.HonourEntry(entry, honour), certificate)
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    except QuotaExceededError as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="certificate")
        return redirect_to(target)
    db.commit()
    flash(request, _("Ehrung eingetragen."))
    return redirect_to(target)


@person_router.post("/{honour_entry_id}", response_model=None)
def update_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
    state: Annotated[str, Form(max_length=20)] = "awarded",
    year: Annotated[str, Form(max_length=10)] = "",
    awarded_on: Annotated[str, Form(max_length=20)] = "",
    occasion: Annotated[str, Form(max_length=1000)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
    remove_certificate: Annotated[str, Form(max_length=10)] = "",
    certificate: Annotated[UploadFile | None, File()] = None,
) -> RedirectResponse:
    """Changes an honour of a sheet, replaces or removes its certificate.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param honour_entry_id: The entry.
    :param state: ``planned`` or ``awarded``.
    :param year: Year of the ceremony of a planned honour.
    :param awarded_on: Day of the award.
    :param occasion: Where it was or will be handed over.
    :param remark: Free remark.
    :param remove_certificate: Any value removes the stored certificate.
    :param certificate: A new certificate; it wins over ``remove_certificate``.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or entry of another club, 429 over the upload limit.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, honour_entry_id)
    except (RegisterPersonError, service.RegisterHonourError) as error:
        raise not_found() from error
    target = sheet_path(ctx, person.id)
    try:
        service.update_entry(
            db, ctx, person, found, entry_changes(state, year, awarded_on, occasion, remark)
        )
        if certificate is not None and certificate.filename:
            store_certificate(request, ctx, db, found, certificate)
        elif remove_certificate:
            service.drop_certificate_file(
                db, request.app.state.settings, found.entry, group_id=ctx.group.id
            )
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    except QuotaExceededError as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="certificate")
        return redirect_to(target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@person_router.post("/{honour_entry_id}/delete", response_model=None)
def delete_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
) -> RedirectResponse:
    """Removes an honour of a sheet with its certificate.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param honour_entry_id: The entry.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or entry of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, honour_entry_id)
    except (RegisterPersonError, service.RegisterHonourError) as error:
        raise not_found() from error
    service.delete_entry(db, request.app.state.settings, ctx, person, found)
    db.commit()
    flash(request, _("Ehrung entfernt."))
    return redirect_to(sheet_path(ctx, person.id))


@person_router.get("/{honour_entry_id}/certificate", response_model=None)
def certificate_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
) -> Response:
    """Sends the certificate of an honour as a download.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param honour_entry_id: The entry.
    :return: The file with its name.
    :raises HTTPException: 404 for a person or entry of another club or one without a certificate.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, honour_entry_id)
        return service.certificate_response(request, request.app.state.settings, found.entry)
    except (RegisterPersonError, service.RegisterHonourError, FileNotFoundError) as error:
        raise not_found() from error


# ---- catalogue -----------------------------------------------------------------------------


def catalogue_path(ctx: RegisterSetupAccess) -> str:
    """Builds the path of the setup page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/honour-catalog``.
    """
    return f"/g/{ctx.group.slug}/register/honour-catalog"


def get_honour(honour_id: uuid.UUID, ctx: RegisterSetupAccess, db: DbSession) -> RegisterHonour:
    """Loads the honour of the path from the club of the group.

    :param honour_id: Id from the path.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The honour.
    :raises HTTPException: 404 for an honour of another club.
    """
    try:
        return service.find_honour(db, account_scope(ctx), honour_id)
    except service.RegisterHonourError as error:
        raise not_found() from error


HonourByPath = Annotated[RegisterHonour, Depends(get_honour)]


def _number(text: str, field: str) -> int | None:
    """Reads a number of years of the modal.

    :param text: The number as typed, empty for none.
    :param field: Name of the field for the message.
    :return: The number, ``None`` when nothing was entered.
    :raises RegisterHonourError: 422 for text that is no number.
    """
    try:
        return int(text.strip()) if text.strip() else None
    except ValueError as error:
        raise service.RegisterHonourError(_("Die Jahre sind nicht möglich."), 422, field) from error


@dataclass(frozen=True)
class RuleForm:
    """The rule of an honour as both dialogs send it; empty is what the basis does not need."""

    basis: Annotated[str, Form(max_length=20)] = "none"
    years: Annotated[str, Form(max_length=10)] = ""
    min_active_years: Annotated[str, Form(max_length=10)] = ""
    max_years_after_end: Annotated[str, Form(max_length=10)] = ""
    own_club_only: Annotated[str, Form(max_length=10)] = ""
    # One line per condition (#1441), an empty line is none
    member_years: Annotated[list[str] | None, Form()] = None
    office_years: Annotated[list[str] | None, Form()] = None
    office_value_ids: Annotated[list[str] | None, Form()] = None
    grants_honorary: Annotated[str, Form(max_length=10)] = ""


RuleFields = Annotated[RuleForm, Depends()]


def _condition_lines(form: RuleForm) -> list[tuple[int, service.Condition]]:
    """Reads the lines of the conditions.

    :param form: The fields as typed.
    :return: The place of each filled line in the dialog and its condition; years left out are 0,
        which the service refuses for the membership.
    :raises RegisterHonourError: 422 for text that is no number.
    """
    member, office = form.member_years or [], form.office_years or []
    lines = []
    for place in range(max(len(member), len(office))):
        years = _number(member[place] if place < len(member) else "", f"member_years#{place}")
        served = _number(office[place] if place < len(office) else "", f"office_years#{place}")
        if years is not None or served is not None:
            lines.append((place, service.Condition(years or 0, served or 0)))
    return lines


def rule_field(form: RuleForm, field: str | None) -> str | None:
    """Finds the field of the dialog for a field of the rule, as the service names it.

    :param form: The fields as typed.
    :param field: Name in the API, ``conditions.1.office_years`` for a part of a condition.
    :return: Name in the dialog, ``office_years#2`` for the third line.
    """
    group, _dot, rest = (field or "").partition(".")
    if group == "conditions":
        place, _dot, part = rest.partition(".")
        if not part:
            return "member_years#0"
        return f"{part}#{_condition_lines(form)[int(place)][0]}"
    return "office_value_ids" if group == "office_value_ids" else field


def rule_values(form: RuleForm) -> dict[str, Any]:
    """Reads the rule of the modal.

    The dialog sends the functions as a choice also when it is a single one (#1454); the service
    stores them.

    :param form: The fields as typed; no function of a rule for years in functions means any, an
        empty minimum none.
    :return: The parts of the rule by the names ``honours.create_honour`` knows.
    :raises RegisterHonourError: 422 for an unknown basis or text that is no number or id.
    """
    try:
        basis = HonourBasis(form.basis)
    except ValueError as error:
        raise service.RegisterHonourError(_("Unbekannte Grundlage."), 422, "basis") from error
    try:
        offices = [uuid.UUID(each) for each in form.office_value_ids or []]
    except ValueError as error:
        raise service.RegisterHonourError(
            _("Diese Funktion gibt es nicht."), 422, "office_value_ids"
        ) from error
    return {
        "basis": basis,
        "years": _number(form.years, "years"),
        "min_active_years": _number(form.min_active_years, "min_active_years") or 0,
        "max_years_after_end": _number(form.max_years_after_end, "max_years_after_end"),
        "own_club_only": bool(form.own_club_only),
        "conditions": [condition for _place, condition in _condition_lines(form)],
        "office_value_ids": offices,
        "grants_honorary": bool(form.grants_honorary),
    }


@catalogue_router.get("", response_class=HTMLResponse)
def catalogue_page(request: Request, ctx: RegisterSetupAccess, db: DbSession) -> HTMLResponse:
    """Shows the catalogue of honours of the club with its use.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/honour_catalog.html",
        {
            "ctx": ctx,
            "rows": service.list_honours(db, account_scope(ctx)),
            "base": catalogue_path(ctx),
            "functions": [
                row.value for row in values.list_values(db, account_scope(ctx), ValueKind.FUNCTION)
            ],
            "max_conditions": service.MAX_CONDITIONS,
            "issuer_labels": ISSUER_LABELS,
            "basis_labels": BASIS_LABELS,
            "settings": honour_settings(db, account_scope(ctx)),
        },
    )


@catalogue_router.post("/settings", response_model=None)
def save_settings_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    active_covers_supporting: Annotated[str, Form(max_length=10)] = "",
    honorary_ends_club_honours: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Saves the rules of the club that stand above the single honour (#1440, #1442).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param active_covers_supporting: Any value lets an active honour stand for the supporting steps.
    :param honorary_ends_club_honours: Any value ends the honours of the club with the honorary
        membership.
    :return: Redirect to the section with a toast.
    """
    set_honour_settings(
        db,
        account_scope(ctx),
        active_covers_supporting=bool(active_covers_supporting),
        honorary_ends_club_honours=bool(honorary_ends_club_honours),
    )
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{catalogue_path(ctx)}#honour-settings")


@catalogue_router.post("", response_model=None)
def create_honour_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    rule: RuleFields,
    name: Annotated[str, Form(max_length=2000)] = "",
    issuer: Annotated[str, Form(max_length=20)] = "verein",
) -> RedirectResponse:
    """Adds an honour at the end of the catalogue.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param rule: The fields of the rule.
    :param name: Name as entered.
    :param issuer: ``verband``, ``verein`` or ``kreis``.
    :return: Redirect to the list with a toast.
    """
    target = catalogue_path(ctx)
    try:
        try:
            wanted_issuer = HonourIssuer(issuer)
        except ValueError as error:
            raise service.RegisterHonourError(
                _("Unbekannter Herausgeber."), 422, "issuer"
            ) from error
        honour = service.create_honour(
            db, account_scope(ctx), name, issuer=wanted_issuer, **rule_values(rule)
        )
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target, rule_field(rule, error.field))
    db.commit()
    flash(request, _("„%(name)s“ angelegt.") % {"name": honour.name})
    return redirect_to(f"{target}#honour-{honour.id}")


@catalogue_router.post("/defaults", response_model=None)
def create_defaults_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession
) -> RedirectResponse:
    """Adds the usual steps of an association and a club; names that exist stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: Redirect to the list with a toast.
    """
    target = catalogue_path(ctx)
    try:
        created = service.create_default_honours(db, account_scope(ctx))
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("%(count)d Ehrungen angelegt.") % {"count": len(created)})
    return redirect_to(target)


@catalogue_router.post("/{honour_id}", response_model=None)
def update_honour_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    honour: HonourByPath,
    rule: RuleFields,
    name: Annotated[str, Form(max_length=2000)] = "",
    issuer: Annotated[str, Form(max_length=20)] = "verein",
    archived: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Changes an honour of the catalogue; people who hold it keep it.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param honour: Honour from the path.
    :param rule: The fields of the rule.
    :param name: New name.
    :param issuer: ``verband``, ``verein`` or ``kreis``.
    :param archived: Any value archives the honour.
    :return: Redirect to the list with a toast.
    """
    target = catalogue_path(ctx)
    try:
        try:
            wanted_issuer = HonourIssuer(issuer)
        except ValueError as error:
            raise service.RegisterHonourError(
                _("Unbekannter Herausgeber."), 422, "issuer"
            ) from error
        service.update_honour(
            db,
            honour,
            {
                "name": name,
                "issuer": wanted_issuer,
                "archived": bool(archived),
                **rule_values(rule),
            },
        )
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target, rule_field(rule, error.field))
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#honour-{honour.id}")


@catalogue_router.post("/{honour_id}/move", response_model=None)
def move_honour_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    honour: HonourByPath,
    direction: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Moves an honour one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param honour: Honour from the path.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the list.
    """
    target = catalogue_path(ctx)
    ids = [row.honour.id for row in service.list_honours(db, honour.account_id)]
    index = ids.index(honour.id)
    other = index - 1 if direction == "up" else index + 1
    if direction not in ("up", "down") or not 0 <= other < len(ids):
        flash(request, _("Dort geht es nicht weiter."), "danger", refused=False)
        return redirect_to(target)
    ids[index], ids[other] = ids[other], ids[index]
    service.reorder_honours(db, honour.account_id, ids)
    db.commit()
    return redirect_to(f"{target}#honour-{honour.id}")


@catalogue_router.post("/{honour_id}/delete", response_model=None)
def delete_honour_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, honour: HonourByPath
) -> RedirectResponse:
    """Deletes an honour nobody holds; one in use is refused and can be archived instead.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param honour: Honour from the path.
    :return: Redirect to the list with a toast.
    """
    target = catalogue_path(ctx)
    name = honour.name
    try:
        service.delete_honour(db, honour)
    except service.RegisterHonourError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("„%(name)s“ gelöscht.") % {"name": name})
    return redirect_to(target)
