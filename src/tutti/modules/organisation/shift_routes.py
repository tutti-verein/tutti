# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the shift plan of a project (#541).

Below ``/g/{slug}/organisation``:

- ``/projects/{project_id}/shifts`` the grid of a day (``?day=YYYY-MM-DD``): columns are the
  areas with their responsible people, first and last, rows the shift blocks, in each cell the
  people, placeholders and open places; ``?open=1`` (and ``&area=<id>``) shows only cells with
  open places, the project page links there. ``…/shifts/people`` lists every person with their
  shifts and duties and warns of overlaps, ``…/shifts/print`` and ``…/shifts.pdf`` give a day
  (or every day) to hang up at the event, without phone numbers, in the print design of the group
  and on A4 or A3 landscape (``?paper=a3``, #606). ``?marks=both`` (or ``gaps``, ``unasked``)
  marks shifts with places missing red and people not asked yet yellow for the working copy
  (#614); the sheet to hang up has no marks, the view "Nur offene" prints with them.
- ``…/shifts/setup`` days and areas, ``…/shifts/new`` and ``/shifts/{shift_id}/edit`` a shift,
  ``…/shifts/roles`` the responsible people, first and last of a day.
- ``/shifts/{shift_id}/assign`` the forms to fill a cell (htmx loads them into the modal of the
  plan, #764; without JavaScript it is a page of its own), ``/shifts/{shift_id}/assignments``
  adds a person or placeholder, ``/shift-assignments/{shift_assignment_id}`` changes or frees a
  place. For htmx every change answers with the forms again plus the cell as an out-of-band
  swap. Every change sends the version of the shift the page showed; when somebody else changed
  the cell meanwhile, the forms come back fresh with a note instead of overwriting.

Reading needs the read permission of the module (checked by the registry) and shows names only;
everything that changes the plan needs ``organisation.schichten``. A day, area, shift,
assignment, role or project of another group answers 404.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import (
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    ShiftDayKind,
    ShiftRoleKind,
)
from tutti.modules.organisation.access import HELPERS, SHIFTS, OrganisationShiftsAccess
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, outdated, refuse_stale
from tutti.modules.organisation.service import PlanningError, member_choices
from tutti.modules.organisation.shift_pdf import (
    ShiftMarks,
    day_title,
    gap_text,
    overflow_note,
    pdf_file_name,
    plan_marks,
    shift_plan_document,
)
from tutti.modules.organisation.shifts import (
    AREA_COLORS,
    DAY_KIND_LABELS,
    MAX_HINT,
    MAX_NEEDED,
    MAX_PLACES,
    ROLE_KIND_LABELS,
    AreaValues,
    AssignmentValues,
    DayValues,
    Duty,
    RoleValues,
    ShiftConflict,
    ShiftPlan,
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
    overlaps_elsewhere,
    overlaps_of,
    people_duties,
    person_choices,
    plan_people,
    remove_assignment,
    role_in_group,
    shift_in_group,
    shift_plan,
    shift_view,
    update_area,
    update_assignment,
    update_day,
    update_shift,
)
from tutti.modules.organisation.task_routes import _text, _time, _uuid, is_htmx
from tutti.modules.organisation.timeline_pdf import PAPER_LABELS, Paper
from tutti.modules.organisation.timeline_routes import paper_of
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


class DayForm(SeenForm):
    """Fields of a day of the plan, as text."""

    day: str = Field("", max_length=20)
    kind: str = Field(ShiftDayKind.EVENT.value, max_length=16)
    title: str = Field("", max_length=1000)


class AreaForm(SeenForm):
    """Fields of an area, as text."""

    name: str = Field("", max_length=1000)
    position: str = Field("", max_length=10)
    color: str = Field("", max_length=16)
    location: str = Field("", max_length=1000)
    hint: str = Field("", max_length=2000)


class ShiftForm(BaseModel):
    """Fields of a shift, as text; ``version`` is the version the form was filled with."""

    area_id: str = Field("", max_length=50)
    day_id: str = Field("", max_length=50)
    starts_at: str = Field("", max_length=10)
    ends_at: str = Field("", max_length=10)
    until_close: bool = False
    needed: str = Field("1", max_length=10)
    label: str = Field("", max_length=1000)
    version: str = Field("", max_length=10)


class AssignForm(BaseModel):
    """A place filled from a cell: a person or a placeholder with places, the version seen."""

    person_id: str = Field("", max_length=50)
    placeholder: str = Field("", max_length=1000)
    places: str = Field("1", max_length=10)
    starts_at: str = Field("", max_length=10)
    ends_at: str = Field("", max_length=10)
    tentative: bool = False
    version: str = Field("", max_length=10)


@dataclass(frozen=True)
class RefusedAssignment:
    """A form to fill a place that was refused; the forms come back with it (#1264).

    :param form: What was entered.
    :param error: The refusal.
    """

    form: AssignForm
    error: PlanningError

    @property
    def field(self) -> str:
        """Names the field its message stands at.

        :return: The field, empty for a note above the form: another save in between ("version")
            has none.
        """
        name = self.error.field
        return name if name in AssignForm.model_fields and name != "version" else ""


class VersionForm(BaseModel):
    """Only the version of the shift the page showed, e.g. to free a place."""

    version: str = Field("", max_length=10)


class RoleForm(BaseModel):
    """A duty of a day: kind, area, person (``p:<id>`` of the card index or ``m:<id>`` member)."""

    day_id: str = Field("", max_length=50)
    kind: str = Field(ShiftRoleKind.LEAD.value, max_length=16)
    area_id: str = Field("", max_length=50)
    person: str = Field("", max_length=60)
    role: str = Field("", max_length=1000)


# --- Paths and loading --------------------------------------------------------------------------


def org_path(ctx: GroupContext) -> str:
    """Builds the path of the module.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation``.
    """
    return f"/g/{ctx.group.slug}/organisation"


def plan_path(ctx: GroupContext, project_id: uuid.UUID, day: date | None = None) -> str:
    """Builds the path of the shift plan of a project, optionally on a day.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :param day: Day to show.
    :return: ``/g/<slug>/organisation/projects/<id>/shifts[?day=…]``.
    """
    path = f"{org_path(ctx)}/projects/{project_id}/shifts"
    return f"{path}?day={day.isoformat()}" if day else path


def _load[T](load: object, db: DbSession, ctx: GroupContext, object_id: uuid.UUID) -> T:
    """Loads a row of the shift plan of the group or answers 404.

    :param load: One of the ``*_in_group`` functions of ``shifts``.
    :param db: Database session.
    :param ctx: Group context.
    :param object_id: Id from the path.
    :return: The row.
    :raises HTTPException: 404 for a row of another group.
    """
    try:
        return load(db, ctx.group, object_id)  # type: ignore[operator]
    except LookupError:
        raise not_found() from None


def get_day(shift_day_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningShiftDay:
    """Loads the day of the path.

    :param shift_day_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The day.
    :raises HTTPException: 404 for a day of another group.
    """
    return _load(day_in_group, db, ctx, shift_day_id)


def get_area(shift_area_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningShiftArea:
    """Loads the area of the path.

    :param shift_area_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The area.
    :raises HTTPException: 404 for an area of another group.
    """
    return _load(area_in_group, db, ctx, shift_area_id)


def get_shift(shift_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningShift:
    """Loads the shift of the path.

    :param shift_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The shift.
    :raises HTTPException: 404 for a shift of another group.
    """
    return _load(shift_in_group, db, ctx, shift_id)


def get_assignment(
    shift_assignment_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> PlanningShiftAssignment:
    """Loads the assignment of the path.

    :param shift_assignment_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The assignment.
    :raises HTTPException: 404 for an assignment of another group.
    """
    return _load(assignment_in_group, db, ctx, shift_assignment_id)


def get_role(shift_role_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningShiftRole:
    """Loads the role of the path.

    :param shift_role_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The role.
    :raises HTTPException: 404 for a role of another group.
    """
    return _load(role_in_group, db, ctx, shift_role_id)


DayByPath = Annotated[PlanningShiftDay, Depends(get_day)]
AreaByPath = Annotated[PlanningShiftArea, Depends(get_area)]
ShiftByPath = Annotated[PlanningShift, Depends(get_shift)]
AssignmentByPath = Annotated[PlanningShiftAssignment, Depends(get_assignment)]
RoleByPath = Annotated[PlanningShiftRole, Depends(get_role)]


def _project(db: DbSession, project_id: uuid.UUID) -> PlanningProject:
    """Loads the project of a row already checked against the group.

    :param db: Database session.
    :param project_id: Id of the project.
    :return: The project.
    """
    project = db.get(PlanningProject, project_id)
    assert project is not None
    return project


def _version(value: str) -> int | None:
    """Reads the version of a form.

    :param value: The text, empty for no check.
    :return: The version, ``None`` when empty or no number.
    """
    try:
        return int(value) if value.strip() else None
    except ValueError:
        return None


def _number(value: str, field: str, low: int, high: int) -> int:
    """Reads a whole number of a form.

    :param value: The text.
    :param field: Form field for the message.
    :param low: Smallest value.
    :param high: Largest value.
    :return: The number.
    :raises PlanningError: for anything else or a number outside.
    """
    try:
        number = int(value.strip())
    except ValueError:
        raise PlanningError(
            _("Bitte eine Zahl von {low} bis {high} eingeben.").format(low=low, high=high), field
        ) from None
    if not low <= number <= high:
        raise PlanningError(
            _("Bitte eine Zahl von {low} bis {high} eingeben.").format(low=low, high=high), field
        )
    return number


def _labels() -> dict[str, object]:
    """Gives the German names the templates of the plan need.

    :return: Kinds of days and roles, colours.
    """
    return {
        "day_kind_labels": {key.value: label for key, label in DAY_KIND_LABELS.items()},
        "role_kind_labels": {key.value: label for key, label in ROLE_KIND_LABELS.items()},
        "area_colors": AREA_COLORS,
    }


def cell_context(
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    view: ShiftView,
    editing: bool = False,
    message: str | None = None,
    warnings: list[Duty] | None = None,
    in_modal: bool = False,
    refused: RefusedAssignment | None = None,
) -> dict[str, object]:
    """Gives what the partials of a cell need.

    :param ctx: Group context.
    :param db: Database session.
    :param project: Project of the shift.
    :param view: The shift with entries.
    :param editing: Whether the cell shows the forms to fill it.
    :param message: Note shown in the cell, e.g. after a conflict.
    :param warnings: Other shifts of the person just assigned that overlap.
    :param in_modal: Whether the forms are loaded into the modal of the plan (htmx, #764) and answer
        with the cell as an out-of-band swap; without, they stand on their own page.
    :param refused: What the form to add somebody sent when it was refused.
    :return: The context.
    """
    taken = {each.assignment.person_id for each in view.entries if each.assignment.person_id}
    day = db.get(PlanningShiftDay, view.shift.day_id)
    return {
        # Where "Fertig" leads without JavaScript: the day of the shift on the plan
        "plan_url": f"{plan_path(ctx, project.id, day.day if day else None)}#shift-{view.shift.id}",
        "ctx": ctx,
        "view": view,
        "editing": editing,
        "in_modal": in_modal,
        "message": message,
        "warnings": warnings or [],
        "can_shifts": ctx.can(SHIFTS),
        "org_base": org_path(ctx),
        "choices": [each for each in person_choices(db, ctx.group, project) if each[0] not in taken]
        if editing
        else [],
        "max_places": MAX_PLACES,
        "errors": errors_at(refused.error) if refused and refused.field else {},
        "typed": refused.form if refused else AssignForm(),
    }


def render_cell(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    shift: PlanningShift,
    editing: bool = False,
    message: str | None = None,
    warnings: list[Duty] | None = None,
    refused: RefusedAssignment | None = None,
) -> HTMLResponse:
    """Renders one cell alone, for htmx: the plain box, or with ``editing`` the forms for the modal.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param shift: The shift.
    :param editing: Whether the forms to fill it are sent (for the modal of the plan, with the cell
        as an out-of-band swap) and not the plain box.
    :param message: Note in the forms.
    :param warnings: Overlaps of the person just assigned.
    :param refused: What the form to add somebody sent when it was refused.
    :return: The partial.
    """
    project = _project(db, shift.project_id)
    view = shift_view(db, ctx.group, shift)
    return templates.TemplateResponse(
        request,
        "organisation/_shift_assign.html" if editing else "organisation/_shift_cell.html",
        cell_context(
            ctx, db, project, view, editing, message, warnings, in_modal=editing, refused=refused
        ),
    )


def _overlap_message(warnings: list[Duty]) -> str:
    """Writes the warning about overlaps for a flash message.

    :param warnings: The overlapping shifts.
    :return: The text.
    """
    listed = ", ".join(
        f"{each.title} {each.day.day:%d.%m.} {each.time_text}"
        + (f" ({each.project_name})" if each.project_name else "")
        for each in warnings
    )
    return _("Achtung, überschneidet sich mit: {listed}.").format(listed=listed)


# --- The grid -----------------------------------------------------------------------------------


@router.get("/projects/{project_id}/shifts", response_class=HTMLResponse)
def show_shift_plan(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
    open_only: Annotated[bool, Query(alias="open")] = False,
    area: Annotated[str, Query(max_length=50)] = "",
) -> HTMLResponse:
    """Shows the grid of one day of the shift plan.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day to show, ``YYYY-MM-DD``; else the next day of the plan.
    :param open_only: Only cells with open places; without a day the first day that has some.
    :param area: Only this area (with ``open``, from the figures per area).
    :return: The page.
    """
    plan = shift_plan(db, ctx.group, project)
    try:
        chosen_day = _day(day, "day")
    except PlanningError:
        chosen_day = None
    try:
        area_id = _uuid(area, "area", "")
    except PlanningError:
        area_id = None

    def has_open(view: ShiftView) -> bool:
        """Tells whether a shift is shown with the filter "open".

        :param view: The shift.
        :return: ``True`` when it has open places and lies in the area asked for.
        """
        return view.figures.open > 0 and (area_id is None or view.shift.area_id == area_id)

    if open_only and chosen_day is None:
        open_days = {each.shift.day_id for each in plan.views if has_open(each)}
        first = next((each for each in plan.days if each.id in open_days), None)
        chosen_day = first.day if first else None
    current = plan.day_of(chosen_day)
    grid = plan.grid(current) if current else None
    if grid is not None and (open_only or area_id):
        grid.rows = [
            (slot, cells)
            for slot, cells in (
                (
                    slot,
                    {
                        key: [view for view in views if (not open_only or has_open(view))]
                        for key, views in cells.items()
                        if area_id is None or key == area_id
                    },
                )
                for slot, cells in grid.rows
            )
            if any(cells.values())
        ]
        if area_id is not None:
            grid.areas = [each for each in grid.areas if each.id == area_id]
    return templates.TemplateResponse(
        request,
        "organisation/shifts.html",
        {
            "ctx": ctx,
            "project": project,
            "plan": plan,
            "grid": grid,
            "open_only": open_only,
            "area_id": area_id,
            "can_shifts": ctx.can(SHIFTS),
            "project_url": project_path(ctx, project),
            "base": plan_path(ctx, project.id),
            "org_base": org_path(ctx),
            **_labels(),
        },
    )


@router.get("/shifts/{shift_id}/assign", response_class=HTMLResponse)
def assign_form(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, shift: ShiftByPath
) -> HTMLResponse:
    """Shows the forms to fill a cell: for htmx the modal content of the plan (#764), else a page.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :return: The partial or the page.
    """
    if is_htmx(request):
        return render_cell(request, ctx, db, shift, editing=True)
    return _assign_page(request, ctx, db, shift)


def _assign_page(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    shift: PlanningShift,
    refused: RefusedAssignment | None = None,
) -> HTMLResponse:
    """Renders the forms to fill a cell on a page of their own, without htmx.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param shift: The shift.
    :param refused: What the form to add somebody sent when it was refused.
    :return: The page, 422 after a refusal.
    """
    message = str(refused.error) if refused and not refused.field else None
    view = shift_view(db, ctx.group, shift)
    project = _project(db, shift.project_id)
    day = db.get(PlanningShiftDay, shift.day_id)
    area = db.get(PlanningShiftArea, shift.area_id)
    return templates.TemplateResponse(
        request,
        "organisation/shift_assign.html",
        {
            **cell_context(ctx, db, project, view, editing=True, message=message, refused=refused),
            "project": project,
            "day": day,
            "area": area,
            "back": f"{plan_path(ctx, project.id, day.day if day else None)}#shift-{shift.id}",
            **_labels(),
        },
        status_code=422 if refused else 200,
    )


def _after_cell_change(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    shift_id: uuid.UUID,
    error: PlanningError | None = None,
    warnings: list[Duty] | None = None,
    done: str = "",
    refused: RefusedAssignment | None = None,
) -> Response:
    """Answers a change of a cell: the cell for htmx, else a redirect to the page of the cell.

    A refused form to add somebody gets that page as the answer, so it keeps what was typed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session, committed or rolled back.
    :param shift_id: The shift.
    :param error: A refused change, shown in the cell or as message.
    :param warnings: Overlaps of the person just assigned.
    :param done: Message after a change without htmx.
    :param refused: What the form to add somebody sent, instead of ``error``; its message stands at
        the field, or above without one.
    :return: The answer.
    """
    shift = db.get(PlanningShift, shift_id)
    if shift is None:
        return Response(status_code=404)
    project_page = f"{org_path(ctx)}/shifts/{shift.id}/assign"
    refusal = refused.error if refused and not refused.field else error
    message = str(refusal) if refusal is not None else None
    if is_htmx(request):
        return render_cell(request, ctx, db, shift, True, message, warnings, refused)
    if refused is not None:
        return _assign_page(request, ctx, db, shift, refused)
    if error is not None:
        flash(request, str(error), "danger")
    elif warnings:
        flash(request, _overlap_message(warnings), "warning")
    elif done:
        flash(request, done)
    return redirect_to(project_page)


@router.post("/shifts/{shift_id}/assignments", response_model=None)
def add_assignment_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    shift: ShiftByPath,
    form: Annotated[AssignForm, Form()],
) -> Response:
    """Fills a place of a shift with a person or places with a placeholder.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :param form: Person or placeholder, own time, "vorläufig" and the version seen.
    :return: The cell for htmx, else a redirect; a refusal shows the forms again as typed, a
        conflict with a note and the fresh cell.
    """
    try:
        values = AssignmentValues(
            person_id=_uuid(form.person_id, "person_id", _("Bitte eine Person der Liste wählen.")),
            placeholder=form.placeholder,
            places=_number(form.places or "1", "places", 1, MAX_PLACES),
            starts_at=_time(form.starts_at, "starts_at"),
            ends_at=_time(form.ends_at, "ends_at"),
            tentative=form.tentative,
        )
        assignment = add_assignment(db, ctx.group, shift, values, _version(form.version))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except PlanningError as error:
        db.rollback()
        refused = RefusedAssignment(form, error)
        return _after_cell_change(request, ctx, db, shift.id, refused=refused)
    db.commit()
    warnings: list[Duty] = []
    if assignment.person_id is not None:
        project = _project(db, shift.project_id)
        plan = shift_plan(db, ctx.group, project)
        person = [row for row in people_duties(plan) if row.person_id == assignment.person_id]
        warnings = [
            *overlaps_of(plan, assignment.person_id, shift.id),
            *overlaps_elsewhere(db, project, person).get(assignment.id, []),
        ]
    return _after_cell_change(request, ctx, db, shift.id, warnings=warnings, done=_("Eingeteilt."))


@router.post("/shift-assignments/{shift_assignment_id}", response_model=None)
def update_assignment_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    assignment: AssignmentByPath,
    form: Annotated[AssignForm, Form()],
) -> Response:
    """Changes own time, "vorläufig" or the places of an assignment.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param assignment: Assignment from the path.
    :param form: The values and the version seen; the person stays.
    :return: The cell for htmx, else a redirect.
    """
    shift_id = assignment.shift_id
    try:
        values = AssignmentValues(
            person_id=assignment.person_id,
            placeholder=form.placeholder if assignment.placeholder is not None else None,
            places=_number(form.places or "1", "places", 1, MAX_PLACES),
            starts_at=_time(form.starts_at, "starts_at"),
            ends_at=_time(form.ends_at, "ends_at"),
            tentative=form.tentative,
        )
        update_assignment(db, ctx.group, assignment, values, _version(form.version))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except PlanningError as error:
        db.rollback()
        return _after_cell_change(request, ctx, db, shift_id, error)
    db.commit()
    return _after_cell_change(request, ctx, db, shift_id, done=_("Gespeichert."))


@router.post("/shift-assignments/{shift_assignment_id}/delete", response_model=None)
def remove_assignment_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    assignment: AssignmentByPath,
    form: Annotated[VersionForm, Form()],
) -> Response:
    """Frees the place of an assignment.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param assignment: Assignment from the path.
    :param form: The version seen.
    :return: The cell for htmx, else a redirect.
    """
    shift_id = assignment.shift_id
    try:
        remove_assignment(db, assignment, _version(form.version))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except ShiftConflict as error:
        db.rollback()
        return _after_cell_change(request, ctx, db, shift_id, error)
    db.commit()
    return _after_cell_change(request, ctx, db, shift_id, done=_("Platz frei."))


# --- Shifts -------------------------------------------------------------------------------------


def _shift_values(form: ShiftForm) -> ShiftValues:
    """Turns the sent form of a shift into values.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return ShiftValues(
        area_id=_uuid(form.area_id, "area_id", _("Bitte einen Bereich der Liste wählen.")),
        day_id=_uuid(form.day_id, "day_id", _("Bitte einen Tag der Liste wählen.")),
        starts_at=_time(form.starts_at, "starts_at"),
        ends_at=None if form.until_close else _time(form.ends_at, "ends_at"),
        until_close=form.until_close,
        needed=_number(form.needed, "needed", 1, MAX_NEEDED),
        label=form.label,
    )


def render_shift_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: ShiftForm,
    shift: PlanningShift | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form of a shift.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: The project.
    :param form: Values to show.
    :param shift: The shift when changing one.
    :param errors: Messages by field.
    :return: The page, 422 with errors.
    """
    plan = shift_plan(db, ctx.group, project)
    chosen = next((each for each in plan.days if str(each.id) == form.day_id), None)
    base = plan_path(ctx, project.id)
    return templates.TemplateResponse(
        request,
        "organisation/shift_form.html",
        {
            "ctx": ctx,
            "project": project,
            "plan": plan,
            "shift": shift,
            "values": form,
            "errors": errors or {},
            "action": f"{org_path(ctx)}/shifts/{shift.id}" if shift else base,
            "back": plan_path(ctx, project.id, chosen.day if chosen else None),
            "setup_url": f"{base}/setup",
            "max_needed": MAX_NEEDED,
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/projects/{project_id}/shifts/new", response_class=HTMLResponse)
def new_shift(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=50)] = "",
    area: Annotated[str, Query(max_length=50)] = "",
) -> HTMLResponse:
    """Shows the form of a new shift, day and area chosen when the link names them.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Id of the day to preselect.
    :param area: Id of the area to preselect.
    :return: The page.
    """
    return render_shift_form(request, ctx, db, project, ShiftForm(day_id=day, area_id=area))


@router.post("/projects/{project_id}/shifts", response_model=None)
def create_shift_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ShiftForm, Form()],
) -> Response:
    """Creates a shift.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the day of the shift, or the form with the message.
    """
    try:
        shift = create_shift(db, ctx.group, project, _shift_values(form))
    except PlanningError as error:
        db.rollback()
        return render_shift_form(
            request, ctx, db, project, form, errors={error.field or "starts_at": str(error)}
        )
    db.commit()
    day = db.get(PlanningShiftDay, shift.day_id)
    flash(request, _("Schicht angelegt."))
    return redirect_to(f"{plan_path(ctx, project.id, day.day if day else None)}#shift-{shift.id}")


@router.get("/shifts/{shift_id}/edit", response_class=HTMLResponse)
def edit_shift(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, shift: ShiftByPath
) -> HTMLResponse:
    """Shows the form of a shift with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :return: The page.
    """
    form = ShiftForm(
        area_id=str(shift.area_id),
        day_id=str(shift.day_id),
        starts_at=_text(shift.starts_at),
        ends_at=_text(shift.ends_at),
        until_close=shift.until_close,
        needed=str(shift.needed),
        label=shift.label or "",
        version=str(shift.version),
    )
    return render_shift_form(request, ctx, db, _project(db, shift.project_id), form, shift)


@router.post("/shifts/{shift_id}", response_model=None)
def update_shift_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    shift: ShiftByPath,
    form: Annotated[ShiftForm, Form()],
) -> Response:
    """Changes a shift; somebody else's change in between shows the form again with a note.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :param form: The sent form with the version seen.
    :return: Redirect to the day of the shift, or the form with the message.
    """
    project = _project(db, shift.project_id)
    try:
        update_shift(db, ctx.group, project, shift, _shift_values(form), _version(form.version))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except PlanningError as error:
        db.rollback()
        errors = outdated(error, form, shift.version)
        return render_shift_form(
            request,
            ctx,
            db,
            project,
            form,
            shift,
            errors or {error.field or "starts_at": str(error)},
        )
    db.commit()
    day = db.get(PlanningShiftDay, shift.day_id)
    flash(request, _("Schicht gespeichert."))
    return redirect_to(f"{plan_path(ctx, project.id, day.day if day else None)}#shift-{shift.id}")


@router.post("/shifts/{shift_id}/delete", response_model=None)
def delete_shift_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    shift: ShiftByPath,
    form: Annotated[VersionForm, Form()],
) -> Response:
    """Deletes a shift with its assignments.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param shift: Shift from the path.
    :param form: The version seen.
    :return: Redirect to the day of the shift.
    """
    day = db.get(PlanningShiftDay, shift.day_id)
    back = plan_path(ctx, shift.project_id, day.day if day else None)
    try:
        delete_shift(db, shift, _version(form.version))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except ShiftConflict as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(f"{org_path(ctx)}/shifts/{shift.id}/edit")
    db.commit()
    flash(request, _("Schicht gelöscht."))
    return redirect_to(back)


# --- Days and areas -----------------------------------------------------------------------------


def _kind(value: str) -> ShiftDayKind:
    """Reads the kind of a day.

    :param value: Text of the form.
    :return: The kind.
    :raises PlanningError: for an unknown kind.
    """
    try:
        return ShiftDayKind(value)
    except ValueError:
        raise PlanningError(_("Bitte eine Art des Tages wählen."), "kind") from None


def day_form_of(day: PlanningShiftDay) -> DayForm:
    """Fills the form of a day with its values.

    :param day: The day.
    :return: The form.
    """
    return DayForm(day=day.day.isoformat(), kind=day.kind.value, title=day.title or "")


def area_form_of(area: PlanningShiftArea) -> AreaForm:
    """Fills the form of an area with its values.

    :param area: The area.
    :return: The form.
    """
    return AreaForm(
        name=area.name,
        position=str(area.position),
        color=area.color or "",
        location=area.location or "",
        hint=area.hint or "",
    )


def render_setup(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    day_form: DayForm | None = None,
    area_form: AreaForm | None = None,
    errors: dict[str, str] | None = None,
    refused: tuple[uuid.UUID, DayForm | AreaForm] | None = None,
) -> HTMLResponse:
    """Renders the page with the days and areas of the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: The project.
    :param day_form: Values of the form of a new day.
    :param area_form: Values of the form of a new area.
    :param errors: Messages by field, ``day_*`` or ``area_*``, ``form`` for ``refused``.
    :param refused: A day or an area somebody else changed meanwhile, with its form as sent.
    :return: The page, 422 with errors.
    """
    plan = shift_plan(db, ctx.group, project)
    rows = {each.id: day_form_of(each).stamped() for each in plan.days} | {
        each.id: area_form_of(each).stamped() for each in plan.areas
    }
    if refused:
        rows[refused[0]] = refused[1]
    default_day = project.event_starts_on.isoformat() if project.event_starts_on else ""
    return templates.TemplateResponse(
        request,
        "organisation/shift_setup.html",
        {
            "ctx": ctx,
            "project": project,
            "plan": plan,
            "day_values": day_form or DayForm(day="" if plan.days else default_day),
            "area_values": area_form or AreaForm(),
            "rows": rows,
            "refused_id": refused[0] if refused else None,
            "errors": errors or {},
            "base": plan_path(ctx, project.id),
            "org_base": org_path(ctx),
            "max_hint": MAX_HINT,
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/projects/{project_id}/shifts/setup", response_class=HTMLResponse)
def shift_setup(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the days and areas of the plan to add, change and delete.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    return render_setup(request, ctx, db, project)


@router.post("/projects/{project_id}/shift-days", response_model=None)
def create_day_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[DayForm, Form()],
) -> Response:
    """Adds a day to the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the setup, or the page with the message.
    """
    try:
        create_day(
            db, ctx.group, project, DayValues(_day(form.day, "day"), _kind(form.kind), form.title)
        )
    except PlanningError as error:
        db.rollback()
        return render_setup(
            request, ctx, db, project, day_form=form, errors={f"day_{error.field}": str(error)}
        )
    db.commit()
    flash(request, _("Tag angelegt."))
    return redirect_to(f"{plan_path(ctx, project.id)}/setup#tage")


@router.post("/shift-days/{shift_day_id}", response_model=None)
def update_day_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    day: DayByPath,
    form: Annotated[DayForm, Form()],
) -> Response:
    """Changes a day of the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param day: Day from the path.
    :param form: The sent form.
    :return: Redirect to the setup; an error comes as a message, a change somebody else made
        meanwhile at the day.
    """
    project = _project(db, day.project_id)
    try:
        refuse_stale(db, ctx.group.id, form, lambda: day_form_of(day))
        update_day(db, project, day, DayValues(_day(form.day, "day"), _kind(form.kind), form.title))
    except PlanningError as error:
        db.rollback()
        if error.field == "form":
            return render_setup(
                request, ctx, db, project, errors={"form": str(error)}, refused=(day.id, form)
            )
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(f"{plan_path(ctx, project.id)}/setup#tage")
    db.commit()
    flash(request, _("Tag gespeichert."))
    return redirect_to(f"{plan_path(ctx, project.id)}/setup#tage")


@router.post("/shift-days/{shift_day_id}/delete", response_model=None)
def delete_day_route(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, day: DayByPath
) -> Response:
    """Deletes a day with its shifts and duties.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param day: Day from the path.
    :return: Redirect to the setup.
    """
    project_id = day.project_id
    try:
        delete_day(db, day)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(f"{plan_path(ctx, project_id)}/setup#tage")
    db.commit()
    flash(request, _("Tag gelöscht."))
    return redirect_to(f"{plan_path(ctx, project_id)}/setup#tage")


def _area_values(form: AreaForm) -> AreaValues:
    """Turns the sent form of an area into values.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a place that is no number.
    """
    position = _number(form.position, "position", 0, 999) if form.position.strip() else None
    return AreaValues(form.name, position, form.color, form.location, form.hint)


@router.post("/projects/{project_id}/shift-areas", response_model=None)
def create_area_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[AreaForm, Form()],
) -> Response:
    """Adds an area to the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the setup, or the page with the message.
    """
    try:
        create_area(db, ctx.group, project, _area_values(form))
    except PlanningError as error:
        db.rollback()
        return render_setup(
            request, ctx, db, project, area_form=form, errors={f"area_{error.field}": str(error)}
        )
    db.commit()
    flash(request, _("Bereich angelegt."))
    return redirect_to(f"{plan_path(ctx, project.id)}/setup#bereiche")


@router.post("/shift-areas/{shift_area_id}", response_model=None)
def update_area_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    area: AreaByPath,
    form: Annotated[AreaForm, Form()],
) -> Response:
    """Changes an area of the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param area: Area from the path.
    :param form: The sent form.
    :return: Redirect to the setup; an error comes as a message, a change somebody else made
        meanwhile at the area.
    """
    project = _project(db, area.project_id)
    try:
        refuse_stale(db, ctx.group.id, form, lambda: area_form_of(area))
        update_area(db, project, area, _area_values(form))
    except PlanningError as error:
        db.rollback()
        if error.field == "form":
            return render_setup(
                request, ctx, db, project, errors={"form": str(error)}, refused=(area.id, form)
            )
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(f"{plan_path(ctx, project.id)}/setup#bereiche")
    db.commit()
    flash(request, _("Bereich gespeichert."))
    return redirect_to(f"{plan_path(ctx, project.id)}/setup#bereiche")


