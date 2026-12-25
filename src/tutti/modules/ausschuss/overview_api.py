# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route ``GET /api/v1/g/{slug}/committee/overview`` of the committee (#600).

What the start page shows: the next meeting with its agenda, the caller's own open tasks, the
overdue tasks of the committee, invitations without a decision, the birthdays up to the next
meeting, the latest closed minutes and the minutes still being worked on. Reading needs the read
permission of the module (checked by the registry; 403 without, 404 for a group with the module
off and for outsiders). Without ``ausschuss.vertraulich`` nothing confidential is listed or
counted: not an agenda item, not its tasks and decisions, in no list and in no total.
"""

import uuid
from datetime import date

from fastapi import APIRouter
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.models import CommitteeTaskStatus, ItemOutcome
from tutti.modules.ausschuss.access import CONFIDENTIAL
from tutti.modules.ausschuss.appointments_api import (
    BlockAppointmentOut,
    BlockBirthdayOut,
    block_appointment_out,
    block_birthday_out,
)
from tutti.modules.ausschuss.meetings_api import CommitteeMeetingSummaryOut, _summary
from tutti.modules.ausschuss.mine_api import CommitteeMyTaskOut, my_task_out
from tutti.modules.ausschuss.overview import (
    AgendaItem,
    AgendaSection,
    ClosedMinutes,
    NextMeeting,
    OverdueTask,
    overview,
)
from tutti.modules.ausschuss.snapshot import appointment_entry, birthday_entry
from tutti.modules.ausschuss.visibility import item_counts

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


class CommitteeOverviewItemOut(ResponseModel):
    """An item of the agenda of the next meeting."""

    id: uuid.UUID
    number: int = Field(description="Number among the items the caller sees, from 1")
    title: str
    confidential: bool
    outcome: ItemOutcome = Field(description="`open`, `done` or `deferred`")


class CommitteeOverviewSectionOut(ResponseModel):
    """A rubric of the next meeting with the items the caller sees."""

    id: uuid.UUID
    rubric_id: uuid.UUID | None
    name: str
    items: list[CommitteeOverviewItemOut]


class CommitteeNextMeetingOut(ResponseModel):
    """The next meeting with its agenda."""

    meeting: CommitteeMeetingSummaryOut
    sections: list[CommitteeOverviewSectionOut] = Field(
        description="All sections in order, also those without an item the caller sees"
    )


class CommitteeOverdueTaskOut(ResponseModel):
    """A task of the committee past its due day."""

    id: uuid.UUID
    title: str
    due_on: date
    meeting_id: uuid.UUID
    meeting_day: date = Field(description="Day of the meeting it came out of")
    status: CommitteeTaskStatus = Field(description="`open` or `in_progress`")
    assignees: list[str] = Field(description="Names of the people responsible")


class CommitteeClosedMinutesOut(ResponseModel):
    """The latest closed minutes."""

    meeting: CommitteeMeetingSummaryOut
    decisions: int = Field(description="Decisions the caller sees")
    tasks: int = Field(description="Tasks the caller sees")


class CommitteeOverviewOut(ResponseModel):
    """The start page of the committee."""

    next_meeting: CommitteeNextMeetingOut | None = Field(
        description="The meeting running now, else the next planned one; `null` without"
    )
    own_tasks: list[CommitteeMyTaskOut] = Field(
        description="The caller's own open tasks, the next due first, at most 10; empty without "
        "membership"
    )
    own_total: int = Field(description="Number of the caller's own open tasks")
    overdue_tasks: list[CommitteeOverdueTaskOut] = Field(
        description="Overdue tasks of the committee, the longest overdue first, at most 10"
    )
    overdue_total: int = Field(description="Number of overdue tasks the caller sees")
    open_total: int = Field(description="Number of open tasks the caller sees, overdue included")
    invitations: list[BlockAppointmentOut] = Field(
        description="Invitations without a decision (`open` or `polling`) whose date has not passed"
    )
    birthdays: list[BlockBirthdayOut] = Field(
        description="Birthdays from today to the day of the next meeting, included"
    )
    birthdays_until: date = Field(
        description="Last day of that stretch: the day of the next meeting, six weeks from today "
        "without one"
    )
    last_minutes: CommitteeClosedMinutesOut | None = Field(
        description="The latest meeting with status `final`; `null` before the first"
    )
    drafts: list[CommitteeMeetingSummaryOut] = Field(
        description="Other meetings that are `running`, in `review` or `signing`, newest first"
    )
    topics_requested: int = Field(
        description="Topics submitted and not yet put on an agenda, as the caller sees them"
    )


def _item_out(item: AgendaItem) -> CommitteeOverviewItemOut:
    """Converts an item of the agenda.

    :param item: The item.
    :return: The answer.
    """
    return CommitteeOverviewItemOut(
        id=item.id,
        number=item.number,
        title=item.title,
        confidential=item.confidential,
        outcome=item.outcome,
    )


def _section_out(section: AgendaSection) -> CommitteeOverviewSectionOut:
    """Converts a section of the agenda.

    :param section: The section.
    :return: The answer.
    """
    return CommitteeOverviewSectionOut(
        id=section.id,
        rubric_id=section.rubric_id,
        name=section.name,
        items=[_item_out(item) for item in section.items],
    )


def _next_out(entry: NextMeeting) -> CommitteeNextMeetingOut:
    """Converts the next meeting.

    :param entry: The meeting with its agenda.
    :return: The answer.
    """
    return CommitteeNextMeetingOut(
        meeting=CommitteeMeetingSummaryOut(**_summary(entry.meeting, entry.items)),
        sections=[_section_out(section) for section in entry.sections],
    )


def _overdue_out(entry: OverdueTask) -> CommitteeOverdueTaskOut:
    """Converts an overdue task.

    :param entry: The task with the day of its meeting and its people.
    :return: The answer.
    """
    task = entry.task
    return CommitteeOverdueTaskOut(
        id=task.id,
        title=task.title,
        due_on=task.due_on,  # type: ignore[arg-type]
        meeting_id=task.meeting_id,
        meeting_day=entry.meeting_day,
        status=task.status,
        assignees=list(entry.assignees),
    )


def _closed_out(entry: ClosedMinutes) -> CommitteeClosedMinutesOut:
    """Converts the latest closed minutes.

    :param entry: The meeting with the numbers the caller sees.
    :return: The answer.
    """
    return CommitteeClosedMinutesOut(
        meeting=CommitteeMeetingSummaryOut(**_summary(entry.meeting, entry.items)),
        decisions=entry.decisions,
        tasks=entry.tasks,
    )


@router.get("/overview", response_model=CommitteeOverviewOut)
def committee_overview(ctx: ApiGroupAccess, db: DbSession) -> CommitteeOverviewOut:
    """Gives what is coming up in the committee.

    :param ctx: Group context of the request; the registry has checked module and permission.
    :param db: Database session of the request.
    :return: The overview; confidential items, their tasks and decisions are missing for a
        caller without ``ausschuss.vertraulich``, in the lists and in the totals.
    """
    page = overview(db, ctx)
    counts = item_counts(db, ctx.group, ctx.can(CONFIDENTIAL))
    return CommitteeOverviewOut(
        next_meeting=_next_out(page.next_meeting) if page.next_meeting else None,
        own_tasks=[my_task_out(task) for task in page.own_tasks],
        own_total=page.own_total,
        overdue_tasks=[_overdue_out(entry) for entry in page.overdue_tasks],
        overdue_total=page.overdue_total,
        open_total=page.open_total,
        invitations=[
            block_appointment_out(appointment_entry(appointment))
            for appointment in page.invitations
        ],
        birthdays=[block_birthday_out(birthday_entry(birthday)) for birthday in page.birthdays],
        birthdays_until=page.birthdays_until,
        last_minutes=_closed_out(page.last_minutes) if page.last_minutes else None,
        drafts=[
            CommitteeMeetingSummaryOut(**_summary(meeting, counts.get(meeting.id, 0)))
            for meeting in page.drafts
        ],
        topics_requested=page.topics_requested,
    )
