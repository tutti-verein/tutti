# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for work packages and tasks of the organisation module (#444).

The project page shows the tasks (``routes.show_project`` reads ``tasks.task_board``); here are
the forms to create and change packages and tasks, their order, the quick tick of a task (htmx,
the row comes back re-rendered), notes, the history of a task and the overview "Alle offenen
Aufgaben" grouped by person. Reading needs the read permission of the module (checked by the
registry), everything that writes needs ``organisation.schreiben``. Members who only tick off
their own tasks do that on "Meine Aufgaben" (``mine_routes.py``). A package or task of another
group answers 404.
"""

import uuid
from datetime import time
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import PlanningPackage, PlanningProject, PlanningTask, TaskPriority, TaskStatus
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.history import task_history_kind
from tutti.modules.organisation.milestones import dependency_choices, parse_ref, task_plans
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path, row_context
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import (
    MAX_NOTE,
    TASK_KIND,
    TASK_PRIORITY_LABELS,
    TASK_STATUS_LABELS,
    PackageValues,
    Person,
    PlanningError,
    TaskValues,
    add_task_note,
    create_package,
    create_task,
    delete_package,
    delete_task,
    dependencies,
    member_choices,
    move_package,
    move_task,
    package_in_group,
    package_tasks,
    packages,
    predecessor_of,
    project_in_group,
    set_task_status,
    task_in_group,
    task_notes,
    update_package,
    update_task,
)
from tutti.modules.organisation.tasks import is_overdue, open_tasks_by_person
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Where a quick tick leads back to without htmx, by the view that sent it
VIEWS = ("project", "overview", "mine")


class PackageForm(SeenForm):
    """Fields of the form of a work package, as text."""

    name: str = ""
    description: str = ""
    assignee_membership_id: str = ""
    assignee_name: str = ""
    starts_on: str = ""
    ends_on: str = ""


class TaskForm(SeenForm):
    """Fields of the form of a task, as text; ``status`` only when it is changed.

    ``depends_on`` is the whole list of what it waits for: no entry checked clears it.
    """

    QUICK = ("status",)

    title: str = ""
    description: str = ""
    package_id: str = ""
    assignee_membership_id: str = ""
    assignee_name: str = ""
    starts_on: str = ""
    start_time: str = ""
    due_on: str = ""
    due_time: str = ""
    priority: str = TaskPriority.NORMAL.value
    status: str = ""
    # What the task waits for (#445), ``task:<id>`` or ``milestone:<id>``
    depends_on: list[str] = []


class StatusForm(BaseModel):
    """A new status of a task and the view the quick tick came from."""

    status: str = ""
    view: str = "project"


class MoveForm(BaseModel):
    """One step up or down in the order."""

    direction: str = ""


def _uuid(value: str, field: str, message: str) -> uuid.UUID | None:
    """Reads an id of a selection.

    :param value: Text of the selection, empty for none.
    :param field: Form field for the message.
    :param message: German message for a text that is no id.
    :return: The id, ``None`` for none.
    :raises PlanningError: for a text that is no id.
    """
    if not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        raise PlanningError(message, field) from None


def _time(value: str, field: str) -> time | None:
    """Reads a time of day of a time input.

    :param value: ``HH:MM`` or empty.
    :param field: Form field for the message.
    :return: The time, ``None`` when empty.
    :raises PlanningError: for a text that is no time.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return time.fromisoformat(text)
    except ValueError:
        raise PlanningError(_("Bitte eine gültige Uhrzeit eingeben."), field) from None


def _person(form: PackageForm | TaskForm) -> Person:
    """Reads the responsible person of a form.

    :param form: The sent form.
    :return: Member or free-text name.
    :raises PlanningError: for a member that cannot be read.
    """
    return Person(
        membership_id=_uuid(
            form.assignee_membership_id, "assignee", _("Bitte ein Mitglied der Liste wählen.")
        ),
        name=form.assignee_name,
    )


def task_status(value: str) -> TaskStatus:
    """Reads a status of a task.

    :param value: Value sent.
    :return: The status.
    :raises PlanningError: for a value that is no status.
    """
    try:
        return TaskStatus(value)
    except ValueError:
        raise PlanningError(_("Bitte einen Status der Liste wählen."), "status") from None


