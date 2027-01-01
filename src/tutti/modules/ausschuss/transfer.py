# SPDX-License-Identifier: AGPL-3.0-or-later
"""The committee in the account export and import (#592).

``tutti.groups.account_export`` writes what ``export_group`` returns as ``modules.ausschuss`` of a
group into ``export.json``, ``tutti.groups.account_import`` hands it back to ``import_group`` on
the new installation (``ACCOUNT_TRANSFER``, the hook ``ModuleSpec.account_transfer``). The part
holds every table of the module: seats, rubrics, templates with their sections, the topic store,
meetings with attendance, sections, items, decisions, tasks with their people, signatures and
links to objects of other modules, the appointments and birthdays of the group and its letters with
address book and templates (``letter_transfer.py``, #1433). The history
of meetings, items, topics, decisions and tasks is generic and travels with the core, keyed by
the ids ``import_group`` puts into ``objects``; documents and photos of meetings travel as files
through ``export_files`` and ``import_files``.

People: members are not part of the export, only their display names (``members``). A person of
the minutes (seat, chair, minute taker, attendance, requester, responsible, signing person) that
was a member is linked to the membership of the new group whose member has the same display name;
otherwise the name stays as free text, the way the minutes showed it. Who closed the minutes, who
ticked a task off or who was logged in when somebody signed is an account and is not taken over.
Not exported: the deletion records of the sync (``CommitteeSyncDeletion``), which only tell an app
what to forget and mean nothing on a new installation. The hand-over of a task to a project of
the organisation travels as kind and id and is mapped to the new task.
Drawn signatures (``drawing``, an SVG path) travel in this export and nowhere else: the snapshot of
a meeting, the CSV table and the API carry no drawing.

Links to objects of other modules (``committee_item_links``, ``committee_decision_links``, #772)
name a project of the organisation. The organisation is imported before and registers its new
projects in ``objects``, so a link is mapped to the new project; a project that is not in the
archive leaves a link to a project that is gone (title and kept state stay), because
the old number belongs to another group.

The archive is untrusted: every entry is read like a form, each in a savepoint of its own, and
what does not fit is left out with a German note for the person importing; a broken entry never
stops the import.
"""

import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session, undefer

from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.groups.table_helpers import stored_file_path
from tutti.groups.transfer_kinds import (
    AccountTransfer,
    ArchiveReader,
    ArchiveWriter,
    CsvTable,
    ImportedGroup,
    Objects,
)
from tutti.history.service import jsonable
from tutti.i18n import _, ngettext
from tutti.markdown_text import is_web_link
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    AttachmentKind,
    AttendanceStatus,
    BylawKind,
    BylawStatus,
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBirthday,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeOffice,
    CommitteeRubric,
    CommitteeRubricResponsible,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSettings,
    CommitteeSignature,
    CommitteeStoredId,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    CommitteeTemplate,
    CommitteeTemplateSection,
    CommitteeTopic,
    CommitteeTopicResponsible,
    DecisionKind,
    DecisionResult,
    Group,
    ItemOutcome,
    Majority,
    MeetingKind,
    MeetingStatus,
    Membership,
    OfficeAppointment,
    QuorumMode,
    SeatKind,
    Serenade,
    SignatureKind,
    SignatureRole,
    TopicStatus,
    User,
)
from tutti.modules.ausschuss import (
    bylaws,
    events,  # noqa: F401  (registers the change numbers)
)
from tutti.modules.ausschuss.appointments import ANSWERED, PROJECT_LINK_KIND, check_status
from tutti.modules.ausschuss.assembly_rules import (
    MAX_DAYS,
    AssemblyRules,
    apply_assembly,
    assembly_rules_of,
    checked_assembly,
)
from tutti.modules.ausschuss.birthdays import normalise_member_kind
from tutti.modules.ausschuss.bylaws import MAX_HEADING, MAX_NUMBER, ParagraphInput, SectionInput
from tutti.modules.ausschuss.common import MAX_TEXT, assignee_label
from tutti.modules.ausschuss.documents import MAX_DOCUMENTS, file_key, is_link, preview_key
from tutti.modules.ausschuss.history import (
    APPOINTMENT_KIND,
    DECISION_KIND,
    ITEM_KIND,
    MEETING_KIND,
    TASK_KIND,
    TOPIC_KIND,
)
from tutti.modules.ausschuss.letter_transfer import (
    export_letter_files,
    export_letters,
    import_letter_files,
    import_letters,
    imported_letterhead,
)
from tutti.modules.ausschuss.project_links_out import ProjectStandOut
from tutti.modules.ausschuss.quorum import Rules, apply_rules, checked_rules, rules_of
from tutti.modules.ausschuss.signature_checksum import seal
from tutti.modules.ausschuss.signature_drawing import MAX_DRAWING, checked_drawing
from tutti.modules.ausschuss.visibility import confidential_object_ids
from tutti.project_links.kinds import ProjectStand
from tutti.purchase import clean_filename

# What a broken value of the archive raises while it is read; ``DataError`` and ``IntegrityError``
# are what Postgres answers to a value the checks let through
BROKEN = (
    LookupError,
    ValueError,
    ArithmeticError,
    TypeError,
    AttributeError,
    IntegrityError,
    DataError,
)
# Longest texts, as the columns hold them
MAX_NAME = 200
MAX_URL = 500
# Largest position taken over; a larger one is a broken archive, not a long list
MAX_POSITION = 100_000
# Kind of the object a task is handed over to: a task of a project of the organisation
HANDOVER_KIND = "organisation.task"
# Largest stored state of a linked object taken over, as JSON text
MAX_STATUS_SNAPSHOT = 4000
# Largest snapshot of a meeting taken over, as JSON text; a real one is far smaller than this
MAX_MEETING_SNAPSHOT = 2_000_000
# An id in the text of a snapshot
UUID_TEXT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


# --- Export ---------------------------------------------------------------------------------


def _id(value: uuid.UUID | None) -> str | None:
    """Writes an id of this installation for the archive.

    :param value: The id or ``None``.
    :return: Its text or ``None``.
    """
    return str(value) if value is not None else None


def _who(names: dict[uuid.UUID, str], membership_id: uuid.UUID | None, name: str | None) -> dict:
    """Describes a person of the minutes: membership and the name as the minutes show it.

    :param names: Display names of the members of the group by membership id.
    :param membership_id: Membership of the group, or ``None``.
    :param name: Stored free-text name.
    :return: ``{"member": id or None, "name": text or None}``.
    """
    shown = names.get(membership_id) if membership_id is not None else None
    return {"member": _id(membership_id), "name": shown or name}


def _rows[T](db: Session, table: type[T], column: Any, value: uuid.UUID, *order: Any) -> list[T]:
    """Loads the rows of one parent in a fixed order.

    :param db: Database session.
    :param table: Model of the rows.
    :param column: Column naming the parent.
    :param value: Id of the parent.
    :param order: Columns to sort by; the id breaks ties.
    :return: The rows.
    """
    # With every column: the archive takes the stored minutes of all meetings
    query = select(table).where(column == value).options(undefer("*"))
    return list(db.scalars(query.order_by(*order, table.id)))  # type: ignore[attr-defined]


def _responsibles_by_parent(
    db: Session, table: type, group_id: uuid.UUID, names: dict[uuid.UUID, str]
) -> dict[uuid.UUID, list[dict]]:
    """Lists the members responsible for all rubrics or topics of a group in one query (#842).

    :param db: Database session.
    :param table: `CommitteeRubricResponsible` or `CommitteeTopicResponsible`.
    :param group_id: The group.
    :param names: Display names of the members by membership id.
    :return: By id of the rubric or topic, one `{"member", "name"}` entry per member in a fixed
        order; a parent without any is missing.
    """
    column = table.rubric_id if table is CommitteeRubricResponsible else table.topic_id
    found: dict[uuid.UUID, list[dict]] = {}
    for each in _rows(db, table, table.group_id, group_id, table.created_at):
        found.setdefault(getattr(each, column.key), []).append(
            _who(names, each.membership_id, None)
        )
    return found


