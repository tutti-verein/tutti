# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeping and closing the minutes of a meeting (#595): the steps of the status, the attendance
in one go, the checklist before closing and the minutes as one document.

The single steps are in ``meetings.py``; this file puts them in the order the minutes take
(``planned``, ``running``, ``review``, ``final``) and decides who may take which step. Closing
leads to ``signing`` instead of ``final`` when somebody is named for a line to sign (#756,
``signing.py``); the signatures themselves are given there. Taken-over
minutes (#603) are not closed here but by ``imports.close_import``.

``minutes`` reads a closed meeting from its snapshot, so later changes of names, rubrics or
appointments change nothing in it; an open meeting gets the same document from the live data
(``snapshot.build_snapshot``), so a page or client reads one layout in both cases.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeMeeting,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTemplate,
    Group,
    MeetingStatus,
    User,
)
from tutti.modules.ausschuss.common import (
    CommitteeError,
    Person,
    lock_meeting,
    resolve_person,
    writable_meeting,
)
from tutti.modules.ausschuss.decisions import normalised_number
from tutti.modules.ausschuss.meetings import (
    MEETING_STATUS_LABELS,
    MeetingValues,
    close_meeting,
    plan_meeting,
    remove_attendance,
    reopen_meeting,
    set_attendance,
    start_meeting,
    step_back_to_planned,
    step_back_to_running,
    submit_for_review,
)
from tutti.modules.ausschuss.signing import needs_signatures
from tutti.modules.ausschuss.snapshot import build_snapshot, snapshot_checksum
from tutti.modules.ausschuss.visibility import (
    confidential_object_ids,
    current_topics,
    visible_items,
    visible_snapshot,
    visible_tasks,
)

# Most people on the attendance list of one meeting
MAX_ATTENDANCES = 200
# Statuses of a task that still wait for somebody
ACTIVE_TASK_STATUSES = ("open", "in_progress")
CHECK_ITEMS_WITHOUT_RESULT = "items_without_result"
CHECK_TASKS_WITHOUT_PERSON = "tasks_without_person"
CHECK_NO_NEXT_MEETING = "no_next_meeting"


class ReleaseRequired(CommitteeError):
    """The step needs ``ausschuss.freigeben``, which the caller does not hold."""

    def __init__(self) -> None:
        super().__init__(_("Dafür fehlt das Recht, Protokolle freizugeben."), "status")


@dataclass(frozen=True)
class NextMeeting:
    """The meeting to plan when the minutes are closed.

    :param day: Day of the next meeting, after the day of this one.
    :param template: Template of the group for its sections, or none.
    """

    day: date
    template: CommitteeTemplate | None = None


@dataclass(frozen=True)
class AttendanceEntry:
    """One line of the attendance list as entered.

    :param person: A member of the group, or a free-text name (a guest).
    :param status: How the person took part.
    """

    person: Person
    status: AttendanceStatus


@dataclass(frozen=True)
class MinutesCheck:
    """A hint before closing; hints never block.

    :param code: ``items_without_result``, ``tasks_without_person`` or ``no_next_meeting``.
    :param message: German text for the hint.
    :param ids: Items or tasks the hint is about; empty for ``no_next_meeting``.
    """

    code: str
    message: str
    ids: tuple[uuid.UUID, ...] = ()


