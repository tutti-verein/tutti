# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync of the planning below ``/api/v1/g/{slug}/organisation/sync`` (#451).

The app keeps projects, work packages, tasks, milestones, checklists with their items, notes, the
list of documents and the shift plan (days, areas, shifts, places, duties) of a group offline, for
the day of the event, and asks only for what changed since its cursor (``sync.py``). Feedback
entries (#620) come along so the app keeps what it captured: each account gets only the entries it
wrote, the evaluation of all entries stays online; their photos come as ``documents`` naming the
entry in ``feedback_id``, entries merged into another name it in ``merged_into_id``. Cash registers
(#706) come as ``GET /organisation/cash-registers/{id}`` answers them, to whoever may see them, so
the app counts at an event without a network. The shift
plan comes as every reader of the plan sees it: names of people and placeholders, never phone,
email or notes of the card index (#541, #542); figures and overlaps the app counts itself.
Objects come as plain rows: figures the pages compute (progress,
next milestone, state of a milestone) the app computes itself from the rows it holds, so they never
go stale between two syncs. Tasks and milestones carry what they wait for in ``depends_on``.
Reading the planning (``organisation.lesen``) is enough, the module registry checks it and answers
404 while the module is off. Writing stays online with the usual routes; ticks made offline are
sent through them later, the last one wins (``docs/api/ablaeufe.md``).
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.models import ClockTime, ResponseModel
from tutti.api.sync import DeletedOut, Since, SyncPageOut, cursor_expired
from tutti.change_sync import DEFAULT_LIMIT, MAX_LIMIT, CursorExpiredError
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    FeedbackCategory,
    FeedbackImportance,
    FeedbackPhase,
    FeedbackStatus,
    Group,
    PlanningAttachment,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningDependency,
    PlanningFeedback,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTask,
    ProjectKind,
    ProjectStatus,
    ShiftDayKind,
    ShiftRoleKind,
    TaskPriority,
    TaskStatus,
)
from tutti.modules.organisation.cash import REGISTER_PARTS, visible_to
from tutti.modules.organisation.cash_api import CashRegisterOut, register_out
from tutti.modules.organisation.checklist_api import ChecklistItemOut, item_out
from tutti.modules.organisation.checklists import checker_names
from tutti.modules.organisation.document_api import DocumentOut, document_out
from tutti.modules.organisation.events import (
    CASH_REGISTER,
    CHECKLIST,
    CHECKLIST_ITEM,
    DOCUMENT,
    FEEDBACK,
    MILESTONE,
    NOTE,
    PACKAGE,
    PROJECT,
    SHIFT,
    SHIFT_AREA,
    SHIFT_ASSIGNMENT,
    SHIFT_DAY,
    SHIFT_ROLE,
    SYNC_KINDS,
    TASK,
)
from tutti.modules.organisation.feedback import change_summary
from tutti.modules.organisation.note_api import ProjectNoteOut, project_note_out
from tutti.modules.organisation.service import DependencyKind
from tutti.modules.organisation.shifts import DELETED, RoleEntry, person_names, role_entries
from tutti.modules.organisation.sync import changes_since, purge_deleted
from tutti.modules.organisation.task_api import task_fields

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class SyncProjectOut(ResponseModel):
    """A project as the app keeps it offline, without the figures the pages compute."""

    id: uuid.UUID
    name: str
    kind: ProjectKind = Field(description="`event` with event days, `project` without")
    description: str | None
    location: str | None
    starts_on: date | None = Field(description="First day of the planning")
    ends_on: date | None = Field(description="Last day of the planning")
    event_starts_on: date | None = Field(description="First day of the event, events only")
    event_ends_on: date | None = Field(description="Last day of the event, `null` for one day")
    status: ProjectStatus
    closed_on: date | None = Field(description="Day it was finished or cancelled")
    lead_membership_id: uuid.UUID | None = Field(description="Lead as member of the group")
    lead_name: str | None = Field(description="Name of the lead, member or free text")
    updated_at: datetime


class SyncPackageOut(ResponseModel):
    """A work package as the app keeps it offline, without its progress."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    position: int = Field(description="Place among the packages of the project, from 0")
    assignee_membership_id: uuid.UUID | None = Field(description="Responsible member")
    assignee_name: str | None = Field(description="Name of the responsible person, member or text")
    starts_on: date | None = Field(description="First day set by hand")
    ends_on: date | None = Field(description="Last day set by hand")


class SyncDependencyOut(ResponseModel):
    """A task or milestone of the same project that a task or milestone waits for."""

    kind: DependencyKind = Field(description="`task` or `milestone`")
    id: uuid.UUID = Field(description="Id of the task or milestone waited for")


class SyncTaskOut(ResponseModel):
    """A task as the app keeps it offline, with what it waits for.

    Without ``overdue``: it depends on the day and would go stale offline, the app derives it
    from ``status`` and ``due_on``.
    """

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for none")
    title: str
    description: str | None
    position: int = Field(description="Place among the tasks of its package, ascending")
    assignee_membership_id: uuid.UUID | None = Field(description="Responsible member")
    assignee_name: str | None = Field(description="Name of the responsible person, member or text")
    starts_on: date | None
    start_time: ClockTime | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    due_on: date | None
    due_time: ClockTime | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    status: TaskStatus
    priority: TaskPriority
    completed_at: datetime | None = Field(description="When it was done, `null` unless `done`")
    depends_on: list[SyncDependencyOut] = Field(description="Tasks and milestones it waits for")


class SyncMilestoneOut(ResponseModel):
    """A stored milestone as the app keeps it offline, with what it waits for."""

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for none")
    name: str
    due_on: date
    due_time: ClockTime | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    reached_on: date | None = Field(description="Day it was reached, `null` while open")
    depends_on: list[SyncDependencyOut] = Field(description="Tasks and milestones it waits for")


class SyncChecklistOut(ResponseModel):
    """A checklist as the app keeps it offline; its items come as entries of their own."""

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for the project")
    name: str
    position: int = Field(description="Place among the lists of the project from 0")


class SyncShiftDayOut(ResponseModel):
    """A day of the shift plan of a project (#541)."""

    id: uuid.UUID
    project_id: uuid.UUID
    day: date
    kind: ShiftDayKind = Field(description="`setup` (Aufbau), `event` or `teardown` (Abbau)")
    title: str | None


class SyncShiftAreaOut(ResponseModel):
    """An area of the shift plan, e.g. Kasse or Spülen."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    position: int = Field(description="Place in the order of the columns")
    color: str | None = Field(description="`blau`, `orange`, `gruen`, `akzent` or `null`")
    location: str | None = Field(
        None, description="Place for the info sheets (#607); `null`: the project's place"
    )
    hint: str | None = Field(None, description="Hint for the info sheets (#607)")


class SyncShiftOut(ResponseModel):
    """A shift of an area on a day; its places come as entries of their own."""

    id: uuid.UUID
    project_id: uuid.UUID
    day_id: uuid.UUID
    area_id: uuid.UUID
    starts_at: ClockTime = Field(serialization_alias="start_time")
    ends_at: ClockTime | None = Field(
        serialization_alias="end_time",
        description="End; earlier than the start means the next day, `null` with `until_close`",
    )
    until_close: bool = Field(description="Lasts „bis Schluss“")
    needed: int = Field(description="Helpers needed")
    label: str | None = Field(description="Name of the shift, e.g. `Aufbau Zelt`")
    version: int = Field(description="Version of the shift; send it back on changes, 409 if stale")


class SyncShiftAssignmentOut(ResponseModel):
    """A filled place of a shift: a person by name or a placeholder of a group, no contact data."""

    id: uuid.UUID
    shift_id: uuid.UUID
    kind: Literal["person", "placeholder", "deleted"] = Field(
        description="`person`, `placeholder` or `deleted` (person deleted from the card index)"
    )
    name: str = Field(description="Name of the person, the placeholder or `Person gelöscht`")
    person_id: uuid.UUID | None = Field(description="Person of the card index, `null` otherwise")
    membership_id: uuid.UUID | None = Field(description="Member the person is linked to")
    placeholder: str | None = Field(description="Name of the group a placeholder stands for")
    places: int = Field(description="Places held, more than 1 only for a placeholder")
    starts_at: ClockTime | None = Field(
        serialization_alias="start_time",
        description="Own start inside the shift, `null` for all of it",
    )
    ends_at: ClockTime | None = Field(
        serialization_alias="end_time", description="Own end inside the shift, `null` for all of it"
    )
    tentative: bool = Field(description="Assigned as „vorläufig“ (shown with a „?“)")


class SyncShiftRoleOut(ResponseModel):
    """A duty of a day: responsible for an area, first or last, by name only."""

    id: uuid.UUID
    project_id: uuid.UUID
    day_id: uuid.UUID
    area_id: uuid.UUID | None = Field(description="The area, `null` for the whole event")
    kind: ShiftRoleKind = Field(description="`lead` (verantwortlich), `first` or `last`")
    name: str | None = Field(
        description="Name of the person or member, `null` while only a function is named "
        "(also once the person was deleted or the member left and a function stays), "
        "`Person gelöscht` when neither is left"
    )
    person_id: uuid.UUID | None = Field(description="Person of the card index")
    membership_id: uuid.UUID | None = Field(description="Member named, or linked to the person")
    role: str | None = Field(description="Function, e.g. `Thekenchef`")


class SyncFeedbackOut(ResponseModel):
    """A feedback entry of the account syncing (#620), as the app keeps it offline.

    Without photos and merged entries: photos come as ``documents`` with ``feedback_id``, merged
    entries name their target in ``merged_into_id``.
    """

    id: uuid.UUID
    project_id: uuid.UUID
    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured the entry")
    text: str = Field(description="The entry as noted, plain text")
    category: FeedbackCategory | None
    importance: FeedbackImportance | None
    status: FeedbackStatus
    phase: FeedbackPhase | None = Field(description="`before`, `during` or `after` the event days")
    package_id: uuid.UUID | None
    task_id: uuid.UUID | None
    shift_id: uuid.UUID | None
    merged_into_id: uuid.UUID | None = Field(description="Entry this one was merged into")
    author_name: str | None
    noted_at: datetime
    applied_template_id: uuid.UUID | None = Field(description="Template changed from the entry")
    applied_at: datetime | None
    applied_change_summary: str | None = Field(
        description="What changed in the template, one line in the language of the caller"
    )
    updated_at: datetime


class OrganisationSyncOut(SyncPageOut):
    """One page of changes of the planning since a cursor."""

    projects: list[SyncProjectOut]
    packages: list[SyncPackageOut]
    tasks: list[SyncTaskOut]
    milestones: list[SyncMilestoneOut]
    checklists: list[SyncChecklistOut]
    checklist_items: list[ChecklistItemOut]
    notes: list[ProjectNoteOut]
    documents: list[DocumentOut] = Field(description="Documents and photos, files by their URL")
    shift_days: list[SyncShiftDayOut]
    shift_areas: list[SyncShiftAreaOut]
    shifts: list[SyncShiftOut]
    shift_assignments: list[SyncShiftAssignmentOut] = Field(
        description="Places of shifts, people by name only"
    )
    shift_roles: list[SyncShiftRoleOut] = Field(description="Duties of days, by name only")
    feedback: list[SyncFeedbackOut] = Field(
        description="Feedback entries the caller wrote (#620), never those of other members"
    )
    cash_registers: list[CashRegisterOut] = Field(
        description="Cash registers the caller sets up, is responsible for or counted (#706)"
    )
    deleted: list[DeletedOut] = Field(
        description="Gone since the cursor; a deleted project takes everything in it along, a "
        "deleted checklist its items; rows of the shift plan are always listed one by one. A cash "
        "register the caller may no longer see is listed here as well"
    )


def _rows[T](db: Session, group: Group, table: type[T], ids: list[uuid.UUID]) -> dict[uuid.UUID, T]:
    """Loads rows of one kind by id, restricted to the group.

    :param db: Database session.
    :param group: Group of the request.
    :param table: Model of the kind.
    :param ids: Ids listed by the sync.
    :return: Rows by id; an id the group does not have is missing.
    """
    if not ids:
        return {}
    query = select(table).where(table.id.in_(ids), table.group_id == group.id)  # type: ignore[attr-defined]
    return {row.id: row for row in db.scalars(query)}  # type: ignore[attr-defined]


def _waits_for(
    db: Session, task_ids: list[uuid.UUID], milestone_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[SyncDependencyOut]]:
    """Reads what tasks and milestones wait for, in the order the entries were made.

    :param db: Database session.
    :param task_ids: Waiting tasks, of the group of the request.
    :param milestone_ids: Waiting milestones, of the group of the request.
    :return: Entries by id of the waiting task or milestone.
    """
    if not task_ids and not milestone_ids:
        return {}
    found: dict[uuid.UUID, list[SyncDependencyOut]] = {}
    for dependency in db.scalars(
        select(PlanningDependency)
        .where(
            or_(
                PlanningDependency.task_id.in_(task_ids),
                PlanningDependency.milestone_id.in_(milestone_ids),
            )
        )
        .order_by(PlanningDependency.created_at, PlanningDependency.id)
    ):
        waiting = dependency.task_id or dependency.milestone_id
        entry = (
            SyncDependencyOut(kind=DependencyKind.TASK, id=dependency.predecessor_task_id)
            if dependency.predecessor_task_id
            else SyncDependencyOut(
                kind=DependencyKind.MILESTONE, id=dependency.predecessor_milestone_id
            )
        )
        found.setdefault(waiting, []).append(entry)
    return found


def _assignment_out(
    row: PlanningShiftAssignment, shown: tuple[str, uuid.UUID | None] | None
) -> SyncShiftAssignmentOut:
    """Writes a place of a shift with the name it shows, as the plan does.

    :param row: The assignment.
    :param shown: Name and linked member of its person, ``None`` without a person of the group.
    :return: The entry.
    """
    if row.placeholder is not None:
        kind, name, member = "placeholder", row.placeholder, None
    elif row.person_id is not None and shown is not None:
        kind, (name, member) = "person", shown
    else:
        kind, name, member = "deleted", _(DELETED), None
    return SyncShiftAssignmentOut(
        id=row.id,
        shift_id=row.shift_id,
        kind=kind,
        name=name,
        person_id=row.person_id if kind == "person" else None,
        membership_id=member,
        placeholder=row.placeholder,
        places=row.places,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        tentative=row.tentative,
    )


def _role_out(entry: RoleEntry) -> SyncShiftRoleOut:
    """Writes a duty of a day with the name it shows.

    :param entry: The duty with its name.
    :return: The entry.
    """
    role = entry.role
    name = entry.name
    if name is None and not role.role:
        # Neither person, member nor function is left, as ``RoleEntry.text`` shows it
        name = _(DELETED)
    return SyncShiftRoleOut(
        id=role.id,
        project_id=role.project_id,
        day_id=role.day_id,
        area_id=role.area_id,
        kind=role.kind,
        name=name,
        person_id=role.person_id,
        membership_id=entry.member,
        role=role.role,
    )


def _feedback_out(entry: PlanningFeedback) -> SyncFeedbackOut:
    """Writes a feedback entry for the app.

    :param entry: The entry, one of the caller's own (``sync.OWN_KINDS``).
    :return: The entry.
    """
    return SyncFeedbackOut(
        id=entry.id,
        project_id=entry.project_id,
        client_id=entry.client_id,
        text=entry.body,
        category=entry.category,
        importance=entry.importance,
        status=entry.status,
        phase=entry.phase,
        package_id=entry.package_id,
        task_id=entry.task_id,
        shift_id=entry.shift_id,
        merged_into_id=entry.merged_into_id,
        author_name=entry.author_name,
        noted_at=entry.noted_at,
        applied_template_id=entry.applied_template_id,
        applied_at=entry.applied_at,
        applied_change_summary=change_summary(entry.applied_change)
        if entry.applied_change
        else None,
        updated_at=entry.updated_at,
    )


@router.get("/sync")
def list_organisation_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Since = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> OrganisationSyncOut:
    """Lists objects of the planning changed, new or gone since the cursor, oldest change first.

    :param ctx: Group context with ``organisation.lesen``.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (objects of all kinds and deletions together).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old, damaged or
        from before a change of rights.
    """
    purge_deleted(db, ctx.group)
    db.commit()
    try:
        page = changes_since(db, ctx.group, since, limit, ctx)
    except CursorExpiredError as error:
        raise cursor_expired() from error
    loaded = {
        kind: _rows(db, ctx.group, table, page.ids(kind))
        for kind, table in SYNC_KINDS.items()
        if kind != CASH_REGISTER
    }
    # With everything in them, and asked again who may see them
    loaded[CASH_REGISTER] = {
        register.id: register
        for register in db.scalars(
            select(PlanningCashRegister)
            .where(
                PlanningCashRegister.id.in_(page.ids(CASH_REGISTER)),
                PlanningCashRegister.group_id == ctx.group.id,
                visible_to(ctx),
            )
            .options(*REGISTER_PARTS)
        )
    }
    # A row listed but gone meanwhile (deleted between listing and loading) is gone for the app
    gone = [
        (kind, object_id)
        for kind, ids in page.changed.items()
        for object_id in ids
        if object_id not in loaded[kind]
    ]

    def ordered(kind: str) -> list:
        """Lists the loaded rows of a kind in the order of the page.

        :param kind: Kind of the rows.
        :return: The rows.
        """
        return [loaded[kind][i] for i in page.ids(kind) if i in loaded[kind]]

    tasks: list[PlanningTask] = ordered(TASK)
    milestones: list[PlanningMilestone] = ordered(MILESTONE)
    items: list[PlanningChecklistItem] = ordered(CHECKLIST_ITEM)
    waits = _waits_for(db, [t.id for t in tasks], [m.id for m in milestones])
    names = checker_names(db, items)
    projects: list[PlanningProject] = ordered(PROJECT)
    packages: list[PlanningPackage] = ordered(PACKAGE)
    checklists: list[PlanningChecklist] = ordered(CHECKLIST)
    notes: list[PlanningNote] = ordered(NOTE)
    documents: list[PlanningAttachment] = ordered(DOCUMENT)
    shift_days: list[PlanningShiftDay] = ordered(SHIFT_DAY)
    shift_areas: list[PlanningShiftArea] = ordered(SHIFT_AREA)
    shift_rows: list[PlanningShift] = ordered(SHIFT)
    assignment_rows: list[PlanningShiftAssignment] = ordered(SHIFT_ASSIGNMENT)
    role_rows: list[PlanningShiftRole] = ordered(SHIFT_ROLE)
    feedback_rows: list[PlanningFeedback] = ordered(FEEDBACK)
    shown = person_names(db, ctx.group, (r.person_id for r in assignment_rows if r.person_id))
    return OrganisationSyncOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        projects=[SyncProjectOut.model_validate(p, from_attributes=True) for p in projects],
        packages=[SyncPackageOut.model_validate(p, from_attributes=True) for p in packages],
        tasks=[
            SyncTaskOut(
                **{k: v for k, v in task_fields(t).items() if k != "overdue"},
                depends_on=waits.get(t.id, []),
            )
            for t in tasks
        ],
        milestones=[
            SyncMilestoneOut(
                id=m.id,
                project_id=m.project_id,
                package_id=m.package_id,
                name=m.name,
                due_on=m.due_on,
                due_time=m.due_time,
                reached_on=m.reached_on,
                depends_on=waits.get(m.id, []),
            )
            for m in milestones
        ],
        checklists=[SyncChecklistOut.model_validate(c, from_attributes=True) for c in checklists],
        checklist_items=[item_out(item, names) for item in items],
        notes=[project_note_out(note) for note in notes],
        documents=[document_out(ctx, document) for document in documents],
        shift_days=[SyncShiftDayOut.model_validate(d, from_attributes=True) for d in shift_days],
        shift_areas=[SyncShiftAreaOut.model_validate(a, from_attributes=True) for a in shift_areas],
        shifts=[SyncShiftOut.model_validate(each, from_attributes=True) for each in shift_rows],
        shift_assignments=[
            _assignment_out(row, shown.get(row.person_id) if row.person_id else None)
            for row in assignment_rows
        ],
        shift_roles=[_role_out(entry) for entry in role_entries(db, ctx.group, role_rows)],
        feedback=[_feedback_out(entry) for entry in feedback_rows],
        cash_registers=register_out(db, ctx, ordered(CASH_REGISTER)),
        deleted=[DeletedOut(kind=kind, id=object_id) for kind, object_id in [*page.deleted, *gone]],
    )