def _meeting_data(db: Session, meeting: CommitteeMeeting, names: dict) -> dict[str, Any]:
    """Describes one meeting with everything that hangs on it.

    :param db: Database session.
    :param meeting: The meeting.
    :param names: Display names of the members by membership id.
    :return: JSON-compatible description.
    """
    sections = []
    for section in _rows(
        db, CommitteeSection, CommitteeSection.meeting_id, meeting.id, CommitteeSection.position
    ):
        items = _rows(
            db, CommitteeItem, CommitteeItem.section_id, section.id, CommitteeItem.position
        )
        sections.append(
            {
                "id": str(section.id),
                "rubric": _id(section.rubric_id),
                "name": section.name,
                "position": section.position,
                "blocks": list(section.blocks or []),
                "items": [
                    {
                        "id": str(item.id),
                        "topic": _id(item.topic_id),
                        "title": item.title,
                        "preparation": item.preparation,
                        "result": item.result,
                        "confidential": item.confidential,
                        "position": item.position,
                        "outcome": item.outcome.value,
                    }
                    for item in items
                ],
            }
        )
    tasks = []
    for task in _rows(
        db, CommitteeTask, CommitteeTask.meeting_id, meeting.id, CommitteeTask.created_at
    ):
        assignees = _rows(
            db,
            CommitteeTaskAssignee,
            CommitteeTaskAssignee.task_id,
            task.id,
            CommitteeTaskAssignee.created_at,
        )
        tasks.append(
            {
                "id": str(task.id),
                "item": _id(task.item_id),
                "title": task.title,
                "note": task.note,
                "due_on": jsonable(task.due_on),
                "status": task.status.value,
                "completed_at": jsonable(task.completed_at),
                # Where the task was handed over to; the import maps it to the new object
                "handover": (
                    {"kind": task.handover_kind, "id": str(task.handover_id)}
                    if task.handover_id is not None
                    else None
                ),
                "assignees": [
                    {
                        # A seat travels with its id and its label as the name to fall back on
                        **(
                            {
                                "member": None,
                                "name": assignee_label(db, each),
                                "seat": str(each.seat_id),
                            }
                            if each.seat_id is not None
                            else _who(names, each.membership_id, each.name)
                        ),
                        "tentative": each.tentative,
                    }
                    for each in assignees
                ],
            }
        )
    decision_links = db.scalars(
        select(CommitteeDecisionLink)
        .join(CommitteeDecision, CommitteeDecision.id == CommitteeDecisionLink.decision_id)
        .where(CommitteeDecision.meeting_id == meeting.id)
        .order_by(
            CommitteeDecisionLink.kind, CommitteeDecisionLink.ref_id, CommitteeDecisionLink.id
        )
    )
    links = db.scalars(
        select(CommitteeItemLink)
        .join(CommitteeItem, CommitteeItem.id == CommitteeItemLink.item_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeItemLink.kind, CommitteeItemLink.ref_id, CommitteeItemLink.id)
    )
    return {
        "id": str(meeting.id),
        "title": meeting.title,
        "day": jsonable(meeting.day),
        "starts_at": jsonable(meeting.starts_at),
        "ends_at": jsonable(meeting.ends_at),
        "location": meeting.location,
        "online_url": meeting.online_url,
        "status": meeting.status.value,
        "imported": meeting.imported,
        "rules": _rules_json(meeting),
        "assembly": _assembly_json(meeting),
        "published_on": jsonable(meeting.published_on),
        "voters_present": meeting.voters_present,
        "guests": meeting.guests,
        "elections": [_election_json(db, names, each) for each in _election_rows(db, meeting)],
        "chair": _who(names, meeting.chair_membership_id, meeting.chair_name),
        "minutes_by": _who(names, meeting.minutes_by_membership_id, meeting.minutes_by_name),
        "template": _id(meeting.template_id),
        "previous": _id(meeting.previous_meeting_id),
        "finalised_at": jsonable(meeting.finalised_at),
        "snapshot": meeting.snapshot,
        "attendances": [
            {**_who(names, each.membership_id, each.name), "status": each.status.value}
            for each in _rows(
                db,
                CommitteeAttendance,
                CommitteeAttendance.meeting_id,
                meeting.id,
                CommitteeAttendance.created_at,
            )
        ],
        "sections": sections,
        "decisions": [
            {
                "id": str(each.id),
                "item": _id(each.item_id),
                "year": each.year,
                "number": each.number,
                "text": each.text,
                "result": each.result.value,
                "votes_yes": each.votes_yes,
                "votes_no": each.votes_no,
                "votes_abstain": each.votes_abstain,
                "majority": each.majority.value,
                "casting_vote_used": each.casting_vote_used,
                "casting_vote_for": each.casting_vote_for.value if each.casting_vote_for else None,
                "quorate": each.quorate_at_decision,
                "amount": str(each.amount) if each.amount is not None else None,
                "condition": each.condition,
                "kind": each.kind.value,
                "discharge_body": each.discharge_body,
                "announced": each.announced,
                "bylaw_version": _id(each.bylaw_version_id),
                "replaced_by": _id(each.replaced_by_id),
            }
            for each in _rows(
                db,
                CommitteeDecision,
                CommitteeDecision.meeting_id,
                meeting.id,
                CommitteeDecision.year,
                CommitteeDecision.number.is_(None),
                CommitteeDecision.number,
                CommitteeDecision.created_at,
            )
        ],
        "tasks": tasks,
        # The drawing of a signature belongs in this export and in no other place (#772)
        "signatures": [
            {
                "role": each.role.value,
                "role_label": each.role_label,
                **_who(names, each.membership_id, each.name),
                "signer_name": each.signer_name,
                "on_device_name": each.on_device_name,
                "kind": each.kind.value,
                "drawing": each.drawing,
                "snapshot_sha256": each.snapshot_sha256,
                "signed_at": jsonable(each.signed_at),
                "revoked_at": jsonable(each.revoked_at),
                "revoked_reason": each.revoked_reason,
                "version": str(each.meeting_version_id) if each.meeting_version_id else None,
            }
            for each in _rows(
                db,
                CommitteeSignature,
                CommitteeSignature.meeting_id,
                meeting.id,
                CommitteeSignature.signed_at,
            )
        ],
        # Closed snapshots of minutes that were opened again (#756), with the revoked signatures
        "versions": [
            {
                "id": str(each.id),
                "snapshot": each.snapshot,
                "snapshot_sha256": each.snapshot_sha256,
                "finalised_at": jsonable(each.finalised_at),
                "reopened_at": jsonable(each.reopened_at),
                "reopened_reason": each.reopened_reason,
            }
            for each in _rows(
                db,
                CommitteeMeetingVersion,
                CommitteeMeetingVersion.meeting_id,
                meeting.id,
                CommitteeMeetingVersion.reopened_at,
            )
        ],
        "links": [
            {
                "item": str(each.item_id),
                "kind": each.kind,
                "ref_id": str(each.ref_id),
                "label": each.label,
                "status_snapshot": each.status_snapshot,
                "taken_at": jsonable(each.taken_at),
            }
            for each in links
        ],
        "decision_links": [
            {
                "decision": str(each.decision_id),
                "kind": each.kind,
                "ref_id": str(each.ref_id),
                "label": each.label,
            }
            for each in decision_links
        ],
    }


def _bylaw_data(db: Session, bylaw: CommitteeBylaw) -> dict[str, Any]:
    """Describes a regulation with all its versions and their outline (#752).

    :param db: Database session.
    :param bylaw: The regulation.
    :return: JSON-compatible description.
    """
    versions = []
    for version in _rows(
        db,
        CommitteeBylawVersion,
        CommitteeBylawVersion.bylaw_id,
        bylaw.id,
        CommitteeBylawVersion.created_at,
    ):
        versions.append(
            {
                "id": str(version.id),
                "status": version.status.value,
                "label": version.label,
                "adopted_on": jsonable(version.adopted_on),
                "adopted_by": version.adopted_by,
                "in_force_from": jsonable(version.in_force_from),
                "decision": _id(version.decision_id),
                "based_on": _id(version.based_on_id),
                "sections": [
                    {
                        "number": section.number,
                        "heading": section.heading,
                        "paragraphs": [
                            {"number": each.number, "text": each.text}
                            for each in _rows(
                                db,
                                CommitteeBylawParagraph,
                                CommitteeBylawParagraph.section_id,
                                section.id,
                                CommitteeBylawParagraph.sort,
                            )
                        ],
                    }
                    for section in _rows(
                        db,
                        CommitteeBylawSection,
                        CommitteeBylawSection.version_id,
                        version.id,
                        CommitteeBylawSection.sort,
                    )
                ],
            }
        )
    return {
        "id": str(bylaw.id),
        "kind": bylaw.kind.value,
        "title": bylaw.title,
        "sort": bylaw.sort,
        "versions": versions,
    }


def _stored_ids(
    db: Session, group: Group, meetings: list[CommitteeMeeting]
) -> list[dict[str, Any]]:
    """Lists what the import must know about ids in stored minutes beyond the objects (#1118).

    Those are the former ids in minutes this group has imported itself, what was confidential and
    is gone, and what is confidential now: the import may have to skip a broken object, and its
    text in the minutes must not show then.

    :param db: Database session.
    :param group: The group.
    :param meetings: Its meetings.
    :return: ``id`` as the minutes name it, ``object`` with the id of the object here or ``None``
        when it is gone, and whether it is ``confidential``.
    """
    versions = db.scalars(
        select(CommitteeMeetingVersion.snapshot).where(CommitteeMeetingVersion.group_id == group.id)
    )
    named = _named_in([*(meeting.snapshot for meeting in meetings), *versions])
    living: set[uuid.UUID] = set()
    for table in (CommitteeItem, CommitteeTopic, CommitteeDecision, CommitteeTask):
        living.update(db.scalars(select(table.id).where(table.group_id == group.id)))
    former = {
        row.stored_id: row.object_id
        for row in db.scalars(
            select(CommitteeStoredId).where(CommitteeStoredId.group_id == group.id)
        )
        if row.object_id in living
    }
    confidential = confidential_object_ids(db, group.id)
    objects: dict[uuid.UUID, uuid.UUID | None] = {
        each: each if each in living else None for each in confidential & named
    }
    return [
        {
            "id": str(stored),
            "object": str(target) if target is not None else None,
            "confidential": stored in confidential,
        }
        for stored, target in sorted((objects | former).items())
    ]


def _named_in(snapshots: Iterable[Any]) -> set[uuid.UUID]:
    """Collects every id that stored minutes name.

    :param snapshots: Snapshots of meetings and earlier versions, ``None`` for open minutes.
    :return: The ids.
    """
    found: set[uuid.UUID] = set()
    for snapshot in snapshots:
        if snapshot:
            found.update(uuid.UUID(each) for each in UUID_TEXT.findall(json.dumps(snapshot)))
    return found


def export_group(db: Session, group: Group) -> dict[str, Any]:
    """Describes the committee of a group: setup, meetings, topics, appointments and birthdays.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible description; ids are those of this installation, the import maps
        them.
    """
    members = db.execute(
        select(Membership.id, User.display_name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id)
        .order_by(Membership.id)
    ).all()
    names = {row[0]: row[1] for row in members}
    rubric_responsibles = _responsibles_by_parent(db, CommitteeRubricResponsible, group.id, names)
    topic_responsibles = _responsibles_by_parent(db, CommitteeTopicResponsible, group.id, names)
    templates = _rows(
        db, CommitteeTemplate, CommitteeTemplate.group_id, group.id, CommitteeTemplate.name
    )
    meetings = _rows(
        db,
        CommitteeMeeting,
        CommitteeMeeting.group_id,
        group.id,
        CommitteeMeeting.day,
        CommitteeMeeting.created_at,
    )
    return {
        **export_letters(db, group),
        "stored_ids": _stored_ids(db, group, meetings),
        "members": [{"id": str(row[0]), "name": row[1]} for row in members],
        "offices": [
            {
                "id": str(each.id),
                "name": each.name,
                "seats_min": each.seats_min,
                "seats_max": each.seats_max,
                "in_committee": each.in_committee,
                "appointment": each.appointment.value,
                "term_years": each.term_years,
                "is_chair": each.is_chair,
                "position": each.position,
                "bylaw_ref": each.bylaw_ref,
            }
            for each in _rows(
                db, CommitteeOffice, CommitteeOffice.group_id, group.id, CommitteeOffice.position
            )
        ],
        "office_settings": _settings_entry(db.get(CommitteeSettings, group.id)),
        "seats": [
            {
                "id": str(each.id),
                "office": str(each.office_id) if each.office_id else None,
                "kind": each.kind.value,
                "elected_on": jsonable(each.elected_on),
                "elected_until": jsonable(each.elected_until),
                **_who(names, each.membership_id, each.name),
                "short_name": each.short_name,
                "function": each.function,
                "position": each.position,
                "active_from": jsonable(each.active_from),
                "active_to": jsonable(each.active_to),
            }
            for each in _rows(
                db, CommitteeSeat, CommitteeSeat.group_id, group.id, CommitteeSeat.position
            )
        ],
        "rubrics": [
            {
                "id": str(each.id),
                "name": each.name,
                "position": each.position,
                "archived": each.archived,
                "responsibles": rubric_responsibles.get(each.id, []),
            }
            for each in _rows(
                db, CommitteeRubric, CommitteeRubric.group_id, group.id, CommitteeRubric.position
            )
        ],
        "templates": [
            {
                "id": str(template.id),
                "name": template.name,
                "title": template.title,
                "location": template.location,
                "starts_at": jsonable(template.starts_at),
                "ends_at": jsonable(template.ends_at),
                "is_default": template.is_default,
                "rules": _rules_json(template),
                "assembly": _assembly_json(template),
                "sections": [
                    {
                        "rubric": str(each.rubric_id),
                        "position": each.position,
                        "blocks": list(each.blocks or []),
                        "preset": each.preset,
                    }
                    for each in _rows(
                        db,
                        CommitteeTemplateSection,
                        CommitteeTemplateSection.template_id,
                        template.id,
                        CommitteeTemplateSection.position,
                    )
                ],
            }
            for template in templates
        ],
        "topics": [
            {
                "id": str(each.id),
                "title": each.title,
                "description": each.description,
                "rubric": _id(each.rubric_id),
                "status": each.status.value,
                "requested_by": _who(
                    names, each.requested_by_membership_id, each.requested_by_name
                ),
                "wanted_for": jsonable(each.wanted_for),
                "confidential": each.confidential,
                "is_motion": each.is_motion,
                "received_on": jsonable(each.received_on),
                "motion_by": each.motion_by,
                "responsibles": topic_responsibles.get(each.id, []),
            }
            for each in _rows(
                db, CommitteeTopic, CommitteeTopic.group_id, group.id, CommitteeTopic.created_at
            )
        ],
        "meetings": [_meeting_data(db, meeting, names) for meeting in meetings],
        "bylaws": [
            _bylaw_data(db, each)
            for each in _rows(
                db, CommitteeBylaw, CommitteeBylaw.group_id, group.id, CommitteeBylaw.sort
            )
        ],
        "appointments": [
            {
                "id": str(each.id),
                "title": each.title,
                "host": each.host,
                "location": each.location,
                "starts_on": jsonable(each.starts_on),
                "ends_on": jsonable(each.ends_on),
                "starts_at": jsonable(each.starts_at),
                "ends_at": jsonable(each.ends_at),
                "meeting_point": each.meeting_point,
                "meeting_at": jsonable(each.meeting_at),
                "origin": each.origin.value,
                "status": each.status.value,
                "reply_sent": each.reply_sent,
                "terms": each.terms,
                "note": each.note,
                "project": str(each.link_id) if each.link_id else None,
            }
            for each in _rows(
                db,
                CommitteeAppointment,
                CommitteeAppointment.group_id,
                group.id,
                CommitteeAppointment.starts_on,
            )
        ],
        "birthdays": [
            {
                "name": each.name,
                "day": jsonable(each.day),
                "age": each.age,
                "member_kind": each.member_kind,
                "gift_amount": str(each.gift_amount) if each.gift_amount is not None else None,
                "serenade": each.serenade.value,
                "visitors": each.visitors,
                "done": each.done,
            }
            for each in _rows(
                db,
                CommitteeBirthday,
                CommitteeBirthday.group_id,
                group.id,
                CommitteeBirthday.day,
            )
        ],
    }


