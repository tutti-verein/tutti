# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of maintenance, repairs and inspections (#212): the list "Fällig" and the records.

``/g/{slug}/inventory/maintenance`` lists the reports of damage and loss members sent under "Meine
Ausrüstung" that are not dealt with yet (#425), the own items whose inspection is overdue or due
soon and those in repair, with the costs of the year by month and category. The records of one
item live below its page, ``/g/{slug}/inventory/{type_path}/{item_id}/maintenance``. Everything
needs ``inventar.schreiben`` and stays with the primary group of the item, like the history: an item
another group shares answers 404, a record of another item or group too. The router comes before
the item routes, whose ``/{type_path}`` would catch ``/maintenance`` otherwise.

An inspection names its kind from the list of the category of the item (#488, ``check_kind``);
the form offers the select only when the category lists kinds.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import InventoryMaintenance, MaintenanceKind, MaintenanceStatus
from tutti.modules.inventar.access import WRITE, InventoryWriteAccess
from tutti.modules.inventar.damage import open_reports
from tutti.modules.inventar.field_values import find_option
from tutti.modules.inventar.forms import form_day, form_field
from tutti.modules.inventar.item_routes import AreaByPath, ItemByPath, item_path
from tutti.modules.inventar.maintenance import (
    DUE_SOON_DAYS,
    KIND_LABELS,
    OPEN_STATUSES,
    REPORT_LABELS,
    STATUS_LABELS,
    MaintenanceValues,
    costs_of_year,
    create_record,
    delete_record,
    due_entries,
    record_in_group,
    record_kinds,
    reporter_of,
    update_record,
)
from tutti.modules.inventar.service import InventoryError
from tutti.modules.inventar.sharing import VisibleItem, visible_items
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemType
from tutti.purchase import PurchaseError, format_cost, parse_cost
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])


class MaintenanceForm(BaseModel):
    """Fields of the record form, all as entered."""

    kind: str = MaintenanceKind.REPAIR.value
    status: str = MaintenanceStatus.OPEN.value
    description: str = ""
    reported_on: str = ""
    done_on: str = ""
    result: str = ""
    provider: str = ""
    invoice_number: str = ""
    cost: str = ""
    next_due_on: str = ""
    note: str = ""
    check_kind: str = ""


def read_maintenance_form(form: MaintenanceForm) -> MaintenanceValues:
    """Checks the record form and turns it into the values for the service.

    :param form: The sent form.
    :return: Values for ``create_record`` or ``update_record``.
    :raises InventoryError: for a value that cannot be read, naming its field.
    """
    try:
        kind = MaintenanceKind(form.kind)
    except ValueError:
        raise InventoryError(_("Diese Art gibt es nicht."), field="kind") from None
    try:
        record_status = MaintenanceStatus(form.status)
    except ValueError:
        raise InventoryError(_("Diesen Status gibt es nicht."), field="status") from None
    try:
        cost = parse_cost(form.cost)
    except PurchaseError:
        raise InventoryError(
            _("Die Kosten bitte als Betrag angeben, zum Beispiel 120,00."), field="cost"
        ) from None
    return MaintenanceValues(
        kind=kind,
        status=record_status,
        description=form.description,
        reported_on=form_day(form.reported_on, "reported_on", _("Gemeldet am")),
        done_on=form_day(form.done_on, "done_on", _("Erledigt am")),
        result=form.result,
        provider=form.provider,
        invoice_number=form.invoice_number,
        cost=cost,
        next_due_on=form_day(form.next_due_on, "next_due_on", _("Nächste Prüfung")),
        note=form.note,
        check_kind=form.check_kind,
    )


