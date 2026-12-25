# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of maintenance, repairs and inspections below ``/api/v1/g/{slug}/inventory`` (#212).

The same services as the pages (``maintenance.py``): the list of due items, the records of one
item, adding, changing and deleting a record. Everything needs ``inventar.schreiben`` and stays
with the primary group of the item: an item another group shares, and a record of another group,
answer 404 before the body is read. Whether a shared item is in repair and when its next
inspection is due, every group that sees it reads from ``ItemOut``. Records a member reported under
"Meine Ausrüstung" (#425) say so in ``report`` and who it was in ``reported_by``; a member of the
partner group that issued the item stays unnamed, only ``reported_by_group`` names that group.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    ReportKind,
)
from tutti.modules.inventar.access import WRITE, ApiInventoryWriteAccess
from tutti.modules.inventar.items_api import (
    ItemOut,
    item_attachments,
    item_codes,
    item_out,
    unprocessable,
)
from tutti.modules.inventar.loans import open_item_loans
from tutti.modules.inventar.maintenance import (
    MaintenanceValues,
    create_record,
    delete_record,
    due_entries,
    record_in_group,
    records_of,
    reporter_of,
    update_record,
)
from tutti.modules.inventar.service import InventoryError, item_in_group
from tutti.modules.inventar.sets import visible_parent_ids, visible_part_ids
from tutti.modules.inventar.sharing import visible_items

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class MaintenanceOut(ResponseModel):
    """A service, repair or inspection of an item."""

    id: uuid.UUID
    item_id: uuid.UUID
    kind: MaintenanceKind = Field(description="`maintenance`, `repair` or `inspection`")
    check_kind: str | None = Field(
        None,
        description="Kind of inspection of an `inspection`, one of the `check_kinds` of the "
        "category of the item (#488); empty for other kinds",
    )
    status: MaintenanceStatus = Field(description="`open`, `in_progress`, `done` or `deferred`")
    description: str = Field(description="Damage or work")
    reported_on: date
    done_on: date | None = Field(description="Only for finished records")
    result: str | None
    provider: str | None = Field(description="Company or person who did the work")
    invoice_number: str | None
    cost: Decimal | None = Field(description="Euros with two decimals")
    next_due_on: date | None = Field(
        description="Next inspection as agreed; wins over the interval while it is the latest"
    )
    note: str | None
    report: ReportKind | None = Field(
        description='`damage` or `loss` when a member reported it under "Meine Ausrüstung", '
        "empty for records entered by those who look after the inventory"
    )
    reported_by: str | None = Field(
        description="Name of the member who reported it; empty for other records, for a member "
        "of the partner group that issued the item and once the member left"
    )
    reported_by_group: str | None = Field(
        description="Name of the partner group whose member reported it, empty for the own group"
    )
    report_text: str | None = Field(
        description="Text of the report as the member sent it, never changed; empty for other "
        "records. The member reads only this, never `description`"
    )
    created_at: datetime
    updated_at: datetime


class MaintenanceRecordPage(PageOut[MaintenanceOut]):
    """One page of the records of an item."""


class MaintenanceInput(RequestModel):
    """A new record, or all fields of a changed one."""

    kind: MaintenanceKind
    status: MaintenanceStatus = MaintenanceStatus.OPEN
    description: str = Field(min_length=1, max_length=500)
    reported_on: date | None = Field(None, description="Today when empty; not in the future")
    done_on: date | None = Field(
        None, description="Required for `done`, empty otherwise; not before `reported_on`"
    )
    result: str | None = Field(None, max_length=5000)
    provider: str | None = Field(None, max_length=200)
    invoice_number: str | None = Field(None, max_length=200)
    cost: Decimal | None = Field(None, ge=0, le=Decimal("99999999.99"), decimal_places=2)
    next_due_on: date | None = None
    note: str | None = Field(None, max_length=5000)
    check_kind: str | None = Field(
        None,
        max_length=100,
        description="Kind of inspection, only for `inspection`: one of the `check_kinds` of the "
        "category of the item (#488), dropped for other kinds",
    )


class MaintenancePatch(RequestModel):
    """Changes to a record; fields left out stay, ``null`` clears an optional field."""

    kind: Omittable[MaintenanceKind] = None
    status: Omittable[MaintenanceStatus] = None
    description: Omittable[str] = Field(None, min_length=1, max_length=500)
    reported_on: Omittable[date] = None
    done_on: date | None = None
    result: str | None = Field(None, max_length=5000)
    provider: str | None = Field(None, max_length=200)
    invoice_number: str | None = Field(None, max_length=200)
    cost: Decimal | None = Field(None, ge=0, le=Decimal("99999999.99"), decimal_places=2)
    next_due_on: date | None = None
    note: str | None = Field(None, max_length=5000)
    check_kind: str | None = Field(
        None,
        max_length=100,
        description="Kind of inspection, only for `inspection`: one of the `check_kinds` of the "
        "category of the item (#488), dropped for other kinds",
    )


class DueItemOut(ResponseModel):
    """An item of the list "Fällig"."""

    urgency: Literal["overdue", "due"] | None = Field(
        description="`overdue`, `due` (within 30 days or never checked) or empty when the item "
        "is only in repair"
    )
    item: ItemOut


class DueListOut(ResponseModel):
    """Own items whose inspection is overdue or due, then those only in repair."""

    items: list[DueItemOut]


