# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages "Termine" and "Geburtstage" of the committee (#596), below ``/g/{slug}/committee``.

``/appointments`` lists the dates and invitations (ahead first, past ones folded away, filters
for status and period) with the hints about dates that collide, ``/birthdays`` the birthdays as
a second tab. Forms are modals (#760): a refused entry comes back as a red toast. Reading needs
the read permission of the module (checked by the registry), every change
``ausschuss.schreiben`` (403 without); an object of another group answers 404. The status of an
invitation and the ticks of a birthday are buttons that also work from the building blocks of a
meeting: they send ``return_to`` to come back to the page they came from (local paths below the
committee only).
"""

import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.amounts import plain_amount
from tutti.auth.session import safe_next_path
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    Serenade,
)
from tutti.modules.ausschuss.access import CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_views import (
    INVITATION_BUTTONS,
    OWN_BUTTONS,
    SERENADE_LABELS,
    AppointmentRow,
    appointment_row,
    birthday_row,
    hint_texts,
    project_choices,
)
from tutti.modules.ausschuss.appointments import (
    STATUS_LABELS,
    UNDECIDED,
    AppointmentValues,
    can_see_projects,
    create_appointment,
    delete_appointment,
    hints_by_appointment,
    last_day,
    list_appointments,
    project_names,
    set_appointment_status,
    set_reply_sent,
    update_appointment,
)
from tutti.modules.ausschuss.birthdays import (
    MEMBER_KINDS,
    RETENTION,
    BirthdayValues,
    create_birthday,
    delete_birthday,
    list_birthdays,
    update_birthday,
)
from tutti.modules.ausschuss.birthdays import values_from as birthday_values_from
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.loading import appointment_in_group, birthday_in_group
from tutti.modules.ausschuss.register_birthdays import (
    REGISTER_AHEAD_DAYS,
    REGISTER_READ,
    register_birthdays,
    take_register_birthday,
)
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    parse_date,
    parse_time,
    parse_uuid,
    refuse,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Periods of the filter: dates from today on, the next three months, everything
AHEAD = "ahead"
QUARTER = "quarter"
EVERYTHING = "all"
PERIODS = (AHEAD, QUARTER, EVERYTHING)
PERIOD_LABELS = {
    AHEAD: _l("Ab heute"),
    QUARTER: _l("Nächste drei Monate"),
    EVERYTHING: _l("Alles"),
}
QUARTER_DAYS = 92


class AppointmentForm(BaseModel):
    """Fields of an appointment or invitation, as text."""

    origin: str = "own"
    title: str = ""
    starts_on: str = ""
    ends_on: str = ""
    starts_at: str = ""
    ends_at: str = ""
    host: str = ""
    location: str = ""
    meeting_point: str = ""
    meeting_at: str = ""
    terms: str = ""
    note: str = ""
    project: str = ""


class StatusForm(BaseModel):
    """A new status or the state of the answer, and where to go back to."""

    status: str = ""
    reply_sent: str = ""
    return_to: str = ""


class BirthdayForm(BaseModel):
    """Fields of a birthday, as text."""

    name: str = ""
    day: str = ""
    age: str = ""
    member_kind: str = ""
    gift_amount: str = ""
    serenade: str = "unknown"
    visitors: str = ""
    done: str = ""
    return_to: str = ""


def appointments_page(ctx: GroupContext) -> str:
    """Builds the path of the page "Termine".

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/appointments``.
    """
    return committee_path(ctx, "/appointments")


def birthdays_page(ctx: GroupContext) -> str:
    """Builds the path of the page "Geburtstage".

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/birthdays``.
    """
    return committee_path(ctx, "/birthdays")


def back_to(ctx: GroupContext, return_to: str, fallback: str) -> str:
    """Chooses where an action returns to: a local path below the committee, else the page.

    :param ctx: Group context.
    :param return_to: Path sent by the form, may be empty or foreign.
    :param fallback: Path to use otherwise.
    :return: The path to redirect to.
    """
    path = safe_next_path(return_to) if return_to else "/"
    if path.startswith(committee_path(ctx) + "/") or path == committee_path(ctx):
        return path
    return fallback


def get_appointment(
    appointment_id: uuid.UUID, ctx: CommitteeWriteAccess, db: DbSession
) -> CommitteeAppointment:
    """Loads the appointment of the path from the group.

    :param appointment_id: Id from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The appointment.
    :raises HTTPException: 404 for an appointment of another group.
    """
    try:
        return appointment_in_group(db, ctx.group, appointment_id)
    except LookupError:
        raise not_found() from None


def get_birthday(
    birthday_id: uuid.UUID, ctx: CommitteeWriteAccess, db: DbSession
) -> CommitteeBirthday:
    """Loads the birthday of the path from the group.

    :param birthday_id: Id from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The birthday.
    :raises HTTPException: 404 for a birthday of another group.
    """
    try:
        return birthday_in_group(db, ctx.group, birthday_id)
    except LookupError:
        raise not_found() from None


AppointmentByPath = Annotated[CommitteeAppointment, Depends(get_appointment)]
BirthdayByPath = Annotated[CommitteeBirthday, Depends(get_birthday)]


def appointment_values(form: AppointmentForm, origin: AppointmentOrigin) -> AppointmentValues:
    """Reads an appointment from the sent form.

    :param form: The sent form.
    :param origin: Origin of the appointment.
    :return: The values, without status (the services settle it) and project.
    :raises CommitteeError: for a day, a time or a project that cannot be read.
    """
    starts_on = parse_date(form.starts_on, "starts_on")
    if starts_on is None:
        raise CommitteeError(_("Bitte den ersten Tag angeben."), "starts_on")
    return AppointmentValues(
        title=form.title,
        starts_on=starts_on,
        ends_on=parse_date(form.ends_on, "ends_on"),
        starts_at=parse_time(form.starts_at, "starts_at"),
        ends_at=parse_time(form.ends_at, "ends_at"),
        host=form.host,
        location=form.location,
        meeting_point=form.meeting_point,
        meeting_at=parse_time(form.meeting_at, "meeting_at"),
        origin=origin,
        terms=form.terms,
        note=form.note,
        project_id=parse_uuid(form.project, "project_id", _("Dieses Projekt gibt es nicht.")),
    )


def parse_origin(value: str) -> AppointmentOrigin:
    """Reads the kind of an appointment.

    :param value: ``own`` or ``invitation``.
    :return: The origin.
    :raises CommitteeError: for another word.
    """
    try:
        return AppointmentOrigin(value.strip())
    except ValueError:
        raise CommitteeError(_("Bitte Termin oder Einladung wählen."), "origin") from None


def birthday_values(form: BirthdayForm) -> BirthdayValues:
    """Reads a birthday from the sent form.

    :param form: The sent form.
    :return: The values.
    :raises CommitteeError: for a day, an age, an amount or a serenade that cannot be read.
    """
    day = parse_date(form.day, "day")
    if day is None:
        raise CommitteeError(_("Bitte den Tag angeben."), "day")
    age = None
    if form.age.strip():
        try:
            age = int(form.age.strip())
        except ValueError:
            raise CommitteeError(_("Das Alter muss eine ganze Zahl sein."), "age") from None
    amount = None
    if form.gift_amount.strip():
        try:
            amount = Decimal(plain_amount(form.gift_amount))
        except InvalidOperation:
            raise CommitteeError(_("Der Betrag ist nicht gültig."), "gift_amount") from None
        if not amount.is_finite():
            raise CommitteeError(_("Der Betrag ist nicht gültig."), "gift_amount")
    try:
        serenade = Serenade(form.serenade.strip() or "unknown")
    except ValueError:
        raise CommitteeError(
            _("Das Ständchen ist offen, gewünscht oder nicht gewünscht."), "serenade"
        ) from None
    return BirthdayValues(
        name=form.name,
        day=day,
        age=age,
        member_kind=form.member_kind,
        gift_amount=amount,
        serenade=serenade,
        visitors=form.visitors,
        done=form.done == "1",
    )


# --- Appointments -----------------------------------------------------------------------------


@router.get("/appointments", response_class=HTMLResponse)
def list_appointments_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    status: Annotated[str, Query(max_length=16)] = "",
    period: Annotated[str, Query(max_length=16)] = AHEAD,
) -> HTMLResponse:
    """Shows the dates and invitations of the committee.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param status: Only this status; an unknown one is ignored.
    :param period: ``ahead`` (from today), ``quarter`` (the next three months) or ``all``.
    :return: The page.
    """
    chosen = next((s for s in AppointmentStatus if s.value == status), None)
    period = period if period in PERIODS else AHEAD
    day = today()
    listed = list_appointments(
        db,
        ctx.group,
        status=chosen,
        first=None if period == EVERYTHING else day,
        last=day + timedelta(days=QUARTER_DAYS) if period == QUARTER else None,
    )
    # The hints look at every date still to come, whatever the filter hides
    ahead = list_appointments(db, ctx.group, first=day)
    hints = hints_by_appointment(ahead)
    names = project_names(db, ctx.group, listed, can_see_projects(ctx))

    def row(appointment: CommitteeAppointment) -> AppointmentRow:
        return appointment_row(
            appointment,
            hints=hint_texts(hints.get(appointment.id, []), appointment.id),
            project=names.get(appointment.link_id) if appointment.link_id else None,
        )

    rows = [(a, row(a)) for a in listed]
    return templates.TemplateResponse(
        request,
        "ausschuss/appointments.html",
        {
            "ctx": ctx,
            "upcoming": [r for a, r in rows if last_day(a) >= day],
            "past": [r for a, r in rows if last_day(a) < day][::-1],
            "total": len(rows),
            "chosen": chosen.value if chosen else "",
            "period": period,
            "period_labels": PERIOD_LABELS,
            "status_labels": STATUS_LABELS,
            "projects": project_choices(db, ctx),
            "can_see_projects": can_see_projects(ctx),
            "invitation_buttons": INVITATION_BUTTONS,
            "own_buttons": OWN_BUTTONS,
            "base": committee_path(ctx),
            "undecided": sum(1 for a in ahead if a.status in UNDECIDED),
        },
    )


@router.post("/appointments", response_model=None)
def create_appointment_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[AppointmentForm, Form()],
) -> RedirectResponse:
    """Adds an own date or an invitation.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        create_appointment(
            db,
            ctx.group,
            appointment_values(form, parse_origin(form.origin)),
            may_link_project=can_see_projects(ctx),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, appointments_page(ctx))
    db.commit()
    flash(request, _("Termin angelegt."))
    return redirect_to(appointments_page(ctx))


@router.post("/appointments/{appointment_id}", response_model=None)
def update_appointment_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    appointment: AppointmentByPath,
    form: Annotated[AppointmentForm, Form()],
) -> RedirectResponse:
    """Changes an appointment; kind and status stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param appointment: Appointment from the path.
    :param form: The sent form; the project is kept for a writer who may not see projects.
    :return: Redirect to the page, with a toast.
    """
    sees = can_see_projects(ctx)
    try:
        values = appointment_values(form, appointment.origin)
        update_appointment(
            db,
            ctx.group,
            appointment,
            replace(values, status=appointment.status, reply_sent=appointment.reply_sent),
            may_link_project=sees,
            keep_project=not sees,
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, appointments_page(ctx))
    db.commit()
    flash(request, _("Termin gespeichert."))
    return redirect_to(appointments_page(ctx))