def form_of(record: InventoryMaintenance) -> MaintenanceForm:
    """Fills the form with the values of a record.

    :param record: The record.
    :return: The form with every value as text.
    """
    return MaintenanceForm(
        kind=record.kind.value,
        status=record.status.value,
        description=record.description,
        reported_on=record.reported_on.isoformat(),
        done_on=record.done_on.isoformat() if record.done_on else "",
        result=record.result or "",
        provider=record.provider or "",
        invoice_number=record.invoice_number or "",
        cost=format_cost(record.cost),
        next_due_on=record.next_due_on.isoformat() if record.next_due_on else "",
        note=record.note or "",
        check_kind=record.check_kind or "",
    )


def get_own_item(ctx: GroupAccess, visible: ItemByPath) -> VisibleItem:
    """Keeps the records to the primary group and to those who may write.

    :param ctx: Group context of the request.
    :param visible: Item from the path, already checked against the group and the area.
    :return: The item.
    :raises HTTPException: 404 for an item another group shares, 403 without
        ``inventar.schreiben``.
    """
    if visible.shared:
        raise not_found()
    if not ctx.can(WRITE):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return visible


OwnItemByPath = Annotated[VisibleItem, Depends(get_own_item)]


def get_record(
    maintenance_id: uuid.UUID, ctx: GroupAccess, db: DbSession, visible: OwnItemByPath
) -> InventoryMaintenance:
    """Loads the record of the path, which must belong to the item of the path.

    :param maintenance_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Own item from the path.
    :return: The record.
    :raises HTTPException: 404 for a record of another group or item.
    """
    try:
        record = record_in_group(db, ctx.group, maintenance_id)
    except LookupError:
        raise not_found() from None
    if record.item_id != visible.item.id:
        raise not_found()
    return record


RecordByPath = Annotated[InventoryMaintenance, Depends(get_record)]


