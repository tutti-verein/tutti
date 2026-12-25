# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the links of a project to other modules (#453): material and setlists.

The project page shows the reserved material and the setlists (``routes.show_project``); here
are the forms to reserve an item for a period, change or cancel a reservation, make the checklist
"Material" from the reservations and link or unlink a setlist. The inventory and the score archive
are reached only through what they announce in their ``ModuleSpec`` (``module_links``): while one
of them is off for the group or the user may not read it, its forms answer 404 like an unknown
page. Every form needs ``organisation.schreiben``; a project, reservation or reference of another
group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.loans.kinds import LoanKind, LoanObject
from tutti.models import PlanningProject, PlanningReference, PlanningReservation
from tutti.modules import reservable_kind, usable_reference_kind
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.module_links import (
    MAX_NOTE,
    ReservationValues,
    add_reference,
    create_reservation,
    default_period,
    delete_reference,
    delete_reservation,
    material_checklist,
    reference_in_group,
    reservation_in_group,
    search_objects,
    search_references,
    update_reservation,
)
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError, project_in_group
from tutti.references.kinds import ReferenceKind
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# The kinds the pages offer; the API takes any reservable kind or kind of reference
ITEM_KIND = "inventar.item"
SETLIST_KIND = "noten.setlist"


class ReservationForm(SeenForm):
    """Fields of the form of a reservation, as text."""

    object_id: str = ""
    starts_on: str = ""
    ends_on: str = ""
    quantity: str = "1"
    note: str = ""


class ReferenceForm(BaseModel):
    """The object to link to a project."""

    object_id: str = ""


def _item_kind(ctx: GroupContext) -> LoanKind:
    """Finds the kind of inventory items, while the user may see it.

    :param ctx: Group context of the request.
    :return: The kind.
    :raises HTTPException: 404 while the inventory is off or not readable.
    """
    kind = reservable_kind(ctx, ITEM_KIND)
    if kind is None:
        raise not_found()
    return kind


def _setlist_kind(ctx: GroupContext) -> ReferenceKind:
    """Finds the kind of setlists, while the user may see it.

    :param ctx: Group context of the request.
    :return: The kind.
    :raises HTTPException: 404 while the score archive is off or not readable.
    """
    kind = usable_reference_kind(ctx, SETLIST_KIND)
    if kind is None:
        raise not_found()
    return kind


