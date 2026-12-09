# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the list to bring of a project (#544).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/projects/{project_id}/bring-list`` every day of the shift plan with its categories,
  their pledges (names, sorts, numbers, hints, "unsicher") and figures, the sums per day and in
  total, and last year's figures per category when the project has a previous one (#448).
- ``POST …/projects/{project_id}/bring-categories``, ``GET|PATCH|DELETE
  …/bring-categories/{bring_category_id}`` categories, ``POST
  …/bring-categories/{bring_category_id}/pledges`` and ``PATCH|DELETE
  …/bring-pledges/{bring_pledge_id}`` pledges.

Slips (#608): a category carries its slip template, place and time of handing in, a pledge the
numbers of its slips (read only, given on the first print, ``bring_slip_api``).

Reading needs only the read permission of the module (checked by the registry): the list holds
names, never phone numbers. Every change needs ``organisation.helfer``. A row of another group
answers 404, a value that breaks a rule 422. The same services as the web pages (``bring.py``).
"""

import uuid
from datetime import date, time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PlanningBringCategory, PlanningBringPledge, PlanningProject, ShiftDayKind
from tutti.modules.organisation.access import ApiOrganisationHelpersAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.bring import (
    MAX_NEEDED,
    MAX_QUANTITY,
    CategoryValues,
    CategoryView,
    Entry,
    Figures,
    PledgeValues,
    add_pledge,
    bring_list,
    category_in_group,
    category_view,
    create_category,
    delete_category,
    delete_pledge,
    entries_of,
    last_year,
    last_year_of,
    pledge_in_group,
    update_category,
    update_pledge,
)
from tutti.modules.organisation.bring_slips import numbers_of
from tutti.modules.organisation.service import PlanningError

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


# --- Models ------------------------------------------------------------------------------------


class BringFiguresOut(BaseModel):
    """Pieces counted against the need."""

    needed: int = Field(description="Pieces needed, 0 for no target")
    firm: int = Field(description="Pieces pledged firmly")
    tentative: int = Field(description="Pieces pledged as „unsicher“, not counted against the need")
    missing: int = Field(description="Pieces still missing; per day the sum of its categories")
    surplus: int = Field(description="Pieces pledged firmly beyond the need")
    pledges: int = Field(description="Number of pledges")


class BringPledgeOut(BaseModel):
    """A pledge: who brings what."""

    id: uuid.UUID
    category_id: uuid.UUID
    name: str = Field(description="Name of the person, the free text or „Person gelöscht“")
    person_id: uuid.UUID | None = Field(description="Person of the card index, if any")
    variety: str | None = Field(description="Sort, e.g. „Käsekuchen“")
    quantity: int
    hint: str | None = Field(description="Hint, e.g. „glutenfrei“ or „für Kinder“")
    tentative: bool = Field(description="„unsicher“, the „?“ behind a name")
    slip_numbers: list[int] = Field(
        description="Numbers of its slips, one per piece, given on the first print and kept; "
        "empty before"
    )


class BringCategoryOut(BaseModel):
    """A category of a day with its pledges and figures."""

    id: uuid.UUID
    day_id: uuid.UUID = Field(description="Day of the shift plan")
    day: date
    name: str
    needed: int
    position: int
    slip_template_id: uuid.UUID | None = Field(description="Slip template of the group, if any")
    drop_off_place: str | None = Field(description="Where things are handed in, for `{ort}`")
    drop_off_from: time | None = Field(description="From what time, for `{uhrzeit}`")
    next_slip_number: int = Field(description="Number the next slip of the category gets")
    figures: BringFiguresOut
    pledges: list[BringPledgeOut]
    last_year: BringFiguresOut | None = Field(
        description="Figures of the category with the same name on the same day of the "
        "previous project, `null` without one"
    )


class BringDayOut(BaseModel):
    """A day of the shift plan with its categories."""

    id: uuid.UUID
    day: date
    kind: ShiftDayKind = Field(description="`setup` (Aufbau), `event` or `teardown` (Abbau)")
    title: str | None
    figures: BringFiguresOut = Field(description="Sums of the categories of the day")
    categories: list[BringCategoryOut]


class BringListOut(BaseModel):
    """The list to bring of a project."""

    project_id: uuid.UUID
    previous_project_id: uuid.UUID | None = Field(
        description="Previous project („Vorjahr“) the figures `last_year` come from"
    )
    figures: BringFiguresOut = Field(description="Sums of every category")
    days: list[BringDayOut]


class BringCategoryInput(BaseModel):
    """A new category."""

    day_id: uuid.UUID = Field(description="Day of the shift plan of the project")
    name: str = Field(max_length=200)
    needed: int = Field(0, ge=0, le=MAX_NEEDED)
    position: int | None = Field(None, ge=0, le=999, description="Empty puts it last")
    slip_template_id: uuid.UUID | None = None
    drop_off_place: str | None = Field(None, max_length=200)
    drop_off_from: time | None = Field(None, description="On a quarter of an hour")


class BringCategoryPatch(BaseModel):
    """Changes of a category; only the fields sent change."""

    day_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=200)
    needed: int | None = Field(None, ge=0, le=MAX_NEEDED)
    position: int | None = Field(
        None,
        ge=0,
        le=999,
        description="Left out or `null` keeps the place; on a new day it puts the category last",
    )
    slip_template_id: uuid.UUID | None = Field(None, description="`null` removes the template")
    drop_off_place: str | None = Field(None, max_length=200)
    drop_off_from: time | None = Field(None, description="On a quarter of an hour")


class BringPledgeInput(BaseModel):
    """A new pledge: a person of the card index or a name in free text."""

    person_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=200, description="Name without a person")
    variety: str | None = Field(None, max_length=200)
    quantity: int = Field(1, ge=1, le=MAX_QUANTITY)
    hint: str | None = Field(None, max_length=200)
    tentative: bool = False


class BringPledgePatch(BaseModel):
    """Changes of a pledge; only the fields sent change."""

    person_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=200)
    variety: str | None = Field(None, max_length=200)
    quantity: int | None = Field(None, ge=1, le=MAX_QUANTITY)
    hint: str | None = Field(None, max_length=200)
    tentative: bool | None = None


# --- Conversion --------------------------------------------------------------------------------


def figures_out(figures: Figures) -> BringFiguresOut:
    """Converts figures.

    :param figures: The figures.
    :return: The JSON model.
    """
    return BringFiguresOut(
        needed=figures.needed,
        firm=figures.firm,
        tentative=figures.tentative,
        missing=figures.missing,
        surplus=figures.surplus,
        pledges=figures.pledges,
    )


def pledge_out(entry: Entry) -> BringPledgeOut:
    """Converts a pledge with its name.

    :param entry: The pledge with name.
    :return: The JSON model.
    """
    pledge = entry.pledge
    return BringPledgeOut(
        id=pledge.id,
        category_id=pledge.category_id,
        name=entry.name,
        person_id=pledge.person_id,
        variety=pledge.variety,
        quantity=pledge.quantity,
        hint=pledge.hint,
        tentative=pledge.tentative,
        slip_numbers=numbers_of(pledge),
    )


def category_out(view: CategoryView, before: CategoryView | None = None) -> BringCategoryOut:
    """Converts a category with its pledges.

    :param view: The category.
    :param before: Last year's category, if any.
    :return: The JSON model.
    """
    category = view.category
    return BringCategoryOut(
        id=category.id,
        day_id=category.day_id,
        day=view.day.day,
        name=category.name,
        needed=category.needed,
        position=category.position,
        slip_template_id=category.slip_template_id,
        drop_off_place=category.drop_off_place,
        drop_off_from=category.drop_off_from,
        next_slip_number=category.next_slip_number,
        figures=figures_out(view.figures),
        pledges=[pledge_out(entry) for entry in view.entries],
        last_year=figures_out(before.figures) if before else None,
    )


# --- Loading -----------------------------------------------------------------------------------


def get_category(
    bring_category_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningBringCategory:
    """Loads the category of the path.

    :param bring_category_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The category.
    :raises HTTPException: 404 for a category of another group.
    """
    try:
        return category_in_group(db, ctx.group, bring_category_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_pledge(
    bring_pledge_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningBringPledge:
    """Loads the pledge of the path.

    :param bring_pledge_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The pledge.
    :raises HTTPException: 404 for a pledge of another group.
    """
    try:
        return pledge_in_group(db, ctx.group, bring_pledge_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


CategoryByPath = Annotated[PlanningBringCategory, Depends(get_category)]
PledgeByPath = Annotated[PlanningBringPledge, Depends(get_pledge)]


def _project(db: DbSession, project_id: uuid.UUID) -> PlanningProject:
    """Loads the project of a category already checked against the group.

    :param db: Database session.
    :param project_id: Id of the project.
    :return: The project.
    """
    project = db.get(PlanningProject, project_id)
    assert project is not None
    return project


def _merged(current: dict[str, Any], body: BaseModel) -> dict[str, Any]:
    """Lays the fields sent over the current values.

    :param current: The current values.
    :param body: The patch; only fields sent count.
    :return: The values to apply.
    """
    return {**current, **body.model_dump(exclude_unset=True)}


def _required(body: BaseModel, fields: tuple[str, ...]) -> None:
    """Rejects ``null`` for fields that need a value.

    :param body: The sent patch.
    :param fields: Fields that may be left out but not emptied.
    :raises HTTPException: 422 for an emptied required field.
    """
    for name in fields:
        if name in body.model_fields_set and getattr(body, name) is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                _("Das Feld {name} braucht einen Wert.").format(name=name),
            )


# --- Routes ------------------------------------------------------------------------------------


@router.get("/projects/{project_id}/bring-list")
def bring_list_api(ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath) -> BringListOut:
    """Reads the list to bring of a project with figures and last year's.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :return: Days with categories, pledges and figures.
    """
    current = bring_list(db, ctx.group, project)
    before = last_year(db, ctx.group, current)
    matches = before.matches if before else {}
    return BringListOut(
        project_id=project.id,
        previous_project_id=before.project.id if before else None,
        figures=figures_out(current.figures),
        days=[
            BringDayOut(
                id=each.day.id,
                day=each.day.day,
                kind=each.day.kind,
                title=each.day.title,
                figures=figures_out(each.figures),
                categories=[
                    category_out(view, matches.get(view.category.id)) for view in each.views
                ],
            )
            for each in current.days
        ],
    )


@router.post("/projects/{project_id}/bring-categories", status_code=status.HTTP_201_CREATED)
def create_category_api(
    body: BringCategoryInput,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
) -> BringCategoryOut:
    """Adds a category to a day of the shift plan.

    :param body: The category.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The new category.
    :raises HTTPException: 422 for a day of another project, a name the day has, the limit, a
        slip template of another group or a time off the quarter-hour grid.
    """
    values = CategoryValues(
        body.day_id,
        body.name,
        body.needed,
        body.position,
        body.slip_template_id,
        body.drop_off_place,
        body.drop_off_from,
    )
    try:
        category = create_category(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return category_out(category_view(db, ctx.group, category))


@router.get("/bring-categories/{bring_category_id}")
def get_category_api(
    ctx: ApiGroupAccess, db: DbSession, category: CategoryByPath
) -> BringCategoryOut:
    """Reads a category with its pledges and last year's figures.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param category: Category from the path.
    :return: The category.
    """
    before = last_year_of(db, ctx.group, category)
    return category_out(category_view(db, ctx.group, category), before.view if before else None)


@router.patch("/bring-categories/{bring_category_id}")
def update_category_api(
    body: BringCategoryPatch,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    category: CategoryByPath,
) -> BringCategoryOut:
    """Changes a category; only the fields sent change.

    :param body: The changes.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :return: The category.
    :raises HTTPException: 422 for a value that breaks a rule or ``null`` for ``day_id``,
        ``name`` or ``needed``.
    """
    _required(body, ("day_id", "name", "needed"))
    values = _merged(
        {
            "day_id": category.day_id,
            "name": category.name,
            "needed": category.needed,
            "slip_template_id": category.slip_template_id,
            "drop_off_place": category.drop_off_place,
            "drop_off_from": category.drop_off_from,
        },
        body,
    )
    if values.get("position") is None and values["day_id"] == category.day_id:
        # Same day: keep the place; a new day without a position puts it last there
        values["position"] = category.position
    try:
        update_category(
            db, ctx.group, _project(db, category.project_id), category, CategoryValues(**values)
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return category_out(category_view(db, ctx.group, category))


@router.delete("/bring-categories/{bring_category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category_api(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, category: CategoryByPath
) -> Response:
    """Deletes a category with its pledges.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :return: 204.
    """
    delete_category(db, category)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/bring-categories/{bring_category_id}/pledges", status_code=status.HTTP_201_CREATED)
def add_pledge_api(
    body: BringPledgeInput,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    category: CategoryByPath,
) -> BringPledgeOut:
    """Records a pledge in a category.

    :param body: The pledge.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :return: The new pledge.
    :raises HTTPException: 422 for a person of another group, neither person nor name, or the
        limit of a category.
    """
    values = PledgeValues(
        body.person_id, body.name, body.variety, body.quantity, body.hint, body.tentative
    )
    try:
        pledge = add_pledge(db, ctx.group, category, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return pledge_out(entries_of(db, ctx.group, [pledge])[0])


@router.patch("/bring-pledges/{bring_pledge_id}")
def update_pledge_api(
    body: BringPledgePatch,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    pledge: PledgeByPath,
) -> BringPledgeOut:
    """Changes a pledge; only the fields sent change. Sending ``person_id`` drops the name.

    :param body: The changes.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: Pledge from the path.
    :return: The pledge.
    :raises HTTPException: 422 for a value that breaks a rule or ``null`` for ``quantity`` or
        ``tentative``.
    """
    _required(body, ("quantity", "tentative"))
    sent = body.model_dump(exclude_unset=True)
    current = {
        "person_id": pledge.person_id,
        "name": pledge.name,
        "variety": pledge.variety,
        "quantity": pledge.quantity,
        "hint": pledge.hint,
        "tentative": pledge.tentative,
    }
    if "name" in sent and "person_id" not in sent:
        # A new name replaces the person of the card index
        current["person_id"] = None
    values = {**current, **sent}
    try:
        update_pledge(db, ctx.group, pledge, PledgeValues(**values))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return pledge_out(entries_of(db, ctx.group, [pledge])[0])


@router.delete("/bring-pledges/{bring_pledge_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pledge_api(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, pledge: PledgeByPath
) -> Response:
    """Deletes a pledge.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: Pledge from the path.
    :return: 204.
    """
    delete_pledge(db, pledge)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
