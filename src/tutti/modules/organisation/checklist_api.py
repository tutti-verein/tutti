# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the checklists of a project below ``/api/v1/g/{slug}/organisation`` (#447).

``GET|POST …/projects/{project_id}/checklists`` list the checklists of a project with their items
and add one (items may come along), ``GET|PATCH|DELETE …/checklists/{checklist_id}`` read, change
and delete one, ``POST …/checklists/{checklist_id}/reset`` clears every tick.
``GET|POST …/checklists/{checklist_id}/items`` list and add items,
``PATCH|DELETE …/checklist-items/{checklist_item_id}`` change and delete one and
``POST …/checklist-items/{checklist_item_id}/check`` ticks it off or clears the tick. Reading needs
the read permission of the module (checked by the registry), everything else
``organisation.schreiben``; members tick off their own items with ``organisation.eigene`` through
``POST …/mine/checklist-items/{checklist_item_id}/check`` (``mine_api.py``). A list or item of
another group answers 404, a value that breaks a rule 422 with a German message.
"""

import uuid
from datetime import datetime, time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PlanningChecklist, PlanningChecklistItem
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.checklists import (
    ChecklistProgress,
    ChecklistValues,
    ItemValues,
    checker_names,
    checklist_in_group,
    checklists,
    create_checklist,
    create_item,
    delete_checklist,
    delete_item,
    item_in_group,
    items,
    items_of,
    move_checklist,
    move_item,
    reset_checklist,
    set_item_checked,
    update_checklist,
    update_item,
)
from tutti.modules.organisation.service import MAX_NAME, Person, PlanningError

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ChecklistItemOut(BaseModel):
    """One item of a checklist."""

    id: uuid.UUID
    checklist_id: uuid.UUID
    title: str
    position: int = Field(description="Place in the list from 0")
    at_time: str | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    assignee_membership_id: uuid.UUID | None = Field(description="Responsible member")
    assignee_name: str | None = Field(description="Name of the responsible person, member or text")
    checked: bool = Field(description="Ticked off")
    checked_at: datetime | None = Field(description="When it was ticked off, `null` while open")
    checked_by_name: str | None = Field(description="Who ticked it off, `null` while open")


class ChecklistOut(BaseModel):
    """A checklist of a project with its items."""

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for the project")
    name: str
    position: int = Field(description="Place among the lists of the project from 0")
    checked: int = Field(description="Items ticked off")
    total: int = Field(description="All items")
    items: list[ChecklistItemOut] = Field(description="Items in their order")


class ChecklistItemInput(BaseModel):
    """A new item of a checklist."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    at_time: time | None = Field(None, description="`HH:MM` on a quarter of an hour")
    assignee_membership_id: uuid.UUID | None = Field(None, description="Responsible member")
    assignee_name: str | None = Field(
        None, max_length=MAX_NAME, description="Name without an account, if no member"
    )


class ChecklistItemPatch(BaseModel):
    """Changes to an item; only the fields sent change."""

    title: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    at_time: time | None = None
    assignee_membership_id: uuid.UUID | None = None
    assignee_name: str | None = Field(None, max_length=MAX_NAME)
    position: int | None = Field(None, ge=0, description="New place in the list from 0")


