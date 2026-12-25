# SPDX-License-Identifier: AGPL-3.0-or-later
"""Planning of projects and events (module "Organisation", #442): projects, work packages, tasks,
milestones, the dependencies between them and checklists (#447).

A project is an event (concert, festival, trip) or a project without an event day. It has one
level of work packages; a task belongs to a package or directly to the project. Responsible
people are, as with loans, either a membership of the group or a free-text name for helpers
without an account; the name is kept as it was so a plan still reads right after a member left.
Exactly one person is responsible for a task (decision of 05.12.2026).

Dates are days (``date``). Tasks and milestones may carry a time of day besides the day, always
on a quarter of an hour (decision of 05.12.2026: opening and shift changes need it); times are
local wall-clock times of the group, like everything shown in the app (``clock.py``). A CHECK in
the database keeps them on the grid, the service checks it first with a German message.

A checklist (#447) hangs at a project, optionally at one of its work packages (decision of
05.12.2026: not at single tasks), and holds items ticked off on the day itself, e.g. a packing list
or the run of the event day. An item may name a responsible person like a task and a time of day
on the same quarter-hour grid.

Notes, documents and contacts (#449): a note (title, plain text, day, author) hangs at a project,
optionally at one of its work packages. Documents and photos hang at a project, optionally at one
of its tasks; their files lie in the file store below the group (``storage.planning_file_key``)
and count towards the storage quota. Contacts (suppliers, authorities, artists) belong to the
whole group and are linked to projects with a role; deleting a contact keeps its links without
it, so an old plan still shows that somebody delivered the drinks, but no longer who.

Templates (#448): a template holds packages, tasks, milestones, their dependencies and checklists
of a recurring event with days as offsets to the anchor day (the first event day, or the first
day of a project without one), times of day stay as they are. Responsible people are a function
in free text ("Kassier"), never a person; a project made from a template keeps the function next
to the person (``assignee_role``), so the next project can suggest the same person again. A
project is not tied to its template, it only remembers where it came from
(``origin_template_id``, ``origin_project_id``). Parts added later (shifts #541, requests #542,
lists #544) keep their share of a template in ``planning_templates.extras``.

Helpers (#542): the card index of a group (``planning_people``) holds everybody who helps or is
asked at events, members and people without an account alike, with phone, email, circle
("Aktiv", "Passiv", "Extern" from a value list of the group), where one knows them from and a
note. A person may be linked to a membership; the pages then show the member's display name. A
request (``planning_requests``) records per project and person whom one asked, who asked, the
answer and how many shifts were promised. Deleting a person anonymises their requests: the row
stays for the figures of old projects, person, note and wishes go. ``planning_settings`` holds
settings of the module per group: the number of years after which the card index suggests
deleting people nobody asked any more, and the default texts of printed sheets (#607).

Shift plan (#541): a project has days (set-up, event, tear-down) and areas ("Kasse", "Spülen");
a shift belongs to an area on a day, starts on a quarter of an hour and ends on one, on the next
day when the end lies before the start, or "bis Schluss" without a time. People of the card index
or placeholders of a group (a friendly club, without names) fill its places, possibly with a
time of their own or "vorläufig". Responsible people, first and last per area and day (or for the
whole event) are roles of a day. A shift carries a version, so two people filling the plan at
once do not overwrite each other.

Info sheets (#607): an area may name its place and a hint for the sheets. A project has at most
one ``planning_info_sheets`` row with the texts of the front, a picture (one of its photos), the
contact with the only phone number printed, and which sections show; without a row the sheets
use the default texts of the group in ``planning_settings.print_texts`` (by kind of sheet, so
further printed sheets can follow). ``planning_info_sheet_prints`` keeps per person a fingerprint
of what the last print showed, for "Seit dem letzten Druck geändert".

List to bring (#544): per project and day of the shift plan categories such as "Kuchen" or "Salat"
with the number needed, and the pledges of people (of the card index or a name in free text) with
sort, number, a hint ("glutenfrei", "für Kinder") and the mark "unsicher" (the "?" of the old
spreadsheet). Deleting a person of the card index anonymises their pledges: they keep counting.

Slips of the list to bring (#608): a group keeps slip templates (``planning_bring_slip_templates``:
heading, text with placeholders, a picture in the file store and the ingredients to tick, some
with a line for the sort). A category of the list names its template, the place and the time from
which things are handed in, and counts the numbers of its slips (``next_slip_number``). A pledge
keeps the numbers of its pieces (``slip_numbers``, one per piece), given on the first print and
never changed afterwards; blank slips for spontaneous gifts take numbers from the same counter.

Links to other modules (#453): a reservation (``planning_reservations``) keeps an object of a
reservable loan kind (an inventory item) for a period of a project, with the units of a stock;
the core refuses to issue it to others then (``tutti.loans.reservations``). A reference
(``planning_references``) names an object of another module the project uses, so far the
setlists of the score archive. Both store only kind and id, no foreign key into another module:
an object that is gone shows as such.

Feedback (#620): during an event anybody who may see the project, or who works in it, notes what
struck them as an entry of its own (``planning_feedback``): one text, captured in seconds, with
author, moment and the phase of the event (before, during, after) taken automatically. Category,
importance and a link to a work package, task or shift are optional and added later; photos are
documents of the project naming the entry (``planning_attachments.feedback_id``), seen only by the
author and the evaluators and deleted with the entry. The evaluation
gives each entry a status, merges duplicates (``merged_into_id``) and turns an entry into a change
of the template the project came from; the changed template entry keeps where it came from
(``origin``, the name of the project, shown as "aus Feedback Sommerfest 2026"). ``client_id``
makes creating an entry from the app idempotent, so an entry captured offline arrives once however
often the app retries.

Cash registers (#698): a project has registers (entrance, food, drinks), each with one or more
kinds of income. Its money is counted note by note: the change at the start, what was taken out in
between and the end. With the expenses paid out of it this gives the income of the register. Two
people confirm it, at least one of whom had no part in counting; then it is closed, its
sheet is stored as a PDF and the bookkeeping gets a proposal. Its files are ``planning_attachments``
with ``cash_register_id``. Only who holds ``organisation.kasse`` or works at a register sees it.

Drinks by consumption (#1005): the articles of a project with their prices, the deliveries, and
what went back, stayed over, was given away or broke. From that follows what should have been taken
in (``modules/organisation/drinks.py``), compared with the registers. Also behind
``organisation.kasse``.

Every table carries ``group_id``, so every row is loaded restricted to the group of the request.
``change_seq`` numbers changes for the offline sync of the app (#451, mapper events in
``modules/organisation/events.py``); a deleted object of a kind the app keeps offline leaves a
``PlanningSyncDeletion`` with a number of its own, dropped after 90 days. Rows are written through
``modules/organisation/service.py`` only.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum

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
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.accounting import Sphere, TaxKey
from tutti.models.base import Base, string_enum, utc_now
from tutti.models.inventory import AttachmentKind


def quarter_hour_check(column: str) -> CheckConstraint:
    """Builds the CHECK that keeps a time column on a quarter of an hour.

    :param column: Name of the ``time`` column.
    :return: Constraint named ``<column>_quarter_hour``; an empty value passes.
    """
    return CheckConstraint(
        f"{column} IS NULL OR (extract(minute FROM {column})::int % 15 = 0 "
        f"AND extract(second FROM {column}) = 0)",
        name=f"{column}_quarter_hour",
    )


class ProjectKind(StrEnum):
    """Whether a project leads up to an event day or is a project without one."""

    EVENT = "event"
    PROJECT = "project"


class ProjectStatus(StrEnum):
    """Where a project stands."""

    DRAFT = "draft"
    PLANNING = "planning"
    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    """Where a task stands; ``dropped`` is a task that is no longer needed."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    DROPPED = "dropped"


