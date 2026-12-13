# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the start page of the committee shows: what is coming up (#600).

``overview`` gathers, in a few queries, the next meeting with its agenda, the member's own open
tasks, the overdue tasks of the committee, invitations nobody decided on, the birthdays up to the
next meeting, the latest closed minutes and the minutes that are still being worked on. The page
(``routes.py``) and the API (``overview_api.py``) show this one result.

Confidentiality: everything is read through ``visibility.py`` with the right of the reader. Without
``ausschuss.vertraulich`` a confidential item is not on the agenda, not counted and not numbered,
and its tasks and decisions are neither listed nor counted. The member's own tasks are the one
case the module shows a confidential task to the person responsible (``personal.py``); here they
are filtered like everything else, the page "Für mich" still lists them.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import (
    AppointmentOrigin,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTask,
    Group,
    ItemOutcome,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL
from tutti.modules.ausschuss.appointments import UNDECIDED, list_appointments
from tutti.modules.ausschuss.birthdays import FALLBACK_SPAN, list_birthdays
from tutti.modules.ausschuss.personal import my_open_tasks
from tutti.modules.ausschuss.tasks import (
    ACTIVE_STATUSES,
    OwnTask,
    assignees_of,
    list_tasks,
    task_counts,
)
from tutti.modules.ausschuss.visibility import (
    task_query,
    topic_counts,
    visible_decisions,
    visible_items,
    visible_tasks,
)

# Most tasks of one list on the start page; the totals tell how many there are
LIST_LIMIT = 10
# Minutes that are being worked on: the meeting runs, is under review or waits for signatures
DRAFT_STATUSES = (MeetingStatus.RUNNING, MeetingStatus.REVIEW, MeetingStatus.SIGNING)


@dataclass(frozen=True)
class AgendaItem:
    """An item of the agenda of the next meeting.

    :param id: The item.
    :param number: Number among the items the reader sees, from 1.
    :param title: Title of the item.
    :param confidential: Whether it is confidential (only readers with the right see it at all).
    :param outcome: Whether it is open, done or postponed.
    """

    id: uuid.UUID
    number: int
    title: str
    confidential: bool
    outcome: ItemOutcome


@dataclass(frozen=True)
class AgendaSection:
    """A rubric of the next meeting with the items the reader sees.

    :param id: The section.
    :param rubric_id: The rubric it was made from, if it still exists.
    :param name: Name of the section.
    :param items: The visible items in order.
    """

    id: uuid.UUID
    rubric_id: uuid.UUID | None
    name: str
    items: tuple[AgendaItem, ...]


@dataclass(frozen=True)
class NextMeeting:
    """The next meeting with its agenda.

    :param meeting: The meeting.
    :param sections: Its sections in order, also those without a visible item.
    :param items: Number of items the reader sees.
    """

    meeting: CommitteeMeeting
    sections: tuple[AgendaSection, ...]
    items: int


@dataclass(frozen=True)
class OverdueTask:
    """A task of the committee past its due day.

    :param task: The task.
    :param meeting_day: Day of the meeting it came out of.
    :param assignees: Names of the people responsible, as the task list shows them.
    """

    task: CommitteeTask
    meeting_day: date
    assignees: tuple[str, ...]


@dataclass(frozen=True)
class ClosedMinutes:
    """The latest closed minutes.

    :param meeting: The meeting, status ``final``.
    :param items: Agenda items the reader sees.
    :param decisions: Decisions the reader sees.
    :param tasks: Tasks the reader sees.
    """

    meeting: CommitteeMeeting
    items: int
    decisions: int
    tasks: int


@dataclass(frozen=True)
class Overview:
    """The start page of the committee.

    :param next_meeting: The meeting running now or the next planned one, ``None`` without.
    :param own_tasks: The member's own open tasks, the next due first, at most ``LIST_LIMIT``.
    :param own_total: How many own open tasks there are.
    :param overdue_tasks: Overdue tasks of the committee, the longest overdue first, at most
        ``LIST_LIMIT``.
    :param overdue_total: How many overdue tasks the reader sees.
    :param open_total: How many open tasks (also those not yet due) the reader sees.
    :param invitations: Invitations without a decision whose date has not passed.
    :param birthdays: Birthdays from today up to and including the day of the next meeting
        (``FALLBACK_SPAN`` ahead without one or when the running one lies in the past).
    :param birthdays_until: Last day of that stretch.
    :param last_minutes: The latest closed minutes, ``None`` before the first.
    :param drafts: Minutes still being worked on, other than the next meeting, newest first.
    :param topics_requested: Topics submitted and not yet put on an agenda.
    """

    next_meeting: NextMeeting | None
    own_tasks: tuple[OwnTask, ...]
    own_total: int
    overdue_tasks: tuple[OverdueTask, ...]
    overdue_total: int
    open_total: int
    invitations: tuple[CommitteeAppointment, ...]
    birthdays: tuple[CommitteeBirthday, ...]
    birthdays_until: date
    last_minutes: ClosedMinutes | None
    drafts: tuple[CommitteeMeeting, ...]
    topics_requested: int


def find_next_meeting(db: Session, group: Group) -> CommitteeMeeting | None:
    """Finds the meeting that is running, else the next planned one.

    :param db: Database session.
    :param group: The group.
    :return: A running meeting (the oldest), else the planned meeting nearest to today or later;
        ``None`` without either. Meetings called off never count, nor do taken-over minutes
        (#603).
    """
    running = db.scalar(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status == MeetingStatus.RUNNING,
            CommitteeMeeting.imported.is_(False),
        )
        .order_by(CommitteeMeeting.day, CommitteeMeeting.created_at, CommitteeMeeting.id)
        .limit(1)
    )
    if running is not None:
        return running
    return db.scalar(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status == MeetingStatus.PLANNED,
            CommitteeMeeting.imported.is_(False),
            CommitteeMeeting.day >= today(),
        )
        .order_by(CommitteeMeeting.day, CommitteeMeeting.created_at, CommitteeMeeting.id)
        .limit(1)
    )