def get_reservation(
    reservation_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> PlanningReservation:
    """Loads the reservation of the path from the group.

    :param reservation_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The reservation.
    :raises HTTPException: 404 for a reservation of another group.
    """
    try:
        return reservation_in_group(db, ctx.group, reservation_id)
    except LookupError:
        raise not_found() from None


def get_reference(reference_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningReference:
    """Loads the reference of the path from the group.

    :param reference_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The reference.
    :raises HTTPException: 404 for a reference of another group.
    """
    try:
        return reference_in_group(db, ctx.group, reference_id)
    except LookupError:
        raise not_found() from None


ReservationByPath = Annotated[PlanningReservation, Depends(get_reservation)]
ReferenceByPath = Annotated[PlanningReference, Depends(get_reference)]


def _uuid_of(value: str) -> uuid.UUID | None:
    """Reads an id from a form field.

    :param value: Text of the field.
    :return: The id, ``None`` for an empty or unreadable one.
    """
    try:
        return uuid.UUID(value.strip()) if value.strip() else None
    except ValueError:
        return None


def _quantity(value: str) -> int:
    """Reads the units of a reservation.

    :param value: Text of the field, empty for 1.
    :return: The number.
    :raises PlanningError: for text that is no whole number.
    """
    try:
        return int(value.strip() or "1")
    except ValueError:
        raise PlanningError(_("Bitte eine ganze Zahl angeben."), "quantity") from None


def _values(kind: LoanKind, form: ReservationForm) -> ReservationValues:
    """Turns the sent form into values for the service.

    :param kind: Kind of the object.
    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return ReservationValues(
        kind=kind.key,
        object_id=_uuid_of(form.object_id),
        starts_on=_day(form.starts_on, "starts_on"),
        ends_on=_day(form.ends_on, "ends_on"),
        quantity=_quantity(form.quantity),
        note=form.note,
    )


def material_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the material section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#material``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#material"


def render_reservation_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    kind: LoanKind,
    form: ReservationForm,
    *,
    query: str = "",
    reservation: PlanningReservation | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to reserve an item or change a reservation.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the reservation.
    :param kind: Kind of the object.
    :param form: Values to show.
    :param query: Search text for items, new reservations only.
    :param reservation: The reservation being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    org = f"/g/{ctx.group.slug}/organisation"
    found: dict[uuid.UUID, LoanObject] = {}
    chosen = _uuid_of(form.object_id) or (reservation.object_id if reservation else None)
    if chosen is not None:
        found.update(kind.describe(db, ctx.group.id, [chosen]))
    if reservation is None:
        found.update(search_objects(db, ctx, kind, query))
    stocks = dict(kind.stocks(db, list(found), False)) if kind.stocks and found else {}
    return templates.TemplateResponse(
        request,
        "organisation/reservation_form.html",
        {
            "ctx": ctx,
            "project": project,
            "kind": kind,
            "reservation": reservation,
            "values": form,
            "query": query,
            "results": list(found.items()),
            "chosen": str(chosen) if chosen else "",
            "stocks": stocks,
            "errors": errors or {},
            "max_note": MAX_NOTE,
            "action": f"{org}/reservations/{reservation.id}"
            if reservation
            else f"{project_path(ctx, project)}/reservations",
            "search_action": f"{project_path(ctx, project)}/reservations/new",
            "back": material_anchor(ctx, project.id),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/reservations/new", response_class=HTMLResponse)
def new_reservation(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    q: Annotated[str, Query(max_length=200)] = "",
    object_id: Annotated[str, Query(max_length=64)] = "",
) -> HTMLResponse:
    """Shows the form to reserve an item for the project, with a search for items.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param q: Search text for items.
    :param object_id: An item chosen already.
    :return: The page; the period starts as the event days.
    :raises HTTPException: 404 while the inventory is off or not readable.
    """
    kind = _item_kind(ctx)
    start, end = default_period(project)
    form = ReservationForm(
        object_id=object_id, starts_on=start.isoformat(), ends_on=end.isoformat()
    )
    return render_reservation_form(request, ctx, db, project, kind, form, query=q)


@router.post("/projects/{project_id}/reservations", response_model=None)
def create_reservation_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ReservationForm, Form()],
) -> Response:
    """Reserves an item for the project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the material of the project, or the form with errors.
    :raises HTTPException: 404 while the inventory is off or not readable.
    """
    kind = _item_kind(ctx)
    try:
        create_reservation(db, ctx, project, _values(kind, form))
    except PlanningError as error:
        db.rollback()
        return render_reservation_form(
            request, ctx, db, project, kind, form, errors={error.field or "object_id": str(error)}
        )
    db.commit()
    flash(request, _("Vorgemerkt."))
    return redirect_to(material_anchor(ctx, project.id))


def _project_of(db: DbSession, ctx: GroupContext, project_id: uuid.UUID) -> PlanningProject:
    """Loads the project of a reservation or reference.

    :param db: Database session.
    :param ctx: Group context.
    :param project_id: Id of the project, from a row of the same group.
    :return: The project.
    """
    return project_in_group(db, ctx.group, project_id)


def reservation_form_of(reservation: PlanningReservation) -> ReservationForm:
    """Fills the form with the values of a reservation.

    :param reservation: The object.
    :return: The form.
    """
    return ReservationForm(
        object_id=str(reservation.object_id),
        starts_on=reservation.starts_on.isoformat(),
        ends_on=reservation.ends_on.isoformat(),
        quantity=str(reservation.quantity),
        note=reservation.note or "",
    )


@router.get("/reservations/{reservation_id}/edit", response_class=HTMLResponse)
def edit_reservation(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    reservation: ReservationByPath,
) -> HTMLResponse:
    """Shows the form to change period, units and note of a reservation.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param reservation: Reservation from the path.
    :return: The page.
    :raises HTTPException: 404 while the module of the object is off or not readable.
    """
    kind = reservable_kind(ctx, reservation.kind)
    if kind is None:
        raise not_found()
    form = reservation_form_of(reservation).stamped()
    project = _project_of(db, ctx, reservation.project_id)
    return render_reservation_form(request, ctx, db, project, kind, form, reservation=reservation)


@router.post("/reservations/{reservation_id}", response_model=None)
def update_reservation_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    reservation: ReservationByPath,
    form: Annotated[ReservationForm, Form()],
) -> Response:
    """Changes period, units and note of a reservation.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param reservation: Reservation from the path.
    :param form: The sent form; the item stays.
    :return: Redirect to the material of the project, or the form with errors.
    :raises HTTPException: 404 while the module of the object is off or not readable.
    """
    kind = reservable_kind(ctx, reservation.kind)
    if kind is None:
        raise not_found()
    project = _project_of(db, ctx, reservation.project_id)
    try:
        refuse_stale(db, ctx.group.id, form, lambda: reservation_form_of(reservation))
        update_reservation(db, ctx, reservation, _values(kind, form))
    except PlanningError as error:
        db.rollback()
        return render_reservation_form(
            request,
            ctx,
            db,
            project,
            kind,
            form,
            reservation=reservation,
            errors={error.field or "starts_on": str(error)},
        )
    db.commit()
    flash(request, _("Vormerkung gespeichert."))
    return redirect_to(material_anchor(ctx, project.id))


@router.post("/reservations/{reservation_id}/delete", response_model=None)
def delete_reservation_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    reservation: ReservationByPath,
) -> Response:
    """Cancels a reservation; the item is free again.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param reservation: Reservation from the path.
    :return: Redirect to the material of the project.
    """
    project_id = reservation.project_id
    delete_reservation(db, reservation)
    db.commit()
    flash(request, _("Vormerkung aufgehoben."))
    return redirect_to(material_anchor(ctx, project_id))


@router.post("/projects/{project_id}/reservations/checklist", response_model=None)
def material_checklist_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
) -> Response:
    """Makes the checklist "Material" from the reservations of the project (#447).

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: Redirect to the checklist, or back to the material without reservations.
    :raises HTTPException: 404 while the inventory is off or not readable.
    """
    _item_kind(ctx)
    try:
        checklist, added = material_checklist(db, ctx, project)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error))
        return redirect_to(material_anchor(ctx, project.id))
    db.commit()
    flash(
        request,
        _("Checkliste „{name}“: {count} Punkte dazu.").format(name=checklist.name, count=added),
    )
    return redirect_to(f"/g/{ctx.group.slug}/organisation/checklists/{checklist.id}")


@router.get("/projects/{project_id}/setlists/new", response_class=HTMLResponse)
def new_setlist_link(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    q: Annotated[str, Query(max_length=200)] = "",
    error: str | None = None,
) -> HTMLResponse:
    """Shows the setlists of the group to link one to the project, the coming ones first.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param q: Part of the name.
    :param error: Message after a refused link.
    :return: The page.
    :raises HTTPException: 404 while the score archive is off or not readable.
    """
    kind = _setlist_kind(ctx)
    return templates.TemplateResponse(
        request,
        "organisation/setlist_link.html",
        {
            "ctx": ctx,
            "project": project,
            "kind": kind,
            "query": q,
            "results": list(search_references(db, ctx, kind, q).items()),
            "error": error,
            "action": f"{project_path(ctx, project)}/setlists",
            "back": f"{project_path(ctx, project)}#setlists",
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.post("/projects/{project_id}/setlists", response_model=None)
def add_setlist_link(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ReferenceForm, Form()],
) -> Response:
    """Links a setlist to the project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: The chosen setlist.
    :return: Redirect to the setlists of the project, or the list with the message.
    :raises HTTPException: 404 while the score archive is off or not readable.
    """
    kind = _setlist_kind(ctx)
    try:
        add_reference(db, ctx, project, kind.key, _uuid_of(form.object_id))
    except PlanningError as error:
        db.rollback()
        return new_setlist_link(request, ctx, db, project, error=str(error))
    db.commit()
    flash(request, _("Setlist verknüpft."))
    return redirect_to(f"{project_path(ctx, project)}#setlists")


@router.post("/references/{reference_id}/delete", response_model=None)
def delete_reference_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    reference: ReferenceByPath,
) -> Response:
    """Removes a link to a setlist; the setlist itself stays.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param reference: Reference from the path.
    :return: Redirect to the setlists of the project.
    """
    project_id = reference.project_id
    delete_reference(db, reference)
    db.commit()
    flash(request, _("Verknüpfung entfernt."))
    return redirect_to(f"/g/{ctx.group.slug}/organisation/projects/{project_id}#setlists")
