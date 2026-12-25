# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup page of the line-up of the committee (#593), below ``/g/{slug}/committee/seats``.

Lists who belongs to the committee (member or free-text name, office, kind, term, nickname,
period) grouped by office (#753), adds, changes, sorts (within an office), lets somebody step down
(an end date) and deletes. Seats that ended are listed apart and hidden until asked for. The page
warns about members of the line-up who hold no ``ausschuss.lesen`` (the line-up grants no rights,
they come from roles only) and shows the hints on the offices. The end of a term is suggested from
the term of the office by a small fragment (htmx), the server computes it. Everything here needs
``ausschuss.vorlagen`` (403 without); a seat of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import CommitteeSeat, Group, Membership, User
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.common import CommitteeError, Person, person_label
from tutti.modules.ausschuss.history import SEAT_KIND
from tutti.modules.ausschuss.history_text import APPOINTMENT_LABELS, SEAT_KIND_LABELS
from tutti.modules.ausschuss.loading import office_in_group, seat_in_group
from tutti.modules.ausschuss.office_views import (
    INTERIM_KINDS,
    group_by_office,
    parse_kind,
    safe_prefix,
    seat_row,
)
from tutti.modules.ausschuss.offices import office_hints, office_settings, offices_of
from tutti.modules.ausschuss.seats import (
    TERM_KINDS,
    SeatValues,
    create_seat,
    delete_seat,
    end_seat,
    is_current,
    order_seats,
    seats_of,
    seats_without_read,
    suggested_until,
    update_seat,
)
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    moved,
    parse_date,
    parse_uuid,
    refuse,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class SeatForm(BaseModel):
    """Fields of a seat, as text; ``membership`` wins over ``name``."""

    membership: str = ""
    name: str = ""
    function: str = ""
    short_name: str = ""
    active_from: str = ""
    active_to: str = ""
    office: str = ""
    kind: str = ""
    elected_on: str = ""
    elected_until: str = ""


class EndForm(BaseModel):
    """The last day of a seat."""

    active_to: str = ""


# What the form calls a field the service names differently, so the message stands at its input
FORM_FIELDS = {"membership_id": "membership", "office_id": "office"}


class MoveForm(BaseModel):
    """The direction to move an entry: ``up`` or ``down``."""

    direction: str = ""


def seats_page(ctx: GroupContext) -> str:
    """Builds the path of the page of the line-up.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/seats``.
    """
    return committee_path(ctx, "/seats")


def get_seat(seat_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession) -> CommitteeSeat:
    """Loads the seat of the path from the group.

    :param seat_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The seat.
    :raises HTTPException: 404 for a seat of another group.
    """
    try:
        return seat_in_group(db, ctx.group, seat_id)
    except LookupError:
        raise not_found() from None


SeatByPath = Annotated[CommitteeSeat, Depends(get_seat)]


def member_options(db: Session, group: Group) -> list[tuple[uuid.UUID, str]]:
    """Lists the members of the group to choose from.

    :param db: Database session.
    :param group: The group.
    :return: Membership id and display name, by name.
    """
    rows = db.execute(
        select(Membership.id, User.display_name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id)
    ).all()
    return sorted(((row[0], row[1]) for row in rows), key=lambda row: row[1].lower())


def seat_values(form: SeatForm) -> SeatValues:
    """Reads a seat from the sent form.

    :param form: The sent form.
    :return: The values.
    :raises CommitteeError: for a member or a day that cannot be read.
    """
    return SeatValues(
        person=Person(
            parse_uuid(form.membership, "membership_id", _("Dieses Mitglied gibt es nicht.")),
            form.name,
        ),
        short_name=form.short_name,
        function=form.function,
        active_from=parse_date(form.active_from, "active_from"),
        active_to=parse_date(form.active_to, "active_to"),
        office_id=parse_uuid(form.office, "office_id", _("Dieses Amt gibt es nicht.")),
        elected_on=parse_date(form.elected_on, "elected_on"),
        elected_until=parse_date(form.elected_until, "elected_until"),
        kind=parse_kind(form.kind),
    )


@router.get("/seats", response_class=HTMLResponse)
def list_seats(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    ended: Annotated[bool, Query()] = False,
    history: Annotated[uuid.UUID | None, Query()] = None,
) -> HTMLResponse:
    """Shows the line-up, the seats that ended only on request, and the history of one seat.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param ended: Also list the seats that ended.
    :param history: A seat whose history is shown below the lists; an unknown one is ignored.
    :return: The page.
    """
    history_url = None
    if history is not None:
        try:
            history_url = f"{seats_page(ctx)}/{seat_in_group(db, ctx.group, history).id}/history"
        except LookupError:
            history_url = None
    shared = getattr(request.app.state, "shared", None)
    unread = {seat.id for seat in seats_without_read(db, ctx.group, shared)}
    offices = offices_of(db, ctx.group)
    office_names = {office.id: office.name for office in offices}
    rows = [
        seat_row(
            seat,
            person_label(db, seat.membership_id, seat.name) or "",
            seat.id in unread,
            office_names,
        )
        for seat in seats_of(db, ctx.group)
    ]
    current = [row for row in rows if is_current(row.seat)]
    past = [row for row in rows if not is_current(row.seat)]
    return templates.TemplateResponse(
        request,
        "ausschuss/seats.html",
        {
            "ctx": ctx,
            "groups": group_by_office(current, offices, keep_empty=True),
            "current": current,
            "past": past,
            "unread": [row for row in rows if row.without_read],
            "offices": offices,
            "kind_labels": SEAT_KIND_LABELS,
            "appointment_labels": APPOINTMENT_LABELS,
            "interim_kinds": INTERIM_KINDS,
            "hints": office_hints(db, ctx.group, shared, with_roles=False),
            "show_ended": ended,
            "members": member_options(db, ctx.group),
            "today": today(),
            "base": seats_page(ctx),
            "history_url": history_url,
        },
    )


@router.get("/seats/term-end", response_class=HTMLResponse)
def seat_term_end(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    prefix: Annotated[str, Query(max_length=80)] = "seat",
    office: Annotated[str, Query(max_length=40)] = "",
    elected_on: Annotated[str, Query(max_length=10)] = "",
    kind: Annotated[str, Query(max_length=20)] = "",
    elected_until: Annotated[str, Query(max_length=10)] = "",
    last_suggestion: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse:
    """Returns the field "Gewählt bis" with the end of the term suggested.

    For the kinds that run for a term the suggestion is the election day plus the term of the
    office. Ersatzwahl and kommissarisch hold until the next general meeting, so the suggestion is
    the day of that meeting from the settings, or no day when none is set. A day typed by hand
    stays: the field is only overwritten while it is empty or still shows the suggestion made last
    time (``last_suggestion``, sent back by the form). The form asks again whenever the office, the
    day or the kind changes (htmx), so no script computes dates in the browser.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param prefix: Prefix of the ids of the form the field sits in.
    :param office: Chosen office (an id); an unknown one or one of another group is ignored.
    :param elected_on: Day of the election, ``YYYY-MM-DD``.
    :param kind: Kind of the seat.
    :param elected_until: What stands in the field now.
    :param last_suggestion: What the server suggested the last time, empty if it did not.
    :return: The field with its label.
    """
    suggestion = None
    mode = "plain"
    try:
        seat_kind = parse_kind(kind)
    except CommitteeError:
        seat_kind = None
    if seat_kind in INTERIM_KINDS:
        suggestion = office_settings(db, ctx.group).next_assembly_on
        mode = "assembly" if suggestion else "assembly_unset"
    elif seat_kind in TERM_KINDS:
        try:
            chosen = parse_uuid(office, "office_id", "")
            day = parse_date(elected_on, "elected_on")
            if chosen is not None and day is not None:
                suggestion = suggested_until(day, office_in_group(db, ctx.group, chosen).term_years)
        except (CommitteeError, LookupError):
            suggestion = None
        mode = "term" if suggestion else "plain"
    suggested = suggestion.isoformat() if suggestion else ""
    untouched = elected_until in ("", last_suggestion)
    return templates.TemplateResponse(
        request,
        "ausschuss/_term_end.html",
        {
            "prefix": safe_prefix(prefix),
            "value": suggested if untouched else elected_until,
            "suggested": suggested,
            "mode": mode,
        },
    )


@router.post("/seats", response_model=None)
def create_seat_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[SeatForm, Form()],
) -> RedirectResponse:
    """Adds a seat at the end of the line-up.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        create_seat(db, ctx.group, seat_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, seats_page(ctx), FORM_FIELDS)
    db.commit()
    flash(request, _("Platz in der Besetzung angelegt."))
    return redirect_to(seats_page(ctx))


@router.post("/seats/{seat_id}", response_model=None)
def update_seat_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
    form: Annotated[SeatForm, Form()],
) -> RedirectResponse:
    """Changes a seat.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        update_seat(db, ctx.group, seat, seat_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, seats_page(ctx), FORM_FIELDS)
    db.commit()
    flash(request, _("Besetzung gespeichert."))
    return redirect_to(seats_page(ctx))


@router.post("/seats/{seat_id}/end", response_model=None)
def end_seat_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
    form: Annotated[EndForm, Form()],
) -> RedirectResponse:
    """Lets somebody step down: sets the last day of the seat.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :param form: The last day.
    :return: Redirect to the page, with a toast.
    """
    try:
        last_day = parse_date(form.active_to, "active_to")
        if last_day is None:
            raise CommitteeError(_("Bitte den letzten Tag angeben."), "active_to")
        end_seat(db, ctx.group, seat, last_day)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, seats_page(ctx), FORM_FIELDS)
    db.commit()
    flash(request, _("Ausscheiden eingetragen."))
    return redirect_to(seats_page(ctx))


