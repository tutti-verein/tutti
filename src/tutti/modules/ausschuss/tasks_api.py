# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the tasks of the committee (#597).

Below ``/api/v1/g/{slug}/committee``: ``GET|POST /tasks`` and
``PATCH|DELETE /tasks/{committee_task_id}`` and ``POST /tasks/{committee_task_id}/handover``.
Reading needs the read permission of the module (checked by the registry), writing
``ausschuss.schreiben`` (403 without). An object of another group, and a task or item of a
confidential item without ``ausschuss.vertraulich``, answers 404; a value that breaks a rule 422
with a German message, closed minutes 409. A task is created at an agenda item (``item_id``). Once
the minutes are closed the status, due day, people and note of a task still change, the title and
the item do not, and a task cannot be deleted. Without a due day the answer carries
``suggested_due``, the day of the next meeting; it is not stored. Tasks of confidential items are
missing from every list without the right. Own tasks of a member without the read permission are
a matter of the personal routes. ``handover`` creates a task in an open project of the
organisation (needs ``organisation.schreiben`` too: 403 without, 404 while the organisation is
off) and marks the task done with a reference to the new one; tasks of confidential items are not
handed over.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.clock import today
from tutti.db import DbSession
from tutti.i18n import _
from tutti.input_limits import MAX_QUERY_LENGTH
from tutti.models import CommitteeMeeting, CommitteeSection, CommitteeTask, CommitteeTaskStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, ApiCommitteeWriteAccess
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    MAX_TEXT,
    CommitteeError,
    Person,
    lock_and_reread,
)
from tutti.modules.ausschuss.handover import (
    HandoverForbidden,
    HandoverUnavailable,
    hand_over,
    references_of,
)
from tutti.modules.ausschuss.loading import item_in_group, meeting_in_group, task_in_group
from tutti.modules.ausschuss.responsibles import MAX_RESPONSIBLES
from tutti.modules.ausschuss.tasks import (
    ACTIVE_STATUSES,
    AssigneeValues,
    TaskValues,
    assignees_of,
    create_task,
    delete_task,
    list_tasks,
    set_task_status,
    suggested_due_days,
    update_task,
    values_from_task,
)

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers ---------------------------------------------------------------------------------


class CommitteeTaskAssigneeOut(ResponseModel):
    """A person responsible for a task."""

    label: str | None = Field(
        description="Name of the member, the free text or the seat (`Kassier (Anna Beispiel)`); "
        "`null` when the member left or the seat was deleted"
    )
    tentative: bool = Field(description="Not settled yet, the minutes write `Max?`")
    membership_id: uuid.UUID | None = Field(description="Set when the person is a member")
    seat_id: uuid.UUID | None = Field(
        description="Set when the person is a seat of the line-up; the task then belongs to "
        "whoever holds the seat"
    )
    name: str | None = Field(description="Set when the person is a free-text name")


class CommitteeTaskHandoverOut(ResponseModel):
    """Where a task was handed over to."""

    kind: str = Field(description="Kind of the new task, `organisation.task`")
    id: uuid.UUID = Field(description="Id of the new task in its module")
    label: str | None = Field(
        description="Title and project of the new task; `null` for a reader without "
        "`organisation.lesen`, while the organisation is off or after the task was deleted there"
    )
    path: str | None = Field(
        description="Page of the new task below `/g/{slug}` of the web app, `null` like `label`"
    )


