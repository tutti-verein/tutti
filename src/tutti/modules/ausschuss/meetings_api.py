# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for meetings and their agenda below ``/api/v1/g/{slug}/committee`` (#594).

``GET|POST /meetings``, ``GET|PATCH|DELETE /meetings/{meeting_id}``,
``POST /meetings/{meeting_id}/items``, ``PATCH|DELETE /items/{committee_item_id}`` (with
``version``), ``PUT /meetings/{meeting_id}/order``, ``GET|POST /meetings/{meeting_id}/carry-over``,
``PUT /meetings/{meeting_id}/attendance/me``, ``POST /meetings/{meeting_id}/cancel`` and
``/reinstate`` and ``POST /meetings/{meeting_id}/save-as-template``.

Reading needs the read permission of the module (checked by the registry), planning
``ausschuss.schreiben``, deleting a meeting ``ausschuss.freigeben``, saving a template and changing
the rules of a meeting (#1449) ``ausschuss.vorlagen`` (403 without). Confidential items are
missing for readers without ``ausschuss.vertraulich``: they are not listed, not counted, not
numbered, and their ids answer 404; marking an item confidential needs the right as well (403). An
object of another group answers 404, a value that breaks a rule 422 with a German message, closed
minutes, a newer version of an item and the rules of a meeting that is not planned 409.
"""

import uuid
from collections.abc import Mapping, Set
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, ApiMemberAccess, GroupContext, refuse_assistant
from tutti.api.errors import ApiError, ErrorDetail, refusal
from tutti.api.models import ClockTime, Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.clock import today
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.input_limits import MAX_IDS
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    ItemOutcome,
    MeetingKind,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    TEMPLATES,
    WRITE,
    ApiCommitteeMeetingAccess,
    ApiCommitteeReleaseAccess,
    ApiCommitteeTemplatesAccess,
    ApiCommitteeWriteAccess,
)
from tutti.modules.ausschuss.agenda import carry_over, carry_over_candidates, order_meeting
from tutti.modules.ausschuss.api import unprocessable
from tutti.modules.ausschuss.appointments_api import (
    BlockAppointmentOut,
    BlockBirthdayOut,
    block_appointment_out,
    block_birthday_out,
)
from tutti.modules.ausschuss.assembly import AssemblyDetails, details_of, timeline, update_assembly
from tutti.modules.ausschuss.assembly_rules import AssemblyRules, assembly_rules_of
from tutti.modules.ausschuss.assembly_rules_api import (
    ASSEMBLY_NAMES,
    AssemblyRulesInput,
    MeetingAssemblyOut,
    meeting_assembly_out,
    merged_assembly,
)
from tutti.modules.ausschuss.common import (
    MAX_HEADS,
    MAX_NAME,
    MAX_TEXT,
    CastingVoteUsed,
    CommitteeError,
    ItemConflict,
    MeetingLocked,
    MinutesKept,
    Person,
    RulesFixed,
    person_label,
    writable_meeting,
)
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.items import ItemValues, create_item, delete_item, update_item
from tutti.modules.ausschuss.loading import (
    item_in_group,
    meeting_in_group,
    section_in_group,
    template_in_group,
)
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    add_section,
    cancel_meeting,
    create_meeting,
    delete_meeting,
    delete_section,
    plan_meeting,
    reinstate_meeting,
    set_own_attendance,
    update_meeting,
    update_rules,
)
from tutti.modules.ausschuss.project_links import item_links, views
from tutti.modules.ausschuss.project_links_out import CommitteeProjectLinkOut, link_out
from tutti.modules.ausschuss.quorum import quorum_of, rules_for, rules_of
from tutti.modules.ausschuss.quorum_api import (
    RULES_NAMES,
    CommitteeQuorumOut,
    CommitteeRulesInput,
    CommitteeRulesOut,
    meeting_quorum_out,
    merged_rules,
    rules_out,
)
from tutti.modules.ausschuss.setup_api import CommitteeTemplateOut, template_out
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS, block_content
from tutti.modules.ausschuss.templates import default_template, template_from_meeting
from tutti.modules.ausschuss.visibility import item_counts, item_numbers, visible_items

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers and inputs ---------------------------------------------------------------------


class CommitteePersonOut(ResponseModel):
    """A person of the minutes: a member of the group or a free-text name."""

    membership_id: uuid.UUID | None = Field(description="Member of the group, `null` for a name")
    name: str | None = Field(description="Free-text name, `null` for a member")
    display_name: str | None = Field(description="Name of the member or the free text")


class CommitteeSectionInput(RequestModel):
    """A rubric to add to the agenda of a meeting."""

    rubric_id: uuid.UUID | None = Field(
        None, description="Rubric of the group whose name is copied; wins over `name`"
    )
    name: str | None = Field(
        None, max_length=MAX_NAME, description="Name of a rubric of its own, when there is none"
    )


class CommitteeItemOut(ResponseModel):
    """An agenda item."""

    id: uuid.UUID
    section_id: uuid.UUID
    topic_id: uuid.UUID | None = Field(description="Topic of the topic store it deals with")
    number: int = Field(
        description="Number among the items the caller sees, from 1; the order of the agenda"
    )
    title: str
    preparation: str | None = Field(description="Markdown written before the meeting")
    result: str | None = Field(description="Markdown added in the meeting")
    confidential: bool
    outcome: ItemOutcome = Field(description="`open`, `done` or `deferred`")
    version: int = Field(description="Counts every change; send it back with a change")
    links: list[CommitteeProjectLinkOut] = Field(
        default_factory=list,
        description="Projects of the organisation the item is linked to (#772), with the state "
        "taken over; without `organisation.lesen` only `Verknüpftes Projekt`. Only meeting and "
        "single-item reads fill it, answers that create an item or sync leave it empty",
    )
    created_at: datetime
    updated_at: datetime


class CommitteeSectionOut(ResponseModel):
    """A rubric inside a meeting with its items."""

    id: uuid.UUID
    rubric_id: uuid.UUID | None
    name: str
    position: int = Field(description="Place in the order, counted from 0")
    blocks: list[str] = Field(description="Building blocks: `appointments`, `birthdays`")
    appointments: list[BlockAppointmentOut] = Field(
        description="Content of the block `appointments`: the dates ahead (accepted, from the "
        "day of the meeting) and every invitation without a decision; empty without the block. "
        "A closed meeting shows the state when it was closed"
    )
    birthdays: list[BlockBirthdayOut] = Field(
        description="Content of the block `birthdays`: from the day of the meeting until the next "
        "meeting (six weeks without one); empty without the block and once the minutes are closed"
    )
    items: list[CommitteeItemOut] = Field(description="The items the caller sees, in order")


class CommitteeAttendanceOut(ResponseModel):
    """How a person is expected at or took part in a meeting."""

    id: uuid.UUID
    membership_id: uuid.UUID | None
    name: str | None
    display_name: str | None
    status: AttendanceStatus = Field(
        description="`expected`, `present`, `online`, `excused`, `absent` or `guest`"
    )


class CommitteeMeetingSummaryOut(ResponseModel):
    """A meeting in the list."""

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
    status: MeetingStatus = Field(
        description="`planned`, `running`, `review`, `signing`, `final` or `cancelled`"
    )
    imported: bool = Field(
        description="Minutes taken over from before Tutti (#603), closed with `import-close`"
    )
    kind: MeetingKind = Field(description="`committee` or `general_assembly` (#755)")
    published_on: date | None = Field(
        description="Day the invitation of a general meeting was published (#755)"
    )
    voters_present: int | None = Field(
        description="People entitled to vote who were at a general meeting (#755)"
    )
    guests: int | None = Field(description="Guests of a general meeting, optional (#755)")
    items: int = Field(description="Agenda items the caller sees")
    created_at: datetime
    updated_at: datetime


class CommitteeMeetingPage(PageOut[CommitteeMeetingSummaryOut]):
    """One page of the meetings."""


class CommitteeMeetingOut(CommitteeMeetingSummaryOut):
    """A meeting with its sections, items and attendance."""

    template_id: uuid.UUID | None
    previous_meeting_id: uuid.UUID | None
    chair: CommitteePersonOut | None
    minutes_by: CommitteePersonOut | None
    rules: CommitteeRulesOut = Field(
        description="Rules of procedure copied from the template when the meeting was made (#754); "
        "they can be changed while the meeting is planned (#1449)"
    )
    quorum: CommitteeQuorumOut | None = Field(
        description="Whether the committee is quorate, live from the line-up and the attendance; "
        "closed minutes keep the quorum of the day they were closed. `null` for taken-over "
        "minutes and minutes closed before #754"
    )
    assembly: MeetingAssemblyOut | None = Field(
        description="Kind and rules of a general meeting (#755) with its timeline: the latest "
        "day to publish the invitation, the end of the period for motions and warnings. `null` "
        "for a sitting of the committee"
    )
    sections: list[CommitteeSectionOut]
    attendance: list[CommitteeAttendanceOut]


# People counted at a meeting; the service checks the bound (#1233)
HeadCount = Annotated[int, Shown(maximum=MAX_HEADS)]


class CommitteeMeetingInput(RequestModel):
    """A new meeting; what is left out comes from the template."""

    day: HistoricDay
    title: str | None = Field(None, max_length=MAX_NAME, description="Default: title of template")
    template_id: uuid.UUID | None = Field(
        None, description="Template of the group; left out, the default template (if any)"
    )
    starts_at: ClockTime | None = Field(
        None, alias="start_time", description="`HH:MM`, on a quarter of an hour"
    )
    ends_at: ClockTime | None = Field(
        None, alias="end_time", description="`HH:MM`, on a quarter of an hour"
    )
    location: str | None = Field(None, max_length=MAX_NAME)
    online_url: str | None = Field(None, max_length=500)
    chair_membership_id: uuid.UUID | None = None
    chair_name: str | None = Field(None, max_length=MAX_NAME)
    minutes_by_membership_id: uuid.UUID | None = None
    minutes_by_name: str | None = Field(None, max_length=MAX_NAME)
    imported: bool = Field(
        False,
        description="Minutes taken over from before Tutti (#603): the day may not lie ahead, no "
        "attendance is expected, the default template is not applied (`template_id` still is) and "
        "a person closes the meeting with `POST /meetings/{meeting_id}/import-close`",
    )
    assembly: AssemblyRulesInput | None = Field(
        None,
        description="Kind and rules of a general meeting (#755) on top of the ones of the "
        "template; fields left out stay as the template has them",
    )
    published_on: HistoricDay | None = Field(None, description="Day the invitation was published")
    voters_present: HeadCount | None = Field(None, ge=0)
    guests: HeadCount | None = Field(None, ge=0)


class CommitteeMeetingPatch(RequestModel):
    """Changes to a meeting; only the fields sent change (`day` moves it)."""

    day: Omittable[HistoricDay] = None
    title: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    starts_at: ClockTime | None = Field(
        None, alias="start_time", description="`HH:MM`, on a quarter of an hour"
    )
    ends_at: ClockTime | None = Field(
        None, alias="end_time", description="`HH:MM`, on a quarter of an hour"
    )
    location: str | None = Field(None, max_length=MAX_NAME)
    online_url: str | None = Field(None, max_length=500)
    chair_membership_id: uuid.UUID | None = None
    chair_name: str | None = Field(None, max_length=MAX_NAME)
    minutes_by_membership_id: uuid.UUID | None = None
    minutes_by_name: str | None = Field(None, max_length=MAX_NAME)
    assembly: Omittable[AssemblyRulesInput] = Field(
        None, description="Kind and rules of a general meeting (#755); only the fields sent change"
    )
    published_on: HistoricDay | None = Field(
        None,
        description="Day the invitation was published (#755); setting it marks the changes of the "
        "statute on the agenda as announced, `null` takes the day back",
    )
    voters_present: HeadCount | None = Field(
        None, ge=0, description="People entitled to vote who were there (#755)"
    )
    guests: HeadCount | None = Field(None, ge=0, description="Guests (#755)")
    rules: Omittable[CommitteeRulesInput] = Field(
        None,
        description="Rules of procedure of a meeting in `planned` (#1449), needs "
        "`ausschuss.vorlagen`; only the fields sent change",
    )


class CommitteeItemInput(RequestModel):
    """A new agenda item."""

    section_id: uuid.UUID = Field(description="Section of the meeting it goes into, at the end")
    title: str = Field(min_length=1, max_length=MAX_NAME)
    preparation: str | None = Field(
        None, max_length=MAX_TEXT, description="Markdown; left out, the preset of the template"
    )
    confidential: bool = Field(False, description="Needs `ausschuss.vertraulich`")


class CommitteeItemPatch(RequestModel):
    """Changes to an item; only the fields sent change."""

    version: SeenNumber = Field(description="Version the caller saw; another one answers 409")
    title: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    preparation: str | None = Field(None, max_length=MAX_TEXT)
    result: str | None = Field(None, max_length=MAX_TEXT)
    outcome: Omittable[ItemOutcome] = Field(
        None,
        description=("`open`, `done` or `deferred`; `deferred` puts the item into the topic store"),
    )
    confidential: Omittable[bool] = Field(None, description="Needs `ausschuss.vertraulich`")


class CommitteeItemConflictDetail(ErrorDetail):
    """What an app needs to put both versions side by side."""

    current: CommitteeItemOut = Field(description="The item as it is on the server now")
    submitted: dict = Field(description="The fields the caller sent, so both versions can show")


class CommitteeItemConflictOut(ResponseModel):
    """The answer to a change of an item somebody else changed first (409)."""

    detail: CommitteeItemConflictDetail


# What the request calls the lists the service names, here ids and not the objects (#1285)
ORDER_REQUEST_NAMES = {"sections": "section_ids", "items": "item_ids"}


class CommitteeMeetingOrderInput(RequestModel):
    """The wanted order of sections and items."""

    section_ids: list[uuid.UUID] | None = Field(
        None, max_length=200, description="Sections in order; those not listed keep their place"
    )
    item_ids: dict[uuid.UUID, Annotated[list[uuid.UUID], Shown(max_items=MAX_IDS)]] | None = Field(
        None,
        max_length=200,
        description=(
            "Items by the id of their section, in order. An item listed under another section "
            "moves there; items not listed stay where they are"
        ),
    )


class CommitteeCarryOverOut(ResponseModel):
    """An open item of the meeting before that can be taken over."""

    id: uuid.UUID
    section_id: uuid.UUID
    section_name: str
    title: str
    preparation: str | None
    confidential: bool


class CommitteeCarryOverInput(RequestModel):
    """Items of the meeting before to take over."""

    item_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class CommitteeOwnAttendanceInput(RequestModel):
    """The own answer to the invitation."""

    status: AttendanceStatus = Field(description="`present`, `online` or `excused`")


class CommitteeSaveAsTemplateInput(RequestModel):
    """Name of the template made from the structure of the meeting."""

    name: str = Field(min_length=1, max_length=MAX_NAME)


def _person_out(
    db: DbSession, membership_id: uuid.UUID | None, name: str | None
) -> CommitteePersonOut | None:
    """Converts a person of a meeting.

    :param db: Database session.
    :param membership_id: Member, or none.
    :param name: Free-text name, or none.
    :return: The person, ``None`` when nobody is set.
    """
    if membership_id is None and name is None:
        return None
    return CommitteePersonOut(
        membership_id=membership_id,
        name=name,
        display_name=person_label(db, membership_id, name),
    )


def _item_out(
    item: CommitteeItem, number: int, links: list[CommitteeProjectLinkOut] | None = None
) -> CommitteeItemOut:
    """Converts an item.

    :param item: The item.
    :param number: Its number among the items the caller sees.
    :param links: Its linked projects, ``None`` for none.
    :return: The answer.
    """
    return CommitteeItemOut(
        id=item.id,
        section_id=item.section_id,
        topic_id=item.topic_id,
        number=number,
        title=item.title,
        preparation=item.preparation,
        result=item.result,
        confidential=item.confidential,
        outcome=item.outcome,
        version=item.version,
        links=links or [],
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def item_out_of(db: Session, ctx: GroupContext, item: CommitteeItem) -> CommitteeItemOut:
    """Converts one item with its number and its linked projects.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item: The item, one the caller may see.
    :return: The answer.
    """
    meeting = db.get(CommitteeMeeting, db.get(CommitteeSection, item.section_id).meeting_id)  # type: ignore[union-attr, arg-type]
    number = item_numbers(db, meeting, ctx.can(CONFIDENTIAL))[item.id]  # type: ignore[arg-type]
    links = [link_out(view) for view in views(db, ctx, item_links(db, [item]).get(item.id, []))]
    return _item_out(item, number, links)


def _summary(meeting: CommitteeMeeting, items: int) -> dict:
    """Collects the fields the list and the detail share.

    :param meeting: The meeting.
    :param items: Number of items the caller sees.
    :return: Keyword arguments for the answer.
    """
    return {
        "id": meeting.id,
        "title": meeting.title,
        "day": meeting.day,
        "starts_at": meeting.starts_at,
        "ends_at": meeting.ends_at,
        "location": meeting.location,
        "online_url": meeting.online_url,
        "status": meeting.status,
        "imported": meeting.imported,
        "kind": meeting.kind,
        "published_on": meeting.published_on,
        "voters_present": meeting.voters_present,
        "guests": meeting.guests,
        "items": items,
        "created_at": meeting.created_at,
        "updated_at": meeting.updated_at,
    }


def meeting_out(db: DbSession, meeting: CommitteeMeeting, ctx: GroupContext) -> CommitteeMeetingOut:
    """Converts a meeting with its sections, items and attendance.

    :param db: Database session.
    :param meeting: The meeting.
    :param ctx: Group context of the request: ``ausschuss.vertraulich`` decides which items are
        left out, ``organisation.lesen`` whether linked projects show their title.
    :return: The answer; confidential items are left out for a caller without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    items = visible_items(db, meeting, can_confidential)
    links_of = item_links(db, items)
    shown = {
        view.link.id: link_out(view)
        for view in views(db, ctx, [link for links in links_of.values() for link in links])
    }
    numbers = item_numbers(db, meeting, can_confidential)
    sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    used = {block for section in sections for block in section.blocks}
    appointments, birthdays = block_content(db, meeting) if used else ([], [])
    attendance = db.scalars(
        select(CommitteeAttendance)
        .where(CommitteeAttendance.meeting_id == meeting.id)
        .order_by(CommitteeAttendance.created_at, CommitteeAttendance.id)
    )
    return CommitteeMeetingOut(
        **_summary(meeting, len(items)),
        template_id=meeting.template_id,
        previous_meeting_id=meeting.previous_meeting_id,
        chair=_person_out(db, meeting.chair_membership_id, meeting.chair_name),
        minutes_by=_person_out(db, meeting.minutes_by_membership_id, meeting.minutes_by_name),
        rules=rules_out(rules_of(meeting)),
        quorum=meeting_quorum_out(
            meeting, None if meeting.imported or meeting.snapshot else quorum_of(db, meeting)
        ),
        assembly=(
            meeting_assembly_out(meeting, timeline(db, meeting, can_confidential=can_confidential))
            if meeting.kind == MeetingKind.GENERAL_ASSEMBLY
            else None
        ),
        sections=[
            CommitteeSectionOut(
                id=section.id,
                rubric_id=section.rubric_id,
                name=section.name,
                position=section.position,
                blocks=list(section.blocks),
                appointments=(
                    [block_appointment_out(e) for e in appointments]
                    if BLOCK_APPOINTMENTS in section.blocks
                    else []
                ),
                birthdays=(
                    [block_birthday_out(e) for e in birthdays]
                    if BLOCK_BIRTHDAYS in section.blocks
                    else []
                ),
                items=[
                    _item_out(
                        item,
                        numbers[item.id],
                        [shown[link.id] for link in links_of.get(item.id, [])],
                    )
                    for item in items
                    if item.section_id == section.id
                ],
            )
            for section in sections
        ],
        attendance=[
            CommitteeAttendanceOut(
                id=entry.id,
                membership_id=entry.membership_id,
                name=entry.name,
                display_name=person_label(db, entry.membership_id, entry.name),
                status=entry.status,
            )
            for entry in attendance
        ],
    )


def _refused(error: CommitteeError, names: Mapping[str, str] | None = None) -> HTTPException:
    """Turns a refused change into the answer.

    409 for closed or kept minutes, a newer version and rules the meeting does not change any more.

    :param error: Error of a service.
    :param names: What the request calls a field, see ``api.unprocessable``.
    :return: The exception to raise.
    """
    if isinstance(error, MeetingLocked | MinutesKept | ItemConflict | RulesFixed | CastingVoteUsed):
        return refusal(status.HTTP_409_CONFLICT, error)
    return unprocessable(error, names)


def _not_found() -> HTTPException:
    """Builds the answer for an object of another group or one the caller may not see.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


def get_meeting(meeting_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeMeeting:
    """Loads the meeting of the path from the group.

    :param meeting_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The meeting.
    :raises HTTPException: 404 for a meeting of another group.
    """
    try:
        return meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise _not_found() from None


MeetingByPath = Annotated[CommitteeMeeting, Depends(get_meeting)]


def get_item(committee_item_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeItem:
    """Loads the item of the path from the group.

    :param committee_item_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group or a confidential one the caller may
        not see.
    """
    try:
        return item_in_group(
            db, ctx.group, committee_item_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise _not_found() from None


ItemByPath = Annotated[CommitteeItem, Depends(get_item)]


def _conflict(
    db: DbSession, ctx: ApiGroupAccess, item_id: uuid.UUID, error: ItemConflict, body: BaseModel
) -> ApiError:
    """Builds the 409 for an item somebody else changed: message, current item, submitted fields.

    :param db: Database session, rolled back.
    :param ctx: Group context of the request.
    :param item_id: The item.
    :param error: The refusal of the service.
    :param body: The patch the caller sent.
    :return: The exception to raise, see ``CommitteeItemConflictDetail``.
    """
    current = db.get(CommitteeItem, item_id)
    db.refresh(current)
    if current.confidential and not ctx.can(CONFIDENTIAL):  # type: ignore[union-attr]
        # Became confidential after the caller loaded it: nothing of it may leave in the answer
        raise _not_found()
    meeting = db.get(CommitteeMeeting, db.get(CommitteeSection, current.section_id).meeting_id)  # type: ignore[union-attr, arg-type]
    numbers = item_numbers(db, meeting, ctx.can(CONFIDENTIAL))  # type: ignore[arg-type]
    return refusal(
        status.HTTP_409_CONFLICT,
        error,
        current=_item_out(current, numbers[item_id]).model_dump(mode="json"),  # type: ignore[arg-type]
        submitted=body.model_dump(mode="json", exclude_unset=True, exclude={"version"}),
    )


def _require_confidential(ctx: ApiGroupAccess, confidential: bool | None) -> None:
    """Checks that only a caller with the right marks an item confidential.

    :param ctx: Group context of the request.
    :param confidential: The flag as sent, ``None`` when not sent.
    :raises HTTPException: 403 when the flag is set without ``ausschuss.vertraulich``.
    """
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für vertrauliche Punkte fehlt das Recht.")
        )


def _merged(current: dict[str, Any], body: BaseModel) -> dict[str, Any]:
    """Lays the fields sent over the current values.

    :param current: The current values.
    :param body: The patch; only fields sent count.
    :return: The values to apply.
    """
    return {**current, **body.model_dump(exclude_unset=True, exclude={"version"})}


# --- Meetings -------------------------------------------------------------------------------


@router.get("/meetings")
def list_meetings(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    status_filter: Annotated[
        MeetingStatus | None, Query(alias="status", description="Only meetings in this status")
    ] = None,
    year: Annotated[int | None, Query(ge=1900, le=2200, description="Only this year")] = None,
) -> CommitteeMeetingPage:
    """Lists the meetings of the group: upcoming ones first, soonest first, then past ones.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param status_filter: Only meetings in this status (query parameter ``status``).
    :param year: Only meetings of this year.
    :return: The meetings; the item counts leave out confidential items for callers without
        ``ausschuss.vertraulich``.
    """
    query = select(CommitteeMeeting).where(CommitteeMeeting.group_id == ctx.group.id)
    if status_filter is not None:
        query = query.where(CommitteeMeeting.status == status_filter)
    if year is not None:
        query = query.where(
            CommitteeMeeting.day >= date(year, 1, 1), CommitteeMeeting.day < date(year + 1, 1, 1)
        )
    meetings = list(db.scalars(query.order_by(CommitteeMeeting.day, CommitteeMeeting.id)))
    current = today()
    upcoming = [meeting for meeting in meetings if meeting.day >= current]
    past = [meeting for meeting in reversed(meetings) if meeting.day < current]
    counts = item_counts(db, ctx.group, ctx.can(CONFIDENTIAL))
    return CommitteeMeetingPage(
        **paging.cut(
            [*upcoming, *past],
            lambda meeting: CommitteeMeetingSummaryOut(
                **_summary(meeting, counts.get(meeting.id, 0))
            ),
        )
    )


def _refuse_announcement(
    ctx: GroupContext,
    body: CommitteeMeetingInput | CommitteeMeetingPatch,
    current: date | None = None,
) -> None:
    """Keeps an assistant from changing the day a general meeting was announced (#1078).

    The day matters legally: it opens the invitation to the readers and marks changes of the
    bylaws as announced in time.

    :param ctx: Group context of the request.
    :param body: Body of the request.
    :param current: The day of the meeting now, ``None`` for a new meeting.
    :raises HTTPException: 403 when an assistant sends another day in ``published_on``.
    """
    if "published_on" in body.model_fields_set and body.published_on != current:
        refuse_assistant(ctx, _("Das Eintragen der Bekanntmachung"))


@router.post("/meetings", status_code=status.HTTP_201_CREATED)
def create_meeting_api(
    body: CommitteeMeetingInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeMeetingOut:
    """Creates a meeting from a template and lists the committee of the day as expected.

    Expected are the people at offices of the committee, so no auditors; a group without offices
    expects everybody in the line-up.

    Without ``template_id`` the default template is used if the group has one; the meeting
    takes title, place and times from it where they are left out, and its sections. With
    ``imported`` (taken-over minutes, #603) the day may not lie ahead, nobody is expected; the
    sections of the default template are taken as for any meeting.

    :param body: The meeting.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new meeting.
    :raises HTTPException: 403 for the day of the announcement sent by an assistant, 404 for a
        template of another group, 422 for a value that breaks a rule, e.g. no title without a
        template.
    """
    _refuse_announcement(ctx, body)
    try:
        template = (
            template_in_group(db, ctx.group, body.template_id)
            if body.template_id is not None
            else default_template(db, ctx.group)
        )
        values = MeetingValues(
            day=body.day,
            title=body.title,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            location=body.location,
            online_url=body.online_url,
            chair=Person(body.chair_membership_id, body.chair_name),
            minutes_by=Person(body.minutes_by_membership_id, body.minutes_by_name),
            assembly=(
                merged_assembly(
                    assembly_rules_of(template) if template else AssemblyRules(), body.assembly
                )
                if body.assembly is not None
                else None
            ),
        )
        meeting = (
            create_meeting(db, ctx.group, values, template, imported=True)
            if body.imported
            else plan_meeting(db, ctx.group, values, template)
        )
        if {"published_on", "voters_present", "guests"} & body.model_fields_set:
            update_assembly(
                db,
                ctx.group,
                meeting,
                AssemblyDetails(
                    assembly_rules_of(meeting),
                    body.published_on,
                    body.voters_present,
                    body.guests,
                ),
            )
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error, ASSEMBLY_NAMES) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.get("/meetings/{meeting_id}")
def get_meeting_api(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeMeetingOut:
    """Reads a meeting with its sections, items and attendance.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting; confidential items are missing for callers without
        ``ausschuss.vertraulich``, in the lists, the counts and the numbers.
    """
    return meeting_out(db, meeting, ctx)


def _require_field_rights(ctx: GroupContext, sent: Set[str]) -> None:
    """Checks the rights of the fields a change of a meeting sends (#1449).

    :param ctx: Group context of the request.
    :param sent: Names of the fields sent.
    :raises HTTPException: 403 for ``rules`` without ``ausschuss.vorlagen`` and for anything else
        without ``ausschuss.schreiben``.
    """
    if "rules" in sent and not ctx.can(TEMPLATES):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für die Regeln einer Sitzung fehlt das Recht.")
        )
    if sent != {"rules"} and not ctx.can(WRITE):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


@router.patch("/meetings/{meeting_id}")
def update_meeting_api(
    body: CommitteeMeetingPatch,
    ctx: ApiCommitteeMeetingAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeMeetingOut:
    """Changes a meeting; only the fields sent change. Sending `day` moves it to another day.

    Sending `chair_membership_id` or `chair_name` replaces the chair (the one not sent is
    emptied); the same holds for `minutes_by_*`. `rules` needs `ausschuss.vorlagen`, every other
    field `ausschuss.schreiben`.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben`` or ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The changed meeting.
    :raises HTTPException: 403 for a field without its right and for the day of the announcement
        sent by an assistant, 409 when the minutes are closed or the rules are sent for a meeting
        that is not planned, 422 for a value that breaks a rule.
    """
    sent = body.model_fields_set
    _require_field_rights(ctx, sent)
    _refuse_announcement(ctx, body, meeting.published_on)
    try:
        # Read the base values only once the meeting is locked and fresh
        writable_meeting(db, meeting.id)
        chair = (
            Person(body.chair_membership_id, body.chair_name)
            if {"chair_membership_id", "chair_name"} & sent
            else Person(meeting.chair_membership_id, meeting.chair_name)
        )
        minutes_by = (
            Person(body.minutes_by_membership_id, body.minutes_by_name)
            if {"minutes_by_membership_id", "minutes_by_name"} & sent
            else Person(meeting.minutes_by_membership_id, meeting.minutes_by_name)
        )
        current = {
            name: getattr(body if name in sent else meeting, name)
            for name in ("day", "title", "starts_at", "ends_at", "location", "online_url")
        }
        if sent != {"rules"}:
            update_meeting(
                db, ctx.group, meeting, MeetingValues(**current, chair=chair, minutes_by=minutes_by)
            )
        if {"assembly", "published_on", "voters_present", "guests"} & sent:
            held = details_of(meeting)
            update_assembly(
                db,
                ctx.group,
                meeting,
                AssemblyDetails(
                    merged_assembly(held.rules, body.assembly),
                    body.published_on if "published_on" in sent else held.published_on,
                    body.voters_present if "voters_present" in sent else held.voters_present,
                    body.guests if "guests" in sent else held.guests,
                ),
            )
        if "rules" in sent:
            # After ``assembly``: the kind decides whether a share of the members is possible
            held_rules = rules_for(meeting.kind, rules_of(meeting))
            update_rules(db, ctx.group, meeting, merged_rules(held_rules, body.rules))
    except CommitteeError as error:
        db.rollback()
        raise _refused(error, ASSEMBLY_NAMES | RULES_NAMES) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.delete("/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting_api(
    request: Request, ctx: ApiCommitteeReleaseAccess, db: DbSession, meeting: MeetingByPath
) -> Response:
    """Deletes a meeting with its items, decisions, tasks, documents and history; topics stay.

    :param request: Current request, for the file store.
    :param ctx: Group context with ``ausschuss.freigeben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Empty answer.
    :raises HTTPException: 409 for minutes in signing or final, and once they were closed or a
        decision has a number.
    """
    del ctx  # checked by the dependency
    try:
        delete_meeting(db, meeting, file_store(request.app.state.settings))
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/meetings/{meeting_id}/cancel")
def cancel_meeting_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeMeetingOut:
    """Cancels a planned or running meeting; topics only it had scheduled become open again.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting, status `cancelled`.
    :raises HTTPException: 422 from any other status.
    """
    try:
        cancel_meeting(db, meeting)
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.post("/meetings/{meeting_id}/reinstate")
def reinstate_meeting_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeMeetingOut:
    """Takes a cancelled meeting back to planned; its topics are scheduled again.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting, status `planned`.
    :raises HTTPException: 422 when it is not cancelled.
    """
    try:
        reinstate_meeting(db, meeting)
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.post("/meetings/{meeting_id}/save-as-template", status_code=status.HTTP_201_CREATED)
def save_as_template_api(
    body: CommitteeSaveAsTemplateInput,
    ctx: ApiCommitteeTemplatesAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeTemplateOut:
    """Saves the structure of a meeting as a new template: place, times, sections and blocks.

    No item, text, person, decision or attendance is copied. The template is not the default.

    :param body: Name of the template.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The new template.
    :raises HTTPException: 422 for an empty or too long name.
    """
    try:
        template = template_from_meeting(db, ctx.group, meeting, body.name)
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return template_out(db, template)


# --- Items ----------------------------------------------------------------------------------


@router.post("/meetings/{meeting_id}/sections", status_code=status.HTTP_201_CREATED)
def add_section_api(
    body: CommitteeSectionInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeMeetingOut:
    """Adds a rubric to the end of the agenda, from a rubric of the group or with a name.

    :param body: The rubric of the group, or a name when there is none.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting with the new section at the end.
    :raises HTTPException: 404 for a rubric of another group, 409 when the minutes are closed,
        422 without a rubric and without a name.
    """
    try:
        add_section(db, ctx.group, meeting, rubric_id=body.rubric_id, name=body.name)
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.delete(
    "/meetings/{meeting_id}/sections/{section_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_section_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath, section_id: uuid.UUID
) -> Response:
    """Removes a rubric without items from the agenda.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param section_id: Section of the meeting.
    :return: Empty answer.
    :raises HTTPException: 404 for a section that is not one of the meeting, 409 when the
        minutes are closed, 422 while the section still has items.
    """
    try:
        section = section_in_group(db, ctx.group, section_id)
        if section.meeting_id != meeting.id:
            raise LookupError(section_id)
        delete_section(db, section)
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/meetings/{meeting_id}/items", status_code=status.HTTP_201_CREATED)
def create_item_api(
    body: CommitteeItemInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeItemOut:
    """Adds an item to the end of a section of the meeting.

    :param body: The item.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The new item.
    :raises HTTPException: 403 for `confidential` without ``ausschuss.vertraulich``, 404 for a
        section that is not one of the meeting, 409 when the minutes are closed, 422 for a value
        that breaks a rule.
    """
    _require_confidential(ctx, body.confidential)
    try:
        section = section_in_group(db, ctx.group, body.section_id)
        if section.meeting_id != meeting.id:
            raise LookupError(body.section_id)
        item = create_item(
            db,
            ctx.group,
            section,
            ItemValues(
                title=body.title, preparation=body.preparation, confidential=body.confidential
            ),
        )
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return _item_out(item, item_numbers(db, meeting, ctx.can(CONFIDENTIAL))[item.id])


@router.patch(
    "/items/{committee_item_id}",
    response_model=CommitteeItemOut,
    responses={409: {"model": CommitteeItemConflictOut, "description": "Newer version or closed"}},
)
def update_item_api(
    body: CommitteeItemPatch, ctx: ApiCommitteeWriteAccess, db: DbSession, item: ItemByPath
) -> CommitteeItemOut:
    """Changes an item; only the fields sent change, `version` is required.

    :param body: Fields to change and the version the caller saw.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param item: Item from the path; 404 when confidential for a caller without the right.
    :return: The changed item with its new version.
    :raises HTTPException: 403 for `confidential` without ``ausschuss.vertraulich``, 422 for a
        value that breaks a rule, 409 for closed minutes and for another version, then with the
        item as it is now and the submitted fields, so a client can show both versions.
    """
    _require_confidential(ctx, body.confidential)
    values = _merged(
        {name: getattr(item, name) for name in ("title", "preparation", "result", "confidential")},
        body,
    )
    values.pop("outcome", None)
    try:
        update_item(db, ctx.group, item, ItemValues(**values), body.version, body.outcome)
    except ItemConflict as error:
        db.rollback()
        raise _conflict(db, ctx, item.id, error, body) from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return item_out_of(db, ctx, item)


@router.delete("/items/{committee_item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item_api(
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    item: ItemByPath,
    version: Annotated[
        SeenNumber, Query(description="Version the caller saw; another one answers 409")
    ],
) -> Response:
    """Deletes an item; a topic only it had scheduled becomes open again.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param item: Item from the path; 404 when confidential for a caller without the right.
    :param version: Version the caller saw.
    :return: Empty answer.
    :raises HTTPException: 409 for another version or closed minutes, 422 for a confidential
        item that still has decisions, tasks or documents.
    """
    del ctx  # checked by the dependency
    try:
        delete_item(db, item, version)
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/meetings/{meeting_id}/order")
def order_meeting_api(
    body: CommitteeMeetingOrderInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeMeetingOut:
    """Sorts the sections and the items of a meeting in one call.

    Sections not listed keep their places. An item listed under another section moves there;
    items of a section that are not listed stay where they are, so confidential items the caller
    cannot see never move.

    :param body: Section ids in order and item ids by section.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting in the new order.
    :raises HTTPException: 404 for an id that is no section or visible item of the meeting, 409
        when the minutes are closed, 422 for an id listed twice.
    """
    try:
        order_meeting(
            db,
            ctx.group,
            meeting,
            sections=body.section_ids,
            items=body.item_ids,
            can_confidential=ctx.can(CONFIDENTIAL),
        )
    except LookupError:
        db.rollback()
        raise _not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise _refused(error, ORDER_REQUEST_NAMES) from None
    db.commit()
    return meeting_out(db, meeting, ctx)


# --- Carrying over --------------------------------------------------------------------------


@router.get("/meetings/{meeting_id}/carry-over")
def list_carry_over(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> list[CommitteeCarryOverOut]:
    """Lists the open items of the meeting before that can be taken over.

    The meeting before is the latest earlier one that is not cancelled. Items already on this
    agenda (taken over or scheduled from their topic) are not listed again.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The items in the agenda order of the meeting before; empty without one.
    """
    candidates = carry_over_candidates(db, meeting, can_confidential=ctx.can(CONFIDENTIAL))
    names = {
        section.id: section.name
        for section in db.scalars(
            select(CommitteeSection).where(
                CommitteeSection.id.in_([item.section_id for item in candidates])
            )
        )
    }
    return [
        CommitteeCarryOverOut(
            id=item.id,
            section_id=item.section_id,
            section_name=names[item.section_id],
            title=item.title,
            preparation=item.preparation,
            confidential=item.confidential,
        )
        for item in candidates
    ]


@router.post("/meetings/{meeting_id}/carry-over", status_code=status.HTTP_201_CREATED)
def carry_over_api(
    body: CommitteeCarryOverInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> list[CommitteeItemOut]:
    """Takes chosen open items of the meeting before into this meeting.

    Every new item lands in the section of the same rubric (a section is added if there is
    none) and refers to the same topic as its origin, so it is not offered again.

    :param body: Ids from the list of ``GET …/carry-over``.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The new items in the order of the ids.
    :raises HTTPException: 409 when the minutes are closed, 422 for an id that is no candidate
        (unknown, taken already or confidential for the caller alike) or listed twice.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    try:
        created = carry_over(
            db, ctx.group, meeting, body.item_ids, can_confidential=can_confidential
        )
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    numbers = item_numbers(db, meeting, can_confidential)
    return [_item_out(item, numbers[item.id]) for item in created]


# --- Own attendance -------------------------------------------------------------------------


@router.put("/meetings/{meeting_id}/attendance/me")
def set_own_attendance_api(
    body: CommitteeOwnAttendanceInput, ctx: ApiMemberAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeAttendanceOut:
    """Lets a member of the committee say whether they come, come online or are excused.

    :param body: The answer, `present`, `online` or `excused`.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The attendance entry of the caller.
    :raises HTTPException: 409 when the minutes are closed, 422 for another status, a meeting
        that is not planned or running, or a caller who is neither in the committee on
        the day nor on the list.
    """
    try:
        entry = set_own_attendance(db, ctx.group, meeting, ctx.membership, body.status)
    except CommitteeError as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return CommitteeAttendanceOut(
        id=entry.id,
        membership_id=entry.membership_id,
        name=entry.name,
        display_name=person_label(db, entry.membership_id, entry.name),
        status=entry.status,
    )


# --- History of meetings (#923) --------------------------------------------------------------

add_event_routes(
    router,
    path="/meetings/{meeting_id}",
    kind_key=MEETING_KIND,
    loader=MeetingByPath,
    name="meeting",
    label="a meeting",
)
