# SPDX-License-Identifier: AGPL-3.0-or-later
"""The snapshot of a closed meeting and its checksum (#592, #756).

Closing the minutes freezes what came from living objects, as a played setlist keeps its list as
it was: attendance, the state of tasks, the postponed and wished topics of the topic store, the
appointments the minutes show, the state of the objects items link to, and the items, decisions and
tasks of the meeting themselves (so a signature covers the text as it was, and a
change after reopening changes the checksum).
``snapshot_checksum`` is the SHA-256 of the canonical JSON of the snapshot; a signature (#756)
stores it. Entries of confidential items carry ``"confidential": true`` so
``visibility.visible_snapshot`` can leave them out for readers without the right.
"""

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import Session

from tutti.clock import end_of_day, today
from tutti.history.service import jsonable
from tutti.models import (
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBirthday,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeRubric,
    CommitteeSection,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    CommitteeTopic,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.appointments import block_appointments
from tutti.modules.ausschuss.birthdays import block_birthdays
from tutti.modules.ausschuss.common import (
    assignee_label,
    label_from,
    membership_names,
    person_label,
)
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.quorum import quorum_entry, quorum_of, rules_of

# Building blocks of a section (``CommitteeSection.blocks``) that put living objects in
BLOCK_APPOINTMENTS = "appointments"
BLOCK_BIRTHDAYS = "birthdays"
# Version of the layout of the snapshot, for readers of old snapshots
# 3: ``deferred_topics`` and ``wanted_topics`` (#598); older snapshots lack them
# 4: ``meeting.quorum`` and ``meeting.rules``, ``majority``, ``casting_vote`` and ``quorate`` of the
#    decisions (#754); older snapshots lack them
# 5: ``meeting.kind`` and ``meeting.assembly`` (periods, publication day, head counts), ``kind``,
#    ``discharge_body``, ``bylaw_version_id`` and ``announced`` of the decisions and ``elections``
#    (#755); older snapshots lack them
# 6: ``decision_links`` (projects of the organisation a decision is linked to, #772) and the
#    structured state of a linked project in ``links[].status_snapshot`` (``ProjectStand.to_json``);
#    older snapshots lack ``decision_links`` and hold no state
SNAPSHOT_VERSION = 6


def snapshot_checksum(snapshot: dict[str, Any]) -> str:
    """Computes the checksum of a snapshot.

    :param snapshot: Snapshot as ``build_snapshot`` returns it or as read back from the database.
    :return: Hex SHA-256 of the canonical JSON (sorted keys, no spaces, UTF-8): equal snapshots
        give equal checksums whatever the order the keys were written in.
    """
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_snapshot(db: Session, meeting: CommitteeMeeting) -> dict[str, Any]:
    """Collects what the minutes take from living objects, in a fixed order, JSON-compatible.

    :param db: Database session.
    :param meeting: The meeting, open or being closed (``closing_snapshot``).
    :return: The contents of the minutes as they are now. Taken-over minutes (#603)
        hold no appointments, birthdays, tasks of other meetings or topic lists of today: those
        are living objects of a later time.
    """
    sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    blocks = {block for section in sections for block in section.blocks}
    confidential_ids = set(
        db.scalars(
            select(CommitteeItem.id)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .where(CommitteeSection.meeting_id == meeting.id, CommitteeItem.confidential.is_(True))
        )
    )
    return {
        "version": SNAPSHOT_VERSION,
        "meeting": jsonable_map(
            {
                "id": meeting.id,
                "title": meeting.title,
                "day": meeting.day,
                "starts_at": meeting.starts_at,
                "ends_at": meeting.ends_at,
                "location": meeting.location,
                "chair": person_label(db, meeting.chair_membership_id, meeting.chair_name),
                "minutes_by": person_label(
                    db, meeting.minutes_by_membership_id, meeting.minutes_by_name
                ),
                "online_url": meeting.online_url,
                # Quorum as it was when the minutes were closed; unknown for taken-over minutes
                # (the line-up of today says nothing about an old meeting)
                "quorum": None if meeting.imported else quorum_entry(quorum_of(db, meeting)),
                "rules": _rules_entry(meeting),
                "kind": meeting.kind,
                "assembly": _assembly_entry(meeting),
            }
        ),
        "attendance": _attendance(db, meeting),
        "sections": [
            jsonable_map(
                {"id": s.id, "name": s.name, "position": s.position, "blocks": list(s.blocks)}
            )
            for s in sections
        ],
        "items": _items(db, meeting),
        "decisions": _decisions(db, meeting, confidential_ids),
        "elections": _elections(db, meeting),
        "tasks": _tasks(db, meeting, confidential_ids),
        "appointments": _appointments(db, meeting) if BLOCK_APPOINTMENTS in blocks else [],
        "birthdays": _birthdays(db, meeting) if BLOCK_BIRTHDAYS in blocks else [],
        "links": _links(db, meeting, confidential_ids),
        "decision_links": _decision_links(db, meeting, confidential_ids),
        "deferred_topics": [] if meeting.imported else _topics(db, meeting, TopicStatus.DEFERRED),
        "wanted_topics": [] if meeting.imported else _topics(db, meeting, TopicStatus.REQUESTED),
    }


def closing_snapshot(db: Session, meeting: CommitteeMeeting) -> dict[str, Any]:
    """Collects what the minutes keep when they are closed: ``build_snapshot`` without birthdays.

    Birthdays are a reminder for the meeting and data of third persons that are deleted a year
    after their day (``birthdays.purge_old_birthdays``); closed minutes would keep them for good
    (#1112). The key stays, so the layout is the same; minutes closed before keep what they hold.

    :param db: Database session.
    :param meeting: The meeting being closed.
    :return: The snapshot to store in ``CommitteeMeeting.snapshot``, ``birthdays`` empty.
    """
    return {**build_snapshot(db, meeting), "birthdays": []}


def _rules_entry(meeting: CommitteeMeeting) -> dict[str, Any]:
    """Describes the rules of procedure of a meeting, as they were when the minutes were closed.

    :param meeting: The meeting.
    :return: The rules by field name, enums as their value.
    """
    return {
        name: list(value) if isinstance(value, tuple) else value
        for name, value in vars(rules_of(meeting)).items()
    }


def _assembly_entry(meeting: CommitteeMeeting) -> dict[str, Any]:
    """Describes the periods, publication and head counts of a general meeting (#755).

    :param meeting: The meeting.
    :return: ``notice_days``, ``notice_form``, ``motion_days``, ``extraordinary``,
        ``published_on``, ``voters_present`` and ``guests``; empty values for a committee sitting.
    """
    return {
        "notice_days": meeting.notice_days,
        "notice_form": meeting.notice_form,
        "motion_days": meeting.motion_days,
        "extraordinary": meeting.extraordinary,
        "published_on": meeting.published_on,
        "voters_present": meeting.voters_present,
        "guests": meeting.guests,
    }


def _elections(db: Session, meeting: CommitteeMeeting) -> list[dict[str, Any]]:
    """Lists the results of the elections of the meeting with their candidates (#755).

    :param db: Database session.
    :param meeting: The meeting.
    :return: Elections in order; each with the office as the minutes show it, whether it was a
        by-election, the start of the term, whether the elected person accepted, whether the
        result was taken over and the candidates with votes and the mark of the elected one.
    """
    elections = db.scalars(
        select(CommitteeElection)
        .where(CommitteeElection.meeting_id == meeting.id)
        .order_by(CommitteeElection.position, CommitteeElection.created_at, CommitteeElection.id)
    )
    entries = []
    for election in elections:
        candidates = db.scalars(
            select(CommitteeElectionCandidate)
            .where(CommitteeElectionCandidate.election_id == election.id)
            .order_by(CommitteeElectionCandidate.position, CommitteeElectionCandidate.id)
        )
        entries.append(
            jsonable_map(
                {
                    "id": election.id,
                    "office": election.office_name,
                    "by_election": election.by_election,
                    "term_starts_on": election.term_starts_on,
                    "accepted": election.accepted,
                    "adopted": election.adopted_at is not None,
                    "candidates": [
                        {
                            "name": person_label(db, each.membership_id, each.name),
                            "votes": each.votes,
                            "elected": each.elected,
                        }
                        for each in candidates
                    ],
                }
            )
        )
    return entries


def jsonable_map(values: dict[str, Any]) -> dict[str, Any]:
    """Makes the values of a mapping JSON-compatible.

    :param values: Values by name.
    :return: The same names with dates as ISO text, decimals and ids as text.
    """
    return {key: jsonable(value) for key, value in values.items()}


def _attendance(db: Session, meeting: CommitteeMeeting) -> list[dict[str, Any]]:
    """Lists who took part in the meeting, by name.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Name and status per person, ordered by name.
    """
    rows = [
        {
            "name": person_label(db, entry.membership_id, entry.name),
            "membership_id": jsonable(entry.membership_id),
            "status": entry.status.value,
        }
        for entry in db.scalars(
            select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
        )
    ]
    return sorted(rows, key=lambda row: ((row["name"] or "").lower(), row["membership_id"] or ""))


def _items(db: Session, meeting: CommitteeMeeting) -> list[dict[str, Any]]:
    """Lists the agenda items with the version they had.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Items in agenda order.
    """
    rows = db.execute(
        select(CommitteeItem, CommitteeSection.name)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position, CommitteeItem.position, CommitteeItem.id)
    ).all()
    return [
        jsonable_map(
            {
                "id": item.id,
                "section_id": item.section_id,
                "section": section,
                "title": item.title,
                "preparation": item.preparation,
                "result": item.result,
                "version": item.version,
                "outcome": item.outcome,
                "confidential": item.confidential,
            }
        )
        for item, section in rows
    ]