@router.post("/appointments/{appointment_id}/status", response_model=None)
def set_status_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    appointment: AppointmentByPath,
    form: Annotated[StatusForm, Form()],
) -> RedirectResponse:
    """Switches the status of an appointment or marks the answer as sent.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param appointment: Appointment from the path.
    :param form: The new ``status``, or ``reply_sent`` (``1`` or ``0``) for the answer.
    :return: Redirect back to the page the form came from, with a toast.
    """
    target = back_to(ctx, form.return_to, appointments_page(ctx))
    try:
        if form.reply_sent in ("0", "1"):
            set_reply_sent(db, ctx.group, appointment, form.reply_sent == "1")
        else:
            try:
                status = AppointmentStatus(form.status)
            except ValueError:
                raise CommitteeError(_("Diesen Status gibt es nicht."), "status") from None
            set_appointment_status(db, ctx.group, appointment, status)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Status gespeichert."))
    return redirect_to(target)


@router.post("/appointments/{appointment_id}/delete", response_model=None)
def delete_appointment_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, appointment: AppointmentByPath
) -> RedirectResponse:
    """Deletes an appointment; closed minutes keep it in their snapshot.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param appointment: Appointment from the path.
    :return: Redirect to the page, with a toast.
    """
    delete_appointment(db, appointment)
    db.commit()
    flash(request, _("Termin gelöscht."))
    return redirect_to(appointments_page(ctx))