def change_status(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    target: MeetingStatus,
    user: User,
    *,
    can_release: bool,
    reason: str | None = None,
    next_meeting: NextMeeting | None = None,
) -> CommitteeMeeting:
    """Takes the minutes one step along ``planned``, ``running``, ``review``, ``final``.

    Forward steps and the steps back from ``running`` and ``review`` need the right to write,
    which the caller has checked. Closing (``review`` to ``final``) and reopening (``signing`` or
    ``final`` to ``review``, with a reason for the history) need ``can_release``. Closing writes
    the snapshot, locks the meeting and, with ``next_meeting``, plans the next one in the same
    transaction. The meeting then is ``signing`` when somebody is named for a line to sign, else
    ``final`` (#756).

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param target: The wanted status.
    :param user: The user taking the step.
    :param can_release: Whether the user holds ``ausschuss.freigeben``.
    :param reason: Why the minutes are reopened; required then, ignored otherwise.
    :param next_meeting: Next meeting to plan; only when closing.
    :return: The meeting.
    :raises ReleaseRequired: for closing or reopening without the right.
    :raises CommitteeError: for a step that does not exist from the current status, a missing
        reason, a next meeting that breaks a rule, or taken-over minutes (#603) that would go
        back to ``planned`` or ``running`` or be closed this way.
    """
    current = meeting.status
    if target == MeetingStatus.FINAL and meeting.imported:
        raise coded(
            CommitteeError(
                _("Eine übernommene Sitzung wird mit „Übernahme abschließen“ abgeschlossen."),
                "status",
            ),
            "conflict",
        )
    if meeting.imported and target in (MeetingStatus.PLANNED, MeetingStatus.RUNNING):
        raise CommitteeError(
            _("Eine übernommene Sitzung wird nicht geplant oder geführt, sie bleibt ein Entwurf."),
            "status",
        )
    if target == MeetingStatus.FINAL and current == MeetingStatus.REVIEW:
        if not can_release:
            raise ReleaseRequired
        return _close(db, group, meeting, user, next_meeting)
    if target == MeetingStatus.REVIEW and current in (MeetingStatus.SIGNING, MeetingStatus.FINAL):
        if not can_release:
            raise ReleaseRequired
        return reopen_meeting(db, meeting, reason)
    if next_meeting is not None:
        raise CommitteeError(
            _("Die nächste Sitzung lässt sich nur beim Abschließen anlegen."), "next_meeting"
        )
    steps = {
        (MeetingStatus.PLANNED, MeetingStatus.RUNNING): start_meeting,
        (MeetingStatus.RUNNING, MeetingStatus.REVIEW): submit_for_review,
        (MeetingStatus.RUNNING, MeetingStatus.PLANNED): step_back_to_planned,
        (MeetingStatus.REVIEW, MeetingStatus.RUNNING): step_back_to_running,
    }
    step = steps.get((current, target))
    if step is None:
        raise CommitteeError(
            _("Aus dem Status „{status}“ geht es nicht nach „{target}“.").format(
                status=_status_label(current), target=_status_label(target)
            ),
            "status",
        )
    return step(db, meeting)


def _status_label(status: MeetingStatus) -> str:
    """Names a status for a message.

    :param status: The status.
    :return: Its German label.
    """
    return str(MEETING_STATUS_LABELS[status])


def _close(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    user: User,
    next_meeting: NextMeeting | None,
) -> CommitteeMeeting:
    """Closes the minutes and plans the next meeting if asked.

    The next meeting takes this one as ``previous_meeting_id``, whatever lies between.

    :param db: Database session.
    :param group: Group of the committee.
    :param meeting: The meeting in ``review``.
    :param user: The user closing.
    :param next_meeting: Next meeting to plan, or none.
    :return: The closed meeting.
    :raises CommitteeError: when the next meeting breaks a rule; the caller rolls back.
    """
    # Locked before anything is decided: the chair or the day may have changed since it was read
    meeting = lock_meeting(db, meeting.id)
    if next_meeting is not None and next_meeting.day <= meeting.day:
        raise CommitteeError(_("Die nächste Sitzung muss nach dieser liegen."), "next_meeting.day")
    if next_meeting is not None:
        check_days(CommitteeError, historic=True, **{"next_meeting.day": next_meeting.day})
    closed = close_meeting(db, meeting, user, require_signatures=needs_signatures(db, meeting))
    if next_meeting is not None:
        # Without a template there is no title to take, so the next meeting keeps the one of this
        following = plan_meeting(
            db,
            group,
            MeetingValues(
                day=next_meeting.day,
                title=None if next_meeting.template is not None else meeting.title,
            ),
            next_meeting.template,
        )
        following.previous_meeting_id = closed.id
        db.flush()
    return closed


