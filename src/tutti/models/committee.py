# SPDX-License-Identifier: AGPL-3.0-or-later
"""Committee work (module "Ausschuss", #592): meetings, agenda, minutes, decisions and tasks.

A group has one committee (decision of 12.12.2026: no table of committees); kinds of meetings
differ by template. ``committee_seats`` is the seating of the committee, ``committee_rubrics`` the
rubrics of the agenda of the group and ``committee_templates`` the blueprints a meeting is made
from. ``committee_offices`` (#753) are the offices of the regulations a seat may point at (places,
term, filling), ``committee_settings`` the settings of the module per group (day of the next general
meeting, switches of the hints).

A meeting (``committee_meetings``) carries its sections (a rubric copied into the meeting, with
its name as it was), the sections their items and the items two texts: ``preparation`` (written
before) and ``result`` (added in the meeting). All texts are Markdown source in text columns;
rendering is the business of the services and templates. Times of day lie on a quarter of an
hour, like in the module "Organisation" (a CHECK in the database, the services check it first
with a German message).

People are, as with loans and in ``planning.py``, either a membership of the group or a free-text
name. The name stays as it was, so a record still reads right after a member left. When a
membership is deleted, the mapper event ``events._member_left`` copies the display name of the
member into the free-text column of every row that showed them and the database then sets the
key to ``NULL``; the CHECKs only demand "not both", never "exactly one".

The status of a meeting runs ``planned``, ``running``, ``review``, ``signing`` (#756: the minutes
wait for signatures), ``final`` and ``cancelled``. On finalising, ``snapshot`` keeps what came
from living objects (appointments, attendance, state of tasks), as played setlists do; birthdays
only in minutes closed before #1112.
``committee_signatures`` (#756, #772) holds the signatures of a meeting: who signed in which role,
on whose device (``signed_by_id``), drawn or confirmed, and the checksum of the snapshot signed;
a revoked signature stays with its reason. ``committee_meeting_versions`` (#756) keeps the closed
snapshot of minutes that were opened again. ``committee_stored_ids`` (#1118) tells which object an
id in imported minutes means.

Topics (``committee_topics``) live across meetings; items refer to them. Decisions and tasks hang
at a meeting and an item; a task has several people (``committee_task_assignees``, with the mark
"unsicher"). Appointments and birthdays are living objects of the group. ``committee_item_links``
(#772) names an object of another module an item refers to (kind ``organisation.project``) with
its title copied and optionally its state at the time; no foreign key into the tables of another
module, an object that is gone shows as such. ``committee_decision_links`` (#772) does the same for
decisions.

Every table carries ``group_id``. ``change_seq`` numbers changes for the offline sync of the app
on the objects it keeps (meetings, topics, items, decisions, tasks, documents, appointments and
the readable versions of the regulations, #800); a
deleted object of those kinds leaves a ``CommitteeSyncDeletion``. Rows are written through the
services of the module only, so history and sync stay complete.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import (
    false as sql_false,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.inventory import AttachmentKind
from tutti.models.planning import quarter_hour_check


class MeetingStatus(StrEnum):
    """Where a meeting stands; ``final`` is read-only."""

    PLANNED = "planned"
    RUNNING = "running"
    REVIEW = "review"
    # Minutes agreed, waiting for the signatures (#756)
    SIGNING = "signing"
    FINAL = "final"
    CANCELLED = "cancelled"


class AttendanceStatus(StrEnum):
    """How a person took part in a meeting."""

    EXPECTED = "expected"
    PRESENT = "present"
    ONLINE = "online"
    EXCUSED = "excused"
    ABSENT = "absent"
    GUEST = "guest"


class ItemOutcome(StrEnum):
    """What became of an agenda item."""

    OPEN = "open"
    DONE = "done"
    DEFERRED = "deferred"


class TopicStatus(StrEnum):
    """Where a topic of the topic store stands."""

    REQUESTED = "requested"
    SCHEDULED = "scheduled"
    DEFERRED = "deferred"
    DONE = "done"


class DecisionResult(StrEnum):
    """Result of a decision."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"


