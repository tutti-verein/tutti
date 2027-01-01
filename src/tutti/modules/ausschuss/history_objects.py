# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of the objects of the committee for the change log of the group (#1458).

Whether a reader may see confidential items is settled before: the kinds of items, topics,
decisions and tasks need the right for them (``history.py``).
"""

import uuid
from collections.abc import Collection
from dataclasses import replace
from functools import partial
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.access import GroupContext
from tutti.history.found import (
    FindObjects,
    FoundObject,
    FoundObjects,
    found_rows,
    short_name,
)
from tutti.history.kinds import HistoryKind
from tutti.history.people import known_people, people_by_object
from tutti.models import (
    CommitteeAttendance,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeElection,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTask,
    MeetingKind,
    Membership,
    User,
)
from tutti.modules.ausschuss.access import TEMPLATES
from tutti.modules.ausschuss.history_text import meeting_event, rubric_event


def names_of_meetings(
    db: Session, group_id: uuid.UUID, meeting_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str]]:
    """Loads the names of people the history of some meetings may show (#1265).

    :param db: Database session.
    :param group_id: The group.
    :param meeting_ids: Ids of meetings of the group.
    :return: The names by the id of the meeting.
    """
    meeting, attendance = CommitteeMeeting, CommitteeAttendance
    return people_by_object(
        db,
        group_id,
        meeting_ids,
        select(attendance.meeting_id, attendance.name).where(
            attendance.meeting_id.in_(meeting_ids)
        ),
        select(meeting.id, meeting.chair_name).where(meeting.id.in_(meeting_ids)),
        select(meeting.id, meeting.minutes_by_name).where(meeting.id.in_(meeting_ids)),
    )


def find_meetings(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds meetings of the group, each with the names its history may show.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The meetings by id; a general meeting names nobody, its page counts heads only.
    """
    rows = db.execute(
        select(CommitteeMeeting.id, CommitteeMeeting.title, CommitteeMeeting.kind).where(
            CommitteeMeeting.group_id == ctx.group.id, CommitteeMeeting.id.in_(ids)
        )
    ).all()
    names = names_of_meetings(db, ctx.group.id, [row.id for row in rows])
    return {
        row.id: FoundObject(
            short_name(row.title),
            f"/committee/meetings/{row.id}",
            None
            if row.kind == MeetingKind.GENERAL_ASSEMBLY
            else replace(kind, event_text=partial(meeting_event, names[row.id])),
        )
        for row in rows
    }


def _of_meeting(name: InstrumentedAttribute[Any], part: str = "") -> FindObjects:
    """Makes the ``find_objects`` of objects that stand on the page of their meeting.

    :param name: Column with the name; its table holds the group and the meeting.
    :param part: Part of the anchor of the object on the page, empty without one.
    :return: The function.
    """
    model = name.class_

    def find(
        db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
    ) -> FoundObjects:
        """Finds the objects of the group.

        :param db: Database session.
        :param ctx: Group context.
        :param kind: The kind.
        :param ids: Their ids.
        :return: The objects by id.
        """
        rows = db.execute(
            select(model.id, name, model.meeting_id).where(
                model.group_id == ctx.group.id, model.id.in_(ids)
            )
        ).tuples()
        return {
            object_id: FoundObject(short_name(text), _on_meeting(meeting_id, part, object_id))
            for object_id, text, meeting_id in rows
        }

    return find


find_tasks = _of_meeting(CommitteeTask.title, "task")
find_elections = _of_meeting(CommitteeElection.office_name)


def find_items(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds agenda items of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The items by id.
    """
    rows = db.execute(
        select(CommitteeItem.id, CommitteeItem.title, CommitteeSection.meeting_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeItem.group_id == ctx.group.id, CommitteeItem.id.in_(ids))
    )
    return {
        row.id: FoundObject(short_name(row.title), _on_meeting(row.meeting_id, "item", row.id))
        for row in rows
    }


def find_decisions(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds decisions of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The decisions by id, named by number and text.
    """
    # Here, because the decisions record events themselves
    from tutti.modules.ausschuss.decisions import decision_number

    decisions = db.scalars(
        select(CommitteeDecision).where(
            CommitteeDecision.group_id == ctx.group.id, CommitteeDecision.id.in_(ids)
        )
    )
    return {
        each.id: FoundObject(
            short_name(decision_number(each), each.text),
            _on_meeting(each.meeting_id, "decision", each.id),
        )
        for each in decisions
    }


def find_rubrics(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds rubrics of the group; only members are responsible, so only their names show.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The rubrics by id.
    """
    query = select(CommitteeRubric.id, CommitteeRubric.name).where(
        CommitteeRubric.group_id == ctx.group.id, CommitteeRubric.id.in_(ids)
    )
    named = replace(kind, event_text=partial(rubric_event, known_people(db, ctx.group.id)))
    path = "/committee/rubrics?history={}" if ctx.can(TEMPLATES) else ""
    return {
        rubric_id: replace(found, kind=named)
        for rubric_id, found in found_rows(db, query, path).items()
    }


def find_seats(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds seats of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The seats by id, named by the person as the line-up shows them.
    """
    query = (
        select(CommitteeSeat.id, func.coalesce(User.display_name, CommitteeSeat.name))
        .outerjoin(Membership, Membership.id == CommitteeSeat.membership_id)
        .outerjoin(User, User.id == Membership.user_id)
        .where(CommitteeSeat.group_id == ctx.group.id, CommitteeSeat.id.in_(ids))
    )
    path = "/committee/seats?history={}&ended=1" if ctx.can(TEMPLATES) else ""
    return found_rows(db, query, path)


def find_bylaw_versions(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds versions of the regulations of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The versions by id, named by regulation and version.
    """
    version = CommitteeBylawVersion
    rows = db.execute(
        select(version.id, version.label, version.bylaw_id, CommitteeBylaw.title)
        .join(CommitteeBylaw, CommitteeBylaw.id == version.bylaw_id)
        .where(CommitteeBylaw.group_id == ctx.group.id, version.id.in_(ids))
    )
    return {
        row.id: FoundObject(
            short_name(f"{row.title}:" if row.label else row.title, row.label),
            f"/committee/bylaws/{row.bylaw_id}/versions/{row.id}",
        )
        for row in rows
    }


def _on_meeting(meeting_id: uuid.UUID, part: str, object_id: uuid.UUID) -> str:
    """Builds the address of an object on the page of its meeting.

    The page of the minutes lists the items only from the start of the meeting on.

    :param meeting_id: The meeting.
    :param part: ``item``, ``decision`` or ``task``; empty for the page as a whole.
    :param object_id: The object.
    :return: Path below the group.
    """
    return f"/committee/meetings/{meeting_id}" + (f"#{part}-{object_id}" if part else "")
