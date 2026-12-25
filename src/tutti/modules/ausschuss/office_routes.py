# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup page of the offices of the committee (#753), below ``/g/{slug}/committee/offices``.

The catalogue of offices as the regulations name them: places (fewest and most people), part of the
committee or not, filled by election or appointment, term in years, chair, order and the place in
the regulations (shown as a link to them). Next to it the settings: the day of the next general
meeting, which "Wahlen fällig" uses as its cut-off, and the three hints that can be switched off.
Everything here needs ``ausschuss.vorlagen`` (403 without), the page is part of the administration
(``admin_nav``). An office of another group answers 404. The forms are modals, a refused entry comes
back as a toast. Offices grant no rights.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.mail import mail_enabled
from tutti.models import CommitteeOffice
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.bylaw_refs import BylawLinks
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.history import OFFICE_KIND
from tutti.modules.ausschuss.history_text import APPOINTMENT_LABELS
from tutti.modules.ausschuss.loading import office_in_group
from tutti.modules.ausschuss.office_views import (
    parse_appointment,
    parse_int,
    reference_pieces,
)
from tutti.modules.ausschuss.offices import (
    OfficeSettings,
    OfficeValues,
    create_default_offices,
    create_office,
    delete_office,
    holders_of,
    office_settings,
    offices_of,
    order_offices,
    store_office_settings,
    update_office,
)
from tutti.modules.ausschuss.reminders import reminder_settings
from tutti.modules.ausschuss.setup_forms import committee_path, moved, parse_date, refuse
from tutti.modules.ausschuss.signing import signing_settings
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class OfficeForm(BaseModel):
    """Fields of an office, as text; a checkbox that is not ticked is not sent."""

    name: str = ""
    seats_min: str = "1"
    seats_max: str = "1"
    term_years: str = "2"
    appointment: str = ""
    in_committee: bool = False
    is_chair: bool = False
    bylaw_ref: str = ""


class SettingsForm(BaseModel):
    """The settings of the offices, as text; a checkbox that is not ticked is not sent."""

    next_assembly_on: str = ""
    hint_many_offices: bool = False
    hint_chair_staffing: bool = False
    hint_auditor_in_committee: bool = False


class MoveForm(BaseModel):
    """The direction to move an entry: ``up`` or ``down``."""

    direction: str = ""


def offices_page(ctx: CommitteeTemplatesAccess) -> str:
    """Builds the path of the page of the offices.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/offices``.
    """
    return committee_path(ctx, "/offices")


def get_office(
    office_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession
) -> CommitteeOffice:
    """Loads the office of the path from the group.

    :param office_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The office.
    :raises HTTPException: 404 for an office of another group.
    """
    try:
        return office_in_group(db, ctx.group, office_id)
    except LookupError:
        raise not_found() from None


OfficeByPath = Annotated[CommitteeOffice, Depends(get_office)]


def office_values(form: OfficeForm) -> OfficeValues:
    """Reads an office from the sent form.

    :param form: The sent form.
    :return: The values.
    :raises CommitteeError: for a number or a way of filling that cannot be read.
    """
    return OfficeValues(
        name=form.name,
        seats_min=parse_int(form.seats_min, "seats_min", _("Die Mindestzahl der Plätze fehlt.")),
        seats_max=parse_int(form.seats_max, "seats_max", _("Die Höchstzahl der Plätze fehlt.")),
        in_committee=form.in_committee,
        appointment=parse_appointment(form.appointment),
        term_years=parse_int(form.term_years, "term_years", _("Die Amtsdauer fehlt.")),
        is_chair=form.is_chair,
        bylaw_ref=form.bylaw_ref,
    )