# --- Reading the archive --------------------------------------------------------------------


def _entries(data: Any, key: str) -> list[dict[str, Any]]:
    """Reads a list of entries of the archive, leaving out what is no object.

    :param data: An object of the archive.
    :param key: Name of the list.
    :return: The entries that are objects.
    """
    value = data.get(key) if isinstance(data, dict) else None
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _text(value: Any, limit: int = MAX_NAME) -> str | None:
    """Reads an optional text of the archive and refuses one that is too long.

    :param value: Value from ``export.json``.
    :param limit: Longest text allowed.
    :return: The text, ``None`` for empty values.
    :raises TypeError: for something that is no text.
    :raises ValueError: for a text with a NUL character or one that is too long.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(value)
    if "\x00" in value or len(value) > limit:
        raise ValueError(value[:40])
    return value or None


def _required(value: Any, limit: int = MAX_NAME) -> str:
    """Reads a text of the archive that must be there.

    :param value: Value from ``export.json``.
    :param limit: Longest text allowed.
    :return: The text.
    :raises ValueError: for an empty or too long text.
    """
    text = _text(value, limit)
    if text is None or not text.strip():
        raise ValueError("empty")
    return text


def _day(value: Any) -> date | None:
    """Parses an ISO day of the archive.

    :param value: ``YYYY-MM-DD`` or empty.
    :return: The day, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return date.fromisoformat(str(value)) if value else None


def _clock(value: Any) -> time | None:
    """Parses a time of day of the archive.

    :param value: ``HH:MM`` or ``HH:MM:SS`` or empty.
    :return: The time, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return time.fromisoformat(str(value)) if value else None


def _moment(value: Any) -> datetime | None:
    """Parses an ISO timestamp of the archive, keeping only ones with a zone.

    :param value: Timestamp or empty.
    :return: The timestamp, ``None`` when empty or without a zone.
    :raises ValueError: for a broken timestamp.
    """
    if not value:
        return None
    moment = datetime.fromisoformat(str(value))
    return moment if moment.tzinfo is not None else None


def _whole(value: Any, low: int, high: int, default: int | None = None) -> int | None:
    """Reads a whole number of the archive within bounds.

    :param value: Number or empty.
    :param low: Smallest number allowed.
    :param high: Largest number allowed.
    :param default: Number for an empty value.
    :return: The number, ``default`` when empty.
    :raises ValueError: for a number outside the bounds or something that is no number.
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(value)
    if not low <= value <= high:
        raise ValueError(value)
    return value


def _amount(value: Any) -> Decimal | None:
    """Reads an amount in euros of the archive.

    :param value: Text or number, or empty.
    :return: The amount rounded to cents, ``None`` when empty.
    :raises ValueError: for something that is no amount or too large.
    """
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise ValueError(value) from error
    if abs(amount) >= Decimal("10") ** 10:
        raise ValueError(value)
    return amount


def _flag(value: Any) -> bool:
    """Reads a yes-no value of the archive.

    :param value: ``True`` or ``False``.
    :return: The value.
    :raises TypeError: for anything else.
    """
    if not isinstance(value, bool):
        raise TypeError(value)
    return value


def _maybe_flag(value: Any) -> bool | None:
    """Reads a yes-no value of the archive that may be unknown.

    :param value: ``True``, ``False`` or ``None``.
    :return: The value.
    :raises TypeError: for anything else.
    """
    return None if value is None else _flag(value)


def _vote_result(value: Any) -> DecisionResult | None:
    """Reads the result of a deciding vote of the archive.

    :param value: ``accepted``, ``rejected`` or empty.
    :return: The result, ``None`` when empty.
    :raises ValueError: for any other value.
    """
    return DecisionResult(str(value)) if value else None


def _assembly_json(source: CommitteeTemplate | CommitteeMeeting) -> dict[str, Any]:
    """Writes kind and rules of a general meeting (#755) of a template or a meeting.

    :param source: The template or meeting.
    :return: The values by field name, the kind as its value.
    """
    rules = assembly_rules_of(source)
    return {
        "kind": rules.kind.value,
        "notice_days": rules.notice_days,
        "notice_form": rules.notice_form,
        "motion_days": rules.motion_days,
        "extraordinary": rules.extraordinary,
    }


def _assembly(value: Any) -> AssemblyRules:
    """Reads kind and rules of a general meeting; an archive from before #755 has none.

    :param value: ``assembly`` of a template or meeting, or ``None``.
    :return: The rules, committee defaults when there are none.
    :raises ValueError: for a number outside the periods.
    """
    if not isinstance(value, dict):
        return AssemblyRules()
    return checked_assembly(
        AssemblyRules(
            kind=MeetingKind(str(value.get("kind", MeetingKind.COMMITTEE.value))),
            notice_days=_whole(value.get("notice_days"), 0, MAX_DAYS),
            notice_form=_text(value.get("notice_form"), 200),
            motion_days=_whole(value.get("motion_days"), 0, MAX_DAYS),
            extraordinary=_flag(value.get("extraordinary", False)),
        )
    )


def _election_rows(db: Session, meeting: CommitteeMeeting) -> list[CommitteeElection]:
    """Loads the elections of a meeting in their order.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The elections.
    """
    return _rows(
        db,
        CommitteeElection,
        CommitteeElection.meeting_id,
        meeting.id,
        CommitteeElection.position,
        CommitteeElection.created_at,
    )


def _election_json(
    db: Session, names: dict[uuid.UUID, str], election: CommitteeElection
) -> dict[str, Any]:
    """Describes the result of an election with its candidates for the export (#755).

    :param db: Database session.
    :param names: Display names of the members of the group by membership id.
    :param election: The election.
    :return: The values; offices and seats by their id in the export.
    """
    return {
        "id": str(election.id),
        "office": _id(election.office_id),
        "office_name": election.office_name,
        "seat": _id(election.seat_id),
        "position": election.position,
        "by_election": election.by_election,
        "term_starts_on": jsonable(election.term_starts_on),
        "accepted": election.accepted,
        "adopted_seat": _id(election.adopted_seat_id),
        "adopted_at": jsonable(election.adopted_at),
        "candidates": [
            {
                **_who(names, each.membership_id, each.name),
                "votes": each.votes,
                "elected": each.elected,
                "position": each.position,
            }
            for each in _rows(
                db,
                CommitteeElectionCandidate,
                CommitteeElectionCandidate.election_id,
                election.id,
                CommitteeElectionCandidate.position,
            )
        ],
    }


def _rules_json(source: CommitteeTemplate | CommitteeMeeting) -> dict[str, Any]:
    """Writes the rules of procedure of a template or a meeting (#754) for the export.

    :param source: The template or meeting.
    :return: The rules by field name, enums as their value.
    """
    rules = rules_of(source)
    return {
        "quorum_mode": rules.quorum_mode.value,
        "quorum_numerator": rules.quorum_numerator,
        "quorum_denominator": rules.quorum_denominator,
        "online_counts": rules.online_counts,
        "default_majority": rules.default_majority.value,
        "casting_vote": rules.casting_vote,
        "chair_from_offices": rules.chair_from_offices,
        "signature_lines": list(rules.signature_lines),
    }


def _rules(value: Any) -> Rules:
    """Reads the rules of procedure of the archive; an archive from before #754 has none.

    :param value: ``rules`` of a template or meeting, or ``None``.
    :return: The rules, the neutral defaults when there are none.
    :raises TypeError: for something that is no mapping or a wrong type inside.
    :raises ValueError: for a value outside the rules (a share above 1, an unknown role).
    """
    if value is None:
        return Rules()
    if not isinstance(value, dict):
        raise TypeError(value)
    lines = value.get("signature_lines", list(Rules().signature_lines))
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise TypeError(lines)
    return checked_rules(
        Rules(
            quorum_mode=QuorumMode(str(value.get("quorum_mode", QuorumMode.SHARE.value))),
            quorum_numerator=int(_whole(value.get("quorum_numerator"), 1, 100, 1) or 1),
            quorum_denominator=int(_whole(value.get("quorum_denominator"), 1, 100, 2) or 2),
            online_counts=_flag(value.get("online_counts", True)),
            default_majority=Majority(str(value.get("default_majority", Majority.SIMPLE.value))),
            casting_vote=_flag(value.get("casting_vote", False)),
            chair_from_offices=_flag(value.get("chair_from_offices", False)),
            signature_lines=tuple(lines),
        )
    )


