# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync of the committee at ``/api/v1/g/{slug}/committee/sync`` (#601).

The app keeps meetings with their sections and attendance, topics, agenda items, decisions,
tasks, the list of documents, appointments, the readable versions of the regulations and the
closed minutes of a group offline and asks only for what changed since its cursor (``sync.py``).
Documents come as metadata only: the app loads a
file on demand through ``file_url`` of the document (``documents_api``). Closed minutes (status
``signing`` or ``final``) come as a whole, in the form of ``GET .../meetings/{id}/minutes`` and
read from the snapshot taken on closing, so the app shows them without further calls.

The versions of the regulations (#800, ``bylaw_versions``) come with their outline of sections and
paragraphs in the form of the regulations API (``bylaws_api``), the title and kind of their
regulation, and only while they are in force or superseded; drafts and adopted versions stay
online. A version that leaves these statuses or is deleted, with its regulation, comes as
``deleted``. They need ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen`` (the
sync itself needs ``ausschuss.lesen``); the decision that adopted a version is named only while it
is public.

Confidential objects never travel, not even for a caller with ``ausschuss.vertraulich``: items
and topics flagged confidential and the decisions, tasks and documents of such an item are left
out, and so are the confidential entries of the closed minutes (``visibility.visible_snapshot``).
An item that becomes confidential comes as ``deleted`` for everybody, one that becomes public again
as a change. Birthdays (data of third persons) and the history stay online: the minutes of the
sync carry ``birthdays`` empty. The links of items and decisions to projects of the organisation
(#772) travel with them (``links``, also ``links`` and ``decision_links`` of the closed minutes):
an item or decision is renumbered when a link is made, removed or its state taken over, and a
caller without ``organisation.lesen`` gets only "Verknüpftes Projekt", no title, project or kept
state, as in the other answers. The name of a project is the one at the last change of the item
or decision; a renamed project shows its new name with the next change. The topics at the
end of the minutes (``deferred_topics``, ``wanted_topics``) are cut to those that are public today.

Objects come as plain rows: figures the pages compute (numbers of agenda items, overdue, the day
to suggest for a task, hints on appointments) the app derives from the rows it holds. Names of
people (``display_name``, ``label``) are those at the time of the last change of the object; a
member who left is covered (the object is renumbered), a renamed member or a new holder of a seat
is not, the app learns it with the next full sync. Reading needs ``ausschuss.lesen`` (the module
registry checks it and answers 404 while the module is off); a member who loses it gets 403 and
the app deletes what it holds. Writing stays online with the usual routes.
"""

import uuid
from datetime import date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.db import DbSession
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    AttendanceStatus,
    BylawKind,
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    DecisionKind,
    DecisionResult,
    Group,
    ItemOutcome,
    Majority,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import can_read_bylaws
from tutti.modules.ausschuss.assembly_rules import assembly_rules_of
from tutti.modules.ausschuss.assembly_rules_api import AssemblyRulesOut, assembly_rules_out
from tutti.modules.ausschuss.bylaws_api import (
    CommitteeBylawParagraphOut,
    CommitteeBylawSectionOut,
    CommitteeBylawVersionDetailOut,
)
from tutti.modules.ausschuss.common import label_from, membership_names
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.decisions_api import CommitteeCastingVoteOut
from tutti.modules.ausschuss.documents_api import CommitteeDocumentOut, document_out
from tutti.modules.ausschuss.events import (
    APPOINTMENT,
    BYLAW_VERSION,
    DECISION,
    DOCUMENT,
    ITEM,
    MEETING,
    SYNC_KINDS,
    TASK,
    TOPIC,
)
from tutti.modules.ausschuss.meetings_api import CommitteePersonOut
from tutti.modules.ausschuss.minutes_api import CommitteeMinutesOut, minutes_out
from tutti.modules.ausschuss.project_links import (
    decision_links,
    item_links,
    views,
    visible_provider,
)
from tutti.modules.ausschuss.project_links_out import CommitteeProjectLinkOut, link_out
from tutti.modules.ausschuss.quorum import rules_of
from tutti.modules.ausschuss.quorum_api import CommitteeRulesOut, rules_out
from tutti.modules.ausschuss.sync import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CursorExpiredError,
    changes_since,
    purge_deleted,
)
from tutti.modules.ausschuss.tasks_api import CommitteeTaskAssigneeOut
from tutti.modules.ausschuss.topics_api import CommitteeTopicOut, topics_out
from tutti.modules.ausschuss.visibility import public_only

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])

# Code in the error body that tells the app to start a full sync, as for the planning
CURSOR_EXPIRED = "cursor_expired"
SyncKind = Literal[
    "meeting", "topic", "item", "decision", "task", "document", "appointment", "bylaw_version"
]
# Statuses of a meeting whose minutes travel with it
CLOSED = (MeetingStatus.SIGNING, MeetingStatus.FINAL)


class SyncSectionOut(BaseModel):
    """A rubric inside a meeting, with the name it had when the meeting was made."""

    id: uuid.UUID
    rubric_id: uuid.UUID | None
    name: str
    position: int = Field(description="Place in the order, counted from 0")
    blocks: list[str] = Field(
        description="Building blocks: `appointments`, `birthdays`; the app fills the first from "
        "the appointments it holds, birthdays stay online"
    )


class SyncAttendanceOut(BaseModel):
    """How a person is expected at or took part in a meeting."""

    id: uuid.UUID
    membership_id: uuid.UUID | None
    name: str | None
    display_name: str | None = Field(description="Name of the member or the free text")
    status: AttendanceStatus = Field(
        description="`expected`, `present`, `online`, `excused`, `absent` or `guest`"
    )


class SyncMeetingOut(BaseModel):
    """A meeting with its sections and attendance; its items come as entries of their own."""

    id: uuid.UUID
    title: str
    day: date
    starts_at: str | None = Field(description="Time of day `HH:MM`")
    ends_at: str | None = Field(description="Time of day `HH:MM`")
    location: str | None
    online_url: str | None
    status: MeetingStatus = Field(
        description="`planned`, `running`, `review`, `signing`, `final` or `cancelled`; "
        "`minutes` come along while it is `signing` or `final`"
    )
    previous_meeting_id: uuid.UUID | None
    chair: CommitteePersonOut | None
    minutes_by: CommitteePersonOut | None
    finalised_at: datetime | None = Field(description="When the minutes were closed")
    rules: CommitteeRulesOut = Field(
        description="Rules of procedure of the meeting (#754); the quorum is counted by the app "
        "from the attendance, or read from `minutes.meeting.quorum` of closed minutes"
    )
    assembly: AssemblyRulesOut = Field(description="Kind and rules of a general meeting (#755)")
    published_on: date | None = Field(description="Day the invitation was published (#755)")
    voters_present: int | None = Field(description="People entitled to vote who were there (#755)")
    guests: int | None = Field(description="Guests (#755)")
    sections: list[SyncSectionOut]
    attendance: list[SyncAttendanceOut]
    created_at: datetime
    updated_at: datetime


class SyncItemOut(BaseModel):
    """An agenda item that is not confidential."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    section_id: uuid.UUID
    topic_id: uuid.UUID | None = Field(
        description="Topic it deals with; a topic the app does not hold (confidential) is ignored"
    )
    position: int = Field(
        description="Place in its section from 0; with the position of the section the order of "
        "the agenda, its number is the place among the items the app holds, from 1"
    )
    title: str
    preparation: str | None = Field(description="Markdown written before the meeting")
    result: str | None = Field(description="Markdown added in the meeting")
    outcome: ItemOutcome = Field(description="`open`, `done` or `deferred`")
    version: int = Field(description="Counts every change; send it back with a change")
    links: list[CommitteeProjectLinkOut] = Field(
        description="Projects of the organisation the item is linked to (#772), with the state "
        "taken over; without `organisation.lesen` only `Verknüpftes Projekt`"
    )
    created_at: datetime
    updated_at: datetime


class SyncDecisionOut(BaseModel):
    """A decision of a meeting, not of a confidential item."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    item_id: uuid.UUID | None
    year: int = Field(description="Year of the meeting")
    number: str | None = Field(description="`2026-007`, given on closing; `null` before")
    text: str
    result: DecisionResult = Field(description="`accepted` or `rejected`")
    votes_yes: int | None
    votes_no: int | None
    votes_abstain: int | None
    majority: Majority = Field(description="`simple`, `two_thirds` or `three_quarters` (#754)")
    casting_vote: CommitteeCastingVoteOut = Field(
        description="Deciding vote of the chair on a tie (#754)"
    )
    quorate: bool | None = Field(
        description="Whether the committee was quorate when the decision was noted; `null` when "
        "unknown (#754)"
    )
    kind: DecisionKind = Field(description="`general`, `discharge` or `bylaw_change` (#755)")
    discharge_body: str | None = Field(description="Body that is discharged (#755)")
    announced: bool = Field(description="Named in the invitation of the general meeting (#755)")
    amount: str | None = Field(description="Euros, e.g. `349.90`")
    condition: str | None
    replaced_by_id: uuid.UUID | None = Field(
        description="The later decision that replaces it; `null` when that one is confidential. "
        "What a decision replaces the app finds by this field on the others"
    )
    links: list[CommitteeProjectLinkOut] = Field(
        description="Projects of the organisation the decision is linked to (#772); without "
        "`organisation.lesen` only `Verknüpftes Projekt`"
    )
    created_at: datetime
    updated_at: datetime


class SyncTaskHandoverOut(BaseModel):
    """Where a task was handed over to; the title lies in the other module."""

    kind: str = Field(description="Kind of the new task, `organisation.task`")
    id: uuid.UUID = Field(description="Id of the new task in its module")


class CommitteeSyncTaskOut(BaseModel):
    """A task that came out of a meeting, not of a confidential item."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    item_id: uuid.UUID | None
    title: str
    note: str | None = Field(description="Markdown")
    due_on: date | None
    status: CommitteeTaskStatus = Field(description="`open`, `in_progress`, `done` or `dropped`")
    completed_at: datetime | None
    assignees: list[CommitteeTaskAssigneeOut]
    handover: SyncTaskHandoverOut | None = Field(
        description="Set when the task was handed over to a project (then it is `done`)"
    )
    created_at: datetime
    updated_at: datetime


class SyncAppointmentOut(BaseModel):
    """An appointment or invitation, without the figures the pages compute."""

    id: uuid.UUID
    title: str
    host: str | None
    location: str | None
    starts_on: date
    ends_on: date | None
    starts_at: str | None = Field(description="Time of day `HH:MM`")
    ends_at: str | None = Field(description="Time of day `HH:MM`")
    meeting_point: str | None
    meeting_at: str | None = Field(description="Time of day `HH:MM`")
    origin: AppointmentOrigin = Field(description="`own` or `invitation`")
    status: AppointmentStatus = Field(
        description="`open`, `polling`, `accepted`, `declined` or `cancelled`"
    )
    reply_sent: bool
    terms: str | None = Field(description="Markdown")
    note: str | None = Field(description="Markdown")
    link_kind: str | None = Field(description="Module object it belongs to, `organisation.project`")
    link_id: uuid.UUID | None = Field(description="Id of that object in its module")
    created_at: datetime
    updated_at: datetime


class SyncBylawVersionOut(CommitteeBylawVersionDetailOut):
    """A version of a regulation that is in force or superseded, with its outline (#800).

    The fields and the outline are those of ``GET .../bylaws/{id}/versions/{id}``; the title and
    kind of the regulation come along so the app needs no second object.
    """

    bylaw_kind: BylawKind = Field(
        description="`statute`, `procedure`, `youth`, `fees` or `other`; of the regulation"
    )
    bylaw_title: str = Field(description="Title of the regulation, e.g. `Satzung`")
    bylaw_sort: int = Field(description="Place of the regulation in the list")


class CommitteeDeletedOut(BaseModel):
    """An object of the committee that was deleted, or that the app may no longer keep."""

    kind: SyncKind
    id: uuid.UUID


class CommitteeChangesOut(BaseModel):
    """One page of changes of the committee since a cursor."""

    cursor: str = Field(description="Opaque cursor for the next call, store it after applying")
    has_more: bool = Field(description="Another page follows, call again with `cursor` at once")
    full: bool = Field(
        description="This answer belongs to a full sync: after the last page drop every object "
        "the full sync did not list"
    )
    meetings: list[SyncMeetingOut]
    topics: list[CommitteeTopicOut] = Field(description="Topics that are not confidential")
    items: list[SyncItemOut]
    decisions: list[SyncDecisionOut]
    tasks: list[CommitteeSyncTaskOut]
    documents: list[CommitteeDocumentOut] = Field(
        description="Documents, photos and links as metadata, files by their `file_url`"
    )
    appointments: list[SyncAppointmentOut]
    bylaw_versions: list[SyncBylawVersionOut] = Field(
        description="Versions of the regulations that are `in_force` or `superseded`, with their "
        "outline; the same for every reader of the regulations. One that leaves these statuses "
        "comes as `deleted`"
    )
    minutes: list[CommitteeMinutesOut] = Field(
        description="The closed minutes of the meetings of `meetings` that are `signing` or "
        "`final`, without confidential entries, with `birthdays` empty and the "
        "topics at the end limited to those that are public today. A meeting that is no "
        "longer closed (minutes "
        "reopened) comes without; the app drops the minutes it holds then"
    )
    deleted: list[CommitteeDeletedOut] = Field(
        description="Gone since the cursor, or confidential now; a deleted meeting takes its "
        "sections, attendance, items, decisions, tasks, documents and minutes along, an item "
        "that became confidential comes with its decisions, tasks and documents one by one; a "
        "deleted regulation comes as one `bylaw_version` per version it had in force or "
        "superseded"
    )


def _rows[T](db: Session, group: Group, table: type[T], ids: list[uuid.UUID]) -> list[T]:
    """Loads rows of one kind by id, restricted to the group and not confidential, in the order
    of the ids.

    :param db: Database session.
    :param group: Group of the request.
    :param table: Model of the kind.
    :param ids: Ids listed by the sync.
    :return: Rows in the order of ``ids``; an id the group does not have (deleted between listing
        and loading) or that became confidential meanwhile is missing, the caller reports it as
        deleted.
    """
    if not ids:
        return []
    query = public_only(
        select(table).where(table.id.in_(ids), table.group_id == group.id),  # type: ignore[attr-defined]
        table,
    )
    found = {row.id: row for row in db.scalars(query)}  # type: ignore[attr-defined]
    return [found[each] for each in ids if each in found]


def _hhmm(value: time | None) -> str | None:
    """Writes a time of day as ``HH:MM``.

    :param value: The time, or none.
    :return: The text, ``None`` without a time.
    """
    return value.strftime("%H:%M") if value else None


def _meetings_out(db: Session, meetings: list[CommitteeMeeting]) -> list[SyncMeetingOut]:
    """Converts meetings with their sections and attendance, with one query for each.

    :param db: Database session.
    :param meetings: The meetings, in the order to answer.
    :return: The answers.
    """
    if not meetings:
        return []
    ids = [meeting.id for meeting in meetings]
    sections: dict[uuid.UUID, list[CommitteeSection]] = {}
    for section in db.scalars(
        select(CommitteeSection)
        .where(CommitteeSection.meeting_id.in_(ids))
        .order_by(CommitteeSection.position, CommitteeSection.id)
    ):
        sections.setdefault(section.meeting_id, []).append(section)
    attendances: dict[uuid.UUID, list[CommitteeAttendance]] = {}
    for entry in db.scalars(
        select(CommitteeAttendance)
        .where(CommitteeAttendance.meeting_id.in_(ids))
        .order_by(CommitteeAttendance.created_at, CommitteeAttendance.id)
    ):
        attendances.setdefault(entry.meeting_id, []).append(entry)
    names = membership_names(
        db,
        [
            *(meeting.chair_membership_id for meeting in meetings),
            *(meeting.minutes_by_membership_id for meeting in meetings),
            *(entry.membership_id for group in attendances.values() for entry in group),
        ],
    )

    def person(membership_id: uuid.UUID | None, name: str | None) -> CommitteePersonOut | None:
        """Converts a chair or minute taker.

        :param membership_id: Member, or none.
        :param name: Free-text name, or none.
        :return: The person, ``None`` when nobody is set.
        """
        if membership_id is None and name is None:
            return None
        return CommitteePersonOut(
            membership_id=membership_id,
            name=name,
            display_name=label_from(names, membership_id, name),
        )

    return [
        SyncMeetingOut(
            id=meeting.id,
            title=meeting.title,
            day=meeting.day,
            starts_at=_hhmm(meeting.starts_at),
            ends_at=_hhmm(meeting.ends_at),
            location=meeting.location,
            online_url=meeting.online_url,
            status=meeting.status,
            previous_meeting_id=meeting.previous_meeting_id,
            chair=person(meeting.chair_membership_id, meeting.chair_name),
            minutes_by=person(meeting.minutes_by_membership_id, meeting.minutes_by_name),
            finalised_at=meeting.finalised_at,
            rules=rules_out(rules_of(meeting)),
            assembly=assembly_rules_out(assembly_rules_of(meeting)),
            published_on=meeting.published_on,
            voters_present=meeting.voters_present,
            guests=meeting.guests,
            sections=[
                SyncSectionOut(
                    id=section.id,
                    rubric_id=section.rubric_id,
                    name=section.name,
                    position=section.position,
                    blocks=list(section.blocks),
                )
                for section in sections.get(meeting.id, [])
            ],
            attendance=[
                SyncAttendanceOut(
                    id=entry.id,
                    membership_id=entry.membership_id,
                    name=entry.name,
                    display_name=label_from(names, entry.membership_id, entry.name),
                    status=entry.status,
                )
                for entry in attendances.get(meeting.id, [])
            ],
            created_at=meeting.created_at,
            updated_at=meeting.updated_at,
        )
        for meeting in meetings
    ]


def _items_out(db: Session, ctx: GroupContext, items: list[CommitteeItem]) -> list[SyncItemOut]:
    """Converts items, looking up the meeting of their sections with one query.

    :param db: Database session.
    :param ctx: Group context of the request: ``organisation.lesen`` decides what the links show.
    :param items: The items, in the order to answer.
    :return: The answers.
    """
    section_ids = {item.section_id for item in items}
    meetings = {
        section_id: meeting_id
        for section_id, meeting_id in db.execute(
            select(CommitteeSection.id, CommitteeSection.meeting_id).where(
                CommitteeSection.id.in_(section_ids)
            )
        )
    }
    links_of = item_links(db, items)
    shown = {
        view.link.id: link_out(view)
        for view in views(db, ctx, [link for links in links_of.values() for link in links])
    }
    return [
        SyncItemOut(
            id=item.id,
            meeting_id=meetings[item.section_id],
            section_id=item.section_id,
            topic_id=item.topic_id,
            position=item.position,
            title=item.title,
            preparation=item.preparation,
            result=item.result,
            outcome=item.outcome,
            version=item.version,
            links=[shown[link.id] for link in links_of.get(item.id, [])],
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
        for item in items
    ]


def _decisions_out(
    db: Session, ctx: GroupContext, decisions: list[CommitteeDecision]
) -> list[SyncDecisionOut]:
    """Converts decisions; a replacement that is confidential is not named.

    :param db: Database session.
    :param ctx: Group context of the request: the group, and ``organisation.lesen`` for the links.
    :param decisions: The decisions, in the order to answer.
    :return: The answers.
    """
    group = ctx.group
    later = {each.replaced_by_id for each in decisions if each.replaced_by_id is not None}
    links_of = decision_links(db, decisions)
    shown = {
        view.link.id: link_out(view)
        for view in views(db, ctx, [link for links in links_of.values() for link in links])
    }
    public = (
        set(
            db.scalars(
                public_only(
                    select(CommitteeDecision.id).where(
                        CommitteeDecision.group_id == group.id, CommitteeDecision.id.in_(later)
                    ),
                    CommitteeDecision,
                )
            )
        )
        if later
        else set()
    )
    return [
        SyncDecisionOut(
            id=decision.id,
            meeting_id=decision.meeting_id,
            item_id=decision.item_id,
            year=decision.year,
            number=decision_number(decision),
            text=decision.text,
            result=decision.result,
            votes_yes=decision.votes_yes,
            votes_no=decision.votes_no,
            votes_abstain=decision.votes_abstain,
            majority=decision.majority,
            casting_vote=CommitteeCastingVoteOut(
                used=decision.casting_vote_used, result=decision.casting_vote_for
            ),
            quorate=decision.quorate_at_decision,
            kind=decision.kind,
            discharge_body=decision.discharge_body,
            announced=decision.announced,
            amount=None if decision.amount is None else f"{decision.amount:.2f}",
            condition=decision.condition,
            replaced_by_id=decision.replaced_by_id if decision.replaced_by_id in public else None,
            links=[shown[link.id] for link in links_of.get(decision.id, [])],
            created_at=decision.created_at,
            updated_at=decision.updated_at,
        )
        for decision in decisions
    ]


def _seat_label_from(names: dict[uuid.UUID, str], seat: CommitteeSeat) -> str:
    """Names a seat like ``common.seat_label``, from names collected beforehand.

    :param names: Result of ``membership_names`` that holds the holder of the seat.
    :param seat: The seat.
    :return: Function and holder, else the nickname, else the holder; never empty.
    """
    holder = label_from(names, seat.membership_id, seat.name)
    if seat.function:
        return f"{seat.function} ({holder})" if holder else seat.function
    return seat.short_name or holder or str(seat.id)


def _tasks_out(db: Session, tasks: list[CommitteeTask]) -> list[CommitteeSyncTaskOut]:
    """Converts tasks with their people, with one query for the people, one for the names and
    one for the seats.

    :param db: Database session.
    :param tasks: The tasks, in the order to answer.
    :return: The answers.
    """
    people: dict[uuid.UUID, list[CommitteeTaskAssignee]] = {}
    if tasks:
        for person in db.scalars(
            select(CommitteeTaskAssignee)
            .where(CommitteeTaskAssignee.task_id.in_([task.id for task in tasks]))
            .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
        ):
            people.setdefault(person.task_id, []).append(person)
    everyone = [person for group in people.values() for person in group]
    seat_ids = {person.seat_id for person in everyone if person.seat_id is not None}
    seat_rows = (
        list(db.scalars(select(CommitteeSeat).where(CommitteeSeat.id.in_(seat_ids))))
        if seat_ids
        else []
    )
    # One query names the members and the holders of the seats together
    names = membership_names(
        db,
        [
            *(person.membership_id for person in everyone),
            *(seat.membership_id for seat in seat_rows),
        ],
    )
    seats = {seat.id: _seat_label_from(names, seat) for seat in seat_rows}
    return [
        CommitteeSyncTaskOut(
            id=task.id,
            meeting_id=task.meeting_id,
            item_id=task.item_id,
            title=task.title,
            note=task.note,
            due_on=task.due_on,
            status=task.status,
            completed_at=task.completed_at,
            assignees=[
                CommitteeTaskAssigneeOut(
                    label=(
                        seats.get(person.seat_id)
                        if person.seat_id is not None
                        else label_from(names, person.membership_id, person.name)
                    ),
                    tentative=person.tentative,
                    membership_id=person.membership_id,
                    seat_id=person.seat_id,
                    name=person.name,
                )
                for person in people.get(task.id, [])
            ],
            handover=(
                SyncTaskHandoverOut(kind=task.handover_kind, id=task.handover_id)
                if task.handover_kind is not None and task.handover_id is not None
                else None
            ),
            created_at=task.created_at,
            updated_at=task.updated_at,
        )
        for task in tasks
    ]


def _appointment_out(appointment: CommitteeAppointment) -> SyncAppointmentOut:
    """Converts an appointment.

    :param appointment: The appointment.
    :return: The answer.
    """
    return SyncAppointmentOut(
        id=appointment.id,
        title=appointment.title,
        host=appointment.host,
        location=appointment.location,
        starts_on=appointment.starts_on,
        ends_on=appointment.ends_on,
        starts_at=_hhmm(appointment.starts_at),
        ends_at=_hhmm(appointment.ends_at),
        meeting_point=appointment.meeting_point,
        meeting_at=_hhmm(appointment.meeting_at),
        origin=appointment.origin,
        status=appointment.status,
        reply_sent=appointment.reply_sent,
        terms=appointment.terms,
        note=appointment.note,
        link_kind=appointment.link_kind,
        link_id=appointment.link_id,
        created_at=appointment.created_at,
        updated_at=appointment.updated_at,
    )


def _bylaw_versions_out(
    db: Session, group: Group, versions: list[CommitteeBylawVersion]
) -> list[SyncBylawVersionOut]:
    """Converts versions of regulations with their outline, with one query each for the
    regulations, sections, paragraphs and the decisions.

    :param db: Database session.
    :param group: Group of the request.
    :param versions: The versions, in the order to answer.
    :return: The answers; the decision is named only while it is public.
    """
    if not versions:
        return []
    bylaws_by_id = {
        bylaw.id: bylaw
        for bylaw in db.scalars(
            select(CommitteeBylaw).where(
                CommitteeBylaw.id.in_({version.bylaw_id for version in versions})
            )
        )
    }
    sections: dict[uuid.UUID, list[CommitteeBylawSection]] = {}
    for section in db.scalars(
        select(CommitteeBylawSection)
        .where(CommitteeBylawSection.version_id.in_([version.id for version in versions]))
        .order_by(CommitteeBylawSection.sort, CommitteeBylawSection.number)
    ):
        sections.setdefault(section.version_id, []).append(section)
    paragraphs: dict[uuid.UUID, list[CommitteeBylawParagraph]] = {}
    section_ids = [section.id for each in sections.values() for section in each]
    if section_ids:
        for paragraph in db.scalars(
            select(CommitteeBylawParagraph)
            .where(CommitteeBylawParagraph.section_id.in_(section_ids))
            .order_by(CommitteeBylawParagraph.section_id, CommitteeBylawParagraph.sort)
        ):
            paragraphs.setdefault(paragraph.section_id, []).append(paragraph)
    named = {version.decision_id for version in versions if version.decision_id is not None}
    public = (
        set(
            db.scalars(
                public_only(
                    select(CommitteeDecision.id).where(
                        CommitteeDecision.group_id == group.id, CommitteeDecision.id.in_(named)
                    ),
                    CommitteeDecision,
                )
            )
        )
        if named
        else set()
    )
    return [
        SyncBylawVersionOut(
            id=version.id,
            bylaw_id=version.bylaw_id,
            status=version.status,
            label=version.label,
            adopted_on=version.adopted_on,
            adopted_by=version.adopted_by,
            in_force_from=version.in_force_from,
            decision_id=version.decision_id if version.decision_id in public else None,
            based_on_id=version.based_on_id,
            created_at=version.created_at,
            updated_at=version.updated_at,
            sections=[
                CommitteeBylawSectionOut(
                    number=section.number,
                    heading=section.heading,
                    paragraphs=[
                        CommitteeBylawParagraphOut(number=each.number, text=each.text)
                        for each in paragraphs.get(section.id, [])
                    ],
                )
                for section in sections.get(version.id, [])
            ],
            bylaw_kind=bylaws_by_id[version.bylaw_id].kind,
            bylaw_title=bylaws_by_id[version.bylaw_id].title,
            bylaw_sort=bylaws_by_id[version.bylaw_id].sort,
        )
        for version in versions
    ]


@router.get("/sync")
def list_committee_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Annotated[str | None, Query(description="Cursor of the previous answer")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> CommitteeChangesOut:
    """Lists objects of the committee changed, new or gone since the cursor, oldest change first.

    :param ctx: Group context with ``ausschuss.lesen``, which includes the right to read the
        regulations; ``with_bylaws`` of ``changes_since`` therefore only guards today.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (objects of all kinds and deletions together; the closed
        minutes of the meetings on the page come on top).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old, damaged or
        from before a change of rights.
    """
    purge_deleted(db, ctx.group)
    db.commit()
    try:
        page = changes_since(db, ctx.group, since, limit, with_bylaws=can_read_bylaws(ctx))
    except CursorExpiredError as error:
        raise HTTPException(
            status.HTTP_410_GONE,
            {
                "code": CURSOR_EXPIRED,
                "message": "Der Stand ist zu alt. Bitte alles neu abgleichen.",
            },
        ) from error
    loaded = {
        kind: _rows(db, ctx.group, table, page.changed.get(kind, []))
        for kind, table in SYNC_KINDS.items()
    }
    # A row listed but gone meanwhile (deleted between listing and loading) is gone for the app
    present = {kind: {row.id for row in rows} for kind, rows in loaded.items()}
    gone = [
        (kind, object_id)
        for kind, ids in page.changed.items()
        for object_id in ids
        if object_id not in present[kind]
    ]
    meetings: list[CommitteeMeeting] = loaded[MEETING]
    return CommitteeChangesOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        meetings=_meetings_out(db, meetings),
        topics=topics_out(db, loaded[TOPIC]),
        items=_items_out(db, ctx, loaded[ITEM]),
        decisions=_decisions_out(db, ctx, loaded[DECISION]),
        tasks=_tasks_out(db, loaded[TASK]),
        documents=[document_out(ctx, document) for document in loaded[DOCUMENT]],
        appointments=[_appointment_out(each) for each in loaded[APPOINTMENT]],
        bylaw_versions=_bylaw_versions_out(db, ctx.group, loaded[BYLAW_VERSION]),
        minutes=[
            minutes_out(
                db,
                meeting,
                False,
                for_sync=True,
                can_see_projects=visible_provider(ctx) is not None,
            )
            for meeting in meetings
            if meeting.status in CLOSED and meeting.snapshot
        ],
        deleted=[
            CommitteeDeletedOut(kind=kind, id=object_id)
            for kind, object_id in [*page.deleted, *gone]
        ],
    )