class TaskPriority(StrEnum):
    """How urgent a task is."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class PlanningProject(Base):
    """A project or an event of a group."""

    __tablename__ = "planning_projects"
    __table_args__ = (
        Index("ix_planning_projects_group_id_status", "group_id", "status"),
        Index("ix_planning_projects_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_planning_projects_lead_membership_id", "lead_membership_id"),
        CheckConstraint(
            "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on", name="period"
        ),
        CheckConstraint(
            "event_ends_on IS NULL OR event_starts_on IS NULL OR event_ends_on >= event_starts_on",
            name="event_period",
        ),
        CheckConstraint("origin_project_id <> id", name="origin_not_self"),
        CheckConstraint(
            "(closed_on IS NOT NULL) = (status IN ('done', 'cancelled'))", name="closed_on_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[ProjectKind] = mapped_column(string_enum(ProjectKind))
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(200))
    # Period of the planning (from the first preparation to the follow-up)
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    # Day or days of the event itself; empty for a project without one
    event_starts_on: Mapped[date | None] = mapped_column(Date)
    event_ends_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[ProjectStatus] = mapped_column(
        string_enum(ProjectStatus), default=ProjectStatus.DRAFT, server_default="draft"
    )
    # Day the project was finished or cancelled (#443); set exactly for those two statuses
    closed_on: Mapped[date | None] = mapped_column(Date)
    # Project lead: a membership or a free-text name, the name is always filled
    lead_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    lead_name: Mapped[str | None] = mapped_column(String(200))
    # Function of the lead as the template names it (#448), e.g. "Vorsitz"
    lead_role: Mapped[str | None] = mapped_column(String(200))
    # The project this one follows (#448): copied from it, or the last project of the same template
    origin_project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="SET NULL")
    )
    # Template this project was made from (#448); only the origin, changes do not flow back
    origin_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="SET NULL"), index=True
    )
    # Review after the event (#449): what went well, what to change next time. Plain text with
    # headings like the loan terms, shown again when the project is planned for next time (#448)
    review: Mapped[str | None] = mapped_column(Text)
    review_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    # Change number in the group for the offline sync of the app (#451), set by mapper events
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningPackage(Base):
    """A work package of a project; one level, tasks hang below it."""

    __tablename__ = "planning_packages"
    __table_args__ = (
        Index("ix_planning_packages_project_id_position", "project_id", "position"),
        Index("ix_planning_packages_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_planning_packages_assignee_membership_id", "assignee_membership_id"),
        CheckConstraint(
            "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on", name="period"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    assignee_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    assignee_name: Mapped[str | None] = mapped_column(String(200))
    # Function of the responsible person as the template names it (#448)
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    # Set by hand; when empty the service computes the period from the tasks of the package
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningTask(Base):
    """A task of a project, optionally inside a work package."""

    __tablename__ = "planning_tasks"
    __table_args__ = (
        Index("ix_planning_tasks_project_id", "project_id"),
        Index("ix_planning_tasks_group_id_due_on", "group_id", "due_on"),
        Index("ix_planning_tasks_assignee_membership_id", "assignee_membership_id"),
        Index("ix_planning_tasks_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint(
            "due_on IS NULL OR starts_on IS NULL OR due_on >= starts_on", name="period"
        ),
        CheckConstraint("start_time IS NULL OR starts_on IS NOT NULL", name="start_time_needs_day"),
        CheckConstraint("due_time IS NULL OR due_on IS NOT NULL", name="due_time_needs_day"),
        quarter_hour_check("start_time"),
        quarter_hour_check("due_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    # Deleting a package keeps its tasks in the project, the service decides before
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_packages.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Exactly one responsible person: a membership or a free-text name
    assignee_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    assignee_name: Mapped[str | None] = mapped_column(String(200))
    # Function of the responsible person as the template names it (#448)
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    starts_on: Mapped[date | None] = mapped_column(Date)
    # Local time of day on a quarter of an hour, only with a day
    start_time: Mapped[time | None] = mapped_column(Time)
    due_on: Mapped[date | None] = mapped_column(Date)
    due_time: Mapped[time | None] = mapped_column(Time)
    status: Mapped[TaskStatus] = mapped_column(
        string_enum(TaskStatus), default=TaskStatus.OPEN, server_default="open"
    )
    priority: Mapped[TaskPriority] = mapped_column(
        string_enum(TaskPriority), default=TaskPriority.NORMAL, server_default="normal"
    )
    # When the task was done and by whom; cleared when it is reopened
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningMilestone(Base):
    """A milestone of a project, optionally tied to a work package."""

    __tablename__ = "planning_milestones"
    __table_args__ = (
        Index("ix_planning_milestones_project_id_due_on", "project_id", "due_on"),
        Index("ix_planning_milestones_group_id_change_seq", "group_id", "change_seq"),
        quarter_hour_check("due_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_packages.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    due_on: Mapped[date] = mapped_column(Date)
    # Local time of day on a quarter of an hour, e.g. the opening of a festival
    due_time: Mapped[time | None] = mapped_column(Time)
    reached_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningDependency(Base):
    """Task or milestone B waits until task A is done or milestone A is reached (#445).

    Exactly one successor column (``task_id`` or ``milestone_id``) and exactly one predecessor
    column are filled; both ends belong to the same project, which the service checks along with
    cycles.
    """

    __tablename__ = "planning_dependencies"
    __table_args__ = (
        CheckConstraint(
            "(predecessor_task_id IS NULL) <> (predecessor_milestone_id IS NULL)",
            name="one_predecessor",
        ),
        CheckConstraint("(task_id IS NULL) <> (milestone_id IS NULL)", name="one_successor"),
        CheckConstraint("predecessor_task_id <> task_id", name="not_self"),
        CheckConstraint("predecessor_milestone_id <> milestone_id", name="milestone_not_self"),
        Index(
            "uq_planning_dependencies_task_id_predecessor_task_id",
            "task_id",
            "predecessor_task_id",
            unique=True,
            postgresql_where=text("predecessor_task_id IS NOT NULL"),
        ),
        Index(
            "uq_planning_dependencies_task_id_predecessor_milestone_id",
            "task_id",
            "predecessor_milestone_id",
            unique=True,
            postgresql_where=text("predecessor_milestone_id IS NOT NULL"),
        ),
        Index(
            "uq_planning_dependencies_milestone_id_predecessor_task_id",
            "milestone_id",
            "predecessor_task_id",
            unique=True,
            postgresql_where=text("predecessor_task_id IS NOT NULL"),
        ),
        Index(
            "uq_planning_dependencies_milestone_id_predecessor_milestone_id",
            "milestone_id",
            "predecessor_milestone_id",
            unique=True,
            postgresql_where=text("predecessor_milestone_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # The waiting end: a task or (#445) a milestone
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_tasks.id", ondelete="CASCADE"), index=True
    )
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_milestones.id", ondelete="CASCADE"), index=True
    )
    predecessor_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_tasks.id", ondelete="CASCADE"), index=True
    )
    predecessor_milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_milestones.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PlanningChecklist(Base):
    """A checklist of a project, optionally of one of its work packages (#447)."""

    __tablename__ = "planning_checklists"
    __table_args__ = (
        Index("ix_planning_checklists_project_id_position", "project_id", "position"),
        Index("ix_planning_checklists_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    # Deleting a package keeps its checklists in the project, like its tasks
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_packages.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningChecklistItem(Base):
    """One item of a checklist, ticked off with time and person (#447)."""

    __tablename__ = "planning_checklist_items"
    __table_args__ = (
        Index("ix_planning_checklist_items_checklist_id_position", "checklist_id", "position"),
        Index("ix_planning_checklist_items_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_planning_checklist_items_assignee_membership_id", "assignee_membership_id"),
        quarter_hour_check("at_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    checklist_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_checklists.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Optional responsible person: a membership or a free-text name, as with tasks
    assignee_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    assignee_name: Mapped[str | None] = mapped_column(String(200))
    # Function of the responsible person as the template names it (#448)
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    # Local time of day on a quarter of an hour, for the run of the event day
    at_time: Mapped[time | None] = mapped_column(Time)
    # When the item was ticked off and by whom; cleared when it is unticked or the list is reset
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningNote(Base):
    """A note of a project, optionally of one of its work packages (#449).

    The text is plain: blank lines separate paragraphs, a line starting with ``# `` is a heading,
    the same rules as the loan terms (``loans.terms.terms_blocks``).
    """

    __tablename__ = "planning_notes"
    __table_args__ = (
        Index("ix_planning_notes_project_id_noted_on", "project_id", "noted_on"),
        Index("ix_planning_notes_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    # Deleting a package keeps its notes in the project, like its tasks
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_packages.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    # Day the note is about, e.g. the meeting; today unless entered
    noted_on: Mapped[date] = mapped_column(Date)
    # Author as account and as name; the name stays when the account goes
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_name: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningAttachment(Base):
    """A document or photo of a project in the file store, optionally of one of its tasks (#449).

    Built like the attachments of inventory items (#203): photos are written again without
    metadata, every file gets a JPEG preview, file and preview count towards the storage quota
    (``quotas/events.py``). Deleting a task keeps its documents in the project.
    """

    __tablename__ = "planning_attachments"
    __table_args__ = (
        Index("ix_planning_attachments_project_id_created_at", "project_id", "created_at"),
        Index("ix_planning_attachments_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_tasks.id", ondelete="SET NULL"), index=True
    )
    # Feedback entry the photo belongs to (#620); such a photo is as private as the entry
    # (``documents.visible_to``) and ``delete_feedback`` deletes it with the entry, SET NULL is
    # only the safety net of a deletion past the service
    feedback_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_feedback.id", ondelete="SET NULL", use_alter=True), index=True
    )
    # Cash register the file belongs to (#698), a receipt or the signed-off count sheet; it never
    # shows among the documents (``documents.visible_to``), only on the pages of the register
    cash_register_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE", use_alter=True), index=True
    )
    kind: Mapped[AttachmentKind] = mapped_column(string_enum(AttachmentKind))
    title: Mapped[str | None] = mapped_column(String(200))
    # Name of the upload, offered again on download
    filename: Mapped[str] = mapped_column(String(255))
    # Generated names in the file store, see storage.planning_file_key
    stored_name: Mapped[str] = mapped_column(String(64))
    preview_stored_name: Mapped[str | None] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    preview_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Checksum of the stored bytes, lets the app and the account export skip known files
    sha256: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningContact(Base):
    """A contact of the group: supplier, authority, artist, drinks trade (#449).

    Kept once for the whole group and linked to projects with a role. Phone, email and note are
    personal data of third parties, only ``organisation.helfer`` sees them.
    """

    __tablename__ = "planning_contacts"
    __table_args__ = (
        Index("ix_planning_contacts_group_id_name", "group_id", "name"),
        Index("ix_planning_contacts_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    company: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(50))
    email: Mapped[str | None] = mapped_column(String(254))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningContactLink(Base):
    """A contact in a project with its role there, e.g. "Liefert Getränke" (#449).

    Deleting the contact empties ``contact_id`` and keeps the role: the link is anonymised.
    """

    __tablename__ = "planning_contact_links"
    __table_args__ = (
        Index("ix_planning_contact_links_project_id", "project_id"),
        Index("ix_planning_contact_links_contact_id", "contact_id"),
        Index("ix_planning_contact_links_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_contacts.id", ondelete="SET NULL")
    )
    role: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


# --- Templates (#448) -------------------------------------------------------------------------


def offset_period_check() -> CheckConstraint:
    """Builds the CHECK that keeps the last offset of a template entry not before its first.

    :return: Constraint named ``offset_period``; an empty offset passes.
    """
    return CheckConstraint(
        "ends_offset IS NULL OR starts_offset IS NULL OR ends_offset >= starts_offset",
        name="offset_period",
    )


class PlanningTemplate(Base):
    """A template of a recurring event or project of a group (#448).

    Offsets count days from the anchor day: the first event day, or the first day of a project
    without one. ``-42`` is six weeks before, ``2`` two days after.
    """

    __tablename__ = "planning_templates"
    __table_args__ = (
        Index("ix_planning_templates_group_id_name", "group_id", "name"),
        offset_period_check(),
        CheckConstraint("event_days IS NULL OR event_days >= 1", name="event_days_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[ProjectKind] = mapped_column(string_enum(ProjectKind))
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(200))
    # Number of event days, 1 for a one-day event; empty for a project without an event
    event_days: Mapped[int | None] = mapped_column(Integer)
    # Period of the planning around the anchor day
    starts_offset: Mapped[int | None] = mapped_column(Integer)
    ends_offset: Mapped[int | None] = mapped_column(Integer)
    # Function of the project lead in free text, e.g. "Vorsitz"
    lead_role: Mapped[str | None] = mapped_column(String(200))
    # Project the template was last saved from, the first "Vorjahr" of projects made from it
    source_project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="SET NULL", use_alter=True)
    )
    # Relative data of parts added later (#541, #542, #544), by the key of the part
    extras: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class PlanningTemplatePackage(Base):
    """A work package of a template, with the function responsible for it (#448)."""

    __tablename__ = "planning_template_packages"
    __table_args__ = (
        Index("ix_planning_template_packages_template_id_position", "template_id", "position"),
        offset_period_check(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    starts_offset: Mapped[int | None] = mapped_column(Integer)
    ends_offset: Mapped[int | None] = mapped_column(Integer)


class PlanningTemplateTask(Base):
    """A task of a template, optionally inside one of its work packages (#448)."""

    __tablename__ = "planning_template_tasks"
    __table_args__ = (
        Index("ix_planning_template_tasks_template_id_position", "template_id", "position"),
        offset_period_check(),
        CheckConstraint(
            "start_time IS NULL OR starts_offset IS NOT NULL", name="start_time_needs_day"
        ),
        CheckConstraint("due_time IS NULL OR ends_offset IS NOT NULL", name="due_time_needs_day"),
        quarter_hour_check("start_time"),
        quarter_hour_check("due_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="CASCADE")
    )
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_packages.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    # First day and due day as offsets to the anchor day, times of day as in a project
    starts_offset: Mapped[int | None] = mapped_column(Integer)
    start_time: Mapped[time | None] = mapped_column(Time)
    ends_offset: Mapped[int | None] = mapped_column(Integer)
    due_time: Mapped[time | None] = mapped_column(Time)
    priority: Mapped[TaskPriority] = mapped_column(
        string_enum(TaskPriority), default=TaskPriority.NORMAL, server_default="normal"
    )
    # Name of the project whose feedback added or changed the entry (#620), shown as its origin
    origin: Mapped[str | None] = mapped_column(String(300))


class PlanningTemplateMilestone(Base):
    """A milestone of a template (#448)."""

    __tablename__ = "planning_template_milestones"
    __table_args__ = (
        Index("ix_planning_template_milestones_template_id", "template_id"),
        quarter_hour_check("due_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="CASCADE")
    )
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_packages.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    due_offset: Mapped[int] = mapped_column(Integer)
    due_time: Mapped[time | None] = mapped_column(Time)


class PlanningTemplateDependency(Base):
    """Task or milestone B of a template waits for task or milestone A of it (#448).

    Both ends belong to the same template, which the service checks along with cycles.
    """

    __tablename__ = "planning_template_dependencies"
    __table_args__ = (
        CheckConstraint(
            "(predecessor_task_id IS NULL) <> (predecessor_milestone_id IS NULL)",
            name="one_predecessor",
        ),
        CheckConstraint("(task_id IS NULL) <> (milestone_id IS NULL)", name="one_successor"),
        Index("ix_planning_template_dependencies_template_id", "template_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="CASCADE")
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_tasks.id", ondelete="CASCADE")
    )
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_milestones.id", ondelete="CASCADE")
    )
    predecessor_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_tasks.id", ondelete="CASCADE")
    )
    predecessor_milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_milestones.id", ondelete="CASCADE")
    )


class PlanningTemplateChecklist(Base):
    """A checklist of a template, optionally of one of its work packages (#448)."""

    __tablename__ = "planning_template_checklists"
    __table_args__ = (
        Index("ix_planning_template_checklists_template_id_position", "template_id", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="CASCADE")
    )
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_template_packages.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))


class PlanningTemplateChecklistItem(Base):
    """One item of a checklist of a template, without ticks (#448)."""

    __tablename__ = "planning_template_checklist_items"
    __table_args__ = (
        Index(
            "ix_planning_template_checklist_items_checklist_id_position", "checklist_id", "position"
        ),
        quarter_hour_check("at_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    checklist_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_template_checklists.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    assignee_role: Mapped[str | None] = mapped_column(String(200))
    at_time: Mapped[time | None] = mapped_column(Time)
    # Name of the project whose feedback added the item (#620), shown as its origin
    origin: Mapped[str | None] = mapped_column(String(300))


# --- Helpers and requests (#542) --------------------------------------------------------------


class RequestStatus(StrEnum):
    """What came of asking a person to help at a project; ``open`` means nobody asked yet."""

    OPEN = "open"
    ASKED = "asked"
    YES = "yes"
    NO = "no"


class PlanningPerson(Base):
    """A person of the card index of helpers of a group (#542).

    Phone, email and note are personal data of people often without an account: only
    ``organisation.helfer`` sees them. With ``membership_id`` the person is a member of the group;
    the names are kept as they were when linked, the pages show the current display name.
    """

    __tablename__ = "planning_people"
    __table_args__ = (
        Index("ix_planning_people_group_id_last_name", "group_id", "last_name"),
        Index("ix_planning_people_group_id_change_seq", "group_id", "change_seq"),
        # The unique constraint below leads with the group, the end of a membership has only its id
        Index("ix_planning_people_membership_id", "membership_id"),
        # A member is in the card index at most once
        UniqueConstraint("group_id", "membership_id"),
        # A person of the member records is a helper of a group at most once (#721)
        UniqueConstraint(
            "group_id", "register_person_id", name="uq_planning_people_group_id_register_person_id"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    first_name: Mapped[str | None] = mapped_column(String(100))
    # The only name when a person has just one
    last_name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str | None] = mapped_column(String(50))
    email: Mapped[str | None] = mapped_column(String(254))
    # Circle from the value list of the group (``value_lists`` kind ``circle``), e.g. "Passiv"
    circle: Mapped[str | None] = mapped_column(String(200))
    # Where one knows the person from, e.g. "Feuerwehr" or "Mutter von Lena"
    affiliation: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    # Person of the member records (#721): name, phone, email and circle come from there while the
    # module is on; the values above stay as the fallback
    register_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL")
    )
    # Person of the member records whose membership this card had when it ended or when the login
    # was cut (#1152). Nothing is shown from there and several cards may name the same person: it
    # only tells whose data these are when that person asks for them or has them erased
    former_register_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL"), index=True
    )
    # Archived people stay in old projects but are no longer offered for new requests
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningRequest(Base):
    """A person asked to help at a project, with the answer (#542).

    ``person_id`` is empty once the person was deleted: the request then only counts.
    """

    __tablename__ = "planning_requests"
    __table_args__ = (
        Index("ix_planning_requests_project_id_status", "project_id", "status"),
        Index("ix_planning_requests_person_id", "person_id"),
        Index("ix_planning_requests_requested_by_membership_id", "requested_by_membership_id"),
        Index("ix_planning_requests_group_id_change_seq", "group_id", "change_seq"),
        # A person is asked once per project; anonymised rows (no person) do not collide
        UniqueConstraint("project_id", "person_id"),
        CheckConstraint("shifts IS NULL OR (shifts >= 0 AND shifts <= 99)", name="shifts_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_people.id", ondelete="SET NULL")
    )
    status: Mapped[RequestStatus] = mapped_column(
        string_enum(RequestStatus), default=RequestStatus.OPEN, server_default="open"
    )
    # Who asked: a membership, the name kept so the list still reads right after they left
    requested_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    requested_by_name: Mapped[str | None] = mapped_column(String(200))
    requested_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    # Number of shifts the person promised
    shifts: Mapped[int | None] = mapped_column(Integer)
    # Days or areas the person would like, as they said it
    wishes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningSettings(Base):
    """Settings of the organisation module for one group (#542); a missing row means defaults."""

    __tablename__ = "planning_settings"
    __table_args__ = (
        CheckConstraint(
            "helper_retention_years >= 1 AND helper_retention_years <= 20",
            name="helper_retention_years_range",
        ),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    # Years without a request after which the card index suggests deleting a person
    helper_retention_years: Mapped[int] = mapped_column(
        Integer, default=3, server_default=text("3")
    )
    # Default texts of printed sheets by kind (#607 ``info_sheet``, later #608), see
    # ``modules/organisation/print_templates.py``; a missing kind means the built-in texts
    print_texts: Mapped[dict[str, object]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ShiftDayKind(StrEnum):
    """What happens on a day of the shift plan (#541)."""

    SETUP = "setup"
    EVENT = "event"
    TEARDOWN = "teardown"


class ShiftRoleKind(StrEnum):
    """A duty of a day besides the shifts (#541): responsible for an area, first or last there.

    ``first`` opens up, ``last`` leaves last and locks up; without an area they hold for the
    whole event (e.g. a member of the board).
    """

    LEAD = "lead"
    FIRST = "first"
    LAST = "last"


class PlanningShiftDay(Base):
    """A day of the shift plan of a project (#541): set-up, event day or tear-down.

    Set-up and tear-down days lie before and after the event; a title says what happens
    ("Schilder aufstellen"). A project has each day at most once.
    """

    __tablename__ = "planning_shift_days"
    __table_args__ = (
        UniqueConstraint("project_id", "day"),
        Index("ix_planning_shift_days_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    day: Mapped[date] = mapped_column(Date)
    kind: Mapped[ShiftDayKind] = mapped_column(
        string_enum(ShiftDayKind), default=ShiftDayKind.EVENT, server_default="event"
    )
    title: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningShiftArea(Base):
    """An area of the shift plan (#541), e.g. "Kasse", "Getränke" or a special duty "Spülen".

    An area holds on every day it has shifts. ``color`` is one of the keys of
    ``shifts.AREA_COLORS``, drawn with the colour tokens of the app, never a free colour.
    """

    __tablename__ = "planning_shift_areas"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        Index("ix_planning_shift_areas_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    color: Mapped[str | None] = mapped_column(String(16))
    # Where the helpers of the area go and what they should know (#607), printed on their info
    # sheet; without a place the sheet names the place of the project
    location: Mapped[str | None] = mapped_column(String(200))
    hint: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningShift(Base):
    """A shift of an area on a day of the shift plan (#541) with the number of helpers needed.

    Start and end lie on a quarter of an hour; an end at or before the start lies on the next
    day. ``until_close`` is "bis Schluss", an end without a time (decision of 05.12.2026).
    ``version`` counts every change of the shift and its assignments: whoever assigns sends the
    version they saw, so two people filling the plan at once do not overwrite each other.
    """

    __tablename__ = "planning_shifts"
    __table_args__ = (
        Index("ix_planning_shifts_day_id_area_id", "day_id", "area_id"),
        Index("ix_planning_shifts_project_id", "project_id"),
        Index("ix_planning_shifts_group_id_change_seq", "group_id", "change_seq"),
        quarter_hour_check("starts_at"),
        quarter_hour_check("ends_at"),
        CheckConstraint("needed >= 1 AND needed <= 99", name="needed_range"),
        CheckConstraint("until_close = (ends_at IS NULL)", name="end_or_until_close"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    area_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_shift_areas.id", ondelete="CASCADE")
    )
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_shift_days.id", ondelete="CASCADE")
    )
    starts_at: Mapped[time] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    until_close: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    needed: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # What the shift is when it is more than its area, e.g. "Nachtwache"
    label: Mapped[str | None] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningShiftAssignment(Base):
    """A place of a shift filled (#541): a person of the card index or a placeholder.

    A person may have a time of their own inside the shift and be "vorläufig" (the "?" behind a
    name in the old spreadsheet). A placeholder stands for a group without names, e.g. a friendly
    club, with the number of places it fills. Deleting the person anonymises the row: neither
    person nor placeholder, it still fills its place.
    """

    __tablename__ = "planning_shift_assignments"
    __table_args__ = (
        Index("ix_planning_shift_assignments_person_id", "person_id"),
        Index("ix_planning_shift_assignments_group_id_change_seq", "group_id", "change_seq"),
        # A person is in a shift at most once; anonymised rows and placeholders do not collide
        UniqueConstraint("shift_id", "person_id"),
        quarter_hour_check("starts_at"),
        quarter_hour_check("ends_at"),
        CheckConstraint("places >= 1 AND places <= 99", name="places_range"),
        CheckConstraint("person_id IS NULL OR placeholder IS NULL", name="person_or_placeholder"),
        CheckConstraint("places = 1 OR placeholder IS NOT NULL", name="places_of_placeholder"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    shift_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_shifts.id", ondelete="CASCADE")
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_people.id", ondelete="SET NULL")
    )
    # Name of a group filling places without names, e.g. "Brassband Musterhausen"
    placeholder: Mapped[str | None] = mapped_column(String(200))
    places: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Time of the person's own inside the shift, both empty for the whole shift
    starts_at: Mapped[time | None] = mapped_column(Time)
    ends_at: Mapped[time | None] = mapped_column(Time)
    tentative: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningShiftRole(Base):
    """A duty of a day of the shift plan (#541): responsible for an area, first or last.

    The person is one of the card index or a member of the group, or nobody yet: ``role`` names
    the function in free text ("Thekenchef", "Vorstand"), the part templates keep. Without an
    area a first or last holds for the whole event; a responsible person always has an area.
    """

    __tablename__ = "planning_shift_roles"
    __table_args__ = (
        Index("ix_planning_shift_roles_day_id", "day_id"),
        Index("ix_planning_shift_roles_person_id", "person_id"),
        Index("ix_planning_shift_roles_membership_id", "membership_id"),
        Index("ix_planning_shift_roles_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("kind <> 'lead' OR area_id IS NOT NULL", name="lead_has_area"),
        CheckConstraint("person_id IS NULL OR membership_id IS NULL", name="one_person"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_shift_days.id", ondelete="CASCADE")
    )
    area_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_shift_areas.id", ondelete="CASCADE")
    )
    kind: Mapped[ShiftRoleKind] = mapped_column(
        string_enum(ShiftRoleKind), default=ShiftRoleKind.LEAD, server_default="lead"
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_people.id", ondelete="SET NULL")
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    role: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningInfoSheet(Base):
    """The info sheet of a project (#607): texts, picture, contact and sections for the helpers.

    Every person of the shift plan gets a sheet with these texts and their own duties. Without a
    row the project uses the default texts of the group (``PlanningSettings.print_texts``). The
    phone number is the one somebody enters here as contact for questions, never one of the card
    index; it comes along when a project is copied, never into a template. An empty text leaves
    its section out.
    """

    __tablename__ = "planning_info_sheets"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    # Motto and thanks at the top of the front, with placeholders such as {vorname}
    intro: Mapped[str | None] = mapped_column(Text)
    # "Zum Einteilungsplan": find a stand-in when one cannot come, help wherever needed
    plan_note: Mapped[str | None] = mapped_column(Text)
    # Hints for set-up, tear-down and food
    work_note: Mapped[str | None] = mapped_column(Text)
    # Thanks and sender at the bottom of the front
    closing: Mapped[str | None] = mapped_column(Text)
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_phone: Mapped[str | None] = mapped_column(String(50))
    # A photo of the project's documents (#449), e.g. the logo of the festival
    image_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_attachments.id", ondelete="SET NULL")
    )
    show_setup_days: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    show_team: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    show_pledges: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    show_tentative: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class PlanningInfoSheetPrint(Base):
    """What the info sheet of one person showed when it was last printed (#607).

    ``person_key`` is ``p:<id>`` for a person of the card index, ``m:<id>`` for a member named
    only as a duty; no foreign key, a row of a person deleted since is simply never asked for.
    ``fingerprint`` is a hash of the content, so "Seit dem letzten Druck geändert" compares it
    with the sheet as it would be printed now.
    """

    __tablename__ = "planning_info_sheet_prints"
    __table_args__ = (UniqueConstraint("project_id", "person_key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    person_key: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    printed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PlanningBringSlipTemplate(Base):
    """A template of the slips handed out with the list to bring (#608), e.g. "Kuchen".

    The front shows ``title``, the picture and ``body`` with placeholders such as ``{vorname}``
    or ``{ort}``; the back the number, the person, the sort and ``ingredients`` to tick, a list
    of ``{"name": str, "variety": bool}`` where ``variety`` adds a line "Sorte". The picture is a
    PNG, JPEG or WebP in the file store below the group (``image_name``), drawn by Tutti for the
    example or uploaded by the club. What people tick on a slip is never stored in Tutti, the
    slip lies with the cake (decision of 08.12.2026).
    """

    __tablename__ = "planning_bring_slip_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    # Name in the lists, e.g. "Kuchen"
    name: Mapped[str] = mapped_column(String(200))
    # Heading on the front, e.g. "Kuchenspende"
    title: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    # File name of the picture below ``storage.slip_template_prefix``
    image_name: Mapped[str | None] = mapped_column(String(200))
    ingredients: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class PlanningBringCategory(Base):
    """A category of the list to bring on a day of a project (#544), e.g. "Kuchen" or "Salat".

    ``needed`` is the number of pieces (cakes, bowls) the day needs; 0 means "no target", the
    pledges still count. A day has each name at most once. For the slips (#608) a category names
    its template, where and from when things are handed in, and the number the next slip gets:
    numbers run per category, which belongs to one day.
    """

    __tablename__ = "planning_bring_categories"
    __table_args__ = (
        UniqueConstraint("day_id", "name"),
        Index("ix_planning_bring_categories_project_id", "project_id"),
        Index("ix_planning_bring_categories_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("needed >= 0 AND needed <= 999", name="needed_range"),
        CheckConstraint("next_slip_number >= 1", name="next_slip_number_positive"),
        quarter_hour_check("drop_off_from"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_shift_days.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    needed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Template of the slips (#608); deleting the template leaves the category without one
    slip_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_bring_slip_templates.id", ondelete="SET NULL"), index=True
    )
    # Where things are handed in, e.g. "Kaffee- und Kuchenstand", and from what time
    drop_off_place: Mapped[str | None] = mapped_column(String(200))
    drop_off_from: Mapped[time | None] = mapped_column(Time)
    # Number the next slip of the category gets; pledges and blank slips draw from it
    next_slip_number: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningBringPledge(Base):
    """A pledge of the list to bring (#544): who brings what and how many.

    The person is one of the card index or a name in free text (somebody not in the index);
    both empty means the person was deleted from the card index, the pledge still counts.
    ``tentative`` is "unsicher", counted apart from the firm pledges.
    """

    __tablename__ = "planning_bring_pledges"
    __table_args__ = (
        Index("ix_planning_bring_pledges_category_id", "category_id"),
        Index("ix_planning_bring_pledges_person_id", "person_id"),
        Index("ix_planning_bring_pledges_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("quantity >= 1 AND quantity <= 99", name="quantity_range"),
        CheckConstraint("person_id IS NULL OR name IS NULL", name="person_or_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    category_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_bring_categories.id", ondelete="CASCADE")
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_people.id", ondelete="SET NULL")
    )
    # Name of somebody not in the card index
    name: Mapped[str | None] = mapped_column(String(200))
    # What is brought, e.g. "Käsekuchen" or "Nudelsalat"
    variety: Mapped[str | None] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Hint for the counter, e.g. "glutenfrei", "laktosefrei" or "für Kinder"
    hint: Mapped[str | None] = mapped_column(String(200))
    tentative: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Numbers of the slips of its pieces (#608), given on the first print and kept from then on
    slip_numbers: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), default=list, server_default=text("'{}'::integer[]")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningReservation(Base):
    """An object of another module reserved for a period of a project (#453), e.g. a tent.

    ``kind`` is the loan kind of the object (``inventar.item``), ``object_id`` its id in that
    module, without a foreign key (modules do not reach into each other's tables). ``quantity``
    is 1 for a single object, the units needed for a stock.
    """

    __tablename__ = "planning_reservations"
    __table_args__ = (
        Index("ix_planning_reservations_project_id", "project_id"),
        Index("ix_planning_reservations_kind_object_id", "kind", "object_id"),
        Index("ix_planning_reservations_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("quantity >= 1 AND quantity <= 9999", name="quantity_range"),
        CheckConstraint("ends_on >= starts_on", name="period_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID]
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class PlanningReference(Base):
    """An object of another module a project uses (#453), so far a setlist of the score archive.

    Like a reservation it stores kind (``noten.setlist``) and id only; a project names each
    object once.
    """

    __tablename__ = "planning_references"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", "object_id"),
        Index("ix_planning_references_kind_object_id", "kind", "object_id"),
        Index("ix_planning_references_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


# --- Feedback (#620) --------------------------------------------------------------------------


class FeedbackCategory(StrEnum):
    """Fixed categories of a feedback entry (decision of 08.12.2026), ``other`` for the rest."""

    SETUP = "setup"
    TECHNOLOGY = "technology"
    CATERING = "catering"
    STAFF = "staff"
    PROCESS = "process"
    OTHER = "other"


class FeedbackStatus(StrEnum):
    """Where the evaluation of a feedback entry stands."""

    NEW = "new"
    ADOPT = "adopt"
    LATER = "later"
    REJECTED = "rejected"
    DONE = "done"


class FeedbackPhase(StrEnum):
    """When an entry was noted, relative to the event days of its project."""

    BEFORE = "before"
    DURING = "during"
    AFTER = "after"


class FeedbackImportance(StrEnum):
    """How much an entry matters, set by its author or during the evaluation."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class PlanningFeedback(Base):
    """A feedback entry of a project (#620): one text noted during an event, evaluated later.

    The author is always stored (decision of 08.12.2026: no anonymous entries), as account and as
    name; the name stays when the account goes. ``client_id`` is chosen by the app for an entry
    captured offline and makes its creation idempotent within the group.
    """

    __tablename__ = "planning_feedback"
    __table_args__ = (
        Index("ix_planning_feedback_project_id_noted_at", "project_id", "noted_at"),
        Index("ix_planning_feedback_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_planning_feedback_author_id", "author_id"),
        UniqueConstraint("group_id", "client_id", name="uq_planning_feedback_group_id_client_id"),
        CheckConstraint("merged_into_id <> id", name="merged_not_self"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    # Id the app chose for an entry captured offline; a second create with it returns the entry
    client_id: Mapped[uuid.UUID | None] = mapped_column()
    # The entry as noted, plain text
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[FeedbackCategory | None] = mapped_column(string_enum(FeedbackCategory))
    importance: Mapped[FeedbackImportance | None] = mapped_column(string_enum(FeedbackImportance))
    status: Mapped[FeedbackStatus] = mapped_column(
        string_enum(FeedbackStatus), default=FeedbackStatus.NEW, server_default="new"
    )
    # Phase of the event when it was noted, empty for a project without event days
    phase: Mapped[FeedbackPhase | None] = mapped_column(string_enum(FeedbackPhase))
    # Optional links inside the same project; deleting the target keeps the entry
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_packages.id", ondelete="SET NULL"), index=True
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_tasks.id", ondelete="SET NULL"), index=True
    )
    shift_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_shifts.id", ondelete="SET NULL"), index=True
    )
    # Entry this one was merged into; deleting that entry shows this one again
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_feedback.id", ondelete="SET NULL"), index=True
    )
    # Author as account and as name; the name stays when the account goes
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_name: Mapped[str | None] = mapped_column(String(200))
    # When it was noted: the moment of saving, or the moment the app captured it offline
    noted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # The change of a template made from it, so the list shows where it went
    applied_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_templates.id", ondelete="SET NULL"), index=True
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # What changed, as raw values (kind, title, offsets, checklist), shown in the viewer's language
    applied_change: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class CashRegisterStatus(StrEnum):
    """State of a cash register of an event (#698)."""

    # Counts, expenses and the split may still change
    OPEN = "open"
    # Confirmed by two people, the values are fixed
    CLOSED = "closed"


class CashCountKind(StrEnum):
    """What a count of a cash register stands for (#698)."""

    # Change put into the register before it opens
    FLOAT = "float"
    # Money taken out in between, so that not too much lies in the register
    SKIM = "skim"
    # What lies in the register at the end
    FINAL = "final"


class PlanningCashRegister(Base):
    """A cash register of an event (#698): entrance, food, drinks.

    Ledger account, tax area and tax key of its lines and the money account are suggestions for the
    bookkeeping of the club (``AccountingSource``); without the bookkeeping they stay empty.
    ``version`` grows with every change, so nobody confirms figures they have not seen.
    ``protocol_id`` is the PDF of the count the bookkeeping gets as its receipt.
    """

    __tablename__ = "planning_cash_registers"
    __table_args__ = (
        Index("ix_planning_cash_registers_group_id_change_seq", "group_id", "change_seq"),
        Index("ix_planning_cash_registers_project_id_position", "project_id", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Area of the shift plan ("Essensstand"), optional
    area_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_shift_areas.id", ondelete="SET NULL"), index=True
    )
    money_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_money_accounts.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[CashRegisterStatus] = mapped_column(
        string_enum(CashRegisterStatus),
        default=CashRegisterStatus.OPEN,
        server_default="open",
    )
    # What the split of the income rests on ("Strichliste am Stand"), printed on the sheet
    split_basis: Mapped[str | None] = mapped_column(String(300))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    protocol_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_attachments.id", ondelete="SET NULL"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Change number in the group for the sync of the app (#706), set by mapper events. Lines,
    # counts, expenses and people travel with the register, a change of them raises ``version``
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    lines: Mapped[list["PlanningCashLine"]] = relationship(
        order_by="PlanningCashLine.position", cascade="all, delete-orphan", passive_deletes=True
    )
    counts: Mapped[list["PlanningCashCount"]] = relationship(
        order_by="PlanningCashCount.counted_at, PlanningCashCount.created_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    expenses: Mapped[list["PlanningCashExpense"]] = relationship(
        order_by="PlanningCashExpense.created_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    people: Mapped[list["PlanningCashPerson"]] = relationship(
        order_by="PlanningCashPerson.position", cascade="all, delete-orphan", passive_deletes=True
    )
    confirmations: Mapped[list["PlanningCashConfirmation"]] = relationship(
        order_by="PlanningCashConfirmation.confirmed_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class PlanningCashLine(Base):
    """A kind of income of a register, e.g. food and drinks with different tax (#698).

    ``amount`` is its share of the income, entered when the register is closed; a single line gets
    the whole income without anybody splitting it.
    """

    __tablename__ = "planning_cash_lines"
    __table_args__ = (
        Index("ix_planning_cash_lines_register_id_position", "register_id", "position"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    register_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(100))
    ledger_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id", ondelete="SET NULL"), index=True
    )
    sphere: Mapped[Sphere | None] = mapped_column(string_enum(Sphere))
    tax_key: Mapped[TaxKey | None] = mapped_column(string_enum(TaxKey))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))


class PlanningCashCount(Base):
    """One count of a register: the change at the start, money taken out or the end (#698).

    ``pieces`` holds how many of each note and coin were there, by their value in cents; it is
    empty when only the sum was entered. The people who counted are ``PlanningCashPerson`` rows.
    """

    __tablename__ = "planning_cash_counts"
    __table_args__ = (
        Index("ix_planning_cash_counts_register_id_counted_at", "register_id", "counted_at"),
        # Money may be taken out several times, the start and the end exist once
        Index(
            "uq_planning_cash_counts_register_id_kind",
            "register_id",
            "kind",
            unique=True,
            postgresql_where=text("kind <> 'skim'"),
        ),
        UniqueConstraint(
            "register_id", "client_id", name="uq_planning_cash_counts_register_id_client_id"
        ),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    register_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE")
    )
    # Id the app chose for a count made offline; sending it again changes nothing (#706)
    client_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[CashCountKind] = mapped_column(string_enum(CashCountKind))
    pieces: Mapped[dict[str, int]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    counted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(300))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    people: Mapped[list["PlanningCashPerson"]] = relationship(
        order_by="PlanningCashPerson.position", cascade="all, delete-orphan", passive_deletes=True
    )


class PlanningCashExpense(Base):
    """Something paid out of a register, e.g. ice for the bar (#698)."""

    __tablename__ = "planning_cash_expenses"
    __table_args__ = (
        Index("ix_planning_cash_expenses_register_id_created_at", "register_id", "created_at"),
        UniqueConstraint(
            "register_id", "client_id", name="uq_planning_cash_expenses_register_id_client_id"
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    register_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE")
    )
    # As at the counts
    client_id: Mapped[uuid.UUID | None] = mapped_column()
    text: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # Photo or PDF of the receipt
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_attachments.id", ondelete="SET NULL"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class PlanningCashPerson(Base):
    """Somebody responsible for a register or somebody who counted it (#698).

    A member or, for a helper without an account, only a name; the name stays when the member
    leaves the group.
    """

    __tablename__ = "planning_cash_people"
    __table_args__ = (
        # Exactly one of the two: the register somebody is responsible for or the count
        CheckConstraint("(register_id IS NULL) <> (count_id IS NULL)", name="one_parent"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    register_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE"), index=True
    )
    count_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_cash_counts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))


class PlanningCashConfirmation(Base):
    """A member confirms the figures of a register in the app (#698), at most once each."""

    __tablename__ = "planning_cash_confirmations"
    __table_args__ = (
        UniqueConstraint(
            "register_id", "user_id", name="uq_planning_cash_confirmations_register_id_user_id"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    register_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    # Whether they counted the money or entered or corrected a count (#1126); at least one of the
    # two must not have
    counted: Mapped[bool] = mapped_column(Boolean)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PlanningSyncDeletion(Base):
    """A planning object deleted for the offline sync of the app (#451), with its change number.

    Kinds are those the sync delivers (``modules/organisation/sync.py``): ``project``, ``package``,
    ``task``, ``milestone``, ``checklist``, ``checklist_item``, ``note``, ``document``, the rows
    of the shift plan and ``feedback`` (#620). Rows
    that go with the database cascade of their parent (the tasks of a deleted project, the items
    of a deleted checklist) leave no record: the app drops the contents of a deleted parent itself.
    Records expire after ``change_sync.CHANGES_RETENTION`` and raise ``groups.change_floor``.
    """

    __tablename__ = "planning_sync_deletions"
    __table_args__ = (
        Index("ix_planning_sync_deletions_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    # No foreign key: the record outlives the deleted row to report it
    object_id: Mapped[uuid.UUID]
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )


class DrinkContainer(StrEnum):
    """What the supplier delivers a drink in (#1005)."""

    KEG = "keg"
    CRATE = "crate"
    BOTTLE = "bottle"


class PlanningDrinkArticle(Base):
    """A drink sold at an event, with what is left of it at the end (#1005).

    ``portions`` is what one container gives (a keg of 50 litres 125 glasses of 0.4 litres); the
    price is per portion, purchase price and deposit are per container. Whole containers go back
    to the supplier (``returned``), everything else is counted in portions. The money is compared
    with a cash register, one of its kinds of income (``line_id``) or an area of the shift plan.
    """

    __tablename__ = "planning_drink_articles"
    __table_args__ = (
        Index("ix_planning_drink_articles_project_id_position", "project_id", "position"),
        CheckConstraint("portions > 0", name="portions_positive"),
        CheckConstraint(
            "price >= 0 AND purchase_price >= 0 AND deposit >= 0", name="prices_not_negative"
        ),
        CheckConstraint(
            "returned >= 0 AND leftover >= 0 AND free >= 0 AND broken >= 0",
            name="quantities_not_negative",
        ),
        CheckConstraint("register_id IS NULL OR area_id IS NULL", name="one_target"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    name: Mapped[str] = mapped_column(String(100))
    container: Mapped[DrinkContainer] = mapped_column(string_enum(DrinkContainer))
    portions: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    deposit: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    register_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_cash_registers.id", ondelete="SET NULL"), index=True
    )
    # One kind of income of that register, when it sells more than drinks
    line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_cash_lines.id", ondelete="SET NULL"), index=True
    )
    area_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_shift_areas.id", ondelete="SET NULL"), index=True
    )
    # Full containers that went back
    returned: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # In portions: left in opened containers, given away, and broken or spilled
    leftover: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal(0), server_default=text("0")
    )
    free: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal(0), server_default=text("0")
    )
    broken: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal(0), server_default=text("0")
    )
    # Grows with every change, so nobody overwrites what somebody else counted meanwhile
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class PlanningDrinkDelivery(Base):
    """A delivery of drinks to an event, usually one delivery note (#1005)."""

    __tablename__ = "planning_drink_deliveries"
    __table_args__ = (
        Index("ix_planning_drink_deliveries_project_id_delivered_on", "project_id", "delivered_on"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="CASCADE")
    )
    delivered_on: Mapped[date] = mapped_column(Date)
    # Supplier, number of the delivery note
    note: Mapped[str | None] = mapped_column(String(300))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    items: Mapped[list["PlanningDrinkDeliveryItem"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class PlanningDrinkDeliveryItem(Base):
    """How many containers of a drink came with a delivery (#1005)."""

    __tablename__ = "planning_drink_delivery_items"
    __table_args__ = (
        UniqueConstraint(
            "delivery_id",
            "article_id",
            name="uq_planning_drink_delivery_items_delivery_id_article_id",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    delivery_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_drink_deliveries.id", ondelete="CASCADE")
    )
    article_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("planning_drink_articles.id", ondelete="CASCADE"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer)
