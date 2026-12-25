# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages and forms for the tasks of the committee (#597), below ``/g/{slug}/committee``.

``GET /tasks`` is the page "Aufgaben" (open, overdue, all; by person and meeting). The forms
behind it work from the pages of a meeting and from that page: add a task to a meeting (also one
made from an appointment or invitation), change it, tick it off, delete it, hand it to a project.
Reading needs the read permission of the module (the registry), every change
``ausschuss.schreiben`` (403 without); handing over needs ``organisation.schreiben`` as well.
Tasks of confidential items are 404 without ``ausschuss.vertraulich``. A refused entry comes back
as a toast on the page the form came from (``return_to``), like the other forms of the module.
After the minutes are closed only the status, the due day, the note and the people change.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import CommitteeTask, CommitteeTaskStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.common import CommitteeError, Person, lock_and_reread
from tutti.modules.ausschuss.handover import HandoverForbidden, HandoverUnavailable, hand_over
from tutti.modules.ausschuss.loading import appointment_in_group, item_in_group, task_in_group
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.setup_forms import committee_path, parse_date, parse_uuid, refuse
from tutti.modules.ausschuss.tasks import (
    TASK_STATUS_LABELS,
    AssigneeValues,
    TaskValues,
    appointments_item_id,
    create_task,
    delete_task,
    set_task_status,
    update_task,
)
from tutti.modules.ausschuss.work_views import STATUS_FILTERS, tasks_page
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Most people one form names, so a pasted list cannot make a task with hundreds of rows
MAX_PEOPLE = 40


class TaskForm(BaseModel):
    """Fields of the dialog "Aufgabe"; people come as ids and one free name per line."""

    title: str = ""
    note: str = ""
    due_on: str = ""
    member: list[str] = []
    seat: list[str] = []
    names: str = ""
    tentative: str = ""
    item: str = ""
    status: str = ""
    return_to: str = ""


class StatusForm(BaseModel):
    """The new status of a task and where to return to."""

    status: str = ""
    return_to: str = ""


class ReturnForm(BaseModel):
    """Where to return to after an action."""

    return_to: str = ""


class HandoverForm(BaseModel):
    """The project a task goes to and where to return to."""

    project: str = ""
    return_to: str = ""


def tasks_path(ctx: GroupContext, tail: str = "") -> str:
    """Builds the path of the page "Aufgaben".

    :param ctx: Group context.
    :param tail: Anchor or query to add.
    :return: ``/g/<slug>/committee/tasks`` plus the tail.
    """
    return committee_path(ctx, f"/tasks{tail}")


def assignees_from(form: TaskForm) -> tuple[AssigneeValues, ...]:
    """Reads the people responsible from the dialog.

    :param form: The sent form.
    :return: Members and seats (all unsure when the box is ticked) and the free names, one per
        line or separated by commas, a ``?`` behind a name marks it unsure.
    :raises CommitteeError: for an id that is none or more than ``MAX_PEOPLE`` people.
    """
    unsure = form.tentative == "1"
    people: list[AssigneeValues] = []
    for value in form.member:
        member_id = parse_uuid(value, "member", _("Dieses Mitglied gibt es nicht."))
        if member_id is not None:
            people.append(AssigneeValues(Person(membership_id=member_id), unsure))
    for value in form.seat:
        seat_id = parse_uuid(value, "seat", _("Dieser Platz gehört nicht zur Besetzung."))
        if seat_id is not None:
            people.append(AssigneeValues(seat_id=seat_id, tentative=unsure))
    for line in form.names.replace(";", "\n").replace(",", "\n").splitlines():
        name = line.strip()
        mark = name.endswith("?")
        name = name.rstrip("?").strip()
        if name:
            people.append(AssigneeValues(Person(name=name), mark))
    if len(people) > MAX_PEOPLE:
        raise CommitteeError(_("Es sind zu viele Personen eingetragen."), "names")
    return tuple(people)