def record_out(record: InventoryMaintenance) -> MaintenanceOut:
    """Turns a record into its JSON form.

    :param record: The record.
    :return: Response model, with who reported it when a member did (#425).
    """
    reporter = reporter_of(record)
    return MaintenanceOut(
        id=record.id,
        item_id=record.item_id,
        kind=record.kind,
        check_kind=record.check_kind,
        status=record.status,
        description=record.description,
        reported_on=record.reported_on,
        done_on=record.done_on,
        result=record.result,
        provider=record.provider,
        invoice_number=record.invoice_number,
        cost=record.cost,
        next_due_on=record.next_due_on,
        note=record.note,
        report=record.report_kind,
        reported_by=reporter.name if reporter is not None else None,
        reported_by_group=reporter.group_name if reporter is not None else None,
        report_text=record.report_text,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def get_own_item(item_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> InventoryItem:
    """Loads the item of the path, restricted to the primary group, then checks the permission.

    :param item_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group, also a shared one; 403 without
        ``inventar.schreiben``.
    """
    try:
        item = item_in_group(db, ctx.group, item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    require_write(ctx)
    return item


OwnItem = Annotated[InventoryItem, Depends(get_own_item)]


def get_record(
    maintenance_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> InventoryMaintenance:
    """Loads the record of the path, restricted to the group, then checks the permission.

    :param maintenance_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The record.
    :raises HTTPException: 404 for a record of another group, 403 without
        ``inventar.schreiben``.
    """
    try:
        record = record_in_group(db, ctx.group, maintenance_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    require_write(ctx)
    return record


RecordByPath = Annotated[InventoryMaintenance, Depends(get_record)]


def require_write(ctx: GroupContext) -> None:
    """Checks that the member may write the inventory.

    :param ctx: Group context of the request.
    :raises HTTPException: 403 without ``inventar.schreiben``.
    """
    if not ctx.can(WRITE):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


def values_of(data: MaintenanceInput) -> MaintenanceValues:
    """Turns a request body into the values for the service.

    :param data: Body of the request.
    :return: Values for ``create_record`` or ``update_record``.
    """
    return MaintenanceValues(**data.model_dump())


@router.get("/maintenance")
def list_due(ctx: ApiInventoryWriteAccess, db: DbSession) -> DueListOut:
    """Lists the own items whose inspection is overdue or due within 30 days, or in repair.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: Overdue first, then due, then only in repair.
    """
    own = {visible.item.id: visible for visible in visible_items(db, ctx.group, shared=False)}
    entries = due_entries(db, [visible.item for visible in own.values()])
    loans = open_item_loans(db, [entry.item.id for entry in entries])
    parts = visible_part_ids(db, ctx.group, [entry.item.id for entry in entries])
    parents = visible_parent_ids(db, ctx.group, [entry.item for entry in entries])
    codes = item_codes(db, ctx.group, [own[entry.item.id] for entry in entries])
    attachments = item_attachments(db, ctx, [own[entry.item.id] for entry in entries])
    return DueListOut(
        items=[
            DueItemOut(
                urgency=entry.urgency,  # type: ignore[arg-type]
                item=item_out(
                    ctx,
                    own[entry.item.id],
                    loans.get(entry.item.id, []),
                    entry.state,
                    parts.get(entry.item.id),
                    parents.get(entry.item.id),
                    codes.get(entry.item.id),
                    attachments.get(entry.item.id, ()),
                ),
            )
            for entry in entries
        ]
    )


@router.get("/items/{item_id}/maintenance")
def list_records(
    ctx: ApiGroupAccess, db: DbSession, item: OwnItem, paging: Paging
) -> MaintenanceRecordPage:
    """Lists the records of an item, open ones first, then the newest.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item: Own item from the path.
    :param paging: The page.
    :return: The records.
    """
    return MaintenanceRecordPage(**paging.cut(records_of(db, item), record_out))


@router.post("/items/{item_id}/maintenance", status_code=status.HTTP_201_CREATED)
def post_record(
    data: MaintenanceInput, ctx: ApiGroupAccess, db: DbSession, item: OwnItem
) -> MaintenanceOut:
    """Adds a record to an item; a finished service or inspection sets its last inspection.

    :param data: Values of the record.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item: Own item from the path.
    :return: The new record.
    :raises HTTPException: 422 for a value a record cannot take or a retired item.
    """
    try:
        record = create_record(db, item, values_of(data))
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return record_out(record)


@router.patch("/maintenance/{maintenance_id}")
def patch_record(
    data: MaintenancePatch, ctx: ApiGroupAccess, db: DbSession, record: RecordByPath
) -> MaintenanceOut:
    """Changes a record; fields left out stay as they are.

    :param data: Fields to change.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param record: Record from the path.
    :return: The changed record.
    :raises HTTPException: 422 for a value a record cannot take.
    """
    sent = data.model_fields_set
    merged = {
        name: getattr(data if name in sent else record, name)
        for name in MaintenanceInput.model_fields
    }
    try:
        # A record always has these; ``reported_on`` would silently become today otherwise
        for required in ("kind", "status", "description", "reported_on"):
            if merged[required] is None:
                raise InventoryError(_("Dieses Feld lässt sich nicht leeren."), field=required)
        update_record(db, record, MaintenanceValues(**merged))
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return record_out(record)


@router.delete("/maintenance/{maintenance_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_record(ctx: ApiGroupAccess, db: DbSession, record: RecordByPath) -> Response:
    """Deletes a record made by mistake; the history of the item keeps it.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param record: Record from the path.
    :return: Empty answer.
    """
    delete_record(db, record)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
