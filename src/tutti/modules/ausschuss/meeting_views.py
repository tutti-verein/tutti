# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the meeting pages of the committee (#594): the list and the page of one meeting.

``meeting_routes`` keeps the routes and forms, this file collects what the templates show so the
routes stay short. Everything a reader sees is filtered here through ``visibility``: items
flagged confidential are missing for a reader without ``ausschuss.vertraulich``, in the lists, in
the counts and in the numbers (decision of the issue).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, RELEASE, TEMPLATES, WRITE
from tutti.modules.ausschuss.agenda import carry_over_candidates, previous_meeting
from tutti.modules.ausschuss.appointment_views import BlockView, block_view
from tutti.modules.ausschuss.common import LOCKED_STATUSES, person_label
from tutti.modules.ausschuss.meetings import OWN_ATTENDANCE, keeps_minutes, may_answer
from tutti.modules.ausschuss.responsibles import effective_responsibles_of
from tutti.modules.ausschuss.rubrics import rubrics_of
from tutti.modules.ausschuss.templates import default_template, templates_of
from tutti.modules.ausschuss.visibility import (
    item_counts,
    item_numbers,
    visible_items,
    visible_topic_ids,
)

# Statuses in which the agenda can be changed in the pages: not cancelled, not closed
EDITABLE_STATUSES = (MeetingStatus.PLANNED, MeetingStatus.RUNNING, MeetingStatus.REVIEW)


@dataclass(frozen=True)
class MeetingRow:
    """A meeting in the list.

    :param meeting: The meeting.
    :param items: Number of agenda items the reader sees.
    """

    meeting: CommitteeMeeting
    items: int


@dataclass(frozen=True)
class MeetingList:
    """What the list page shows.

    :param upcoming: Meetings from today on, soonest first.
    :param past: Past meetings by year, newest year first, newest meeting first within a year.
    :param total: Number of meetings shown.
    """

    upcoming: list[MeetingRow]
    past: list[tuple[int, list[MeetingRow]]]
    total: int


def parse_status_filter(value: str) -> MeetingStatus | None:
    """Reads the status filter of the list.

    :param value: Query value, empty for all.
    :return: The status, ``None`` for all or an unknown value.
    """
    try:
        return MeetingStatus(value)
    except ValueError:
        return None


def meeting_list(
    db: Session, ctx: GroupContext, status: MeetingStatus | None, on: date | None = None
) -> MeetingList:
    """Lists the meetings of the group: upcoming ones first, past ones grouped by year.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param status: Only meetings in this status, ``None`` for all.
    :param on: Day that counts as today; defaults to the clock.
    :return: The meetings with the number of items the reader sees.
    """
    current = on or today()
    query = select(CommitteeMeeting).where(CommitteeMeeting.group_id == ctx.group.id)
    if status is not None:
        query = query.where(CommitteeMeeting.status == status)
    meetings = list(db.scalars(query.order_by(CommitteeMeeting.day, CommitteeMeeting.id)))
    counts = item_counts(db, ctx.group, ctx.can(CONFIDENTIAL))
    rows = [MeetingRow(meeting, counts.get(meeting.id, 0)) for meeting in meetings]
    upcoming = [row for row in rows if row.meeting.day >= current]
    past: list[tuple[int, list[MeetingRow]]] = []
    for row in reversed([row for row in rows if row.meeting.day < current]):
        if not past or past[-1][0] != row.meeting.day.year:
            past.append((row.meeting.day.year, []))
        past[-1][1].append(row)
    return MeetingList(upcoming, past, len(rows))


@dataclass(frozen=True)
class AgendaItem:
    """An agenda item with the number the reader sees.

    :param item: The item.
    :param number: Number among the items the reader sees, from 1.
    """

    item: CommitteeItem
    number: int


@dataclass(frozen=True)
class AgendaSection:
    """A rubric of the meeting with the items the reader sees.

    :param section: The section.
    :param items: Its items in order.
    :param removable: Whether the section holds no item at all, confidential ones included; only
        then the page offers to remove it, so the button never hints at confidential items.
    """

    section: CommitteeSection
    items: list[AgendaItem]
    removable: bool = False


@dataclass(frozen=True)
class AttendanceRow:
    """A person on the attendance list.

    :param entry: The list entry.
    :param label: Name of the person.
    :param mine: Whether the entry is the one of the reader.
    """

    entry: CommitteeAttendance
    label: str
    mine: bool


