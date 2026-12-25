# SPDX-License-Identifier: AGPL-3.0-or-later
"""API "Meine Aufgaben" (#444): the tasks assigned to the member the token belongs to.

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the registry only
checks that the group has the module on, the routes need ``organisation.eigene`` and no read
permission. ``GET …/mine`` lists the open tasks of the member and those finished in the last
days, ``POST …/mine/{task_id}/status`` sets open, in progress or done and
``POST …/mine/{task_id}/notes`` adds a note (decision of 05.12.2026: nothing else). The checklist
items assigned to the member (#447) come along in ``checklist_items``;
``POST …/mine/checklist-items/{checklist_item_id}/check`` ticks one off or clears the tick; the
shifts and duties of the shift plan (#541) come along read only in ``shifts``. Another
member's task or item answers 404 like an unknown one, and so does every route for a caller
without membership (an app admin or the service user of an MCP client).
"""

import uuid
from datetime import date
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.api.answers import UNCHANGED
from tutti.api.errors import refused_field
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import TaskStatus
from tutti.modules.organisation.access import ApiOrganisationOwnAccess
from tutti.modules.organisation.api import unprocessable
from tutti.modules.organisation.checklist_api import CheckInput, ChecklistItemOut, item_out
from tutti.modules.organisation.checklists import set_item_checked
from tutti.modules.organisation.info_sheet_pdf import own_document
from tutti.modules.organisation.mine import (
    MyChecklistItem,
    MyTask,
    check_own_change,
    check_own_item_change,
    my_checklist_item,
    my_checklist_items,
    my_open_tasks,
    my_recently_done,
    my_task,
    require_member,
)
from tutti.modules.organisation.service import (
    OWN_TASK_STATUSES,
    PlanningError,
    add_task_note,
    set_task_status,
)
from tutti.modules.organisation.shifts import MyDuty, my_duties
from tutti.modules.organisation.task_api import NoteInput, NoteOut, TaskOut, note_out, task_fields
from tutti.print_sheets import SheetFormat
from tutti.ratelimit import enforce
from tutti.responses import json_with_etag

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class MyTaskOut(TaskOut):
    """A task assigned to the member, with its project and notes."""

    project_name: str
    notes: list[NoteOut] = Field(description="Notes on the task, the newest first")


class MyChecklistItemOut(ChecklistItemOut):
    """A checklist item assigned to the member, with its list and project (#447)."""

    checklist_name: str
    project_id: uuid.UUID
    project_name: str


class MyShiftOut(ResponseModel):
    """A shift or duty of the member in the shift plan (#541), read only."""

    project_id: uuid.UUID
    project_name: str
    day: date = Field(description="Day of the plan")
    kind: Literal["shift", "lead", "first", "last"] = Field(
        description="`shift` for a place in a shift, else the duty: `lead`, `first` or `last`"
    )
    title: str = Field(description="Area of the shift or name of the duty, as on the page")
    time_text: OptionalText = Field(
        description="Time of the shift (own time if set), `null` for a duty"
    )
    shift_id: uuid.UUID | None = Field(description="The shift, `null` for a duty")
    tentative: bool = Field(description="Assigned as „vorläufig“")


def my_shift_out(entry: MyDuty) -> MyShiftOut:
    """Converts a shift or duty of the member for the API.

    :param entry: The duty with its project.
    :return: The response model.
    """
    duty = entry.duty
    return MyShiftOut(
        project_id=entry.project.id,
        project_name=entry.project.name,
        day=duty.day.day,
        kind=duty.role.kind.value if duty.role is not None else "shift",
        title=duty.title,
        time_text=duty.time_text,
        shift_id=duty.shift.id if duty.shift is not None else None,
        tentative=bool(duty.assignment and duty.assignment.tentative),
    )


class MyTasksOut(ResponseModel):
    """What the member has to do in the organisation module."""

    open: list[MyTaskOut] = Field(
        description="Open and running tasks of projects that are not over, the next due first"
    )
    recently_done: list[MyTaskOut] = Field(
        description="Tasks of the member finished in the last 14 days, the latest first"
    )
    checklist_items: list[MyChecklistItemOut] = Field(
        description="Checklist items assigned to the member in projects that are not over, "
        "open ones first (#447)"
    )
    shifts: list[MyShiftOut] = Field(
        description="Shifts and duties of the member in the shift plans of projects that are not "
        "over, from today on, by day and time; a night shift of yesterday until it ends (#541)"
    )


class MyStatusInput(RequestModel):
    """A new status of the member's own task."""

    status: TaskStatus = Field(description="`open`, `in_progress` or `done`; `dropped` is refused")


def my_task_out(entry: MyTask) -> MyTaskOut:
    """Converts a task of the member.

    :param entry: The task with project and notes.
    :return: The answer.
    """
    return MyTaskOut(
        **task_fields(entry.task),
        project_name=entry.project.name,
        notes=[note_out(note) for note in entry.notes],
    )