def render_form(
    request: Request,
    ctx: GroupContext,
    area: ItemType,
    visible: VisibleItem,
    values: MaintenanceForm,
    *,
    record: InventoryMaintenance | None = None,
    error: InventoryError | None = None,
) -> HTMLResponse:
    """Renders the record form, with status 400 when an error is shown.

    :param request: Current request.
    :param ctx: Group context of a member who may write.
    :param area: Area of the item.
    :param visible: The item.
    :param values: Values to show.
    :param record: The record being changed, ``None`` for a new one.
    :param error: Error to show at its field, or above the form.
    :return: Rendered form.
    """
    field = form_field(error) if error else ""
    kinds = record_kinds(visible.item)
    chosen = values.check_kind.strip()
    return templates.TemplateResponse(
        request,
        "inventory/maintenance_form.html",
        {
            "ctx": ctx,
            "area": area,
            "item": visible.item,
            "record": record,
            # Who reported it under "Meine Ausrüstung" (#425), shown above the form
            "reporter": reporter_of(record) if record is not None else None,
            "report_labels": REPORT_LABELS,
            "values": values,
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            # Kinds of inspection of the category (#488); a kind outside the list stays offered
            "check_kinds": kinds
            + ([chosen] if chosen and find_option(kinds, chosen) is None else []),
            "today": today(),
            "item_path": item_path(ctx, area, visible.item.id),
            "errors": {field: str(error)} if error and field else {},
            "error": str(error) if error and not field else None,
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/maintenance", response_class=HTMLResponse)
def due_list(request: Request, ctx: InventoryWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows open reports of members, own items due or overdue, those in repair and the costs.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    own = [visible.item for visible in visible_items(db, ctx.group, shared=False)]
    entries = due_entries(db, own)
    repair_ids = [entry.item.id for entry in entries if entry.state.in_repair]
    open_repairs: dict[uuid.UUID, InventoryMaintenance] = {}
    if repair_ids:
        for record in db.scalars(
            select(InventoryMaintenance)
            .where(
                InventoryMaintenance.item_id.in_(repair_ids),
                InventoryMaintenance.kind == MaintenanceKind.REPAIR,
                InventoryMaintenance.status.in_(OPEN_STATUSES),
            )
            .order_by(
                InventoryMaintenance.reported_on,
                InventoryMaintenance.created_at,
                InventoryMaintenance.id,
            )
        ):
            open_repairs.setdefault(record.item_id, record)
    reports = open_reports(db, ctx.group)
    year = today().year
    months, by_category, total = costs_of_year(db, ctx.group, year)
    return templates.TemplateResponse(
        request,
        "inventory/maintenance.html",
        {
            "ctx": ctx,
            "entries": entries,
            "open_repairs": open_repairs,
            "reports": reports,
            "report_labels": REPORT_LABELS,
            "paths": {
                item.id: item_path(ctx, TYPES_BY_KEY[item.area], item.id)
                for item in [entry.item for entry in entries] + [sent.item for sent in reports]
            },
            "status_labels": STATUS_LABELS,
            "due_days": DUE_SOON_DAYS,
            "year": year,
            "cost_months": months,
            "cost_categories": by_category,
            "cost_total": total,
            "today": today(),
        },
    )


@router.get("/{type_path}/{item_id}/maintenance/new", response_class=HTMLResponse)
def new_record_form(
    request: Request, ctx: GroupAccess, area: AreaByPath, visible: OwnItemByPath
) -> HTMLResponse:
    """Shows the empty form for a new record of an item.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param area: Area from the path.
    :param visible: Own item from the path.
    :return: Rendered form; reported today, as an open repair.
    """
    return render_form(
        request, ctx, area, visible, MaintenanceForm(reported_on=today().isoformat())
    )


@router.post("/{type_path}/{item_id}/maintenance", response_model=None)
def create_record_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: OwnItemByPath,
    form: Annotated[MaintenanceForm, Form()],
) -> Response:
    """Adds a record to an item.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Own item from the path.
    :param form: Sent form.
    :return: Redirect to the item, or the form with the error at its field.
    """
    try:
        record = create_record(db, visible.item, read_maintenance_form(form))
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, area, visible, form, error=error)
    db.commit()
    flash(request, _("{kind} eingetragen.").format(kind=KIND_LABELS[record.kind]))
    return redirect_to(f"{item_path(ctx, area, visible.item.id)}#wartung")


@router.get("/{type_path}/{item_id}/maintenance/{maintenance_id}", response_class=HTMLResponse)
def edit_record_form(
    request: Request,
    ctx: GroupAccess,
    area: AreaByPath,
    visible: OwnItemByPath,
    record: RecordByPath,
) -> HTMLResponse:
    """Shows the form of a record.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param area: Area from the path.
    :param visible: Own item from the path.
    :param record: Record from the path, of this item.
    :return: Rendered form.
    """
    return render_form(request, ctx, area, visible, form_of(record), record=record)


@router.post("/{type_path}/{item_id}/maintenance/{maintenance_id}", response_model=None)
def update_record_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: OwnItemByPath,
    record: RecordByPath,
    form: Annotated[MaintenanceForm, Form()],
) -> Response:
    """Changes a record.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Own item from the path.
    :param record: Record from the path, of this item.
    :param form: Sent form.
    :return: Redirect to the item, or the form with the error at its field.
    """
    try:
        update_record(db, record, read_maintenance_form(form))
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, area, visible, form, record=record, error=error)
    db.commit()
    flash(request, _("Eintrag gespeichert."))
    return redirect_to(f"{item_path(ctx, area, visible.item.id)}#wartung")


@router.post("/{type_path}/{item_id}/maintenance/{maintenance_id}/delete", response_model=None)
def delete_record_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: OwnItemByPath,
    record: RecordByPath,
) -> Response:
    """Deletes a record made by mistake; the history keeps it.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Own item from the path.
    :param record: Record from the path, of this item.
    :return: Redirect to the item.
    """
    delete_record(db, record)
    db.commit()
    flash(request, _("Eintrag gelöscht."))
    return redirect_to(f"{item_path(ctx, area, visible.item.id)}#wartung")
