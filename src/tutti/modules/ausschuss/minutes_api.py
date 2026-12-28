# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for keeping and closing the minutes below ``/api/v1/g/{slug}/committee`` (#595).

``PUT /meetings/{meeting_id}/attendances``, ``POST /meetings/{meeting_id}/status`` and
``GET /meetings/{meeting_id}/checks``. The answer of ``GET /meetings/{meeting_id}/minutes`` is
built here, its route is in ``signing_api``: people asked to sign read it too (#1352). Writing the
attendance and taking a step needs ``ausschuss.schreiben``; closing and reopening needs
``ausschuss.freigeben`` as well (403 without). Reading is the read permission of the module.
Closed minutes answer 409, a value that breaks a rule 422 with a German message, an object of
another group 404. Confidential items are missing for readers without ``ausschuss.vertraulich``.
"""

import uuid
from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import ClockTime, RequestModel, ResponseModel
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    AttendanceStatus,
    CommitteeMeeting,
    CommitteeTaskStatus,
    DecisionKind,
    DecisionResult,
    ItemOutcome,
    MeetingKind,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    RELEASE,
    ApiCommitteeWriteAccess,
    refuse_assistant,
)
from tutti.modules.ausschuss.appointments_api import hhmm
from tutti.modules.ausschuss.common import (
    LOCKED_STATUSES,
    MAX_NAME,
    CommitteeError,
    Person,
    person_label,
)
from tutti.modules.ausschuss.loading import template_in_group
from tutti.modules.ausschuss.meetings_api import (
    CommitteeAttendanceOut,
    CommitteeMeetingOut,
    MeetingByPath,
    _not_found,
    _refused,
    meeting_out,
)
from tutti.modules.ausschuss.minutes import (
    MAX_ATTENDANCES,
    AttendanceEntry,
    NextMeeting,
    ReleaseRequired,
    change_status,
    checks,
    minutes,
    set_attendances,
)
from tutti.modules.ausschuss.project_links import hide_projects
from tutti.modules.ausschuss.quorum_api import CommitteeQuorumOut, CommitteeRulesOut
from tutti.modules.ausschuss.templates import default_template

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Inputs ---------------------------------------------------------------------------------


class CommitteeAttendanceEntryInput(RequestModel):
    """One person of the attendance list: a member or a free-text name (a guest)."""

    membership_id: uuid.UUID | None = Field(None, description="Member of the group")
    name: str | None = Field(
        None, max_length=MAX_NAME, description="Free-text name when there is no member"
    )
    status: AttendanceStatus = Field(
        description="`expected`, `present`, `online`, `excused`, `absent` or `guest`"
    )


class CommitteeAttendancesInput(RequestModel):
    """The whole attendance list; people left out are removed."""

    entries: list[CommitteeAttendanceEntryInput] = Field(max_length=MAX_ATTENDANCES)


class CommitteeNextMeetingInput(RequestModel):
    """The next meeting to plan while closing."""

    day: HistoricDay = Field(description="Day after the day of this meeting")
    template_id: uuid.UUID | None = Field(
        None, description="Template of the group; left out, the default template (if any)"
    )


class CommitteeStatusInput(RequestModel):
    """The wanted status of the minutes."""

    status: MeetingStatus = Field(description="`planned`, `running`, `review` or `final`")
    reason: str | None = Field(
        None,
        max_length=2000,
        description="Required when reopening: `signing` or `final` to `review`",
    )
    next_meeting: CommitteeNextMeetingInput | None = Field(
        None, description="Plan the next meeting; only when closing (`final`)"
    )


# --- Answers --------------------------------------------------------------------------------


class CommitteeCheckOut(ResponseModel):
    """A hint before closing the minutes; hints never block."""

    code: str = Field(
        description="`items_without_result`, `tasks_without_person` or `no_next_meeting`"
    )
    message: str = Field(description="Text for the hint")
    ids: list[uuid.UUID] = Field(description="Items or tasks the hint is about")


class MinutesAssemblyOut(ResponseModel):
    """Periods, publication and head counts of a general meeting (#755)."""

    notice_days: int | None = Field(description="Days before the meeting the invitation is due")
    notice_form: str | None = Field(description="How the invitation was published")
    motion_days: int | None = Field(description="Days before the meeting motions are due")
    extraordinary: bool
    published_on: date | None = Field(description="Day the invitation was published")
    voters_present: int | None = Field(description="People entitled to vote who were there")
    guests: int | None = Field(description="Guests")


class MinutesMeetingOut(ResponseModel):
    """Header of the minutes."""

    id: uuid.UUID
    title: str
    day: date
    starts_at: ClockTime | None = Field(
        serialization_alias="start_time", description="Time of day `HH:MM`"
    )
    ends_at: ClockTime | None = Field(
        serialization_alias="end_time", description="Time of day `HH:MM`"
    )
    location: str | None
    online_url: str | None
    chair: str | None = Field(description="Display name")
    minutes_by: str | None = Field(description="Display name")
    status: MeetingStatus | Literal["superseded"] = Field(
        description="Stage of the meeting; `superseded` for an older version of closed minutes"
    )
    imported: bool = Field(description="Minutes taken over from before Tutti (#603)")
    finalised_at: datetime | None = Field(description="Set once the minutes are closed")
    snapshot_sha256: str | None = Field(description="Checksum of the closed minutes")
    quorum: CommitteeQuorumOut | None = Field(
        None,
        description="Whether the committee was quorate (#754): live while the minutes are open, "
        "as of closing afterwards; `null` for taken-over minutes and minutes closed before #754",
    )
    rules: CommitteeRulesOut | None = Field(
        None,
        description="Rules of procedure of the meeting; `null` in minutes closed before #754",
    )
    kind: MeetingKind | None = Field(
        None,
        description="`committee` or `general_assembly` (#755); `null` in minutes closed before it",
    )
    assembly: MinutesAssemblyOut | None = Field(
        None, description="Periods, publication day and head counts; `null` before #755"
    )


class MinutesAttendanceOut(ResponseModel):
    """One person of the attendance list."""

    name: str | None
    membership_id: uuid.UUID | None
    status: AttendanceStatus


class MinutesItemOut(ResponseModel):
    """An agenda item with preparation and result."""

    id: uuid.UUID
    number: int = Field(description="From 1 over the items the reader sees")
    title: str
    preparation: str | None = Field(None, description="Markdown; missing in old closed minutes")
    result: str | None = Field(None, description="Markdown; missing in old closed minutes")
    outcome: ItemOutcome = Field("open", description="`open`, `done` or `deferred`")
    confidential: bool


class MinutesSectionOut(ResponseModel):
    """A rubric of the meeting with its items."""

    id: uuid.UUID
    name: str
    position: int
    blocks: list[str] = Field(default_factory=list)
    items: list[MinutesItemOut]


class MinutesCastingVoteOut(ResponseModel):
    """The deciding vote of the chair as the minutes show it."""

    used: bool
    result: DecisionResult | None = Field(
        description="`accepted` or `rejected`; `null` when not used"
    )


class MinutesDecisionOut(ResponseModel):
    """A decision of the meeting."""

    id: uuid.UUID
    item_id: uuid.UUID | None = Field(None, description="Missing in old closed minutes")
    item_number: int | None = None
    number: str | None = Field(
        description="`year-nnn` (`2026-007`), given on closing; `null` while the minutes are open"
    )
    text: str
    result: DecisionResult
    votes_yes: int | None
    votes_no: int | None
    votes_abstain: int | None
    majority: str | None = Field(
        None,
        description="`simple`, `two_thirds` or `three_quarters` (#754); `null` in minutes closed "
        "before #754",
    )
    casting_vote: MinutesCastingVoteOut | None = Field(
        None, description="Deciding vote of the chair; `null` in minutes closed before #754"
    )
    quorate: bool | None = Field(
        None,
        description="Whether the committee was quorate when the decision was noted; `null` when "
        "unknown",
    )
    kind: DecisionKind | None = Field(
        None,
        description="`general`, `discharge` or `bylaw_change` (#755); `null` in minutes closed "
        "before it",
    )
    discharge_body: str | None = Field(None, description="Body that is discharged")
    announced: bool | None = Field(
        None, description="Whether the invitation named the change of the statute"
    )
    amount: Decimal | None
    condition: str | None
    confidential: bool


class MinutesAssigneeOut(ResponseModel):
    """A person responsible for a task."""

    name: str | None
    tentative: bool


class MinutesTaskOut(ResponseModel):
    """A task of the meeting or one still open from an earlier meeting."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    item_id: uuid.UUID | None = Field(None, description="Missing in old closed minutes")
    item_number: int | None = None
    title: str
    note: str | None = Field(None, description="Missing in old closed minutes")
    due_on: date | None
    status: CommitteeTaskStatus
    completed_at: datetime | None
    assignees: list[MinutesAssigneeOut]
    confidential: bool


class MinutesAppointmentOut(ResponseModel):
    """An appointment ahead of the day of the meeting, as it was when the minutes were made."""

    id: uuid.UUID
    title: str
    host: str | None
    location: str | None
    starts_on: date
    ends_on: date | None
    starts_at: ClockTime | None = Field(serialization_alias="start_time")
    ends_at: ClockTime | None = Field(serialization_alias="end_time")
    meeting_point: str | None
    meeting_at: ClockTime | None = Field(serialization_alias="meeting_time")
    origin: AppointmentOrigin
    status: AppointmentStatus
    reply_sent: bool | None
    terms: str | None


class MinutesBirthdayOut(ResponseModel):
    """A birthday after the day of the meeting."""

    id: uuid.UUID
    name: str
    day: date
    age: int | None
    # Text, not ``MemberKind``: closed minutes keep the words of their time
    member_kind: str | None = Field(description="`active`, `supporting` or `honorary`")
    gift_amount: Decimal | None
    serenade: str | None
    visitors: str | None
    done: bool | None


class MinutesLinkOut(ResponseModel):
    """An object of another module an item links to."""

    item_id: uuid.UUID
    kind: str
    ref_id: str | None = Field(
        description="Id of the object; `null` for a reader without `organisation.lesen` (#772)"
    )
    label: str = Field(
        description="Title when the link was made, `Verknüpftes Projekt` for a reader without "
        "`organisation.lesen`"
    )
    taken_at: datetime | None = Field(description="When the state was taken over (#772)")
    status_snapshot: dict[str, Any] | None = Field(
        description="The state of the project taken over (checklists, tasks, milestones, notes, "
        "see `ProjectStandOut`), kept with the closed minutes; `null` for none or for a reader "
        "without `organisation.lesen`"
    )
    confidential: bool


class MinutesDecisionLinkOut(ResponseModel):
    """A project of the organisation a decision is linked to (#772)."""

    decision_id: uuid.UUID
    kind: str
    ref_id: str | None = Field(description="`null` for a reader without `organisation.lesen`")
    label: str = Field(
        description="Title when the link was made, `Verknüpftes Projekt` for a reader without "
        "`organisation.lesen`"
    )
    confidential: bool


class MinutesTopicOut(ResponseModel):
    """A topic of the topic store at the end of the minutes."""

    id: uuid.UUID
    title: str
    description: str | None = Field(description="Markdown")
    rubric: str | None = Field(description="Name of the rubric")
    requested_by: str | None = Field(description="Who asked for the topic")
    wanted_for: date | None = Field(description="Day or month it is wanted for")
    confidential: bool


class MinutesCandidateOut(ResponseModel):
    """A candidate of an election."""

    name: str | None = Field(description="Display name")
    votes: int | None
    elected: bool


class MinutesElectionOut(ResponseModel):
    """The result of one election of a general meeting (#755)."""

    id: uuid.UUID
    office: str = Field(description="Name of the office as the minutes show it")
    by_election: bool
    term_starts_on: date | None
    accepted: bool | None = Field(description="Whether the elected person accepted")
    adopted: bool = Field(description="Whether the result was taken over into the line-up")
    candidates: list[MinutesCandidateOut]


class CommitteeMinutesOut(ResponseModel):
    """The minutes in one piece; a closed meeting reads from its snapshot and never changes."""

    meeting: MinutesMeetingOut
    attendance: list[MinutesAttendanceOut]
    sections: list[MinutesSectionOut]
    decisions: list[MinutesDecisionOut]
    tasks: list[MinutesTaskOut]
    appointments: list[MinutesAppointmentOut]
    birthdays: list[MinutesBirthdayOut] = Field(
        description="Empty in closed minutes, except in those closed before 2026-12-23 (#1112)"
    )
    links: list[MinutesLinkOut]
    decision_links: list[MinutesDecisionLinkOut] = Field(
        default_factory=list,
        description="Projects the decisions are linked to (#772); empty in minutes closed before",
    )
    elections: list[MinutesElectionOut] = Field(
        default_factory=list,
        description="Results of the elections of a general meeting (#755); empty otherwise and in "
        "minutes closed before it",
    )
    deferred_topics: list[MinutesTopicOut] = Field(
        default_factory=list,
        description="Section `Zurückgestellt`: the topics `deferred` when the minutes were "
        "closed (live while open); empty in minutes closed before #598",
    )
    wanted_topics: list[MinutesTopicOut] = Field(
        default_factory=list,
        description="Section `Gewünschte Themen`: the topics `requested`, like `deferred_topics`",
    )


# --- Routes ---------------------------------------------------------------------------------


@router.put("/meetings/{meeting_id}/attendances")
def set_attendances_api(
    body: CommitteeAttendancesInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> list[CommitteeAttendanceOut]:
    """Replaces the attendance list: members and guests with their status; others are removed.

    :param body: The whole list.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The list as stored, in the order sent.
    :raises HTTPException: 409 when the minutes are closed, 422 for a person twice, a person
        without member or name, or a member of another group.
    """
    try:
        stored = set_attendances(
            db,
            ctx.group,
            meeting,
            [
                AttendanceEntry(Person(entry.membership_id, entry.name), entry.status)
                for entry in body.entries
            ],
        )
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return [
        CommitteeAttendanceOut(
            id=entry.id,
            membership_id=entry.membership_id,
            name=entry.name,
            display_name=person_label(db, entry.membership_id, entry.name),
            status=entry.status,
        )
        for entry in stored
    ]


@router.post("/meetings/{meeting_id}/status")
def change_status_api(
    body: CommitteeStatusInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeMeetingOut:
    """Takes the minutes to another status.

    Allowed steps: `planned` to `running` to `review` to `final`, back from `running` to
    `planned` and from `review` to `running`, and `signing` or `final` to `review` (reopen,
    `reason` required; every signature is revoked). Closing (`final`) leads to `signing` instead
    when the meeting names a person for a line to sign (chair, keeper of the minutes): the
    minutes wait for the signatures (`/signatures`) and become `final` after the last one.
    Closing and reopening need `ausschuss.freigeben`. Taken-over minutes
    (`imported`) start in `review`, never go to `planned` or `running` and are closed with
    `import-close`. Closing writes the snapshot, locks the meeting and plans `next_meeting` if
    given.

    :param body: The wanted status, the reason for reopening, the next meeting.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting with its new status.
    :raises HTTPException: 403 for closing or reopening without the right and always for a call
        through the MCP server (an assistant never closes, signs or reopens minutes), 404 for a
        template of another group, 422 for a step that does not exist, a missing reason or a next
        meeting that breaks a rule.
    """
    if body.status in LOCKED_STATUSES or meeting.status in LOCKED_STATUSES:
        refuse_assistant(ctx, _("Das Abschließen und Wiedereröffnen von Protokollen"))
    try:
        next_meeting = None
        if body.next_meeting is not None:
            template = (
                template_in_group(db, ctx.group, body.next_meeting.template_id)
                if body.next_meeting.template_id is not None
                else default_template(db, ctx.group)
            )
            next_meeting = NextMeeting(body.next_meeting.day, template)
        change_status(
            db,
            ctx.group,
            meeting,
            body.status,
            ctx.user,
            can_release=ctx.can(RELEASE),
            reason=body.reason,
            next_meeting=next_meeting,
        )
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except ReleaseRequired as error:
        db.rollback()
        raise refusal(status.HTTP_403_FORBIDDEN, error) from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    db.refresh(meeting)
    return meeting_out(db, meeting, ctx)


@router.get("/meetings/{meeting_id}/checks")
def get_checks(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> list[CommitteeCheckOut]:
    """Lists the hints before closing: items without result, tasks without person, no next meeting.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The hints that apply; empty when all is in order.
    """
    return [
        CommitteeCheckOut(code=check.code, message=check.message, ids=list(check.ids))
        for check in checks(db, meeting, ctx.can(CONFIDENTIAL))
    ]


def with_clock_times(document: dict[str, Any]) -> dict[str, Any]:
    """Writes the times of the header and the appointments as ``HH:MM``, as the API shows them.

    A snapshot keeps times with seconds (``17:00:00``) and is covered by the checksum, so the
    seconds go only in the answer. Header and appointments are copied, the snapshot of the
    meeting stays as it is.

    :param document: The document of ``minutes`` or ``document_of_snapshot``.
    :return: The document with the times shortened.
    """

    def shortened(values: dict[str, Any], *keys: str) -> dict[str, Any]:
        """Copies a dict of the document with the times under ``keys`` shortened."""
        return {**values, **{key: hhmm(values.get(key)) for key in keys}}

    return {
        **document,
        "meeting": shortened(document["meeting"], "starts_at", "ends_at"),
        "appointments": [
            shortened(entry, "starts_at", "ends_at", "meeting_at")
            for entry in document["appointments"]
        ],
    }


def minutes_out(
    db: Session,
    meeting: CommitteeMeeting,
    can_confidential: bool,
    *,
    for_sync: bool = False,
    can_see_projects: bool = False,
    hidden: Collection[uuid.UUID] | None = None,
) -> CommitteeMinutesOut:
    """Puts the minutes of a meeting into the answer of the API, for the route and the sync (#601).

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :param for_sync: ``True`` for the offline sync: birthdays (data of third persons) stay online
        and come empty. The topics at the end are checked against today by ``minutes`` for every
        reader (#795). The links to projects travel (#772), redacted like in the route.
    :param can_see_projects: Whether the reader may see into the organisation
        (``organisation.lesen``); without it linked projects keep no title, id or state (#772).
    :param hidden: See ``minutes``; the sync reads it once for all minutes of a page.
    :return: Header, attendance, sections with numbered items, decisions, tasks and the rest.
    """
    document = with_clock_times(minutes(db, meeting, can_confidential, hidden))
    header = document["meeting"]
    header.setdefault("online_url", None)
    if not can_see_projects:
        hide_projects(document)
    if for_sync:
        document["birthdays"] = []
    return CommitteeMinutesOut.model_validate(document)