def _agenda(db: Session, meeting: CommitteeMeeting, can_confidential: bool) -> NextMeeting:
    """Reads the agenda of a meeting as a reader sees it.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The meeting with its sections and visible items.
    """
    items = visible_items(db, meeting, can_confidential)
    numbers = {item.id: number for number, item in enumerate(items, start=1)}
    sections = db.scalars(
        select(CommitteeSection)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position, CommitteeSection.id)
    )
    return NextMeeting(
        meeting=meeting,
        sections=tuple(
            AgendaSection(
                id=section.id,
                rubric_id=section.rubric_id,
                name=section.name,
                items=tuple(
                    AgendaItem(
                        id=item.id,
                        number=numbers[item.id],
                        title=item.title,
                        confidential=item.confidential,
                        outcome=item.outcome,
                    )
                    for item in items
                    if item.section_id == section.id
                ),
            )
            for section in sections
        ),
        items=len(items),
    )


def _own_visible(
    db: Session, ctx: GroupContext, can_confidential: bool
) -> tuple[list[OwnTask], int]:
    """Lists the member's own open tasks the reader may see on the start page.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The first ``LIST_LIMIT`` tasks and the number of all of them; empty without
        membership. A task of a confidential item is left out without the right.
    """
    own = my_open_tasks(db, ctx)
    if not own:
        return [], 0
    allowed = set(
        db.scalars(
            task_query(ctx.group, can_confidential)
            .with_only_columns(CommitteeTask.id, maintain_column_froms=True)
            .where(CommitteeTask.id.in_([task.id for task in own]))
        )
    )
    shown = [task for task in own if task.id in allowed]
    return shown[:LIST_LIMIT], len(shown)


