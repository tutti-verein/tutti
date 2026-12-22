# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for work packages and tasks below ``/api/v1/g/{slug}/organisation`` (#444).

Packages and tasks of a project: list, create, change (only the fields sent, ``position`` moves
them), delete; a task is ticked off with ``POST …/tasks/{task_id}/done`` and gets notes with
``POST …/tasks/{task_id}/notes``. ``GET …/tasks`` lists the tasks still to do of all current
projects. The same services as the pages (``service.py``, ``tasks.py``), so both check the same
rules and write the same history. Reading needs the read permission of the module (checked by the
registry), writing ``organisation.schreiben``. Members who only tick off their own tasks use
``…/mine`` (``mine_api.py``). A package or task of another group answers 404, a value that breaks
a rule 422 with a German message. What a task waits for is the field ``depends_on`` (#445), a
list of tasks and milestones of the same project that replaces the whole list when sent; members
reading only their own tasks (``mine_api.py``) do not get it, it names other tasks of the plan.
"""

import uuid
from datetime import date, datetime, time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import (
    Group,
    ObjectEvent,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    TaskPriority,
    TaskStatus,
)
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProgressOut, ProjectByPath, unprocessable
from tutti.modules.organisation.milestone_api import (
    DependencyIn,
    DependencyOut,
    dependency_out,
    refs_of,
)
from tutti.modules.organisation.milestones import TaskPlan, task_plans
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    MAX_NOTE,
    TASK_KIND,
    TASK_STATUS_FILTERS,
    PackageValues,
    Person,
    PlanningError,
    Progress,
    TaskValues,
    add_task_note,
    create_package,
    create_task,
    delete_package,
    delete_task,
    move_package,
    move_task,
    package_in_group,
    packages,
    set_task_status,
    task_in_group,
    task_notes,
    update_package,
    update_task,
)
from tutti.modules.organisation.tasks import (
    is_overdue,
    open_tasks,
    progress_from,
    project_tasks,
    task_filter,
)

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class NoteOut(BaseModel):
    """A note on a task (#444)."""

    id: uuid.UUID
    note: str
    author: str | None = Field(description="Name of the person who wrote it, as at the time")
    written_at: datetime


class PackageOut(BaseModel):
    """A work package of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    position: int = Field(description="Place among the packages of the project, from 0")
    assignee_membership_id: uuid.UUID | None = Field(description="Responsible member")
    assignee_name: str | None = Field(description="Name of the responsible person, member or text")
    starts_on: date | None = Field(description="First day set by hand")
    ends_on: date | None = Field(description="Last day set by hand")
    progress: ProgressOut


class PackageInput(BaseModel):
    """A new work package, added at the end of the project."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    assignee_membership_id: uuid.UUID | None = Field(
        None, description="Membership of the group; its member's name wins over `assignee_name`"
    )
    assignee_name: str | None = Field(
        None, max_length=MAX_NAME, description="Free-text name for someone without an account"
    )
    starts_on: date | None = None
    ends_on: date | None = None


class PackagePatch(BaseModel):
    """Changes to a work package; only the fields sent change."""

    name: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    assignee_membership_id: uuid.UUID | None = Field(
        None, description="Sent together with `assignee_name` or alone; both replace the person"
    )
    assignee_name: str | None = Field(None, max_length=MAX_NAME)
    starts_on: date | None = None
    ends_on: date | None = None
    position: int | None = Field(
        None, ge=0, description="New place among the packages from 0; beyond the end goes last"
    )


class TaskOut(BaseModel):
    """A task of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for none")
    title: str
    description: str | None
    position: int = Field(description="Place among the tasks of its package, ascending")
    assignee_membership_id: uuid.UUID | None = Field(description="Responsible member")
    assignee_name: str | None = Field(description="Name of the responsible person, member or text")
    starts_on: date | None
    start_time: str | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    due_on: date | None
    due_time: str | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    status: TaskStatus
    priority: TaskPriority
    overdue: bool = Field(description="Open or in progress and due before today")
    completed_at: datetime | None = Field(description="When it was done, `null` unless `done`")


class PlannedTaskOut(TaskOut):
    """A task with what it waits for (#445), for readers of the whole plan."""

    depends_on: list[DependencyOut] = Field(description="What it waits for, in the order entered")
    schedule_conflict: list[str] = Field(
        description=(
            "Names of unfinished predecessors that end after it begins; only a hint, dates never "
            "move by themselves"
        )
    )


class TaskDetailOut(PlannedTaskOut):
    """A task with its notes."""

    notes: list[NoteOut] = Field(description="Notes on the task, the newest first")


class OpenTaskOut(PlannedTaskOut):
    """A task still to do with the name of its project."""

    project_name: str


class TaskInput(BaseModel):
    """A new open task, added at the end of its package."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    package_id: uuid.UUID | None = Field(None, description="Work package of the same project")
    assignee_membership_id: uuid.UUID | None = Field(
        None, description="Membership of the group; its member's name wins over `assignee_name`"
    )
    assignee_name: str | None = Field(
        None, max_length=MAX_NAME, description="Free-text name for someone without an account"
    )
    starts_on: date | None = None
    start_time: time | None = Field(
        None, description="`HH:MM` on a quarter of an hour, needs a day"
    )
    due_on: date | None = None
    due_time: time | None = Field(None, description="`HH:MM` on a quarter of an hour, needs a day")
    priority: TaskPriority = TaskPriority.NORMAL
    depends_on: list[DependencyIn] = Field(
        default_factory=list, description="What it waits for, tasks and milestones of the project"
    )


class TaskPatch(BaseModel):
    """Changes to a task; only the fields sent change."""

    title: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    package_id: uuid.UUID | None = Field(
        None, description="Another package of the project moves the task there, at the end"
    )
    assignee_membership_id: uuid.UUID | None = Field(
        None, description="Sent together with `assignee_name` or alone; both replace the person"
    )
    assignee_name: str | None = Field(None, max_length=MAX_NAME)
    starts_on: date | None = None
    start_time: time | None = None
    due_on: date | None = None
    due_time: time | None = None
    priority: TaskPriority | None = None
    status: TaskStatus | None = Field(None, description="`done` remembers when and by whom")
    position: int | None = Field(
        None, ge=0, description="New place among the tasks of its package from 0"
    )
    depends_on: list[DependencyIn] | None = Field(
        None, description="Replaces the whole list; `[]` waits for nothing"
    )


class NoteInput(BaseModel):
    """A note on a task."""

    note: str = Field(min_length=1, max_length=MAX_NOTE)


def note_out(entry: ObjectEvent) -> NoteOut:
    """Converts a note event.

    :param entry: Event ``note`` of a task.
    :return: The answer.
    """
    return NoteOut(
        id=entry.id, note=entry.note or "", author=entry.actor_name, written_at=entry.occurred_at
    )


def package_out(package: PlanningPackage, progress: Progress) -> PackageOut:
    """Converts a work package.

    :param package: The package.
    :param progress: Progress of its tasks.
    :return: The answer.
    """
    return PackageOut(
        id=package.id,
        project_id=package.project_id,
        name=package.name,
        description=package.description,
        position=package.position,
        assignee_membership_id=package.assignee_membership_id,
        assignee_name=package.assignee_name,
        starts_on=package.starts_on,
        ends_on=package.ends_on,
        progress=ProgressOut(
            done=progress.done, open=progress.open, total=progress.total, percent=progress.percent
        ),
    )


def _clock(value: time | None) -> str | None:
    """Writes a time of day as ``HH:MM``.

    :param value: The time or ``None``.
    :return: The text or ``None``.
    """
    return value.strftime("%H:%M") if value else None


def task_fields(task: PlanningTask) -> dict[str, object]:
    """Reads the fields of ``TaskOut`` from a task.

    :param task: The task.
    :return: Values by field.
    """
    return {
        "id": task.id,
        "project_id": task.project_id,
        "package_id": task.package_id,
        "title": task.title,
        "description": task.description,
        "position": task.position,
        "assignee_membership_id": task.assignee_membership_id,
        "assignee_name": task.assignee_name,
        "starts_on": task.starts_on,
        "start_time": _clock(task.start_time),
        "due_on": task.due_on,
        "due_time": _clock(task.due_time),
        "status": task.status,
        "priority": task.priority,
        "overdue": is_overdue(task),
        "completed_at": task.completed_at,
    }


def plan_fields(plan: TaskPlan | None) -> dict[str, object]:
    """Reads the fields about dependencies of ``PlannedTaskOut`` (#445).

    :param plan: What the task waits for, ``None`` for nothing.
    :return: Values by field.
    """
    plan = plan or TaskPlan()
    return {
        "depends_on": [dependency_out(entry) for entry in plan.depends_on],
        "schedule_conflict": plan.late,
    }


def task_detail(db: DbSession, group: Group, task: PlanningTask) -> TaskDetailOut:
    """Converts a task with its notes and what it waits for.

    :param db: Database session.
    :param group: Group of the request.
    :param task: The task.
    :return: The answer.
    """
    notes = task_notes(db, group, [task.id]).get(task.id, [])
    return TaskDetailOut(
        **task_fields(task),
        **plan_fields(task_plans(db, [task]).get(task.id)),
        notes=[note_out(entry) for entry in notes],
    )


def get_package(package_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningPackage:
    """Loads the work package of the path from the group.

    :param package_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The package.
    :raises HTTPException: 404 for a package of another group.
    """
    try:
        return package_in_group(db, ctx.group, package_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_task(task_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningTask:
    """Loads the task of the path from the group.

    :param task_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The task.
    :raises HTTPException: 404 for a task of another group.
    """
    try:
        return task_in_group(db, ctx.group, task_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


PackageByPath = Annotated[PlanningPackage, Depends(get_package)]
TaskByPath = Annotated[PlanningTask, Depends(get_task)]


def _required(body: BaseModel, fields: tuple[str, ...]) -> None:
    """Rejects ``null`` for fields that need a value.

    :param body: The sent patch.
    :param fields: Fields that may be left out but not emptied.
    :raises HTTPException: 422 for an emptied required field.
    """
    for name in fields:
        if name in body.model_fields_set and getattr(body, name) is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                _("Das Feld {field} braucht einen Wert.").format(field=name),
            )


def _person(body: BaseModel, stored: PlanningPackage | PlanningTask) -> Person:
    """Takes the sent responsible person, else the stored one.

    :param body: The sent patch.
    :param stored: Package or task as stored.
    :return: The person.
    """
    if body.model_fields_set & {"assignee_membership_id", "assignee_name"}:
        return Person(
            membership_id=getattr(body, "assignee_membership_id", None),
            name=getattr(body, "assignee_name", None),
        )
    return Person(
        membership_id=stored.assignee_membership_id,
        name=None if stored.assignee_membership_id else stored.assignee_name,
    )


# --- Work packages --------------------------------------------------------------------------


@router.get("/projects/{project_id}/packages")
def list_packages(project: ProjectByPath, db: DbSession) -> list[PackageOut]:
    """Lists the work packages of a project in their order, each with its progress.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The packages.
    """
    tasks = project_tasks(db, project)
    return [
        package_out(package, progress_from(task for task in tasks if task.package_id == package.id))
        for package in packages(db, project)
    ]


@router.post("/projects/{project_id}/packages", status_code=status.HTTP_201_CREATED)
def create_package_api(
    body: PackageInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> PackageOut:
    """Adds a work package at the end of a project.

    :param body: Values of the package.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new package.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = PackageValues(
        name=body.name,
        description=body.description,
        assignee=Person(membership_id=body.assignee_membership_id, name=body.assignee_name),
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    try:
        package = create_package(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return package_out(package, Progress())


@router.patch("/packages/{package_id}")
def update_package_api(
    body: PackagePatch, ctx: ApiOrganisationWriteAccess, db: DbSession, package: PackageByPath
) -> PackageOut:
    """Changes a work package; only the fields sent change, ``position`` moves it.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param package: Package from the path.
    :return: The changed package.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied name.
    """
    _required(body, ("name", "position"))
    sent = body.model_fields_set

    def pick(field: str) -> object:
        """Takes a sent field, else the stored value.

        :param field: Name of the field.
        :return: The value.
        """
        return getattr(body, field) if field in sent else getattr(package, field)

    values = PackageValues(
        name=pick("name"),  # type: ignore[arg-type]
        description=pick("description"),  # type: ignore[arg-type]
        assignee=_person(body, package),
        starts_on=pick("starts_on"),  # type: ignore[arg-type]
        ends_on=pick("ends_on"),  # type: ignore[arg-type]
    )
    try:
        update_package(db, ctx.group, package, values)
        if body.position is not None:
            move_package(db, package, body.position)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    project = db.get(PlanningProject, package.project_id)
    own = [task for task in project_tasks(db, project) if task.package_id == package.id]
    return package_out(package, progress_from(own))


@router.delete("/packages/{package_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_package_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, package: PackageByPath
) -> Response:
    """Deletes a work package; its tasks and milestones stay in the project without one.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param package: Package from the path.
    :return: Empty answer.
    """
    delete_package(db, package)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Tasks ----------------------------------------------------------------------------------


@router.get("/projects/{project_id}/tasks")
def list_project_tasks(
    project: ProjectByPath,
    db: DbSession,
    person: Annotated[
        str,
        Query(
            max_length=250,
            description="`m:<membership id>`, `n:<name>` or `none` for tasks without anybody",
        ),
    ] = "",
    task_status: Annotated[
        str,
        Query(
            alias="status",
            max_length=16,
            description="Empty: all; `open`: open and in progress; `done`; `dropped`",
        ),
    ] = "",
    overdue: Annotated[bool, Query(description="Only tasks past their due day")] = False,
) -> list[PlannedTaskOut]:
    """Lists the tasks of a project in the order of the page: by package, then position.

    :param project: Project from the path.
    :param db: Database session of the request.
    :param person: Only the tasks of this person.
    :param task_status: Status filter.
    :param overdue: Only overdue tasks.
    :return: The tasks; those without package last.
    :raises HTTPException: 422 for an unknown status filter.
    """
    if task_status not in TASK_STATUS_FILTERS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, _("Diesen Filter gibt es nicht.")
        )
    chosen = task_filter(person, task_status, overdue)
    found = project_tasks(db, project, chosen)
    plans = task_plans(db, found)
    return [
        PlannedTaskOut(**task_fields(task), **plan_fields(plans.get(task.id))) for task in found
    ]


@router.post("/projects/{project_id}/tasks", status_code=status.HTTP_201_CREATED)
def create_task_api(
    body: TaskInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> TaskDetailOut:
    """Adds an open task to a project.

    :param body: Values of the task.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new task.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = TaskValues(
        title=body.title,
        description=body.description,
        package_id=body.package_id,
        assignee=Person(membership_id=body.assignee_membership_id, name=body.assignee_name),
        starts_on=body.starts_on,
        start_time=body.start_time,
        due_on=body.due_on,
        due_time=body.due_time,
        priority=body.priority,
        depends_on=refs_of(body.depends_on),
    )
    try:
        task = create_task(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return task_detail(db, ctx.group, task)


@router.get("/tasks")
def list_open_tasks(ctx: ApiGroupAccess, db: DbSession) -> list[OpenTaskOut]:
    """Lists the tasks still to do of all projects that are not over, the next due first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Open and running tasks with the names of their projects.
    """
    entries = open_tasks(db, ctx.group)
    plans = task_plans(db, [entry.task for entry in entries])
    return [
        OpenTaskOut(
            **task_fields(entry.task),
            **plan_fields(plans.get(entry.task.id)),
            project_name=entry.project.name,
        )
        for entry in entries
    ]


@router.get("/tasks/{task_id}")
def get_task_api(ctx: ApiGroupAccess, task: TaskByPath, db: DbSession) -> TaskDetailOut:
    """Reads a task with its notes.

    :param ctx: Group context of the request.
    :param task: Task from the path.
    :param db: Database session of the request.
    :return: The task.
    """
    return task_detail(db, ctx.group, task)


@router.patch("/tasks/{task_id}")
def update_task_api(
    body: TaskPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, task: TaskByPath
) -> TaskDetailOut:
    """Changes a task; only the fields sent change, ``position`` moves it in its package.

    ``null`` empties an optional field. A new person, new days and a new status are events of
    their own in the history.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: The changed task.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied required field.
    """
    _required(body, ("title", "priority", "status", "position"))
    sent = body.model_fields_set

    def pick(field: str) -> object:
        """Takes a sent field, else the stored value.

        :param field: Name of the field.
        :return: The value.
        """
        return getattr(body, field) if field in sent else getattr(task, field)

    values = TaskValues(
        title=pick("title"),  # type: ignore[arg-type]
        description=pick("description"),  # type: ignore[arg-type]
        package_id=pick("package_id"),  # type: ignore[arg-type]
        assignee=_person(body, task),
        starts_on=pick("starts_on"),  # type: ignore[arg-type]
        start_time=pick("start_time"),  # type: ignore[arg-type]
        due_on=pick("due_on"),  # type: ignore[arg-type]
        due_time=pick("due_time"),  # type: ignore[arg-type]
        priority=pick("priority"),  # type: ignore[arg-type]
        depends_on=refs_of(body.depends_on or []) if "depends_on" in sent else None,
    )
    try:
        update_task(db, ctx.group, task, values)
        if body.status is not None:
            set_task_status(db, task, body.status, ctx.user)
        if body.position is not None:
            move_task(db, task, body.position)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return task_detail(db, ctx.group, task)


@router.post("/tasks/{task_id}/done")
def finish_task_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, task: TaskByPath
) -> TaskDetailOut:
    """Ticks a task off; a task already done stays as it is.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: The task.
    """
    set_task_status(db, task, TaskStatus.DONE, ctx.user)
    db.commit()
    return task_detail(db, ctx.group, task)


@router.post("/tasks/{task_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note_api(
    body: NoteInput, ctx: ApiOrganisationWriteAccess, db: DbSession, task: TaskByPath
) -> TaskDetailOut:
    """Adds a note of the organisers to a task.

    :param body: The note.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: The task with its notes.
    :raises HTTPException: 422 for an empty note.
    """
    try:
        add_task_note(db, task, body.note)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return task_detail(db, ctx.group, task)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task_api(ctx: ApiOrganisationWriteAccess, db: DbSession, task: TaskByPath) -> Response:
    """Deletes a task entered by mistake with its dependencies.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: Empty answer.
    """
    delete_task(db, task)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- History of tasks (#923) -----------------------------------------------------------------

add_event_routes(
    router,
    path="/tasks/{task_id}",
    kind_key=TASK_KIND,
    loader=TaskByPath,
    name="task",
    label="a task",
)