def person_fields(error: CommitteeError) -> dict[str, str]:
    """Names the field of the dialog a refused person belongs to.

    :param error: The refusal; the service counts the people, the dialog has three ways to choose.
    :return: Name in the form by the name in the service, empty for a refusal about something else.
    """
    field = error.field or ""
    if not field.startswith("assignees"):
        return {}
    ways = {"membership_id": "member", "seat_id": "seat"}
    return {field: ways.get(field.rpartition(".")[2], "names")}


def visible_item(db, ctx: GroupContext, value: str) -> uuid.UUID | None:
    """Reads the item a task or decision hangs at and checks the reader may see it.

    :param db: Database session.
    :param ctx: Group context.
    :param value: Sent id, empty for none.
    :return: The id, ``None`` for none.
    :raises HTTPException: 404 for an item of another group or a confidential one without the
        right.
    :raises CommitteeError: for a text that is no id.
    """
    item_id = parse_uuid(value, "item", _("Diesen Punkt gibt es nicht."))
    if item_id is None:
        return None
    try:
        return item_in_group(db, ctx.group, item_id, can_confidential=ctx.can(CONFIDENTIAL)).id
    except LookupError:
        raise not_found() from None


def task_values(db, ctx: GroupContext, form: TaskForm, item_id: uuid.UUID | None) -> TaskValues:
    """Reads a task from the sent dialog.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The sent form.
    :param item_id: The item, checked by the caller.
    :return: The values.
    :raises CommitteeError: for a day or a person that cannot be read.
    """
    return TaskValues(
        title=form.title,
        note=form.note.replace("\r\n", "\n") or None,
        due_on=parse_date(form.due_on, "due_on"),
        item_id=item_id,
        assignees=assignees_from(form),
    )