def set_attendances(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    entries: list[AttendanceEntry],
) -> list[CommitteeAttendance]:
    """Makes the attendance list exactly the entered one: add, change and remove in one go.

    People not listed are removed, so guests are removed by leaving them out. Every change
    lands in the history as with the single steps.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param entries: The whole list: members and free-text names with their status.
    :return: The entries of the list, in the order given.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for a person twice, an empty person, a stranger, or too many entries.
    """
    if len(entries) > MAX_ATTENDANCES:
        raise CommitteeError(_("Die Liste ist zu lang."), "entries")
    meeting = writable_meeting(db, meeting.id)
    resolved: list[tuple[uuid.UUID | None, str | None, AttendanceStatus]] = []
    seen: set[tuple[str, str]] = set()
    for place, entry in enumerate(entries):
        row = f"entries.{place}."
        membership_id, name = resolve_person(db, group, entry.person, row)
        if membership_id is None and name is None:
            raise CommitteeError(_("Die Person fehlt."), f"{row}membership_id")
        key = ("m", str(membership_id)) if membership_id is not None else ("n", name or "")
        if key in seen:
            raise CommitteeError(
                _("Jede Person darf nur einmal in der Liste stehen."),
                f"{row}membership_id" if membership_id is not None else f"{row}name",
            )
        seen.add(key)
        resolved.append((membership_id, name, entry.status))
    result = [
        set_attendance(db, group, meeting, Person(membership_id=membership_id, name=name), status)
        for membership_id, name, status in resolved
    ]
    kept = {entry.id for entry in result}
    for existing in db.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    ).all():
        if existing.id not in kept:
            remove_attendance(db, existing)
    return result


def checks(db: Session, meeting: CommitteeMeeting, can_confidential: bool) -> list[MinutesCheck]:
    """Lists what is still open before the minutes are closed; the hints never block.

    Confidential items and their tasks count only for a reader with the right, so the list
    does not tell that they exist. An item that was postponed needs no result.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :return: The hints that apply, in a fixed order.
    """
    found: list[MinutesCheck] = []
    without_result = tuple(
        item.id
        for item in visible_items(db, meeting, can_confidential)
        if not (item.result or "").strip() and item.outcome != "deferred"
    )
    if without_result:
        found.append(
            MinutesCheck(
                CHECK_ITEMS_WITHOUT_RESULT,
                _("Punkte ohne Ergebnis: {count}").format(count=len(without_result)),
                without_result,
            )
        )
    unassigned = tuple(
        task.id
        for task in visible_tasks(db, meeting, can_confidential)
        if task.status in ACTIVE_TASK_STATUSES and not _has_assignee(db, task)
    )
    if unassigned:
        found.append(
            MinutesCheck(
                CHECK_TASKS_WITHOUT_PERSON,
                _("Aufgaben ohne Person: {count}").format(count=len(unassigned)),
                unassigned,
            )
        )
    later = db.scalar(
        select(func.count())
        .select_from(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == meeting.group_id,
            CommitteeMeeting.day > meeting.day,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
            CommitteeMeeting.imported.is_(False),
        )
    )
    if not later and not meeting.imported:
        found.append(
            MinutesCheck(CHECK_NO_NEXT_MEETING, _("Es ist keine nächste Sitzung geplant."))
        )
    return found


def _has_assignee(db: Session, task: CommitteeTask) -> bool:
    """Tells whether somebody is responsible for a task.

    :param db: Database session.
    :param task: The task.
    :return: ``True`` with at least one person.
    """
    return (
        db.scalar(
            select(CommitteeTaskAssignee.id)
            .where(CommitteeTaskAssignee.task_id == task.id)
            .limit(1)
        )
        is not None
    )


def _section_ids_of_items(snapshot: dict[str, Any]) -> list[str]:
    """Finds the section of every item of a snapshot, also for the first layout (version 1).

    Version 1 did not store ``section_id`` at the items, only the name of the section. The items
    are in agenda order, so a name is matched to the first section of that name from the section
    of the previous item on; this keeps rubrics with equal names apart.

    :param snapshot: The snapshot, as stored.
    :return: The section id for every item, in the order of ``items``; an empty text when no
        section matches (the item then shows in no section).
    """
    sections = snapshot.get("sections", [])
    found: list[str] = []
    start = 0
    for item in snapshot.get("items", []):
        if item.get("section_id"):
            found.append(str(item["section_id"]))
            start = next(
                (i for i, s in enumerate(sections) if str(s["id"]) == str(item["section_id"])),
                start,
            )
            continue
        match = next(
            (
                i
                for i in [*range(start, len(sections)), *range(0, start)]
                if sections[i].get("name") == item.get("section")
            ),
            None,
        )
        if match is None:
            found.append("")
            continue
        start = match
        found.append(str(sections[match]["id"]))
    return found


