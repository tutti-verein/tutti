# SPDX-License-Identifier: AGPL-3.0-or-later
"""Appointments and invitations of the committee (#596): rules, order, hints and the block.

An appointment is one record for two things: a date the group sets itself (``origin`` ``own``)
and an invitation from outside (``invitation``) that runs through ``open`` (not looked at),
``polling`` (the musicians are asked), ``accepted`` or ``declined`` until somebody answers.
An accepted invitation is a date like any other: it shows under "Termine" without being copied
(decision of the issue). ``reply_sent`` says whether the answer left the house; it only exists for
an invitation that is accepted or declined and falls back to ``False`` when the status changes.
An own date is always ``accepted`` (or ``cancelled``): nobody decides over it.

An appointment may name a project of the organisation (``link_kind`` ``organisation.project``,
``link_id``), kept as kind and id only like ``planning_references``. The name is shown only to
somebody who may read the organisation (``can_see_projects``); the committee never reaches into
the tables of the organisation beyond reading the name of a project of the same group.

Order is by first day, then time of day, so a date over several days sits at its first day and the
change of the year needs no special care. ``block_appointments`` is the building block of the
minutes: the dates ahead and every invitation without a decision. ``overlap_hints`` finds dates
that collide or lie on the same weekend. Writing needs ``ausschuss.schreiben`` (the callers check
it); every change leaves a history entry.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, time, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.date_limits import check_days
from tutti.history.service import record_event
from tutti.i18n import _, _l
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeLetter,
    CommitteeMeeting,
    Group,
    PlanningProject,
)
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    MAX_TEXT,
    CommitteeError,
    changes_of,
    check_period,
    check_time,
    check_times,
    lock_and_reread,
    required_text,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.history import APPOINTMENT_FIELDS, APPOINTMENT_KIND

# Kind of the object an appointment may name, as the organisation announces it
PROJECT_LINK_KIND = "organisation.project"
# Module and permission that decide who sees the name of the project
ORGANISATION_MODULE = "organisation"

# Statuses of an invitation nobody has decided on yet
UNDECIDED = (AppointmentStatus.OPEN, AppointmentStatus.POLLING)
# Statuses with an answer to send
ANSWERED = (AppointmentStatus.ACCEPTED, AppointmentStatus.DECLINED)
# Statuses an own date can take: nobody decides over it, it only can be called off
OWN_STATUSES = (AppointmentStatus.ACCEPTED, AppointmentStatus.CANCELLED)
# Statuses that still take place or may take place, for the hints about collisions
ACTIVE_STATUSES = (
    AppointmentStatus.OPEN,
    AppointmentStatus.POLLING,
    AppointmentStatus.ACCEPTED,
)

STATUS_LABELS = {
    AppointmentStatus.OPEN: _l("Offen"),
    AppointmentStatus.POLLING: _l("Abfrage läuft"),
    AppointmentStatus.ACCEPTED: _l("Zugesagt"),
    AppointmentStatus.DECLINED: _l("Abgesagt"),
    AppointmentStatus.CANCELLED: _l("Findet nicht statt"),
}
ORIGIN_LABELS = {
    AppointmentOrigin.OWN: _l("Eigener Termin"),
    AppointmentOrigin.INVITATION: _l("Einladung"),
}

# Two dates share a weekend when their days touch the same Saturday or Sunday; longer dates are
# looked at for this many days only, so a mistyped end year costs nothing
MAX_HINT_DAYS = 60
# The kinds of hint
OVERLAP = "overlap"
SAME_WEEKEND = "same_weekend"


@dataclass(frozen=True)
class AppointmentValues:
    """What is entered for an appointment.

    :param title: Short title.
    :param starts_on: First day.
    :param ends_on: Last day of a date over several days, ``None`` for one day.
    :param starts_at: Time of day of the start, on a quarter of an hour.
    :param ends_at: Time of day of the end, on a quarter of an hour.
    :param host: Who invites.
    :param location: Place.
    :param meeting_point: Where the group meets before leaving.
    :param meeting_at: When the group meets or leaves, on a quarter of an hour.
    :param origin: ``own`` or ``invitation``; cannot change after creating.
    :param status: Wanted status; ``None`` takes ``accepted`` for an own date, ``open`` for an
        invitation.
    :param reply_sent: Whether the answer to the invitation was sent.
    :param terms: Conditions (fee, discount, return visit), Markdown.
    :param note: Free note, Markdown.
    :param project_id: Project of the organisation of the same group, ``None`` for none.
    """

    title: str
    starts_on: date
    ends_on: date | None = None
    starts_at: time | None = None
    ends_at: time | None = None
    host: str | None = None
    location: str | None = None
    meeting_point: str | None = None
    meeting_at: time | None = None
    origin: AppointmentOrigin = AppointmentOrigin.OWN
    status: AppointmentStatus | None = None
    reply_sent: bool = False
    terms: str | None = None
    note: str | None = None
    project_id: uuid.UUID | None = None


@dataclass(frozen=True)
class AppointmentHint:
    """A note that two dates collide or lie close together.

    :param kind: ``overlap`` (same day and times that cross or are unknown) or ``same_weekend``.
    :param first: The date that starts first.
    :param second: The other date.
    """

    kind: str
    first: CommitteeAppointment
    second: CommitteeAppointment


def values_from(appointment: CommitteeAppointment) -> AppointmentValues:
    """Reads the values of an appointment, e.g. to change one field of it.

    :param appointment: The appointment.
    :return: Its values; the project is the id of the link.
    """
    return AppointmentValues(
        title=appointment.title,
        starts_on=appointment.starts_on,
        ends_on=appointment.ends_on,
        starts_at=appointment.starts_at,
        ends_at=appointment.ends_at,
        host=appointment.host,
        location=appointment.location,
        meeting_point=appointment.meeting_point,
        meeting_at=appointment.meeting_at,
        origin=appointment.origin,
        status=appointment.status,
        reply_sent=appointment.reply_sent,
        terms=appointment.terms,
        note=appointment.note,
        project_id=appointment.link_id,
    )


def can_see_projects(ctx: GroupContext) -> bool:
    """Tells whether the user may see the projects the appointments name.

    :param ctx: Group context of the request.
    :return: ``True`` when the group uses the organisation and the user may read it.
    """
    from tutti.modules import module_readable

    return module_readable(ctx, ORGANISATION_MODULE)


def project_names(
    db: Session,
    group: Group,
    appointments: Sequence[CommitteeAppointment] | Sequence[CommitteeLetter],
    visible: bool,
) -> dict[uuid.UUID, str]:
    """Looks up the names of the projects a list of appointments or letters names.

    :param db: Database session.
    :param group: Group of the appointments; a project of another group is never named.
    :param appointments: The appointments or letters.
    :param visible: ``can_see_projects`` of the reader; ``False`` gives nothing.
    :return: Name by project id; a project that is gone is missing.
    """
    ids = {a.link_id for a in appointments if a.link_kind == PROJECT_LINK_KIND and a.link_id}
    if not visible or not ids:
        return {}
    rows = db.execute(
        select(PlanningProject.id, PlanningProject.name).where(
            PlanningProject.group_id == group.id, PlanningProject.id.in_(ids)
        )
    )
    return {project_id: name for project_id, name in rows}


def check_status(origin: AppointmentOrigin, status: AppointmentStatus) -> None:
    """Checks that a status fits the origin of an appointment.

    :param origin: ``own`` or ``invitation``.
    :param status: The status.
    :raises CommitteeError: for an own date that is not decided on (``open``, ``polling``,
        ``declined``).
    """
    if origin == AppointmentOrigin.OWN and status not in OWN_STATUSES:
        raise CommitteeError(
            _("Ein eigener Termin ist zugesagt oder findet nicht statt."), "status"
        )


def _project_link(
    db: Session, group: Group, values: AppointmentValues, may_link_project: bool
) -> tuple[str | None, uuid.UUID | None]:
    """Checks the project of an appointment.

    :param db: Database session.
    :param group: Group of the appointment.
    :param values: Entered values.
    :param may_link_project: Whether the writer may see projects (``can_see_projects``).
    :return: Kind and id of the link, both ``None`` for none.
    :raises CommitteeError: without the right to see projects or for a project that is not one
        of the group.
    """
    if values.project_id is None:
        return None, None
    if not may_link_project:
        raise CommitteeError(
            _("Projekte lassen sich nur mit dem Recht zum Lesen der Organisation verknüpfen."),
            "project_id",
        )
    project = db.get(PlanningProject, values.project_id)
    if project is None or project.group_id != group.id:
        raise CommitteeError(_("Dieses Projekt gibt es in der Gruppe nicht."), "project_id")
    return PROJECT_LINK_KIND, project.id


def _apply_appointment(
    db: Session,
    group: Group,
    appointment: CommitteeAppointment,
    values: AppointmentValues,
    *,
    may_link_project: bool,
    keep_project: bool,
) -> None:
    """Checks the values of an appointment and writes them into it.

    :param db: Database session.
    :param group: Group of the appointment.
    :param appointment: The appointment to fill; its ``origin`` must be set already.
    :param values: Entered values.
    :param may_link_project: Whether the writer may see projects.
    :param keep_project: Leave the link as it is and ignore ``values.project_id``.
    :raises CommitteeError: when a value breaks a rule.
    """
    check_days(CommitteeError, appointment, starts_on=values.starts_on, ends_on=values.ends_on)
    appointment.title = required_text(values.title, "title", _("Der Titel"))
    check_period(values.starts_on, values.ends_on, "ends_on", _("Das Ende"))
    appointment.starts_on = values.starts_on
    appointment.ends_on = None if values.ends_on == values.starts_on else values.ends_on
    if appointment.ends_on is None:
        appointment.starts_at, appointment.ends_at = check_times(values.starts_at, values.ends_at)
    else:
        appointment.starts_at = check_time(values.starts_at, "starts_at")
        appointment.ends_at = check_time(values.ends_at, "ends_at")
    appointment.host = text_or_none(values.host, "host", _("Der Veranstalter"), MAX_NAME)
    appointment.location = text_or_none(values.location, "location", _("Der Ort"), MAX_NAME)
    appointment.meeting_point = text_or_none(
        values.meeting_point, "meeting_point", _("Der Treffpunkt"), MAX_NAME
    )
    appointment.meeting_at = check_time(values.meeting_at, "meeting_at")
    appointment.terms = text_or_none(values.terms, "terms", _("Die Bedingungen"), MAX_TEXT)
    appointment.note = text_or_none(values.note, "note", _("Die Notiz"), MAX_TEXT)
    if not keep_project:
        appointment.link_kind, appointment.link_id = _project_link(
            db, group, values, may_link_project
        )


def _status_and_answer(
    origin: AppointmentOrigin,
    old: CommitteeAppointment | None,
    values: AppointmentValues,
    *,
    reply_sent_given: bool = False,
) -> tuple[AppointmentStatus, bool]:
    """Settles status and ``reply_sent`` of an appointment from what is entered.

    A change of the status resets ``reply_sent`` unless the caller states it explicitly: the answer
    belongs to the decision it answered.

    :param origin: Origin of the appointment.
    :param old: The appointment before the change, ``None`` for a new one.
    :param values: Entered values.
    :param reply_sent_given: Whether the caller sent ``reply_sent`` along with the change.
    :return: Status and whether the answer was sent.
    :raises CommitteeError: for a status that does not fit the origin or an answer to something
        not decided.
    """
    default = (
        AppointmentStatus.ACCEPTED if origin == AppointmentOrigin.OWN else AppointmentStatus.OPEN
    )
    status = values.status or default
    check_status(origin, status)
    sent = values.reply_sent
    if old is not None and status != old.status and not reply_sent_given:
        sent = False
    if sent and (origin != AppointmentOrigin.INVITATION or status not in ANSWERED):
        raise CommitteeError(
            _("Eine Antwort gibt es nur zu einer Einladung, über die entschieden ist."),
            "reply_sent",
        )
    return status, sent


def create_appointment(
    db: Session, group: Group, values: AppointmentValues, *, may_link_project: bool = False
) -> CommitteeAppointment:
    """Adds an appointment or invitation.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :param may_link_project: Whether the writer may see projects (``can_see_projects``).
    :return: The new appointment, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    status, sent = _status_and_answer(values.origin, None, values)
    appointment = CommitteeAppointment(
        id=uuid.uuid4(), group_id=group.id, origin=values.origin, status=status, reply_sent=sent
    )
    _apply_appointment(
        db, group, appointment, values, may_link_project=may_link_project, keep_project=False
    )
    db.add(appointment)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=APPOINTMENT_KIND,
        object_id=appointment.id,
        event="created",
        data=_event_values(appointment),
    )
    return appointment


