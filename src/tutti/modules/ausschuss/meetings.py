# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules for meetings of the committee (#592): the only place that writes meetings, sections,
attendance and the status of the minutes.

A meeting runs ``planned``, ``running``, ``review``, ``signing`` (only when somebody is named for
a line to sign, ``signing.py``, #756) and ``final``; ``cancelled`` is a side branch. ``signing``
and ``final`` are read-only (``common.MeetingLocked``): every service that writes something of the
meeting locks it through ``common.writable_meeting`` first. Closing the minutes writes
``snapshot`` (``snapshot.py``), reopening them revokes the signatures, keeps the closed snapshot
as a version and clears it.

Minutes taken over from before Tutti (``imported``, #603) start in ``review`` (they are neither
planned nor held, so the minutes can be written at once) and are closed by ``close_import``
(``imports.py`` calls it): no signatures, open tasks set to done. They never go back to
``planned`` or ``running``.
Deleting a meeting removes its history as well (the history names free-text people), the
documents of the meeting with their files, and sets topics it alone had scheduled back to
``requested``; the topics themselves stay.
"""

import uuid
from dataclasses import dataclass
from datetime import date, time
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.filestore import FileStore
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.markdown_text import is_web_link
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeDecision,
    CommitteeElection,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeReminderSent,
    CommitteeRubric,
    CommitteeSection,
    CommitteeSignature,
    CommitteeTask,
    CommitteeTaskStatus,
    CommitteeTemplate,
    CommitteeTemplateSection,
    CommitteeTopic,
    Group,
    MeetingKind,
    MeetingStatus,
    Membership,
    ObjectEvent,
    QuorumMode,
    TopicStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.assembly_rules import (
    AssemblyRules,
    apply_assembly,
    assembly_rules_of,
    checked_assembly,
)
from tutti.modules.ausschuss.common import (
    CastingVoteUsed,
    CommitteeError,
    MinutesKept,
    Person,
    RulesFixed,
    changes_of,
    check_times,
    deleted_flag,
    lock_meeting,
    person_label,
    required_text,
    resolve_person,
    text_or_none,
    writable_meeting,
)
from tutti.modules.ausschuss.decisions import assign_numbers
from tutti.modules.ausschuss.documents import forget_meeting_documents
from tutti.modules.ausschuss.history import (
    DECISION_KIND,
    ELECTION_KIND,
    ITEM_KIND,
    MEETING_FIELDS,
    MEETING_KIND,
    RULE_LABELS,
    TASK_KIND,
)
from tutti.modules.ausschuss.history_text import MEETING_STATUS_LABELS
from tutti.modules.ausschuss.items import settle_topics
from tutti.modules.ausschuss.loading import rubric_in_group, template_in_group
from tutti.modules.ausschuss.quorum import (
    Rules,
    apply_rules,
    checked_rules,
    recorded_rules,
    require_open_quorum,
    rules_from_template,
    rules_of,
    seats_on_day,
)
from tutti.modules.ausschuss.recorded import DOCUMENT_KIND
from tutti.modules.ausschuss.snapshot import closing_snapshot, snapshot_checksum
from tutti.modules.ausschuss.tasks import set_task_status, settled_at
from tutti.modules.ausschuss.topics import change_topic_status, release_topic_if_unused
from tutti.modules.ausschuss.visibility import confidential_object_ids

# Longest reason for reopening minutes
MAX_REASON = 2000


@dataclass(frozen=True)
class MeetingValues:
    """What is entered for a meeting.

    :param title: Title; left out, the title of the template is taken.
    :param day: Day of the meeting.
    :param starts_at: Start on a quarter of an hour; left out, the one of the template.
    :param ends_at: End on a quarter of an hour; left out, the one of the template.
    :param location: Place; left out, the one of the template.
    :param online_url: Link for people taking part online.
    :param chair: Who chairs.
    :param minutes_by: Who keeps the minutes.
    :param assembly: Kind and rules of a general meeting (#755) that replace the ones of the
        template; ``None`` takes the template's.
    """

    day: date
    title: str | None = None
    starts_at: time | None = None
    ends_at: time | None = None
    location: str | None = None
    online_url: str | None = None
    chair: Person = Person()
    minutes_by: Person = Person()
    assembly: AssemblyRules | None = None


def _meeting_values(db: Session, meeting: CommitteeMeeting) -> dict[str, Any]:
    """Reads the fields of a meeting that appear in the history.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Values by the names of ``MEETING_FIELDS``, people as their display names; the rules
        of procedure are missing, ``update_rules`` records them.
    """
    values: dict[str, Any] = {
        name: getattr(meeting, name, None) for name in MEETING_FIELDS if name not in RULE_LABELS
    }
    values["chair"] = person_label(db, meeting.chair_membership_id, meeting.chair_name)
    values["minutes_by"] = person_label(
        db, meeting.minutes_by_membership_id, meeting.minutes_by_name
    )
    return values


def _apply_meeting(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    values: MeetingValues,
    template: CommitteeTemplate | None,
) -> None:
    """Checks the values of a meeting and writes them into it.

    :param db: Database session.
    :param group: Group of the meeting.
    :param meeting: The meeting to fill.
    :param values: Entered values.
    :param template: Template whose title, place and times fill what was left out.
    :raises CommitteeError: when a value breaks a rule.
    """
    # Historic: old minute books are taken over with the day of their meeting
    check_days(CommitteeError, meeting, historic=True, day=values.day)
    title = values.title or (template.title if template else None)
    starts_at = values.starts_at if values.starts_at is not None else _of(template, "starts_at")
    ends_at = values.ends_at if values.ends_at is not None else _of(template, "ends_at")
    location = values.location if values.location is not None else _of(template, "location")
    meeting.starts_at, meeting.ends_at = check_times(starts_at, ends_at)
    meeting.title = required_text(title, "title", _("Der Titel"))
    meeting.day = values.day
    meeting.location = text_or_none(location, "location", _("Der Ort"))
    meeting.online_url = _online_url(values.online_url)
    meeting.chair_membership_id, meeting.chair_name = resolve_person(
        db, group, values.chair, "chair_"
    )
    meeting.minutes_by_membership_id, meeting.minutes_by_name = resolve_person(
        db, group, values.minutes_by, "minutes_by_"
    )


def _online_url(value: str | None) -> str | None:
    """Checks the link for taking part online: only ``http`` and ``https`` targets.

    :param value: Entered link.
    :return: The trimmed link, ``None`` when empty.
    :raises CommitteeError: when it is too long or does not use http or https.
    """
    link = text_or_none(value, "online_url", _("Der Online-Link"), 500)
    if link is not None and not is_web_link(link):
        raise CommitteeError(
            _("Der Online-Link muss mit http:// oder https:// beginnen."), "online_url"
        )
    return link


def _of(template: CommitteeTemplate | None, name: str) -> Any:
    """Reads a default from a template.

    :param template: The template, or none.
    :param name: Attribute of the template.
    :return: The value, ``None`` without a template.
    """
    return getattr(template, name) if template is not None else None


def create_meeting(
    db: Session,
    group: Group,
    values: MeetingValues,
    template: CommitteeTemplate | None = None,
    *,
    imported: bool = False,
    meeting_id: uuid.UUID | None = None,
) -> CommitteeMeeting:
    """Creates a meeting, with the sections of a template if there is one.

    The sections copy the name of their rubric and the building blocks of the template, the
    meeting copies its rules of procedure (quorum, majority, deciding vote, #754; the neutral
    defaults without a template). The meeting before it (the latest one that is not cancelled)
    becomes ``previous_meeting_id``.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :param template: Template of the group (``loading.template_in_group``), or none.
    :param imported: Minutes taken over from before Tutti (#603); the day may not lie ahead and
        the meeting starts in ``review``: it is neither planned nor held, so the minutes can be
        written at once.
    :param meeting_id: Id of the meeting when something is stored under it already, else a new one.
    :return: The new meeting, status ``planned`` (``review`` when taken over), flushed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the template is not one of the group.
    """
    if template is not None:
        template_in_group(db, group, template.id)
    meeting = CommitteeMeeting(
        id=meeting_id or uuid.uuid4(),
        group_id=group.id,
        status=MeetingStatus.REVIEW if imported else MeetingStatus.PLANNED,
        template_id=template.id if template else None,
        imported=imported,
    )
    # The rules are copied, so changing the template later leaves this meeting as it is (#754)
    apply_rules(meeting, rules_of(template) if template is not None else Rules())
    # Kind and rules of a general meeting are copied the same way (#755)
    apply_assembly(
        meeting,
        checked_assembly(values.assembly)
        if values.assembly is not None
        else assembly_rules_of(template)
        if template is not None
        else AssemblyRules(),
    )
    if meeting.kind == MeetingKind.GENERAL_ASSEMBLY:
        # Head counts give no quorum by share (#755); the statute decides, not Tutti
        meeting.quorum_mode = QuorumMode.ANY
    if imported:
        _require_past(values.day)
    _apply_meeting(db, group, meeting, values, template)
    meeting.previous_meeting_id = _previous_id(db, group, values.day, meeting.id)
    db.add(meeting)
    db.flush()
    if template is not None:
        _copy_sections(db, group, meeting, template)
    record_event(
        db,
        group_id=group.id,
        kind=MEETING_KIND,
        object_id=meeting.id,
        event="created",
        data=_meeting_values(db, meeting),
    )
    return meeting


def check_taken_over(values: MeetingValues) -> None:
    """Checks day and title of taken-over minutes before their file is read and stored (#1227).

    ``create_meeting`` checks everything again; this names a wrong day before a wrong file and
    stores nothing for it.

    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    _require_past(values.day)
    check_days(CommitteeError, None, historic=True, day=values.day)
    text_or_none(values.title, "title", _("Der Titel"))


def _require_past(day: date) -> None:
    """Checks that the day of taken-over minutes is today or earlier (#603).

    :param day: Day of the meeting.
    :raises CommitteeError: when it lies ahead.
    """
    if day > today():
        raise CommitteeError(
            _("Eine übernommene Sitzung muss heute oder früher stattgefunden haben."), "day"
        )


def _previous_id(
    db: Session, group: Group, day: date, own_id: uuid.UUID | None = None
) -> uuid.UUID | None:
    """Finds the meeting before a day: the latest one that is not cancelled.

    :param db: Database session.
    :param group: Group of the committee.
    :param day: Day of the meeting whose predecessor is wanted.
    :param own_id: The meeting itself, which never is its own predecessor.
    :return: Id of the meeting before, ``None`` for the first one.
    """
    query = select(CommitteeMeeting.id).where(
        CommitteeMeeting.group_id == group.id,
        CommitteeMeeting.day < day,
        CommitteeMeeting.status != MeetingStatus.CANCELLED,
    )
    if own_id is not None:
        query = query.where(CommitteeMeeting.id != own_id)
    return db.scalar(
        query.order_by(
            CommitteeMeeting.day.desc(),
            CommitteeMeeting.created_at.desc(),
            CommitteeMeeting.id.desc(),
        ).limit(1)
    )


def plan_meeting(
    db: Session,
    group: Group,
    values: MeetingValues,
    template: CommitteeTemplate | None = None,
) -> CommitteeMeeting:
    """Creates a meeting like ``create_meeting`` and lists the committee as expected.

    This is what "new meeting" does in the pages and the API: the sections of the template and
    the members of the committee on the day as ``expected`` (``expect_seats``).

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :param template: Template of the group, or none.
    :return: The new meeting, status ``planned``, flushed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the template is not one of the group.
    """
    meeting = create_meeting(db, group, values, template)
    expect_seats(db, group, meeting)
    return meeting


def _copy_sections(
    db: Session, group: Group, meeting: CommitteeMeeting, template: CommitteeTemplate
) -> None:
    """Gives a new meeting the sections of its template, in order.

    :param db: Database session.
    :param group: Group of the meeting.
    :param meeting: The new meeting.
    :param template: The template.
    """
    rows = db.execute(
        select(CommitteeTemplateSection, CommitteeRubric)
        .join(CommitteeRubric, CommitteeRubric.id == CommitteeTemplateSection.rubric_id)
        .where(CommitteeTemplateSection.template_id == template.id)
        .order_by(CommitteeTemplateSection.position, CommitteeTemplateSection.id)
    ).all()
    for position, (template_section, rubric) in enumerate(rows):
        db.add(
            CommitteeSection(
                id=uuid.uuid4(),
                group_id=group.id,
                meeting_id=meeting.id,
                rubric_id=rubric.id,
                name=rubric.name,
                position=position,
                blocks=list(template_section.blocks),
            )
        )
    db.flush()


def update_meeting(
    db: Session, group: Group, meeting: CommitteeMeeting, values: MeetingValues
) -> CommitteeMeeting:
    """Changes a meeting and records what changed.

    The number of a decision carries the year of the day, so a meeting with decisions cannot move
    into another year.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param values: Entered values.
    :return: The meeting, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule or the day changes of a meeting that is
        not ``planned`` (taken-over minutes may change their day, it may not lie ahead).
    """
    meeting = writable_meeting(db, meeting.id)
    before = _meeting_values(db, meeting)
    if (
        values.day != meeting.day
        and meeting.status != MeetingStatus.PLANNED
        and not meeting.imported
    ):
        raise coded(
            CommitteeError(_("Nur eine geplante Sitzung lässt sich verschieben."), "day"),
            "conflict",
        )
    if values.day.year != meeting.day.year and db.scalar(
        select(CommitteeDecision.id).where(CommitteeDecision.meeting_id == meeting.id).limit(1)
    ):
        raise coded(
            CommitteeError(
                _("Die Sitzung hat Beschlüsse und kann nicht in ein anderes Jahr verlegt werden."),
                "day",
            ),
            "conflict",
        )
    if meeting.imported:
        _require_past(values.day)
    _apply_meeting(db, group, meeting, values, None)
    if values.day != before["day"]:
        meeting.previous_meeting_id = _previous_id(db, group, values.day, meeting.id)
        _forget_reminders(db, meeting)
    db.flush()
    changes = changes_of(before, _meeting_values(db, meeting))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="updated",
            data={"changes": changes},
        )
    return meeting


def update_rules(
    db: Session, group: Group, meeting: CommitteeMeeting, rules: Rules
) -> CommitteeMeeting:
    """Changes the rules of procedure of a planned meeting and records what changed (#1449).

    Agenda and attendance stay. Once the meeting runs its rules are fixed: decisions may already
    have been taken by them.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param rules: All rules as they shall be.
    :return: The meeting, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises RulesFixed: when the meeting is not ``planned``.
    :raises CastingVoteUsed: when the casting vote goes although a decision used it.
    :raises CommitteeError: when a rule is not possible, e.g. a share of the members for a general
        meeting.
    """
    meeting = writable_meeting(db, meeting.id)
    if meeting.status != MeetingStatus.PLANNED:
        raise RulesFixed
    rules = checked_rules(rules)
    require_open_quorum(meeting.kind, rules)
    if not rules.casting_vote and db.scalar(
        select(CommitteeDecision.id)
        .where(
            CommitteeDecision.meeting_id == meeting.id,
            CommitteeDecision.casting_vote_used.is_(True),
        )
        .limit(1)
    ):
        raise CastingVoteUsed
    before = recorded_rules(meeting)
    apply_rules(meeting, rules)
    db.flush()
    changes = changes_of(before, recorded_rules(meeting))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="updated",
            data={"changes": changes},
        )
    return meeting


def template_rules(db: Session, group: Group, meeting: CommitteeMeeting) -> Rules:
    """Reads the rules the template of a meeting has now, as the meeting can take them over.

    :param db: Database session.
    :param group: Group of the request.
    :param meeting: The meeting.
    :return: The rules, fitted to the kind of the meeting.
    :raises CommitteeError: for a meeting without a template or whose template was deleted.
    """
    if meeting.template_id is None:
        raise CommitteeError(_("Zu dieser Sitzung gibt es keine Vorlage mehr."))
    return rules_from_template(meeting, template_in_group(db, group, meeting.template_id))


def _forget_reminders(db: Session, meeting: CommitteeMeeting) -> None:
    """Lets the reminder of a meeting go out once more, after it moved or takes place again.

    The mail sent before names a day that is no longer true (#1089).

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    """
    db.execute(delete(CommitteeReminderSent).where(CommitteeReminderSent.meeting_id == meeting.id))


class _Unchanged:
    """Marks a time that ``reschedule_meeting`` leaves as it is (``None`` removes it)."""


UNCHANGED = _Unchanged()


def reschedule_meeting(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    day: date,
    starts_at: time | None | _Unchanged = UNCHANGED,
    ends_at: time | None | _Unchanged = UNCHANGED,
) -> CommitteeMeeting:
    """Moves a planned meeting to another day or time; everything else stays.

    Items, attendance and the line-up stay as they are, the meeting before is looked up again for
    the new day.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param day: The new day.
    :param starts_at: New start, ``None`` removes it, ``UNCHANGED`` keeps it.
    :param ends_at: New end, ``None`` removes it, ``UNCHANGED`` keeps it.
    :return: The meeting, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the meeting is not ``planned`` or a value breaks a rule.
    """
    meeting = writable_meeting(db, meeting.id)
    if meeting.status != MeetingStatus.PLANNED:
        raise coded(
            CommitteeError(_("Nur eine geplante Sitzung lässt sich verschieben."), "day"),
            "conflict",
        )
    return update_meeting(
        db,
        group,
        meeting,
        MeetingValues(
            day=day,
            title=meeting.title,
            starts_at=meeting.starts_at if isinstance(starts_at, _Unchanged) else starts_at,
            ends_at=meeting.ends_at if isinstance(ends_at, _Unchanged) else ends_at,
            location=meeting.location,
            online_url=meeting.online_url,
            chair=Person(meeting.chair_membership_id, meeting.chair_name),
            minutes_by=Person(meeting.minutes_by_membership_id, meeting.minutes_by_name),
        ),
    )


# --- Status ---------------------------------------------------------------------------------


def _transition(
    db: Session,
    meeting: CommitteeMeeting,
    allowed: tuple[MeetingStatus, ...],
    target: MeetingStatus,
) -> CommitteeMeeting:
    """Moves a meeting to another status, checking where it comes from, and records it.

    :param db: Database session.
    :param meeting: The meeting.
    :param allowed: Statuses the move may start from.
    :param target: The new status.
    :return: The locked meeting, status set, not yet flushed.
    :raises CommitteeError: when the meeting is in another status.
    """
    locked = lock_meeting(db, meeting.id)
    if locked.status not in allowed:
        raise coded(
            CommitteeError(
                _("Aus dem Status „{status}“ geht es nicht nach „{target}“.").format(
                    status=MEETING_STATUS_LABELS[locked.status],
                    target=MEETING_STATUS_LABELS[target],
                ),
                "status",
            ),
            "conflict",
        )
    old = locked.status
    locked.status = target
    db.flush()
    record_event(
        db,
        group_id=locked.group_id,
        kind=MEETING_KIND,
        object_id=locked.id,
        event="status",
        data={"status": [old, target]},
    )
    return locked


def start_meeting(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Opens the meeting: ``planned`` becomes ``running``.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``planned``.
    """
    return _transition(db, meeting, (MeetingStatus.PLANNED,), MeetingStatus.RUNNING)


def submit_for_review(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Ends the meeting and hands the minutes to the review: ``running`` becomes ``review``.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``running``.
    """
    return _transition(db, meeting, (MeetingStatus.RUNNING,), MeetingStatus.REVIEW)


def step_back_to_planned(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Takes a meeting that was started by mistake back: ``running`` becomes ``planned``.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``running``.
    """
    return _transition(db, meeting, (MeetingStatus.RUNNING,), MeetingStatus.PLANNED)


def step_back_to_running(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Takes the minutes back from the review to the writing: ``review`` becomes ``running``.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``review``.
    """
    return _transition(db, meeting, (MeetingStatus.REVIEW,), MeetingStatus.RUNNING)


def cancel_meeting(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Cancels a meeting that has not been reviewed yet.

    Topics only this meeting had scheduled go back to ``requested``.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``planned`` or ``running``.
    """
    locked = _transition(
        db, meeting, (MeetingStatus.PLANNED, MeetingStatus.RUNNING), MeetingStatus.CANCELLED
    )
    _release_topics(db, _topics_of(db, locked.id))
    return locked


def reinstate_meeting(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Takes a cancelled meeting back to ``planned``; its topics are scheduled again.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``cancelled``.
    """
    locked = _transition(db, meeting, (MeetingStatus.CANCELLED,), MeetingStatus.PLANNED)
    _forget_reminders(db, locked)
    for topic in _topics_of(db, locked.id):
        if topic.status == TopicStatus.REQUESTED:
            change_topic_status(db, topic, TopicStatus.SCHEDULED)
    return locked


def close_meeting(
    db: Session,
    meeting: CommitteeMeeting,
    user: User,
    *,
    require_signatures: bool,
    from_open: bool = False,
) -> CommitteeMeeting:
    """Closes the minutes after the review and freezes what came from living objects.

    The decisions without a number are numbered first (``decisions.assign_numbers``), then the
    topic store follows the items (``items.settle_topics``: postponed items become deferred
    topics, finished ones done), then ``snapshot`` is written (``snapshot.closing_snapshot``), with
    the time and the user. The meeting becomes ``signing`` when ``require_signatures`` is set (#756,
    ``signing.needs_signatures``) and ``final`` otherwise.

    Taken-over minutes (``imported``, #603) are closed from ``review`` (``from_open``, where they
    start) without signatures; their open tasks are set to done first, and the topic store is
    left alone: old minutes do not move today's topics.

    :param db: Database session, the caller commits.
    :param meeting: The meeting, in ``review``.
    :param user: The user closing the minutes.
    :param require_signatures: ``True`` to wait for signatures in ``signing``.
    :param from_open: Close taken-over minutes (``close_import``).
    :return: The meeting, flushed.
    :raises CommitteeError: when it is not in ``review`` (``from_open``: or not taken over).
    """
    locked = lock_meeting(db, meeting.id)
    if from_open and not locked.imported:
        raise coded(
            CommitteeError(_("Nur eine übernommene Sitzung lässt sich so abschließen."), "status"),
            "conflict",
        )
    if locked.status != MeetingStatus.REVIEW:
        raise coded(
            CommitteeError(
                _("Nur ein Protokoll in der Durchsicht lässt sich abschließen."), "status"
            ),
            "conflict",
        )
    old_status = locked.status
    if locked.imported:
        _finish_open_tasks(db, locked, user)
    assign_numbers(db, locked)
    if not locked.imported:
        settle_topics(db, locked)
    db.flush()
    snapshot = closing_snapshot(db, locked)
    target = MeetingStatus.SIGNING if require_signatures else MeetingStatus.FINAL
    locked.snapshot = snapshot
    locked.finalised_at = utc_now()
    locked.finalised_by_id = user.id
    locked.status = target
    db.flush()
    record_event(
        db,
        group_id=locked.group_id,
        kind=MEETING_KIND,
        object_id=locked.id,
        event="status",
        data={
            "status": [old_status, target],
            "snapshot_sha256": snapshot_checksum(snapshot),
        },
    )
    return locked


def _finish_open_tasks(db: Session, meeting: CommitteeMeeting, user: User) -> None:
    """Sets the open tasks of taken-over minutes to done, as they were settled long ago (#603).

    Nobody is notified: the committee knows no mails or push messages for tasks. Each change
    lands in the history of the task.

    :param db: Database session, the caller commits.
    :param meeting: The locked meeting.
    :param user: The user closing the minutes, recorded as the one who ticked them off; the time
        is the day of the meeting (``tasks.settled_at``), not the moment of closing.
    """
    for task in db.scalars(
        select(CommitteeTask)
        .where(
            CommitteeTask.meeting_id == meeting.id,
            CommitteeTask.status.in_((CommitteeTaskStatus.OPEN, CommitteeTaskStatus.IN_PROGRESS)),
        )
        .order_by(CommitteeTask.created_at, CommitteeTask.id)
    ):
        set_task_status(db, task, CommitteeTaskStatus.DONE, user)
        task.completed_at = settled_at(meeting)


def complete_signing(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Finishes the signing: ``signing`` becomes ``final``.

    Whether every required signature is there is for the signing service (#756) to check first.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The meeting.
    :raises CommitteeError: when it is not ``signing``.
    """
    return _transition(db, meeting, (MeetingStatus.SIGNING,), MeetingStatus.FINAL)


def reopen_meeting(db: Session, meeting: CommitteeMeeting, reason: str | None) -> CommitteeMeeting:
    """Opens closed minutes again: ``signing`` or ``final`` becomes ``review``.

    The signatures are revoked with the reason (they stay as a record), the closed snapshot is
    kept as a version (``CommitteeMeetingVersion``, so the old text stays readable next to its
    revoked signatures) and dropped from the meeting (closing writes a new one). The history
    names the old checksum and who signed in which role.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :param reason: Why it is reopened; required.
    :return: The meeting, flushed.
    :raises CommitteeError: without a reason, or when the meeting is not ``signing`` or ``final``.
    """
    reason = required_text(reason, "reason", _("Die Begründung"), MAX_REASON)
    locked = lock_meeting(db, meeting.id)
    if locked.status not in (MeetingStatus.SIGNING, MeetingStatus.FINAL):
        raise coded(
            CommitteeError(
                _("Nur ein abgeschlossenes Protokoll lässt sich wieder öffnen."), "status"
            ),
            "conflict",
        )
    old = locked.status
    old_checksum = snapshot_checksum(locked.snapshot) if locked.snapshot else None
    now = utc_now()
    revoked: list[dict[str, Any]] = []
    revoked_rows: list[CommitteeSignature] = []
    for signature in db.scalars(
        select(CommitteeSignature)
        .where(CommitteeSignature.meeting_id == locked.id, CommitteeSignature.revoked_at.is_(None))
        .order_by(CommitteeSignature.signed_at, CommitteeSignature.id)
    ):
        signature.revoked_at = now
        signature.revoked_reason = reason
        revoked_rows.append(signature)
        revoked.append(
            {
                "role": signature.role,
                "assembly": locked.kind == MeetingKind.GENERAL_ASSEMBLY,
                "person": person_label(db, signature.membership_id, signature.name),
                "on_device_name": signature.on_device_name,
                "signed_at": signature.signed_at,
            }
        )
    if locked.snapshot and old_checksum:
        version = CommitteeMeetingVersion(
            group_id=locked.group_id,
            meeting_id=locked.id,
            snapshot=locked.snapshot,
            snapshot_sha256=old_checksum,
            finalised_at=locked.finalised_at,
            finalised_by_id=locked.finalised_by_id,
            reopened_at=now,
            reopened_reason=reason,
        )
        db.add(version)
        db.flush()
        for signature in revoked_rows:
            signature.meeting_version_id = version.id
    locked.snapshot = None
    locked.finalised_at = None
    locked.finalised_by_id = None
    locked.status = MeetingStatus.REVIEW
    db.flush()
    record_event(
        db,
        group_id=locked.group_id,
        kind=MEETING_KIND,
        object_id=locked.id,
        event="reopened",
        data={
            "status": [old, MeetingStatus.REVIEW],
            "snapshot_sha256": old_checksum,
            "revoked_signatures": len(revoked),
            "revoked": revoked,
        },
        note=reason,
    )
    return locked


# --- Deleting -------------------------------------------------------------------------------


def _topics_of(db: Session, meeting_id: uuid.UUID) -> list[CommitteeTopic]:
    """Lists the topics that items of a meeting refer to.

    :param db: Database session.
    :param meeting_id: The meeting.
    :return: Topics by id.
    """
    return list(
        db.scalars(
            select(CommitteeTopic)
            .join(CommitteeItem, CommitteeItem.topic_id == CommitteeTopic.id)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .where(CommitteeSection.meeting_id == meeting_id)
            .distinct()
            .order_by(CommitteeTopic.id)
        )
    )


def _release_topics(db: Session, topics: list[CommitteeTopic]) -> None:
    """Sets scheduled topics back to ``requested`` where no live item refers to them any more.

    :param db: Database session.
    :param topics: Topics that were on the agenda of a meeting that goes or is cancelled.
    """
    for topic in topics:
        release_topic_if_unused(db, topic)


def keeps_minutes(db: Session, meeting: CommitteeMeeting) -> bool:
    """Tells whether a meeting has to stay because its minutes were closed once (#1112).

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``True`` with an earlier closed version (kept when minutes are reopened) or a
        numbered decision: the number is given away and stands in letters and printed minutes.
    """
    return bool(
        db.scalar(
            select(
                exists().where(CommitteeMeetingVersion.meeting_id == meeting.id)
                | exists().where(
                    CommitteeDecision.meeting_id == meeting.id,
                    CommitteeDecision.number.is_not(None),
                )
            )
        )
    )


def delete_meeting(db: Session, meeting: CommitteeMeeting, store: FileStore) -> None:
    """Deletes a meeting with everything in it and its history; topics stay.

    The history of the meeting, its items, decisions and tasks goes as well, also the entries of
    objects deleted before (their ``deleted`` event names the meeting): it names free-text
    people. One event stays, so the change log of the group tells who deleted which meeting (#1458).
    Of confidential tasks one event without any text stays, because the minutes of later meetings
    may name them (#1087). Documents are removed through the session so the storage quota
    gets the bytes back; their files go after the commit. Topics only this meeting had scheduled go
    back to ``requested``. Minutes in ``signing`` or ``final`` cannot be deleted, and reopening them
    does not change that: the closed version, its signatures and the numbers of the decisions stay
    (``keeps_minutes``).

    :param db: Database session, the caller commits.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param store: The file store holding the documents (``file_store(settings)``).
    :raises MeetingLocked: when the minutes are in ``signing`` or ``final``.
    :raises MinutesKept: when they were closed before or a decision has a number.
    """
    meeting = writable_meeting(db, meeting.id)
    if keeps_minutes(db, meeting):
        raise MinutesKept
    forget_meeting_documents(db, store, [meeting.id])
    topics = _topics_of(db, meeting.id)
    item_ids = list(
        db.scalars(
            select(CommitteeItem.id)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .where(CommitteeSection.meeting_id == meeting.id)
        )
    )
    decision_ids = list(
        db.scalars(select(CommitteeDecision.id).where(CommitteeDecision.meeting_id == meeting.id))
    )
    task_ids = list(
        db.scalars(select(CommitteeTask.id).where(CommitteeTask.meeting_id == meeting.id))
    )
    election_ids = list(
        db.scalars(select(CommitteeElection.id).where(CommitteeElection.meeting_id == meeting.id))
    )
    for kind, ids in ((ITEM_KIND, item_ids), (DECISION_KIND, decision_ids), (TASK_KIND, task_ids)):
        # Objects deleted before still have history; their "deleted" event names the meeting
        ids += db.scalars(
            select(ObjectEvent.object_id).where(
                ObjectEvent.group_id == meeting.group_id,
                ObjectEvent.kind == kind,
                ObjectEvent.event == "deleted",
                ObjectEvent.data["meeting"].astext == str(meeting.id),
            )
        )
    db.flush()
    secret_tasks = confidential_object_ids(db, meeting.group_id).intersection(task_ids)
    db.execute(
        delete(ObjectEvent).where(
            ObjectEvent.group_id == meeting.group_id,
            ((ObjectEvent.kind == MEETING_KIND) & (ObjectEvent.object_id == meeting.id))
            | ((ObjectEvent.kind == ITEM_KIND) & ObjectEvent.object_id.in_(item_ids))
            | ((ObjectEvent.kind == DECISION_KIND) & ObjectEvent.object_id.in_(decision_ids))
            | ((ObjectEvent.kind == TASK_KIND) & ObjectEvent.object_id.in_(task_ids))
            | ((ObjectEvent.kind == ELECTION_KIND) & ObjectEvent.object_id.in_(election_ids))
            | (
                (ObjectEvent.kind == DOCUMENT_KIND)
                & (ObjectEvent.data["meeting"].astext == str(meeting.id))
            ),
        )
    )
    record_event(
        db,
        group_id=meeting.group_id,
        kind=MEETING_KIND,
        object_id=meeting.id,
        event="deleted",
        data={"title": meeting.title, "day": meeting.day},
    )
    for task_id in sorted(secret_tasks):
        record_event(
            db,
            group_id=meeting.group_id,
            kind=TASK_KIND,
            object_id=task_id,
            event="deleted",
            data=deleted_flag(True),
        )
    db.delete(meeting)
    db.flush()
    db.expire_all()
    _release_topics(db, [db.get(CommitteeTopic, topic.id) for topic in topics])


# --- Attendance -----------------------------------------------------------------------------


def find_attendance(
    db: Session, meeting: CommitteeMeeting, membership_id: uuid.UUID | None, name: str | None
) -> CommitteeAttendance | None:
    """Finds the entry of a person on the attendance list.

    :param db: Database session.
    :param meeting: The meeting.
    :param membership_id: The member, ``None`` for a free-text name.
    :param name: The free-text name, used when there is no member.
    :return: The entry, ``None`` when the person is not on the list.
    """
    query = select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    if membership_id is not None:
        query = query.where(CommitteeAttendance.membership_id == membership_id)
    else:
        query = query.where(CommitteeAttendance.name == name)
    return db.scalar(query)


def set_attendance(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    person: Person,
    status: AttendanceStatus,
) -> CommitteeAttendance:
    """Sets how a person took part in the meeting; a person appears once.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param person: A member of the group or a free-text name.
    :param status: How the person took part.
    :return: The entry, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the person is missing or not a member of the group.
    """
    meeting = writable_meeting(db, meeting.id)
    membership_id, name = resolve_person(db, group, person)
    if membership_id is None and name is None:
        raise CommitteeError(_("Die Person fehlt."), "membership_id")
    entry = find_attendance(db, meeting, membership_id, name)
    old = entry.status if entry else None
    if entry is None:
        entry = CommitteeAttendance(
            id=uuid.uuid4(),
            group_id=group.id,
            meeting_id=meeting.id,
            membership_id=membership_id,
            name=name,
        )
        db.add(entry)
    entry.status = status
    db.flush()
    if old != status:
        record_event(
            db,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="attendance",
            data={"person": person_label(db, membership_id, name), "status": [old, status]},
        )
    return entry


def remove_attendance(db: Session, entry: CommitteeAttendance) -> None:
    """Removes a person from the attendance list.

    :param db: Database session, the caller commits.
    :param entry: The entry, loaded with ``loading.attendance_in_group``.
    :raises MeetingLocked: when the minutes are closed.
    """
    meeting = writable_meeting(db, entry.meeting_id)
    label = person_label(db, entry.membership_id, entry.name)
    old = entry.status
    db.delete(entry)
    db.flush()
    record_event(
        db,
        group_id=meeting.group_id,
        kind=MEETING_KIND,
        object_id=meeting.id,
        event="attendance",
        data={"person": label, "status": [old, None]},
    )


# How people answer for themselves; the others are set by whoever keeps the minutes
OWN_ATTENDANCE = (
    AttendanceStatus.PRESENT,
    AttendanceStatus.ONLINE,
    AttendanceStatus.EXCUSED,
)


def set_own_attendance(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    membership: Membership,
    status: AttendanceStatus,
) -> CommitteeAttendance:
    """Lets a member of the committee say whether they come, come online or are excused.

    Allowed for someone who is in the committee on the day of the meeting or already on the list,
    while the meeting is ``planned`` or ``running``.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param membership: Membership of the person answering, in this group.
    :param status: ``present``, ``online`` or ``excused``.
    :return: The entry, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for another status, another state of the meeting, or a person who is
        neither in the committee nor on the list.
    """
    if status not in OWN_ATTENDANCE:
        raise CommitteeError(
            _("Du kannst nur „Anwesend“, „Online“ oder „Entschuldigt“ wählen."), "status"
        )
    meeting = writable_meeting(db, meeting.id)
    if meeting.status not in (MeetingStatus.PLANNED, MeetingStatus.RUNNING):
        raise coded(
            CommitteeError(_("Für diese Sitzung lässt sich die Teilnahme nicht mehr melden.")),
            "closed",
        )
    if membership.group_id != group.id or not may_answer(db, meeting, membership):
        raise CommitteeError(
            _(
                "Nur Mitglieder des Ausschusses und Personen auf der Liste können ihre "
                "Teilnahme selbst melden."
            ),
            "status",
        )
    return set_attendance(db, group, meeting, Person(membership_id=membership.id), status)


def may_answer(db: Session, meeting: CommitteeMeeting, membership: Membership) -> bool:
    """Tells whether a member is in the committee on the day of the meeting or is on its list.

    A seat outside the committee (an auditor, ``CommitteeOffice.in_committee`` off) does not count:
    whoever holds only such a seat answers once somebody put them on the list (#1448).
    The state of the meeting is not looked at, the caller checks it. Pages show the answer buttons
    with this, ``set_own_attendance`` creates the entry of someone who is not on the list yet.

    :param db: Database session.
    :param meeting: The meeting.
    :param membership: The member.
    :return: ``True`` when they may answer for themselves.
    """
    if db.scalar(
        select(CommitteeAttendance.id).where(
            CommitteeAttendance.meeting_id == meeting.id,
            CommitteeAttendance.membership_id == membership.id,
        )
    ):
        return True
    return any(seat.membership_id == membership.id for seat, _, _ in seats_on_day(db, meeting))


def expect_seats(db: Session, group: Group, meeting: CommitteeMeeting) -> list[CommitteeAttendance]:
    """Lists the members of the committee on the day of the meeting as expected.

    Who that is says ``quorum.seats_on_day``, the same people the quorum counts: with offices only
    seats at offices of the committee, so no auditors, at a general meeting neither (#1448). People
    already on the list keep their status.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :return: The entries that were added.
    :raises MeetingLocked: when the minutes are closed.
    """
    meeting = writable_meeting(db, meeting.id)
    added: list[CommitteeAttendance] = []
    for seat, _is_chair, _order in seats_on_day(db, meeting):
        if seat.membership_id is None and seat.name is None:
            continue
        known = db.scalar(
            select(CommitteeAttendance.id).where(
                CommitteeAttendance.meeting_id == meeting.id,
                CommitteeAttendance.membership_id == seat.membership_id
                if seat.membership_id is not None
                else CommitteeAttendance.name == seat.name,
            )
        )
        if known is not None:
            continue
        added.append(
            set_attendance(
                db,
                group,
                meeting,
                Person(membership_id=seat.membership_id, name=seat.name),
                AttendanceStatus.EXPECTED,
            )
        )
    return added


# --- Sections -------------------------------------------------------------------------------


def add_section(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    *,
    rubric_id: uuid.UUID | None = None,
    name: str | None = None,
    blocks: tuple[str, ...] = (),
) -> CommitteeSection:
    """Adds a section to the end of a meeting, from a rubric or with a name of its own.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param rubric_id: Rubric of the group whose name is copied.
    :param name: Name when there is no rubric.
    :param blocks: Building blocks (``snapshot.BLOCK_APPOINTMENTS``, ``BLOCK_BIRTHDAYS``).
    :return: The section, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: without a rubric and name.
    :raises LookupError: when the rubric is not one of the group.
    """
    meeting = writable_meeting(db, meeting.id)
    if rubric_id is not None:
        section_name = rubric_in_group(db, group, rubric_id).name
    else:
        section_name = required_text(name, "name", _("Der Name"))
    last = db.scalar(
        select(CommitteeSection.position)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position.desc())
        .limit(1)
    )
    section = CommitteeSection(
        id=uuid.uuid4(),
        group_id=group.id,
        meeting_id=meeting.id,
        rubric_id=rubric_id,
        name=section_name,
        position=0 if last is None else last + 1,
        blocks=list(blocks),
    )
    db.add(section)
    db.flush()
    return section


def delete_section(db: Session, section: CommitteeSection) -> None:
    """Deletes a section that has no items at all, confidential ones included.

    The message does not say why, so a reader without ``ausschuss.vertraulich`` learns nothing
    about confidential items.

    :param db: Database session, the caller commits.
    :param section: The section, loaded with ``loading.section_in_group``.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the section still has items.
    """
    writable_meeting(db, section.meeting_id)
    if db.scalar(select(CommitteeItem.id).where(CommitteeItem.section_id == section.id).limit(1)):
        raise coded(CommitteeError(_("Die Rubrik kann nicht entfernt werden.")), "in_use")
    db.delete(section)
    db.flush()