class CommitteeTaskStatus(StrEnum):
    """Where a task of the committee stands."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    DROPPED = "dropped"


class AppointmentOrigin(StrEnum):
    """Whether the group makes an appointment itself or was invited."""

    OWN = "own"
    INVITATION = "invitation"


class AppointmentStatus(StrEnum):
    """Where an appointment or invitation stands."""

    OPEN = "open"
    POLLING = "polling"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CANCELLED = "cancelled"


class Serenade(StrEnum):
    """Whether a serenade for a birthday is wanted."""

    WANTED = "wanted"
    UNWANTED = "unwanted"
    UNKNOWN = "unknown"


class SignatureRole(StrEnum):
    """In which role somebody signs the minutes."""

    CHAIR = "chair"
    MINUTES = "minutes"
    OTHER = "other"


class SignatureKind(StrEnum):
    """How a signature was given."""

    # Drawn on the screen, stored as an SVG path
    DRAWN = "drawn"
    # Confirmed by the logged-in person without a drawing
    CONFIRMED = "confirmed"


class BylawKind(StrEnum):
    """What kind of regulation a ``CommitteeBylaw`` is (#752); a group has one ``statute``."""

    STATUTE = "statute"
    # Rules of procedure ("Geschäftsordnung")
    PROCEDURE = "procedure"
    YOUTH = "youth"
    FEES = "fees"
    OTHER = "other"


class BylawStatus(StrEnum):
    """Where a version of a regulation stands: ``draft`` is the only one that can be edited."""

    DRAFT = "draft"
    # Passed by the body, not yet in force
    ADOPTED = "adopted"
    IN_FORCE = "in_force"
    SUPERSEDED = "superseded"


class OfficeAppointment(StrEnum):
    """How an office is filled (#753): by the general meeting or by the committee."""

    ELECTED = "elected"
    APPOINTED = "appointed"


class SeatKind(StrEnum):
    """How a seat came about (#753).

    ``by_election`` and ``acting`` hold until the next ordinary general meeting.
    """

    ELECTED = "elected"
    APPOINTED = "appointed"
    BY_ELECTION = "by_election"
    ACTING = "acting"


class MeetingKind(StrEnum):
    """What kind of meeting it is (#755): a sitting of the committee or a general meeting."""

    COMMITTEE = "committee"
    GENERAL_ASSEMBLY = "general_assembly"


class DecisionKind(StrEnum):
    """What a decision is about (#755): usual, discharge of a body or a change of the statute."""

    GENERAL = "general"
    DISCHARGE = "discharge"
    BYLAW_CHANGE = "bylaw_change"


class QuorumMode(StrEnum):
    """How the quorum of a meeting is decided (#754)."""

    # A share of the members of the committee has to be there
    SHARE = "share"
    # Every meeting is quorate, whatever the number (a general meeting)
    ANY = "any"


class Majority(StrEnum):
    """Which majority of the valid votes a decision needs (#754); abstentions do not count."""

    SIMPLE = "simple"
    TWO_THIRDS = "two_thirds"
    THREE_QUARTERS = "three_quarters"


def search_text_sql(columns: tuple[tuple[str, bool], ...], table: str | None = None) -> str:
    """Builds the SQL text that is searched: the columns joined by blanks, ``NULL`` as empty.

    The one place that spells it, for the GIN indexes below and for the search of the module
    (``modules/ausschuss/search.py``, #600): PostgreSQL uses an expression index only for the
    very same expression. The text is written the way PostgreSQL prints the expression of an
    index (``COALESCE``, casts, every join in brackets but the last), because ``alembic check``
    compares the printed text of the index with the one of the model.

    :param columns: Name of each text column of one table, in the order they are joined, and
        whether it is a ``VARCHAR`` (PostgreSQL casts it to text) or a ``TEXT`` column.
    :param table: Name of the table to put before the columns (queries with joins), none in an
        index.
    :return: SQL expression of type text.
    """
    prefix = f"{table}." if table else ""
    operands = [
        f"COALESCE({prefix}{name}, ''::character varying)::text"
        if varchar
        else f"COALESCE({prefix}{name}, ''::text)"
        for name, varchar in columns
    ]
    joined = operands[0]
    for operand in operands[1:]:
        joined = f"({joined} || ' '::text) || {operand}"
        # Every join but the last stands in brackets in the printed expression
        joined = f"({joined})"
    # Every join stands in brackets; the outermost pair goes (a single column has none)
    return joined[1:-1] if len(operands) > 1 else joined


def search_vector_sql(columns: tuple[tuple[str, bool], ...], table: str | None = None) -> str:
    """Builds the German full-text vector of the searched columns of a table.

    :param columns: See ``search_text_sql``.
    :param table: See ``search_text_sql``.
    :return: SQL expression of type ``tsvector``.
    """
    return f"to_tsvector('german'::regconfig, {search_text_sql(columns, table)})"


def search_trigrams_sql(columns: tuple[tuple[str, bool], ...], table: str | None = None) -> str:
    """Builds the text trigrams are taken from: lower case and without accents.

    :param columns: See ``search_text_sql``.
    :param table: See ``search_text_sql``.
    :return: SQL expression of type text, for ``gin_trgm_ops``.
    """
    return f"f_unaccent(lower({search_text_sql(columns, table)}))"


# Searched columns of the tables the search of the committee reads (#600), with ``True`` for a
# ``VARCHAR`` column
ITEM_SEARCH_COLUMNS = (("title", True), ("preparation", False), ("result", False))
DECISION_SEARCH_COLUMNS = (("text", False), ("condition", False))
TASK_SEARCH_COLUMNS = (("title", True), ("note", False))
TOPIC_SEARCH_COLUMNS = (("title", True), ("description", False))
BYLAW_PARAGRAPH_SEARCH_COLUMNS = (("text", False),)


def search_indexes(table: str, columns: tuple[tuple[str, bool], ...]) -> tuple[Index, Index]:
    """Builds the two GIN indexes of a searched table: full text and trigrams (#600, #793).

    Both lead with ``group_id`` (``btree_gin``, migration 0111), so a search reads only the
    entries of its own group and its time does not grow with the number of groups.

    :param table: Name of the table, part of the index names.
    :param columns: Searched columns, see ``search_text_sql``.
    :return: The index on the German vector and the one on the trigrams of the lower-case text.
    """
    trigrams = search_trigrams_sql(columns)
    return (
        Index(
            f"ix_{table}_search_vector",
            "group_id",
            text(search_vector_sql(columns)),
            postgresql_using="gin",
        ),
        Index(
            f"ix_{table}_search_trigrams",
            "group_id",
            text(trigrams),
            postgresql_using="gin",
            postgresql_ops={trigrams: "gin_trgm_ops"},
        ),
    )


def _one_person(membership: str, name: str) -> CheckConstraint:
    """Builds the CHECK that a person is a membership or a name, never both.

    :param membership: Name of the membership column.
    :param name: Name of the free-text column.
    :return: Constraint named ``<membership>_or_name``.
    """
    return CheckConstraint(f"{membership} IS NULL OR {name} IS NULL", name=f"{membership}_or_name")


def _created_at() -> Mapped[datetime]:
    """Builds the column of the creation time.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now)


def _updated_at() -> Mapped[datetime]:
    """Builds the column of the time of the last change.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


def _change_seq() -> Mapped[int]:
    """Builds the column of the change number of the offline sync.

    :return: Mapped column.
    """
    return mapped_column(BigInteger, default=0, server_default=text("0"))


def _group_id() -> Mapped[uuid.UUID]:
    """Builds the key of the group a row belongs to.

    :return: Mapped column.
    """
    return mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))


