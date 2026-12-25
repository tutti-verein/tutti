# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entries of the committee module in the personal calendar subscription (#604).

Four kinds: the member's own open tasks from meetings with a due day (chosen by default, like
the tasks of the organisation, and open to musicians outside the committee), the general meetings
(#1223, chosen by default as well), the meetings of the committee and the appointments that take
place. Tasks are all-day events on their due day; done and dropped ones are left out. Meetings and
appointments show from a month back, those of the committee for readers of the module only.
A cancelled meeting is left out, and so is one the member excused themselves from; of the
appointments only accepted ones show, an invitation nobody has decided on is no date yet. Minutes
taken over from before Tutti are history and never show.

General meetings are for every member of the group, whatever their roles. Whoever does not read the
module gets one from the day its invitation was published (``visible_to_member``, the same rule as
on the pages and in the API for members), with title, day, time and place and without a link.

The provider of the calendar reads every subscribed feed, so nothing confidential goes in: the
task of a confidential agenda item is left out even for the member responsible for it, who sees it
in Tutti only. An entry holds title, day or time, place and a link, never the agenda, notes, terms,
the host of an invitation, the link of an online meeting or names of other people. The core checks
the permissions per kind before it calls ``calendar_entries``.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.calendar_feed.kinds import CalendarEntry, CalendarKind
from tutti.clock import today
from tutti.i18n import _l
from tutti.models import (
    AppointmentStatus,
    AttendanceStatus,
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeMeeting,
    MeetingKind,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import OWN, READ
from tutti.modules.ausschuss.assembly_rules import visible_to_member
from tutti.modules.ausschuss.personal import MINE_PATH
from tutti.modules.ausschuss.tasks import tasks_of

TASKS = "ausschuss.tasks"
ASSEMBLIES = "ausschuss.assemblies"
MEETINGS = "ausschuss.meetings"
APPOINTMENTS = "ausschuss.appointments"

CALENDAR_KINDS = (
    CalendarKind(TASKS, _l("Meine Aufgaben aus Sitzungen mit Frist"), OWN, default=True),
    # For every member of the group (#1223), so it asks for no permission
    CalendarKind(ASSEMBLIES, _l("Mitgliederversammlungen"), None, default=True),
    CalendarKind(MEETINGS, _l("Sitzungen des Ausschusses"), READ),
    CalendarKind(APPOINTMENTS, _l("Zugesagte Termine des Ausschusses"), READ),
)
# Meetings and appointments that ended longer ago are left out
DAYS_BACK = timedelta(days=31)


def _span(
    first: date, last: date, starts_at: time | None, ends_at: time | None
) -> tuple[datetime | None, datetime | None]:
    """Turns days and times of day into start and end of a timed entry.

    :param first: First day.
    :param last: Last day, the first one for a single day.
    :param starts_at: Time of day of the start.
    :param ends_at: Time of day of the end.
    :return: Local start and end; the end is ``None`` when it is unknown or not after the start.
        Both are ``None`` for an all-day entry: without a start, or over several days without an
        end, where a timed entry would lose the later days.
    """
    if starts_at is None or (last != first and ends_at is None):
        return None, None
    starts = datetime.combine(first, starts_at)
    ends = datetime.combine(last, ends_at) if ends_at is not None else None
    return starts, ends if ends is not None and ends > starts else None


def _tasks(db: Session, ctx: GroupContext) -> list[CalendarEntry]:
    """Builds the all-day entries of the member's open tasks with a due day.

    :param db: Database session.
    :param ctx: Group context of the member.
    :return: The entries, without the tasks of confidential items; the UID holds the task id, so a
        moved task moves in the calendar.
    """
    return [
        CalendarEntry(
            uid=f"ausschuss-task-{task.id}",
            kind=TASKS,
            title=task.title,
            day=task.due_on,
            path=f"{MINE_PATH}#task-{task.id}",
            changed=task.updated_at,
        )
        for task in tasks_of(db, ctx.membership, with_confidential=False)
        if task.due_on is not None
    ]


def _meetings(db: Session, ctx: GroupContext, kinds: frozenset[str]) -> list[CalendarEntry]:
    """Builds the entries of the meetings that take place and the member did not cancel for.

    :param db: Database session.
    :param ctx: Group context of the member.
    :param kinds: Kinds the member gets; ``MEETINGS`` stands for the sittings of the committee,
        ``ASSEMBLIES`` for the general meetings.
    :return: The entries, timed when the start is known, else all-day. A general meeting whose
        invitation is not published yet is left out for whoever does not read the module, and
        theirs has neither link nor time of the last change.
    """
    can_read = ctx.can(READ)
    kind_of = {MeetingKind.COMMITTEE: MEETINGS, MeetingKind.GENERAL_ASSEMBLY: ASSEMBLIES}
    excused = exists().where(
        CommitteeAttendance.meeting_id == CommitteeMeeting.id,
        CommitteeAttendance.membership_id == ctx.membership.id,
        CommitteeAttendance.status == AttendanceStatus.EXCUSED,
    )
    meetings = db.scalars(
        select(CommitteeMeeting).where(
            CommitteeMeeting.group_id == ctx.group.id,
            CommitteeMeeting.kind.in_([kind for kind, key in kind_of.items() if key in kinds]),
            CommitteeMeeting.day >= today() - DAYS_BACK,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
            CommitteeMeeting.imported.is_(False),
            ~excused,
        )
    )
    entries = []
    for meeting in meetings:
        if meeting.kind == MeetingKind.GENERAL_ASSEMBLY and not visible_to_member(
            meeting, can_read
        ):
            continue
        starts, ends = _span(meeting.day, meeting.day, meeting.starts_at, meeting.ends_at)
        entries.append(
            CalendarEntry(
                uid=f"ausschuss-meeting-{meeting.id}",
                kind=kind_of[meeting.kind],
                title=meeting.title,
                day=meeting.day,
                path=f"/committee/meetings/{meeting.id}" if can_read else None,
                starts=starts,
                ends=ends,
                location=meeting.location,
                # When the committee last worked on it is not for the others either
                changed=meeting.updated_at if can_read else None,
            )
        )
    return entries


def _appointments(db: Session, ctx: GroupContext) -> list[CalendarEntry]:
    """Builds the entries of the group's own dates and accepted invitations.

    :param db: Database session.
    :param ctx: Group context of the member.
    :return: The entries, timed when the times are known, else all-day over all their days.
    """
    appointments = db.scalars(
        select(CommitteeAppointment).where(
            CommitteeAppointment.group_id == ctx.group.id,
            CommitteeAppointment.status == AppointmentStatus.ACCEPTED,
            func.coalesce(CommitteeAppointment.ends_on, CommitteeAppointment.starts_on)
            >= today() - DAYS_BACK,
        )
    )
    entries = []
    for appointment in appointments:
        # Dates have no page of their own; the list over all time holds past ones as well
        first = appointment.starts_on
        last = appointment.ends_on or first
        starts, ends = _span(first, last, appointment.starts_at, appointment.ends_at)
        entries.append(
            CalendarEntry(
                uid=f"ausschuss-appointment-{appointment.id}",
                kind=APPOINTMENTS,
                title=appointment.title,
                day=first,
                last_day=last if last != first else None,
                path=f"/committee/appointments?period=all#appointment-{appointment.id}",
                starts=starts,
                ends=ends,
                location=appointment.location,
                changed=appointment.updated_at,
            )
        )
    return entries


def calendar_entries(db: Session, ctx: GroupContext, kinds: frozenset[str]) -> list[CalendarEntry]:
    """Builds the member's entries of one group for the calendar subscription.

    :param db: Database session.
    :param ctx: Group context of the member, permissions read at this fetch.
    :param kinds: Kinds the member chose and may see here (checked by the core).
    :return: The entries; none without membership.
    """
    if not ctx.is_member:
        return []
    entries: list[CalendarEntry] = []
    if TASKS in kinds:
        entries += _tasks(db, ctx)
    if kinds & {MEETINGS, ASSEMBLIES}:
        entries += _meetings(db, ctx, kinds)
    if APPOINTMENTS in kinds:
        entries += _appointments(db, ctx)
    return entries