# --- Birthdays --------------------------------------------------------------------------------


@router.get("/birthdays", response_class=HTMLResponse)
def list_birthdays_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    period: Annotated[str, Query(max_length=16)] = AHEAD,
) -> HTMLResponse:
    """Shows the birthdays the committee looks after.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param period: ``ahead`` (from today), ``quarter`` (the next three months) or ``all``.
    :return: The page.
    """
    period = period if period in PERIODS else AHEAD
    day = today()
    listed = list_birthdays(
        db,
        ctx.group,
        first=None if period == EVERYTHING else day,
        last=day + timedelta(days=QUARTER_DAYS) if period == QUARTER else None,
    )
    rows = [birthday_row(b) for b in listed]
    # Round birthdays of the card index (#721): only for those who may read it, nothing is stored
    from_register = (
        register_birthdays(db, ctx.group, day, day + timedelta(days=REGISTER_AHEAD_DAYS))
        if ctx.can(REGISTER_READ)
        else []
    )
    return templates.TemplateResponse(
        request,
        "ausschuss/birthdays.html",
        {
            "ctx": ctx,
            "from_register": from_register,
            "upcoming": [r for r in rows if r.day >= day],
            "past": [r for r in rows if r.day < day][::-1],
            "total": len(rows),
            "period": period,
            "period_labels": PERIOD_LABELS,
            "kind_labels": MEMBER_KINDS,
            "serenade_labels": SERENADE_LABELS,
            "serenade_choices": (Serenade.UNKNOWN, Serenade.WANTED, Serenade.UNWANTED),
            "retention_days": RETENTION.days,
            "base": committee_path(ctx),
            "today": day,
        },
    )


