# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the links of a project to other modules (#453): material and setlists.

Below ``/api/v1/g/{slug}/organisation``:

- ``GET|POST …/projects/{project_id}/reservations``, ``GET|PATCH|DELETE
  …/reservations/{reservation_id}`` items of the inventory reserved for a period of the project,
  each with hints whether it is out, in repair or reserved twice then; ``POST
  …/projects/{project_id}/reservations/checklist`` makes the checklist "Material" from them.
- ``GET|POST …/projects/{project_id}/setlists``, ``DELETE …/references/{reference_id}`` the
  setlists of the score archive linked to the project, with the paths of setlist and folder.

The inventory and the score archive are reached only through their ``ModuleSpec``: while one of
them is off for the group or the user may not read it, its routes answer 404 like an unknown
path. Reading needs the read permission of the organisation (checked by the registry), every
change ``organisation.schreiben``. A row of another group answers 404, a value that breaks a rule
422. The same services as the web pages (``module_links.py``).
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import PlanningReference, PlanningReservation
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.module_links import (
    MAX_NOTE,
    MAX_QUANTITY,
    ReferenceRow,
    ReservationRow,
    ReservationValues,
    add_reference,
    create_reservation,
    delete_reference,
    delete_reservation,
    material_checklist,
    reference_in_group,
    reference_kinds,
    reference_rows,
    reservable_kinds,
    reservation_in_group,
    reservation_rows,
    update_reservation,
)
from tutti.modules.organisation.service import PlanningError, project_in_group

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

# The kinds of the inventory and the score archive the routes take
ITEM_KIND = "inventar.item"
SETLIST_KIND = "noten.setlist"


# --- Models ------------------------------------------------------------------------------------


class ReservationHintOut(ResponseModel):
    """Why a reserved item may be missing in the period."""

    text: str = Field(
        description="German hint, e.g. „ausgegeben bis 05.07.2027“, „in Reparatur“ or "
        "„auch vorgemerkt: …“"
    )
    serious: bool = Field(
        description="The item is surely missing (out, in repair); false for a mere hint such as "
        "a second reservation"
    )


class ReservationOut(ResponseModel):
    """An item reserved for a period of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    kind: str = Field(description="Loan kind of the object, inventar.item")
    object_id: uuid.UUID
    object_label: str | None = Field(
        description="Inventory number and name; empty once the item is gone or no longer shared"
    )
    object_path: str | None = Field(description="Page of the item below /g/{slug}, if it exists")
    quantity: int = Field(description="Units reserved; above 1 only for a stock")
    starts_on: date
    ends_on: date
    note: str | None
    hints: list[ReservationHintOut]


class ReservationInput(RequestModel):
    """A new reservation of an item."""

    kind: str = Field(ITEM_KIND, max_length=64, description="Loan kind, so far inventar.item")
    object_id: uuid.UUID = Field(description="The item, own or shared with the group")
    starts_on: date
    ends_on: date = Field(description="Not before starts_on, at most a year after it")
    quantity: int = Field(1, ge=1, le=MAX_QUANTITY, description="Above 1 only for a stock")
    note: str | None = Field(None, max_length=MAX_NOTE)


class ReservationPatch(RequestModel):
    """Changes of a reservation; only the fields sent change, the item stays."""

    starts_on: Omittable[date] = None
    ends_on: Omittable[date] = None
    quantity: Omittable[int] = Field(None, ge=1, le=MAX_QUANTITY)
    note: str | None = Field(None, max_length=MAX_NOTE, description="Empty text clears it")


class MaterialChecklistOut(ResponseModel):
    """The checklist "Material" made from the reservations."""

    checklist_id: uuid.UUID
    added: int = Field(description="Items added; 0 when the list had every item already")


class ReferenceLinkOut(ResponseModel):
    """A further page of a linked object."""

    label: str = Field(description="German name, e.g. „Mappe“")
    path: str = Field(description="Path below /g/{slug}")


class ReferenceOut(ResponseModel):
    """A setlist linked to a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    kind: str = Field(description="Kind of the object, noten.setlist")
    object_id: uuid.UUID
    label: str | None = Field(description="Name; empty once the setlist is deleted")
    detail: str | None = Field(description="Occasion, day and place, e.g. „Konzert · 25.04.2027“")
    day: date | None = Field(description="Day of the setlist")
    path: str | None = Field(description="Page of the setlist below /g/{slug}")
    links: list[ReferenceLinkOut] = Field(description="Further pages, the folder („Mappe“)")