def get_task(
    committee_task_id: uuid.UUID, ctx: CommitteeWriteAccess, db: DbSession
) -> CommitteeTask:
    """Loads the task of the path from the group.

    :param committee_task_id: Id from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The task.
    :raises HTTPException: 404 for a task of another group or one of a confidential item.
    """
    try:
        return task_in_group(
            db, ctx.group, committee_task_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None


TaskByPath = Annotated[CommitteeTask, Depends(get_task)]


@router.get("/tasks", response_class=HTMLResponse)
def show_tasks(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    status_filter: Annotated[str, Query(alias="status", max_length=16)] = "open",
    person: Annotated[str, Query(max_length=220)] = "",
    meeting: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows the tasks of all meetings with filters, counts and the buttons of a writer.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param status_filter: ``open``, ``overdue``, ``done`` or ``all``.
    :param person: A membership id or ``name:<text>``.
    :param meeting: A meeting id.
    :return: The page; tasks of confidential items are missing without the right.
    """
    page = tasks_page(db, ctx, status=status_filter, person=person, meeting=meeting)
    return templates.TemplateResponse(
        request,
        "ausschuss/tasks.html",
        {
            "ctx": ctx,
            "page": page,
            "base": committee_path(ctx),
            "page_url": tasks_path(ctx),
            "return_url": tasks_path(ctx, f"?{request.url.query}" if request.url.query else ""),
            "status_filters": STATUS_FILTERS,
            "status_labels": TASK_STATUS_LABELS,
            "statuses": list(CommitteeTaskStatus),
            "slug": ctx.group.slug,
        },
    )


@router.post("/meetings/{meeting_id}/tasks", response_model=None)
def create_task_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[TaskForm, Form()],
) -> RedirectResponse:
    """Adds a task to a meeting, usually at an item.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The dialog.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 404 for an item that is not visible to the caller.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting))
    try:
        item_id = visible_item(db, ctx, form.item)
        create_task(db, ctx.group, meeting, task_values(db, ctx, form, item_id), ctx.user)
    except HTTPException:
        db.rollback()
        raise
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, person_fields(error))
    db.commit()
    flash(request, _("Aufgabe angelegt."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/appointments/{appointment_id}/task", response_model=None)
def task_from_appointment_route(
    request: Request,
    appointment_id: uuid.UUID,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Makes a task out of an appointment or invitation shown in a building block.

    The task hangs at the first item of the first section that has the block of appointments,
    or at no item when that section has none.

    :param request: Current request.
    :param appointment_id: Appointment from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Where to return to.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 404 for an appointment of another group.
    """
    from tutti.modules.ausschuss.appointment_views import task_title_for

    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting))
    try:
        appointment = appointment_in_group(db, ctx.group, appointment_id)
    except LookupError:
        raise not_found() from None
    item_id = appointments_item_id(db, meeting)
    try:
        create_task(
            db,
            ctx.group,
            meeting,
            TaskValues(title=task_title_for(appointment)[:200], item_id=item_id),
            ctx.user,
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Aufgabe angelegt."))
    return redirect_to(target)


@router.post("/tasks/{committee_task_id}", response_model=None)
def update_task_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[TaskForm, Form()],
) -> RedirectResponse:
    """Changes a task: title, note, due day, people and, for the committee, the status.

    After the minutes are closed the title and the item stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :param form: The dialog.
    :return: Redirect back to the page with a toast.
    """
    target = back_to(ctx, form.return_to, tasks_path(ctx))
    try:
        lock_and_reread(db, task)
        values = task_values(db, ctx, form, task.item_id)
        update_task(db, ctx.group, task, values)
        if form.status:
            try:
                wanted = CommitteeTaskStatus(form.status)
            except ValueError:
                raise CommitteeError(_("Diesen Status gibt es nicht."), "status") from None
            set_task_status(db, task, wanted, ctx.user)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, person_fields(error))
    db.commit()
    flash(request, _("Aufgabe gespeichert."))
    return redirect_to(target)


@router.post("/tasks/{committee_task_id}/status", response_model=None)
def set_task_status_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[StatusForm, Form()],
) -> RedirectResponse:
    """Ticks a task off or reopens it, also after the minutes are closed.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :param form: The new status.
    :return: Redirect back to the page; a toast says when the task was handed over to a project
        and is not reopened.
    """
    target = back_to(ctx, form.return_to, tasks_path(ctx))
    try:
        wanted = CommitteeTaskStatus(form.status)
    except ValueError:
        return refuse(request, CommitteeError(_("Diesen Status gibt es nicht."), "status"), target)
    try:
        set_task_status(db, task, wanted, ctx.user)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/tasks/{committee_task_id}/delete", response_model=None)
def delete_task_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Deletes a task of open minutes.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :param form: Where to return to.
    :return: Redirect back to the page; a toast says when the minutes are closed.
    """
    target = back_to(ctx, form.return_to, tasks_path(ctx))
    try:
        delete_task(db, task)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Aufgabe gelöscht."))
    return redirect_to(target)


@router.post("/tasks/{committee_task_id}/handover", response_model=None)
def hand_over_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    task: TaskByPath,
    form: Annotated[HandoverForm, Form()],
) -> RedirectResponse:
    """Hands a task over to a project of the organisation.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :param form: The project.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 without ``organisation.schreiben``, 404 when the organisation is
        off or the project belongs to another group.
    """
    target = back_to(ctx, form.return_to, tasks_path(ctx))
    try:
        project_id = parse_uuid(form.project, "project", _("Bitte ein Projekt wählen."))
        if project_id is None:
            raise CommitteeError(_("Bitte ein Projekt wählen."), "project")
        hand_over(db, ctx, task, project_id)
    except HandoverForbidden:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN) from None
    except (HandoverUnavailable, LookupError):
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, {"project_id": "project"})
    db.commit()
    flash(request, _("Die Aufgabe ist an das Projekt übergeben."))
    return redirect_to(target)