def _next_meeting_starts(db: Session, meeting: CommitteeMeeting) -> datetime:
    """Finds the moment from which new topics belong to a later meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Start of the day of the next meeting that took place, the end of today without one.
    """
    following = db.scalar(
        select(func.min(CommitteeMeeting.day)).where(
            CommitteeMeeting.group_id == meeting.group_id,
            CommitteeMeeting.day > meeting.day,
            CommitteeMeeting.day <= today(),
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
        )
    )
    return end_of_day(following - timedelta(days=1) if following is not None else today())


def _topics(db: Session, meeting: CommitteeMeeting, status: TopicStatus) -> list[dict[str, Any]]:
    """Lists the topics of the topic store in a status, for the end of the minutes (#598).

    ``deferred`` is the section "Zurückgestellt", ``requested`` "Gewünschte Themen". Both are the
    state of the store when the minutes were closed; the topics of other meetings' agendas
    (``scheduled``) and finished ones are not part of it. A topic written down after the next
    meeting belongs to the minutes of that one; until then it may still come out of this meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :param status: ``deferred`` or ``requested``.
    :return: Topics, the longest waiting first (wished days first for ``requested``).
    """
    # Closing late creates the topics of the postponed items only now
    own = CommitteeTopic.id.in_(
        select(CommitteeItem.topic_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id, CommitteeItem.topic_id.is_not(None))
    )
    rows = db.execute(
        select(CommitteeTopic, CommitteeRubric.name)
        .outerjoin(CommitteeRubric, CommitteeRubric.id == CommitteeTopic.rubric_id)
        .where(
            CommitteeTopic.group_id == meeting.group_id,
            CommitteeTopic.status == status,
            or_(CommitteeTopic.created_at < _next_meeting_starts(db, meeting), own),
        )
        .order_by(
            CommitteeTopic.wanted_for.is_(None),
            CommitteeTopic.wanted_for,
            CommitteeTopic.updated_at,
            CommitteeTopic.id,
        )
    ).all()
    names = membership_names(db, (topic.requested_by_membership_id for topic, _rubric in rows))
    return [
        jsonable_map(
            {
                "id": topic.id,
                "title": topic.title,
                "description": topic.description,
                "rubric": rubric,
                "requested_by": label_from(
                    names, topic.requested_by_membership_id, topic.requested_by_name
                ),
                "wanted_for": topic.wanted_for,
                "confidential": topic.confidential,
            }
        )
        for topic, rubric in rows
    ]