@dataclass
class MeetingPage:
    """Everything the page of a meeting shows besides the meeting itself.

    :param sections: Rubrics with their items in order.
    :param attendance: The attendance list in order of entry.
    :param own: The entry of the reader, ``None`` when they are not on the list.
    :param can_answer: Whether the reader may say whether they come.
    :param editable: Whether the reader may change the agenda.
    :param candidates: Open items of the meeting before that can be taken over.
    :param previous: The meeting before, ``None`` for the first one.
    :param rubrics: Rubrics a section can be added from (not archived, not yet in the meeting).
    :param can_release: Whether the reader may delete the meeting and nothing keeps it
        (``meetings.keeps_minutes``).
    :param can_templates: Whether the reader may save the meeting as a template.
    :param item_total: Number of items the reader sees.
    :param candidate_sections: Names of the sections the candidates come from by item id.
    :param blocks: What the building blocks of the sections show (#596).
    :param topic_ids: Topics of the store the reader sees that items of the meeting refer to, for
        the link from an item to its topic (#598).
    :param responsibles: Names of the people responsible for the topic of an item, by item id
        (#946); items without a visible topic or without responsibles are missing.
    """

    sections: list[AgendaSection]
    attendance: list[AttendanceRow]
    own: CommitteeAttendance | None
    can_answer: bool
    editable: bool
    candidates: list[CommitteeItem] = field(default_factory=list)
    previous: CommitteeMeeting | None = None
    rubrics: list = field(default_factory=list)
    can_release: bool = False
    can_templates: bool = False
    item_total: int = 0
    candidate_sections: dict[uuid.UUID, str] = field(default_factory=dict)
    blocks: BlockView = field(default_factory=BlockView)
    topic_ids: set[uuid.UUID] = field(default_factory=set)
    responsibles: dict[uuid.UUID, list[str]] = field(default_factory=dict)


def item_responsibles(
    db: Session, items: Sequence[CommitteeItem], topic_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Reads who is responsible for the topic behind each item (#946).

    :param db: Database session.
    :param items: The items the reader sees.
    :param topic_ids: Topics the reader may see; items of other topics get nobody listed.
    :return: Names by item id, in the order of the responsibles; items without any are left out.
    """
    wanted = {item.topic_id for item in items if item.topic_id in topic_ids}
    if not wanted:
        return {}
    topics = list(db.scalars(select(CommitteeTopic).where(CommitteeTopic.id.in_(wanted))))
    effective = effective_responsibles_of(db, topics)
    return {
        item.id: [each.name for each in effective[item.topic_id]]
        for item in items
        if item.topic_id in effective and effective[item.topic_id]
    }


def meeting_page(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> MeetingPage:
    """Collects the data of the page of one meeting for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :return: The data; confidential items are left out for a reader without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    items = visible_items(db, meeting, can_confidential)
    numbers = item_numbers(db, meeting, can_confidential)
    topic_ids = visible_topic_ids(
        db, ctx.group, [item.topic_id for item in items if item.topic_id], can_confidential
    )
    sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    filled = set(
        db.scalars(
            select(CommitteeItem.section_id).where(
                CommitteeItem.section_id.in_([section.id for section in sections])
            )
        )
    )
    agenda = [
        AgendaSection(
            section,
            [AgendaItem(item, numbers[item.id]) for item in items if item.section_id == section.id],
            section.id not in filled,
        )
        for section in sections
    ]
    own_membership = ctx.membership.id if ctx.is_member else None
    attendance = [
        AttendanceRow(
            entry,
            person_label(db, entry.membership_id, entry.name) or "",
            own_membership is not None and entry.membership_id == own_membership,
        )
        for entry in db.scalars(
            select(CommitteeAttendance)
            .where(CommitteeAttendance.meeting_id == meeting.id)
            .order_by(CommitteeAttendance.created_at, CommitteeAttendance.id)
        )
    ]
    own = next((row.entry for row in attendance if row.mine), None)
    editable = ctx.can(WRITE) and meeting.status in EDITABLE_STATUSES
    page = MeetingPage(
        sections=agenda,
        attendance=attendance,
        own=own,
        can_answer=ctx.is_member
        and meeting.status in (MeetingStatus.PLANNED, MeetingStatus.RUNNING)
        and may_answer(db, meeting, ctx.membership),
        editable=editable,
        previous=previous_meeting(db, meeting),
        can_release=ctx.can(RELEASE)
        and meeting.status not in LOCKED_STATUSES
        and not keeps_minutes(db, meeting),
        can_templates=ctx.can(TEMPLATES),
        item_total=len(items),
        topic_ids=topic_ids,
        responsibles=item_responsibles(db, items, topic_ids),
        blocks=block_view(
            db,
            ctx,
            meeting,
            {block for section in sections for block in section.blocks},
            meeting.snapshot if meeting.status in LOCKED_STATUSES and meeting.snapshot else None,
        ),
    )
    if editable:
        page.candidates = carry_over_candidates(db, meeting, can_confidential=can_confidential)
        page.candidate_sections = {
            section.id: section.name
            for section in db.scalars(
                select(CommitteeSection).where(
                    CommitteeSection.id.in_([item.section_id for item in page.candidates])
                )
            )
        }
        used = {section.rubric_id for section in sections}
        page.rubrics = [
            rubric
            for rubric in rubrics_of(db, ctx.group, include_archived=False)
            if rubric.id not in used
        ]
    return page


def new_meeting_choices(db: Session, ctx: GroupContext) -> tuple[list, uuid.UUID | None]:
    """Lists the templates for the dialog "Neue Sitzung".

    :param db: Database session.
    :param ctx: Group context.
    :return: The templates (the default first) and the id of the default one, ``None`` without.
    """
    default = default_template(db, ctx.group)
    return templates_of(db, ctx.group), default.id if default else None


# Answers a person gives for themselves, in the order of the buttons
OWN_CHOICES = OWN_ATTENDANCE
# Statuses in which the person counts as coming, for the summary
COMING = (AttendanceStatus.PRESENT, AttendanceStatus.ONLINE)