def minutes(
    db: Session,
    meeting: CommitteeMeeting,
    can_confidential: bool,
    hidden: Collection[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Puts the minutes in one piece: header, attendance, items by section, decisions and tasks.

    A meeting in ``signing`` or ``final`` is read from its snapshot, any other from the live
    data. Confidential entries are left out for a reader without the right; the numbers of the
    items count only what the reader sees, without a gap.

    :param db: Database session.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :param hidden: ``visibility.confidential_object_ids`` of the group, for a caller that reads
        many minutes; read here when left out.
    :return: A JSON-compatible mapping: ``meeting``, ``attendance``, ``sections`` (with
        ``items``), ``decisions``, ``tasks``, ``appointments``, ``birthdays``, ``links``,
        ``elections`` (#755), ``deferred_topics`` and ``wanted_topics`` (the end of the minutes,
        #598). Fields a snapshot of the first layout lacks (preparation, result, notes, blocks) are
        ``None`` or empty.
    """
    closed = meeting.status in (MeetingStatus.SIGNING, MeetingStatus.FINAL) and meeting.snapshot
    source = meeting.snapshot if closed else build_snapshot(db, meeting)
    # Live data carry the flags of today
    document = document_of_snapshot(
        db, meeting.group_id, source, can_confidential, hidden if closed else ()
    )
    header = document["meeting"]
    header["status"] = meeting.status.value
    header["imported"] = meeting.imported
    header["finalised_at"] = (
        meeting.finalised_at.isoformat() if closed and meeting.finalised_at else None
    )
    header["snapshot_sha256"] = snapshot_checksum(meeting.snapshot) if closed else None
    return document


def document_of_snapshot(
    db: Session,
    group_id: uuid.UUID,
    source: dict[str, Any],
    can_confidential: bool,
    hidden: Collection[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Lays a snapshot out as the document ``minutes`` returns, for any snapshot (#756).

    Also used for an earlier version of reopened minutes (``signing.versions_of``). The header
    keeps what the snapshot says; the caller adds status, time of closing and checksum.

    The topics at the end are checked against the topics as they are today (#795): one that was
    deleted or flagged confidential since closing is left out for a reader without the right; the
    stored snapshot and its checksum stay as they are.

    :param db: Database session.
    :param group_id: Group of the meeting; topics of other groups in the snapshot are left out.
    :param source: A snapshot as ``build_snapshot`` makes it, live or stored.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :param hidden: ``visibility.confidential_object_ids`` of the group, read here when left out.
    :return: The document, see ``minutes``.
    """
    if hidden is None:
        hidden = () if can_confidential else confidential_object_ids(db, group_id)
    snapshot = visible_snapshot(source, can_confidential, hidden)
    items_of: dict[str, list[dict[str, Any]]] = {}
    numbers: dict[str, int] = {}
    section_ids = _section_ids_of_items(snapshot)
    for number, (item, section_id) in enumerate(
        zip(snapshot.get("items", []), section_ids, strict=True), start=1
    ):
        numbers[item["id"]] = number
        items_of.setdefault(section_id, []).append(
            {
                "preparation": None,
                "result": None,
                **item,
                "section_id": section_id,
                "number": number,
            }
        )
    deferred_topics, wanted_topics = current_topics(
        db,
        group_id,
        [snapshot.get("deferred_topics", []), snapshot.get("wanted_topics", [])],
        can_confidential,
    )
    return {
        "meeting": dict(snapshot["meeting"]),
        "attendance": snapshot.get("attendance", []),
        "sections": [
            {"blocks": [], **section, "items": items_of.get(section["id"], [])}
            for section in snapshot.get("sections", [])
        ],
        "decisions": [
            {
                "item_id": None,
                **entry,
                "number": normalised_number(entry.get("number")),
                "item_number": numbers.get(str(entry.get("item_id"))),
            }
            for entry in snapshot.get("decisions", [])
        ],
        "tasks": [
            {
                "item_id": None,
                "note": None,
                **entry,
                "item_number": numbers.get(str(entry.get("item_id"))),
            }
            for entry in snapshot.get("tasks", [])
        ],
        "appointments": snapshot.get("appointments", []),
        "birthdays": snapshot.get("birthdays", []),
        "links": snapshot.get("links", []),
        "decision_links": snapshot.get("decision_links", []),
        "elections": snapshot.get("elections", []),
        "deferred_topics": deferred_topics,
        "wanted_topics": wanted_topics,
    }