def package_values(form: PackageForm) -> PackageValues:
    """Turns the sent form of a package into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return PackageValues(
        name=form.name,
        description=form.description,
        assignee=_person(form),
        starts_on=_day(form.starts_on, "starts_on"),
        ends_on=_day(form.ends_on, "ends_on"),
    )


def task_values(form: TaskForm) -> TaskValues:
    """Turns the sent form of a task into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    try:
        priority = TaskPriority(form.priority)
    except ValueError:
        raise PlanningError(_("Bitte eine Priorität der Liste wählen."), "priority") from None
    return TaskValues(
        title=form.title,
        description=form.description,
        package_id=_uuid(
            form.package_id, "package_id", _("Bitte ein Arbeitspaket der Liste wählen.")
        ),
        assignee=_person(form),
        starts_on=_day(form.starts_on, "starts_on"),
        start_time=_time(form.start_time, "start_time"),
        due_on=_day(form.due_on, "due_on"),
        due_time=_time(form.due_time, "due_time"),
        priority=priority,
        depends_on=tuple(parse_ref(value) for value in form.depends_on),
    )


def _text(day: object) -> str:
    """Writes a day or time for an input.

    :param day: ``date``, ``time`` or ``None``.
    :return: ISO text (times as ``HH:MM``) or empty.
    """
    if day is None:
        return ""
    if isinstance(day, time):
        return day.strftime("%H:%M")
    return day.isoformat()  # type: ignore[attr-defined]


def package_form_of(package: PlanningPackage) -> PackageForm:
    """Fills the form with the values of a package.

    :param package: The package.
    :return: The form.
    """
    return PackageForm(
        name=package.name,
        description=package.description or "",
        assignee_membership_id=str(package.assignee_membership_id or ""),
        assignee_name="" if package.assignee_membership_id else package.assignee_name or "",
        starts_on=_text(package.starts_on),
        ends_on=_text(package.ends_on),
    )


def task_form_of(db: DbSession, task: PlanningTask) -> TaskForm:
    """Fills the form with the values of a task and what it waits for.

    :param db: Database session.
    :param task: The task.
    :return: The form.
    """
    return TaskForm(
        title=task.title,
        description=task.description or "",
        package_id=str(task.package_id or ""),
        assignee_membership_id=str(task.assignee_membership_id or ""),
        assignee_name="" if task.assignee_membership_id else task.assignee_name or "",
        starts_on=_text(task.starts_on),
        start_time=_text(task.start_time),
        due_on=_text(task.due_on),
        due_time=_text(task.due_time),
        priority=task.priority.value,
        status=task.status.value,
        depends_on=[
            f"{kind.value}:{item_id}"
            for kind, item_id in (predecessor_of(each) for each in dependencies(db, task))
        ],
    )