@router.post("/shift-areas/{shift_area_id}/delete", response_model=None)
def delete_area_route(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, area: AreaByPath
) -> Response:
    """Deletes an area with its shifts and responsible people.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param area: Area from the path.
    :return: Redirect to the setup.
    """
    project_id = area.project_id
    delete_area(db, area)
    db.commit()
    flash(request, _("Bereich gelöscht."))
    return redirect_to(f"{plan_path(ctx, project_id)}/setup#bereiche")


# --- Roles of a day -----------------------------------------------------------------------------


def _role_person(value: str) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Reads the person of a role: ``p:<id>`` of the card index or ``m:<id>`` a member.

    :param value: Text of the selection, empty for nobody.
    :return: Person and membership.
    :raises PlanningError: for anything else.
    """
    text = value.strip()
    if not text:
        return None, None
    prefix, _sep, raw = text.partition(":")
    found = _uuid(raw, "person", _("Bitte eine Person der Liste wählen."))
    if prefix == "p":
        return found, None
    if prefix == "m":
        return None, found
    raise PlanningError(_("Bitte eine Person der Liste wählen."), "person")


def render_roles(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    day: PlanningShiftDay | None,
    form: RoleForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the duties of a day: responsible people, first and last.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: The project.
    :param day: The day, ``None`` while the plan has none.
    :param form: Values of the form of a new duty.
    :param errors: Messages by field.
    :return: The page, 422 with errors.
    """
    plan = shift_plan(db, ctx.group, project)
    return templates.TemplateResponse(
        request,
        "organisation/shift_roles.html",
        {
            "ctx": ctx,
            "project": project,
            "plan": plan,
            "day": day,
            "roles": [each for each in plan.roles if day and each.role.day_id == day.id],
            "values": form or RoleForm(day_id=str(day.id) if day else ""),
            "errors": errors or {},
            "people": person_choices(db, ctx.group, project),
            "members": member_choices(db, ctx.group),
            "base": plan_path(ctx, project.id),
            "org_base": org_path(ctx),
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/projects/{project_id}/shifts/roles", response_class=HTMLResponse)
def shift_roles(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
) -> HTMLResponse:
    """Shows the duties of a day of the plan.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD``, else the next day of the plan.
    :return: The page.
    """
    try:
        chosen = _day(day, "day")
    except PlanningError:
        chosen = None
    plan = shift_plan(db, ctx.group, project)
    return render_roles(request, ctx, db, project, plan.day_of(chosen))


@router.post("/projects/{project_id}/shift-roles", response_model=None)
def create_role_route(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[RoleForm, Form()],
) -> Response:
    """Adds a duty to a day.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the duties of the day, or the page with the message.
    """
    try:
        try:
            kind = ShiftRoleKind(form.kind)
        except ValueError:
            raise PlanningError(_("Bitte eine Art des Dienstes wählen."), "kind") from None
        person_id, membership_id = _role_person(form.person)
        role = create_role(
            db,
            ctx.group,
            project,
            RoleValues(
                day_id=_uuid(form.day_id, "day_id", _("Bitte einen Tag der Liste wählen.")),
                kind=kind,
                area_id=_uuid(form.area_id, "area_id", _("Bitte einen Bereich der Liste wählen.")),
                person_id=person_id,
                membership_id=membership_id,
                role=form.role,
            ),
        )
    except PlanningError as error:
        db.rollback()
        plan = shift_plan(db, ctx.group, project)
        day = next((each for each in plan.days if str(each.id) == form.day_id), None)
        return render_roles(
            request,
            ctx,
            db,
            project,
            day or plan.day_of(None),
            form,
            {error.field or "kind": str(error)},
        )
    db.commit()
    day = db.get(PlanningShiftDay, role.day_id)
    flash(request, _("Dienst eingetragen."))
    return redirect_to(
        f"{plan_path(ctx, project.id)}/roles?day={day.day.isoformat() if day else ''}"
    )


@router.post("/shift-roles/{shift_role_id}/delete", response_model=None)
def delete_role_route(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, role: RoleByPath
) -> Response:
    """Deletes a duty of a day.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param role: Role from the path.
    :return: Redirect to the duties of the day.
    """
    day = db.get(PlanningShiftDay, role.day_id)
    project_id = role.project_id
    delete_role(db, role)
    db.commit()
    flash(request, _("Dienst gelöscht."))
    return redirect_to(
        f"{plan_path(ctx, project_id)}/roles?day={day.day.isoformat() if day else ''}"
    )


# --- People, print and PDF ----------------------------------------------------------------------


@router.get("/projects/{project_id}/shifts/people", response_class=HTMLResponse)
def shift_people(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    overlaps: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Lists every person of the plan with their shifts and duties and warns of overlaps.

    Shifts of other open projects of the group at the same time are named as well (#1182).

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param overlaps: Only people with overlapping shifts.
    :return: The page.
    """
    people = plan_people(db, ctx.group, project, only_overlaps=overlaps)
    return templates.TemplateResponse(
        request,
        "organisation/shift_people.html",
        {
            "ctx": ctx,
            "project": project,
            "people": people,
            "overlaps": overlaps,
            "org_base": org_path(ctx),
            # Links to the card index only for those who may open it
            "helpers_base": f"{org_path(ctx)}/helpers" if ctx.can(HELPERS) else None,
            # Print page of the info sheets (#607), only for those who may print them
            "info_sheets_url": (
                f"{org_path(ctx)}/projects/{project.id}/info-sheets" if ctx.can(SHIFTS) else None
            ),
            "base": plan_path(ctx, project.id),
            **_labels(),
        },
    )


def _print_days(plan: ShiftPlan, day: str) -> list[PlanningShiftDay]:
    """Picks the days of a print: one day asked for, else every day.

    :param plan: The plan.
    :param day: ``YYYY-MM-DD`` or empty.
    :return: The days.
    """
    try:
        chosen = _day(day, "day")
    except PlanningError:
        chosen = None
    if chosen is None:
        return plan.days
    return [each for each in plan.days if each.day == chosen]


@router.get("/projects/{project_id}/shifts/print", response_class=HTMLResponse)
def print_shift_plan(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
    paper: Annotated[str, Query(max_length=8)] = Paper.A4.value,
    marks: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse:
    """Shows the print view of a day (or every day) to hang up at the event.

    Looks like the PDF (``shift_pdf``): the letterhead of the group, a sheet per day in A4 or A3
    landscape that ``print.js`` shrinks to one page when it can. The switch "Lücken und
    ungefragte Personen markieren" (#614) turns the marks of the working copy on and off.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD``, empty for every day.
    :param paper: ``a4`` (default) or ``a3``; anything else counts as A4.
    :param marks: ``both``, ``gaps`` or ``unasked``; anything else marks nothing.
    :return: The page, a sheet per day without the frame of the app.
    """
    plan = shift_plan(db, ctx.group, project)
    chosen = _print_days(plan, day)
    chosen_paper = paper_of(paper)
    choice = ShiftMarks.of(marks)
    day_query = f"day={chosen[0].day.isoformat()}&" if len(chosen) == 1 else ""
    print_base = f"{plan_path(ctx, project.id)}/print?{day_query}"

    def marks_query(on: bool) -> str:
        """Writes the marks of a link of the toolbar.

        :param on: Marks on (the current choice) or off.
        :return: E.g. ``&marks=both``, empty when off.
        """
        return f"&marks={choice.value}" if on else ""

    on = choice != ShiftMarks.NONE
    return templates.TemplateResponse(
        request,
        "organisation/shift_print.html",
        {
            "project": project,
            "group": ctx.group,
            "grids": [plan.grid(each) for each in chosen],
            "back_url": plan_path(ctx, project.id, chosen[0].day if len(chosen) == 1 else None),
            "pdf_url": f"{plan_path(ctx, project.id)}.pdf?{day_query}paper={chosen_paper.value}"
            + marks_query(on),
            "paper": chosen_paper.value,
            "papers": {
                key.value: (label, f"{print_base}paper={key.value}{marks_query(on)}")
                for key, label in PAPER_LABELS.items()
            },
            "marks": plan_marks(db, ctx, project, choice),
            "marks_on": on,
            "marks_urls": {
                False: f"{print_base}paper={chosen_paper.value}",
                True: f"{print_base}paper={chosen_paper.value}&marks={ShiftMarks.BOTH.value}",
            },
            "can_helpers": ctx.can(HELPERS),
            "gap_text": gap_text,
            "day_title": day_title,
            "overflow_note": lambda grid: overflow_note(grid, chosen_paper),
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
            "drawn_on": today(),
            **_labels(),
        },
    )


@router.get("/projects/{project_id}/shifts.pdf")
def shift_plan_pdf(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
    paper: Annotated[str, Query(max_length=8)] = Paper.A4.value,
    marks: Annotated[str, Query(max_length=10)] = "",
) -> Response:
    """Sends a day (or every day) of the shift plan as PDF in the print design of the group.

    A page per day when the day fits on one (``shift_pdf``), A4 or A3 landscape, with the marks of
    the working copy when asked for (#614).

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD``, empty for every day.
    :param paper: ``a4`` (default) or ``a3``; anything else counts as A4.
    :param marks: ``both``, ``gaps`` or ``unasked``; anything else marks nothing.
    :return: The PDF as download.
    :raises HTTPException: 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    plan = shift_plan(db, ctx.group, project)
    grids = [plan.grid(each) for each in _print_days(plan, day)]
    pdf = shift_plan_document(
        file_store(request.app.state.settings),
        ctx.group,
        project.name,
        grids,
        paper_of(paper),
        plan_marks(db, ctx, project, ShiftMarks.of(marks)),
    )
    file_name = pdf_file_name(project.name, grids)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name)}",
            "Cache-Control": "private, no-store",
        },
    )