class ReferenceInput(RequestModel):
    """A setlist to link."""

    setlist_id: uuid.UUID


# --- Helpers -----------------------------------------------------------------------------------


def require_items(ctx: GroupContext) -> None:
    """Lets a request through only while the inventory is on and readable.

    :param ctx: Group context of the request.
    :raises HTTPException: 404 otherwise.
    """
    if not reservable_kinds(ctx):
        raise HTTPException(status.HTTP_404_NOT_FOUND)


def require_setlists(ctx: GroupContext) -> None:
    """Lets a request through only while the score archive is on and readable.

    :param ctx: Group context of the request.
    :raises HTTPException: 404 otherwise.
    """
    if not reference_kinds(ctx):
        raise HTTPException(status.HTTP_404_NOT_FOUND)


def get_reservation(
    reservation_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningReservation:
    """Loads the reservation of the path from the group.

    :param reservation_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The reservation.
    :raises HTTPException: 404 for a reservation of another group or while the inventory is off.
    """
    require_items(ctx)
    try:
        return reservation_in_group(db, ctx.group, reservation_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_reference(reference_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningReference:
    """Loads the reference of the path from the group.

    :param reference_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The reference.
    :raises HTTPException: 404 for a reference of another group or while the score archive is off.
    """
    require_setlists(ctx)
    try:
        return reference_in_group(db, ctx.group, reference_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ReservationByPath = Annotated[PlanningReservation, Depends(get_reservation)]
ReferenceByPath = Annotated[PlanningReference, Depends(get_reference)]


def reservation_out(row: ReservationRow) -> ReservationOut:
    """Converts a reservation with its item and hints.

    :param row: The row of ``reservation_rows``.
    :return: The response model.
    """
    item = row.reservation
    return ReservationOut(
        id=item.id,
        project_id=item.project_id,
        kind=item.kind,
        object_id=item.object_id,
        object_label=row.target.label if row.target else None,
        object_path=row.target.path if row.target else None,
        quantity=item.quantity,
        starts_on=item.starts_on,
        ends_on=item.ends_on,
        note=item.note,
        hints=[ReservationHintOut(text=hint.text, serious=hint.serious) for hint in row.hints],
    )


def reference_out(row: ReferenceRow) -> ReferenceOut:
    """Converts a reference with its target.

    :param row: The row of ``reference_rows``.
    :return: The response model.
    """
    target = row.target
    return ReferenceOut(
        id=row.reference.id,
        project_id=row.reference.project_id,
        kind=row.reference.kind,
        object_id=row.reference.object_id,
        label=target.label if target else None,
        detail=target.detail or None if target else None,
        day=target.day if target else None,
        path=target.path if target else None,
        links=[ReferenceLinkOut(label=label, path=path) for label, path in target.links]
        if target
        else [],
    )


def _row_of(db: DbSession, ctx: GroupContext, reservation: PlanningReservation) -> ReservationOut:
    """Reads one reservation as the list shows it.

    :param db: Database session.
    :param ctx: Group context.
    :param reservation: The reservation.
    :return: The response model.
    :raises HTTPException: 404 when its kind is not visible to the user.
    """
    project = project_in_group(db, ctx.group, reservation.project_id)
    for row in reservation_rows(db, ctx, project):
        if row.reservation.id == reservation.id:
            return reservation_out(row)
    raise HTTPException(status.HTTP_404_NOT_FOUND)


# --- Reservations ------------------------------------------------------------------------------


@router.get("/projects/{project_id}/reservations")
def list_reservations(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> list[ReservationOut]:
    """Lists the items reserved for the project, with hints.

    :param ctx: Group context of the request.
    :param db: Database session.
    :param project: Project from the path.
    :return: Reservations by first day and name.
    :raises HTTPException: 404 while the inventory is off or not readable.
    """
    require_items(ctx)
    return [reservation_out(row) for row in reservation_rows(db, ctx, project)]


@router.post("/projects/{project_id}/reservations", status_code=status.HTTP_201_CREATED)
def create_reservation_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath, data: ReservationInput
) -> ReservationOut:
    """Reserves an item for a period of the project.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param data: Item, period, units and note.
    :return: The reservation.
    :raises HTTPException: 404 while the inventory is off or not readable, 422 for an item the
        group does not see, a wrong period or units that do not fit.
    """
    require_items(ctx)
    try:
        row = create_reservation(
            db,
            ctx,
            project,
            ReservationValues(
                data.kind, data.object_id, data.starts_on, data.ends_on, data.quantity, data.note
            ),
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return _row_of(db, ctx, row)


@router.get("/reservations/{reservation_id}")
def get_reservation_api(
    ctx: ApiGroupAccess, db: DbSession, reservation: ReservationByPath
) -> ReservationOut:
    """Returns one reservation with its hints.

    :param ctx: Group context of the request.
    :param db: Database session.
    :param reservation: Reservation from the path.
    :return: The reservation.
    """
    return _row_of(db, ctx, reservation)


@router.patch("/reservations/{reservation_id}")
def update_reservation_api(
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    reservation: ReservationByPath,
    data: ReservationPatch,
) -> ReservationOut:
    """Changes period, units or note of a reservation.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param reservation: Reservation from the path.
    :param data: Fields to change.
    :return: The reservation.
    :raises HTTPException: 422 for a wrong period or units that do not fit.
    """
    sent = data.model_fields_set
    values = ReservationValues(
        reservation.kind,
        reservation.object_id,
        data.starts_on if "starts_on" in sent else reservation.starts_on,
        data.ends_on if "ends_on" in sent else reservation.ends_on,
        data.quantity if "quantity" in sent and data.quantity else reservation.quantity,
        data.note if "note" in sent else reservation.note,
    )
    try:
        update_reservation(db, ctx, reservation, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return _row_of(db, ctx, reservation)


@router.delete("/reservations/{reservation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reservation_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, reservation: ReservationByPath
) -> Response:
    """Cancels a reservation; the item is free again.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param reservation: Reservation from the path.
    :return: 204.
    """
    delete_reservation(db, reservation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/reservations/checklist")
def material_checklist_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> MaterialChecklistOut:
    """Makes the checklist "Material" from the reservations, or adds what it lacks.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The checklist and the number of items added.
    :raises HTTPException: 404 while the inventory is off or not readable, 422 without
        reservations.
    """
    require_items(ctx)
    try:
        checklist, added = material_checklist(db, ctx, project)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return MaterialChecklistOut(checklist_id=checklist.id, added=added)


# --- Setlists ----------------------------------------------------------------------------------


@router.get("/projects/{project_id}/setlists")
def list_setlist_links(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> list[ReferenceOut]:
    """Lists the setlists linked to the project.

    :param ctx: Group context of the request.
    :param db: Database session.
    :param project: Project from the path.
    :return: Links by day of the setlist.
    :raises HTTPException: 404 while the score archive is off or not readable.
    """
    require_setlists(ctx)
    return [reference_out(row) for row in reference_rows(db, ctx, project)]


@router.post("/projects/{project_id}/setlists", status_code=status.HTTP_201_CREATED)
def add_setlist_link_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath, data: ReferenceInput
) -> ReferenceOut:
    """Links a setlist of the group to the project.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param data: The setlist.
    :return: The link.
    :raises HTTPException: 404 while the score archive is off or not readable, 422 for a setlist
        of another group or one linked already.
    """
    require_setlists(ctx)
    try:
        row = add_reference(db, ctx, project, SETLIST_KIND, data.setlist_id)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, {"object_id": "setlist_id"}) from error
    db.commit()
    found = [each for each in reference_rows(db, ctx, project) if each.reference.id == row.id]
    return reference_out(found[0])


@router.delete("/references/{reference_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reference_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, reference: ReferenceByPath
) -> Response:
    """Removes the link to a setlist; the setlist stays.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param reference: Reference from the path.
    :return: 204.
    """
    delete_reference(db, reference)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