def store_topics(db: Session, meeting: CommitteeMeeting) -> dict[str, list[dict[str, Any]]]:
    """Reads the two lists at the end of the minutes from the topic store as it is now.

    For the minutes of a meeting that is still open; a closed one keeps them in its snapshot.

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``deferred_topics`` and ``wanted_topics`` as ``build_snapshot`` writes them.
    """
    return {
        "deferred_topics": _topics(db, meeting, TopicStatus.DEFERRED),
        "wanted_topics": _topics(db, meeting, TopicStatus.REQUESTED),
    }


def _decisions(
    db: Session, meeting: CommitteeMeeting, confidential_ids: set
) -> list[dict[str, Any]]:
    """Lists the decisions of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential_ids: Ids of the confidential items of the meeting.
    :return: Decisions by number.
    """
    return [
        jsonable_map(
            {
                "id": decision.id,
                "item_id": decision.item_id,
                "number": decision_number(decision),
                "text": decision.text,
                "result": decision.result,
                "votes_yes": decision.votes_yes,
                "votes_no": decision.votes_no,
                "votes_abstain": decision.votes_abstain,
                "majority": decision.majority,
                "casting_vote": {
                    "used": decision.casting_vote_used,
                    "result": decision.casting_vote_for,
                },
                # Whether the committee was quorate when the decision was noted; ``None``: unknown
                "quorate": decision.quorate_at_decision,
                "kind": decision.kind,
                "discharge_body": decision.discharge_body,
                "bylaw_version_id": decision.bylaw_version_id,
                "announced": decision.announced,
                "amount": decision.amount,
                "condition": decision.condition,
                "confidential": decision.item_id in confidential_ids,
            }
        )
        for decision in db.scalars(
            select(CommitteeDecision)
            .where(CommitteeDecision.meeting_id == meeting.id)
            .order_by(
                CommitteeDecision.year,
                CommitteeDecision.number.is_(None),
                CommitteeDecision.number,
                CommitteeDecision.created_at,
                CommitteeDecision.id,
            )
        )
    ]


