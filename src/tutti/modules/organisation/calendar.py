# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entries of the organisation module in the personal calendar subscription (#604).

Three kinds, decision of 08.12.2026: the member's own open tasks with a due day (``Meine
Aufgaben``, chosen by default), their own shifts and duties of the shift plan, and the event days
of the projects. Tasks are all-day events on their due day, also when they have a time, so a
calendar shows them like a deadline; done and dropped tasks and tasks of finished projects are
left out. Shifts carry their time, duties of a whole day are all-day, both from a month back.
Event days are those of projects that are planned, running or done, not drafts or cancelled ones,
also from a month back.

Nothing confidential goes in: title, project, place and a link, never descriptions, notes, names
of other people, phone numbers or contacts (``organisation.helfer``). The core checks the
permissions per kind before it calls ``calendar_entries``; the functions here only look at the
member's own data.
"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.calendar_feed.kinds import CalendarEntry, CalendarKind
from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import PlanningProject, PlanningTask, ProjectStatus
from tutti.modules.organisation.access import OWN, READ
from tutti.modules.organisation.mine import MINE_PATH
from tutti.modules.organisation.shifts import my_duties
from tutti.modules.organisation.tasks import open_tasks

TASKS = "organisation.tasks"
SHIFTS = "organisation.shifts"
EVENTS = "organisation.events"

CALENDAR_KINDS = (
    CalendarKind(TASKS, _l("Meine Aufgaben mit Frist"), OWN, default=True),
    CalendarKind(SHIFTS, _l("Meine Schichten und Dienste"), OWN),
    CalendarKind(EVENTS, _l("Veranstaltungstage der Projekte"), READ),
)
# Event days, shifts and duties that ended longer ago are left out
EVENTS_BACK = timedelta(days=31)
# Projects whose event days show: decided ones, not drafts or cancelled ones
EVENT_STATUSES = (ProjectStatus.PLANNING, ProjectStatus.RUNNING, ProjectStatus.DONE)


def _with_project(title: str, project: PlanningProject) -> str:
    """Adds the project to a title, so the calendar tells where a task or shift belongs.

    :param title: Title of the task or duty.
    :param project: Its project.
    :return: E.g. "Plakate aufhängen · Sommerfest".
    """
    return f"{title} · {project.name}" if title else project.name


def _tasks(db: Session, ctx: GroupContext) -> list[CalendarEntry]:
    """Builds the all-day entries of the member's open tasks with a due day.

    :param db: Database session.
    :param ctx: Group context of the member.
    :return: The entries; the UID holds the task id, so a moved task moves in the calendar.
    """
    rows = open_tasks(
        db,
        ctx.group,
        [
            PlanningTask.assignee_membership_id == ctx.membership.id,
            PlanningTask.due_on.is_not(None),
        ],
    )
    return [
        CalendarEntry(
            uid=f"organisation-task-{row.task.id}",
            kind=TASKS,
            title=_with_project(row.task.title, row.project),
            day=row.task.due_on,  # type: ignore[arg-type]
            path=f"{MINE_PATH}#aufgaben",
            location=row.project.location,
            changed=row.task.updated_at,
        )
        for row in rows
    ]


def _shifts(db: Session, ctx: GroupContext) -> list[CalendarEntry]:
    """Builds the entries of the member's shifts (with time) and duties of a day (all-day).

    :param db: Database session.
    :param ctx: Group context of the member.
    :return: The entries, as far back as the days of events, so a shift stays in the calendar.
    """
    entries = []
    for item in my_duties(db, ctx, EVENTS_BACK):
        duty = item.duty
        title = _with_project(duty.title, item.project)
        if duty.assignment is not None and duty.assignment.tentative:
            title = f"{title} ({_('vorläufig')})"
        key = (
            f"organisation-shift-{duty.assignment.id}"
            if duty.assignment is not None
            else f"organisation-duty-{duty.role.id}"  # type: ignore[union-attr]
        )
        entries.append(
            CalendarEntry(
                uid=key,
                kind=SHIFTS,
                title=title,
                day=duty.day.day,
                path=f"{MINE_PATH}#schichten",
                starts=duty.starts,
                ends=duty.ends,
                location=item.project.location,
            )
        )
    return entries


def _events(db: Session, ctx: GroupContext) -> list[CalendarEntry]:
    """Builds the all-day entries of the event days of the group's projects.

    :param db: Database session.
    :param ctx: Group context of the member.
    :return: The entries, one per project over all its event days.
    """
    since = today() - EVENTS_BACK
    projects = db.scalars(
        select(PlanningProject).where(
            PlanningProject.group_id == ctx.group.id,
            PlanningProject.status.in_(EVENT_STATUSES),
            PlanningProject.event_starts_on.is_not(None),
        )
    ).all()
    entries = []
    for project in projects:
        first = project.event_starts_on
        last = project.event_ends_on or first
        if last < since:  # type: ignore[operator]
            continue
        entries.append(
            CalendarEntry(
                uid=f"organisation-project-{project.id}",
                kind=EVENTS,
                title=project.name,
                day=first,  # type: ignore[arg-type]
                last_day=last if last != first else None,
                path=f"/organisation/projects/{project.id}",
                location=project.location,
                changed=project.updated_at,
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
    if SHIFTS in kinds:
        entries += _shifts(db, ctx)
    if EVENTS in kinds:
        entries += _events(db, ctx)
    return entries