class CommitteeTaskOut(ResponseModel):
    """A task that came out of a meeting."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    meeting_day: date = Field(description="Day of the meeting it came out of")
    item_id: uuid.UUID | None = Field(description="Agenda item it came out of")
    title: str
    note: str | None = Field(description="Markdown")
    due_on: date | None
    suggested_due: date | None = Field(
        description="Only for an open task without `due_on`: the day of the next meeting, as a "
        "suggestion; never stored"
    )
    status: CommitteeTaskStatus = Field(description="`open`, `in_progress`, `done` or `dropped`")
    overdue: bool = Field(description="Not done or dropped and the due day lies before today")
    completed_at: datetime | None
    assignees: list[CommitteeTaskAssigneeOut]
    handover: CommitteeTaskHandoverOut | None = Field(
        description="Set when the task was handed over to a project (then it is `done`)"
    )
    created_at: datetime
    updated_at: datetime


class CommitteeTaskPage(PageOut[CommitteeTaskOut]):
    """One page of the tasks of the committee."""


def _wants_suggestion(task: CommitteeTask) -> bool:
    """Tells whether a due day is suggested for a task.

    :param task: The task.
    :return: ``True`` for an open task without a due day.
    """
    return task.due_on is None and task.status in ACTIVE_STATUSES


def tasks_out(db: Session, ctx: GroupContext, tasks: list[CommitteeTask]) -> list[CommitteeTaskOut]:
    """Converts tasks, with their people, the day of their meeting and the due day to suggest.

    :param db: Database session.
    :param ctx: Group context of the request, decides who sees where a task was handed to.
    :param tasks: The tasks, in the order to answer.
    :return: The answers.
    """
    people = assignees_of(db, tasks)
    references = references_of(db, ctx, tasks)
    meetings = {
        meeting.id: meeting
        for meeting in db.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.id.in_({task.meeting_id for task in tasks})
            )
        )
    }
    suggestions = suggested_due_days(
        db,
        [
            meetings[meeting_id]
            for meeting_id in {task.meeting_id for task in tasks if _wants_suggestion(task)}
        ],
    )
    answers = []
    for task in tasks:
        meeting = meetings[task.meeting_id]
        active = task.status in ACTIVE_STATUSES
        suggestion = suggestions[meeting.id] if _wants_suggestion(task) else None
        answers.append(
            CommitteeTaskOut(
                id=task.id,
                meeting_id=task.meeting_id,
                meeting_day=meeting.day,
                item_id=task.item_id,
                title=task.title,
                note=task.note,
                due_on=task.due_on,
                suggested_due=suggestion,
                status=task.status,
                overdue=active and task.due_on is not None and task.due_on < today(),
                completed_at=task.completed_at,
                assignees=[
                    CommitteeTaskAssigneeOut(
                        label=person.label,
                        tentative=person.tentative,
                        membership_id=person.membership_id,
                        seat_id=person.seat_id,
                        name=person.name,
                    )
                    for person in people[task.id]
                ],
                handover=(
                    CommitteeTaskHandoverOut(
                        kind=task.handover_kind,
                        id=task.handover_id,
                        label=references[task.id].label if task.id in references else None,
                        path=references[task.id].path if task.id in references else None,
                    )
                    if task.handover_id is not None and task.handover_kind is not None
                    else None
                ),
                created_at=task.created_at,
                updated_at=task.updated_at,
            )
        )
    return answers


# --- Inputs ----------------------------------------------------------------------------------


class CommitteeTaskAssigneeInput(RequestModel):
    """A person responsible for a task: exactly one of member, seat or name."""

    membership_id: uuid.UUID | None = Field(None, description="A member of the group")
    seat_id: uuid.UUID | None = Field(None, description="A seat of the line-up")
    name: str | None = Field(None, max_length=MAX_NAME, description="Free text, no account")
    tentative: bool = Field(False, description="Not settled yet (`Max?`)")

    @model_validator(mode="after")
    def _exactly_one(self) -> "CommitteeTaskAssigneeInput":
        """Checks that the person is given in one way only.

        :return: The input.
        :raises ValueError: when none or several of ``membership_id``, ``seat_id`` and ``name``
            are set.
        """
        given = [
            value is not None and value != ""
            for value in (self.membership_id, self.seat_id, self.name)
        ]
        if sum(given) != 1:
            raise ValueError(_("Eine Person ist ein Mitglied, ein Platz oder ein Name."))
        return self


# People responsible for a task; the service checks the number (#1233)
Assignees = Annotated[list[CommitteeTaskAssigneeInput], Shown(max_items=MAX_RESPONSIBLES)]


class CommitteeTaskInput(RequestModel):
    """A new task at an agenda item."""

    item_id: uuid.UUID = Field(description="Agenda item the task comes out of")
    title: str = Field(min_length=1, max_length=MAX_NAME)
    note: str | None = Field(None, max_length=MAX_TEXT, description="Markdown")
    due_on: date | None = Field(
        None, description="Without a day the answer suggests the next meeting (`suggested_due`)"
    )
    assignees: Assignees = Field(
        default_factory=list, description="May stay empty; the minutes then hint at it"
    )


class CommitteeTaskPatch(RequestModel):
    """Changes to a task; only the fields sent change."""

    title: Omittable[str] = Field(
        None, min_length=1, max_length=MAX_NAME, description="Not after the minutes are closed"
    )
    note: str | None = Field(None, max_length=MAX_TEXT, description="Markdown")
    due_on: date | None = None
    status: Omittable[CommitteeTaskStatus] = Field(
        None, description="Ticking off sets `completed_at`, any other status clears it"
    )
    assignees: Omittable[Assignees] = Field(None, description="Replaces the people")


def assignee_values(entries: list[CommitteeTaskAssigneeInput]) -> tuple[AssigneeValues, ...]:
    """Converts the people of a request into the values of the service.

    :param entries: People as sent.
    :return: The values, in the order sent.
    """
    return tuple(
        AssigneeValues(
            Person(membership_id=entry.membership_id, name=entry.name),
            tentative=entry.tentative,
            seat_id=entry.seat_id,
        )
        for entry in entries
    )


# --- Loading ---------------------------------------------------------------------------------


def get_task(committee_task_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeTask:
    """Loads the task of the path from the group.

    :param committee_task_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The task.
    :raises HTTPException: 404 for a task of another group or of a confidential item the caller
        may not see.
    """
    try:
        return task_in_group(
            db, ctx.group, committee_task_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None


TaskByPath = Annotated[CommitteeTask, Depends(get_task)]


# --- Routes ----------------------------------------------------------------------------------


@router.get("/tasks")
def list_tasks_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    status_filter: Annotated[
        CommitteeTaskStatus | None, Query(alias="status", description="Only this status")
    ] = None,
    overdue: Annotated[
        bool, Query(description="Only open tasks whose due day lies before today")
    ] = False,
    membership_id: Annotated[
        uuid.UUID | None,
        Query(description="Only tasks of this membership, also those of the seats it holds today"),
    ] = None,
    name: Annotated[
        str | None,
        Query(
            max_length=MAX_QUERY_LENGTH,
            description="Only tasks of a person with this free-text name",
        ),
    ] = None,
    meeting_id: Annotated[
        uuid.UUID | None, Query(description="Only tasks that came out of this meeting")
    ] = None,
) -> CommitteeTaskPage:
    """Lists the tasks of the committee, by due day (those without a day last).

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param status_filter: Only this status (query parameter ``status``).
    :param overdue: Only open tasks that are overdue.
    :param membership_id: Only tasks of this membership.
    :param name: Only tasks of this free-text name.
    :param meeting_id: Only tasks of this meeting.
    :return: The tasks; those of confidential items are missing without
        ``ausschuss.vertraulich``.
    """
    found = list_tasks(
        db,
        ctx.group,
        ctx.can(CONFIDENTIAL),
        statuses=(status_filter,) if status_filter is not None else None,
        overdue=overdue,
        membership_id=membership_id,
        name=name,
        meeting_id=meeting_id,
    )
    return CommitteeTaskPage(**paging.of(tasks_out(db, ctx, paging.slice(found)), len(found)))


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task_api(
    body: CommitteeTaskInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeTaskOut:
    """Creates a task at an agenda item.

    :param body: The task.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new task, status `open`; `suggested_due` names the next meeting without a due day.
    :raises HTTPException: 404 for an item of another group or a confidential one the caller may
        not see, 409 when the minutes are closed, 422 for a value that breaks a rule, e.g. a
        member of another group.
    """
    try:
        item = item_in_group(db, ctx.group, body.item_id, can_confidential=ctx.can(CONFIDENTIAL))
        section = db.get(CommitteeSection, item.section_id)
        meeting = meeting_in_group(db, ctx.group, section.meeting_id)  # type: ignore[union-attr]
        task = create_task(
            db,
            ctx.group,
            meeting,
            TaskValues(
                title=body.title,
                note=body.note,
                due_on=body.due_on,
                item_id=item.id,
                assignees=assignee_values(body.assignees),
            ),
            ctx.user,
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return tasks_out(db, ctx, [task])[0]


@router.patch("/tasks/{committee_task_id}")
def update_task_api(
    body: CommitteeTaskPatch, ctx: ApiCommitteeWriteAccess, db: DbSession, task: TaskByPath
) -> CommitteeTaskOut:
    """Changes a task; only the fields sent change. Also possible after the minutes are closed.

    After closing, status, due day, note and people change, the title does not.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: The changed task.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. a new title after the minutes
        are closed, `null` for a field that cannot be empty or a status other than `done` for a
        task that was handed over to a project.
    """
    sent = body.model_dump(exclude_unset=True)
    try:
        lock_and_reread(db, task)  # The fields not sent stay as they are by now
        if sent.keys() - {"status"}:
            values = values_from_task(db, task)
            changes = {key: sent[key] for key in ("title", "note", "due_on") if key in sent}
            if "assignees" in sent:
                changes["assignees"] = assignee_values(body.assignees or [])
            update_task(db, ctx.group, task, replace(values, **changes))
        if "status" in sent:
            set_task_status(db, task, body.status, ctx.user)  # type: ignore[arg-type]
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return tasks_out(db, ctx, [task])[0]


@router.delete("/tasks/{committee_task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task_api(ctx: ApiCommitteeWriteAccess, db: DbSession, task: TaskByPath) -> Response:
    """Deletes a task with its people; closed minutes keep it in their snapshot.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: Empty answer.
    :raises HTTPException: 409 when the minutes of its meeting are closed.
    """
    try:
        delete_task(db, task)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class CommitteeTaskHandoverInput(RequestModel):
    """The project a task is handed to."""

    project_id: uuid.UUID = Field(description="Open project of the organisation in the group")


@router.post("/tasks/{committee_task_id}/handover")
def hand_over_task_api(
    body: CommitteeTaskHandoverInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    task: TaskByPath,
) -> CommitteeTaskOut:
    """Hands an open task over to a project of the organisation.

    The new task has one person, the first of the committee task (a seat counts as whoever holds
    it today), the same title and due day. The committee task becomes `done` and keeps the
    reference in `handover`; later changes of the new task do not come back.

    :param body: The project.
    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param task: Task from the path.
    :return: The committee task with its `handover`.
    :raises HTTPException: 403 without `organisation.schreiben`, 404 while the organisation is
        off or for a project of another group, 422 for a task that is not open, already handed
        over or of a confidential item, or a project that is finished or cancelled.
    """
    try:
        hand_over(db, ctx, task, body.project_id)
    except (HandoverUnavailable, LookupError):
        db.rollback()
        raise not_found() from None
    except HandoverForbidden:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN) from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return tasks_out(db, ctx, [task])[0]