def _tasks(db: Session, meeting: CommitteeMeeting, confidential_ids: set) -> list[dict[str, Any]]:
    """Lists the tasks of the meeting and the tasks still open from earlier ones, as they stand.

    Minutes closed late, or opened again after months, keep out the tasks of later meetings.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential_ids: Ids of the confidential items of the meeting.
    :return: Tasks with their assignees, those of this meeting first; taken-over minutes (#603)
        list only their own tasks.
    """
    active = (CommitteeTaskStatus.OPEN, CommitteeTaskStatus.IN_PROGRESS)
    earlier = and_(
        CommitteeTask.meeting_id != meeting.id,
        CommitteeTask.status.in_(active),
        # As ``tasks.open_from_earlier`` shows them while the minutes are open
        CommitteeTask.meeting_id.in_(
            select(CommitteeMeeting.id).where(
                CommitteeMeeting.group_id == meeting.group_id, CommitteeMeeting.day <= meeting.day
            )
        ),
    )
    rows = db.execute(
        select(CommitteeTask, func.coalesce(CommitteeItem.confidential, False))
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeTask.item_id)
        .where(
            CommitteeTask.group_id == meeting.group_id,
            (CommitteeTask.meeting_id == meeting.id) | (false() if meeting.imported else earlier),
        )
        .order_by(
            CommitteeTask.meeting_id != meeting.id, CommitteeTask.created_at, CommitteeTask.id
        )
    ).all()
    tasks: list[dict[str, Any]] = []
    for task, confidential in rows:
        assignees = [
            {"name": assignee_label(db, a), "tentative": a.tentative}
            for a in db.scalars(
                select(CommitteeTaskAssignee)
                .where(CommitteeTaskAssignee.task_id == task.id)
                .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
            )
        ]
        entry = jsonable_map(
            {
                "id": task.id,
                "meeting_id": task.meeting_id,
                "item_id": task.item_id,
                "note": task.note,
                "title": task.title,
                "due_on": task.due_on,
                "status": task.status,
                "completed_at": task.completed_at,
                "confidential": bool(confidential),
            }
        )
        entry["assignees"] = assignees
        tasks.append(entry)
    return tasks


def appointment_entry(appointment: CommitteeAppointment) -> dict[str, Any]:
    """Describes an appointment the way the snapshot and the blocks of a meeting show it.

    The project is left out: its name is for readers of the organisation only, the minutes may
    be read by others.

    :param appointment: The appointment.
    :return: JSON-compatible fields.
    """
    return jsonable_map(
        {
            "id": appointment.id,
            "title": appointment.title,
            "host": appointment.host,
            "location": appointment.location,
            "starts_on": appointment.starts_on,
            "ends_on": appointment.ends_on,
            "starts_at": appointment.starts_at,
            "ends_at": appointment.ends_at,
            "meeting_point": appointment.meeting_point,
            "meeting_at": appointment.meeting_at,
            "origin": appointment.origin,
            "status": appointment.status,
            "reply_sent": appointment.reply_sent,
            "terms": appointment.terms,
        }
    )


def birthday_entry(birthday: CommitteeBirthday) -> dict[str, Any]:
    """Describes a birthday the way the snapshot and the blocks of a meeting show it.

    :param birthday: The birthday.
    :return: JSON-compatible fields.
    """
    return jsonable_map(
        {
            "id": birthday.id,
            "name": birthday.name,
            "day": birthday.day,
            "age": birthday.age,
            "member_kind": birthday.member_kind,
            "gift_amount": birthday.gift_amount,
            "serenade": birthday.serenade,
            "visitors": birthday.visitors,
            "done": birthday.done,
        }
    )


def _appointments(db: Session, meeting: CommitteeMeeting) -> list[dict[str, Any]]:
    """Lists the appointments of the block "Termine und Einladungen" as they stand now.

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``appointments.block_appointments`` as entries; none for taken-over minutes (#603).
    """
    if meeting.imported:
        return []
    return [appointment_entry(a) for a in block_appointments(db, meeting)]


def _birthdays(db: Session, meeting: CommitteeMeeting) -> list[dict[str, Any]]:
    """Lists the birthdays of the block "Geburtstage" as they stand now.

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``birthdays.block_birthdays`` as entries; none for taken-over minutes (#603).
    """
    if meeting.imported:
        return []
    return [birthday_entry(b) for b in block_birthdays(db, meeting)]


def block_content(
    db: Session, meeting: CommitteeMeeting
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Gives the content of the blocks of a meeting: from the snapshot once closed, else live.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Appointments and birthdays as entries; a closed meeting shows what its snapshot
        holds, whatever happened to the objects since (birthdays only in minutes closed before
        #1112).
    """
    if meeting.status in (MeetingStatus.SIGNING, MeetingStatus.FINAL) and meeting.snapshot:
        return (
            list(meeting.snapshot.get("appointments", [])),
            list(meeting.snapshot.get("birthdays", [])),
        )
    return _appointments(db, meeting), _birthdays(db, meeting)


def _decision_links(
    db: Session, meeting: CommitteeMeeting, confidential_ids: set
) -> list[dict[str, Any]]:
    """Lists the objects of other modules the decisions of the meeting link to (#772).

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential_ids: Ids of the confidential items of the meeting.
    :return: Links by decision and kind with the title they were linked under; the link of a
        decision of a confidential item is confidential with it.
    """
    rows = db.execute(
        select(CommitteeDecisionLink, CommitteeDecision.item_id)
        .join(CommitteeDecision, CommitteeDecision.id == CommitteeDecisionLink.decision_id)
        .where(CommitteeDecision.meeting_id == meeting.id)
        .order_by(
            CommitteeDecision.year,
            CommitteeDecision.number.is_(None),
            CommitteeDecision.number,
            CommitteeDecision.id,
            CommitteeDecisionLink.kind,
            CommitteeDecisionLink.ref_id,
        )
    )
    return [
        jsonable_map(
            {
                "decision_id": link.decision_id,
                "kind": link.kind,
                "ref_id": str(link.ref_id),
                "label": link.label,
                "confidential": item_id in confidential_ids,
            }
        )
        for link, item_id in rows
    ]


def _links(db: Session, meeting: CommitteeMeeting, confidential_ids: set) -> list[dict[str, Any]]:
    """Lists the objects of other modules the items of the meeting link to, with their kept state.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential_ids: Ids of the confidential items of the meeting.
    :return: Links by item and kind; ``status_snapshot`` is what was taken over earlier.
    """
    rows = db.scalars(
        select(CommitteeItemLink)
        .join(CommitteeItem, CommitteeItem.id == CommitteeItemLink.item_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(
            CommitteeSection.position,
            CommitteeItem.position,
            CommitteeItemLink.kind,
            CommitteeItemLink.ref_id,
        )
    )
    return [
        {
            **jsonable_map(
                {
                    "item_id": link.item_id,
                    "kind": link.kind,
                    "ref_id": str(link.ref_id),
                    "label": link.label,
                    "taken_at": link.taken_at,
                    "confidential": link.item_id in confidential_ids,
                }
            ),
            "status_snapshot": link.status_snapshot,
        }
        for link in rows
    ]