def get_package(package_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningPackage:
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
        raise not_found() from None


def get_task(task_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningTask:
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
        raise not_found() from None


PackageByPath = Annotated[PlanningPackage, Depends(get_package)]
TaskByPath = Annotated[PlanningTask, Depends(get_task)]


def tasks_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the task section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#aufgaben``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#aufgaben"


def render_task_row(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    task: PlanningTask,
    view: str,
) -> HTMLResponse:
    """Renders one task row again, the answer to a quick tick by htmx.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session.
    :param task: The task.
    :param view: ``project``, ``overview`` or ``mine``, the list the row belongs to.
    :return: The row.
    """
    return templates.TemplateResponse(
        request,
        "organisation/_task_row.html",
        {
            "ctx": ctx,
            "task": task,
            "task_project": db.get(PlanningProject, task.project_id),
            "notes": task_notes(db, ctx.group, [task.id]).get(task.id, []),
            "plan": task_plans(db, [task]).get(task.id),
            "overdue": is_overdue(task),
            "view": view if view in VIEWS else "project",
            **row_context(ctx),
        },
    )


def back_after_tick(ctx: GroupContext, task: PlanningTask, view: str) -> str:
    """Gives the page a quick tick without htmx leads back to.

    :param ctx: Group context.
    :param task: The task.
    :param view: The view that sent the tick.
    :return: The path, with the row as anchor.
    """
    base = f"/g/{ctx.group.slug}/organisation"
    if view == "overview":
        return f"{base}/tasks#task-{task.id}"
    if view == "mine":
        return f"{base}/mine#task-{task.id}"
    return f"{base}/projects/{task.project_id}#task-{task.id}"


def is_htmx(request: Request) -> bool:
    """Tells whether htmx sent the request and wants a part of the page back.

    :param request: Current request.
    :return: ``True`` for an htmx request.
    """
    return request.headers.get("HX-Request") == "true"


def back_after_refusal(request: Request, target: str) -> Response:
    """Sends the browser back to the list after a refused tick, so the message shows.

    htmx would follow a plain redirect and put the whole page into the row; it gets
    ``HX-Redirect`` instead and loads the page itself.

    :param request: Current request.
    :param target: Path of the list.
    :return: The redirect.
    """
    if is_htmx(request):
        return Response(headers={"HX-Redirect": target})
    return redirect_to(target)


# --- Overview -------------------------------------------------------------------------------


@router.get("/tasks", response_class=HTMLResponse)
def all_open_tasks(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the tasks still to do of all current projects, grouped by the responsible person.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session of the request.
    :return: The page.
    """
    people = open_tasks_by_person(db, ctx.group)
    ids = [entry.task.id for person in people for entry in person.tasks]
    return templates.TemplateResponse(
        request,
        "organisation/tasks.html",
        {
            "ctx": ctx,
            "people": people,
            "all_notes": task_notes(db, ctx.group, ids),
            "view": "overview",
            **row_context(ctx),
        },
    )


# --- Work packages --------------------------------------------------------------------------


def render_package_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: PackageForm,
    package: PlanningPackage | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a work package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the package.
    :param form: Values to show.
    :param package: The package being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = f"/g/{ctx.group.slug}/organisation"
    return templates.TemplateResponse(
        request,
        "organisation/package_form.html",
        {
            "ctx": ctx,
            "project": project,
            "package": package,
            "values": form,
            "errors": errors or {},
            "members": member_choices(db, ctx.group),
            "action": f"{base}/packages/{package.id}"
            if package
            else (f"{project_path(ctx, project)}/packages"),
            "back": tasks_anchor(ctx, project.id),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/packages/new", response_class=HTMLResponse)
def new_package(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the empty form for a new work package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    return render_package_form(request, ctx, db, project, PackageForm())


@router.post("/projects/{project_id}/packages", response_model=None)
def create_package_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[PackageForm, Form()],
) -> Response:
    """Adds a work package at the end of the project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the tasks of the project, or the form with the error.
    """
    try:
        package = create_package(db, ctx.group, project, package_values(form))
    except PlanningError as error:
        db.rollback()
        project = project_in_group(db, ctx.group, project.id)
        return render_package_form(
            request, ctx, db, project, form, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Arbeitspaket „{name}“ angelegt.").format(name=package.name))
    return redirect_to(tasks_anchor(ctx, project.id))


@router.get("/packages/{package_id}/edit", response_class=HTMLResponse)
def edit_package(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, package: PackageByPath
) -> HTMLResponse:
    """Shows the form of a work package with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param package: Package from the path.
    :return: The page.
    """
    project = db.get(PlanningProject, package.project_id)
    form = package_form_of(package).stamped()
    return render_package_form(request, ctx, db, project, form, package)


@router.post("/packages/{package_id}", response_model=None)
def update_package_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    package: PackageByPath,
    form: Annotated[PackageForm, Form()],
) -> Response:
    """Saves the changed form of a work package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param package: Package from the path.
    :param form: The sent form.
    :return: Redirect to the tasks of the project, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: package_form_of(package))
        update_package(db, ctx.group, package, package_values(form))
    except PlanningError as error:
        db.rollback()
        package = package_in_group(db, ctx.group, package.id)
        project = db.get(PlanningProject, package.project_id)
        return render_package_form(
            request, ctx, db, project, form, package, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Arbeitspaket gespeichert."))
    return redirect_to(tasks_anchor(ctx, package.project_id))


@router.post("/packages/{package_id}/move", response_model=None)
def move_package_route(
    ctx: OrganisationWriteAccess,
    db: DbSession,
    package: PackageByPath,
    form: Annotated[MoveForm, Form()],
) -> Response:
    """Moves a work package one place up or down.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param package: Package from the path.
    :param form: ``up`` or ``down``; anything else keeps the place.
    :return: Redirect to the tasks of the project.
    """
    project = db.get(PlanningProject, package.project_id)
    siblings = packages(db, project)
    index = next(i for i, each in enumerate(siblings) if each.id == package.id)
    step = {"up": -1, "down": 1}.get(form.direction, 0)
    if step:
        move_package(db, package, index + step)
        db.commit()
    return redirect_to(tasks_anchor(ctx, package.project_id))


@router.post("/packages/{package_id}/delete", response_model=None)
def delete_package_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, package: PackageByPath
) -> Response:
    """Deletes a work package; its tasks stay in the project without a package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param package: Package from the path.
    :return: Redirect to the tasks of the project.
    """
    name, project_id = package.name, package.project_id
    delete_package(db, package)
    db.commit()
    flash(
        request,
        _("Arbeitspaket „{name}“ gelöscht, seine Aufgaben bleiben im Projekt.").format(name=name),
    )
    return redirect_to(tasks_anchor(ctx, project_id))


# --- Tasks ----------------------------------------------------------------------------------


def render_task_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: TaskForm,
    task: PlanningTask | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a task, for a task with notes and history.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the task.
    :param form: Values to show.
    :param task: The task being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = f"/g/{ctx.group.slug}/organisation"
    return templates.TemplateResponse(
        request,
        "organisation/task_form.html",
        {
            "ctx": ctx,
            "project": project,
            "task": task,
            "values": form,
            "errors": errors or {},
            "members": member_choices(db, ctx.group),
            "packages": packages(db, project),
            "choices": dependency_choices(db, project, task),
            "plan": task_plans(db, [task]).get(task.id) if task else None,
            "priority_labels": {key.value: label for key, label in TASK_PRIORITY_LABELS.items()},
            "status_labels": {key.value: label for key, label in TASK_STATUS_LABELS.items()},
            "notes": task_notes(db, ctx.group, [task.id]).get(task.id, []) if task else [],
            "max_note": MAX_NOTE,
            "action": f"{base}/tasks/{task.id}" if task else f"{project_path(ctx, project)}/tasks",
            "back": tasks_anchor(ctx, project.id),
            "history_url": f"{base}/tasks/{task.id}/history" if task else None,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/tasks/new", response_class=HTMLResponse)
def new_task(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    package: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows the empty form for a new task, optionally in a package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param package: Id of the package to preselect; a foreign one is ignored.
    :return: The page.
    """
    chosen = next((each for each in packages(db, project) if str(each.id) == package), None)
    form = TaskForm(package_id=str(chosen.id) if chosen else "")
    return render_task_form(request, ctx, db, project, form)


@router.post("/projects/{project_id}/tasks", response_model=None)
def create_task_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[TaskForm, Form()],
) -> Response:
    """Adds an open task to the project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the tasks of the project, or the form with the error.
    """
    try:
        task = create_task(db, ctx.group, project, task_values(form))
    except PlanningError as error:
        db.rollback()
        project = project_in_group(db, ctx.group, project.id)
        return render_task_form(
            request, ctx, db, project, form, errors={error.field or "title": str(error)}
        )
    db.commit()
    flash(request, _("Aufgabe „{title}“ angelegt.").format(title=task.title))
    return redirect_to(f"{project_path(ctx, project)}#task-{task.id}")


@router.get("/tasks/{task_id}/edit", response_class=HTMLResponse)
def edit_task(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, task: TaskByPath
) -> HTMLResponse:
    """Shows the form of a task with its values, notes and history.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :return: The page.
    """
    project = db.get(PlanningProject, task.project_id)
    return render_task_form(request, ctx, db, project, task_form_of(db, task).stamped(), task)


@router.post("/tasks/{task_id}", response_model=None)
def update_task_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[TaskForm, Form()],
) -> Response:
    """Saves the changed form of a task, its status included.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param form: The sent form.
    :return: Redirect to the task on the project page, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: task_form_of(db, task))
        update_task(db, ctx.group, task, task_values(form))
        if form.status:
            set_task_status(db, task, task_status(form.status), ctx.user)
    except PlanningError as error:
        db.rollback()
        task = task_in_group(db, ctx.group, task.id)
        project = db.get(PlanningProject, task.project_id)
        return render_task_form(
            request, ctx, db, project, form, task, errors={error.field or "title": str(error)}
        )
    db.commit()
    flash(request, _("Aufgabe gespeichert."))
    return redirect_to(back_after_tick(ctx, task, "project"))


@router.post("/tasks/{task_id}/status", response_model=None)
def task_status_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[StatusForm, Form()],
) -> Response:
    """Sets the status of a task from a list, the quick tick of the organisers.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param form: New status and the view that sent it.
    :return: The row again for htmx, else a redirect back to the list.
    """
    try:
        set_task_status(db, task, task_status(form.status), ctx.user)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return back_after_refusal(request, back_after_tick(ctx, task, form.view))
    db.commit()
    if is_htmx(request):
        return render_task_row(request, ctx, db, task, form.view)
    flash(request, _("Status: {status}.").format(status=TASK_STATUS_LABELS[task.status]))
    return redirect_to(back_after_tick(ctx, task, form.view))


@router.post("/tasks/{task_id}/move", response_model=None)
def move_task_route(
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[MoveForm, Form()],
) -> Response:
    """Moves a task one place up or down inside its package.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param form: ``up`` or ``down``; anything else keeps the place.
    :return: Redirect to the task on the project page.
    """
    siblings = package_tasks(db, task)
    index = next(i for i, each in enumerate(siblings) if each.id == task.id)
    step = {"up": -1, "down": 1}.get(form.direction, 0)
    if step:
        move_task(db, task, index + step)
        db.commit()
    return redirect_to(back_after_tick(ctx, task, "project"))


@router.post("/tasks/{task_id}/note", response_model=None)
def add_note_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    note: Annotated[str, Form(max_length=MAX_NOTE)] = "",
) -> Response:
    """Adds a note of the organisers to a task.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param note: The text.
    :return: Redirect to the form of the task.
    """
    try:
        add_task_note(db, task, note)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
    else:
        db.commit()
        flash(request, _("Notiz gespeichert."))
    return redirect_to(f"/g/{ctx.group.slug}/organisation/tasks/{task.id}/edit#notizen")


@router.post("/tasks/{task_id}/delete", response_model=None)
def delete_task_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, task: TaskByPath
) -> Response:
    """Deletes a task entered by mistake.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :return: Redirect to the tasks of the project.
    """
    title, project_id = task.title, task.project_id
    delete_task(db, task)
    db.commit()
    flash(request, _("Aufgabe „{title}“ gelöscht.").format(title=title))
    return redirect_to(tasks_anchor(ctx, project_id))


@router.get("/tasks/{task_id}/history", response_class=HTMLResponse)
def task_history(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a task, newest first.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        task_history_kind(db, ctx, task),
        task.id,
        url=f"/g/{ctx.group.slug}/organisation/tasks/{task.id}/history",
        page_url=f"/g/{ctx.group.slug}/organisation/tasks/{task.id}/edit",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/tasks/{task_id}/history", response_model=None)
def add_task_correction(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    task: TaskByPath,
    note: Annotated[str, Form(max_length=MAX_NOTE)],
) -> Response:
    """Adds a correction to the history of a task; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param task: Task from the path.
    :param note: Text of the correction.
    :return: Redirect to the form of the task.
    """
    kind = history_kind_for(ctx, TASK_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, task.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"/g/{ctx.group.slug}/organisation/tasks/{task.id}/edit#verlauf")
