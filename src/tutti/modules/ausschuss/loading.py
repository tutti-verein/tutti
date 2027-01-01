# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loading committee objects of the group of a request (#592).

Every loader checks the group: an id of another group, or of an object the reader may not see
(confidential, ``visibility.may_see``), raises ``LookupError`` exactly like an id that does not
exist, which routes turn into 404. ``can_confidential`` has no default so no route can forget it.
"""

import uuid

from sqlalchemy.orm import Session, undefer

from tutti.models import (
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBirthday,
    CommitteeDecision,
    CommitteeDocument,
    CommitteeElection,
    CommitteeItem,
    CommitteeLetter,
    CommitteeLetterTemplate,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTask,
    CommitteeTemplate,
    CommitteeTopic,
    Group,
)
from tutti.modules.ausschuss.visibility import may_see


def meeting_in_group(db: Session, group: Group, meeting_id: uuid.UUID) -> CommitteeMeeting:
    """Loads a meeting of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param meeting_id: Id of the meeting.
    :return: The meeting.
    :raises LookupError: when it does not exist in this group.
    """
    # With the stored minutes, so status and minutes of the one meeting come from the same read
    meeting = db.get(CommitteeMeeting, meeting_id, options=[undefer(CommitteeMeeting.snapshot)])
    if meeting is None or meeting.group_id != group.id:
        raise LookupError(meeting_id)
    return meeting


def section_in_group(db: Session, group: Group, section_id: uuid.UUID) -> CommitteeSection:
    """Loads a section of a meeting of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param section_id: Id of the section.
    :return: The section.
    :raises LookupError: when it does not exist in this group.
    """
    section = db.get(CommitteeSection, section_id)
    if section is None or section.group_id != group.id:
        raise LookupError(section_id)
    return section


def item_in_group(
    db: Session, group: Group, item_id: uuid.UUID, *, can_confidential: bool
) -> CommitteeItem:
    """Loads an agenda item of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param item_id: Id of the item.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The item.
    :raises LookupError: when it does not exist in this group or is confidential for the reader.
    """
    item = db.get(CommitteeItem, item_id)
    if (
        item is None
        or item.group_id != group.id
        or not may_see(item.confidential, can_confidential)
    ):
        raise LookupError(item_id)
    return item


def topic_in_group(
    db: Session, group: Group, topic_id: uuid.UUID, *, can_confidential: bool
) -> CommitteeTopic:
    """Loads a topic of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param topic_id: Id of the topic.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The topic.
    :raises LookupError: when it does not exist in this group or is confidential for the reader.
    """
    topic = db.get(CommitteeTopic, topic_id)
    if (
        topic is None
        or topic.group_id != group.id
        or not may_see(topic.confidential, can_confidential)
    ):
        raise LookupError(topic_id)
    return topic


def _item_confidential(db: Session, item_id: uuid.UUID | None) -> bool:
    """Tells whether the item an object hangs at is confidential.

    :param db: Database session.
    :param item_id: Item of a decision, task or document, or none.
    :return: ``True`` for a confidential item; an object without an item is not confidential.
    """
    if item_id is None:
        return False
    item = db.get(CommitteeItem, item_id)
    return item is not None and item.confidential


def decision_in_group(
    db: Session, group: Group, decision_id: uuid.UUID, *, can_confidential: bool
) -> CommitteeDecision:
    """Loads a decision of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param decision_id: Id of the decision.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The decision.
    :raises LookupError: when it does not exist in this group or its item is confidential.
    """
    decision = db.get(CommitteeDecision, decision_id)
    if (
        decision is None
        or decision.group_id != group.id
        or not may_see(_item_confidential(db, decision.item_id), can_confidential)
    ):
        raise LookupError(decision_id)
    return decision


def task_in_group(
    db: Session, group: Group, task_id: uuid.UUID, *, can_confidential: bool
) -> CommitteeTask:
    """Loads a task of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param task_id: Id of the task.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The task.
    :raises LookupError: when it does not exist in this group or its item is confidential.
    """
    task = db.get(CommitteeTask, task_id)
    if (
        task is None
        or task.group_id != group.id
        or not may_see(_item_confidential(db, task.item_id), can_confidential)
    ):
        raise LookupError(task_id)
    return task


def document_in_group(
    db: Session, group: Group, document_id: uuid.UUID, *, can_confidential: bool
) -> CommitteeDocument:
    """Loads a document of a meeting of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param document_id: Id of the document.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The document.
    :raises LookupError: when it does not exist in this group or it or its item is confidential.
    """
    document = db.get(CommitteeDocument, document_id)
    if (
        document is None
        or document.group_id != group.id
        or not may_see(
            document.confidential or _item_confidential(db, document.item_id), can_confidential
        )
    ):
        raise LookupError(document_id)
    return document


def attendance_in_group(db: Session, group: Group, attendance_id: uuid.UUID) -> CommitteeAttendance:
    """Loads an attendance entry of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param attendance_id: Id of the entry.
    :return: The entry.
    :raises LookupError: when it does not exist in this group.
    """
    attendance = db.get(CommitteeAttendance, attendance_id)
    if attendance is None or attendance.group_id != group.id:
        raise LookupError(attendance_id)
    return attendance


def rubric_in_group(db: Session, group: Group, rubric_id: uuid.UUID) -> CommitteeRubric:
    """Loads a rubric of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param rubric_id: Id of the rubric.
    :return: The rubric.
    :raises LookupError: when it does not exist in this group.
    """
    rubric = db.get(CommitteeRubric, rubric_id)
    if rubric is None or rubric.group_id != group.id:
        raise LookupError(rubric_id)
    return rubric


def template_in_group(db: Session, group: Group, template_id: uuid.UUID) -> CommitteeTemplate:
    """Loads a template of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param template_id: Id of the template.
    :return: The template.
    :raises LookupError: when it does not exist in this group.
    """
    template = db.get(CommitteeTemplate, template_id)
    if template is None or template.group_id != group.id:
        raise LookupError(template_id)
    return template


def office_in_group(db: Session, group: Group, office_id: uuid.UUID) -> CommitteeOffice:
    """Loads an office of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param office_id: Id of the office.
    :return: The office.
    :raises LookupError: when it does not exist in this group.
    """
    office = db.get(CommitteeOffice, office_id)
    if office is None or office.group_id != group.id:
        raise LookupError(office_id)
    return office


def seat_in_group(db: Session, group: Group, seat_id: uuid.UUID) -> CommitteeSeat:
    """Loads a seat of the line-up of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param seat_id: Id of the seat.
    :return: The seat.
    :raises LookupError: when it does not exist in this group.
    """
    seat = db.get(CommitteeSeat, seat_id)
    if seat is None or seat.group_id != group.id:
        raise LookupError(seat_id)
    return seat


def appointment_in_group(
    db: Session, group: Group, appointment_id: uuid.UUID
) -> CommitteeAppointment:
    """Loads an appointment or invitation of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param appointment_id: Id of the appointment.
    :return: The appointment.
    :raises LookupError: when it does not exist in this group.
    """
    appointment = db.get(CommitteeAppointment, appointment_id)
    if appointment is None or appointment.group_id != group.id:
        raise LookupError(appointment_id)
    return appointment


def birthday_in_group(db: Session, group: Group, birthday_id: uuid.UUID) -> CommitteeBirthday:
    """Loads a birthday of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param birthday_id: Id of the birthday.
    :return: The birthday.
    :raises LookupError: when it does not exist in this group.
    """
    birthday = db.get(CommitteeBirthday, birthday_id)
    if birthday is None or birthday.group_id != group.id:
        raise LookupError(birthday_id)
    return birthday


def election_in_group(
    db: Session, group: Group, meeting: CommitteeMeeting, election_id: uuid.UUID
) -> CommitteeElection:
    """Loads an election of a meeting of the group (#755).

    :param db: Database session.
    :param group: Group of the request.
    :param meeting: The meeting, loaded with ``meeting_in_group``.
    :param election_id: Id of the election.
    :return: The election.
    :raises LookupError: when it does not exist in this group or belongs to another meeting.
    """
    election = db.get(CommitteeElection, election_id)
    if election is None or election.group_id != group.id or election.meeting_id != meeting.id:
        raise LookupError(election_id)
    return election


def letter_in_group(db: Session, group: Group, letter_id: uuid.UUID) -> CommitteeLetter:
    """Loads a letter of the group (#1433).

    :param db: Database session.
    :param group: Group of the request.
    :param letter_id: Id of the letter.
    :return: The letter.
    :raises LookupError: when it does not exist in this group.
    """
    letter = db.get(CommitteeLetter, letter_id)
    if letter is None or letter.group_id != group.id:
        raise LookupError(letter_id)
    return letter


def letter_template_in_group(
    db: Session, group: Group, template_id: uuid.UUID
) -> CommitteeLetterTemplate:
    """Loads a template of a letter of the group (#1433).

    :param db: Database session.
    :param group: Group of the request.
    :param template_id: Id of the template.
    :return: The template.
    :raises LookupError: when it does not exist in this group.
    """
    template = db.get(CommitteeLetterTemplate, template_id)
    if template is None or template.group_id != group.id:
        raise LookupError(template_id)
    return template