def get_my_task(task_id: uuid.UUID, ctx: ApiOrganisationOwnAccess, db: DbSession) -> MyTask:
    """Loads the task of the path if it is assigned to the member asking.

    :param task_id: Id from the path.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The task.
    :raises HTTPException: 404 for another member's task, a task of another group or without
        membership.
    """
    try:
        return my_task(db, ctx, task_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


MyTaskByPath = Annotated[MyTask, Depends(get_my_task)]


def my_item_out(entry: MyChecklistItem) -> MyChecklistItemOut:
    """Converts a checklist item of the member.

    :param entry: The item with list, project and who ticked it.
    :return: The answer.
    """
    names = {entry.item.checked_by_id: entry.checked_by} if entry.checked_by else {}
    return MyChecklistItemOut(
        **item_out(entry.item, names).model_dump(),  # type: ignore[arg-type]
        checklist_name=entry.checklist.name,
        project_id=entry.project.id,
        project_name=entry.project.name,
    )


def get_my_item(
    checklist_item_id: uuid.UUID, ctx: ApiOrganisationOwnAccess, db: DbSession
) -> MyChecklistItem:
    """Loads the checklist item of the path if it is assigned to the member asking (#447).

    :param checklist_item_id: Id from the path.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The item with list and project.
    :raises HTTPException: 404 for another member's item, an item of another group or without
        membership.
    """
    try:
        return my_checklist_item(db, ctx, checklist_item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


MyItemByPath = Annotated[MyChecklistItem, Depends(get_my_item)]


@router.get("/mine", response_model=MyTasksOut, responses=UNCHANGED)
def my_tasks_api(request: Request, ctx: ApiOrganisationOwnAccess, db: DbSession) -> Response:
    """Lists the tasks assigned to the member: open ones and those finished recently.

    :param request: Current request, with ``If-None-Match`` when the app has an answer.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The tasks.
    :raises HTTPException: 404 without membership.
    """
    try:
        require_member(ctx)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    answer = MyTasksOut(
        open=[my_task_out(entry) for entry in my_open_tasks(db, ctx)],
        recently_done=[my_task_out(entry) for entry in my_recently_done(db, ctx)],
        checklist_items=[my_item_out(entry) for entry in my_checklist_items(db, ctx)],
        shifts=[my_shift_out(entry) for entry in my_duties(db, ctx)],
    )
    return json_with_etag(request, answer)


@router.post("/mine/{task_id}/status")
def my_task_status_api(
    body: MyStatusInput, ctx: ApiOrganisationOwnAccess, db: DbSession, entry: MyTaskByPath
) -> MyTaskOut:
    """Sets the status of the member's own task: open, in progress or done.

    :param body: The new status.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's task from the path.
    :return: The task.
    :raises HTTPException: 422 for ``dropped``, which stays with the organisers, and for a task
        the organisers dropped or of a closed project.
    """
    if body.status not in OWN_TASK_STATUSES:
        raise refused_field("status", _("Diesen Status setzen die Organisatoren."))
    try:
        check_own_change(entry)
    except PlanningError as error:
        raise unprocessable(error) from None
    set_task_status(db, entry.task, body.status, ctx.user)
    db.commit()
    return my_task_out(my_task(db, ctx, entry.task.id))


@router.post("/mine/{task_id}/notes", status_code=status.HTTP_201_CREATED)
def my_task_note_api(
    body: NoteInput, ctx: ApiOrganisationOwnAccess, db: DbSession, entry: MyTaskByPath
) -> MyTaskOut:
    """Adds a note of the member to their own task.

    :param body: The note.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's task from the path.
    :return: The task with its notes.
    :raises HTTPException: 422 for an empty note, a dropped task or one of a closed project.
    """
    try:
        check_own_change(entry)
        add_task_note(db, entry.task, body.note)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return my_task_out(my_task(db, ctx, entry.task.id))


@router.post("/mine/checklist-items/{checklist_item_id}/check")
def my_item_check_api(
    body: CheckInput, ctx: ApiOrganisationOwnAccess, db: DbSession, entry: MyItemByPath
) -> MyChecklistItemOut:
    """Ticks off the member's own checklist item or clears the tick (#447).

    :param body: Whether it is ticked.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's item from the path.
    :return: The item.
    :raises HTTPException: 422 for an item of a finished or cancelled project.
    """
    try:
        check_own_item_change(entry)
    except PlanningError as error:
        raise unprocessable(error) from None
    set_item_checked(db, entry.item, body.checked, ctx.user)
    db.commit()
    return my_item_out(my_checklist_item(db, ctx, entry.item.id))


@router.get(
    "/mine/info-sheet.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The own info sheet"}},
)
def my_info_sheet_api(
    request: Request,
    ctx: ApiOrganisationOwnAccess,
    db: DbSession,
    project_id: Annotated[
        uuid.UUID | None, Query(description="Only this project; every open one with duties without")
    ] = None,
    format: Annotated[  # noqa: A002
        SheetFormat, Query(description="`a5`: on A4 landscape, `a4`: one per page")
    ] = SheetFormat.A5_TWO_UP,
    duplex: Annotated[bool, Query(description="Printed on both sides")] = False,
) -> Response:
    """Draws the info sheet of the member asking (#607), like the organisers print it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param project_id: The project, ``None`` for every project not over with a shift or duty of
        the member from today on.
    :param format: ``a5`` (default: front and back side by side on A4 landscape) or ``a4``.
    :param duplex: Double-sided; single-sided by default, a member prints one sheet.
    :return: The PDF.
    :raises HTTPException: 404 without membership or when the member has no sheet there, 429
        above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    found = own_document(
        db, file_store(request.app.state.settings), ctx, project_id, format, duplex
    )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    pdf, name = found
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )
