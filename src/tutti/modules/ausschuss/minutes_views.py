# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the page "Protokoll führen" of a meeting (#595).

``minutes_routes`` keeps the routes and forms, this file collects what the template shows. A
meeting in ``running`` or ``review`` is read from the live data (``meeting_views.meeting_page``,
confidential items left out for a reader without the right); a closed one (``signing``,
``final``) is read from its snapshot through ``minutes.minutes``, so the page shows what was
closed and not what the names and rubrics are today.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import AttendanceStatus, CommitteeMeeting, ItemOutcome, MeetingStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, RELEASE, WRITE
from tutti.modules.ausschuss.appointment_views import BlockView, block_view
from tutti.modules.ausschuss.common import LOCKED_STATUSES, person_label
from tutti.modules.ausschuss.history_text import ITEM_OUTCOME_LABELS
from tutti.modules.ausschuss.meeting_views import MeetingPage, meeting_page
from tutti.modules.ausschuss.minutes import MinutesCheck, checks, minutes
from tutti.modules.ausschuss.seat_routes import member_options
from tutti.modules.ausschuss.signing_views import SigningHint, signing_hint
from tutti.modules.ausschuss.snapshot import store_topics
from tutti.modules.ausschuss.templates import default_template, templates_of
from tutti.modules.ausschuss.topic_views import StoreTopic, store_topic_rows
from tutti.modules.ausschuss.visibility import visible_snapshot

# Statuses in which the minutes are written: the meeting runs or the draft is reviewed
WRITING_STATUSES = (MeetingStatus.RUNNING, MeetingStatus.REVIEW)
# Buttons of a person on the attendance list, in the order shown (label in the template)
ATTENDANCE_CHOICES = (
    AttendanceStatus.PRESENT,
    AttendanceStatus.ONLINE,
    AttendanceStatus.EXCUSED,
    AttendanceStatus.ABSENT,
)
# What can become of an item, in the order of the buttons
OUTCOME_CHOICES = (ItemOutcome.OPEN, ItemOutcome.DONE, ItemOutcome.DEFERRED)


@dataclass
class MinutesView:
    """Everything the page of the minutes shows besides the meeting itself.

    :param writing: Whether the reader may write now: the right to write and a meeting in
        ``running`` or ``review``.
    :param closed: Whether the minutes are closed and the page reads from the snapshot.
    :param page: Live data of the agenda and the attendance; ``None`` for closed minutes.
    :param document: The snapshot as ``minutes.minutes`` returns it; ``None`` while open.
    :param checks: Hints before closing, only for a reader who writes.
    :param chair: Display name of the chair.
    :param minutes_by: Display name of who keeps the minutes.
    :param members: Members of the group to choose from: id and name.
    :param unlisted: Members not yet on the attendance list.
    :param templates: Templates of the group for the next meeting, the default first.
    :param default_template_id: Id of the default template, ``None`` without.
    :param can_release: Whether the reader may close and reopen the minutes.
    :param outcome_labels: German label of every outcome by its value.
    :param numbers: Number of every item the reader sees, by id.
    :param next_of: Id of the item after each item, ``None`` after the last.
    :param blocks: What the building blocks show in closed minutes, read from the snapshot.
    :param signing: What the page says about signing (#756): who signs, the progress and whether
        somebody cannot be signed for; ``None`` for minutes that are not near closing or taken over.
    :param deferred: Topics at the end of the minutes, section "Zurückgestellt" (#598).
    :param wanted: Topics at the end of the minutes, section "Gewünschte Themen" (#598).
    """

    writing: bool
    closed: bool
    page: MeetingPage | None = None
    document: dict[str, Any] | None = None
    checks: list[MinutesCheck] = field(default_factory=list)
    chair: str = ""
    minutes_by: str = ""
    members: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    unlisted: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    templates: list = field(default_factory=list)
    default_template_id: uuid.UUID | None = None
    can_release: bool = False
    outcome_labels: dict[str, str] = field(default_factory=dict)
    numbers: dict[uuid.UUID, int] = field(default_factory=dict)
    next_of: dict[uuid.UUID, uuid.UUID | None] = field(default_factory=dict)
    blocks: BlockView = field(default_factory=BlockView)
    signing: SigningHint | None = None
    deferred: list[StoreTopic] = field(default_factory=list)
    wanted: list[StoreTopic] = field(default_factory=list)


def minutes_view(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> MinutesView:
    """Collects the data of the page of the minutes for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :return: The data; confidential items are left out for a reader without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    closed = meeting.status in LOCKED_STATUSES
    writing = ctx.can(WRITE) and meeting.status in WRITING_STATUSES
    view = MinutesView(
        writing=writing,
        closed=closed,
        chair=person_label(db, meeting.chair_membership_id, meeting.chair_name) or "",
        minutes_by=person_label(db, meeting.minutes_by_membership_id, meeting.minutes_by_name)
        or "",
        can_release=ctx.can(RELEASE),
        outcome_labels={
            outcome.value: str(ITEM_OUTCOME_LABELS[outcome]) for outcome in ItemOutcome
        },
    )
    if not meeting.imported and meeting.status in (
        MeetingStatus.REVIEW,
        MeetingStatus.SIGNING,
        MeetingStatus.FINAL,
    ):
        view.signing = signing_hint(db, ctx, meeting)
    # The end of the minutes: from the snapshot once closed, else from the store as it is now
    ending = (
        minutes(db, meeting, can_confidential)
        if closed
        else visible_snapshot(store_topics(db, meeting), can_confidential)
    )
    view.deferred = store_topic_rows(db, ctx.group.id, ending["deferred_topics"])
    view.wanted = store_topic_rows(db, ctx.group.id, ending["wanted_topics"])
    if closed:
        view.document = ending
        used = {block for section in view.document["sections"] for block in section["blocks"]}
        view.blocks = block_view(db, ctx, meeting, used, view.document)
        return view
    view.page = meeting_page(db, ctx, meeting)
    flat = [agenda.item.id for entry in view.page.sections for agenda in entry.items]
    view.numbers = {
        agenda.item.id: agenda.number for entry in view.page.sections for agenda in entry.items
    }
    # Each item points at the one after it; the last one has none
    view.next_of = {
        current: (flat[index + 1] if index + 1 < len(flat) else None)
        for index, current in enumerate(flat)
    }
    if not writing:
        return view
    view.checks = checks(db, meeting, can_confidential)
    view.members = member_options(db, ctx.group)
    listed = {row.entry.membership_id for row in view.page.attendance}
    view.unlisted = [member for member in view.members if member[0] not in listed]
    view.templates = templates_of(db, ctx.group)
    default = default_template(db, ctx.group)
    view.default_template_id = default.id if default else None
    return view