class ChecklistInput(BaseModel):
    """A new checklist, optionally with its items."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    package_id: uuid.UUID | None = Field(None, description="Work package of the same project")
    items: list[ChecklistItemInput] = Field(
        default_factory=list, max_length=500, description="Items in their order"
    )


class ChecklistPatch(BaseModel):
    """Changes to a checklist; only the fields sent change."""

    name: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    package_id: uuid.UUID | None = None
    position: int | None = Field(None, ge=0, description="New place in the project from 0")


class CheckInput(BaseModel):
    """Ticks an item off or clears the tick."""

    checked: bool = Field(True, description="`true` ticks off, `false` clears the tick")


def _clock(value: time | None) -> str | None:
    """Writes a time of day as ``HH:MM``.

    :param value: The time or ``None``.
    :return: The text or ``None``.
    """
    return value.strftime("%H:%M") if value else None


def item_out(item: PlanningChecklistItem, names: dict[uuid.UUID, str]) -> ChecklistItemOut:
    """Converts a checklist item.

    :param item: The item.
    :param names: Names of who ticked, by user id (``checker_names``).
    :return: The answer.
    """
    return ChecklistItemOut(
        id=item.id,
        checklist_id=item.checklist_id,
        title=item.title,
        position=item.position,
        at_time=_clock(item.at_time),
        assignee_membership_id=item.assignee_membership_id,
        assignee_name=item.assignee_name,
        checked=item.checked_at is not None,
        checked_at=item.checked_at,
        checked_by_name=names.get(item.checked_by_id) if item.checked_by_id else None,
    )


def checklist_out(
    checklist: PlanningChecklist,
    entries: list[PlanningChecklistItem],
    names: dict[uuid.UUID, str],
) -> ChecklistOut:
    """Converts a checklist with its items.

    :param checklist: The checklist.
    :param entries: Its items in their order.
    :param names: Names of who ticked, by user id.
    :return: The answer.
    """
    progress = ChecklistProgress(
        checked=sum(1 for item in entries if item.checked_at is not None), total=len(entries)
    )
    return ChecklistOut(
        id=checklist.id,
        project_id=checklist.project_id,
        package_id=checklist.package_id,
        name=checklist.name,
        position=checklist.position,
        checked=progress.checked,
        total=progress.total,
        items=[item_out(item, names) for item in entries],
    )


def single_out(db: DbSession, checklist: PlanningChecklist) -> ChecklistOut:
    """Converts one checklist, loading its items.

    :param db: Database session.
    :param checklist: The checklist.
    :return: The answer.
    """
    entries = items(db, checklist)
    return checklist_out(checklist, entries, checker_names(db, entries))


def single_item_out(db: DbSession, item: PlanningChecklistItem) -> ChecklistItemOut:
    """Converts one item with the name of who ticked it.

    :param db: Database session.
    :param item: The item.
    :return: The answer.
    """
    return item_out(item, checker_names(db, [item]))


def item_values_of(body: ChecklistItemInput) -> ItemValues:
    """Turns a sent item into values for the service.

    :param body: The sent item.
    :return: The values.
    """
    return ItemValues(
        title=body.title,
        at_time=body.at_time,
        assignee=Person(membership_id=body.assignee_membership_id, name=body.assignee_name),
    )


def get_checklist(checklist_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningChecklist:
    """Loads the checklist of the path from the group.

    :param checklist_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The checklist.
    :raises HTTPException: 404 for a checklist of another group.
    """
    try:
        return checklist_in_group(db, ctx.group, checklist_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_item(
    checklist_item_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningChecklistItem:
    """Loads the checklist item of the path from the group.

    :param checklist_item_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group.
    """
    try:
        return item_in_group(db, ctx.group, checklist_item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ChecklistByPath = Annotated[PlanningChecklist, Depends(get_checklist)]
ItemByPath = Annotated[PlanningChecklistItem, Depends(get_item)]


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


# --- Checklists -----------------------------------------------------------------------------


@router.get("/projects/{project_id}/checklists")
def list_checklists(project: ProjectByPath, db: DbSession) -> list[ChecklistOut]:
    """Lists the checklists of a project in their order, each with its items.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The checklists.
    """
    found = checklists(db, project)
    by_list = items_of(db, [checklist.id for checklist in found])
    names = checker_names(db, (item for entries in by_list.values() for item in entries))
    return [checklist_out(checklist, by_list.get(checklist.id, []), names) for checklist in found]


@router.post("/projects/{project_id}/checklists", status_code=status.HTTP_201_CREATED)
def create_checklist_api(
    body: ChecklistInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ChecklistOut:
    """Adds a checklist at the end of a project, with its items if sent.

    :param body: Name, work package and items.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new checklist.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    try:
        checklist = create_checklist(
            db,
            ctx.group,
            project,
            ChecklistValues(name=body.name, package_id=body.package_id),
            [item_values_of(entry) for entry in body.items],
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_out(db, checklist)


@router.get("/checklists/{checklist_id}")
def get_checklist_api(checklist: ChecklistByPath, db: DbSession) -> ChecklistOut:
    """Reads one checklist with its items.

    :param checklist: Checklist from the path.
    :param db: Database session of the request.
    :return: The checklist.
    """
    return single_out(db, checklist)


@router.patch("/checklists/{checklist_id}")
def update_checklist_api(
    body: ChecklistPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> ChecklistOut:
    """Changes a checklist; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param checklist: Checklist from the path.
    :return: The changed checklist.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied required field.
    """
    _required(body, ("name", "position"))
    sent = body.model_fields_set
    values = ChecklistValues(
        name=body.name if "name" in sent else checklist.name,  # type: ignore[arg-type]
        package_id=body.package_id if "package_id" in sent else checklist.package_id,
    )
    try:
        update_checklist(db, checklist, values)
        if body.position is not None:
            move_checklist(db, checklist, body.position)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_out(db, checklist)


@router.post("/checklists/{checklist_id}/reset")
def reset_checklist_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> ChecklistOut:
    """Clears every tick of a checklist, e.g. for the second day of a festival.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param checklist: Checklist from the path.
    :return: The checklist without ticks.
    """
    reset_checklist(db, checklist)
    db.commit()
    return single_out(db, checklist)


@router.delete("/checklists/{checklist_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_checklist_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> Response:
    """Deletes a checklist with its items.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param checklist: Checklist from the path.
    :return: Empty answer.
    """
    delete_checklist(db, checklist)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Items ----------------------------------------------------------------------------------


@router.get("/checklists/{checklist_id}/items")
def list_items(checklist: ChecklistByPath, db: DbSession) -> list[ChecklistItemOut]:
    """Lists the items of a checklist in their order.

    :param checklist: Checklist from the path.
    :param db: Database session of the request.
    :return: The items.
    """
    entries = items(db, checklist)
    names = checker_names(db, entries)
    return [item_out(item, names) for item in entries]


@router.post("/checklists/{checklist_id}/items", status_code=status.HTTP_201_CREATED)
def create_item_api(
    body: ChecklistItemInput,
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    checklist: ChecklistByPath,
) -> ChecklistItemOut:
    """Adds an item to a checklist: with a time among the timed items by time, else at the end.

    :param body: The item.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param checklist: Checklist from the path.
    :return: The new item.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    try:
        item = create_item(db, ctx.group, checklist, item_values_of(body))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_item_out(db, item)


@router.patch("/checklist-items/{checklist_item_id}")
def update_item_api(
    body: ChecklistItemPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, item: ItemByPath
) -> ChecklistItemOut:
    """Changes a checklist item; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param item: Item from the path.
    :return: The changed item.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied required field.
    """
    _required(body, ("title", "position"))
    sent = body.model_fields_set
    if sent & {"assignee_membership_id", "assignee_name"}:
        assignee = Person(membership_id=body.assignee_membership_id, name=body.assignee_name)
    else:
        assignee = Person(
            membership_id=item.assignee_membership_id,
            name=None if item.assignee_membership_id else item.assignee_name,
        )
    values = ItemValues(
        title=body.title if "title" in sent else item.title,  # type: ignore[arg-type]
        at_time=body.at_time if "at_time" in sent else item.at_time,
        assignee=assignee,
    )
    try:
        update_item(db, ctx.group, item, values)
        if body.position is not None:
            move_item(db, item, body.position)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_item_out(db, item)


@router.post("/checklist-items/{checklist_item_id}/check")
def check_item_api(
    body: CheckInput, ctx: ApiOrganisationWriteAccess, db: DbSession, item: ItemByPath
) -> ChecklistItemOut:
    """Ticks a checklist item off or clears the tick; a tick already set stays as it was.

    :param body: Whether it is ticked.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param item: Item from the path.
    :return: The item.
    """
    set_item_checked(db, item, body.checked, ctx.user)
    db.commit()
    return single_item_out(db, item)


@router.delete("/checklist-items/{checklist_item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item_api(ctx: ApiOrganisationWriteAccess, db: DbSession, item: ItemByPath) -> Response:
    """Deletes a checklist item.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param item: Item from the path.
    :return: Empty answer.
    """
    delete_item(db, item)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