class CommitteeOffice(Base):
    """An office of the club by its regulations (#753): name, number of places, term, filling.

    Offices hold no rights (decision of #593): rights come from roles only. A seat of the
    line-up may point at an office; deleting the office leaves the seat.
    """

    __tablename__ = "committee_offices"
    __table_args__ = (
        Index("ix_committee_offices_group_id_position", "group_id", "position"),
        # Names are unique per group, whatever the case, as the service checks; the index is the
        # last line of defence when two requests create the same name at once
        Index(
            "uq_committee_offices_group_id_name", "group_id", func.lower(text("name")), unique=True
        ),
        CheckConstraint("seats_min >= 0 AND seats_max >= seats_min", name="seats_range"),
        CheckConstraint("seats_max <= 50", name="seats_max_limit"),
        CheckConstraint("term_years >= 1 AND term_years <= 10", name="term_years_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    name: Mapped[str] = mapped_column(String(200))
    # Fewest and most people who hold the office at the same time
    seats_min: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    seats_max: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Part of the committee (``False`` for e.g. the auditors)
    in_committee: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    appointment: Mapped[OfficeAppointment] = mapped_column(
        string_enum(OfficeAppointment),
        default=OfficeAppointment.ELECTED,
        server_default="elected",
    )
    term_years: Mapped[int] = mapped_column(Integer, default=2, server_default=text("2"))
    is_chair: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Where the regulations name it, as typed ("§ 8 Abs. 2"); shown as a link to the statute
    bylaw_ref: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeSettings(Base):
    """Settings of the committee module for one group (#753); a missing row means defaults."""

    __tablename__ = "committee_settings"
    __table_args__ = (
        CheckConstraint("reminder_days_before BETWEEN 1 AND 14", name="reminder_days_before"),
        CheckConstraint("reminder_hour BETWEEN 0 AND 23", name="reminder_hour"),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    # Day of the next general meeting, by hand until the appointments say so (#755)
    next_assembly_on: Mapped[date | None] = mapped_column(Date)
    hint_many_offices: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    hint_chair_staffing: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    hint_auditor_in_committee: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # Signing the minutes (#756): whether a signature may be a plain confirmation without a drawing
    # (off by default), and whether the keeper of the minutes may collect the signature of a person
    # without an account on their device (on by default)
    sign_without_drawing: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    sign_on_device: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # Reminder mail to the responsibles of the topics before a meeting (#842): off by default so no
    # club gets mail it did not ask for; days before the meeting (1-14) and the local hour to send
    reminders_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    reminder_days_before: Mapped[int] = mapped_column(Integer, default=3, server_default=text("3"))
    reminder_hour: Mapped[int] = mapped_column(Integer, default=18, server_default=text("18"))
    # Letters (#1433): the line above the address of the recipient in the window of the envelope,
    # and the text at the bottom of every page; a blank line in it starts the next column
    letter_sender: Mapped[str] = mapped_column(String(200), default="", server_default="")
    letter_footer: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeSeat(Base):
    """A seat of the committee: a person with their function and the period they hold it.

    ``office_id`` ties the seat to an office (#753); ``elected_on`` and ``elected_until`` are
    the term, ``kind`` how the person came to it. An ended seat stays (``active_to``) and is the
    chronicle of the offices.
    """

    __tablename__ = "committee_seats"
    __table_args__ = (
        Index("ix_committee_seats_group_id_position", "group_id", "position"),
        Index("ix_committee_seats_membership_id", "membership_id"),
        _one_person("membership_id", "name"),
        Index("ix_committee_seats_office_id", "office_id"),
        CheckConstraint(
            "active_to IS NULL OR active_from IS NULL OR active_to >= active_from",
            name="period",
        ),
        CheckConstraint(
            "elected_until IS NULL OR elected_on IS NULL OR elected_until >= elected_on",
            name="term",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    office_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_offices.id", ondelete="SET NULL")
    )
    elected_on: Mapped[date | None] = mapped_column(Date)
    elected_until: Mapped[date | None] = mapped_column(Date)
    kind: Mapped[SeatKind] = mapped_column(
        string_enum(SeatKind), default=SeatKind.ELECTED, server_default="elected"
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    name: Mapped[str | None] = mapped_column(String(200))
    # Nickname the minutes use for the person
    short_name: Mapped[str | None] = mapped_column(String(100))
    # Function in the committee, e.g. "Kassier"
    function: Mapped[str | None] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    active_from: Mapped[date | None] = mapped_column(Date)
    active_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeRubric(Base):
    """A rubric of the agenda of the group ("Vorstand", "Finanzen"), kept when archived."""

    __tablename__ = "committee_rubrics"
    __table_args__ = (
        Index("ix_committee_rubrics_group_id_position", "group_id", "position"),
        UniqueConstraint("group_id", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeRubricResponsible(Base):
    """A member of the group responsible for a rubric of the agenda (#842).

    The responsibles of a rubric apply to all its topics; a topic adds its own
    (``CommitteeTopicResponsible``). Reminders go to both together.
    """

    __tablename__ = "committee_rubric_responsibles"
    __table_args__ = (
        Index("ix_committee_rubric_responsibles_rubric_id", "rubric_id"),
        Index("ix_committee_rubric_responsibles_membership_id", "membership_id"),
        UniqueConstraint("rubric_id", "membership_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    rubric_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_rubrics.id", ondelete="CASCADE")
    )
    # Cascades: a responsible who leaves the group disappears from the list
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = _created_at()


class CommitteeRulesColumns:
    """The rules of procedure of a meeting (#754), on a template and copied into each meeting.

    A meeting takes the rules of its template when it is made, so a later change of the template
    leaves old meetings as they were. ``quorum_mode`` ``share`` asks for at least
    ``quorum_numerator`` / ``quorum_denominator`` of the members of the committee (``>=``, so half
    of twelve is six), ``any`` for nobody in particular. ``online_counts`` lets people taking part
    online count as present. ``default_majority`` is what a new decision starts with,
    ``casting_vote`` gives the chair the deciding vote on a tie, ``chair_from_offices`` suggests
    the chair of the offices as the chair of the meeting. ``signature_lines`` are the roles of the
    lines to sign under the minutes, values of ``SignatureRole``.
    """

    quorum_mode: Mapped[QuorumMode] = mapped_column(
        string_enum(QuorumMode), default=QuorumMode.SHARE, server_default="share"
    )
    quorum_numerator: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    quorum_denominator: Mapped[int] = mapped_column(Integer, default=2, server_default=text("2"))
    online_counts: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    default_majority: Mapped[Majority] = mapped_column(
        string_enum(Majority), default=Majority.SIMPLE, server_default="simple"
    )
    casting_vote: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    chair_from_offices: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    signature_lines: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)),
        default=lambda: ["chair", "minutes"],
        server_default=text("'{chair,minutes}'"),
    )


class CommitteeAssemblyColumns:
    """The kind of a meeting and the rules of a general meeting (#755), on a template and copied.

    ``kind`` tells a sitting of the committee from a general meeting. The rules are those of the
    statute: ``notice_days`` is how many days before the meeting it has to be announced,
    ``notice_form`` how ("Amtsblatt", free text), ``motion_days`` how many days before it motions
    of members have to be in, ``extraordinary`` marks an extraordinary meeting (shorter periods
    by the statute). Empty periods mean "not set" and are not checked. A meeting copies them from
    its template when it is made, like the rules of procedure.
    """

    kind: Mapped[MeetingKind] = mapped_column(
        string_enum(MeetingKind), default=MeetingKind.COMMITTEE, server_default="committee"
    )
    notice_days: Mapped[int | None] = mapped_column(Integer)
    notice_form: Mapped[str | None] = mapped_column(String(200))
    motion_days: Mapped[int | None] = mapped_column(Integer)
    extraordinary: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


def _assembly_checks() -> tuple[CheckConstraint, ...]:
    """Builds the CHECK of the rules of a general meeting (#755): periods of 0 to 365 days.

    :return: A new constraint each call, as one object belongs to one table.
    """
    return (
        CheckConstraint(
            "(notice_days IS NULL OR (notice_days >= 0 AND notice_days <= 365)) "
            "AND (motion_days IS NULL OR (motion_days >= 0 AND motion_days <= 365))",
            name="assembly_days",
        ),
    )


def _rules_checks() -> tuple[CheckConstraint, ...]:
    """Builds the CHECK of the rules (#754): the quorum is a proper fraction of at most 1/100.

    :return: A new constraint each call, as one object belongs to one table.
    """
    return (
        CheckConstraint(
            "quorum_numerator >= 1 AND quorum_denominator >= 1 "
            "AND quorum_numerator <= quorum_denominator AND quorum_denominator <= 100",
            name="quorum_fraction",
        ),
    )


class CommitteeTemplate(CommitteeRulesColumns, CommitteeAssemblyColumns, Base):
    """A blueprint a meeting is made from: title, place, times and the rubrics in order.

    At most one template per group is the default.
    """

    __tablename__ = "committee_templates"
    __table_args__ = (
        Index("ix_committee_templates_group_id", "group_id"),
        # One default per group
        Index(
            "uq_committee_templates_default",
            "group_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        quarter_hour_check("starts_at"),
        quarter_hour_check("ends_at"),
        *_rules_checks(),
        *_assembly_checks(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    name: Mapped[str] = mapped_column(String(200))
    # Title a meeting made from it starts with
    title: Mapped[str | None] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    starts_at: Mapped[time | None] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeTemplateSection(Base):
    """A rubric of a template with its place in the order, building blocks and text preset."""

    __tablename__ = "committee_template_sections"
    __table_args__ = (
        Index("ix_committee_template_sections_template_id_position", "template_id", "position"),
        Index("ix_committee_template_sections_rubric_id", "rubric_id"),
        UniqueConstraint("template_id", "rubric_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_templates.id", ondelete="CASCADE")
    )
    rubric_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_rubrics.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Structured building blocks of the rubric: ``appointments``, ``birthdays``
    blocks: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default=text("'{}'")
    )
    # Markdown the preparation of a new item starts with
    preset: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeMeeting(CommitteeRulesColumns, CommitteeAssemblyColumns, Base):
    """A meeting of the committee with its status, leadership and, once final, its snapshot.

    Chair and minute taker are a membership or a name. ``previous_meeting_id`` links to the
    meeting before; ``snapshot`` is set when the meeting becomes ``final`` and holds what came
    from living objects. ``imported`` marks minutes taken over from before Tutti (#603): they start
    in ``review`` (the minutes are writable at once), are closed in one step without signatures,
    mails or open tasks and never count as the next meeting.
    """

    __tablename__ = "committee_meetings"
    __table_args__ = (
        Index("ix_committee_meetings_group_id_day", "group_id", "day"),
        Index("ix_committee_meetings_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_committee_meetings_template_id", "template_id"),
        Index("ix_committee_meetings_previous_meeting_id", "previous_meeting_id"),
        Index("ix_committee_meetings_chair_membership_id", "chair_membership_id"),
        Index("ix_committee_meetings_minutes_by_membership_id", "minutes_by_membership_id"),
        quarter_hour_check("starts_at"),
        quarter_hour_check("ends_at"),
        _one_person("chair_membership_id", "chair_name"),
        _one_person("minutes_by_membership_id", "minutes_by_name"),
        CheckConstraint(
            "starts_at IS NULL OR ends_at IS NULL OR ends_at >= starts_at", name="times"
        ),
        CheckConstraint(
            "(voters_present IS NULL OR voters_present >= 0) AND (guests IS NULL OR guests >= 0)",
            name="head_counts",
        ),
        *_rules_checks(),
        *_assembly_checks(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    title: Mapped[str] = mapped_column(String(200))
    day: Mapped[date] = mapped_column(Date)
    starts_at: Mapped[time | None] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    location: Mapped[str | None] = mapped_column(String(200))
    online_url: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[MeetingStatus] = mapped_column(
        string_enum(MeetingStatus), default=MeetingStatus.PLANNED, server_default="planned"
    )
    chair_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    chair_name: Mapped[str | None] = mapped_column(String(200))
    minutes_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    minutes_by_name: Mapped[str | None] = mapped_column(String(200))
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_templates.id", ondelete="SET NULL")
    )
    previous_meeting_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="SET NULL")
    )
    finalised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalised_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Written on finalising: appointments, attendance and state of tasks as they were. It can be
    # large, so it is only read where it is used (#1090): whoever needs it for several meetings
    # loads it with them (``undefer``), otherwise there is one query per meeting
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)
    # Minutes of a meeting from before Tutti, taken over (#603)
    imported: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # General meeting (#755): day the invitation was published, people entitled to vote who were
    # there (a number, no list) and guests (a number, optional)
    published_on: Mapped[date | None] = mapped_column(Date)
    voters_present: Mapped[int | None] = mapped_column(Integer)
    guests: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeAttendance(Base):
    """How a person took part in a meeting; a person appears once per meeting."""

    __tablename__ = "committee_attendances"
    __table_args__ = (
        Index("ix_committee_attendances_meeting_id", "meeting_id"),
        Index("ix_committee_attendances_membership_id", "membership_id"),
        UniqueConstraint("meeting_id", "membership_id"),
        _one_person("membership_id", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    name: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[AttendanceStatus] = mapped_column(
        string_enum(AttendanceStatus),
        default=AttendanceStatus.EXPECTED,
        server_default="expected",
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeSection(Base):
    """A rubric inside a meeting, with the name it had when the meeting was made."""

    __tablename__ = "committee_sections"
    __table_args__ = (
        Index("ix_committee_sections_meeting_id_position", "meeting_id", "position"),
        Index("ix_committee_sections_rubric_id", "rubric_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_rubrics.id", ondelete="SET NULL")
    )
    # Copy of the name of the rubric, the minutes keep it when the rubric is renamed
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    blocks: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeTopic(Base):
    """A topic of the topic store, living across meetings; items refer to it."""

    __tablename__ = "committee_topics"
    __table_args__ = (
        Index("ix_committee_topics_group_id_status", "group_id", "status"),
        Index("ix_committee_topics_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_committee_topics_rubric_id", "rubric_id"),
        Index("ix_committee_topics_requested_by_membership_id", "requested_by_membership_id"),
        *search_indexes("committee_topics", TOPIC_SEARCH_COLUMNS),
        _one_person("requested_by_membership_id", "requested_by_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_rubrics.id", ondelete="SET NULL")
    )
    status: Mapped[TopicStatus] = mapped_column(
        string_enum(TopicStatus), default=TopicStatus.REQUESTED, server_default="requested"
    )
    requested_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    requested_by_name: Mapped[str | None] = mapped_column(String(200))
    # Day of the meeting the topic is wanted for
    wanted_for: Mapped[date | None] = mapped_column(Date)
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Motion of a member to a general meeting (#755): the day it came in and who put it, as text
    is_motion: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    received_on: Mapped[date | None] = mapped_column(Date)
    motion_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeTopicResponsible(Base):
    """A member of the group responsible for a topic, in addition to those of its rubric (#842).

    Reminders go to the responsibles of the topic and of its rubric together
    (``CommitteeRubricResponsible``).
    """

    __tablename__ = "committee_topic_responsibles"
    __table_args__ = (
        Index("ix_committee_topic_responsibles_topic_id", "topic_id"),
        Index("ix_committee_topic_responsibles_membership_id", "membership_id"),
        UniqueConstraint("topic_id", "membership_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    topic_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_topics.id", ondelete="CASCADE")
    )
    # Cascades: a responsible who leaves the group disappears from the list
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = _created_at()


class CommitteeItem(Base):
    """An agenda item: what was prepared and what came out of it.

    ``version`` counts every change, so two people writing the minutes at once do not overwrite
    each other (like ``PlanningShift``). ``confidential`` holds for the item with its decisions,
    tasks, documents and history.
    """

    __tablename__ = "committee_items"
    __table_args__ = (
        Index("ix_committee_items_section_id_position", "section_id", "position"),
        Index("ix_committee_items_topic_id", "topic_id"),
        Index("ix_committee_items_group_id_change_seq", "group_id", "change_seq"),
        # Search of the committee (#600)
        *search_indexes("committee_items", ITEM_SEARCH_COLUMNS),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_sections.id", ondelete="CASCADE")
    )
    # Deleting a topic keeps the items that dealt with it
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_topics.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200))
    # Markdown written before the meeting
    preparation: Mapped[str | None] = mapped_column(Text)
    # Markdown added in the meeting
    result: Mapped[str | None] = mapped_column(Text)
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    outcome: Mapped[ItemOutcome] = mapped_column(
        string_enum(ItemOutcome), default=ItemOutcome.OPEN, server_default="open"
    )
    version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeDecision(Base):
    """A decision of a meeting, numbered per year, with votes, amount and condition.

    A later decision may replace it (``replaced_by_id``); it stays readable then.
    """

    __tablename__ = "committee_decisions"
    __table_args__ = (
        Index("ix_committee_decisions_meeting_id", "meeting_id"),
        Index("ix_committee_decisions_item_id", "item_id"),
        Index("ix_committee_decisions_replaced_by_id", "replaced_by_id"),
        Index("ix_committee_decisions_bylaw_version_id", "bylaw_version_id"),
        Index("ix_committee_decisions_group_id_change_seq", "group_id", "change_seq"),
        *search_indexes("committee_decisions", DECISION_SEARCH_COLUMNS),
        UniqueConstraint("group_id", "year", "number"),
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint(
            "(votes_yes IS NULL OR votes_yes >= 0) AND (votes_no IS NULL OR votes_no >= 0) "
            "AND (votes_abstain IS NULL OR votes_abstain >= 0)",
            name="votes_not_negative",
        ),
        CheckConstraint(
            "casting_vote_used OR casting_vote_for IS NULL", name="casting_vote_result"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_items.id", ondelete="SET NULL")
    )
    # Year of the meeting; the running number inside it ("2026-007") is given when the meeting is
    # closed (#597), so it is empty while the minutes are still open
    year: Mapped[int] = mapped_column(Integer)
    number: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    result: Mapped[DecisionResult] = mapped_column(
        string_enum(DecisionResult),
        default=DecisionResult.ACCEPTED,
        server_default="accepted",
    )
    votes_yes: Mapped[int | None] = mapped_column(Integer)
    votes_no: Mapped[int | None] = mapped_column(Integer)
    votes_abstain: Mapped[int | None] = mapped_column(Integer)
    # Majority the decision needed (#754); starts as the default of the rules of the meeting
    majority: Mapped[Majority] = mapped_column(
        string_enum(Majority), default=Majority.SIMPLE, server_default="simple"
    )
    # The chair broke a tie with the deciding vote, and for which result (#754)
    casting_vote_used: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sql_false()
    )
    casting_vote_for: Mapped[DecisionResult | None] = mapped_column(string_enum(DecisionResult))
    # Whether the committee was quorate when the decision was noted; ``None`` when unknown (#754)
    quorate_at_decision: Mapped[bool | None] = mapped_column(Boolean)
    # What the decision is about (#755): ``discharge`` names the body in ``discharge_body``,
    # ``bylaw_change`` points at the draft of the new version of the regulations
    kind: Mapped[DecisionKind] = mapped_column(
        string_enum(DecisionKind), default=DecisionKind.GENERAL, server_default="general"
    )
    discharge_body: Mapped[str | None] = mapped_column(String(200))
    # ``use_alter``: the versions point back at their decision (``decision_id``), so this key is
    # created after both tables and the unit of work does not see a cycle between them
    bylaw_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_bylaw_versions.id", ondelete="SET NULL", use_alter=True)
    )
    # A change of the statute that the invitation named; set when the invitation is published
    announced: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sql_false())
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    condition: Mapped[str | None] = mapped_column(Text)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_decisions.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeTask(Base):
    """A task that came out of a meeting, with several people responsible."""

    __tablename__ = "committee_tasks"
    __table_args__ = (
        Index("ix_committee_tasks_meeting_id", "meeting_id"),
        Index("ix_committee_tasks_item_id", "item_id"),
        Index("ix_committee_tasks_group_id_due_on", "group_id", "due_on"),
        Index("ix_committee_tasks_group_id_change_seq", "group_id", "change_seq"),
        *search_indexes("committee_tasks", TASK_SEARCH_COLUMNS),
        CheckConstraint(
            "(handover_kind IS NULL) = (handover_id IS NULL)", name="handover_kind_and_id_together"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_items.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    due_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[CommitteeTaskStatus] = mapped_column(
        string_enum(CommitteeTaskStatus),
        default=CommitteeTaskStatus.OPEN,
        server_default="open",
    )
    # When the task was done and by whom; cleared when it is reopened
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Where the task was handed over to (#597), as kind and id only like ``planning_references``;
    # so far a task of a project of the organisation (``organisation.task``)
    handover_kind: Mapped[str | None] = mapped_column(String(64))
    handover_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeTaskAssignee(Base):
    """A person responsible for a task; ``tentative`` is the "?" behind a name in the minutes.

    A person is a membership, a free-text name or a seat of the line-up (#597), exactly one.
    """

    __tablename__ = "committee_task_assignees"
    __table_args__ = (
        Index("ix_committee_task_assignees_task_id", "task_id"),
        Index("ix_committee_task_assignees_membership_id", "membership_id"),
        Index("ix_committee_task_assignees_seat_id", "seat_id"),
        Index("ix_committee_task_assignees_task_id_seat_id", "task_id", "seat_id", unique=True),
        UniqueConstraint("task_id", "membership_id"),
        _one_person("membership_id", "name"),
        CheckConstraint(
            "seat_id IS NULL OR (membership_id IS NULL AND name IS NULL)", name="seat_alone"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_tasks.id", ondelete="CASCADE"))
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    name: Mapped[str | None] = mapped_column(String(200))
    # A seat of the line-up (#597): the task belongs to whoever holds the seat on the day looked at
    seat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_seats.id", ondelete="SET NULL")
    )
    tentative: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeAppointment(Base):
    """An appointment or invitation of the group; one record for both, with a status."""

    __tablename__ = "committee_appointments"
    __table_args__ = (
        Index("ix_committee_appointments_group_id_starts_on", "group_id", "starts_on"),
        Index("ix_committee_appointments_group_id_change_seq", "group_id", "change_seq"),
        quarter_hour_check("starts_at"),
        quarter_hour_check("ends_at"),
        quarter_hour_check("meeting_at"),
        CheckConstraint("ends_on IS NULL OR ends_on >= starts_on", name="period"),
        CheckConstraint(
            "(link_kind IS NULL) = (link_id IS NULL)", name="link_kind_and_id_together"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    title: Mapped[str] = mapped_column(String(200))
    # Who invites, e.g. a friendly club
    host: Mapped[str | None] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    starts_at: Mapped[time | None] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    # Where and when the group meets before leaving
    meeting_point: Mapped[str | None] = mapped_column(String(200))
    meeting_at: Mapped[time | None] = mapped_column(Time)
    origin: Mapped[AppointmentOrigin] = mapped_column(
        string_enum(AppointmentOrigin), default=AppointmentOrigin.OWN, server_default="own"
    )
    status: Mapped[AppointmentStatus] = mapped_column(
        string_enum(AppointmentStatus), default=AppointmentStatus.OPEN, server_default="open"
    )
    # Whether the answer to an invitation has been sent
    reply_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Conditions: fee, discount, return visit
    terms: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    # An object of another module the appointment belongs to (#596), as kind and id only like
    # ``planning_references``; so far a project of the organisation (``organisation.project``)
    link_kind: Mapped[str | None] = mapped_column(String(64))
    link_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeBirthday(Base):
    """A birthday the committee looks after: gift, serenade, who visits."""

    __tablename__ = "committee_birthdays"
    __table_args__ = (
        Index("ix_committee_birthdays_group_id_day", "group_id", "day"),
        CheckConstraint("age IS NULL OR age >= 0", name="age_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    name: Mapped[str] = mapped_column(String(200))
    day: Mapped[date] = mapped_column(Date)
    # Age that is turned, for round birthdays
    age: Mapped[int | None] = mapped_column(Integer)
    # Kind of membership: ``active``, ``supporting`` or ``honorary`` (``birthdays.MEMBER_KINDS``)
    member_kind: Mapped[str | None] = mapped_column(String(32))
    gift_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    serenade: Mapped[Serenade] = mapped_column(
        string_enum(Serenade), default=Serenade.UNKNOWN, server_default="unknown"
    )
    visitors: Mapped[str | None] = mapped_column(Text)
    done: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeDocument(Base):
    """A document, photo or link of a meeting, optionally of one of its items, in the file store.

    Built like ``PlanningAttachment``: files lie below the group in the file store and count
    towards the storage quota. Deleting an item keeps its documents in the meeting.

    ``confidential`` marks a document of the meeting itself that needs ``ausschuss.vertraulich``
    (the original minutes of a taken-over meeting, #603); a document of an item is confidential
    with its item as before, and both count.
    """

    __tablename__ = "committee_documents"
    __table_args__ = (
        Index("ix_committee_documents_meeting_id_created_at", "meeting_id", "created_at"),
        Index("ix_committee_documents_item_id", "item_id"),
        Index("ix_committee_documents_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        # A document is a file or a link, never both (#599)
        CheckConstraint(
            "(url IS NULL AND stored_name <> '') OR "
            "(url IS NOT NULL AND stored_name = '' AND size_bytes = 0 "
            "AND preview_stored_name IS NULL)",
            name="file_xor_link",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_items.id", ondelete="SET NULL")
    )
    kind: Mapped[AttachmentKind] = mapped_column(string_enum(AttachmentKind))
    title: Mapped[str | None] = mapped_column(String(200))
    # Address of a link (#599); a link has no file: stored_name is empty and the sizes are 0
    url: Mapped[str | None] = mapped_column(String(2000))
    # Name of the upload, offered again on download
    filename: Mapped[str] = mapped_column(String(255))
    # Generated names in the file store
    stored_name: Mapped[str] = mapped_column(String(64))
    preview_stored_name: Mapped[str | None] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    preview_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Checksum of the stored bytes, lets the app and the account export skip known files
    sha256: Mapped[str] = mapped_column(String(64))
    confidential: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    change_seq: Mapped[int] = _change_seq()


class CommitteeSignature(Base):
    """A signature under the minutes of a meeting (#756, #772).

    The person is a membership or a free-text name (somebody without an account). ``signed_by_id``
    is the account that signed for itself; for a person without an account the keeper of the
    minutes holds the device, ``signed_by_id`` stays empty and ``on_device_of_id`` is the account
    of the keeper, ``on_device_name`` their name ("am Gerät von …", it survives the account).
    ``drawing`` holds the SVG path of a drawn signature (path data only, see ``signing``),
    ``snapshot_sha256`` the checksum of the snapshot that was signed. A revoked signature stays
    with its reason; there is at most one valid signature per role (``other`` excepted).
    """

    __tablename__ = "committee_signatures"
    __table_args__ = (
        Index("ix_committee_signatures_meeting_id", "meeting_id"),
        Index("ix_committee_signatures_membership_id", "membership_id"),
        Index("ix_committee_signatures_signed_by_id", "signed_by_id"),
        Index("ix_committee_signatures_on_device_of_id", "on_device_of_id"),
        Index("ix_committee_signatures_meeting_version_id", "meeting_version_id"),
        Index(
            "uq_committee_signatures_valid_role",
            "meeting_id",
            "role",
            unique=True,
            postgresql_where=text("revoked_at IS NULL AND role <> 'other'"),
        ),
        _one_person("membership_id", "name"),
        CheckConstraint(
            "signed_by_id IS NULL OR on_device_of_id IS NULL", name="account_or_device"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    role: Mapped[SignatureRole] = mapped_column(string_enum(SignatureRole))
    # Text printed for the role when it is ``other``, e.g. "Kassenprüfer"
    role_label: Mapped[str | None] = mapped_column(String(200))
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    name: Mapped[str | None] = mapped_column(String(200))
    signed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    on_device_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    on_device_name: Mapped[str | None] = mapped_column(String(200))
    kind: Mapped[SignatureKind] = mapped_column(string_enum(SignatureKind))
    drawing: Mapped[str | None] = mapped_column(Text)
    snapshot_sha256: Mapped[str] = mapped_column(String(64))
    # Who signed, written once when it is given: name, membership and accounts as plain text. The
    # links above go when the person leaves or the account is deleted, these stay (#1086)
    signer_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    signer_membership_ref: Mapped[str | None] = mapped_column(String(36))
    signer_account_ref: Mapped[str | None] = mapped_column(String(36))
    device_account_ref: Mapped[str | None] = mapped_column(String(36))
    # Checksum over the fields of the signature itself (role, person, account, device, kind,
    # drawing, time, snapshot checksum), see ``signature_checksum``; ``verify`` compares it (#756)
    fields_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="")
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    # The earlier version a revoked signature belongs to (set when the minutes are reopened)
    meeting_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "committee_meeting_versions.id",
            ondelete="SET NULL",
            name="fk_committee_signatures_version_id",
        )
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeMeetingVersion(Base):
    """An earlier closed version of the minutes, kept when the minutes are reopened (#756).

    Reopening drops ``CommitteeMeeting.snapshot`` (closing writes a new one) and revokes the
    signatures. The version keeps the snapshot that was closed, so the old text and, through
    ``snapshot_sha256``, the revoked signatures given for it stay readable in the history.
    """

    __tablename__ = "committee_meeting_versions"
    __table_args__ = (
        Index("ix_committee_meeting_versions_meeting_id", "meeting_id"),
        Index("ix_committee_meeting_versions_finalised_by_id", "finalised_by_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    snapshot_sha256: Mapped[str] = mapped_column(String(64))
    finalised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalised_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # When and why the minutes were opened again
    reopened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    reopened_reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeItemLink(Base):
    """An object of another module an item refers to (#772), with its title copied.

    ``kind`` names the object as its module announces it (``organisation.project``), ``ref_id``
    is its id (a UUID, as the projects of Organisation have). There is no foreign key into the
    tables of another module; ``label`` keeps the title and ``status_snapshot`` optionally the
    state taken over at ``taken_at``.
    """

    __tablename__ = "committee_item_links"
    __table_args__ = (
        Index("ix_committee_item_links_group_id", "group_id"),
        # The way back: which items name a project (#772)
        Index("ix_committee_item_links_kind_ref_id", "kind", "ref_id"),
        UniqueConstraint("item_id", "kind", "ref_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_items.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(64))
    ref_id: Mapped[uuid.UUID] = mapped_column()
    label: Mapped[str] = mapped_column(String(200))
    status_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who linked it; the link stays when the account goes
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeDecisionLink(Base):
    """An object of another module a decision refers to (#772), so far a project of Organisation.

    Like ``CommitteeItemLink``, without a state taken over: the decision shows in the project
    under "Besprochen im Ausschuss" and the label keeps the title of the project when it was linked.
    """

    __tablename__ = "committee_decision_links"
    __table_args__ = (
        Index("ix_committee_decision_links_group_id", "group_id"),
        Index("ix_committee_decision_links_kind_ref_id", "kind", "ref_id"),
        UniqueConstraint("decision_id", "kind", "ref_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    decision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_decisions.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(64))
    ref_id: Mapped[uuid.UUID] = mapped_column()
    label: Mapped[str] = mapped_column(String(200))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeSyncDeletion(Base):
    """A committee object deleted for the offline sync of the app, with its change number.

    Kinds are those the sync delivers: ``meeting``, ``topic``, ``item``, ``decision``, ``task``,
    ``document``, ``appointment`` and ``bylaw_version`` (#800).
    An item or topic that becomes confidential leaves one too, with the decisions, tasks and
    documents of the item: the app drops what it may no longer keep.
    Rows that go with the database cascade of their parent leave no record.
    Records expire like those of ``PlanningSyncDeletion`` and raise ``groups.change_floor``.
    """

    __tablename__ = "committee_sync_deletions"
    __table_args__ = (
        Index("ix_committee_sync_deletions_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    kind: Mapped[str] = mapped_column(String(32))
    # No foreign key: the record outlives the deleted row to report it
    object_id: Mapped[uuid.UUID]
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )


class CommitteeStoredId(Base):
    """What an id in imported minutes means in this installation (#1118).

    The snapshot of closed minutes names items, topics, decisions and tasks by id, and its checksum
    covers those ids. An imported object gets a new id, the snapshot keeps the old one. Only ids
    that a snapshot of the group names have a row. ``object_id`` is ``None`` for something
    confidential that is gone: whoever may not read confidential items must not see it.
    """

    __tablename__ = "committee_stored_ids"
    __table_args__ = (Index("ix_committee_stored_ids_object_id", "object_id"),)

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    stored_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # No foreign key: it names a row of one of four tables and outlives it
    object_id: Mapped[uuid.UUID | None]


class CommitteeBylaw(Base):
    """A regulation of the club (#752): statute, rules of procedure, youth or fee regulation.

    The text lives in its versions (``CommitteeBylawVersion``); a group has at most one
    ``statute``.
    """

    __tablename__ = "committee_bylaws"
    __table_args__ = (
        Index("ix_committee_bylaws_group_id_sort", "group_id", "sort"),
        Index(
            "uq_committee_bylaws_group_id_statute",
            "group_id",
            unique=True,
            postgresql_where=text("kind = 'statute'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    kind: Mapped[BylawKind] = mapped_column(string_enum(BylawKind))
    title: Mapped[str] = mapped_column(String(200))
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeBylawVersion(Base):
    """A version of a regulation (#752): draft, adopted, in force or superseded.

    At most one draft and at most one version in force per regulation (partial unique indexes).
    ``decision_id`` names the decision that adopted it; the link is dropped with the decision.
    ``based_on_id`` is the version it was copied from.
    """

    __tablename__ = "committee_bylaw_versions"
    __table_args__ = (
        Index("ix_committee_bylaw_versions_bylaw_id", "bylaw_id"),
        Index("ix_committee_bylaw_versions_group_id", "group_id"),
        Index("ix_committee_bylaw_versions_decision_id", "decision_id"),
        Index("ix_committee_bylaw_versions_based_on_id", "based_on_id"),
        Index("ix_committee_bylaw_versions_created_by_id", "created_by_id"),
        Index("ix_committee_bylaw_versions_group_id_change_seq", "group_id", "change_seq"),
        Index(
            "uq_committee_bylaw_versions_bylaw_id_draft",
            "bylaw_id",
            unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
        Index(
            "uq_committee_bylaw_versions_bylaw_id_in_force",
            "bylaw_id",
            unique=True,
            postgresql_where=text("status = 'in_force'"),
        ),
        CheckConstraint("status = 'draft' OR adopted_on IS NOT NULL", name="adopted_has_day"),
        CheckConstraint(
            "status NOT IN ('in_force', 'superseded') OR in_force_from IS NOT NULL",
            name="in_force_has_day",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    bylaw_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_bylaws.id", ondelete="CASCADE")
    )
    group_id: Mapped[uuid.UUID] = _group_id()
    status: Mapped[BylawStatus] = mapped_column(
        string_enum(BylawStatus), default=BylawStatus.DRAFT, server_default="draft"
    )
    # Name of the version, e.g. "Fassung 2026"
    label: Mapped[str | None] = mapped_column(String(200))
    adopted_on: Mapped[date | None] = mapped_column(Date)
    # Body that adopted it, free text ("Mitgliederversammlung")
    adopted_by: Mapped[str | None] = mapped_column(String(200))
    in_force_from: Mapped[date | None] = mapped_column(Date)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_decisions.id", ondelete="SET NULL")
    )
    based_on_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_bylaw_versions.id", ondelete="SET NULL")
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Number of the offline sync (#800); only versions in force or superseded travel
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeBylawSection(Base):
    """A section ("Paragraph") of a version: number as text ("8", "8a") and heading (#752)."""

    __tablename__ = "committee_bylaw_sections"
    __table_args__ = (
        Index("ix_committee_bylaw_sections_version_id_sort", "version_id", "sort"),
        Index("ix_committee_bylaw_sections_group_id", "group_id"),
        UniqueConstraint("version_id", "number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_bylaw_versions.id", ondelete="CASCADE")
    )
    group_id: Mapped[uuid.UUID] = _group_id()
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    number: Mapped[str] = mapped_column(String(20))
    heading: Mapped[str | None] = mapped_column(String(300))


class CommitteeBylawParagraph(Base):
    """A paragraph ("Absatz") of a section: restricted Markdown, lists as Markdown lists (#752)."""

    __tablename__ = "committee_bylaw_paragraphs"
    __table_args__ = (
        Index("ix_committee_bylaw_paragraphs_section_id_sort", "section_id", "sort"),
        Index("ix_committee_bylaw_paragraphs_group_id", "group_id"),
        *search_indexes("committee_bylaw_paragraphs", BYLAW_PARAGRAPH_SEARCH_COLUMNS),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_bylaw_sections.id", ondelete="CASCADE")
    )
    group_id: Mapped[uuid.UUID] = _group_id()
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    number: Mapped[str | None] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)


class CommitteeElection(Base):
    """The result of one election of a general meeting (#755): one place of one office.

    ``seat_id`` is the seat of the predecessor the election replaces; it ends when the result is
    taken over. The candidates (``CommitteeElectionCandidate``) carry their votes, the one with
    ``elected`` is the winner. ``accepted`` is whether they accept the election (``NULL`` while
    unanswered). Taking the result over (``adopted_seat_id``, ``adopted_at``) writes the new seat
    of the line-up once.
    """

    __tablename__ = "committee_elections"
    __table_args__ = (
        Index("ix_committee_elections_meeting_id", "meeting_id"),
        Index("ix_committee_elections_office_id", "office_id"),
        Index("ix_committee_elections_seat_id", "seat_id"),
        Index("ix_committee_elections_adopted_seat_id", "adopted_seat_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    office_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_offices.id", ondelete="SET NULL")
    )
    # Name of the office as the minutes show it, kept when the office is renamed or deleted
    office_name: Mapped[str] = mapped_column(String(200))
    seat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_seats.id", ondelete="SET NULL")
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # An election to fill a place early; the new seat is a by-election seat then
    by_election: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Day the term starts; empty is the day of the meeting
    term_starts_on: Mapped[date | None] = mapped_column(Date)
    accepted: Mapped[bool | None] = mapped_column(Boolean)
    adopted_seat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("committee_seats.id", ondelete="SET NULL")
    )
    adopted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeElectionCandidate(Base):
    """A candidate of an election with the votes they got; at most one is elected."""

    __tablename__ = "committee_election_candidates"
    __table_args__ = (
        Index("ix_committee_election_candidates_election_id", "election_id"),
        Index("ix_committee_election_candidates_membership_id", "membership_id"),
        Index(
            "uq_committee_election_candidates_elected",
            "election_id",
            unique=True,
            postgresql_where=text("elected"),
        ),
        _one_person("membership_id", "name"),
        CheckConstraint("votes IS NULL OR votes >= 0", name="votes_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    election_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_elections.id", ondelete="CASCADE")
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    name: Mapped[str | None] = mapped_column(String(200))
    votes: Mapped[int | None] = mapped_column(Integer)
    elected: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeReminderSent(Base):
    """Records that a member got the reminder for a meeting (#842), so nobody gets it twice.

    The row is written (and committed) before the mail goes out, with ``sent_at`` set and
    ``attempts`` 1; the unique key makes two app instances that run the job at the same time
    agree on who sends. A failed mail sets ``sent_at`` back to ``NULL`` ("not delivered") and
    keeps the row, so the next tries are counted: at most 3 attempts, at least an hour apart.
    A crash between the commit and the send loses the mail (at most once, never twice).
    """

    __tablename__ = "committee_reminders_sent"
    __table_args__ = (
        Index("ix_committee_reminders_sent_meeting_id", "meeting_id"),
        Index("ix_committee_reminders_sent_membership_id", "membership_id"),
        UniqueConstraint("meeting_id", "membership_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_meetings.id", ondelete="CASCADE")
    )
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    # When the mail was handed over; NULL after a failed attempt (retry while attempts < 3)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Number of attempts so far, the first one included
    attempts: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Moment of the latest attempt, for the spacing of the retries
    last_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now()
    )