@router.post("/birthdays/from-register", response_model=None)
def take_register_birthday_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    person_id: Annotated[uuid.UUID, Form()],
    day: Annotated[date, Form()],
) -> RedirectResponse:
    """Takes a round birthday of the card index over as a birthday of the committee (#721).

    The birthday is computed again from the record, so only what the page offered can be taken:
    the person must have consented and be a member, the day must be one of their round
    birthdays. The year of birth is not copied.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param person_id: The record.
    :param day: The day of the birthday.
    :return: Redirect to the page, with a toast (red when the committee refuses a value).
    :raises HTTPException: 404 without ``mitglieder.lesen``, with the module off or when the
        record has no such birthday.
    """
    if not ctx.can(REGISTER_READ):
        raise not_found()
    try:
        take_register_birthday(db, ctx.group, person_id, day)
    except LookupError:
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
        return redirect_to(birthdays_page(ctx))
    db.commit()
    flash(request, _("Geburtstag angelegt."))
    return redirect_to(birthdays_page(ctx))


@router.post("/birthdays", response_model=None)
def create_birthday_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[BirthdayForm, Form()],
) -> RedirectResponse:
    """Adds a birthday.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        create_birthday(db, ctx.group, birthday_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, birthdays_page(ctx))
    db.commit()
    flash(request, _("Geburtstag angelegt."))
    return redirect_to(birthdays_page(ctx))


@router.post("/birthdays/{birthday_id}", response_model=None)
def update_birthday_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    birthday: BirthdayByPath,
    form: Annotated[BirthdayForm, Form()],
) -> RedirectResponse:
    """Changes a birthday.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param birthday: Birthday from the path.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        values = birthday_values(form)
        update_birthday(db, birthday, replace(values, done=birthday.done))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, birthdays_page(ctx))
    db.commit()
    flash(request, _("Geburtstag gespeichert."))
    return redirect_to(birthdays_page(ctx))


@router.post("/birthdays/{birthday_id}/done", response_model=None)
def tick_birthday_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    birthday: BirthdayByPath,
    form: Annotated[BirthdayForm, Form()],
) -> RedirectResponse:
    """Ticks a birthday off or takes the tick back.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param birthday: Birthday from the path.
    :param form: ``done`` (``1`` or ``0``) and ``return_to``.
    :return: Redirect back to the page the form came from, with a toast.
    """
    target = back_to(ctx, form.return_to, birthdays_page(ctx))
    values = birthday_values_from(birthday)
    try:
        update_birthday(db, birthday, replace(values, done=form.done == "1"))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Geburtstag erledigt.") if form.done == "1" else _("Haken entfernt."))
    return redirect_to(target)


@router.post("/birthdays/{birthday_id}/delete", response_model=None)
def delete_birthday_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, birthday: BirthdayByPath
) -> RedirectResponse:
    """Deletes a birthday; only minutes closed before 2026-12-23 still show it (#1112).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param birthday: Birthday from the path.
    :return: Redirect to the page, with a toast.
    """
    delete_birthday(db, birthday)
    db.commit()
    flash(request, _("Geburtstag gelöscht."))
    return redirect_to(birthdays_page(ctx))
