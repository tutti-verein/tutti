# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the shift plan of a project (#541).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/projects/{project_id}/shift-plan`` the whole plan: days, areas, shifts with the people
  and placeholders assigned, duties (responsible people, first, last) and the figures in total,
  per day and per area. ``GET …/projects/{project_id}/shift-plan/people`` every person of the plan
  with their shifts and duties and the overlaps, also with other projects of the group (#1182).
  ``GET …/projects/{project_id}/shift-plan/elsewhere`` the shifts of named people in the other open
  projects on the days of the plan, to warn before somebody is assigned (#1257).
  ``GET …/projects/{project_id}/shift-plan.pdf`` the plan as PDF in the print design of the group
  (#606, ``day`` and ``paper`` like the page), for the apps to share and print; ``marks``
  (``gaps``, ``unasked``, ``both``) marks shifts with places missing and people
  not asked yet like the working copy of the page (#614).
- ``POST …/projects/{project_id}/shift-days``, ``PATCH|DELETE …/shift-days/{shift_day_id}`` days,
  ``POST …/projects/{project_id}/shift-areas``, ``PATCH|DELETE …/shift-areas/{shift_area_id}``
  areas, ``POST …/projects/{project_id}/shift-plan/shifts``, ``GET|PATCH|DELETE
  …/shifts/{shift_id}`` shifts, ``POST …/shifts/{shift_id}/assignments`` and ``PATCH|DELETE
  …/shift-assignments/{shift_assignment_id}`` places, ``POST …/projects/{project_id}/shift-roles``
  and ``DELETE …/shift-roles/{shift_role_id}`` duties.

Reading needs only the read permission of the module (checked by the registry): the plan holds
names, never phone numbers. Every change needs ``organisation.schichten``. A shift carries a
``version``; changing it or its places with an older version answers 409 with the message, so two
organisers filling the same shift do not overwrite each other. Leaving ``version`` out skips the
check. A row of another group answers 404, a value that breaks a rule 422.
"""

import uuid
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import ClockTime, Omittable, OptionalText, RequestModel, ResponseModel, Shown
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.models import (
    Group,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    ShiftDayKind,
    ShiftRoleKind,
)
from tutti.modules.organisation.access import ApiOrganisationShiftsAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shift_pdf import (
    ShiftMarks,
    pdf_file_name,
    plan_marks,
    shift_plan_document,
)
from tutti.modules.organisation.shifts import (
    AREA_COLORS,
    MAX_HINT,
    MAX_NAME,
    MAX_NEEDED,
    MAX_PLACES,
    AreaValues,
    AssignmentValues,
    DayValues,
    Duty,
    Figures,
    RoleEntry,
    RoleValues,
    ShiftValues,
    ShiftView,
    add_assignment,
    area_in_group,
    assignment_in_group,
    create_area,
    create_day,
    create_role,
    create_shift,
    day_in_group,
    delete_area,
    delete_day,
    delete_role,
    delete_shift,
    plan_people,
    remove_assignment,
    role_in_group,
    shift_in_group,
    shift_plan,
    shift_view,
    shifts_elsewhere,
    summary_of,
    update_area,
    update_assignment,
    update_day,
    update_shift,
)
from tutti.modules.organisation.timeline_pdf import Paper
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

# Most people one look at the other projects takes; the ids stand in the address
MAX_LOOKED_UP = 100


# --- Models ------------------------------------------------------------------------------------


class ShiftFiguresOut(ResponseModel):
    """Places counted."""

    needed: int = Field(description="Places needed")
    firm: int = Field(description="Places filled by people assigned firmly")
    tentative: int = Field(description="Places filled by people assigned as „vorläufig“")
    placeholders: int = Field(description="Places held by placeholders of a group")
    open: int = Field(description="Places still free")
    over: int = Field(description="Places filled beyond what is needed")
    shifts: int = Field(description="Number of shifts counted")


class ShiftDayOut(ResponseModel):
    """A day of the plan."""

    id: uuid.UUID
    day: date
    kind: ShiftDayKind = Field(description="`setup` (Aufbau), `event` or `teardown` (Abbau)")
    title: str | None


class ShiftAreaOut(ResponseModel):
    """An area of the plan, e.g. Kasse or Spülen."""

    id: uuid.UUID
    name: str
    position: int = Field(description="Place in the order of the columns")
    color: str | None = Field(description="`blau`, `orange`, `gruen`, `akzent` or `null`")
    location: str | None = Field(
        description="Place for the info sheets (#607), `null` for the place of the project"
    )
    hint: str | None = Field(description="Hint for the info sheets, e.g. „Eingang über den Hof“")


class ShiftAssignmentOut(ResponseModel):
    """A filled place: a person of the card index or a placeholder of a group."""

    id: uuid.UUID
    person_id: uuid.UUID | None = Field(
        description="Person of the card index, `null` for a placeholder or a person deleted since"
    )
    name: str = Field(description="Name of the person, the placeholder or `Person gelöscht`")
    kind: Literal["person", "placeholder", "deleted"] = Field(
        description="`person`, `placeholder` or `deleted`"
    )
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


class ShiftOut(ResponseModel):
    """A shift of an area on a day, with its places."""

    id: uuid.UUID
    day_id: uuid.UUID
    area_id: uuid.UUID
    starts_at: ClockTime = Field(serialization_alias="start_time")
    ends_at: ClockTime | None = Field(
        serialization_alias="end_time",
        description="End; earlier than the start means the next day, `null` with `until_close`",
    )
    until_close: bool = Field(description="Lasts „bis Schluss“")
    needed: int
    label: str | None = Field(description="Name of the shift, e.g. `Aufbau Zelt`")
    version: int = Field(description="Send back on changes; another one answers 409")
    assignments: list[ShiftAssignmentOut]
    figures: ShiftFiguresOut


class ShiftRoleOut(ResponseModel):
    """A duty of a day: responsible for an area, first or last."""

    id: uuid.UUID
    day_id: uuid.UUID
    area_id: uuid.UUID | None = Field(description="The area, `null` for the whole event")
    kind: ShiftRoleKind = Field(description="`lead` (verantwortlich), `first` or `last`")
    person_id: uuid.UUID | None
    membership_id: uuid.UUID | None
    name: str | None = Field(description="Name of the person or member, `null` while open")
    role: str | None = Field(description="Function, e.g. `Thekenchef`")


class ShiftSummaryOut(ResponseModel):
    """Figures of the plan in total, per day and per area."""

    total: ShiftFiguresOut
    by_day: dict[uuid.UUID, ShiftFiguresOut] = Field(description="Figures by id of the day")
    by_area: dict[uuid.UUID, ShiftFiguresOut] = Field(description="Figures by id of the area")


class ShiftPlanOut(ResponseModel):
    """The whole shift plan of a project."""

    project_id: uuid.UUID
    days: list[ShiftDayOut]
    areas: list[ShiftAreaOut]
    shifts: list[ShiftOut] = Field(description="By day and start")
    roles: list[ShiftRoleOut]
    summary: ShiftSummaryOut


class ShiftElsewhereOut(ResponseModel):
    """A shift of the same person in another project of the group at the same time (#1182)."""

    project_id: uuid.UUID
    project_name: str
    shift_id: uuid.UUID
    day: date
    title: str = Field(description="Area of the shift, with its label")
    time_text: str = Field(description="Time, own time if set")
    tentative: bool = Field(description="Only tentatively assigned there")


class PersonShiftElsewhereOut(ShiftElsewhereOut):
    """A shift of a person in another open project of the group, with its span (#1257).

    Two spans overlap when each starts before the other ends; touching ones do not.
    """

    person_id: uuid.UUID = Field(description="Person of the card index")
    starts_on: date = Field(description="Day the person starts, after `day` past midnight")
    start_time: ClockTime = Field(description="Time the person starts, own time if set")
    ends_on: date = Field(description="Day the person ends")
    end_time: ClockTime = Field(
        description="Time the person ends, own time if set; „bis Schluss“ counts until 03:00 of "
        "the next day"
    )


class ShiftDutyOut(ResponseModel):
    """A shift or duty of a person."""

    day: date
    title: str = Field(description="Area of the shift or name of the duty")
    time_text: OptionalText = Field(description="Time, own time if set; `null` for a duty")
    shift_id: uuid.UUID | None
    shift_role_id: uuid.UUID | None
    tentative: bool
    overlaps: bool = Field(
        description="Overlaps with another shift of the same person in this project"
    )
    overlaps_elsewhere: list[ShiftElsewhereOut] = Field(
        description="Shifts of the same person at the same time in other projects of the group "
        "that are not over, by start; empty for a duty"
    )


class ShiftPersonOut(ResponseModel):
    """A person of the plan with their shifts and duties."""

    name: str
    person_id: uuid.UUID | None = Field(description="Person of the card index, `null` for a member")
    shifts: int = Field(description="Number of shifts, duties not counted")
    duties: list[ShiftDutyOut]


# Texts and colour of the plan, checked by the service
ShiftText = Annotated[str, Shown(max_length=MAX_NAME)]
AreaHint = Annotated[str, Shown(max_length=MAX_HINT)]
AreaColor = Annotated[str, Shown(one_of=lambda: AREA_COLORS)]


class ShiftDayInput(RequestModel):
    """A day of the plan."""

    day: date
    kind: ShiftDayKind = ShiftDayKind.EVENT
    title: ShiftText | None = None


class ShiftDayPatch(RequestModel):
    """Changes of a day; only the fields sent change."""

    day: Omittable[date] = None
    kind: Omittable[ShiftDayKind] = None
    title: ShiftText | None = None


class ShiftAreaInput(RequestModel):
    """An area of the plan."""

    name: ShiftText
    position: int | None = Field(None, ge=0, le=999, description="Place, last when left out")
    color: AreaColor | None = Field(None, description="Colour in the plan, `null` for none")
    location: ShiftText | None = Field(None, description="Place for the info sheets (#607)")
    hint: AreaHint | None = Field(None, description="Hint for the info sheets")


class ShiftAreaPatch(RequestModel):
    """Changes of an area; only the fields sent change."""

    name: Omittable[ShiftText] = None
    position: Omittable[int] = Field(None, ge=0, le=999)
    color: AreaColor | None = None
    location: ShiftText | None = None
    hint: AreaHint | None = None


class ShiftCreateInput(RequestModel):
    """A shift; times on quarter hours."""

    day_id: uuid.UUID
    area_id: uuid.UUID
    starts_at: ClockTime = Field(alias="start_time")
    ends_at: ClockTime | None = Field(
        None, alias="end_time", description="Earlier than the start means the next day"
    )
    until_close: bool = Field(False, description="„bis Schluss“, then without `end_time`")
    needed: int = Field(1, ge=1, le=MAX_NEEDED)
    label: ShiftText | None = None


class ShiftPatch(RequestModel):
    """Changes of a shift; only the fields sent change."""

    day_id: Omittable[uuid.UUID] = None
    area_id: Omittable[uuid.UUID] = None
    starts_at: Omittable[ClockTime] = Field(None, alias="start_time")
    ends_at: ClockTime | None = Field(None, alias="end_time")
    until_close: Omittable[bool] = None
    needed: Omittable[int] = Field(None, ge=1, le=MAX_NEEDED)
    label: ShiftText | None = None
    version: Omittable[SeenNumber] = Field(
        None, description="Version read; another one answers 409"
    )


class ShiftAssignmentInput(RequestModel):
    """A place filled: either a person of the card index or a placeholder."""

    person_id: uuid.UUID | None = None
    placeholder: ShiftText | None = Field(None, description="Group a placeholder stands for")
    places: int = Field(1, ge=1, le=MAX_PLACES, description="Places of a placeholder")
    starts_at: ClockTime | None = Field(None, alias="start_time")
    ends_at: ClockTime | None = Field(None, alias="end_time")
    tentative: bool = False
    version: SeenNumber | None = Field(None, description="Version of the shift read; else 409")


class ShiftAssignmentPatch(RequestModel):
    """Changes of a place; only the fields sent change."""

    placeholder: ShiftText | None = None
    places: Omittable[int] = Field(None, ge=1, le=MAX_PLACES)
    starts_at: ClockTime | None = Field(None, alias="start_time")
    ends_at: ClockTime | None = Field(None, alias="end_time")
    tentative: Omittable[bool] = None
    version: Omittable[SeenNumber] = Field(None, description="Version of the shift read; else 409")


class ShiftRoleInput(RequestModel):
    """A duty of a day: a person of the card index, a member or only a function."""

    day_id: uuid.UUID
    kind: ShiftRoleKind = ShiftRoleKind.LEAD
    area_id: uuid.UUID | None = Field(None, description="Required for `lead`")
    person_id: uuid.UUID | None = None
    membership_id: uuid.UUID | None = None
    role: ShiftText | None = None


# --- Conversion --------------------------------------------------------------------------------


def figures_out(figures: Figures) -> ShiftFiguresOut:
    """Converts counted places.

    :param figures: The figures.
    :return: The response model.
    """
    return ShiftFiguresOut(
        needed=figures.needed,
        firm=figures.firm,
        tentative=figures.tentative,
        placeholders=figures.placeholders,
        open=figures.open,
        over=figures.over,
        shifts=figures.shifts,
    )


def day_out(day: PlanningShiftDay) -> ShiftDayOut:
    """Converts a day.

    :param day: The day.
    :return: The response model.
    """
    return ShiftDayOut(id=day.id, day=day.day, kind=day.kind, title=day.title)


def area_out(area: PlanningShiftArea) -> ShiftAreaOut:
    """Converts an area.

    :param area: The area.
    :return: The response model.
    """
    return ShiftAreaOut(
        id=area.id,
        name=area.name,
        position=area.position,
        color=area.color,
        location=area.location,
        hint=area.hint,
    )


def shift_out(view: ShiftView) -> ShiftOut:
    """Converts a shift with its places.

    :param view: The shift with entries and figures.
    :return: The response model.
    """
    shift = view.shift
    return ShiftOut(
        id=shift.id,
        day_id=shift.day_id,
        area_id=shift.area_id,
        starts_at=shift.starts_at,
        ends_at=shift.ends_at,
        until_close=shift.until_close,
        needed=shift.needed,
        label=shift.label,
        version=shift.version,
        assignments=[
            ShiftAssignmentOut(
                id=entry.assignment.id,
                person_id=entry.assignment.person_id,
                name=entry.name,
                kind=entry.kind,
                placeholder=entry.assignment.placeholder,
                places=entry.assignment.places,
                starts_at=entry.assignment.starts_at,
                ends_at=entry.assignment.ends_at,
                tentative=entry.assignment.tentative,
            )
            for entry in view.entries
        ],
        figures=figures_out(view.figures),
    )


def role_out(entry: RoleEntry) -> ShiftRoleOut:
    """Converts a duty.

    :param entry: The duty with the name.
    :return: The response model.
    """
    role = entry.role
    return ShiftRoleOut(
        id=role.id,
        day_id=role.day_id,
        area_id=role.area_id,
        kind=role.kind,
        person_id=role.person_id,
        membership_id=role.membership_id,
        name=entry.name,
        role=role.role,
    )


def _merged(current: dict[str, Any], body: BaseModel) -> dict[str, Any]:
    """Lays the fields sent over the current values.

    :param current: The current values.
    :param body: The patch; only fields sent count, ``version`` is left out.
    :return: The values to apply.
    """
    return {**current, **body.model_dump(exclude_unset=True, exclude={"version"})}


# --- Loading -----------------------------------------------------------------------------------


def _found[T](
    load: Callable[[Session, Group, uuid.UUID], T],
    ctx: GroupContext,
    db: Session,
    object_id: uuid.UUID,
) -> T:
    """Loads a row of the plan of the group or answers 404.

    :param load: Service function raising ``LookupError`` for a row of another group.
    :param ctx: Group context.
    :param db: Database session.
    :param object_id: Id from the path.
    :return: The row.
    :raises HTTPException: 404 for a row of another group or an unknown id.
    """
    try:
        return load(db, ctx.group, object_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_day(shift_day_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningShiftDay:
    """Loads the day of the path.

    :param shift_day_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The day.
    :raises HTTPException: 404 for a day of another group.
    """
    return _found(day_in_group, ctx, db, shift_day_id)


def get_area(shift_area_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningShiftArea:
    """Loads the area of the path.

    :param shift_area_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The area.
    :raises HTTPException: 404 for an area of another group.
    """
    return _found(area_in_group, ctx, db, shift_area_id)


def get_shift(shift_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningShift:
    """Loads the shift of the path.

    :param shift_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The shift.
    :raises HTTPException: 404 for a shift of another group.
    """
    return _found(shift_in_group, ctx, db, shift_id)


def get_assignment(
    shift_assignment_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningShiftAssignment:
    """Loads the assignment of the path.

    :param shift_assignment_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The assignment.
    :raises HTTPException: 404 for an assignment of another group.
    """
    return _found(assignment_in_group, ctx, db, shift_assignment_id)


def get_role(shift_role_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningShiftRole:
    """Loads the duty of the path.

    :param shift_role_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The duty.
    :raises HTTPException: 404 for a duty of another group.
    """
    return _found(role_in_group, ctx, db, shift_role_id)


DayByPath = Annotated[PlanningShiftDay, Depends(get_day)]
AreaByPath = Annotated[PlanningShiftArea, Depends(get_area)]
ShiftByPath = Annotated[PlanningShift, Depends(get_shift)]
AssignmentByPath = Annotated[PlanningShiftAssignment, Depends(get_assignment)]
RoleByPath = Annotated[PlanningShiftRole, Depends(get_role)]


def _project_of(db: Session, ctx: GroupContext, project_id: uuid.UUID) -> PlanningProject:
    """Loads the project a row of the plan belongs to.

    :param db: Database session.
    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: The project.
    :raises HTTPException: 404 when it is gone.
    """
    project = db.get(PlanningProject, project_id)
    if project is None or project.group_id != ctx.group.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return project


# --- Reading -----------------------------------------------------------------------------------


@router.get("/projects/{project_id}/shift-plan")
def shift_plan_api(ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath) -> ShiftPlanOut:
    """Reads the whole shift plan of a project with its figures.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :return: Days, areas, shifts with places, duties and figures.
    """
    plan = shift_plan(db, ctx.group, project)
    summary = summary_of(plan)
    return ShiftPlanOut(
        project_id=project.id,
        days=[day_out(each) for each in plan.days],
        areas=[area_out(each) for each in plan.areas],
        shifts=[shift_out(each) for each in plan.views],
        roles=[role_out(each) for each in plan.roles],
        summary=ShiftSummaryOut(
            total=figures_out(summary.total),
            by_day={day.id: figures_out(figures) for day, figures in summary.by_day},
            by_area={area.id: figures_out(figures) for area, figures in summary.by_area},
        ),
    )


@router.get(
    "/projects/{project_id}/shift-plan.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The shift plan as PDF"}},
)
def shift_plan_pdf_api(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[date | None, Query(description="Only this day; every day without")] = None,
    paper: Annotated[Paper, Query(description="Paper, always landscape")] = Paper.A4,
    marks: Annotated[
        ShiftMarks,
        Query(
            description="Marks of the working copy: gaps red, people not asked yet yellow "
            "(needs organisation.helfer), both, or none"
        ),
    ] = ShiftMarks.NONE,
) -> Response:
    """Draws the shift plan as PDF in the print design of the group, like the page (#606).

    A page per day when the day fits on one, else the day runs on with a note. The apps share and
    print this file; the rights are those of the page: the read permission of the module. With
    ``marks`` shifts with places missing get a red bar and people not asked yet a yellow highlight
    (#614); yellow only for readers with ``organisation.helfer``, else ``unasked`` marks nothing.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Only this day, ``None`` for every day.
    :param paper: ``a4`` (default) or ``a3``.
    :param marks: ``none`` (default), ``gaps``, ``unasked`` or ``both``.
    :return: The PDF.
    :raises HTTPException: 404 for a day that is not in the plan, 422 for an unknown paper or
        marks, 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    plan = shift_plan(db, ctx.group, project)
    days = [each for each in plan.days if day is None or each.day == day]
    if day is not None and not days:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    grids = [plan.grid(each) for each in days]
    pdf = shift_plan_document(
        file_store(request.app.state.settings),
        ctx.group,
        project.name,
        grids,
        paper,
        plan_marks(db, ctx, project, marks),
    )
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=utf-8''{quote(pdf_file_name(project.name, grids))}"
            ),
            "Cache-Control": "private, no-store",
        },
    )


def _elsewhere_out(duty: Duty) -> ShiftElsewhereOut:
    """Converts a shift of another project.

    :param duty: The shift, of ``overlaps_elsewhere``.
    :return: The answer.
    """
    assert duty.shift is not None and duty.assignment is not None  # noqa: S101  (always set)
    assert duty.project_name is not None  # noqa: S101
    return ShiftElsewhereOut(
        project_id=duty.shift.project_id,
        project_name=duty.project_name,
        shift_id=duty.shift.id,
        day=duty.day.day,
        title=duty.title,
        time_text=duty.time_text,
        tentative=duty.assignment.tentative,
    )


@router.get("/projects/{project_id}/shift-plan/people")
def shift_people_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    project: ProjectByPath,
    overlaps: Annotated[
        bool,
        Query(description="Only people with overlapping shifts, also with another project"),
    ] = False,
) -> list[ShiftPersonOut]:
    """Lists every person of the plan with their shifts and duties.

    Overlaps are warnings: with other shifts of the plan in `overlaps`, with shifts of other
    projects of the group that are not over in `overlaps_elsewhere` (#1182).

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param overlaps: Only people with overlapping shifts, also with another project.
    :return: The people by name.
    """
    people = plan_people(db, ctx.group, project, only_overlaps=overlaps)
    return [
        ShiftPersonOut(
            name=row.name,
            person_id=row.person_id,
            shifts=row.shift_count,
            duties=[
                ShiftDutyOut(
                    day=duty.day.day,
                    title=duty.title,
                    time_text=duty.time_text,
                    shift_id=duty.shift.id if duty.shift is not None else None,
                    shift_role_id=duty.role.id if duty.role is not None else None,
                    tentative=bool(duty.assignment and duty.assignment.tentative),
                    overlaps=index in row.overlaps,
                    overlaps_elsewhere=[_elsewhere_out(each) for each in people.others(duty)],
                )
                for index, duty in enumerate(row.duties)
            ],
        )
        for row in people.rows
    ]


@router.get("/projects/{project_id}/shift-plan/elsewhere")
def shifts_elsewhere_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    project: ProjectByPath,
    person_ids: Annotated[
        list[uuid.UUID],
        Query(
            min_length=1,
            max_length=MAX_LOOKED_UP,
            description="People of the card index, in the plan or not; repeat for several",
        ),
    ],
) -> list[PersonShiftElsewhereOut]:
    """Lists the shifts of people in the other projects of the group on the days of the plan.

    For a warning before somebody is assigned (#1257); once they are, `overlaps_elsewhere` of
    `…/shift-plan/people` names the same shifts. Only projects that are not over count, on the
    days of the plan and the day before and after each.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param person_ids: Up to 100 people of the card index.
    :return: The shifts, those of one person together by start; nothing for somebody without a
        shift or not in the card index of the group.
    """
    found = shifts_elsewhere(db, project, set(person_ids))
    return [
        PersonShiftElsewhereOut(
            **vars(_elsewhere_out(duty)),
            person_id=person,
            starts_on=duty.starts.date(),
            start_time=duty.starts.time(),
            ends_on=duty.ends.date(),
            end_time=duty.ends.time(),
        )
        for person in dict.fromkeys(person_ids)
        for duty in found.get(person, [])
        if duty.starts is not None and duty.ends is not None
    ]


@router.get("/shifts/{shift_id}")
def get_shift_api(ctx: ApiGroupAccess, db: DbSession, shift: ShiftByPath) -> ShiftOut:
    """Reads a shift with its places.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param shift: Shift from the path.
    :return: The shift.
    """
    return shift_out(shift_view(db, ctx.group, shift))


# --- Days and areas ----------------------------------------------------------------------------


@router.post("/projects/{project_id}/shift-days", status_code=status.HTTP_201_CREATED)
def create_day_api(
    body: ShiftDayInput, ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> ShiftDayOut:
    """Adds a day (set-up, event or tear-down) to the plan.

    :param body: The day.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The new day.
    :raises HTTPException: 422 for a day the plan has already or past the limit.
    """
    try:
        day = create_day(db, ctx.group, project, DayValues(body.day, body.kind, body.title))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return day_out(day)


@router.patch("/shift-days/{shift_day_id}")
def update_day_api(
    body: ShiftDayPatch, ctx: ApiOrganisationShiftsAccess, db: DbSession, day: DayByPath
) -> ShiftDayOut:
    """Changes a day; only the fields sent change.

    :param body: The changes.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param day: Day from the path.
    :return: The day.
    :raises HTTPException: 422 for a value that breaks a rule or ``null`` for day or kind.
    """
    values = _merged({"day": day.day, "kind": day.kind, "title": day.title}, body)
    try:
        update_day(db, _project_of(db, ctx, day.project_id), day, DayValues(**values))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return day_out(day)


@router.delete("/shift-days/{shift_day_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_day_api(ctx: ApiOrganisationShiftsAccess, db: DbSession, day: DayByPath) -> Response:
    """Deletes a day with its shifts, places and duties.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param day: Day from the path.
    :return: 204.
    :raises HTTPException: 422 while the list to bring has categories on the day.
    """
    try:
        delete_day(db, day)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/shift-areas", status_code=status.HTTP_201_CREATED)
def create_area_api(
    body: ShiftAreaInput, ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> ShiftAreaOut:
    """Adds an area to the plan.

    :param body: The area.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The new area.
    :raises HTTPException: 422 for a name the plan has already, an unknown colour or the limit.
    """
    try:
        area = create_area(
            db,
            ctx.group,
            project,
            AreaValues(body.name, body.position, body.color, body.location, body.hint),
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return area_out(area)


@router.patch("/shift-areas/{shift_area_id}")
def update_area_api(
    body: ShiftAreaPatch, ctx: ApiOrganisationShiftsAccess, db: DbSession, area: AreaByPath
) -> ShiftAreaOut:
    """Changes an area; only the fields sent change.

    :param body: The changes.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param area: Area from the path.
    :return: The area.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = _merged(
        {
            "name": area.name,
            "position": area.position,
            "color": area.color,
            "location": area.location,
            "hint": area.hint,
        },
        body,
    )
    try:
        update_area(db, _project_of(db, ctx, area.project_id), area, AreaValues(**values))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return area_out(area)


@router.delete("/shift-areas/{shift_area_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_area_api(ctx: ApiOrganisationShiftsAccess, db: DbSession, area: AreaByPath) -> Response:
    """Deletes an area with its shifts, places and responsible people.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param area: Area from the path.
    :return: 204.
    """
    delete_area(db, area)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Shifts and places -------------------------------------------------------------------------


@router.post("/projects/{project_id}/shift-plan/shifts", status_code=status.HTTP_201_CREATED)
def create_shift_api(
    body: ShiftCreateInput, ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> ShiftOut:
    """Adds a shift to an area on a day.

    :param body: The shift.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The new shift.
    :raises HTTPException: 422 for times off the quarter hours, a day or area of another project
        or past the limit.
    """
    values = ShiftValues(
        body.area_id,
        body.day_id,
        body.starts_at,
        body.ends_at,
        body.until_close,
        body.needed,
        body.label,
    )
    try:
        shift = create_shift(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return shift_out(shift_view(db, ctx.group, shift))


@router.patch("/shifts/{shift_id}")
def update_shift_api(
    body: ShiftPatch, ctx: ApiOrganisationShiftsAccess, db: DbSession, shift: ShiftByPath
) -> ShiftOut:
    """Changes a shift; only the fields sent change, the places stay.

    :param body: The changes, with the version read.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :return: The shift.
    :raises HTTPException: 409 when the shift changed since, 422 for a value that breaks a rule.
    """
    current = {
        "area_id": shift.area_id,
        "day_id": shift.day_id,
        "starts_at": shift.starts_at,
        "ends_at": shift.ends_at,
        "until_close": shift.until_close,
        "needed": shift.needed,
        "label": shift.label,
    }
    values = _merged(current, body)
    if body.until_close and "ends_at" not in body.model_fields_set:
        values["ends_at"] = None
    try:
        update_shift(
            db,
            ctx.group,
            _project_of(db, ctx, shift.project_id),
            shift,
            ShiftValues(**values),
            body.version,
        )
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return shift_out(shift_view(db, ctx.group, shift))


@router.delete("/shifts/{shift_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shift_api(
    ctx: ApiOrganisationShiftsAccess,
    db: DbSession,
    shift: ShiftByPath,
    version: Annotated[
        SeenNumber | None, Query(description="Version read; another one answers 409")
    ] = None,
) -> Response:
    """Deletes a shift with its places.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :param version: Version read.
    :return: 204.
    :raises HTTPException: 409 when the shift changed since.
    """
    try:
        delete_shift(db, shift, version)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/shifts/{shift_id}/assignments", status_code=status.HTTP_201_CREATED)
def add_assignment_api(
    body: ShiftAssignmentInput, ctx: ApiOrganisationShiftsAccess, db: DbSession, shift: ShiftByPath
) -> ShiftOut:
    """Fills places of a shift with a person of the card index or a placeholder.

    More people than needed are allowed; overlaps with other shifts of the person show in
    ``…/shift-plan/people``.

    :param body: The place, with the version of the shift read.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :return: The shift with its places.
    :raises HTTPException: 409 when the shift changed since, 422 for a person of another group,
        one already in the shift, an own time outside the shift or neither person nor placeholder.
    """
    values = AssignmentValues(
        body.person_id,
        body.placeholder,
        body.places,
        body.starts_at,
        body.ends_at,
        body.tentative,
    )
    try:
        add_assignment(db, ctx.group, shift, values, body.version)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return shift_out(shift_view(db, ctx.group, shift))


@router.patch("/shift-assignments/{shift_assignment_id}")
def update_assignment_api(
    body: ShiftAssignmentPatch,
    ctx: ApiOrganisationShiftsAccess,
    db: DbSession,
    assignment: AssignmentByPath,
) -> ShiftOut:
    """Changes own time, "vorläufig" or the places of a filled place.

    :param body: The changes, with the version of the shift read.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param assignment: Place from the path.
    :return: The shift with its places.
    :raises HTTPException: 409 when the shift changed since, 422 for a value that breaks a rule.
    """
    current = {
        "person_id": assignment.person_id,
        "placeholder": assignment.placeholder,
        "places": assignment.places,
        "starts_at": assignment.starts_at,
        "ends_at": assignment.ends_at,
        "tentative": assignment.tentative,
    }
    values = _merged(current, body)
    shift_id = assignment.shift_id
    try:
        update_assignment(db, ctx.group, assignment, AssignmentValues(**values), body.version)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return shift_out(shift_view(db, ctx.group, shift_in_group(db, ctx.group, shift_id)))


@router.delete("/shift-assignments/{shift_assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_assignment_api(
    ctx: ApiOrganisationShiftsAccess,
    db: DbSession,
    assignment: AssignmentByPath,
    version: Annotated[
        SeenNumber | None, Query(description="Version of the shift read; another one answers 409")
    ] = None,
) -> Response:
    """Frees a place.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param assignment: Place from the path.
    :param version: Version of the shift read.
    :return: 204.
    :raises HTTPException: 409 when the shift changed since.
    """
    try:
        remove_assignment(db, assignment, version)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Duties ------------------------------------------------------------------------------------


@router.post("/projects/{project_id}/shift-roles", status_code=status.HTTP_201_CREATED)
def create_role_api(
    body: ShiftRoleInput, ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> ShiftRoleOut:
    """Adds a responsible person, a first or a last to a day.

    :param body: The duty.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The new duty.
    :raises HTTPException: 422 for a lead without area, a person and a member at once, a person
        or member of another group, neither person nor function, or past the limit.
    """
    values = RoleValues(
        body.day_id, body.kind, body.area_id, body.person_id, body.membership_id, body.role
    )
    try:
        role = create_role(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    entry = next(
        each for each in shift_plan(db, ctx.group, project).roles if each.role.id == role.id
    )
    return role_out(entry)


@router.delete("/shift-roles/{shift_role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role_api(ctx: ApiOrganisationShiftsAccess, db: DbSession, role: RoleByPath) -> Response:
    """Deletes a duty.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param role: Duty from the path.
    :return: 204.
    """
    delete_role(db, role)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
