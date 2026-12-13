# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages of the topic store of the committee (#598).

``topic_routes`` keeps the routes and forms, this file collects what the templates show: the page
"Themen" (open topics by rubric with filters), the page of one topic with its course through the
meetings, the suggestions on the page of a planned meeting and the two lists at the end of the
minutes ("Zurückgestellt", "Gewünschte Themen"). Everything comes from the services
(``topics.list_topics``, ``topic_planning``) and so from ``visibility``: confidential topics, items,
decisions and tasks are missing without ``ausschuss.vertraulich``. Each row carries a ``payload``,
the values of the shared dialog "Thema" as JSON, so one dialog per page serves every row
(``static/js/committee-topics.js``).
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from babel.dates import format_date as babel_format_date
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _, babel_locale, format_day
from tutti.models import (
    CommitteeMeeting,
    CommitteeTopic,
    ItemOutcome,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE
from tutti.modules.ausschuss.common import label_from, membership_names
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.items import ITEM_OUTCOME_LABELS
from tutti.modules.ausschuss.responsibles import (
    Responsible,
    responsibles_split,
)
from tutti.modules.ausschuss.rubrics import rubrics_of
from tutti.modules.ausschuss.topic_planning import (
    SuggestionReason,
    TopicHistoryEntry,
    suggestions,
    topic_history,
)
from tutti.modules.ausschuss.topics import list_topics
from tutti.modules.ausschuss.visibility import topic_counts

# Filters of the page "Stand", in the order of the selection; "open" waits for a place on an agenda
STATUS_FILTERS = ("open", "deferred", "requested", "scheduled", "done", "all")
# Statuses a filter stands for
FILTER_STATUSES: dict[str, tuple[TopicStatus, ...]] = {
    "open": (TopicStatus.REQUESTED, TopicStatus.DEFERRED),
    "deferred": (TopicStatus.DEFERRED,),
    "requested": (TopicStatus.REQUESTED,),
    "scheduled": (TopicStatus.SCHEDULED,),
    "done": (TopicStatus.DONE,),
    "all": tuple(TopicStatus),
}
# Most topics the page lists; the filters narrow it down
MAX_ROWS = 300
# Most suggestions the page of a meeting lists
MAX_SUGGESTIONS = 40


def status_labels() -> dict[str, str]:
    """Names the statuses of a topic in the language of the request.

    :return: Label by status value.
    """
    return {
        TopicStatus.REQUESTED.value: _("Gewünscht"),
        TopicStatus.SCHEDULED.value: _("Auf der Tagesordnung"),
        TopicStatus.DEFERRED.value: _("Zurückgestellt"),
        TopicStatus.DONE.value: _("Erledigt"),
    }


def filter_labels() -> dict[str, str]:
    """Names the filters of the page "Stand" in the language of the request.

    :return: Label by filter key.
    """
    return {
        "open": _("Offen"),
        "deferred": _("Zurückgestellt"),
        "requested": _("Gewünscht"),
        "scheduled": _("Auf der Tagesordnung"),
        "done": _("Erledigt"),
        "all": _("Alle"),
    }


def month_text(day: date) -> str:
    """Writes the month of a day in words.

    :param day: Any day of the month.
    :return: ``Juni 2027`` or ``June 2027``.
    """
    return babel_format_date(day, format="LLLL y", locale=babel_locale())


def meeting_days(db: Session, group_id: uuid.UUID) -> set[date]:
    """Collects the days on which the group has a meeting that takes place.

    :param db: Database session.
    :param group_id: The group.
    :return: The days; a cancelled meeting does not count.
    """
    return set(
        db.scalars(
            select(CommitteeMeeting.day).where(
                CommitteeMeeting.group_id == group_id,
                CommitteeMeeting.status != MeetingStatus.CANCELLED,
            )
        )
    )


def wanted_text(day: date | None, days: set[date]) -> str | None:
    """Describes what a topic is wanted for.

    :param day: ``wanted_for`` of the topic: the day of a meeting or a day of the month.
    :param days: Days of the meetings of the group.
    :return: ``Sitzung vom 12.06.2027`` for a meeting day, else the month; ``None`` for no wish.
    """
    if day is None:
        return None
    if day in days:
        return _("Sitzung vom %(day)s") % {"day": format_day(day)}
    return month_text(day)


def parse_month(value: str) -> date | None:
    """Reads a month from a month input.

    :param value: ``YYYY-MM`` or empty.
    :return: The first day of the month, ``None`` for empty or text that is no month.
    """
    try:
        return date.fromisoformat(f"{value.strip()}-01") if value.strip() else None
    except ValueError:
        return None


@dataclass(frozen=True)
class TopicRow:
    """A topic as a list shows it.

    :param topic: The topic.
    :param rubric_name: Name of its rubric, ``None`` without one.
    :param requested_by: Who submitted it, ``None`` for nobody.
    :param wanted: What it is wanted for, ``None`` without a wish.
    :param payload: Values of the dialog "Thema ändern".
    :param responsibles: The members responsible, those of the rubric and the topic's own (#842).
    :param own_ids: Members the topic itself names; the other responsibles come from the rubric.
    """

    topic: CommitteeTopic
    rubric_name: str | None
    requested_by: str | None
    wanted: str | None
    payload: dict[str, Any]
    responsibles: list[Responsible] = field(default_factory=list)
    own_ids: frozenset[uuid.UUID] = frozenset()


@dataclass
class TopicsPage:
    """The page "Themen".

    :param groups: Rubric name (``None`` for topics without one) and its rows, in the order of
        the rubrics; rubrics without a topic are left out.
    :param found: Number of topics found, also those not listed.
    :param status: The active filter.
    :param rubric: The rubric filter as sent (an id), empty for all.
    :param month: The month filter as sent (``YYYY-MM``), empty for all.
    :param problem: Hint for a filter value that could not be read, empty otherwise.
    :param rubrics: Rubrics to choose from: id and name.
    :param meetings: Planned meetings: id, day and title, for the wish and for taking topics in.
    :param takeable: Meetings that take topics in (planned or running): id, day and title.
    :param can_write: Whether the reader may submit, change and take in topics.
    :param can_confidential: Whether the reader may flag topics confidential.
    :param counts: Number of topics per filter key.
    """

    groups: list[tuple[str | None, list[TopicRow]]] = field(default_factory=list)
    found: int = 0
    status: str = "open"
    rubric: str = ""
    month: str = ""
    problem: str = ""
    rubrics: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    meetings: list[tuple[uuid.UUID, date, str]] = field(default_factory=list)
    takeable: list[tuple[uuid.UUID, date, str]] = field(default_factory=list)
    can_write: bool = False
    can_confidential: bool = False
    counts: dict[str, int] = field(default_factory=dict)


def topic_payload(
    topic: CommitteeTopic,
    action: str,
    planned: dict[date, uuid.UUID],
) -> dict[str, Any]:
    """Collects the values of the dialog "Thema ändern" for a topic.

    :param topic: The topic.
    :param action: Path the dialog posts to.
    :param planned: Id of each planned meeting by its day, to preselect the meeting.
    :return: The values by field name.
    """
    wanted = topic.wanted_for
    meeting_id = planned.get(wanted) if wanted is not None else None
    return {
        "action": action,
        "title": topic.title,
        "description": topic.description or "",
        "rubric": str(topic.rubric_id) if topic.rubric_id else "",
        "wanted_meeting": str(meeting_id) if meeting_id else "",
        "wanted_month": wanted.strftime("%Y-%m") if wanted and not meeting_id else "",
        "confidential": topic.confidential,
        "is_motion": topic.is_motion,
        "motion_by": topic.motion_by or "",
        "received_on": topic.received_on.isoformat() if topic.received_on else "",
    }


def _planned_meetings(db: Session, group_id: uuid.UUID) -> list[CommitteeMeeting]:
    """Lists the meetings that take topics in or can be wished for: planned and running.

    :param db: Database session.
    :param group_id: The group.
    :return: The meetings, soonest first.
    """
    return list(
        db.scalars(
            select(CommitteeMeeting)
            .where(
                CommitteeMeeting.group_id == group_id,
                CommitteeMeeting.status.in_((MeetingStatus.PLANNED, MeetingStatus.RUNNING)),
            )
            .order_by(CommitteeMeeting.day, CommitteeMeeting.id)
        )
    )


def _rubric_names(db: Session, ctx: GroupContext) -> dict[uuid.UUID, str]:
    """Names the rubrics of the group, archived ones included (old topics still point at them).

    :param db: Database session.
    :param ctx: Group context.
    :return: Name by rubric id, in the order of the rubrics.
    """
    return {rubric.id: rubric.name for rubric in rubrics_of(db, ctx.group)}


def topic_dialog(db: Session, ctx: GroupContext) -> TopicsPage:
    """Collects only what the dialog "Thema einreichen" needs, for pages other than "Themen".

    :param db: Database session.
    :param ctx: Group context of the reader.
    :return: A page with the rubrics, the planned meetings and the rights, without any topics.
    """
    meetings = _planned_meetings(db, ctx.group.id)
    return TopicsPage(
        rubrics=list(_rubric_names(db, ctx).items()),
        meetings=[
            (m.id, m.day, m.title or "") for m in meetings if m.status == MeetingStatus.PLANNED
        ],
        can_write=ctx.can(WRITE),
        can_confidential=ctx.can(CONFIDENTIAL),
    )


def topics_page(db: Session, ctx: GroupContext, status: str, rubric: str, month: str) -> TopicsPage:
    """Collects the data of the page "Themen" for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param status: Filter ``open``, ``deferred``, ``requested``, ``scheduled``, ``done`` or
        ``all``; anything else counts as ``open``.
    :param rubric: Id of a rubric, empty for all; text that is no rubric of the group is ignored.
    :param month: ``YYYY-MM`` the topics are wished for, empty for all.
    :return: The data; confidential topics are left out for a reader without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    status = status if status in FILTER_STATUSES else "open"
    names = _rubric_names(db, ctx)
    page = TopicsPage(
        status=status,
        rubrics=list(names.items()),
        can_write=ctx.can(WRITE),
        can_confidential=can_confidential,
    )
    rubric_id: uuid.UUID | None = None
    if rubric:
        try:
            candidate = uuid.UUID(rubric)
        except ValueError:
            candidate = None
        if candidate in names:
            rubric_id, page.rubric = candidate, str(candidate)
        else:
            page.problem = _("Diese Rubrik gibt es nicht, der Filter ist aus.")
    month_day = parse_month(month)
    if month and month_day is None:
        page.problem = _("Der Monat ist keine gültige Angabe, der Filter ist aus.")
    elif month_day is not None:
        page.month = month_day.strftime("%Y-%m")
    by_status = topic_counts(db, ctx.group, can_confidential)
    page.counts = {
        key: sum(by_status.get(each, 0) for each in statuses)
        for key, statuses in FILTER_STATUSES.items()
    }
    found = list_topics(
        db,
        ctx.group,
        can_confidential,
        statuses=FILTER_STATUSES[status],
        rubric_id=rubric_id,
        wanted_month=month_day,
    )
    page.found = len(found)
    meetings = _planned_meetings(db, ctx.group.id)
    page.takeable = [(m.id, m.day, m.title or "") for m in meetings]
    planned = {m.day: m.id for m in meetings if m.status == MeetingStatus.PLANNED}
    page.meetings = [
        (m.id, m.day, m.title or "") for m in meetings if m.status == MeetingStatus.PLANNED
    ]
    days = meeting_days(db, ctx.group.id)
    grouped: dict[uuid.UUID | None, list[TopicRow]] = {}
    listed = found[:MAX_ROWS]
    people = membership_names(db, (topic.requested_by_membership_id for topic in listed))
    own, effective = responsibles_split(db, listed)
    for topic in listed:
        grouped.setdefault(topic.rubric_id, []).append(
            _row(ctx, topic, names, people, planned, days, effective, own)
        )
    for rubric_key in [*names, None]:
        rows = grouped.pop(rubric_key, [])
        if rows:
            page.groups.append((names.get(rubric_key) if rubric_key else None, rows))
    return page


def _row(
    ctx: GroupContext,
    topic: CommitteeTopic,
    names: dict[uuid.UUID, str],
    people: dict[uuid.UUID, str],
    planned: dict[date, uuid.UUID],
    days: set[date],
    effective: dict[uuid.UUID, list[Responsible]],
    own: dict[uuid.UUID, list[Responsible]],
) -> TopicRow:
    """Builds the row of one topic.

    :param ctx: Group context.
    :param topic: The topic.
    :param names: Rubric names by id.
    :param people: Display names of the submitters by membership id (``membership_names``).
    :param planned: Planned meetings by day.
    :param days: Days of the meetings of the group.
    :param effective: Responsibles by topic id (``responsibles_split``).
    :param own: The topics' own responsibles by topic id (``responsibles_split``).
    :return: The row.
    """
    return TopicRow(
        topic=topic,
        rubric_name=names.get(topic.rubric_id) if topic.rubric_id else None,
        requested_by=label_from(people, topic.requested_by_membership_id, topic.requested_by_name),
        wanted=wanted_text(topic.wanted_for, days),
        payload=topic_payload(topic, f"/g/{ctx.group.slug}/committee/topics/{topic.id}", planned),
        responsibles=effective.get(topic.id, []),
        own_ids=frozenset(each.membership_id for each in own.get(topic.id, [])),
    )


def new_topic_choices(db: Session, ctx: GroupContext) -> TopicsPage:
    """Gives the choices of the dialog "Thema einreichen" without listing any topic.

    :param db: Database session.
    :param ctx: Group context.
    :return: A page with rubrics, planned meetings and the rights, no rows.
    """
    page = TopicsPage(
        rubrics=list(_rubric_names(db, ctx).items()),
        can_write=ctx.can(WRITE),
        can_confidential=ctx.can(CONFIDENTIAL),
    )
    page.meetings = [
        (m.id, m.day, m.title or "")
        for m in _planned_meetings(db, ctx.group.id)
        if m.status == MeetingStatus.PLANNED
    ]
    return page


@dataclass(frozen=True)
class HistoryRow:
    """One meeting in the course of a topic.

    :param entry: Item, decisions and tasks of that meeting.
    :param numbers: Number of each decision by id, ``None`` while the minutes are open.
    :param outcome: Label of what became of the item.
    """

    entry: TopicHistoryEntry
    numbers: dict[uuid.UUID, str | None]
    outcome: str


@dataclass
class TopicDetail:
    """The page of one topic.

    :param row: The topic as a row (title, rubric, person, wish, dialog values).
    :param history: Meetings that dealt with it, newest first.
    :param status: Label of its status.
    :param page: Choices of the dialog (rubrics, planned meetings, rights).
    :param takeable: Meetings that can take the topic in: id, day and title.
    """

    row: TopicRow
    history: list[HistoryRow]
    status: str
    page: TopicsPage
    takeable: list[tuple[uuid.UUID, date, str]] = field(default_factory=list)


def topic_detail(db: Session, ctx: GroupContext, topic: CommitteeTopic) -> TopicDetail:
    """Collects the data of the page of one topic.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param topic: The topic, loaded with ``loading.topic_in_group``.
    :return: The data; confidential items with their decisions and tasks are left out for a
        reader without the right.
    """
    names = _rubric_names(db, ctx)
    choices = new_topic_choices(db, ctx)
    planned = {day: meeting_id for meeting_id, day, _title in choices.meetings}
    people = membership_names(db, [topic.requested_by_membership_id])
    own, effective = responsibles_split(db, [topic])
    row = _row(
        ctx,
        topic,
        names,
        people,
        planned,
        meeting_days(db, ctx.group.id),
        effective,
        own,
    )
    labels = {outcome.value: str(ITEM_OUTCOME_LABELS[outcome]) for outcome in ItemOutcome}
    history = [
        HistoryRow(
            entry,
            {decision.id: decision_number(decision) for decision in entry.decisions},
            labels.get(str(getattr(entry.item.outcome, "value", entry.item.outcome)), ""),
        )
        for entry in topic_history(db, topic, ctx.can(CONFIDENTIAL))
    ]
    return TopicDetail(
        row=row,
        history=history,
        status=status_labels()[topic.status.value],
        page=choices,
        takeable=[(m.id, m.day, m.title or "") for m in _planned_meetings(db, ctx.group.id)],
    )


@dataclass(frozen=True)
class SuggestionRow:
    """A topic suggested for a meeting.

    :param row: The topic as a row.
    :param reason: Why it is suggested.
    :param label: Text of the reason, e.g. ``Gewünscht für diesen Zeitraum``.
    """

    row: TopicRow
    reason: SuggestionReason
    label: str


def suggestion_rows(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting
) -> tuple[list[SuggestionRow], int]:
    """Lists the topics worth putting on the agenda of a planned meeting.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :return: The first ``MAX_SUGGESTIONS`` suggestions in the order of ``suggestions`` and how
        many there are in all; confidential topics are left out without the right.
    """
    found = suggestions(db, ctx.group, meeting, ctx.can(CONFIDENTIAL))
    names = _rubric_names(db, ctx)
    days = meeting_days(db, ctx.group.id)
    labels = {
        SuggestionReason.WANTED: _("Gewünscht für diesen Zeitraum"),
        SuggestionReason.DEFERRED: _("Zurückgestellt"),
        SuggestionReason.OPEN: _("Offen"),
    }
    listed = found[:MAX_SUGGESTIONS]
    people = membership_names(db, (entry.topic.requested_by_membership_id for entry in listed))
    rows = [
        SuggestionRow(
            _row(ctx, entry.topic, names, people, {}, days, {}, {}),
            entry.reason,
            labels[entry.reason],
        )
        for entry in listed
    ]
    return rows, len(found)


@dataclass(frozen=True)
class StoreTopic:
    """A topic as the end of the minutes lists it.

    :param title: Title of the topic.
    :param description: Markdown text, ``None`` without.
    :param rubric: Name of its rubric, ``None`` without one.
    :param requested_by: Who submitted it, ``None`` for nobody.
    :param wanted: What it is wanted for, ``None`` without a wish.
    :param confidential: Whether it is flagged confidential (only seen with the right).
    :param id: The topic, ``None`` when it was deleted since the minutes were closed.
    """

    title: str
    description: str | None
    rubric: str | None
    requested_by: str | None
    wanted: str | None
    confidential: bool
    id: uuid.UUID | None


def store_topic_rows(
    db: Session, group_id: uuid.UUID, entries: list[dict[str, Any]]
) -> list[StoreTopic]:
    """Turns the entries of ``deferred_topics`` or ``wanted_topics`` into rows for the template.

    :param db: Database session.
    :param group_id: The group.
    :param entries: Entries from ``minutes.minutes`` (live or from the snapshot).
    :return: The rows in the order of the entries.
    """
    days = meeting_days(db, group_id)
    candidates: set[uuid.UUID] = set()
    for entry in entries:
        try:
            candidates.add(uuid.UUID(str(entry.get("id"))))
        except ValueError:
            continue
    existing = (
        set(
            db.scalars(
                select(CommitteeTopic.id).where(
                    CommitteeTopic.group_id == group_id, CommitteeTopic.id.in_(candidates)
                )
            )
        )
        if candidates
        else set()
    )
    rows: list[StoreTopic] = []
    for entry in entries:
        wanted = entry.get("wanted_for")
        try:
            wanted_day = date.fromisoformat(wanted) if wanted else None
        except ValueError:
            wanted_day = None
        try:
            topic_id = uuid.UUID(str(entry.get("id")))
        except ValueError:
            topic_id = None
        if topic_id not in existing:
            topic_id = None
        rows.append(
            StoreTopic(
                title=entry.get("title") or "",
                description=entry.get("description"),
                rubric=entry.get("rubric"),
                requested_by=entry.get("requested_by"),
                wanted=wanted_text(wanted_day, days),
                confidential=bool(entry.get("confidential")),
                id=topic_id,
            )
        )
    return rows