def _blocks(value: Any) -> list[str]:
    """Reads the building blocks of a section.

    :param value: List of short texts, or empty.
    :return: The blocks, at most ten.
    :raises TypeError: for something that is no list.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise TypeError(value)
    return [_required(each, 32) for each in value[:10]]


def _drawing(value: Any) -> str | None:
    """Reads the drawn signature, an SVG path.

    :param value: Path text, or empty.
    :return: The path, ``None`` when empty.
    :raises ValueError: for a path with anything but the path commands and numbers of
        ``signing.checked_drawing`` (``CommitteeError`` is one), or a huge one.
    """
    text = _text(value, MAX_DRAWING)
    if text is None:
        return None
    return checked_drawing(text)


def _quoted(value: Any) -> str:
    """Names an entry of the archive in a note, short and safe.

    :param value: Its name or title.
    :return: The name in German quotation marks, at most 80 characters.
    """
    return f"„{str(value or '')[:80]}“"


def _attempt[T](db: Session, notes: list[str], label: str, write: Callable[[], T]) -> T | None:
    """Writes one entry of the archive in a savepoint of its own.

    :param db: Database session.
    :param notes: Collects what could not be taken over.
    :param label: German name of the entry for the note, e.g. ``Beschluss „Kaufen!“``.
    :param write: Writes the entry; raises for one that does not fit.
    :return: What ``write`` returned, ``None`` when the entry was left out with a note.
    """
    try:
        with db.begin_nested():
            result = write()
            db.flush()
            return result
    except BROKEN:
        notes.append(_("{label} übersprungen: ungültige Angaben.").format(label=label))
        return None


class _Import:
    """The state of the import of one group: new ids by the id in the export, members, notes.

    :param db: Database session.
    :param group: The new group.
    :param objects: New ids of the account, filled for the history and the files.
    :param notes: Collects what could not be taken over.
    :param data: The part of the group as the export wrote it.
    """

    def __init__(
        self, db: Session, group: Group, objects: Objects, notes: list[str], data: dict[str, Any]
    ) -> None:
        self.db = db
        self.group = group
        self.objects = objects
        self.notes = notes
        self.members = self._members(_entries(data, "members"))
        self.rubrics: dict[str, uuid.UUID] = {}
        self.templates: dict[str, uuid.UUID] = {}
        self.has_default = False
        self.topics: dict[str, uuid.UUID] = {}
        self.meetings: dict[str, CommitteeMeeting] = {}
        self.decisions: dict[str, CommitteeDecision] = {}
        self.versions: dict[str, CommitteeBylawVersion] = {}
        self.seats: dict[str, uuid.UUID] = {}
        self.offices: dict[str, uuid.UUID] = {}

    def _members(self, exported: list[dict[str, Any]]) -> dict[str, uuid.UUID]:
        """Links the members of the export to memberships of the new group with the same name.

        :param exported: ``members`` of the export: id and display name.
        :return: New membership by the id in the export; a name several members share links
            none.
        """
        rows = self.db.execute(
            select(Membership.id, User.display_name)
            .join(User, User.id == Membership.user_id)
            .where(Membership.group_id == self.group.id)
        ).all()
        counts = Counter(name.casefold() for _id, name in rows)
        by_name = {name.casefold(): mid for mid, name in rows if counts[name.casefold()] == 1}
        found = {}
        for entry in exported:
            name = entry.get("name")
            if isinstance(name, str) and name.casefold() in by_name and entry.get("id"):
                found[str(entry["id"])] = by_name[name.casefold()]
        return found

    def who(self, value: Any) -> dict[str, Any]:
        """Turns a person of the export into the two columns of the tables: member or name.

        :param value: ``{"member": …, "name": …}`` as ``_who`` writes it.
        :return: ``{"membership_id": …, "name": …}``, at most one of them set.
        :raises TypeError: for something that is no such object or a name that is no text.
        """
        if value is None:
            return {"membership_id": None, "name": None}
        if not isinstance(value, dict):
            raise TypeError(value)
        member = self.members.get(str(value.get("member"))) if value.get("member") else None
        if member is not None:
            return {"membership_id": member, "name": None}
        return {"membership_id": None, "name": _text(value.get("name"))}

    def person(self, value: Any, prefix: str) -> dict[str, Any]:
        """Like ``who`` for tables whose columns carry a prefix, e.g. ``chair_``.

        :param value: The person of the export.
        :param prefix: Prefix of the columns, e.g. ``chair``.
        :return: Values for ``<prefix>_membership_id`` and ``<prefix>_name``.
        """
        person = self.who(value)
        return {
            f"{prefix}_membership_id": person["membership_id"],
            f"{prefix}_name": person["name"],
        }


def _settings_entry(row: CommitteeSettings | None) -> dict[str, Any] | None:
    """Describes the settings of the offices for the export.

    :param row: The settings of the group, ``None`` while nothing was set.
    :return: The values, ``None`` for the defaults.
    """
    if row is None:
        return None
    return {
        "next_assembly_on": jsonable(row.next_assembly_on),
        "hint_many_offices": row.hint_many_offices,
        "hint_chair_staffing": row.hint_chair_staffing,
        "hint_auditor_in_committee": row.hint_auditor_in_committee,
        "sign_without_drawing": row.sign_without_drawing,
        "sign_on_device": row.sign_on_device,
        "reminders_enabled": row.reminders_enabled,
        "reminder_days_before": row.reminder_days_before,
        "reminder_hour": row.reminder_hour,
        "letter_sender": row.letter_sender,
        "letter_footer": row.letter_footer,
    }


# --- Import ---------------------------------------------------------------------------------


def _import_setup(run: _Import, data: dict[str, Any]) -> None:
    """Writes seats, rubrics and templates.

    :param run: State of the import.
    :param data: The part of the group.
    """
    for entry in _entries(data, "rubrics"):

        def write_rubric(entry: dict[str, Any] = entry) -> None:
            """Writes one rubric."""
            rubric = CommitteeRubric(
                group_id=run.group.id,
                name=_required(entry.get("name")),
                position=_whole(entry.get("position"), 0, MAX_POSITION, 0),
                archived=_flag(entry.get("archived", False)),
            )
            run.db.add(rubric)
            run.db.flush()
            run.rubrics[str(entry.get("id"))] = rubric.id
            _import_responsibles(run, entry, CommitteeRubricResponsible, "rubric_id", rubric.id)

        _attempt(
            run.db,
            run.notes,
            _("Rubrik {name}").format(name=_quoted(entry.get("name"))),
            write_rubric,
        )
    _import_offices(run, data)
    for entry in _entries(data, "seats"):

        def write_seat(entry: dict[str, Any] = entry) -> None:
            """Writes one seat."""
            person = run.who(entry)
            if person["membership_id"] is None and person["name"] is None:
                raise ValueError("nobody")
            seat_id = uuid.uuid4()
            office_key = entry.get("office")
            run.db.add(
                CommitteeSeat(
                    id=seat_id,
                    group_id=run.group.id,
                    **person,
                    short_name=_text(entry.get("short_name"), 100),
                    function=_text(entry.get("function")),
                    position=_whole(entry.get("position"), 0, MAX_POSITION, 0),
                    active_from=_day(entry.get("active_from")),
                    active_to=_day(entry.get("active_to")),
                    office_id=run.offices.get(str(office_key)) if office_key else None,
                    elected_on=_day(entry.get("elected_on")),
                    elected_until=_day(entry.get("elected_until")),
                    kind=_seat_kind(entry.get("kind")),
                )
            )
            if entry.get("id"):
                run.seats[str(entry["id"])] = seat_id

        _attempt(
            run.db, run.notes, _("Sitz {name}").format(name=_quoted(entry.get("name"))), write_seat
        )
    for entry in _entries(data, "templates"):
        _import_template(run, entry)


def _seat_kind(value: Any) -> SeatKind:
    """Reads the kind of a seat; an unknown one counts as elected.

    :param value: Value of the archive.
    :return: The kind.
    """
    try:
        return SeatKind(str(value))
    except ValueError:
        return SeatKind.ELECTED


def _import_offices(run: _Import, data: dict[str, Any]) -> None:
    """Writes the offices and the settings of the offices.

    :param run: State of the import.
    :param data: The part of the group.
    """
    for entry in _entries(data, "offices"):

        def write_office(entry: dict[str, Any] = entry) -> None:
            """Writes one office."""
            seats_min = _whole(entry.get("seats_min"), 0, 50, 1) or 0
            office = CommitteeOffice(
                group_id=run.group.id,
                name=_required(entry.get("name")),
                seats_min=seats_min,
                seats_max=max(seats_min, _whole(entry.get("seats_max"), 0, 50, 1) or 0),
                in_committee=_flag(entry.get("in_committee", True)),
                appointment=OfficeAppointment(str(entry.get("appointment", "elected"))),
                term_years=_whole(entry.get("term_years"), 1, 10, 2) or 2,
                is_chair=_flag(entry.get("is_chair", False)),
                position=_whole(entry.get("position"), 0, MAX_POSITION, 0),
                bylaw_ref=_text(entry.get("bylaw_ref"), 100),
            )
            run.db.add(office)
            run.db.flush()
            if entry.get("id"):
                run.offices[str(entry["id"])] = office.id

        _attempt(
            run.db,
            run.notes,
            _("Amt {name}").format(name=_quoted(entry.get("name"))),
            write_office,
        )
    settings = data.get("office_settings")
    if isinstance(settings, dict):
        letterhead = imported_letterhead(settings)
        run.db.add(
            CommitteeSettings(
                group_id=run.group.id,
                next_assembly_on=_day(settings.get("next_assembly_on")),
                hint_many_offices=_flag(settings.get("hint_many_offices", True)),
                hint_chair_staffing=_flag(settings.get("hint_chair_staffing", True)),
                hint_auditor_in_committee=_flag(settings.get("hint_auditor_in_committee", True)),
                sign_without_drawing=_flag(settings.get("sign_without_drawing", False)),
                sign_on_device=_flag(settings.get("sign_on_device", True)),
                reminders_enabled=_flag(settings.get("reminders_enabled", False)),
                reminder_days_before=_whole(settings.get("reminder_days_before"), 1, 14, 3),
                reminder_hour=_whole(settings.get("reminder_hour"), 0, 23, 18),
                letter_sender=letterhead.sender,
                letter_footer=letterhead.footer,
            )
        )


def _import_template(run: _Import, entry: dict[str, Any]) -> None:
    """Writes one template with its sections.

    :param run: State of the import.
    :param entry: The template of the archive.
    """

    def write() -> None:
        """Writes the template and the sections whose rubric came along."""
        wants_default = _flag(entry.get("is_default", False))
        template = CommitteeTemplate(
            group_id=run.group.id,
            name=_required(entry.get("name")),
            title=_text(entry.get("title")),
            location=_text(entry.get("location")),
            starts_at=_clock(entry.get("starts_at")),
            ends_at=_clock(entry.get("ends_at")),
            is_default=wants_default and not run.has_default,
        )
        apply_rules(template, _rules(entry.get("rules")))
        apply_assembly(template, _assembly(entry.get("assembly")))
        if wants_default and run.has_default:
            run.notes.append(
                _("Vorlage {name} ist nicht mehr die Standardvorlage: es gibt schon eine.").format(
                    name=_quoted(entry.get("name"))
                )
            )
        run.db.add(template)
        run.db.flush()
        run.has_default = run.has_default or template.is_default
        run.templates[str(entry.get("id"))] = template.id
        for section in _entries(entry, "sections"):
            rubric_id = run.rubrics.get(str(section.get("rubric")))
            if rubric_id is None:
                continue
            run.db.add(
                CommitteeTemplateSection(
                    group_id=run.group.id,
                    template_id=template.id,
                    rubric_id=rubric_id,
                    position=_whole(section.get("position"), 0, MAX_POSITION, 0),
                    blocks=_blocks(section.get("blocks")),
                    preset=_text(section.get("preset"), MAX_TEXT),
                )
            )

    _attempt(run.db, run.notes, _("Vorlage {name}").format(name=_quoted(entry.get("name"))), write)


def _import_responsibles(
    run: _Import, entry: dict[str, Any], table: type, parent_field: str, parent_id: uuid.UUID
) -> None:
    """Writes the members responsible for a rubric or topic (#842).

    A member who is not in the group any more (no mapping) is left out, so is a double.

    :param run: State of the import.
    :param entry: The rubric or topic of the archive.
    :param table: `CommitteeRubricResponsible` or `CommitteeTopicResponsible`.
    :param parent_field: Its `rubric_id` or `topic_id`.
    :param parent_id: Id of the new rubric or topic.
    """
    taken: set[uuid.UUID] = set()
    for person_entry in _entries(entry, "responsibles"):
        membership_id = run.who(person_entry)["membership_id"]
        if membership_id is None or membership_id in taken:
            continue
        taken.add(membership_id)
        run.db.add(
            table(group_id=run.group.id, membership_id=membership_id, **{parent_field: parent_id})
        )


def _import_topics(run: _Import, data: dict[str, Any]) -> None:
    """Writes the topic store.

    :param run: State of the import.
    :param data: The part of the group.
    """
    for entry in _entries(data, "topics"):

        def write(entry: dict[str, Any] = entry) -> None:
            """Writes one topic."""
            topic = CommitteeTopic(
                id=uuid.uuid4(),
                group_id=run.group.id,
                title=_required(entry.get("title")),
                description=_text(entry.get("description"), MAX_TEXT),
                rubric_id=run.rubrics.get(str(entry.get("rubric"))),
                status=TopicStatus(str(entry.get("status"))),
                wanted_for=_day(entry.get("wanted_for")),
                confidential=_flag(entry.get("confidential", False)),
                is_motion=_flag(entry.get("is_motion", False)),
                received_on=_day(entry.get("received_on")),
                motion_by=_text(entry.get("motion_by"), 200),
                **run.person(entry.get("requested_by"), "requested_by"),
            )
            run.db.add(topic)
            run.db.flush()
            run.topics[str(entry.get("id"))] = topic.id
            _import_responsibles(run, entry, CommitteeTopicResponsible, "topic_id", topic.id)
            run.objects[(TOPIC_KIND, str(entry.get("id")))] = topic.id

        _attempt(
            run.db, run.notes, _("Thema {name}").format(name=_quoted(entry.get("title"))), write
        )


def _import_meeting(run: _Import, entry: dict[str, Any]) -> None:
    """Writes one meeting with its attendance, agenda, decisions, tasks, signatures and links.

    A broken part is left out with a note, a broken meeting takes all its parts along.

    :param run: State of the import.
    :param entry: The meeting of the archive.
    """
    label = _("Sitzung {name}").format(name=_quoted(entry.get("title")))

    def write() -> None:
        """Writes the meeting itself."""
        snapshot = entry.get("snapshot")
        if snapshot is not None and not isinstance(snapshot, dict):
            raise TypeError(snapshot)
        if snapshot is not None and len(json.dumps(snapshot)) > MAX_MEETING_SNAPSHOT:
            snapshot = None
            run.notes.append(
                _("Das Protokollabbild von {name} ist zu groß und wurde nicht übernommen.").format(
                    name=_quoted(entry.get("title"))
                )
            )
        meeting = CommitteeMeeting(
            id=uuid.uuid4(),
            group_id=run.group.id,
            title=_required(entry.get("title")),
            day=_day(entry.get("day")) or _raise(),
            starts_at=_clock(entry.get("starts_at")),
            ends_at=_clock(entry.get("ends_at")),
            location=_text(entry.get("location")),
            online_url=_text(entry.get("online_url"), MAX_URL),
            status=MeetingStatus(str(entry.get("status"))),
            imported=entry.get("imported") is True,
            template_id=run.templates.get(str(entry.get("template"))),
            finalised_at=_moment(entry.get("finalised_at")),
            snapshot=snapshot,
            published_on=_day(entry.get("published_on")),
            voters_present=_whole(entry.get("voters_present"), 0, 1_000_000),
            guests=_whole(entry.get("guests"), 0, 1_000_000),
            **run.person(entry.get("chair"), "chair"),
            **run.person(entry.get("minutes_by"), "minutes_by"),
        )
        apply_rules(meeting, _rules(entry.get("rules")))
        apply_assembly(meeting, _assembly(entry.get("assembly")))
        run.db.add(meeting)
        run.db.flush()
        run.meetings[str(entry.get("id"))] = meeting
        run.objects[(MEETING_KIND, str(entry.get("id")))] = meeting.id

    _attempt(run.db, run.notes, label, write)
    meeting = run.meetings.get(str(entry.get("id")))
    if meeting is None:
        return
    items = _import_agenda(run, meeting, entry)
    for each in _entries(entry, "attendances"):
        _attempt(
            run.db,
            run.notes,
            _("Anwesenheit in {name}").format(name=_quoted(entry.get("title"))),
            lambda each=each: run.db.add(
                CommitteeAttendance(
                    group_id=run.group.id,
                    meeting_id=meeting.id,
                    status=AttendanceStatus(str(each.get("status"))),
                    **_present(run.who(each)),
                )
            ),
        )
    _import_decisions(run, meeting, entry, items)
    _import_elections(run, meeting, entry)
    _import_tasks(run, meeting, entry, items)
    versions = _import_versions(run, meeting, entry)
    _import_signatures(run, meeting, entry, versions)
    _import_links(run, entry, items)


def _raise() -> Any:
    """Refuses a missing value where one is required.

    :raises ValueError: always.
    """
    raise ValueError("missing")


def _present(person: dict[str, Any]) -> dict[str, Any]:
    """Makes sure a person of the minutes is somebody.

    :param person: Columns as ``_Import.who`` returns them.
    :return: The same columns.
    :raises ValueError: when neither a member nor a name is there.
    """
    if person["membership_id"] is None and person["name"] is None:
        raise ValueError("nobody")
    return person


def _import_agenda(
    run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any]
) -> dict[str, CommitteeItem]:
    """Writes the sections and items of a meeting.

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    :return: New items by the id in the export.
    """
    items: dict[str, CommitteeItem] = {}
    for section_entry in _entries(entry, "sections"):

        def write_section(section_entry: dict[str, Any] = section_entry) -> CommitteeSection:
            """Writes one section."""
            section = CommitteeSection(
                id=uuid.uuid4(),
                group_id=run.group.id,
                meeting_id=meeting.id,
                rubric_id=run.rubrics.get(str(section_entry.get("rubric"))),
                name=_required(section_entry.get("name")),
                position=_whole(section_entry.get("position"), 0, MAX_POSITION, 0),
                blocks=_blocks(section_entry.get("blocks")),
            )
            run.db.add(section)
            return section

        section = _attempt(
            run.db,
            run.notes,
            _("Rubrik {name}").format(name=_quoted(section_entry.get("name"))),
            write_section,
        )
        if section is None:
            continue
        for item_entry in _entries(section_entry, "items"):

            def write_item(
                item_entry: dict[str, Any] = item_entry, section: CommitteeSection = section
            ) -> CommitteeItem:
                """Writes one agenda item."""
                item = CommitteeItem(
                    id=uuid.uuid4(),
                    group_id=run.group.id,
                    section_id=section.id,
                    topic_id=run.topics.get(str(item_entry.get("topic"))),
                    title=_required(item_entry.get("title")),
                    preparation=_text(item_entry.get("preparation"), MAX_TEXT),
                    result=_text(item_entry.get("result"), MAX_TEXT),
                    confidential=_flag(item_entry.get("confidential", False)),
                    position=_whole(item_entry.get("position"), 0, MAX_POSITION, 0),
                    outcome=ItemOutcome(str(item_entry.get("outcome"))),
                    version=0,
                )
                run.db.add(item)
                return item

            item = _attempt(
                run.db,
                run.notes,
                _("Punkt {name}").format(name=_quoted(item_entry.get("title"))),
                write_item,
            )
            if item is not None:
                items[str(item_entry.get("id"))] = item
                run.objects[(ITEM_KIND, str(item_entry.get("id")))] = item.id
    return items


def _item_missing(run: _Import, items: dict, each: dict[str, Any], label: str) -> bool:
    """Tells whether an entry names an item that was not taken over, and notes it.

    Such an entry is left out: without its item it would lose the confidentiality of the item.

    :param run: State of the import.
    :param items: New items by the id in the export.
    :param each: Decision or task of the archive.
    :param label: German name of the entry for the note.
    :return: ``True`` when the entry names an item that is not there, so it must be skipped.
    """
    if not each.get("item") or str(each.get("item")) in items:
        return False
    run.notes.append(
        _("{label} übersprungen: der zugehörige Punkt wurde nicht übernommen.").format(label=label)
    )
    return True


def _import_decisions(
    run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any], items: dict
) -> None:
    """Writes the decisions of a meeting, keeping their numbers.

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    :param items: New items by the id in the export.
    """
    for each in _entries(entry, "decisions"):
        label = _("Beschluss {name}").format(name=_quoted(each.get("text")))
        if _item_missing(run, items, each, label):
            continue

        def write(each: dict[str, Any] = each) -> CommitteeDecision:
            """Writes one decision."""
            item = items.get(str(each.get("item")))
            decision = CommitteeDecision(
                id=uuid.uuid4(),
                group_id=run.group.id,
                meeting_id=meeting.id,
                item_id=item.id if item is not None else None,
                year=_whole(each.get("year"), 1900, 9999) or _raise(),
                number=_whole(each.get("number"), 1, 1_000_000),
                text=_required(each.get("text"), MAX_TEXT),
                result=DecisionResult(str(each.get("result"))),
                votes_yes=_whole(each.get("votes_yes"), 0, 1_000_000),
                votes_no=_whole(each.get("votes_no"), 0, 1_000_000),
                votes_abstain=_whole(each.get("votes_abstain"), 0, 1_000_000),
                majority=Majority(str(each.get("majority", Majority.SIMPLE.value))),
                casting_vote_used=_flag(each.get("casting_vote_used", False)),
                casting_vote_for=_vote_result(each.get("casting_vote_for")),
                quorate_at_decision=_maybe_flag(each.get("quorate")),
                amount=_amount(each.get("amount")),
                condition=_text(each.get("condition"), MAX_TEXT),
                kind=DecisionKind(str(each.get("kind", DecisionKind.GENERAL.value))),
                discharge_body=_text(each.get("discharge_body"), 200),
                announced=_flag(each.get("announced", False)),
            )
            if decision.kind != DecisionKind.DISCHARGE:
                decision.discharge_body = None
            if not decision.casting_vote_used:
                decision.casting_vote_for = None
            run.db.add(decision)
            return decision

        decision = _attempt(run.db, run.notes, label, write)
        if decision is not None:
            run.decisions[str(each.get("id"))] = decision
            run.objects[(DECISION_KIND, str(each.get("id")))] = decision.id


def _import_elections(run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any]) -> None:
    """Writes the results of the elections of a meeting with their candidates (#755).

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    """
    for each in _entries(entry, "elections"):
        label = _("Wahl {name}").format(name=_quoted(each.get("office_name")))

        def write(each: dict[str, Any] = each) -> None:
            """Writes one election and its candidates."""
            adopted_seat = run.seats.get(str(each.get("adopted_seat")))
            election = CommitteeElection(
                id=uuid.uuid4(),
                group_id=run.group.id,
                meeting_id=meeting.id,
                office_id=run.offices.get(str(each.get("office"))),
                office_name=_required(each.get("office_name")),
                seat_id=run.seats.get(str(each.get("seat"))),
                position=_whole(each.get("position"), 0, MAX_POSITION, 0) or 0,
                by_election=_flag(each.get("by_election", False)),
                term_starts_on=_day(each.get("term_starts_on")),
                accepted=_maybe_flag(each.get("accepted")),
                adopted_seat_id=adopted_seat,
                adopted_at=_moment(each.get("adopted_at")),
            )
            run.db.add(election)
            run.db.flush()
            for number, candidate in enumerate(_entries(each, "candidates")):
                run.db.add(
                    CommitteeElectionCandidate(
                        id=uuid.uuid4(),
                        group_id=run.group.id,
                        election_id=election.id,
                        votes=_whole(candidate.get("votes"), 0, 1_000_000),
                        elected=_flag(candidate.get("elected", False)),
                        position=number,
                        **_present(run.who(candidate)),
                    )
                )
            run.db.flush()

        _attempt(run.db, run.notes, label, write)


def _import_tasks(
    run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any], items: dict
) -> None:
    """Writes the tasks of a meeting with the people responsible.

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    :param items: New items by the id in the export.
    """
    for each in _entries(entry, "tasks"):
        label = _("Aufgabe {name}").format(name=_quoted(each.get("title")))
        if _item_missing(run, items, each, label):
            continue

        def write(each: dict[str, Any] = each, label: str = label) -> CommitteeTask:
            """Writes one task and its people."""
            item = items.get(str(each.get("item")))
            task = CommitteeTask(
                id=uuid.uuid4(),
                group_id=run.group.id,
                meeting_id=meeting.id,
                item_id=item.id if item is not None else None,
                title=_required(each.get("title")),
                note=_text(each.get("note"), MAX_TEXT),
                due_on=_day(each.get("due_on")),
                status=CommitteeTaskStatus(str(each.get("status"))),
                completed_at=_moment(each.get("completed_at")),
            )
            handover = _handover(run, each, label)
            if handover is not None:
                task.handover_kind, task.handover_id = handover
            run.db.add(task)
            run.db.flush()
            taken: set[tuple[Any, Any]] = set()
            for person_entry in _entries(each, "assignees"):
                seat_id = run.seats.get(str(person_entry.get("seat")))
                if seat_id is not None:
                    person = {"membership_id": None, "name": None, "seat_id": seat_id}
                    key = ("seat", seat_id)
                else:
                    person = {**_present(run.who(person_entry)), "seat_id": None}
                    key = (person["membership_id"], (person["name"] or "").lower())
                if key in taken:
                    continue
                taken.add(key)
                run.db.add(
                    CommitteeTaskAssignee(
                        group_id=run.group.id,
                        task_id=task.id,
                        tentative=_flag(person_entry.get("tentative", False)),
                        **person,
                    )
                )
            return task

        task = _attempt(run.db, run.notes, label, write)
        if task is not None:
            run.objects[(TASK_KIND, str(each.get("id")))] = task.id


def _handover(run: _Import, entry: dict[str, Any], label: str) -> tuple[str, uuid.UUID] | None:
    """Maps the hand-over of a task to the object the import made of its target.

    The target belongs to another module (a task of a project of the organisation), which has
    been imported before; without it in the archive the reference is left out with a note.

    :param run: State of the import.
    :param entry: The task of the archive.
    :param label: German name of the task for the note.
    :return: Kind and new id, ``None`` for a task that was not handed over or whose target is gone.
    """
    handover = entry.get("handover")
    if not isinstance(handover, dict):
        return None
    # The only target there is; any other kind would map to an object of another table
    kind = HANDOVER_KIND
    target = (
        run.objects.get((kind, str(handover.get("id")))) if handover.get("kind") == kind else None
    )
    if target is None:
        run.notes.append(
            _("{name}: Das Ziel der Übergabe fehlt im Archiv, der Verweis entfällt.").format(
                name=label
            )
        )
        return None
    return kind, target


def _import_signatures(
    run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any], versions: dict[str, uuid.UUID]
) -> None:
    """Writes the signatures under the minutes, with their drawings.

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    :param versions: New ids of the earlier versions by the id in the export.
    """
    for each in _entries(entry, "signatures"):

        def write(each: dict[str, Any] = each) -> None:
            """Writes one signature and the checksum over its fields as imported."""
            person = _present(run.who(each))
            signed_as = _text(each.get("signer_name")) or _text(each.get("name")) or ""
            if person["membership_id"] is None and signed_as:
                # Somebody without a membership here keeps the name the line was signed with
                person["name"] = signed_as
            signature = CommitteeSignature(
                group_id=run.group.id,
                meeting_id=meeting.id,
                role=SignatureRole(str(each.get("role"))),
                role_label=_text(each.get("role_label")),
                on_device_name=_text(each.get("on_device_name")),
                kind=SignatureKind(str(each.get("kind"))),
                drawing=_drawing(each.get("drawing")),
                snapshot_sha256=_required(each.get("snapshot_sha256"), 64),
                signed_at=_moment(each.get("signed_at")) or _raise(),
                revoked_at=_moment(each.get("revoked_at")),
                revoked_reason=_text(each.get("revoked_reason"), MAX_TEXT),
                meeting_version_id=versions.get(str(each.get("version"))),
                **person,
            )
            seal(signature, signed_as)
            run.db.add(signature)

        _attempt(
            run.db,
            run.notes,
            _("Unterschrift in {name}").format(name=_quoted(entry.get("title"))),
            write,
        )


def _import_stored_ids(run: _Import, data: dict[str, Any]) -> None:
    """Keeps which object of this installation an id in the imported minutes means (#1118).

    :param run: State of the import with every meeting, item, topic, decision and task written.
    :param data: The committee of the group as written by ``export_group``.
    """
    group_id = run.group.id
    snapshots: list[Any] = [meeting.snapshot for meeting in run.meetings.values()]
    snapshots += run.db.scalars(
        select(CommitteeMeetingVersion.snapshot).where(CommitteeMeetingVersion.group_id == group_id)
    )
    named = _named_in(snapshots)
    objects = {
        old: new
        for (kind, old), new in run.objects.items()
        if kind in (ITEM_KIND, TOPIC_KIND, DECISION_KIND, TASK_KIND)
    }
    known: dict[uuid.UUID, uuid.UUID | None] = {}
    for each in _entries(data, "stored_ids"):
        stored, target = _uuid(each.get("id")), objects.get(str(each.get("object")))
        # Without its object here, only the mark says that the text must stay hidden
        if stored is not None and (target is not None or each.get("confidential") is True):
            known[stored] = target
    # An object of the archive is what its own id means, whatever ``stored_ids`` says
    for old, new in objects.items():
        stored = _uuid(old)
        if stored is not None:
            known[stored] = new
    run.db.add_all(
        CommitteeStoredId(group_id=group_id, stored_id=stored, object_id=known[stored])
        for stored in sorted(named & known.keys())
    )


def _uuid(value: Any) -> uuid.UUID | None:
    """Reads an id of the archive.

    :param value: Text of the archive.
    :return: The id, ``None`` for anything else.
    """
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _import_versions(
    run: _Import, meeting: CommitteeMeeting, entry: dict[str, Any]
) -> dict[str, uuid.UUID]:
    """Writes the earlier closed versions of the minutes (#756).

    :param run: State of the import.
    :param meeting: The new meeting.
    :param entry: The meeting of the archive.
    :return: New ids of the versions written, by the id in the export.
    """
    written: dict[str, uuid.UUID] = {}
    for each in _entries(entry, "versions"):
        snapshot = each.get("snapshot")
        if not isinstance(snapshot, dict) or len(json.dumps(snapshot)) > MAX_MEETING_SNAPSHOT:
            continue
        new_id = uuid.uuid4()

        def write(each: dict[str, Any] = each, snapshot: dict = snapshot, new_id=new_id) -> None:
            """Writes one version."""
            run.db.add(
                CommitteeMeetingVersion(
                    id=new_id,
                    group_id=run.group.id,
                    meeting_id=meeting.id,
                    snapshot=snapshot,
                    snapshot_sha256=_required(each.get("snapshot_sha256"), 64),
                    finalised_at=_moment(each.get("finalised_at")),
                    reopened_at=_moment(each.get("reopened_at")) or _raise(),
                    reopened_reason=_required(each.get("reopened_reason"), MAX_TEXT),
                )
            )
            run.db.flush()
            written[str(each.get("id"))] = new_id

        _attempt(
            run.db,
            run.notes,
            _("Frühere Fassung von {name}").format(name=_quoted(entry.get("title"))),
            write,
        )
    return written


def _project_ref(run: _Import, kind: str, ref_id: uuid.UUID) -> uuid.UUID:
    """Maps the project a link names to the project the import made of it.

    :param run: State of the import.
    :param kind: Kind of the linked object as written in the archive.
    :param ref_id: Its id in the archive.
    :return: The new id of a project that came with the archive; for a project that did not, a
        fresh id nothing has, so the link reads "gone" and keeps its title. Other kinds keep their
        id as written.
    """
    if kind != PROJECT_LINK_KIND:
        return ref_id
    mapped = run.objects.get((kind, str(ref_id)))
    if mapped is not None:
        return mapped
    return uuid.uuid4()


def _readable_stand(snapshot: Any) -> dict[str, Any] | None:
    """Checks the state of a project an archive keeps with a link (#772).

    :param snapshot: ``status_snapshot`` as written in the archive.
    :return: The state as ``ProjectStand.to_json`` writes it; ``None`` without one, for one that
        is too long and for a layout the pages and the API could not read (an archive may come
        from anywhere, and a broken state must not fail the lists that show it). The link is
        imported without the state then.
    """
    if not isinstance(snapshot, dict) or len(str(snapshot)) > MAX_STATUS_SNAPSHOT:
        return None
    try:
        stand = ProjectStand.from_json(snapshot).to_json()
        ProjectStandOut.model_validate(stand)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return stand


def _import_links(run: _Import, entry: dict[str, Any], items: dict) -> None:
    """Writes the links of the items and decisions of a meeting to objects of other modules.

    :param run: State of the import.
    :param entry: The meeting of the archive.
    :param items: New items by the id in the export.
    """
    for each in _entries(entry, "links"):
        item = items.get(str(each.get("item")))
        if item is None:
            continue

        def write(each: dict[str, Any] = each, item: CommitteeItem = item) -> None:
            """Writes one link."""
            snapshot = _readable_stand(each.get("status_snapshot"))
            kind = _required(each.get("kind"), 64)
            label = _required(each.get("label"))
            run.db.add(
                CommitteeItemLink(
                    group_id=run.group.id,
                    item_id=item.id,
                    kind=kind,
                    ref_id=_project_ref(run, kind, uuid.UUID(str(each.get("ref_id")))),
                    label=label,
                    status_snapshot=snapshot,
                    taken_at=_moment(each.get("taken_at")) if snapshot else None,
                )
            )

        _attempt(
            run.db, run.notes, _("Verweis {name}").format(name=_quoted(each.get("label"))), write
        )
    for each in _entries(entry, "decision_links"):
        decision = run.decisions.get(str(each.get("decision")))
        if decision is None:
            continue

        def write_decision_link(
            each: dict[str, Any] = each, decision: CommitteeDecision = decision
        ) -> None:
            """Writes one link of a decision."""
            kind = _required(each.get("kind"), 64)
            label = _required(each.get("label"))
            run.db.add(
                CommitteeDecisionLink(
                    group_id=run.group.id,
                    decision_id=decision.id,
                    kind=kind,
                    ref_id=_project_ref(run, kind, uuid.UUID(str(each.get("ref_id")))),
                    label=label,
                )
            )

        _attempt(
            run.db,
            run.notes,
            _("Verweis {name}").format(name=_quoted(each.get("label"))),
            write_decision_link,
        )


def _import_living(run: _Import, data: dict[str, Any]) -> None:
    """Writes the appointments and birthdays of the group.

    :param run: State of the import.
    :param data: The part of the group.
    """
    for each in _entries(data, "appointments"):

        def write_appointment(each: dict[str, Any] = each) -> None:
            """Writes one appointment, with its project if that was imported."""
            origin = AppointmentOrigin(str(each.get("origin")))
            status = AppointmentStatus(str(each.get("status")))
            check_status(origin, status)
            project = run.objects.get((PROJECT_LINK_KIND, str(each.get("project"))))
            # An answer exists only for a decided invitation; anything else would break the rule
            answered = origin == AppointmentOrigin.INVITATION and status in ANSWERED
            appointment = CommitteeAppointment(
                id=uuid.uuid4(),
                group_id=run.group.id,
                title=_required(each.get("title")),
                host=_text(each.get("host")),
                location=_text(each.get("location")),
                starts_on=_day(each.get("starts_on")) or _raise(),
                ends_on=_day(each.get("ends_on")),
                starts_at=_clock(each.get("starts_at")),
                ends_at=_clock(each.get("ends_at")),
                meeting_point=_text(each.get("meeting_point")),
                meeting_at=_clock(each.get("meeting_at")),
                origin=origin,
                status=status,
                reply_sent=answered and _flag(each.get("reply_sent", False)),
                terms=_text(each.get("terms"), MAX_TEXT),
                note=_text(each.get("note"), MAX_TEXT),
                link_kind=PROJECT_LINK_KIND if project else None,
                link_id=project,
            )
            run.db.add(appointment)
            run.db.flush()
            run.objects[(APPOINTMENT_KIND, str(each.get("id")))] = appointment.id

        _attempt(
            run.db,
            run.notes,
            _("Termin {name}").format(name=_quoted(each.get("title"))),
            write_appointment,
        )
    for each in _entries(data, "birthdays"):
        _attempt(
            run.db,
            run.notes,
            _("Geburtstag {name}").format(name=_quoted(each.get("name"))),
            lambda each=each: run.db.add(
                CommitteeBirthday(
                    group_id=run.group.id,
                    name=_required(each.get("name")),
                    day=_day(each.get("day")) or _raise(),
                    age=_whole(each.get("age"), 0, 150),
                    member_kind=normalise_member_kind(_text(each.get("member_kind"), 32)),
                    gift_amount=_amount(each.get("gift_amount")),
                    serenade=Serenade(str(each.get("serenade"))),
                    visitors=_text(each.get("visitors"), MAX_TEXT),
                    done=_flag(each.get("done", False)),
                )
            ),
        )


def _write_bylaw(run: _Import, entry: dict[str, Any]) -> CommitteeBylaw:
    """Writes one regulation without its versions.

    :param run: State of the import.
    :param entry: The regulation of the export.
    :return: The new regulation.
    :raises ValueError: for an unknown kind or a missing title; the database refuses a second
        statute.
    """
    bylaw = CommitteeBylaw(
        group_id=run.group.id,
        kind=BylawKind(entry.get("kind")),
        title=_required(entry.get("title")),
        sort=_whole(entry.get("sort"), 0, MAX_POSITION, 0),
    )
    run.db.add(bylaw)
    run.db.flush()
    return bylaw


def _write_bylaw_version(
    run: _Import, bylaw: CommitteeBylaw, entry: dict[str, Any]
) -> CommitteeBylawVersion:
    """Writes one version of a regulation with its sections and paragraphs.

    :param run: State of the import.
    :param bylaw: The regulation it belongs to.
    :param entry: The version of the export.
    :return: The new version.
    :raises ValueError: for an unknown status or an outline that breaks the rules of
        ``bylaws.prepare_outline`` (missing or doubled numbers, empty text, limits); the database
        refuses a second draft or version in force and a status without its day.
    """
    decision = run.decisions.get(str(entry.get("decision")))
    version = CommitteeBylawVersion(
        bylaw_id=bylaw.id,
        group_id=run.group.id,
        status=BylawStatus(entry.get("status")),
        label=_text(entry.get("label")),
        adopted_on=_day(entry.get("adopted_on")),
        adopted_by=_text(entry.get("adopted_by")),
        in_force_from=_day(entry.get("in_force_from")),
        decision_id=decision.id if decision is not None else None,
    )
    run.db.add(version)
    run.db.flush()
    # The same rules as for a typed outline; the version is left out with a note when it breaks them
    prepared = bylaws.prepare_outline(
        [
            SectionInput(
                _text(section.get("number"), MAX_NUMBER),
                _text(section.get("heading"), MAX_HEADING),
                [
                    ParagraphInput(
                        _text(paragraph.get("text"), MAX_TEXT),
                        _text(paragraph.get("number"), MAX_NUMBER),
                    )
                    for paragraph in _entries(section, "paragraphs")
                ],
            )
            for section in _entries(entry, "sections")
        ]
    )
    for position, (number, heading, paragraphs) in enumerate(prepared):
        section_row = CommitteeBylawSection(
            version_id=version.id,
            group_id=run.group.id,
            sort=position,
            number=number,
            heading=heading,
        )
        run.db.add(section_row)
        run.db.flush()
        for index, (paragraph_number, text) in enumerate(paragraphs):
            run.db.add(
                CommitteeBylawParagraph(
                    section_id=section_row.id,
                    group_id=run.group.id,
                    sort=index,
                    number=paragraph_number,
                    text=text,
                )
            )
    return version


def _import_bylaws(run: _Import, data: dict[str, Any]) -> None:
    """Writes the regulations with their versions, sections and paragraphs (#752).

    A version the database refuses (a second draft or version in force, a status without its
    day) is left out with a note, the rest of the regulation stays. The decision a version names
    is linked when it was imported with the meetings.

    :param run: State of the import.
    :param data: The part of the group.
    """
    for entry in _entries(data, "bylaws"):
        title = _quoted(entry.get("title"))
        bylaw = _attempt(
            run.db,
            run.notes,
            _("Ordnung {title}").format(title=title),
            lambda entry=entry: _write_bylaw(run, entry),
        )
        if bylaw is None:
            continue
        versions: dict[str, CommitteeBylawVersion] = {}
        for each in _entries(entry, "versions"):
            version = _attempt(
                run.db,
                run.notes,
                _("Fassung {label} der Ordnung {title}").format(
                    label=_quoted(each.get("label")), title=title
                ),
                lambda each=each, bylaw=bylaw: _write_bylaw_version(run, bylaw, each),
            )
            if version is not None:
                versions[str(each.get("id"))] = version
        # The version a draft was copied from, once every version of the regulation exists
        for each in _entries(entry, "versions"):
            version = versions.get(str(each.get("id")))
            base = versions.get(str(each.get("based_on")))
            if version is not None and base is not None and base is not version:
                version.based_on_id = base.id
        run.versions.update(versions)
    run.db.flush()


def import_group(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, notes_: list[str]
) -> dict[str, uuid.UUID]:
    """Creates the committee of one imported group.

    :param db: Database session, the caller commits.
    :param group: The new group, already flushed.
    :param data: The committee of the group as written by ``export_group``.
    :param objects: Collects the new ids of meetings, items, topics, decisions and tasks (the
        kinds of their history).
    :param notes_: Collects what could not be taken over.
    :return: New meeting ids by the id in the export, for ``import_files``.
    """
    run = _Import(db, group, objects, notes_, data)
    _import_setup(run, data)
    _import_topics(run, data)
    meetings = _entries(data, "meetings")
    for entry in meetings:
        _import_meeting(run, entry)
    _import_living(run, data)
    import_letters(db, group, data, objects, partial(_attempt, db, notes_))
    _import_bylaws(run, data)
    _import_stored_ids(run, data)
    # What points at another row of the same kind, once every row exists
    for entry in meetings:
        meeting = run.meetings.get(str(entry.get("id")))
        if meeting is None:
            continue
        previous = run.meetings.get(str(entry.get("previous")))
        meeting.previous_meeting_id = (
            previous.id if previous is not None and previous is not meeting else None
        )
        for each in _entries(entry, "decisions"):
            decision = run.decisions.get(str(each.get("id")))
            replacement = run.decisions.get(str(each.get("replaced_by")))
            if decision is not None and replacement is not None and replacement is not decision:
                decision.replaced_by_id = replacement.id
            # The draft a change of the statute adopts, now that the versions exist (#755)
            version = run.versions.get(str(each.get("bylaw_version")))
            if decision is not None and version is not None:
                decision.bylaw_version_id = version.id
    db.flush()
    return {old: meeting.id for old, meeting in run.meetings.items()}


# --- Files ----------------------------------------------------------------------------------


def export_files(db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter) -> None:
    """Puts the documents and photos of the group's meetings and its letters into the archive.

    Previews are not exported, the import draws them again.

    :param db: Database session.
    :param group: The group.
    :param data: The group's part from ``export_group``; gets the list ``documents``.
    :param writer: Writes the files into the archive.
    """
    entries = []
    for document in db.scalars(
        select(CommitteeDocument)
        .where(CommitteeDocument.group_id == group.id)
        .order_by(CommitteeDocument.created_at, CommitteeDocument.id)
    ):
        # A link has no file; it travels with its address (#599)
        path = (
            None
            if is_link(document)
            else writer.add(
                file_key(document),
                document.filename,
                stored_file_path("ausschuss", "documents", document.id, document.filename),
            )
        )
        if not path and not is_link(document):
            continue
        entries.append(
            {
                "meeting": str(document.meeting_id),
                "item": _id(document.item_id),
                "kind": document.kind.value,
                "title": document.title,
                "filename": document.filename,
                "sha256": document.sha256,
                "confidential": document.confidential,
                "created_at": jsonable(document.created_at),
                "path": path,
                "url": document.url,
            }
        )
    data["documents"] = entries
    export_letter_files(db, group, data, writer)


def _import_link(
    db: Session,
    imported: ImportedGroup,
    objects: Objects,
    meeting: CommitteeMeeting,
    entry: dict[str, Any],
) -> None:
    """Stores a link of a meeting from the archive; it needs no file and no check of the meeting.

    :param db: Database session, the caller commits.
    :param imported: The new group.
    :param objects: New ids of meetings and items by the id in the export.
    :param meeting: The imported meeting.
    :param entry: The entry of the archive, with ``url``, ``title`` and optional ``item``.
    :raises ValueError: when the address is not a web link or the item is not of this meeting.
    """
    url = _text(entry.get("url"), 2000)
    if url is None or not is_web_link(url):
        raise ValueError("not a web link")
    item_id = objects.get((ITEM_KIND, str(entry.get("item")))) if entry.get("item") else None
    if entry.get("item"):
        item = db.get(CommitteeItem, item_id) if item_id else None
        section = db.get(CommitteeSection, item.section_id) if item is not None else None
        if item is None or section is None or section.meeting_id != meeting.id:
            raise ValueError("item of another meeting")
    document = CommitteeDocument(
        id=uuid.uuid4(),
        group_id=imported.group.id,
        meeting_id=meeting.id,
        item_id=item_id,
        kind=AttachmentKind.DOCUMENT,
        title=_text(entry.get("title")),
        filename=_text(entry.get("filename"), 255) or url,
        stored_name="",
        content_type="text/uri-list",
        size_bytes=0,
        preview_size_bytes=0,
        sha256="",
        url=url,
        confidential=entry.get("confidential") is True,
    )
    document.created_at = _moment(entry.get("created_at")) or document.created_at
    db.add(document)
    db.flush()


def import_files(
    db: Session,
    settings: Settings,
    imported: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes_: list[str],
) -> None:
    """Stores the documents and photos of the imported meetings and the PDFs of its letters.

    Documents are checked like an upload.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param imported: The new group with its part of the archive.
    :param objects: New ids of meetings and items by the id in the export.
    :param reader: Reads the files from the archive.
    :param notes_: Collects what could not be taken over.
    """
    import_letter_files(db, settings, imported, objects, reader, notes_)
    store = file_store(settings)
    skipped = 0
    stored_per_meeting: dict[uuid.UUID, int] = {}
    for entry in _entries(imported.data, "documents"):
        meeting_id = objects.get((MEETING_KIND, str(entry.get("meeting"))))
        meeting = db.get(CommitteeMeeting, meeting_id) if meeting_id else None
        if meeting is None or meeting.group_id != imported.group.id:
            skipped += 1
            continue
        # The limit of a meeting holds for an archive too (as ``documents.MAX_DOCUMENTS``)
        if stored_per_meeting.get(meeting.id, 0) >= MAX_DOCUMENTS:
            skipped += 1
            continue
        try:
            if entry.get("url"):
                _import_link(db, imported, objects, meeting, entry)
                stored_per_meeting[meeting.id] = stored_per_meeting.get(meeting.id, 0) + 1
                continue
            content = reader.read(str(entry.get("path") or ""), _text(entry.get("sha256"), 64))
            if content is None:
                continue
            kind = AttachmentKind(str(entry.get("kind")))
            prepared = prepare_file(content, kind)
            item_id = (
                objects.get((ITEM_KIND, str(entry.get("item")))) if entry.get("item") else None
            )
            item = db.get(CommitteeItem, item_id) if item_id else None
            section = db.get(CommitteeSection, item.section_id) if item is not None else None
            if entry.get("item") and (
                item is None or section is None or section.meeting_id != meeting.id
            ):
                # Without its item the document would lose the confidentiality of the item
                skipped += 1
                continue
            with db.begin_nested():
                document = CommitteeDocument(
                    id=uuid.uuid4(),
                    group_id=imported.group.id,
                    meeting_id=meeting.id,
                    item_id=item.id if item is not None else None,
                    kind=kind,
                    title=_text(entry.get("title")),
                    filename=clean_filename(_text(entry.get("filename"), 255), prepared.suffix),
                    stored_name=f"{uuid.uuid4().hex}{prepared.suffix}",
                    preview_stored_name=f"{uuid.uuid4().hex}.jpg" if prepared.preview else None,
                    content_type=prepared.content_type,
                    size_bytes=len(prepared.content),
                    preview_size_bytes=len(prepared.preview or b""),
                    sha256=prepared.sha256,
                    confidential=entry.get("confidential") is True,
                )
                keys = [file_key(document), preview_key(document)]
                delete_after_rollback(db, store, keys)
                store.write_bytes(keys[0], prepared.content)
                if prepared.preview is not None and keys[1] is not None:
                    store.write_bytes(keys[1], prepared.preview)
                document.created_at = _moment(entry.get("created_at")) or document.created_at
                db.add(document)
                db.flush()
            stored_per_meeting[meeting.id] = stored_per_meeting.get(meeting.id, 0) + 1
        except (*BROKEN, AttachmentFileError):
            skipped += 1
    if skipped:
        notes_.append(
            ngettext(
                "{num} Dokument oder Foto von Sitzungen übersprungen.",
                "{num} Dokumente oder Fotos von Sitzungen übersprungen.",
                skipped,
            ).format(num=skipped)
        )


# --- Table for people -----------------------------------------------------------------------

CSV_COLUMNS = (
    "Gruppe",
    "Sitzung",
    "Datum",
    "Status",
    "Punkte",
    "Beschlüsse",
    "Aufgaben",
    "Aufgaben erledigt",
)


def csv_rows(group_name: str, data: dict[str, Any]) -> list[list[Any]]:
    """Lists the meetings of an exported group for ``metadata/ausschuss.csv``.

    The table carries no signatures and no confidential text: only titles, dates and counts.

    :param group_name: Name of the group.
    :param data: The committee of the group as written by ``export_group``.
    :return: One row per meeting, in the order of ``CSV_COLUMNS``.
    """
    rows = []
    for meeting in data["meetings"]:
        tasks = meeting["tasks"]
        rows.append(
            [
                group_name,
                meeting["title"],
                meeting["day"],
                meeting["status"],
                sum(len(section["items"]) for section in meeting["sections"]),
                len(meeting["decisions"]),
                len(tasks),
                sum(1 for task in tasks if task["status"] == CommitteeTaskStatus.DONE.value),
            ]
        )
    return rows


DECISION_CSV_COLUMNS = (
    "Gruppe",
    "Nummer",
    "Sitzung",
    "Datum",
    "Beschluss",
    "Ergebnis",
    "Ja",
    "Nein",
    "Enthaltung",
    "Betrag",
    "Bedingung",
    "Ersetzt durch",
    "Vertraulich",
)


# Result of a decision as the table shows it, German like "ja"/"nein" of the column "Vertraulich"
RESULT_GERMAN = {"accepted": "angenommen", "rejected": "abgelehnt"}


def decision_csv_rows(group_name: str, data: dict[str, Any]) -> list[list[Any]]:
    """Lists the decisions of an exported group for ``metadata/ausschuss-beschluesse.csv``.

    The export belongs to the owner of the account, so confidential decisions are in the table;
    the column ``Vertraulich`` marks them. A decision of a minute that is still open has no number.

    :param group_name: Name of the group.
    :param data: The committee of the group as written by ``export_group``.
    :return: One row per decision, in the order of ``DECISION_CSV_COLUMNS``.
    """
    numbers = {
        each["id"]: f"{each['year']}-{each['number']:03d}"
        for meeting in data["meetings"]
        for each in meeting["decisions"]
        if each["number"] is not None
    }
    rows = []
    for meeting in data["meetings"]:
        confidential = {
            item["id"]
            for section in meeting["sections"]
            for item in section["items"]
            if item["confidential"]
        }
        for each in meeting["decisions"]:
            rows.append(
                [
                    group_name,
                    numbers.get(each["id"], ""),
                    meeting["title"],
                    meeting["day"],
                    each["text"],
                    RESULT_GERMAN.get(each["result"], each["result"]),
                    each["votes_yes"],
                    each["votes_no"],
                    each["votes_abstain"],
                    each["amount"],
                    each["condition"],
                    numbers.get(each["replaced_by"], "") if each["replaced_by"] else "",
                    "ja" if each["item"] in confidential else "nein",
                ]
            )
    return rows


ACCOUNT_TRANSFER = AccountTransfer(
    export_group=export_group,
    import_group=import_group,
    csv=CsvTable(name="ausschuss.csv", columns=CSV_COLUMNS, rows=csv_rows),
    extra_csv=(
        CsvTable(
            name="ausschuss-beschluesse.csv",
            columns=DECISION_CSV_COLUMNS,
            rows=decision_csv_rows,
        ),
    ),
    export_files=export_files,
    import_files=import_files,
)
