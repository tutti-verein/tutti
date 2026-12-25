# SPDX-License-Identifier: AGPL-3.0-or-later
"""Answers and inputs of the API for the kind and the rules of a general meeting (#755).

Shared by the routes of the templates (``setup_api``), the meetings (``meetings_api``) and the
routes of the general meeting itself (``assembly_api``); no routes of its own. ``rules`` are the
kind and the periods of a template and the copy a meeting made from it, ``assembly`` of a meeting
adds the publication day, the head counts and the timeline with its warnings.
"""

import uuid
from datetime import date

from pydantic import Field

from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.models import CommitteeMeeting, MeetingKind
from tutti.modules.ausschuss.assembly import AssemblyWarning, MotionRow, Timeline
from tutti.modules.ausschuss.assembly_rules import MAX_DAYS, AssemblyRules, assembly_rules_of


class AssemblyRulesOut(ResponseModel):
    """The kind of a meeting and the rules of a general meeting."""

    kind: MeetingKind = Field(description="`committee` or `general_assembly`")
    notice_days: int | None = Field(
        description="Days before the meeting the invitation has to be published; `null`: no rule"
    )
    notice_form: str | None = Field(description='How it is published, free text, e.g. "Amtsblatt"')
    motion_days: int | None = Field(
        description="Days before the meeting motions of members have to be in; `null`: no rule"
    )
    extraordinary: bool = Field(description="An extraordinary general meeting")


class AssemblyRulesInput(RequestModel):
    """Kind and rules of a general meeting; what is left out stays as it is.

    `notice_days`, `notice_form` and `motion_days` may be emptied with `null`.
    """

    kind: Omittable[MeetingKind] = Field(None, description="Default `committee`")
    notice_days: int | None = Field(None, ge=0, le=MAX_DAYS)
    notice_form: str | None = Field(None, max_length=200)
    motion_days: int | None = Field(None, ge=0, le=MAX_DAYS)
    extraordinary: Omittable[bool] = Field(None, description="Default `false`")


# Where a request that carries the rules in ``assembly`` has the fields the services refuse
ASSEMBLY_NAMES = {name: f"assembly.{name}" for name in AssemblyRulesInput.model_fields}


class AssemblyWarningOut(ResponseModel):
    """A hint about the preparation of a general meeting; it blocks nothing."""

    code: str = Field(
        description="`notice_late` (invitation published too late), `notice_overdue` (no "
        "invitation and the period has run out), `late_motion` (a motion after the period) or "
        "`bylaw_not_announced` (a change of the statute the invitation did not name)"
    )
    message: str = Field(description="Text for the hint, in the language of the request")
    topic_id: uuid.UUID | None = Field(description="Motion the hint is about")
    decision_id: uuid.UUID | None = Field(description="Decision the hint is about")


class AssemblyMotionOut(ResponseModel):
    """A motion of a member for the meeting."""

    topic_id: uuid.UUID
    title: str
    motion_by: str | None = Field(description="Who put the motion, as text")
    received_on: date | None = Field(description="Day it came in")
    late: bool = Field(description="Came in after the period for motions: a late one")


class AssemblyTimelineOut(ResponseModel):
    """The periods of a general meeting."""

    meeting_day: date
    notice_deadline: date | None = Field(
        description="Latest day to publish the invitation: the day of the meeting minus "
        "`notice_days`; `null` without a period"
    )
    motion_deadline: date | None = Field(
        description="Last day for motions: the day of the meeting minus `motion_days`"
    )
    published_on: date | None = Field(description="Day the invitation was published")
    motions: list[AssemblyMotionOut] = Field(
        description="Motions for the meeting: topics flagged as motions that are on its agenda or "
        "wanted for its day; confidential ones only with `ausschuss.vertraulich`"
    )
    warnings: list[AssemblyWarningOut]


class MeetingAssemblyOut(ResponseModel):
    """What a general meeting adds to a meeting."""

    rules: AssemblyRulesOut
    published_on: date | None = Field(description="Day the invitation was published")
    voters_present: int | None = Field(description="People entitled to vote who were there")
    guests: int | None = Field(description="Guests, optional")
    timeline: AssemblyTimelineOut


def assembly_rules_out(rules: AssemblyRules) -> AssemblyRulesOut:
    """Converts rules.

    :param rules: The rules.
    :return: The answer.
    """
    return AssemblyRulesOut(
        kind=rules.kind,
        notice_days=rules.notice_days,
        notice_form=rules.notice_form,
        motion_days=rules.motion_days,
        extraordinary=rules.extraordinary,
    )


def merged_assembly(base: AssemblyRules, entered: AssemblyRulesInput | None) -> AssemblyRules:
    """Puts the fields sent over the rules a template or meeting has.

    :param base: Rules to start from.
    :param entered: What the request sent, ``None`` when it sent none.
    :return: The rules to write. A field that was sent as ``null`` is emptied (periods, form of
        publication).
    """
    if entered is None:
        return base
    values = dict(vars(base))
    for name in entered.model_fields_set:
        value = getattr(entered, name)
        values[name] = value
    return AssemblyRules(**values)


def _warning_out(warning: AssemblyWarning) -> AssemblyWarningOut:
    """Converts a warning.

    :param warning: The warning.
    :return: The answer.
    """
    return AssemblyWarningOut(
        code=warning.code,
        message=warning.message,
        topic_id=warning.topic_id,
        decision_id=warning.decision_id,
    )


def _motion_out(row: MotionRow) -> AssemblyMotionOut:
    """Converts a motion.

    :param row: The motion with its mark.
    :return: The answer.
    """
    return AssemblyMotionOut(
        topic_id=row.topic.id,
        title=row.topic.title,
        motion_by=row.topic.motion_by,
        received_on=row.topic.received_on,
        late=row.late,
    )


def timeline_out(timeline: Timeline) -> AssemblyTimelineOut:
    """Converts a timeline.

    :param timeline: The timeline.
    :return: The answer.
    """
    return AssemblyTimelineOut(
        meeting_day=timeline.meeting_day,
        notice_deadline=timeline.notice_deadline,
        motion_deadline=timeline.motion_deadline,
        published_on=timeline.published_on,
        motions=[_motion_out(row) for row in timeline.motions],
        warnings=[_warning_out(each) for each in timeline.warnings],
    )


def meeting_assembly_out(meeting: CommitteeMeeting, timeline: Timeline) -> MeetingAssemblyOut:
    """Converts what a general meeting adds to a meeting.

    :param meeting: The meeting.
    :param timeline: Its timeline (``assembly.timeline``).
    :return: The answer.
    """
    return MeetingAssemblyOut(
        rules=assembly_rules_out(assembly_rules_of(meeting)),
        published_on=meeting.published_on,
        voters_present=meeting.voters_present,
        guests=meeting.guests,
        timeline=timeline_out(timeline),
    )
