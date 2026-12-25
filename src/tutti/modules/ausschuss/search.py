# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search in everything the committee ever discussed (#600): items, decisions, tasks and topics,
and the text of the regulations in force (#752).

``search`` finds a word in the title, the preparation and the result of agenda items (the text of
the minutes), in decisions and their conditions, in tasks and their notes and in topics. It
combines the German full-text search of PostgreSQL (``websearch_to_tsquery('german', …)``: word
stems, "or", "-ohne", "exakte Phrase") with trigrams (``pg_trgm``, word similarity), so a typo
still finds the word, like the suggestions of the other modules. Both run on GIN indexes on the
very expressions of ``models/committee.py`` (``search_indexes``, migration 0100).

Which texts are searched, and why the snapshot is not:
  * Agenda items, decisions and tasks stay in their tables when a meeting is closed; the
    snapshot (``snapshot.py``) is a frozen copy of the same texts for the checksum of the
    signatures and equals them until the minutes are reopened. Searching the tables therefore
    finds old minutes as well and never an outdated copy.
  * Meetings that were called off are left out (they did not take place, like in
    ``visibility.topic_items``). Files that were uploaded are not searched.

Regulations (#752): the paragraphs of the versions in force are searched (drafts, adopted and
superseded versions are not) and only for a reader who may read the regulations
(``can_read_bylaws``). A hit leads to the paragraph, ``/committee/satzung/{id}#p8_5``. The year
filter means the year the version came in force; a rubric filter leaves them out, they have none.

Confidentiality (the point of this file): every query starts from ``visibility.item_query``,
``task_query``, ``decision_query`` and ``topic_query``, so a confidential item with its decisions
and tasks and a confidential topic are not part of the result for a reader without the right,
and with them not of the total, the order, the page, the excerpts or the match of a typo: the
filter sits in the ``WHERE`` before anything is ranked or counted. Nothing reveals that such a
hit exists.

Excerpts: ``ts_headline`` marks the found words with two private-use characters, never with
HTML; the service cuts the text at them and returns parts with a flag ``marked``, which the
template renders (``<mark>`` around the marked parts, everything escaped by the template).
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum

from sqlalchemy import (
    ColumnElement,
    Date,
    DateTime,
    Select,
    String,
    Uuid,
    cast,
    false,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session

from tutti.clock import to_local, today
from tutti.i18n import _l
from tutti.markdown_text import plain_text
from tutti.models import (
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeRubric,
    CommitteeSection,
    CommitteeTask,
    CommitteeTopic,
    Group,
    MeetingStatus,
)
from tutti.models.committee import (
    BYLAW_PARAGRAPH_SEARCH_COLUMNS,
    DECISION_SEARCH_COLUMNS,
    ITEM_SEARCH_COLUMNS,
    TASK_SEARCH_COLUMNS,
    TOPIC_SEARCH_COLUMNS,
    search_trigrams_sql,
    search_vector_sql,
)
from tutti.modules.ausschuss.bylaw_read import paragraph_anchor, section_anchor
from tutti.modules.ausschuss.bylaws import applying_version_id
from tutti.modules.ausschuss.visibility import (
    decision_query,
    item_query,
    task_query,
    topic_query,
)

# Longest search text taken, longer input is cut
MAX_QUERY = 200
# Hits on one page: the default and the largest a caller may ask for
DEFAULT_LIMIT = 20
MAX_LIMIT = 200
# A text shorter than this has no trigrams worth comparing, only the full-text search runs
MIN_TRIGRAM_QUERY = 3
# Private-use characters that mark a found word in the output of ``ts_headline``
_START = ""
_STOP = ""
_MARKED = re.compile(f"({_START}.*?{_STOP})", re.DOTALL)
_BLANKS = re.compile(r"\s+")
# Operators of the web search syntax: "phrase", -without and the word "or"; the typo search would
# match what such a text excludes, so a text with an operator runs on the full-text index only
_OPERATORS = re.compile(r'"|(^|\s)-\S|(^|\s)or(\s|$)', re.IGNORECASE)
# Options of ts_headline for a title: the whole text, only the found words marked
_TITLE_OPTIONS = f'StartSel="{_START}", StopSel="{_STOP}", HighlightAll=TRUE'
# Options of ts_headline: a few short fragments around the words found
_HEADLINE_OPTIONS = (
    f'StartSel="{_START}", StopSel="{_STOP}", MaxFragments=2, MinWords=6, MaxWords=24, '
    'FragmentDelimiter=" … "'
)


class HitKind(StrEnum):
    """What a hit is."""

    ITEM = "item"
    DECISION = "decision"
    TASK = "task"
    TOPIC = "topic"
    BYLAW = "bylaw"


HIT_KIND_LABELS = {
    HitKind.ITEM: _l("Punkt"),
    HitKind.DECISION: _l("Beschluss"),
    HitKind.TASK: _l("Aufgabe"),
    HitKind.TOPIC: _l("Thema"),
    HitKind.BYLAW: _l("Satzung"),
}


@dataclass(frozen=True)
class ExcerptPart:
    """A piece of the excerpt of a hit.

    :param text: Plain text, never HTML; the template escapes it.
    :param marked: Whether it is a word the search found.
    """

    text: str
    marked: bool


@dataclass(frozen=True)
class SearchHit:
    """One hit of the search.

    :param kind: Whether it is an item, a decision, a task or a topic.
    :param id: Id of that object.
    :param title: Title of the item, task or topic; the beginning of the text of a decision.
    :param title_parts: The title as parts, the found words marked; the title in one piece when
        nothing in it was found.
    :param excerpt: Where the words were found, as parts; empty without a text.
    :param year: Year of the meeting (of the creation of a topic).
    :param meeting_id: The meeting; ``None`` for a topic.
    :param meeting_title: Title of the meeting; ``None`` for a topic.
    :param meeting_day: Day of the meeting; ``None`` for a topic.
    :param meeting_status: Status of the meeting; ``None`` for a topic.
    :param item_id: The agenda item the hit is or hangs at, if any.
    :param bylaw_id: The regulation of a hit in a regulation; ``None`` otherwise.
    :param bylaw_title: Its title, e.g. "Satzung"; ``None`` otherwise.
    :param rubric_name: Name of the section (the rubric as the meeting had it) or of the rubric
        of a topic.
    :param path: Page of the hit below ``/g/{slug}``, with the anchor of the agenda item: the
        meeting page while it is planned, else the minutes; a topic has its own page.
    """

    kind: HitKind
    id: uuid.UUID
    title: str
    title_parts: tuple[ExcerptPart, ...]
    excerpt: tuple[ExcerptPart, ...]
    year: int
    meeting_id: uuid.UUID | None
    meeting_title: str | None
    meeting_day: date | None
    meeting_status: MeetingStatus | None
    item_id: uuid.UUID | None
    bylaw_id: uuid.UUID | None
    bylaw_title: str | None
    rubric_name: str | None
    path: str


@dataclass(frozen=True)
class SearchPage:
    """One page of hits.

    :param query: The text searched, cleaned.
    :param hits: The hits of the page, the best first.
    :param total: Number of all hits the reader may see, over all pages.
    :param limit: Hits per page asked for.
    :param offset: Hits skipped.
    """

    query: str
    hits: tuple[SearchHit, ...]
    total: int
    limit: int
    offset: int


def clean_query(text: str | None) -> str:
    """Cleans what was typed: blanks collapsed, cut to ``MAX_QUERY``.

    :param text: Entered text, may be empty.
    :return: The text to search for, empty when there is none.
    """
    return _BLANKS.sub(" ", (text or "").strip())[:MAX_QUERY].strip()


def year_bounds(year: int) -> tuple[date, date]:
    """Gives the days a year spans.

    :param year: The year.
    :return: First day of the year and first day of the next, which is not part of it.
    """
    return date(year, 1, 1), date(year + 1, 1, 1)


def _local_start(day: date) -> datetime:
    """Gives the first moment of a local day.

    :param day: The local day.
    :return: Timezone-aware timestamp of midnight.
    """
    return datetime.combine(day, time.min).astimezone()


def _meeting_path(meeting_id: uuid.UUID, status: MeetingStatus, item_id: uuid.UUID | None) -> str:
    """Builds the path of the page a hit at a meeting leads to.

    :param meeting_id: The meeting.
    :param status: Status of the meeting.
    :param item_id: Item to jump to, or none.
    :return: Path below ``/g/{slug}``.
    """
    page = f"/committee/meetings/{meeting_id}"
    if status != MeetingStatus.PLANNED:
        page += "/minutes"
    return f"{page}#item-{item_id}" if item_id is not None else page


class _Matcher:
    """The conditions and the rank of one search text, shared by the four kinds of hits.

    :param query: The cleaned text.
    """

    def __init__(self, query: str) -> None:
        self.config = literal_column("'german'::regconfig")
        self.tsquery = func.websearch_to_tsquery(self.config, query)
        self.needle = func.f_unaccent(func.lower(query))
        self.with_trigrams = len(query) >= MIN_TRIGRAM_QUERY and not _OPERATORS.search(query)

    def condition(
        self, columns: tuple[tuple[str, bool], ...], table: str
    ) -> tuple[ColumnElement[bool], ColumnElement[float]]:
        """Builds the match condition and the rank for the searched columns of a table.

        :param columns: See ``models.committee.search_text_sql``.
        :param table: Name of the table the columns belong to.
        :return: The condition on the GIN indexes and a rank (full-text rank plus similarity).
        """
        vector = literal_column(search_vector_sql(columns, table))
        trigrams = literal_column(search_trigrams_sql(columns, table))
        found: ColumnElement[bool] = vector.op("@@", is_comparison=True)(self.tsquery)
        rank = func.ts_rank_cd(vector, self.tsquery)
        if self.with_trigrams:
            # The word similarity of the needle to the best part of the text finds typos
            found = or_(found, trigrams.op("%>", is_comparison=True)(self.needle))
            rank = rank + func.word_similarity(self.needle, trigrams)
        return found, rank


def _columns(
    kind: HitKind,
    identifier: ColumnElement[uuid.UUID],
    title: ColumnElement[str],
    body: ColumnElement[str],
    rank: ColumnElement[float],
    *,
    meeting_id: ColumnElement[uuid.UUID] | None = None,
    meeting_title: ColumnElement[str] | None = None,
    day: ColumnElement[date] | None = None,
    status: ColumnElement[str] | None = None,
    item_id: ColumnElement[uuid.UUID] | None = None,
    created_at: ColumnElement[datetime] | None = None,
    rubric_name: ColumnElement[str] | None = None,
    bylaw_id: ColumnElement[uuid.UUID] | None = None,
    bylaw_title: ColumnElement[str] | None = None,
    section_number: ColumnElement[str] | None = None,
    paragraph_number: ColumnElement[str] | None = None,
) -> list[ColumnElement]:
    """Lists the columns every part of the union has, in the same order.

    :param kind: Kind of hit of the part.
    :param identifier: Id of the object.
    :param title: Title of the hit.
    :param body: Text the excerpt is taken from.
    :param rank: Rank of the hit.
    :param meeting_id: The meeting, if any.
    :param meeting_title: Its title.
    :param day: Its day.
    :param status: Its status.
    :param item_id: The agenda item, if any.
    :param created_at: Creation of a topic, which has no meeting.
    :param rubric_name: Name of the section or rubric.
    :param bylaw_id: The regulation of a hit in a regulation.
    :param bylaw_title: Its title.
    :param section_number: Number of the section of the paragraph found.
    :param paragraph_number: Number of the paragraph found, if it has one.
    :return: The labelled columns.
    """
    return [
        literal(kind.value).label("kind"),
        identifier.label("id"),
        title.label("title"),
        body.label("body"),
        rank.label("rank"),
        (meeting_id if meeting_id is not None else cast(null(), Uuid)).label("meeting_id"),
        (meeting_title if meeting_title is not None else cast(null(), String)).label(
            "meeting_title"
        ),
        (day if day is not None else cast(null(), Date)).label("day"),
        (status if status is not None else cast(null(), String)).label("status"),
        (item_id if item_id is not None else cast(null(), Uuid)).label("item_id"),
        (created_at if created_at is not None else cast(null(), DateTime(timezone=True))).label(
            "created_at"
        ),
        (rubric_name if rubric_name is not None else cast(null(), String)).label("rubric_name"),
        (bylaw_id if bylaw_id is not None else cast(null(), Uuid)).label("bylaw_id"),
        (bylaw_title if bylaw_title is not None else cast(null(), String)).label("bylaw_title"),
        (section_number if section_number is not None else cast(null(), String)).label(
            "section_number"
        ),
        (paragraph_number if paragraph_number is not None else cast(null(), String)).label(
            "paragraph_number"
        ),
    ]


def _item_hits(
    group: Group,
    can_confidential: bool,
    matcher: _Matcher,
    days: tuple[date, date] | None,
    rubric_id: uuid.UUID | None,
) -> Select:
    """Builds the part of the search for agenda items.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param matcher: The conditions of the search text.
    :param days: Days of the year asked for, or none.
    :param rubric_id: Rubric asked for, or none.
    :return: The query of the columns of ``_columns``.
    """
    found, rank = matcher.condition(ITEM_SEARCH_COLUMNS, "committee_items")
    body = (
        func.coalesce(CommitteeItem.result, "") + " " + func.coalesce(CommitteeItem.preparation, "")
    )
    query = item_query(group, can_confidential).with_only_columns(
        *_columns(
            HitKind.ITEM,
            CommitteeItem.id,
            CommitteeItem.title,
            body,
            rank,
            meeting_id=CommitteeMeeting.id,
            meeting_title=CommitteeMeeting.title,
            day=CommitteeMeeting.day,
            status=cast(CommitteeMeeting.status, String),
            item_id=CommitteeItem.id,
            rubric_name=CommitteeSection.name,
        ),
        maintain_column_froms=True,
    )
    query = query.where(found, CommitteeMeeting.status != MeetingStatus.CANCELLED)
    if days is not None:
        query = query.where(CommitteeMeeting.day >= days[0], CommitteeMeeting.day < days[1])
    if rubric_id is not None:
        query = query.where(CommitteeSection.rubric_id == rubric_id)
    return query


def _with_meeting(
    query: Select, days: tuple[date, date] | None, rubric_id: uuid.UUID | None
) -> Select:
    """Adds the meeting and the section to the query for decisions or tasks and their filters.

    The query comes from ``decision_query`` or ``task_query``, which have the item joined
    (outer). Called meetings are left out.

    :param query: The query of the decisions or tasks.
    :param days: Days of the year asked for, or none.
    :param rubric_id: Rubric asked for, or none.
    :return: The query with the joins and the conditions.
    """
    query = query.outerjoin(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
    query = query.where(CommitteeMeeting.status != MeetingStatus.CANCELLED)
    if days is not None:
        query = query.where(CommitteeMeeting.day >= days[0], CommitteeMeeting.day < days[1])
    if rubric_id is not None:
        query = query.where(CommitteeSection.rubric_id == rubric_id)
    return query


def _decision_hits(
    group: Group,
    can_confidential: bool,
    matcher: _Matcher,
    days: tuple[date, date] | None,
    rubric_id: uuid.UUID | None,
) -> Select:
    """Builds the part of the search for decisions.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param matcher: The conditions of the search text.
    :param days: Days of the year asked for, or none.
    :param rubric_id: Rubric asked for, or none.
    :return: The query of the columns of ``_columns``.
    """
    found, rank = matcher.condition(DECISION_SEARCH_COLUMNS, "committee_decisions")
    body = (
        func.coalesce(CommitteeDecision.text, "")
        + " "
        + func.coalesce(CommitteeDecision.condition, "")
    )
    query = decision_query(group, can_confidential).join(
        CommitteeMeeting, CommitteeMeeting.id == CommitteeDecision.meeting_id
    )
    query = _with_meeting(query, days, rubric_id).with_only_columns(
        *_columns(
            HitKind.DECISION,
            CommitteeDecision.id,
            func.left(CommitteeDecision.text, 120),
            body,
            rank,
            meeting_id=CommitteeMeeting.id,
            meeting_title=CommitteeMeeting.title,
            day=CommitteeMeeting.day,
            status=cast(CommitteeMeeting.status, String),
            item_id=CommitteeDecision.item_id,
            rubric_name=CommitteeSection.name,
        ),
        maintain_column_froms=True,
    )
    return query.where(found)


def _task_hits(
    group: Group,
    can_confidential: bool,
    matcher: _Matcher,
    days: tuple[date, date] | None,
    rubric_id: uuid.UUID | None,
) -> Select:
    """Builds the part of the search for tasks.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param matcher: The conditions of the search text.
    :param days: Days of the year asked for, or none.
    :param rubric_id: Rubric asked for, or none.
    :return: The query of the columns of ``_columns``.
    """
    found, rank = matcher.condition(TASK_SEARCH_COLUMNS, "committee_tasks")
    query = task_query(group, can_confidential).join(
        CommitteeMeeting, CommitteeMeeting.id == CommitteeTask.meeting_id
    )
    query = _with_meeting(query, days, rubric_id).with_only_columns(
        *_columns(
            HitKind.TASK,
            CommitteeTask.id,
            CommitteeTask.title,
            func.coalesce(CommitteeTask.note, ""),
            rank,
            meeting_id=CommitteeMeeting.id,
            meeting_title=CommitteeMeeting.title,
            day=CommitteeMeeting.day,
            status=cast(CommitteeMeeting.status, String),
            item_id=CommitteeTask.item_id,
            rubric_name=CommitteeSection.name,
        ),
        maintain_column_froms=True,
    )
    return query.where(found)


def _topic_hits(
    group: Group,
    can_confidential: bool,
    matcher: _Matcher,
    days: tuple[date, date] | None,
    rubric_id: uuid.UUID | None,
) -> Select:
    """Builds the part of the search for topics of the topic store.

    A topic belongs to no meeting; the year asked for is the one it was submitted in.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param matcher: The conditions of the search text.
    :param days: Days of the year asked for, or none.
    :param rubric_id: Rubric asked for, or none.
    :return: The query of the columns of ``_columns``.
    """
    found, rank = matcher.condition(TOPIC_SEARCH_COLUMNS, "committee_topics")
    query = (
        topic_query(group, can_confidential)
        .outerjoin(CommitteeRubric, CommitteeRubric.id == CommitteeTopic.rubric_id)
        .with_only_columns(
            *_columns(
                HitKind.TOPIC,
                CommitteeTopic.id,
                CommitteeTopic.title,
                func.coalesce(CommitteeTopic.description, ""),
                rank,
                created_at=CommitteeTopic.created_at,
                rubric_name=CommitteeRubric.name,
            ),
            maintain_column_froms=True,
        )
        .where(found)
    )
    if days is not None:
        query = query.where(
            CommitteeTopic.created_at >= _local_start(days[0]),
            CommitteeTopic.created_at < _local_start(days[1]),
        )
    if rubric_id is not None:
        query = query.where(CommitteeTopic.rubric_id == rubric_id)
    return query


def _bylaw_hits(
    group: Group, matcher: _Matcher, days: tuple[date, date] | None, rubric_id: uuid.UUID | None
) -> Select:
    """Builds the part of the search for the paragraphs of the regulations in force.

    :param group: The group.
    :param matcher: The conditions of the search text.
    :param days: Days of the year the version came in force in, or none.
    :param rubric_id: Rubric asked for; regulations have none, so any rubric leaves them out.
    :return: The query of the columns of ``_columns``.
    """
    found, rank = matcher.condition(BYLAW_PARAGRAPH_SEARCH_COLUMNS, "committee_bylaw_paragraphs")
    query = (
        select(
            *_columns(
                HitKind.BYLAW,
                CommitteeBylawParagraph.id,
                literal("§ ")
                + CommitteeBylawSection.number
                + func.coalesce(" " + CommitteeBylawSection.heading, ""),
                CommitteeBylawParagraph.text,
                rank,
                day=CommitteeBylawVersion.in_force_from,
                bylaw_id=CommitteeBylaw.id,
                bylaw_title=CommitteeBylaw.title,
                section_number=CommitteeBylawSection.number,
                paragraph_number=CommitteeBylawParagraph.number,
            )
        )
        .select_from(CommitteeBylawParagraph)
        .join(CommitteeBylawSection, CommitteeBylawSection.id == CommitteeBylawParagraph.section_id)
        .join(CommitteeBylawVersion, CommitteeBylawVersion.id == CommitteeBylawSection.version_id)
        .join(CommitteeBylaw, CommitteeBylaw.id == CommitteeBylawVersion.bylaw_id)
        .where(
            # The paragraph's own group_id lets the planner use the (group_id, …) search indexes
            CommitteeBylawParagraph.group_id == group.id,
            CommitteeBylaw.group_id == group.id,
            CommitteeBylawVersion.id == applying_version_id(today()),
            found,
        )
    )
    if rubric_id is not None:
        query = query.where(false())
    if days is not None:
        query = query.where(
            CommitteeBylawVersion.in_force_from >= days[0],
            CommitteeBylawVersion.in_force_from < days[1],
        )
    return query


def _parts(marked_text: str | None) -> list[ExcerptPart]:
    """Cuts a text with marks into parts.

    :param marked_text: Text with the found words between ``_START`` and ``_STOP``.
    :return: The parts in order, without empty ones.
    """
    parts: list[ExcerptPart] = []
    for piece in _MARKED.split(marked_text or ""):
        if not piece:
            continue
        marked = piece.startswith(_START) and piece.endswith(_STOP)
        text = piece[1:-1] if marked else piece.replace(_START, "").replace(_STOP, "")
        if text.strip():
            parts.append(ExcerptPart(text, marked))
    return parts


def excerpt_parts(headline: str | None) -> tuple[ExcerptPart, ...]:
    """Cuts the output of ``ts_headline`` at the marks into parts.

    :param headline: Text with the found words between ``_START`` and ``_STOP``.
    :return: The parts in order; empty for no text. No HTML is ever produced here.
    """
    parts = _parts(plain_text(headline or ""))
    if parts:
        parts[0] = ExcerptPart(parts[0].text.lstrip(), parts[0].marked)
        parts[-1] = ExcerptPart(parts[-1].text.rstrip(), parts[-1].marked)
    return tuple(parts)


def title_parts(headline: str | None, title: str) -> tuple[ExcerptPart, ...]:
    """Cuts the title with the found words marked into parts.

    :param headline: Output of ``ts_headline`` for the title.
    :param title: The title, used when there is no headline.
    :return: The parts in order; the title as one unmarked part if nothing in it was found.
    """
    parts = _parts(headline)
    return tuple(parts) if parts else (ExcerptPart(title, False),)


def _order(source) -> list[ColumnElement]:  # noqa: ANN001
    """Gives the order of the hits: the best first, then the newest meeting, the id as a tiebreak.

    :param source: The union of the parts or the page cut from it.
    :return: Columns to sort by; the same for the page and its rows, so pages follow each other.
    """
    return [
        source.c.rank.desc(),
        func.coalesce(source.c.day, cast(source.c.created_at, Date)).desc().nulls_last(),
        source.c.id,
    ]


def search(
    db: Session,
    group: Group,
    can_confidential: bool,
    query: str | None,
    *,
    year: int | None = None,
    rubric_id: uuid.UUID | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    can_read_bylaws: bool = False,
) -> SearchPage:
    """Searches the minutes, decisions, tasks and topics of a group, and its regulations.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items; without
        it confidential objects are neither found nor counted.
    :param query: The text typed, as in a web search: several words must all occur, ``or``,
        ``-wort`` and ``"genaue phrase"`` work.
    :param year: Only the meetings of this year (topics: submitted in this year).
    :param rubric_id: Only items, decisions and tasks in a section of this rubric, and topics of
        it.
    :param limit: Hits per page, between 1 and ``MAX_LIMIT``.
    :param offset: Hits to skip, for the next pages.
    :param can_read_bylaws: Whether the reader may read the regulations; only then their text is
        searched.
    :return: The page; without a text, an empty one with a total of 0.
    """
    text = clean_query(query)
    limit = max(1, min(limit, MAX_LIMIT))
    offset = max(0, offset)
    if not text:
        return SearchPage("", (), 0, limit, offset)
    matcher = _Matcher(text)
    days = year_bounds(year) if year is not None else None
    parts = [
        _item_hits(group, can_confidential, matcher, days, rubric_id),
        _decision_hits(group, can_confidential, matcher, days, rubric_id),
        _task_hits(group, can_confidential, matcher, days, rubric_id),
        _topic_hits(group, can_confidential, matcher, days, rubric_id),
    ]
    if can_read_bylaws:
        parts.append(_bylaw_hits(group, matcher, days, rubric_id))
    hits = union_all(*parts).subquery("hits")
    # The total comes with the page (a window over all hits), so the four parts run only once
    page = (
        select(hits, func.count().over().label("total"))
        .order_by(*_order(hits))
        .limit(limit)
        .offset(offset)
        .subquery("page")
    )
    # The excerpt is only made for the rows of the page; private-use characters in the text are
    # taken out first, so the marks are the ones ts_headline set
    clean_body = func.translate(page.c.body, _START + _STOP, "")
    headline = func.ts_headline(
        matcher.config, clean_body, matcher.tsquery, _HEADLINE_OPTIONS
    ).label("headline")
    clean_title = func.translate(page.c.title, _START + _STOP, "")
    title_headline = func.ts_headline(
        matcher.config, clean_title, matcher.tsquery, _TITLE_OPTIONS
    ).label("title_headline")
    rows = db.execute(select(page, headline, title_headline).order_by(*_order(page))).all()
    if rows:
        total = rows[0].total
    elif offset:
        # A page past the end has no row to carry the total
        total = db.scalar(select(func.count()).select_from(hits)) or 0
    else:
        total = 0
    return SearchPage(text, tuple(_hit(row) for row in rows), total, limit, offset)


def _hit(row) -> SearchHit:  # noqa: ANN001
    """Converts a row of the search into a hit.

    :param row: Row with the columns of ``_columns`` and the headline.
    :return: The hit, with its year and the page it leads to.
    """
    kind = HitKind(row.kind)
    status = MeetingStatus(row.status) if row.status else None
    if kind == HitKind.TOPIC:
        year = to_local(row.created_at).year
        path = f"/committee/topics/{row.id}"
    elif kind == HitKind.BYLAW:
        year = row.day.year
        anchor = (
            paragraph_anchor(row.section_number, row.paragraph_number)
            if row.paragraph_number
            else section_anchor(row.section_number)
        )
        path = f"/committee/satzung/{row.bylaw_id}#{anchor}"
    else:
        year = row.day.year
        path = _meeting_path(row.meeting_id, status, row.item_id)  # type: ignore[arg-type]
    return SearchHit(
        kind=kind,
        id=row.id,
        title=row.title,
        title_parts=title_parts(row.title_headline, row.title),
        excerpt=excerpt_parts(row.headline),
        year=year,
        meeting_id=row.meeting_id,
        meeting_title=row.meeting_title,
        meeting_day=None if kind == HitKind.BYLAW else row.day,
        meeting_status=status,
        item_id=row.item_id,
        bylaw_id=row.bylaw_id,
        bylaw_title=row.bylaw_title,
        rubric_name=row.rubric_name,
        path=path,
    )