def _overdue(db: Session, group: Group, can_confidential: bool) -> list[OverdueTask]:
    """Lists the overdue tasks of the committee, the longest overdue first.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The first ``LIST_LIMIT`` of them.
    """
    tasks = [
        task
        for task in list_tasks(db, group, can_confidential, statuses=ACTIVE_STATUSES, overdue=True)
    ][:LIST_LIMIT]
    people = assignees_of(db, tasks)
    days = {
        meeting.id: meeting.day
        for meeting in db.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.id.in_({task.meeting_id for task in tasks})
            )
        )
    }
    return [
        OverdueTask(
            task=task,
            meeting_day=days[task.meeting_id],
            assignees=tuple(person.label for person in people[task.id] if person.label),
        )
        for task in tasks
    ]


def _last_minutes(db: Session, group: Group, can_confidential: bool) -> ClosedMinutes | None:
    """Reads the latest closed minutes with the numbers a reader sees.

    "Latest" is the latest day of a meeting, not the latest closing: minutes taken over later for
    an old day (#603) do not displace the real last minutes.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The minutes, ``None`` before the first meeting was closed.
    """
    meeting = db.scalar(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id, CommitteeMeeting.status == MeetingStatus.FINAL
        )
        .order_by(
            CommitteeMeeting.day.desc(),
            CommitteeMeeting.created_at.desc(),
            CommitteeMeeting.id.desc(),
        )
        .limit(1)
    )
    if meeting is None:
        return None
    return ClosedMinutes(
        meeting=meeting,
        items=len(visible_items(db, meeting, can_confidential)),
        decisions=len(visible_decisions(db, meeting, can_confidential)),
        tasks=len(visible_tasks(db, meeting, can_confidential)),
    )


def overview(db: Session, ctx: GroupContext) -> Overview:
    """Gathers the start page of the committee for a reader.

    :param db: Database session.
    :param ctx: Group context of the request; the registry has checked the module and the read
        permission.
    :return: What is coming up, as the reader may see it.
    """
    group = ctx.group
    can_confidential = ctx.can(CONFIDENTIAL)
    now = today()
    coming = find_next_meeting(db, group)
    # A running meeting may lie in the past; its day must not empty the birthday stretch
    until = coming.day if coming is not None and coming.day >= now else now + FALLBACK_SPAN
    own, own_total = _own_visible(db, ctx, can_confidential)
    counts = task_counts(db, group, can_confidential)
    # Taken-over minutes (#603) wait in ``review`` for somebody to close them; they are no draft
    # of a meeting this committee holds, so they stay out of the list
    drafts = select(CommitteeMeeting).where(
        CommitteeMeeting.group_id == group.id,
        CommitteeMeeting.status.in_(DRAFT_STATUSES),
        CommitteeMeeting.imported.is_(False),
    )
    if coming is not None:
        drafts = drafts.where(CommitteeMeeting.id != coming.id)
    return Overview(
        next_meeting=_agenda(db, coming, can_confidential) if coming is not None else None,
        own_tasks=tuple(own),
        own_total=own_total,
        overdue_tasks=tuple(_overdue(db, group, can_confidential)),
        overdue_total=counts.overdue,
        open_total=counts.open,
        invitations=tuple(
            appointment
            for appointment in list_appointments(db, group, first=now)
            if appointment.origin == AppointmentOrigin.INVITATION
            and appointment.status in UNDECIDED
        ),
        birthdays=tuple(list_birthdays(db, group, first=now, last=until)),
        birthdays_until=until,
        last_minutes=_last_minutes(db, group, can_confidential),
        drafts=tuple(
            db.scalars(
                drafts.order_by(
                    CommitteeMeeting.day.desc(),
                    CommitteeMeeting.created_at.desc(),
                    CommitteeMeeting.id.desc(),
                )
            )
        ),
        topics_requested=topic_counts(db, group, can_confidential).get(TopicStatus.REQUESTED, 0),
    )
