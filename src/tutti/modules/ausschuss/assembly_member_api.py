# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes through which a member reads the general meetings of the club (#755).

Below ``/api/v1/g/{slug}/committee/assemblies``. A member with only ``ausschuss.satzung`` (no
``ausschuss.lesen``) reads the agenda of a general meeting once the invitation was published and
its minutes once they are closed; confidential items never. Holders of ``ausschuss.lesen`` read
the agenda before as well. Sittings of the committee do not exist here (404). The router names its
right itself (a personal router): the registry checks the module switch only.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.db import DbSession
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    MeetingKind,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import READ, ApiBylawReadAccess
from tutti.modules.ausschuss.api import not_found
from tutti.modules.ausschuss.loading import meeting_in_group
from tutti.modules.ausschuss.minutes_api import CommitteeMinutesOut, minutes_out

router = APIRouter(prefix="/api/v1/g/{slug}/committee/assemblies", tags=["committee"])


class AssemblyAgendaItemOut(BaseModel):
    """A point of the agenda that is not confidential; no preparation text."""

    id: uuid.UUID
    title: str


class AssemblyAgendaSectionOut(BaseModel):
    """A heading of the agenda with its points."""

    id: uuid.UUID
    name: str
    items: list[AssemblyAgendaItemOut]


class AssemblySummaryOut(BaseModel):
    """A general meeting in the list."""

    id: uuid.UUID
    title: str
    day: date
    status: MeetingStatus
    published_on: date | None
    extraordinary: bool
    minutes_available: bool = Field(description="Whether the closed minutes can be read")


class AssemblyDetailOut(AssemblySummaryOut):
    """A general meeting a member reads."""

    location: str | None
    agenda: list[AssemblyAgendaSectionOut] | None = Field(
        description="Headings and non-confidential points; `null` before the invitation was "
        "published (readers of the committee see it anyway)"
    )
    minutes: CommitteeMinutesOut | None = Field(
        description="The closed minutes without confidential items; a reader without "
        "`ausschuss.lesen` gets no tasks, appointments, birthdays, links or topic lists; `null` "
        "before they are closed"
    )


def may_see_agenda(meeting: CommitteeMeeting, can_read: bool) -> bool:
    """Tells whether the agenda of a meeting is open to the reader.

    :param meeting: The meeting.
    :param can_read: Whether the reader holds ``ausschuss.lesen``.
    :return: ``True`` for a reader of the committee, else once ``published_on`` has come.
    """
    if can_read:
        return True
    return meeting.published_on is not None and meeting.published_on <= today()


def visible_to_member(meeting: CommitteeMeeting, can_read: bool) -> bool:
    """Tells whether a general meeting is open to the reader at all.

    :param meeting: The meeting.
    :param can_read: Whether the reader holds ``ausschuss.lesen``.
    :return: ``True`` for a general meeting that is not cancelled and, for a reader without
        ``ausschuss.lesen``, whose invitation was published or whose minutes are closed. Sittings
        of the committee are never visible.
    """
    return (
        meeting.kind == MeetingKind.GENERAL_ASSEMBLY
        and meeting.status != MeetingStatus.CANCELLED
        and (can_read or may_see_agenda(meeting, False) or meeting.status == MeetingStatus.FINAL)
    )


def listed_assemblies(db: Session, group_id: uuid.UUID, can_read: bool) -> list[CommitteeMeeting]:
    """Lists the general meetings a reader may see, the latest first.

    :param db: Database session.
    :param group_id: The group.
    :param can_read: Whether the reader holds ``ausschuss.lesen``.
    :return: The visible meetings.
    """
    meetings = db.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group_id,
            CommitteeMeeting.kind == MeetingKind.GENERAL_ASSEMBLY,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
        )
        .order_by(CommitteeMeeting.day.desc(), CommitteeMeeting.id)
    )
    return [each for each in meetings if visible_to_member(each, can_read)]