def update_appointment(
    db: Session,
    group: Group,
    appointment: CommitteeAppointment,
    values: AppointmentValues,
    *,
    may_link_project: bool = False,
    keep_project: bool = False,
    reply_sent_given: bool = False,
) -> CommitteeAppointment:
    """Changes an appointment and records what changed.

    The origin stays as it was. A change of the status alone leaves the event ``status``, one of
    ``reply_sent`` alone the event ``reply_sent``, anything else ``updated``. A status change that
    only resets the derived ``reply_sent`` is still the event ``status``.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param appointment: The appointment, loaded with ``loading.appointment_in_group``.
    :param values: Entered values, all of them: ``values_from`` plus the change.
    :param may_link_project: Whether the writer may see projects.
    :param keep_project: Leave the project as it is (the writer does not see projects or did not
        send one).
    :param reply_sent_given: Whether the caller sent ``reply_sent`` itself; a change of the
        status then keeps it instead of resetting it.
    :return: The appointment, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    before = _event_values(appointment)
    status, sent = _status_and_answer(
        appointment.origin, appointment, values, reply_sent_given=reply_sent_given
    )
    _apply_appointment(
        db,
        group,
        appointment,
        values,
        may_link_project=may_link_project,
        keep_project=keep_project,
    )
    appointment.status = status
    appointment.reply_sent = sent
    db.flush()
    changes = changes_of(before, _event_values(appointment))
    if changes:
        only = next(iter(changes)) if len(changes) == 1 else "updated"
        event = only if only in ("status", "reply_sent") else "updated"
        if set(changes) == {"status", "reply_sent"} and not reply_sent_given:
            event = "status"
        record_event(
            db,
            group_id=group.id,
            kind=APPOINTMENT_KIND,
            object_id=appointment.id,
            event=event,
            data={"changes": changes},
        )
    return appointment


def set_appointment_status(
    db: Session,
    group: Group,
    appointment: CommitteeAppointment,
    status: AppointmentStatus,
) -> CommitteeAppointment:
    """Switches the status of an appointment, e.g. an invitation to ``accepted``.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param appointment: The appointment.
    :param status: The new status.
    :return: The appointment, flushed.
    :raises CommitteeError: when the status does not fit the origin.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_and_reread(db, appointment)
    return update_appointment(
        db,
        group,
        appointment,
        replace(values_from(appointment), status=status),
        keep_project=True,
    )


