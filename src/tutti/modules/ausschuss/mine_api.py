# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes "Für mich" of the committee (#597): the member's own tasks.

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the registry only
checks that the group has the module on, the routes need ``ausschuss.eigene`` and no read
permission. ``GET /api/v1/g/{slug}/committee/mine/tasks`` lists the open tasks of the member and
those finished in the last days; ``PATCH …/mine/tasks/{committee_task_id}`` sets the status
(`open`, `in_progress`, `done`) and the note, nothing else. Answers carry title, due day, day of
the meeting, status and note, never the text of the agenda item; a confidential task stays
visible to the one responsible. Another person's task, a task of another group and every route
for a caller without membership (app admin, service user) answer 404. ``GET …/mine/signatures``
lists the signatures asked of the member under minutes in ``signing`` (#756, "Wartet auf
Unterschrift").
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import Field

from tutti.access import GroupContext
from tutti.api.answers import UNCHANGED
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import CommitteeTask, CommitteeTaskStatus, SignatureRole
from tutti.modules.ausschuss.access import ApiCommitteeOwnAccess, own_confidential_visible
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.personal import my_open_tasks, my_recently_done
from tutti.modules.ausschuss.signing import awaiting_signature
from tutti.modules.ausschuss.tasks import OwnTask, own_task, tasks_of, update_own_task
from tutti.responses import json_with_etag

router = APIRouter(prefix="/api/v1/g/{slug}/committee/mine", tags=["committee"])


class CommitteeMyTaskOut(ResponseModel):
    """A task of the member: nothing of the minutes besides the day of the meeting."""

    id: uuid.UUID
    title: str
    due_on: date | None
    meeting_day: date = Field(description="Day of the meeting it came out of")
    status: CommitteeTaskStatus = Field(description="`open`, `in_progress`, `done` or `dropped`")
    note: str | None = Field(description="Markdown")
    overdue: bool = Field(description="Not done or dropped and the due day lies before today")
    completed_at: datetime | None


class CommitteeMyTasksOut(ResponseModel):
    """The tasks of the member."""

    open: list[CommitteeMyTaskOut] = Field(description="Open and in progress, the next due first")
    recently_done: list[CommitteeMyTaskOut] = Field(
        description="Done in the last 14 days, the latest first, so a mistaken tick can be undone"
    )


class CommitteeMyTaskPatch(RequestModel):
    """What a member changes on their own task; only the fields sent change."""

    status: Omittable[CommitteeTaskStatus] = Field(
        None,
        description="`open`, `in_progress` or `done`; `dropped` is for the committee (422). "
        "A task handed over to a project stays `done`",
    )
    note: str | None = Field(None, max_length=MAX_TEXT, description="Markdown, `null` clears it")


class CommitteeMySignatureOut(ResponseModel):
    """A signature asked of the member under minutes that wait for it (#756)."""

    meeting_id: uuid.UUID
    title: str
    meeting_day: date
    role: SignatureRole = Field(description="The line to sign: `chair` or `minutes`")
    label: str = Field(description="German label of the line, e.g. `Versammlungsleitung`")
    person: str = Field(description="Who signs: the member themselves or the person named")
    on_device: bool = Field(
        description="The member holds the device for a person without an account"
    )


def my_task_out(task: OwnTask) -> CommitteeMyTaskOut:
    """Converts a task of the member.

    :param task: The task.
    :return: The answer.
    """
    return CommitteeMyTaskOut(
        id=task.id,
        title=task.title,
        due_on=task.due_on,
        meeting_day=task.meeting_day,
        status=task.status,
        note=task.note,
        overdue=task.overdue,
        completed_at=task.completed_at,
    )


def require_member(ctx: GroupContext) -> None:
    """Rejects a caller without membership, who has no own tasks.

    :param ctx: Group context of the request.
    :raises HTTPException: 404 for an app admin or service user without membership.
    """
    if not ctx.is_member:
        raise not_found()


def get_my_task(
    committee_task_id: uuid.UUID, ctx: ApiCommitteeOwnAccess, db: DbSession
) -> CommitteeTask:
    """Loads the task of the path if it is one of the member's own, before the body is read.

    :param committee_task_id: Id from the path.
    :param ctx: Group context with `ausschuss.eigene`.
    :param db: Database session of the request.
    :return: The task.
    :raises HTTPException: 404 for another person's task, one of another group or without
        membership.
    """
    require_member(ctx)
    try:
        return own_task(
            db,
            ctx.membership,
            committee_task_id,
            with_confidential=own_confidential_visible(ctx),
        )
    except LookupError:
        raise not_found() from None


MyTaskByPath = Annotated[CommitteeTask, Depends(get_my_task)]


@router.get("/tasks", response_model=CommitteeMyTasksOut, responses=UNCHANGED)
def my_tasks_api(request: Request, ctx: ApiCommitteeOwnAccess, db: DbSession) -> Response:
    """Lists the member's own tasks from the minutes.

    :param request: Current request, with `If-None-Match` when the app has an answer.
    :param ctx: Group context with `ausschuss.eigene`.
    :param db: Database session of the request.
    :return: Open tasks and those done in the last days.
    :raises HTTPException: 404 without membership.
    """
    require_member(ctx)
    answer = CommitteeMyTasksOut(
        open=[my_task_out(task) for task in my_open_tasks(db, ctx)],
        recently_done=[my_task_out(task) for task in my_recently_done(db, ctx)],
    )
    return json_with_etag(request, answer)


@router.patch("/tasks/{committee_task_id}")
def change_my_task_api(
    body: CommitteeMyTaskPatch,
    ctx: ApiCommitteeOwnAccess,
    db: DbSession,
    task: MyTaskByPath,
) -> CommitteeMyTaskOut:
    """Sets the status and the note of the member's own task.

    :param body: Fields to change.
    :param ctx: Group context with `ausschuss.eigene`.
    :param db: Database session of the request.
    :param task: The member's task from the path.
    :return: The task as it is now.
    :raises HTTPException: 404 for another person's task, one of another group or without
        membership, 422 for `dropped`, a dropped task, a reopened task that was handed over or a
        note that is too long, or `null` for the status.
    """
    sent = body.model_dump(exclude_unset=True)
    try:
        update_own_task(
            db,
            ctx.membership,
            task.id,
            ctx.user,
            status=body.status,
            note=body.note,
            note_given="note" in sent,
            with_confidential=own_confidential_visible(ctx),
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    found = next(
        own
        for own in tasks_of(
            db,
            ctx.membership,
            include_closed=True,
            with_confidential=own_confidential_visible(ctx),
        )
        if own.id == task.id
    )
    return my_task_out(found)


@router.get("/signatures", response_model=list[CommitteeMySignatureOut], responses=UNCHANGED)
def my_signatures_api(request: Request, ctx: ApiCommitteeOwnAccess, db: DbSession) -> Response:
    """Lists the signatures asked of the member under minutes in `signing` (#756).

    The member's own lines, and for the keeper of the minutes the lines of people without an
    account while the group allows signing on the device. Nothing of the minutes besides the title
    and the day. Always empty for a call through the MCP server: an assistant never signs.

    :param request: Current request, with `If-None-Match` when the app has an answer.
    :param ctx: Group context with `ausschuss.eigene`.
    :param db: Database session of the request.
    :return: The open lines, the latest meeting first.
    :raises HTTPException: 404 without membership.
    """
    require_member(ctx)
    if ctx.assistant:
        return json_with_etag(request, [])
    answer = [
        CommitteeMySignatureOut(
            meeting_id=each.meeting.id,
            title=each.meeting.title,
            meeting_day=each.meeting.day,
            role=each.role,
            label=each.label,
            person=each.person,
            on_device=each.on_device,
        )
        for each in awaiting_signature(db, ctx.group, ctx.user, ctx.membership)
    ]
    return json_with_etag(request, answer)
