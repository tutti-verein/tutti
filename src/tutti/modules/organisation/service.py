# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules of the module Organisation (#442): the only place that writes projects, work packages,
tasks, milestones and dependencies; checklists (#447) have their own rules in ``checklists.py``.

Web pages and the API call these functions, so both check the same rules and write the same
history. Every object is loaded restricted to the group of the request (``*_in_group``); an id of
another group raises ``LookupError``, which routes turn into 404. Input that breaks a rule raises
``PlanningError`` with a German message and the field it belongs to.

Responsible people are a membership of the group or a free-text name (``Person``). Times of day
are optional and always on a quarter of an hour; they need a day. Deleting a project deletes the
history of the project and of its tasks as well, so free-text names of helpers do not outlive
the plan.
"""

import uuid
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from itertools import repeat
from typing import Any

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from tutti.access import refuse_assistant_call
from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.date_limits import check_days, day_problem
from tutti.filestore import FileStore
from tutti.history.service import record_event
from tutti.i18n import _, _l, format_day
from tutti.input_limits import check_count
from tutti.models import (
    CashRegisterStatus,
    Group,
    Membership,
    ObjectEvent,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningDependency,
    PlanningDrinkDelivery,
    PlanningMilestone,
    PlanningPackage,
    PlanningProject,
    PlanningRequest,
    PlanningTask,
    ProjectKind,
    ProjectStatus,
    TaskPriority,
    TaskStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.organisation.documents import forget_project_documents

# Kinds of objects in the history
PROJECT_KIND = "organisation.project"
TASK_KIND = "organisation.task"
# Longest name or title, as in the columns
MAX_NAME = 200
# Longest description
MAX_DESCRIPTION = 20_000
# Most tasks and milestones one entry waits for
MAX_WAITS = 100
# Times of day are on a quarter of an hour (decision of 05.12.2026)
QUARTER_HOUR = 15

PROJECT_KIND_LABELS = {ProjectKind.EVENT: _l("Veranstaltung"), ProjectKind.PROJECT: _l("Projekt")}
PROJECT_STATUS_LABELS = {
    ProjectStatus.DRAFT: _l("Entwurf"),
    ProjectStatus.PLANNING: _l("In Planung"),
    ProjectStatus.RUNNING: _l("Läuft"),
    ProjectStatus.DONE: _l("Abgeschlossen"),
    ProjectStatus.CANCELLED: _l("Abgesagt"),
}
# Statuses of a project that is over; only they carry the day it closed (#443)
CLOSED_STATUSES = (ProjectStatus.DONE, ProjectStatus.CANCELLED)
OPEN_STATUSES = tuple(status for status in ProjectStatus if status not in CLOSED_STATUSES)
# Choices of the status filter of the list: empty shows what is not over yet
STATUS_FILTERS = {
    "": _l("Laufend und geplant"),
    "closed": _l("Abgeschlossen und abgesagt"),
    "all": _l("Alle"),
    **{status.value: label for status, label in PROJECT_STATUS_LABELS.items()},
}
TASK_STATUS_LABELS = {
    TaskStatus.OPEN: _l("Offen"),
    TaskStatus.IN_PROGRESS: _l("In Arbeit"),
    TaskStatus.DONE: _l("Erledigt"),
    TaskStatus.DROPPED: _l("Entfällt"),
}
TASK_PRIORITY_LABELS = {
    TaskPriority.LOW: _l("Niedrig"),
    TaskPriority.NORMAL: _l("Normal"),
    TaskPriority.HIGH: _l("Hoch"),
}

# Columns of a project and of a task that appear in the history, with their German names
PROJECT_FIELDS: dict[str, str] = {
    "name": _l("Name"),
    "kind": _l("Art"),
    "description": _l("Beschreibung"),
    "location": _l("Ort"),
    "starts_on": _l("Beginn der Planung"),
    "ends_on": _l("Ende der Planung"),
    "event_starts_on": _l("Veranstaltung ab"),
    "event_ends_on": _l("Veranstaltung bis"),
    "status": _l("Status"),
    "closed_on": _l("Abgeschlossen oder abgesagt am"),
    "lead_name": _l("Projektleitung"),
}
TASK_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "description": _l("Beschreibung"),
    "package": _l("Arbeitspaket"),
    "assignee_name": _l("Zuständig"),
    "starts_on": _l("Beginn"),
    "start_time": _l("Beginn (Uhrzeit)"),
    "due_on": _l("Fällig am"),
    "due_time": _l("Fällig (Uhrzeit)"),
    "status": _l("Status"),
    "priority": _l("Priorität"),
}
# Events besides the core events, with their German names
PROJECT_EVENTS = {
    "status": _l("Status geändert"),
    # Every day of the project moved at once (#448), ``days`` holds by how many
    "shifted": _l("Termine verschoben"),
    # A checklist item ticked off or cleared (#451), ``checklist`` and ``item`` name it
    "checked": _l("Checklistenpunkt abgehakt"),
    "unchecked": _l("Haken entfernt"),
    "reset": _l("Checkliste zurückgesetzt"),
}
TASK_EVENTS = {
    "status": _l("Status geändert"),
    "assigned": _l("Zuständigkeit geändert"),
    "rescheduled": _l("Termin geändert"),
    # A note of the responsible person or the organisers (#444), the text is in ``note``
    "note": _l("Notiz"),
}
# Longest note on a task (#444)
MAX_NOTE = 2000
# Statuses of a task that still needs doing (#444)
ACTIVE_TASK_STATUSES = (TaskStatus.OPEN, TaskStatus.IN_PROGRESS)
# Choices of the status filter of the tasks of a project (#444): empty shows every task
TASK_STATUS_FILTERS = {
    "": _l("Alle"),
    "open": _l("Offen und in Arbeit"),
    "done": _l("Erledigt"),
    "dropped": _l("Entfällt"),
}
# Statuses a member may set on a task assigned to them with ``organisation.eigene`` alone (#444);
# whether a task is no longer needed stays with the organisers
OWN_TASK_STATUSES = (TaskStatus.OPEN, TaskStatus.IN_PROGRESS, TaskStatus.DONE)
# Value of the person filter for tasks nobody is responsible for (#444)
NOBODY = "none"


class PlanningError(ValueError):
    """Input the planning cannot take, with a German message for the person who entered it.

    :param message: German message.
    :param field: Name of the form field the message belongs to, ``None`` for the whole entry.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Person:
    """A responsible person as entered: a membership of the group or a free-text name.

    :param membership_id: Membership of the group; its member's name wins over ``name``.
    :param name: Free-text name for someone without an account.
    """

    membership_id: uuid.UUID | None = None
    name: str | None = None


class DependencyKind(StrEnum):
    """What a dependency points at: a task or a milestone (#445)."""

    TASK = "task"
    MILESTONE = "milestone"


@dataclass(frozen=True)
class DependencyRef:
    """One entry of "wartet auf" as entered: a task or a milestone of the same project.

    :param kind: Task or milestone.
    :param id: Id of the task or milestone.
    """

    kind: DependencyKind
    id: uuid.UUID


@dataclass(frozen=True)
class ProjectValues:
    """Values of a project as entered, before they are checked.

    :param name: Name of the project, required.
    :param kind: Event or project.
    :param description: Free description.
    :param location: Where it takes place.
    :param starts_on: First day of the planning.
    :param ends_on: Last day of the planning.
    :param event_starts_on: First day of the event.
    :param event_ends_on: Last day of the event, empty for a one-day event.
    :param status: Where the project stands.
    :param lead: Project lead.
    :param closed_on: Day it was finished or cancelled; only for those statuses, empty keeps the
        day set before or takes today.
    """

    name: str
    kind: ProjectKind = ProjectKind.EVENT
    description: str | None = None
    location: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    event_starts_on: date | None = None
    event_ends_on: date | None = None
    status: ProjectStatus = ProjectStatus.DRAFT
    lead: Person = Person()
    closed_on: date | None = None


@dataclass(frozen=True)
class PackageValues:
    """Values of a work package as entered.

    :param name: Name, required.
    :param description: Free description.
    :param assignee: Responsible person.
    :param starts_on: First day set by hand; empty takes the earliest day of its tasks.
    :param ends_on: Last day set by hand; empty takes the latest day of its tasks.
    """

    name: str
    description: str | None = None
    assignee: Person = Person()
    starts_on: date | None = None
    ends_on: date | None = None


@dataclass(frozen=True)
class TaskValues:
    """Values of a task as entered.

    :param title: Title, required.
    :param description: Free description, also for helpers and sub-steps.
    :param package_id: Work package of the same project, or none.
    :param assignee: The one responsible person.
    :param starts_on: First day.
    :param start_time: Time of day on the first day, on a quarter of an hour.
    :param due_on: Day the task is due.
    :param due_time: Time of day on the due day, on a quarter of an hour.
    :param priority: How urgent it is.
    :param depends_on: What it waits for (#445); ``None`` leaves the stored entries alone.
    """

    title: str
    description: str | None = None
    package_id: uuid.UUID | None = None
    assignee: Person = Person()
    starts_on: date | None = None
    start_time: time | None = None
    due_on: date | None = None
    due_time: time | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    depends_on: tuple[DependencyRef, ...] | None = None


@dataclass(frozen=True)
class MilestoneValues:
    """Values of a milestone as entered.

    :param name: Name, required.
    :param due_on: Day of the milestone, required.
    :param due_time: Time of day, on a quarter of an hour.
    :param package_id: Work package of the same project, or none.
    :param depends_on: What it waits for (#445); ``None`` leaves the stored entries alone.
    """

    name: str
    due_on: date
    due_time: time | None = None
    package_id: uuid.UUID | None = None
    depends_on: tuple[DependencyRef, ...] | None = None


def _text(value: str | None, field: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = (value or "").strip()
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field,
        )
    return trimmed or None


def _required(value: str | None, field: str, label: str) -> str:
    """Trims a text that must not be empty.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :return: The trimmed text.
    :raises PlanningError: when it is empty or too long.
    """
    trimmed = _text(value, field, label)
    if trimmed is None:
        raise PlanningError(_("{label} fehlt.").format(label=label), field)
    return trimmed


def check_time(value: time | None, field: str) -> time | None:
    """Checks that a time of day lies on a quarter of an hour.

    :param value: Entered time.
    :param field: Form field for the message.
    :return: The time without seconds and time zone, ``None`` when empty.
    :raises PlanningError: when it is not on 00, 15, 30 or 45 minutes.
    """
    if value is None:
        return None
    if value.minute % QUARTER_HOUR or value.second or value.microsecond:
        raise PlanningError(
            _("Uhrzeiten gehen in Schritten von 15 Minuten (z. B. 14:00, 14:15, 14:30)."), field
        )
    return value.replace(tzinfo=None)


def _check_period(first: date | None, last: date | None, field: str, label: str) -> None:
    """Checks that a period does not end before it starts.

    :param first: First day.
    :param last: Last day.
    :param field: Form field of the last day.
    :param label: German name of the last day.
    :raises PlanningError: when the last day lies before the first.
    """
    if first is not None and last is not None and last < first:
        raise PlanningError(_("{label} liegt vor dem Beginn.").format(label=label), field)


def resolve_person(
    db: Session, group: Group, person: Person, field: str
) -> tuple[uuid.UUID | None, str | None]:
    """Turns an entered person into membership and name as stored.

    :param db: Database session.
    :param group: Group of the plan.
    :param person: The entered person.
    :param field: Form field for the message.
    :return: Membership id (or ``None``) and the name to store (``None`` for nobody).
    :raises PlanningError: when the membership is not one of the group or the name is too long.
    """
    if person.membership_id is not None:
        membership = db.get(Membership, person.membership_id)
        if membership is None or membership.group_id != group.id:
            raise PlanningError(_("Dieses Mitglied gehört nicht zur Gruppe."), field)
        return membership.id, membership.user.display_name
    return None, _text(person.name, field, _("Der Name"))


def members_with_user(
    db: Session, group: Group, membership_ids: Iterable[uuid.UUID | None]
) -> list[Membership]:
    """Loads members together with their users in one query.

    As long as the caller holds the result, ``resolve_person`` finds them in the session instead
    of reading each member and user again.

    :param db: Database session.
    :param group: Group of the plan.
    :param membership_ids: Memberships, ``None`` is left out.
    :return: The members; those the group does not have are missing.
    """
    wanted = {each for each in membership_ids if each is not None}
    return list(
        db.scalars(
            select(Membership)
            .where(Membership.group_id == group.id, Membership.id.in_(wanted))
            .options(joinedload(Membership.user))
        )
    )


def with_roles[Values](
    entries: Sequence[Values], roles: Sequence[str | None] | None
) -> Iterator[tuple[Values, str | None]]:
    """Pairs entries with their functions.

    :param entries: Entered values.
    :param roles: One function per entry, or ``None`` when no entry has one.
    :return: Each entry with its function.
    :raises ValueError: when the lists are not of one length.
    """
    return zip(entries, roles if roles is not None else repeat(None, len(entries)), strict=True)


def _snapshot(target: Any, fields: Iterable[str]) -> dict[str, Any]:
    """Reads the values of some columns for the comparison before and after a change.

    :param target: Project or task.
    :param fields: Column names.
    :return: Values by name.
    """
    return {name: getattr(target, name) for name in fields}


def _changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Lists the fields that changed, with old and new value.

    :param before: Values before the change.
    :param after: Values after the change.
    :return: ``{field: [old, new]}`` for every changed field.
    """
    return {name: [before[name], after[name]] for name in after if before.get(name) != after[name]}


# --- Projects -------------------------------------------------------------------------------


def member_choices(db: Session, group: Group) -> list[tuple[uuid.UUID, str]]:
    """Lists the members of a group to choose a responsible person from.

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


def project_in_group(db: Session, group: Group, project_id: uuid.UUID) -> PlanningProject:
    """Loads a project of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param project_id: Id of the project.
    :return: The project.
    :raises LookupError: when it does not exist in this group.
    """
    project = db.get(PlanningProject, project_id)
    if project is None or project.group_id != group.id:
        raise LookupError(project_id)
    return project


def projects(
    db: Session, group: Group, statuses: Iterable[ProjectStatus] | None = None
) -> list[PlanningProject]:
    """Lists the projects of a group, the next event first.

    :param db: Database session.
    :param group: The group.
    :param statuses: Only these statuses, ``None`` for all.
    :return: Projects ordered by event day (or planning start), then name; undated last.
    """
    query = select(PlanningProject).where(PlanningProject.group_id == group.id)
    if statuses is not None:
        query = query.where(PlanningProject.status.in_(list(statuses)))
    rows = db.scalars(query).all()
    return sorted(
        rows,
        key=lambda project: (
            (project.event_starts_on or project.starts_on) is None,
            project.event_starts_on or project.starts_on or date.min,
            project.name.lower(),
        ),
    )


@dataclass(frozen=True)
class Progress:
    """How far the tasks of a project are; dropped tasks do not count.

    :param done: Finished tasks.
    :param total: Tasks that count.
    """

    done: int = 0
    total: int = 0

    @property
    def open(self) -> int:
        """Tasks still to do.

        :return: Tasks that count minus finished ones.
        """
        return self.total - self.done

    @property
    def percent(self) -> int:
        """Share of finished tasks.

        :return: Whole percent, 0 without tasks.
        """
        return round(100 * self.done / self.total) if self.total else 0


@dataclass(frozen=True)
class ProjectRow:
    """A project as the list shows it.

    :param project: The project.
    :param progress: Finished and counted tasks.
    :param next_milestone: The earliest milestone not reached yet, if any.
    """

    project: PlanningProject
    progress: Progress
    next_milestone: PlanningMilestone | None


def statuses_for(show: str) -> list[ProjectStatus] | None:
    """Turns the status filter of the list into statuses.

    :param show: A key of ``STATUS_FILTERS``; anything else shows what is not over yet.
    :return: The statuses, ``None`` for all.
    """
    if show == "all":
        return None
    if show == "closed":
        return list(CLOSED_STATUSES)
    if show in {status.value for status in ProjectStatus}:
        return [ProjectStatus(show)]
    return list(OPEN_STATUSES)


def progress_of(db: Session, project_ids: list[uuid.UUID]) -> dict[uuid.UUID, Progress]:
    """Counts finished and counted tasks of several projects in one query.

    :param db: Database session.
    :param project_ids: The projects.
    :return: Progress by project; projects without tasks are missing.
    """
    if not project_ids:
        return {}
    rows = db.execute(
        select(
            PlanningTask.project_id,
            func.count().filter(PlanningTask.status == TaskStatus.DONE),
            func.count(),
        )
        .where(PlanningTask.project_id.in_(project_ids), PlanningTask.status != TaskStatus.DROPPED)
        .group_by(PlanningTask.project_id)
    ).all()
    return {project_id: Progress(done, total) for project_id, done, total in rows}


def next_milestones(
    db: Session, project_ids: list[uuid.UUID]
) -> dict[uuid.UUID, PlanningMilestone]:
    """Finds the earliest milestone not reached yet of several projects.

    :param db: Database session.
    :param project_ids: The projects.
    :return: Milestone by project; projects without an open milestone are missing.
    """
    if not project_ids:
        return {}
    rows = db.scalars(
        select(PlanningMilestone)
        .where(
            PlanningMilestone.project_id.in_(project_ids),
            PlanningMilestone.reached_on.is_(None),
        )
        .distinct(PlanningMilestone.project_id)
        .order_by(
            PlanningMilestone.project_id,
            PlanningMilestone.due_on,
            PlanningMilestone.due_time.nulls_first(),
            PlanningMilestone.name,
        )
    ).all()
    return {milestone.project_id: milestone for milestone in rows}


def project_rows(
    db: Session,
    group: Group,
    *,
    text: str = "",
    kind: ProjectKind | None = None,
    show: str = "",
) -> list[ProjectRow]:
    """Lists the projects of a group for the list: searched, filtered, with progress (#443).

    Projects that are not over come first, by their next day; finished and cancelled ones follow,
    the latest first.

    :param db: Database session.
    :param group: The group.
    :param text: Search in name, location and description, ignoring case and accents.
    :param kind: Only events or only projects, ``None`` for both.
    :param show: Status filter, a key of ``STATUS_FILTERS``.
    :return: The rows.
    """
    query = select(PlanningProject).where(PlanningProject.group_id == group.id)
    statuses = statuses_for(show)
    if statuses is not None:
        query = query.where(PlanningProject.status.in_(statuses))
    if kind is not None:
        query = query.where(PlanningProject.kind == kind)
    needle = text.strip()
    if needle:
        pattern = func.f_unaccent(func.lower(needle))
        query = query.where(
            or_(
                *(
                    func.strpos(func.f_unaccent(func.lower(func.coalesce(column, ""))), pattern) > 0
                    for column in (
                        PlanningProject.name,
                        PlanningProject.location,
                        PlanningProject.description,
                    )
                )
            )
        )
    found = db.scalars(query).all()
    current = sorted(
        (project for project in found if project.status not in CLOSED_STATUSES),
        key=lambda project: (
            (project.event_starts_on or project.starts_on) is None,
            project.event_starts_on or project.starts_on or date.min,
            project.name.lower(),
            project.id,
        ),
    )
    closed = sorted(
        (project for project in found if project.status in CLOSED_STATUSES),
        key=lambda project: (project.closed_on or date.min, project.name.lower(), project.id),
        reverse=True,
    )
    ordered = current + closed
    ids = [project.id for project in ordered]
    progress = progress_of(db, ids)
    upcoming = next_milestones(db, ids)
    return [
        ProjectRow(project, progress.get(project.id, Progress()), upcoming.get(project.id))
        for project in ordered
    ]


def _apply_project(
    db: Session, group: Group, project: PlanningProject, values: ProjectValues
) -> None:
    """Checks the values of a project and writes them into it.

    :param db: Database session.
    :param group: Group of the project.
    :param project: The project to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    check_days(
        PlanningError,
        project,
        starts_on=values.starts_on,
        ends_on=values.ends_on,
        event_starts_on=values.event_starts_on,
        event_ends_on=values.event_ends_on,
    )
    _check_period(values.starts_on, values.ends_on, "ends_on", _("Das Ende der Planung"))
    _check_period(
        values.event_starts_on,
        values.event_ends_on,
        "event_ends_on",
        _("Das Ende der Veranstaltung"),
    )
    if values.kind == ProjectKind.PROJECT and values.event_starts_on is not None:
        raise PlanningError(
            _("Ein Projekt ohne Veranstaltung hat keinen Veranstaltungstag."), "event_starts_on"
        )
    if values.event_ends_on is not None and values.event_starts_on is None:
        raise PlanningError(
            _("Das Ende der Veranstaltung braucht einen Beginn."), "event_starts_on"
        )
    project.name = _required(values.name, "name", _("Der Name"))
    project.kind = values.kind
    project.description = _text(
        values.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION
    )
    project.location = _text(values.location, "location", _("Der Ort"))
    project.starts_on = values.starts_on
    project.ends_on = values.ends_on
    project.event_starts_on = values.event_starts_on
    project.event_ends_on = values.event_ends_on
    _set_status(project, values.status, values.closed_on)
    project.lead_membership_id, project.lead_name = resolve_person(db, group, values.lead, "lead")


def _set_status(project: PlanningProject, status: ProjectStatus, closed_on: date | None) -> None:
    """Writes the status and the day the project closed, which only finished and cancelled have.

    :param project: The project.
    :param status: The new status.
    :param closed_on: Day it closed; empty keeps the day set before or takes today.
    :raises PlanningError: for a day with a status that is not over, or a day in the future.
    """
    if status not in CLOSED_STATUSES:
        if closed_on is not None:
            raise PlanningError(
                _("Ein Datum gibt es nur beim Abschließen oder Absagen."), "closed_on"
            )
        project.status = status
        project.closed_on = None
        return
    if closed_on is not None and closed_on > today():
        raise PlanningError(_("Das Datum darf nicht in der Zukunft liegen."), "closed_on")
    check_days(PlanningError, project, closed_on=closed_on)
    project.status = status
    project.closed_on = closed_on or project.closed_on or today()


def create_project(db: Session, group: Group, values: ProjectValues) -> PlanningProject:
    """Creates a project and records it in the history.

    :param db: Database session, the caller commits.
    :param group: Group of the project.
    :param values: Entered values.
    :return: The new project, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    project = PlanningProject(id=uuid.uuid4(), group_id=group.id)
    _apply_project(db, group, project, values)
    db.add(project)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=PROJECT_KIND,
        object_id=project.id,
        event="created",
        data=_snapshot(project, PROJECT_FIELDS),
    )
    return project


def update_project(
    db: Session, group: Group, project: PlanningProject, values: ProjectValues
) -> PlanningProject:
    """Changes a project and records what changed.

    A changed status alone is the event ``status``, other changes the event ``updated``.

    :param db: Database session, the caller commits.
    :param group: Group of the request; the project was loaded with ``project_in_group``.
    :param project: The project.
    :param values: Entered values.
    :return: The project, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    before = _snapshot(project, PROJECT_FIELDS)
    _apply_project(db, group, project, values)
    db.flush()
    changes = _changes(before, _snapshot(project, PROJECT_FIELDS))
    status = changes.pop("status", None)
    if status is not None:
        data = {"status": status}
        if "closed_on" in changes:
            data["closed_on"] = changes.pop("closed_on")
        record_event(
            db,
            group_id=group.id,
            kind=PROJECT_KIND,
            object_id=project.id,
            event="status",
            data=data,
        )
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=PROJECT_KIND,
            object_id=project.id,
            event="updated",
            data=changes,
        )
    return project


def set_project_status(
    db: Session, project: PlanningProject, status: ProjectStatus, closed_on: date | None = None
) -> PlanningProject:
    """Moves a project to another status, finishing or cancelling it on a day (#443).

    :param db: Database session, the caller commits.
    :param project: The project, loaded with ``project_in_group``.
    :param status: The new status.
    :param closed_on: Day it was finished or cancelled; empty keeps the day set before or takes
        today. Only for those statuses.
    :return: The project, flushed.
    :raises PlanningError: for a day with a status that is not over, or a day in the future.
    """
    old_status, old_day = project.status, project.closed_on
    _set_status(project, status, closed_on)
    if (old_status, old_day) != (project.status, project.closed_on):
        db.flush()
        data: dict[str, Any] = {"status": [old_status, project.status]}
        if old_day != project.closed_on:
            data["closed_on"] = [old_day, project.closed_on]
        record_event(
            db,
            group_id=project.group_id,
            kind=PROJECT_KIND,
            object_id=project.id,
            event="status",
            data=data,
        )
    return project


def delete_project(
    db: Session,
    project: PlanningProject,
    store: FileStore,
    *,
    with_cash: bool = False,
    assistant: bool = False,
) -> None:
    """Deletes a project with everything in it and its history, with that of tasks and requests.

    The history goes as well: it names free-text helpers, who should not outlive the plan. One event
    stays, so the change log of the group tells who deleted which project (#1458).
    Documents (#449) are removed through the session first, so the storage quota gets their
    bytes back; their files go after the commit. Notes, checklists and contact links go with the
    database cascade, the contacts themselves stay in the group.

    :param db: Database session, the caller commits.
    :param project: The project, loaded with ``project_in_group``.
    :param store: The file store holding the documents (``file_store(settings)``).
    :param with_cash: Whether who asks may delete cash registers and deliveries of drinks
        (``organisation.kasse``, #698, #1005).
    :param assistant: Whether an AI assistant asks (``ctx.assistant``).
    :raises PermissionError: When the project has some and they may not.
    :raises HTTPException: 403 for an assistant when a register is closed: what two people
        confirmed would be gone, which is more than opening it again (#1078, #1124).
    """
    # Here, because ``cash.py`` uses the checks of this file
    from tutti.modules.organisation.cash import CASH_KIND, forget_project_registers
    from tutti.modules.organisation.drink_figures import DRINKS_KIND
    from tutti.modules.organisation.helpers import REQUEST_KIND
    from tutti.modules.organisation.recorded import FEEDBACK_KIND, PART_KIND

    # The group before the project, the order of every upload and of the cash registers (#698)
    db.execute(select(Group.id).where(Group.id == project.group_id).with_for_update(key_share=True))
    # Asked after the lock, under which registers are added
    if not with_cash and db.scalar(
        select(
            or_(
                exists().where(PlanningCashRegister.project_id == project.id),
                # Articles alone may have come with a copy or template, unseen by who made it
                exists().where(PlanningDrinkDelivery.project_id == project.id),
            )
        )
    ):
        raise PermissionError(
            _(
                "Zu diesem Projekt gehören Kassen oder Getränkelieferungen. Löschen darf es nur, "
                "wer auch Kassen von Veranstaltungen einrichten darf."
            )
        )
    # Likewise after the lock, so a register closed at the same moment counts
    if assistant and db.scalar(
        select(
            exists().where(
                PlanningCashRegister.project_id == project.id,
                PlanningCashRegister.status == CashRegisterStatus.CLOSED,
            )
        )
    ):
        refuse_assistant_call(
            assistant, _("Das Löschen eines Projekts mit einer abgeschlossenen Kasse")
        )
    # Before the registers, whose deletion would take their files along unseen by the quota
    forget_project_documents(db, store, [project.id])
    register_ids = forget_project_registers(db, project.id)
    # Registers deleted before still have history as well
    register_ids += db.scalars(
        select(ObjectEvent.object_id).where(
            ObjectEvent.group_id == project.group_id,
            ObjectEvent.kind == CASH_KIND,
            ObjectEvent.event == "deleted",
            ObjectEvent.data["project"].astext == str(project.id),
        )
    )
    task_ids = list(
        db.scalars(select(PlanningTask.id).where(PlanningTask.project_id == project.id))
    )
    # Tasks deleted before still have history; their "deleted" event names the project
    task_ids += db.scalars(
        select(ObjectEvent.object_id).where(
            ObjectEvent.group_id == project.group_id,
            ObjectEvent.kind == TASK_KIND,
            ObjectEvent.event == "deleted",
            ObjectEvent.data["project"].astext == str(project.id),
        )
    )
    # Likewise the answers of helpers, also of requests taken off the list before (#1056)
    request_ids = list(
        db.scalars(select(PlanningRequest.id).where(PlanningRequest.project_id == project.id))
    )
    request_ids += db.scalars(
        select(ObjectEvent.object_id).where(
            ObjectEvent.group_id == project.group_id,
            ObjectEvent.kind == REQUEST_KIND,
            ObjectEvent.event == "deleted",
            ObjectEvent.data["project"].astext == str(project.id),
        )
    )
    # The parts of the plan name the project in every event
    db.flush()
    db.execute(
        delete(ObjectEvent).where(
            ObjectEvent.group_id == project.group_id,
            (
                ObjectEvent.kind.in_((PART_KIND, FEEDBACK_KIND))
                & (ObjectEvent.data["project"].astext == str(project.id))
            )
            | (
                ObjectEvent.kind.in_((PROJECT_KIND, DRINKS_KIND))
                & (ObjectEvent.object_id == project.id)
            )
            | ((ObjectEvent.kind == TASK_KIND) & ObjectEvent.object_id.in_(task_ids))
            | ((ObjectEvent.kind == CASH_KIND) & ObjectEvent.object_id.in_(register_ids))
            | ((ObjectEvent.kind == REQUEST_KIND) & ObjectEvent.object_id.in_(request_ids)),
        )
    )
    record_event(
        db,
        group_id=project.group_id,
        kind=PROJECT_KIND,
        object_id=project.id,
        event="deleted",
        data={"name": project.name},
    )
    db.delete(project)
    db.flush()


# --- Work packages --------------------------------------------------------------------------


def package_in_group(db: Session, group: Group, package_id: uuid.UUID) -> PlanningPackage:
    """Loads a work package of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param package_id: Id of the package.
    :return: The package.
    :raises LookupError: when it does not exist in this group.
    """
    package = db.get(PlanningPackage, package_id)
    if package is None or package.group_id != group.id:
        raise LookupError(package_id)
    return package


def packages(db: Session, project: PlanningProject) -> list[PlanningPackage]:
    """Lists the work packages of a project in their order.

    :param db: Database session.
    :param project: The project.
    :return: Packages by position, then name.
    """
    return list(
        db.scalars(
            select(PlanningPackage)
            .where(PlanningPackage.project_id == project.id)
            .order_by(PlanningPackage.position, PlanningPackage.name)
        )
    )


def _package_of_project(
    db: Session, project: PlanningProject, package_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that a package belongs to the project.

    :param db: Database session.
    :param project: The project.
    :param package_id: Chosen package, or none.
    :return: The package id, ``None`` for none.
    :raises PlanningError: when the package belongs to another project.
    """
    if package_id is None:
        return None
    package = db.get(PlanningPackage, package_id)
    if package is None or package.project_id != project.id:
        raise PlanningError(_("Dieses Arbeitspaket gehört nicht zum Projekt."), "package_id")
    return package.id


def _apply_package(
    db: Session, group: Group, package: PlanningPackage, values: PackageValues
) -> None:
    """Checks the values of a package and writes them into it.

    :param db: Database session.
    :param group: Group of the package.
    :param package: The package to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    check_days(PlanningError, package, starts_on=values.starts_on, ends_on=values.ends_on)
    _check_period(values.starts_on, values.ends_on, "ends_on", _("Das Ende"))
    package.name = _required(values.name, "name", _("Der Name"))
    package.description = _text(
        values.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION
    )
    package.starts_on = values.starts_on
    package.ends_on = values.ends_on
    package.assignee_membership_id, package.assignee_name = resolve_person(
        db, group, values.assignee, "assignee"
    )


def create_package(
    db: Session, group: Group, project: PlanningProject, values: PackageValues
) -> PlanningPackage:
    """Adds a work package at the end of a project.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new package, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    return create_packages(db, group, project, [values])[0]


def create_packages(
    db: Session,
    group: Group,
    project: PlanningProject,
    entries: Sequence[PackageValues],
    roles: Sequence[str | None] | None = None,
) -> list[PlanningPackage]:
    """Adds work packages at the end of a project, all in one write.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param entries: Entered values of each package, in their order.
    :param roles: Function of each package, one per entry, for a plan with functions (#448).
    :return: The new packages, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    first = max((each.position for each in packages(db, project)), default=-1) + 1
    created = []
    for number, (values, role) in enumerate(with_roles(entries, roles)):
        package = PlanningPackage(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            position=first + number,
            assignee_role=role,
        )
        _apply_package(db, group, package, values)
        created.append(package)
    db.add_all(created)
    db.flush()
    return created


def update_package(
    db: Session, group: Group, package: PlanningPackage, values: PackageValues
) -> PlanningPackage:
    """Changes a work package.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param package: The package, loaded with ``package_in_group``.
    :param values: Entered values.
    :return: The package, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    _apply_package(db, group, package, values)
    db.flush()
    return package


def delete_package(db: Session, package: PlanningPackage) -> None:
    """Deletes a work package; its tasks, milestones and checklists stay in the project.

    Every task that loses its package records ``updated`` with the field ``package``, as a change
    through ``update_task`` would.

    :param db: Database session, the caller commits.
    :param package: The package, loaded with ``package_in_group``.
    """
    for task in db.scalars(select(PlanningTask).where(PlanningTask.package_id == package.id)):
        task.package_id = None
        record_event(
            db,
            group_id=task.group_id,
            kind=TASK_KIND,
            object_id=task.id,
            event="updated",
            data={"package": [package.id, None]},
        )
    for milestone in db.scalars(
        select(PlanningMilestone).where(PlanningMilestone.package_id == package.id)
    ):
        milestone.package_id = None
    # Checklists (#447) stay in the project as well
    for checklist in db.scalars(
        select(PlanningChecklist).where(PlanningChecklist.package_id == package.id)
    ):
        checklist.package_id = None
    db.delete(package)
    db.flush()


def package_period(db: Session, package: PlanningPackage) -> tuple[date | None, date | None]:
    """Gives the period of a work package: set by hand, else from its tasks and milestones.

    :param db: Database session.
    :param package: The package.
    :return: First and last day; each ``None`` when nothing gives one.
    """
    days: list[date] = []
    for task in db.scalars(select(PlanningTask).where(PlanningTask.package_id == package.id)):
        days.extend(day for day in (task.starts_on, task.due_on) if day is not None)
    days.extend(
        db.scalars(
            select(PlanningMilestone.due_on).where(PlanningMilestone.package_id == package.id)
        )
    )
    first = package.starts_on or (min(days) if days else None)
    last = package.ends_on or (max(days) if days else None)
    return first, last


# --- Tasks ----------------------------------------------------------------------------------


def task_in_group(db: Session, group: Group, task_id: uuid.UUID) -> PlanningTask:
    """Loads a task of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param task_id: Id of the task.
    :return: The task.
    :raises LookupError: when it does not exist in this group.
    """
    task = db.get(PlanningTask, task_id)
    if task is None or task.group_id != group.id:
        raise LookupError(task_id)
    return task


def tasks(db: Session, project: PlanningProject) -> list[PlanningTask]:
    """Lists the tasks of a project, the earliest due first.

    :param db: Database session.
    :param project: The project.
    :return: Tasks by package position, due day (undated last), position and title.
    """
    rows = db.scalars(select(PlanningTask).where(PlanningTask.project_id == project.id)).all()
    return sorted(
        rows,
        key=lambda task: (
            task.due_on is None,
            task.due_on or date.min,
            task.due_time or time.min,
            task.position,
            task.title.lower(),
        ),
    )


def _task_fields(task: PlanningTask) -> dict[str, Any]:
    """Reads the fields of a task that appear in the history.

    :param task: The task.
    :return: Values by history field; the package by id.
    """
    values = _snapshot(task, (name for name in TASK_FIELDS if name != "package"))
    values["package"] = task.package_id
    return values


def _apply_task(
    db: Session, group: Group, project: PlanningProject, task: PlanningTask, values: TaskValues
) -> None:
    """Checks the values of a task and writes them into it.

    :param db: Database session.
    :param group: Group of the task.
    :param project: Project of the task.
    :param task: The task to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    check_days(PlanningError, task, starts_on=values.starts_on, due_on=values.due_on)
    start_time = check_time(values.start_time, "start_time")
    due_time = check_time(values.due_time, "due_time")
    if start_time is not None and values.starts_on is None:
        raise PlanningError(_("Eine Uhrzeit braucht einen Tag."), "starts_on")
    if due_time is not None and values.due_on is None:
        raise PlanningError(_("Eine Uhrzeit braucht einen Tag."), "due_on")
    _check_period(values.starts_on, values.due_on, "due_on", _("Der Fälligkeitstag"))
    if (
        values.starts_on is not None
        and values.starts_on == values.due_on
        and start_time is not None
        and due_time is not None
        and due_time < start_time
    ):
        raise PlanningError(_("Die Uhrzeit liegt vor dem Beginn."), "due_time")
    task.title = _required(values.title, "title", _("Der Titel"))
    task.description = _text(
        values.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION
    )
    task.package_id = _package_of_project(db, project, values.package_id)
    task.assignee_membership_id, task.assignee_name = resolve_person(
        db, group, values.assignee, "assignee"
    )
    task.starts_on = values.starts_on
    task.start_time = start_time
    task.due_on = values.due_on
    task.due_time = due_time
    task.priority = values.priority


def _next_task_position(db: Session, project: PlanningProject) -> int:
    """Gives the position after the last task of a project, so a task lands at the end.

    :param db: Database session.
    :param project: The project.
    :return: One more than the highest position, 0 without tasks.
    """
    last = db.scalars(
        select(PlanningTask.position)
        .where(PlanningTask.project_id == project.id)
        .order_by(PlanningTask.position.desc())
        .limit(1)
    ).first()
    return (last if last is not None else -1) + 1


def create_task(
    db: Session, group: Group, project: PlanningProject, values: TaskValues
) -> PlanningTask:
    """Adds an open task to a project and records it in the history.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new task, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    return create_tasks(db, group, project, [values])[0]


def create_tasks(
    db: Session,
    group: Group,
    project: PlanningProject,
    entries: Sequence[TaskValues],
    roles: Sequence[str | None] | None = None,
) -> list[PlanningTask]:
    """Adds open tasks to a project, all in one write, and records each in the history.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param entries: Entered values of each task, in their order.
    :param roles: Function of each task, one per entry, for a plan with functions (#448).
    :return: The new tasks, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    first = _next_task_position(db, project)
    created = []
    for number, (values, role) in enumerate(with_roles(entries, roles)):
        task = PlanningTask(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            position=first + number,
            status=TaskStatus.OPEN,
            assignee_role=role,
        )
        _apply_task(db, group, project, task, values)
        created.append((task, values.depends_on))
    db.add_all(task for task, _refs in created)
    db.flush()
    for task, refs in created:
        if refs is not None:
            set_dependencies(db, task, refs)
        record_event(
            db,
            group_id=group.id,
            kind=TASK_KIND,
            object_id=task.id,
            event="created",
            data=_task_fields(task),
        )
    return [task for task, _refs in created]


def update_task(db: Session, group: Group, task: PlanningTask, values: TaskValues) -> PlanningTask:
    """Changes a task and records what changed.

    A new responsible person is the event ``assigned``, new days or times the event
    ``rescheduled``, everything else ``updated``.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param task: The task, loaded with ``task_in_group``.
    :param values: Entered values.
    :return: The task, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    project = db.get(PlanningProject, task.project_id)
    before = _task_fields(task)
    member_before = task.assignee_membership_id
    _apply_task(db, group, project, task, values)
    if task.package_id != before["package"]:
        # Moved into another package (#444): it goes to the end there
        task.position = _next_task_position(db, project)
    db.flush()
    if values.depends_on is not None:
        set_dependencies(db, task, values.depends_on)
    changes = _changes(before, _task_fields(task))
    assigned = {name: changes.pop(name) for name in ("assignee_name",) if name in changes}
    if task.assignee_membership_id != member_before and not assigned:
        # Another member with the same name is still another person
        assigned = {"assignee_name": [before["assignee_name"], task.assignee_name]}
    schedule = {
        name: changes.pop(name)
        for name in ("starts_on", "start_time", "due_on", "due_time")
        if name in changes
    }
    for event, data in (("assigned", assigned), ("rescheduled", schedule), ("updated", changes)):
        if data:
            record_event(
                db, group_id=group.id, kind=TASK_KIND, object_id=task.id, event=event, data=data
            )
    return task


def set_task_status(
    db: Session, task: PlanningTask, status: TaskStatus, user: User | None
) -> PlanningTask:
    """Moves a task to another status; done remembers when and by whom, reopening forgets it.

    :param db: Database session, the caller commits.
    :param task: The task, loaded with ``task_in_group``.
    :param status: The new status.
    :param user: Who changes it, ``None`` for the system.
    :return: The task, flushed.
    """
    if task.status == status:
        return task
    old = task.status
    task.status = status
    if status == TaskStatus.DONE:
        task.completed_at = utc_now()
        task.completed_by_id = user.id if user is not None else None
    else:
        task.completed_at = None
        task.completed_by_id = None
    db.flush()
    record_event(
        db,
        group_id=task.group_id,
        kind=TASK_KIND,
        object_id=task.id,
        event="status",
        data={"status": [old, status]},
    )
    return task


def delete_task(db: Session, task: PlanningTask) -> None:
    """Deletes a task with its dependencies; its history stays with the project until it goes.

    The event ``deleted`` names the project, so ``delete_project`` still finds the history.

    :param db: Database session, the caller commits.
    :param task: The task, loaded with ``task_in_group``.
    """
    record_event(
        db,
        group_id=task.group_id,
        kind=TASK_KIND,
        object_id=task.id,
        event="deleted",
        data={"project": task.project_id},
    )
    db.delete(task)
    db.flush()


def _reorder[T: (PlanningPackage, PlanningTask)](siblings: list[T], moved: T, index: int) -> None:
    """Puts an entry at a place among its siblings and numbers them all from 0.

    :param siblings: The entries in their current order, ``moved`` among them.
    :param moved: The entry to move.
    :param index: New place from 0; beyond the ends it goes first or last.
    """
    rest = [each for each in siblings if each.id != moved.id]
    rest.insert(max(0, min(index, len(rest))), moved)
    for position, each in enumerate(rest):
        if each.position != position:
            each.position = position


def move_package(db: Session, package: PlanningPackage, index: int) -> PlanningPackage:
    """Moves a work package to another place in its project (#444).

    :param db: Database session, the caller commits.
    :param package: The package, loaded with ``package_in_group``.
    :param index: New place from 0 among the packages of the project.
    :return: The package, flushed.
    """
    project = db.get(PlanningProject, package.project_id)
    _reorder(packages(db, project), package, index)
    db.flush()
    return package


def package_tasks(db: Session, task: PlanningTask) -> list[PlanningTask]:
    """Lists the tasks of the same package (or of the project without package) in their order.

    :param db: Database session.
    :param task: A task of the package.
    :return: Tasks by position, then title, ``task`` among them.
    """
    same_package = (
        PlanningTask.package_id.is_(None)
        if task.package_id is None
        else PlanningTask.package_id == task.package_id
    )
    return list(
        db.scalars(
            select(PlanningTask)
            .where(PlanningTask.project_id == task.project_id, same_package)
            .order_by(PlanningTask.position, PlanningTask.title)
        )
    )


def move_task(db: Session, task: PlanningTask, index: int) -> PlanningTask:
    """Moves a task to another place inside its package (#444).

    Moving it into another package is a change of the field ``package`` (``update_task``).

    :param db: Database session, the caller commits.
    :param task: The task, loaded with ``task_in_group``.
    :param index: New place from 0 among the tasks of its package.
    :return: The task, flushed.
    """
    _reorder(package_tasks(db, task), task, index)
    db.flush()
    return task


def add_task_note(db: Session, task: PlanningTask, note: str) -> ObjectEvent:
    """Adds a note to a task, e.g. how far it is or what is missing (#444).

    The note is an event ``note`` in the history of the task; who wrote it comes from the session.

    :param db: Database session, the caller commits.
    :param task: The task, loaded with ``task_in_group`` or as the member's own task.
    :param note: The text.
    :return: The new event.
    :raises PlanningError: when the text is empty or too long.
    """
    text = _text(note, "note", _("Die Notiz"), MAX_NOTE)
    if text is None:
        raise PlanningError(_("Die Notiz ist leer."), "note")
    entry = record_event(
        db, group_id=task.group_id, kind=TASK_KIND, object_id=task.id, event="note", note=text
    )
    db.flush()
    return entry


def task_notes(
    db: Session, group: Group, task_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[ObjectEvent]]:
    """Reads the notes of several tasks in one query (#444).

    :param db: Database session.
    :param group: Group of the request; notes of other groups are never read.
    :param task_ids: The tasks.
    :return: Notes by task, the newest first; tasks without notes are missing.
    """
    if not task_ids:
        return {}
    rows = db.scalars(
        select(ObjectEvent)
        .where(
            ObjectEvent.group_id == group.id,
            ObjectEvent.kind == TASK_KIND,
            ObjectEvent.event == "note",
            ObjectEvent.object_id.in_(task_ids),
        )
        .order_by(ObjectEvent.occurred_at.desc(), ObjectEvent.seq.desc())
    ).all()
    found: dict[uuid.UUID, list[ObjectEvent]] = {}
    for row in rows:
        found.setdefault(row.object_id, []).append(row)
    return found


# --- Milestones -----------------------------------------------------------------------------


def milestone_in_group(db: Session, group: Group, milestone_id: uuid.UUID) -> PlanningMilestone:
    """Loads a milestone of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param milestone_id: Id of the milestone.
    :return: The milestone.
    :raises LookupError: when it does not exist in this group.
    """
    milestone = db.get(PlanningMilestone, milestone_id)
    if milestone is None or milestone.group_id != group.id:
        raise LookupError(milestone_id)
    return milestone


def milestones(db: Session, project: PlanningProject) -> list[PlanningMilestone]:
    """Lists the milestones of a project by day and time.

    :param db: Database session.
    :param project: The project.
    :return: Milestones, the earliest first.
    """
    rows = db.scalars(
        select(PlanningMilestone).where(PlanningMilestone.project_id == project.id)
    ).all()
    return sorted(rows, key=lambda each: (each.due_on, each.due_time or time.min, each.name))


def _apply_milestone(
    db: Session, project: PlanningProject, milestone: PlanningMilestone, values: MilestoneValues
) -> None:
    """Checks the values of a milestone and writes them into it.

    :param db: Database session.
    :param project: Project of the milestone.
    :param milestone: The milestone to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    if values.due_on is None:
        raise PlanningError(_("Der Tag fehlt."), "due_on")
    check_days(PlanningError, milestone, due_on=values.due_on)
    milestone.name = _required(values.name, "name", _("Der Name"))
    milestone.due_on = values.due_on
    milestone.due_time = check_time(values.due_time, "due_time")
    milestone.package_id = _package_of_project(db, project, values.package_id)


def create_milestone(
    db: Session, group: Group, project: PlanningProject, values: MilestoneValues
) -> PlanningMilestone:
    """Adds a milestone to a project, with what it waits for.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new milestone, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    return create_milestones(db, group, project, [values])[0]


def create_milestones(
    db: Session, group: Group, project: PlanningProject, entries: Iterable[MilestoneValues]
) -> list[PlanningMilestone]:
    """Adds milestones to a project, all in one write, each with what it waits for.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param entries: Entered values of each milestone.
    :return: The new milestones, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    created = []
    for values in entries:
        milestone = PlanningMilestone(id=uuid.uuid4(), group_id=group.id, project_id=project.id)
        _apply_milestone(db, project, milestone, values)
        created.append((milestone, values.depends_on))
    db.add_all(milestone for milestone, _refs in created)
    db.flush()
    for milestone, refs in created:
        if refs is not None:
            set_dependencies(db, milestone, refs)
    return [milestone for milestone, _refs in created]


def update_milestone(
    db: Session, milestone: PlanningMilestone, values: MilestoneValues
) -> PlanningMilestone:
    """Changes a milestone.

    :param db: Database session, the caller commits.
    :param milestone: The milestone, loaded with ``milestone_in_group``.
    :param values: Entered values.
    :return: The milestone, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    project = db.get(PlanningProject, milestone.project_id)
    _apply_milestone(db, project, milestone, values)
    db.flush()
    if values.depends_on is not None:
        set_dependencies(db, milestone, values.depends_on)
    return milestone


def set_milestone_reached(
    db: Session, milestone: PlanningMilestone, reached_on: date | None
) -> PlanningMilestone:
    """Marks a milestone as reached on a day, or as not reached again.

    :param db: Database session, the caller commits.
    :param milestone: The milestone, loaded with ``milestone_in_group``.
    :param reached_on: Day it was reached, ``None`` for not reached.
    :return: The milestone, flushed.
    :raises PlanningError: for a day in the future or long ago (field ``reached_on``).
    """
    if reached_on is not None and reached_on > today():
        raise PlanningError(
            _("Ein Meilenstein kann nicht in der Zukunft erreicht werden."), "reached_on"
        )
    check_days(PlanningError, milestone, reached_on=reached_on)
    milestone.reached_on = reached_on
    db.flush()
    return milestone


def delete_milestone(db: Session, milestone: PlanningMilestone) -> None:
    """Deletes a milestone with the dependencies on it.

    :param db: Database session, the caller commits.
    :param milestone: The milestone, loaded with ``milestone_in_group``.
    """
    db.delete(milestone)
    db.flush()


# --- Dependencies ---------------------------------------------------------------------------


# A node of the dependency graph: kind and id of a task or milestone
type Node = tuple[DependencyKind, uuid.UUID]


def node_of(item: PlanningTask | PlanningMilestone) -> Node:
    """Names a task or milestone as a node of the dependency graph.

    :param item: The task or milestone.
    :return: Kind and id.
    """
    kind = DependencyKind.TASK if isinstance(item, PlanningTask) else DependencyKind.MILESTONE
    return kind, item.id


def successor_of(dependency: PlanningDependency) -> Node:
    """Names the waiting end of a dependency.

    :param dependency: The dependency.
    :return: Kind and id of the task or milestone that waits.
    """
    if dependency.task_id is not None:
        return DependencyKind.TASK, dependency.task_id
    return DependencyKind.MILESTONE, dependency.milestone_id  # type: ignore[return-value]


def predecessor_of(dependency: PlanningDependency) -> Node:
    """Names the end of a dependency that is waited for.

    :param dependency: The dependency.
    :return: Kind and id of the task or milestone waited for.
    """
    if dependency.predecessor_task_id is not None:
        return DependencyKind.TASK, dependency.predecessor_task_id
    return DependencyKind.MILESTONE, dependency.predecessor_milestone_id  # type: ignore[return-value]


def project_dependencies(db: Session, project_id: uuid.UUID) -> list[PlanningDependency]:
    """Loads every dependency of a project in one query.

    :param db: Database session.
    :param project_id: Id of the project.
    :return: Dependencies whose waiting end belongs to the project, oldest first.
    """
    task_ids = select(PlanningTask.id).where(PlanningTask.project_id == project_id)
    milestone_ids = select(PlanningMilestone.id).where(PlanningMilestone.project_id == project_id)
    return list(
        db.scalars(
            select(PlanningDependency)
            .where(
                or_(
                    PlanningDependency.task_id.in_(task_ids),
                    PlanningDependency.milestone_id.in_(milestone_ids),
                )
            )
            .order_by(PlanningDependency.created_at, PlanningDependency.id)
        )
    )


def _reaches(edges: dict[Node, set[Node]], start: Node, goal: Node) -> bool:
    """Tells whether ``goal`` lies among the predecessors of ``start``, directly or through others.

    :param edges: Predecessors by waiting node.
    :param start: Where the walk begins.
    :param goal: The node looked for.
    :return: ``True`` when ``start`` waits for ``goal`` somehow.
    """
    seen: set[Node] = set()
    todo = [start]
    while todo:
        current = todo.pop()
        for predecessor in edges.get(current, ()):
            if predecessor == goal:
                return True
            if predecessor not in seen:
                seen.add(predecessor)
                todo.append(predecessor)
    return False


def _load_predecessor(
    db: Session, item: PlanningTask | PlanningMilestone, ref: DependencyRef
) -> PlanningTask | PlanningMilestone:
    """Loads what an entry of "wartet auf" names and checks it belongs to the same project.

    An id of another project or group gets the same answer as one that does not exist, so the
    message tells nothing about other groups.

    :param db: Database session.
    :param item: The waiting task or milestone.
    :param ref: The entry.
    :return: The task or milestone waited for.
    :raises PlanningError: when it is not in the project of ``item`` or is ``item`` itself.
    """
    model = PlanningTask if ref.kind == DependencyKind.TASK else PlanningMilestone
    found = db.get(model, ref.id)
    if found is None or found.group_id != item.group_id or found.project_id != item.project_id:
        label = _("Aufgabe") if ref.kind == DependencyKind.TASK else _("Meilenstein")
        raise PlanningError(
            _("{label} nicht gefunden: Abhängigkeiten gibt es nur im selben Projekt.").format(
                label=label
            ),
            "depends_on",
        )
    if node_of(found) == node_of(item):
        raise PlanningError(_("Ein Eintrag kann nicht auf sich selbst warten."), "depends_on")
    return found


def name_of(item: PlanningTask | PlanningMilestone) -> str:
    """Gives the name a task or milestone is shown with.

    :param item: The task or milestone.
    :return: Title of the task or name of the milestone.
    """
    return item.title if isinstance(item, PlanningTask) else item.name


def add_days(day: date, days: int, field_name: str = "anchor") -> date:
    """Moves a day by a number of days.

    A day that is fine must not move out of what a date field takes (#1183). One that was stored
    with a typing error in the year before that rule moves along, so it does not hold up the whole
    project, until no calendar has the day any more.

    :param day: The day.
    :param days: Days to move by, negative moves earlier.
    :param field_name: Field for the message.
    :return: The moved day.
    :raises PlanningError: when no calendar has the day any more, or a day that was fine would get
        a year that cannot be meant.
    """
    try:
        moved = day + timedelta(days=days)
    except OverflowError:
        raise PlanningError(
            _(
                "Der Termin am {day} lässt sich nicht so weit verschieben. Bitte zuerst das Jahr "
                "prüfen."
            ).format(day=format_day(day)),
            field_name,
        ) from None
    problem = day_problem(moved) if day_problem(day) is None else None
    if problem is not None:
        raise PlanningError(problem, field_name)
    return moved


def set_dependencies(
    db: Session, item: PlanningTask | PlanningMilestone, refs: Iterable[DependencyRef]
) -> list[PlanningDependency]:
    """Replaces what a task or milestone waits for ("wartet auf", #445).

    Entries already stored stay as they are, missing ones go, new ones are added. Every entry must
    belong to the same project; an entry that would let things wait for each other in a circle is
    refused. Dates never move with a dependency (decision of 05.12.2026), the pages only show a
    hint when something begins before what it waits for ends.

    :param db: Database session, the caller commits.
    :param item: The waiting task or milestone, loaded restricted to the group and flushed.
    :param refs: Everything it should wait for; repeated entries count once.
    :return: Its dependencies afterwards, oldest first.
    :raises PlanningError: in the field ``depends_on`` for an entry of another project, the item
        itself, a cycle or too many entries.
    """
    # Before anything is read: of two people saving opposite entries at the same moment, the
    # second one has to see what the first one stored
    lock_groups(db, [item.group_id])
    wanted: dict[Node, PlanningTask | PlanningMilestone] = {}
    for ref in refs:
        found = _load_predecessor(db, item, ref)
        wanted[node_of(found)] = found
    me = node_of(item)
    stored: list[PlanningDependency] = []
    edges: dict[Node, set[Node]] = {}
    for dependency in project_dependencies(db, item.project_id):
        if successor_of(dependency) == me:
            stored.append(dependency)
        else:
            edges.setdefault(successor_of(dependency), set()).add(predecessor_of(dependency))
    check_count("depends_on", len(wanted), MAX_WAITS, stored=len(stored), refuse=PlanningError)
    for node, found in wanted.items():
        if _reaches(edges, node, me):
            raise PlanningError(
                _("„{found}“ wartet schon auf „{item}“, das ergäbe einen Kreis.").format(
                    found=name_of(found), item=name_of(item)
                ),
                "depends_on",
            )
    kept = []
    for dependency in stored:
        if predecessor_of(dependency) in wanted:
            kept.append(dependency)
            del wanted[predecessor_of(dependency)]
        else:
            db.delete(dependency)
    return kept + add_dependencies(db, [(item, found) for found in wanted.values()])


def add_dependencies(
    db: Session,
    pairs: Iterable[tuple[PlanningTask | PlanningMilestone, PlanningTask | PlanningMilestone]],
) -> list[PlanningDependency]:
    """Lets things wait for others, without any check and all in one write.

    For pairs known to be of one project, new and free of circles: a template is checked as a
    whole (``blueprint.check_blueprint``), those of a copied project were checked by
    ``set_dependencies`` when they were made.

    :param db: Database session, the caller commits.
    :param pairs: What waits and what it waits for, both flushed, in the order to show.
    :return: The new dependencies, flushed.
    """
    # ``created_at`` carries the order the user chose. The clock may return the same microsecond
    # for rows of one flush, and the tie would then fall to the random id, so each new row gets
    # its own, strictly rising stamp.
    first_stamp = utc_now()
    created = [
        PlanningDependency(
            id=uuid.uuid4(),
            created_at=first_stamp + timedelta(microseconds=position),
            group_id=item.group_id,
            task_id=item.id if isinstance(item, PlanningTask) else None,
            milestone_id=item.id if isinstance(item, PlanningMilestone) else None,
            predecessor_task_id=found.id if isinstance(found, PlanningTask) else None,
            predecessor_milestone_id=found.id if isinstance(found, PlanningMilestone) else None,
        )
        for position, (item, found) in enumerate(pairs)
    ]
    db.add_all(created)
    db.flush()
    return created


def add_dependency(
    db: Session,
    item: PlanningTask | PlanningMilestone,
    *,
    predecessor_task: PlanningTask | None = None,
    predecessor_milestone: PlanningMilestone | None = None,
) -> PlanningDependency:
    """Lets a task or milestone wait for one more task or milestone of the same project.

    :param db: Database session, the caller commits.
    :param item: The waiting task or milestone, loaded restricted to the group.
    :param predecessor_task: The task it waits for.
    :param predecessor_milestone: The milestone it waits for, instead of a task.
    :return: The dependency, flushed; an existing one is returned unchanged.
    :raises PlanningError: without exactly one predecessor, across projects or for a cycle.
    """
    if (predecessor_task is None) == (predecessor_milestone is None):
        raise PlanningError(_("Wähle genau eine Aufgabe oder einen Meilenstein."), "depends_on")
    target = node_of(predecessor_task or predecessor_milestone)  # type: ignore[arg-type]
    refs = [DependencyRef(*predecessor_of(each)) for each in dependencies(db, item)]
    refs.append(DependencyRef(*target))
    return next(each for each in set_dependencies(db, item, refs) if predecessor_of(each) == target)


def dependencies(db: Session, item: PlanningTask | PlanningMilestone) -> list[PlanningDependency]:
    """Lists what a task or milestone waits for.

    :param db: Database session.
    :param item: The task or milestone.
    :return: Its dependencies, oldest first.
    """
    waiting = (
        PlanningDependency.task_id == item.id
        if isinstance(item, PlanningTask)
        else PlanningDependency.milestone_id == item.id
    )
    return list(
        db.scalars(
            select(PlanningDependency)
            .where(waiting)
            .order_by(PlanningDependency.created_at, PlanningDependency.id)
        )
    )


def remove_dependency(db: Session, dependency: PlanningDependency) -> None:
    """Removes a dependency.

    :param db: Database session, the caller commits.
    :param dependency: The dependency; the caller checked it belongs to the group.
    """
    db.delete(dependency)
    db.flush()


def local_datetime(day: date, at: time | None) -> datetime | None:
    """Joins a day and an optional time of day for display and sorting.

    :param day: The day.
    :param at: Time of day, or none.
    :return: The naive local date and time, ``None`` without a time.
    """
    return None if at is None else datetime.combine(day, at)