def member_minutes(
    db: Session, meeting: CommitteeMeeting, can_read: bool
) -> CommitteeMinutesOut | None:
    """Builds the closed minutes of a general meeting for a reader.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_read: Whether the reader holds ``ausschuss.lesen``.
    :return: The minutes without confidential items, even for a holder of ``ausschuss.vertraulich``
        (the member view never shows them); a reader without ``ausschuss.lesen`` gets no
        tasks, appointments, birthdays, links or topic lists. ``None`` before they are closed.
    """
    if meeting.status != MeetingStatus.FINAL:
        return None
    minutes = minutes_out(db, meeting, False, for_sync=True)
    if can_read:
        return minutes
    # A member of the club reads the course of the meeting, not the work of the committee
    return minutes.model_copy(
        update={
            "tasks": [],
            "appointments": [],
            "birthdays": [],
            "links": [],
            "decision_links": [],
            "deferred_topics": [],
            "wanted_topics": [],
        }
    )


def _summary(meeting: CommitteeMeeting) -> dict:
    """Collects the fields the list and the detail share.

    :param meeting: The meeting.
    :return: Values by field name.
    """
    return {
        "id": meeting.id,
        "title": meeting.title,
        "day": meeting.day,
        "status": meeting.status,
        "published_on": meeting.published_on,
        "extraordinary": meeting.extraordinary,
        "minutes_available": meeting.status == MeetingStatus.FINAL,
    }


def member_agenda(db: Session, meeting: CommitteeMeeting) -> list[AssemblyAgendaSectionOut]:
    """Builds the agenda without confidential points and without preparation.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Sections in order with their public points.
    """
    sections = db.scalars(
        select(CommitteeSection)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position, CommitteeSection.id)
    )
    result = []
    for section in sections:
        items = db.scalars(
            select(CommitteeItem)
            .where(CommitteeItem.section_id == section.id, CommitteeItem.confidential.is_(False))
            .order_by(CommitteeItem.position, CommitteeItem.id)
        )
        result.append(
            AssemblyAgendaSectionOut(
                id=section.id,
                name=section.name,
                items=[AssemblyAgendaItemOut(id=each.id, title=each.title) for each in items],
            )
        )
    return result


def _assembly(meeting_id: uuid.UUID, ctx: ApiBylawReadAccess, db: DbSession) -> CommitteeMeeting:
    """Loads a general meeting of the group for a reader of the regulations.

    :param meeting_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The meeting.
    :raises HTTPException: 404 for another group, a sitting of the committee, a cancelled meeting
        or one that was not published for a reader without ``ausschuss.lesen``.
    """
    try:
        meeting = meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None
    visible = visible_to_member(meeting, ctx.can(READ))
    if not visible:
        raise not_found()
    return meeting


AssemblyByPath = Annotated[CommitteeMeeting, Depends(_assembly)]


@router.get("")
def list_assemblies_api(ctx: ApiBylawReadAccess, db: DbSession) -> list[AssemblySummaryOut]:
    """Lists the general meetings a member may read, the latest first.

    :param ctx: Group context; ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Published, running or closed general meetings; readers of the committee see every
        one that is not cancelled.
    """
    return [
        AssemblySummaryOut(**_summary(each))
        for each in listed_assemblies(db, ctx.group.id, ctx.can(READ))
    ]


@router.get("/{meeting_id}")
def get_assembly_api(
    ctx: ApiBylawReadAccess, db: DbSession, meeting: AssemblyByPath
) -> AssemblyDetailOut:
    """Reads a general meeting: the agenda once published, the minutes once closed.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The meeting. Confidential points are never in it, not even for a holder of
        ``ausschuss.vertraulich`` who reads here through the regulations.
    """
    can_read = ctx.can(READ)
    show_agenda = may_see_agenda(meeting, can_read)
    minutes = member_minutes(db, meeting, can_read)
    return AssemblyDetailOut(
        **_summary(meeting),
        location=meeting.location,
        agenda=member_agenda(db, meeting) if show_agenda else None,
        minutes=minutes,
    )