def set_reply_sent(
    db: Session, group: Group, appointment: CommitteeAppointment, sent: bool
) -> CommitteeAppointment:
    """Marks the answer to an invitation as sent or not.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param appointment: The appointment.
    :param sent: Whether the answer was sent.
    :return: The appointment, flushed.
    :raises CommitteeError: when the invitation is not accepted or declined.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_and_reread(db, appointment)
    return update_appointment(
        db,
        group,
        appointment,
        replace(values_from(appointment), reply_sent=sent),
        keep_project=True,
    )


def delete_appointment(db: Session, appointment: CommitteeAppointment) -> None:
    """Deletes an appointment; closed minutes keep it in their snapshot.

    :param db: Database session, the caller commits.
    :param appointment: The appointment.
    """
    record_event(
        db,
        group_id=appointment.group_id,
        kind=APPOINTMENT_KIND,
        object_id=appointment.id,
        event="deleted",
        data={"title": appointment.title, "starts_on": appointment.starts_on},
    )
    db.delete(appointment)
    db.flush()


def _event_values(appointment: CommitteeAppointment) -> dict:
    """Reads the fields the history keeps of an appointment.

    :param appointment: The appointment.
    :return: Values by field.
    """
    return values_of(appointment, APPOINTMENT_FIELDS)


# --- Lists, order and hints -----------------------------------------------------------------


def _ordering() -> list:
    """Builds the order of appointments: first day, time of day, title.

    :return: Columns to sort by; the id breaks ties.
    """
    return [
        CommitteeAppointment.starts_on,
        func.coalesce(CommitteeAppointment.starts_at, time(0, 0)),
        func.lower(CommitteeAppointment.title),
        CommitteeAppointment.id,
    ]


def last_day(appointment: CommitteeAppointment) -> date:
    """Gives the last day of an appointment.

    :param appointment: The appointment.
    :return: ``ends_on``, the first day for a date of one day.
    """
    return appointment.ends_on or appointment.starts_on


def list_appointments(
    db: Session,
    group: Group,
    *,
    status: AppointmentStatus | None = None,
    first: date | None = None,
    last: date | None = None,
) -> list[CommitteeAppointment]:
    """Lists the appointments of a group by first day.

    :param db: Database session.
    :param group: Group of the committee.
    :param status: Only this status.
    :param first: Only dates that reach this day or later (a date over several days counts by
        its last day).
    :param last: Only dates that start on this day or earlier.
    :return: The appointments, over several days or into the next year included, in order.
    """
    query = select(CommitteeAppointment).where(CommitteeAppointment.group_id == group.id)
    if status is not None:
        query = query.where(CommitteeAppointment.status == status)
    if first is not None:
        query = query.where(
            func.coalesce(CommitteeAppointment.ends_on, CommitteeAppointment.starts_on) >= first
        )
    if last is not None:
        query = query.where(CommitteeAppointment.starts_on <= last)
    return list(db.scalars(query.order_by(*_ordering())))


def _span(appointment: CommitteeAppointment) -> tuple[date, date]:
    """Gives the days of an appointment, cut to ``MAX_HINT_DAYS``.

    :param appointment: The appointment.
    :return: First and last day.
    """
    first = appointment.starts_on
    return first, min(last_day(appointment), first + timedelta(days=MAX_HINT_DAYS))


def _weekends(appointment: CommitteeAppointment) -> set[date]:
    """Names the weekends an appointment touches by their Saturday.

    :param appointment: The appointment.
    :return: The Saturdays of the weekends with a Saturday or Sunday inside the dates.
    """
    first, last = _span(appointment)
    found = set()
    day = first
    while day <= last:
        if day.weekday() >= 5:
            found.add(day - timedelta(days=day.weekday() - 5))
        day += timedelta(days=1)
    return found


def _times_cross(a: CommitteeAppointment, b: CommitteeAppointment) -> bool:
    """Tells whether the times of two dates on one day cross; an unknown time counts as all day.

    :param a: One appointment.
    :param b: The other.
    :return: ``True`` when they may take place at the same time.
    """
    if a.starts_at is None or b.starts_at is None:
        return True
    end_a = a.ends_at or time(23, 59)
    end_b = b.ends_at or time(23, 59)
    return a.starts_at < end_b and b.starts_at < end_a


def overlap_hints(appointments: list[CommitteeAppointment]) -> list[AppointmentHint]:
    """Finds dates that collide or lie on the same weekend.

    Dates that are declined or called off are left out. Two dates collide when their days cross
    and, if both lie on one day, their times cross as well (a missing time counts as all day);
    otherwise they are ``same_weekend`` when both touch one Saturday or Sunday.

    :param appointments: The appointments to compare, in any order.
    :return: One hint per pair, ordered by the first date of the pair and then the second.
    """
    active = sorted(
        (a for a in appointments if a.status in ACTIVE_STATUSES),
        key=lambda a: (a.starts_on, a.starts_at or time(0, 0), str(a.id)),
    )
    weekends = {a.id: _weekends(a) for a in active}
    hints: list[AppointmentHint] = []
    for index, first in enumerate(active):
        _, first_last = _span(first)
        for second in active[index + 1 :]:
            if second.starts_on > first_last + timedelta(days=6):
                break
            kind = None
            if second.starts_on <= first_last:
                one_day = first.ends_on is None and second.ends_on is None
                if not one_day or _times_cross(first, second):
                    kind = OVERLAP
            if kind is None and weekends[first.id] & weekends[second.id]:
                kind = SAME_WEEKEND
            if kind is not None:
                hints.append(AppointmentHint(kind, first, second))
    return hints


def hints_by_appointment(
    appointments: list[CommitteeAppointment],
) -> dict[uuid.UUID, list[AppointmentHint]]:
    """Orders the hints by the dates they concern.

    :param appointments: The appointments to compare.
    :return: Each date with a hint maps to the hints it appears in.
    """
    found: dict[uuid.UUID, list[AppointmentHint]] = {}
    for hint in overlap_hints(appointments):
        found.setdefault(hint.first.id, []).append(hint)
        found.setdefault(hint.second.id, []).append(hint)
    return found


# --- The building block ---------------------------------------------------------------------


def block_appointments(db: Session, meeting: CommitteeMeeting) -> list[CommitteeAppointment]:
    """Lists what the block "Termine und Einladungen" shows in a meeting.

    The dates ahead (accepted, last day on or after the day of the meeting; an accepted invitation
    counts as one) and every invitation still without a decision, however far away.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The appointments in order of their first day.
    """
    end = func.coalesce(CommitteeAppointment.ends_on, CommitteeAppointment.starts_on)
    return list(
        db.scalars(
            select(CommitteeAppointment)
            .where(
                CommitteeAppointment.group_id == meeting.group_id,
                or_(
                    (CommitteeAppointment.status == AppointmentStatus.ACCEPTED)
                    & (end >= meeting.day),
                    (CommitteeAppointment.origin == AppointmentOrigin.INVITATION)
                    & CommitteeAppointment.status.in_(UNDECIDED),
                ),
            )
            .order_by(*_ordering())
        )
    )