@router.get("/offices", response_class=HTMLResponse)
def list_offices(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    history: Annotated[uuid.UUID | None, Query()] = None,
) -> HTMLResponse:
    """Shows the offices with their places, the settings and, on request, one office's history.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param history: An office whose history is shown below the list; an unknown one is ignored.
    :return: The page.
    """
    history_url = None
    if history is not None:
        try:
            history_url = (
                f"{offices_page(ctx)}/{office_in_group(db, ctx.group, history).id}/history"
            )
        except LookupError:
            history_url = None
    offices = offices_of(db, ctx.group)
    linker = BylawLinks(db, ctx).linker_for(None)
    return templates.TemplateResponse(
        request,
        "ausschuss/offices.html",
        {
            "ctx": ctx,
            "offices": offices,
            "held": holders_of(db, ctx.group),
            "references": reference_pieces(linker, offices),
            "appointment_labels": APPOINTMENT_LABELS,
            "settings": office_settings(db, ctx.group),
            "signing": signing_settings(db, ctx.group),
            "reminders": reminder_settings(db, ctx.group),
            "mail_on": mail_enabled(request.app.state.settings),
            "base": offices_page(ctx),
            "history_url": history_url,
        },
    )


@router.post("/offices", response_model=None)
def create_office_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[OfficeForm, Form()],
) -> RedirectResponse:
    """Adds an office at the end of the order.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        office = create_office(db, ctx.group, office_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, offices_page(ctx))
    db.commit()
    flash(request, _("Amt „{name}“ angelegt.").format(name=office.name))
    return redirect_to(offices_page(ctx))


@router.post("/offices/defaults", response_model=None)
def create_default_offices_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession
) -> RedirectResponse:
    """Adds the usual offices of a club that the group does not have yet.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Redirect to the page, with a toast that names how many were added.
    """
    created = create_default_offices(db, ctx.group)
    db.commit()
    if created:
        flash(
            request,
            ngettext("{num} Amt angelegt.", "{num} Ämter angelegt.", len(created)).format(
                num=len(created)
            ),
        )
    else:
        flash(request, _("Alle üblichen Ämter gibt es schon."), "info")
    return redirect_to(offices_page(ctx))


@router.post("/office-settings", response_model=None)
def store_settings_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[SettingsForm, Form()],
) -> RedirectResponse:
    """Saves the day of the next general meeting and the hints that are switched on.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        store_office_settings(
            db,
            ctx.group,
            OfficeSettings(
                parse_date(form.next_assembly_on, "next_assembly_on"),
                form.hint_many_offices,
                form.hint_chair_staffing,
                form.hint_auditor_in_committee,
            ),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, offices_page(ctx))
    db.commit()
    flash(request, _("Einstellungen gespeichert."))
    return redirect_to(f"{offices_page(ctx)}#settings-heading")


@router.post("/offices/{office_id}", response_model=None)
def update_office_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    office: OfficeByPath,
    form: Annotated[OfficeForm, Form()],
) -> RedirectResponse:
    """Changes an office.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        update_office(db, ctx.group, office, office_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, offices_page(ctx))
    db.commit()
    flash(request, _("Amt gespeichert."))
    return redirect_to(f"{offices_page(ctx)}#office-{office.id}")


@router.post("/offices/{office_id}/move", response_model=None)
def move_office_route(
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    office: OfficeByPath,
    form: Annotated[MoveForm, Form()],
) -> RedirectResponse:
    """Moves an office one place up or down.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :param form: The direction.
    :return: Redirect to the page.
    """
    ids = [each.id for each in offices_of(db, ctx.group)]
    order_offices(db, ctx.group, moved(ids, office.id, form.direction))
    db.commit()
    return redirect_to(f"{offices_page(ctx)}#office-{office.id}")


@router.post("/offices/{office_id}/delete", response_model=None)
def delete_office_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, office: OfficeByPath
) -> RedirectResponse:
    """Deletes an office; its seats stay and keep its name as their function.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :return: Redirect to the page, with a toast.
    """
    name = office.name
    delete_office(db, office)
    db.commit()
    flash(request, _("Amt „{name}“ gelöscht.").format(name=name))
    return redirect_to(offices_page(ctx))


@router.get("/offices/{office_id}/history", response_class=HTMLResponse)
def office_history_part(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    office: OfficeByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of an office, newest first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, OFFICE_KIND),
        office.id,
        url=f"{offices_page(ctx)}/{office.id}/history",
        page_url=f"{offices_page(ctx)}?history={office.id}",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/offices/{office_id}/history", response_model=None)
def add_office_correction(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    office: OfficeByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of an office; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :param note: Text of the correction.
    :return: Redirect to the history of the office on the page.
    """
    kind = history_kind_for(ctx, OFFICE_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, office.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{offices_page(ctx)}?history={office.id}#verlauf")