@router.post("/seats/{seat_id}/move", response_model=None)
def move_seat_route(
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
    form: Annotated[MoveForm, Form()],
) -> RedirectResponse:
    """Moves a seat one place up or down among the seats next to it on the page.

    Current seats are listed by office, so they move within their office; ended seats are one list.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :param form: The direction.
    :return: Redirect to the page.
    """
    everyone = seats_of(db, ctx.group)
    current = is_current(seat)

    def neighbour(each: CommitteeSeat) -> bool:
        """Tells whether a seat is listed in the same list as the moved one."""
        if is_current(each) != current:
            return False
        return not current or each.office_id == seat.office_id

    group_ids = [each.id for each in everyone if neighbour(each)]
    new_group = iter(moved(group_ids, seat.id, form.direction))
    # The seats of other lists keep their slots, the moved ones fill theirs in the new order
    order = [next(new_group) if neighbour(each) else each.id for each in everyone]
    order_seats(db, ctx.group, order)
    db.commit()
    suffix = "" if current else "?ended=1"
    return redirect_to(f"{seats_page(ctx)}{suffix}#seat-{seat.id}")


@router.post("/seats/{seat_id}/delete", response_model=None)
def delete_seat_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, seat: SeatByPath
) -> RedirectResponse:
    """Deletes a seat; old minutes keep the names they show.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :return: Redirect to the page, with a toast.
    """
    delete_seat(db, seat)
    db.commit()
    flash(request, _("Platz aus der Besetzung gelöscht."))
    return redirect_to(seats_page(ctx))


@router.get("/seats/{seat_id}/history", response_class=HTMLResponse)
def seat_history(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a seat, newest first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, SEAT_KIND),
        seat.id,
        url=f"{seats_page(ctx)}/{seat.id}/history",
        page_url=f"{seats_page(ctx)}?history={seat.id}&ended=1",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/seats/{seat_id}/history", response_model=None)
def add_seat_correction(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a seat; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :param note: Text of the correction.
    :return: Redirect to the history of the seat on the page.
    """
    kind = history_kind_for(ctx, SEAT_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, seat.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{seats_page(ctx)}?history={seat.id}&ended=1#verlauf")
