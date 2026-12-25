# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bought items and paid repairs as sources of the bookkeeping (#697).

An item with a cost and a day of purchase and a finished maintenance record with a cost become
proposals for entries. The receipt of a purchase is the document marked as its invoice, that of a
repair the oldest document linked to the record. The module knows nothing of the books, see
``tutti.accounting_sources``.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import date

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from tutti.accounting_sources.kinds import AccountingSource, SourceFacts, SourceFile, Touch
from tutti.accounting_sources.rows import is_new, matters, values_around
from tutti.i18n import _l
from tutti.models import (
    AttachmentKind,
    InventoryAttachment,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceStatus,
)
from tutti.modules.inventar.access import READ, WRITE
from tutti.modules.inventar.attachment_storage import file_key
from tutti.modules.inventar.loans import path_of

ITEM_SOURCE = "inventar.item"
MAINTENANCE_SOURCE = "inventar.maintenance"

ITEM_FIELDS = (
    "group_id",
    "purchase_cost",
    "purchase_date",
    "purchase_shop",
    "invoice_number",
)
MAINTENANCE_FIELDS = (
    "group_id",
    "cost",
    "status",
    "done_on",
    "provider",
    "invoice_number",
    "description",
)
FILE_FIELDS = ("group_id", "stored_name", "purchase_receipt", "maintenance_id")
# Stored names of attachments are new for every upload, so an attachment never changes its file
MAX_TITLE = 200
# Somebody else may have changed a row since this session read it
FRESH = {"populate_existing": True}


def _file(attachment: InventoryAttachment | None) -> SourceFile | None:
    """Describes the receipt of a purchase or repair.

    :param attachment: The document.
    :return: Its file, ``None`` without one.
    """
    if attachment is None:
        return None
    return SourceFile(file_key(attachment), attachment.filename, attachment.content_type)


def _item_touched(session: Session, row: object) -> Iterable[Touch]:
    """Tells which purchase a row changes: the item itself or the document marked as its invoice.

    :param session: Session being flushed.
    :param row: An item or an attachment.
    :return: The item or nothing.
    """
    if isinstance(row, InventoryItem):
        if matters(session, row, ITEM_FIELDS) and not (is_new(row) and row.purchase_cost is None):
            yield Touch(row.group_id, row)
    elif isinstance(row, InventoryAttachment):
        marked = True in values_around(row, "purchase_receipt")
        if marked and matters(session, row, FILE_FIELDS):
            yield Touch(row.group_id, row.item_id)


def _maintenance_touched(session: Session, row: object) -> Iterable[Touch]:
    """Tells which records a row changes: the record itself, its documents or its item.

    :param session: Session being flushed.
    :param row: A record, an attachment or an item.
    :return: The records.
    """
    if isinstance(row, InventoryMaintenance):
        if matters(session, row, MAINTENANCE_FIELDS) and not (is_new(row) and row.cost is None):
            yield Touch(row.group_id, row)
    elif isinstance(row, InventoryAttachment):
        if matters(session, row, FILE_FIELDS):
            for record_id in values_around(row, "maintenance_id"):
                yield Touch(row.group_id, record_id)
    elif isinstance(row, InventoryItem) and (
        row in session.deleted or inspect(row).attrs.group_id.history.has_changes()
    ):
        # The database removes the records of a deleted item and ``history.py`` moves those of an
        # item that goes to another group, no event of theirs fires
        for record_id in session.connection().scalars(
            select(InventoryMaintenance.id).where(
                InventoryMaintenance.item_id == row.id, InventoryMaintenance.cost.is_not(None)
            )
        ):
            yield Touch(row.group_id, record_id)


def _load_items(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Looks up what items cost.

    :param db: Database session.
    :param ids: Ids of items.
    :return: The facts by id.
    """
    receipts = {
        each.item_id: each
        for each in db.scalars(
            select(InventoryAttachment).where(
                InventoryAttachment.item_id.in_(ids), InventoryAttachment.purchase_receipt
            ),
            execution_options=FRESH,
        )
    }
    return {
        item.id: SourceFacts(
            id=item.id,
            group_id=item.group_id,
            title=f"{item.name} ({item.number})",
            path=path_of(item),
            amount=item.purchase_cost,
            occurred_on=item.purchase_date,
            counterparty=item.purchase_shop or "",
            reference=item.invoice_number or "",
            file=_file(receipts.get(item.id)),
        )
        for item in db.scalars(
            select(InventoryItem).where(InventoryItem.id.in_(ids)), execution_options=FRESH
        )
    }


def _load_maintenance(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Looks up what maintenance records cost; one that is not finished has no amount yet.

    :param db: Database session.
    :param ids: Ids of records.
    :return: The facts by id.
    """
    receipts: dict[uuid.UUID, InventoryAttachment] = {}
    for each in db.scalars(
        select(InventoryAttachment)
        .where(
            InventoryAttachment.maintenance_id.in_(ids),
            InventoryAttachment.kind == AttachmentKind.DOCUMENT,
        )
        .order_by(InventoryAttachment.created_at, InventoryAttachment.id),
        execution_options=FRESH,
    ):
        assert each.maintenance_id is not None
        receipts.setdefault(each.maintenance_id, each)
    return {
        record.id: SourceFacts(
            id=record.id,
            group_id=item.group_id,
            title=f"{item.name} ({item.number}): {record.description}"[:MAX_TITLE],
            path=f"{path_of(item)}/maintenance/{record.id}",
            amount=record.cost if record.status == MaintenanceStatus.DONE else None,
            occurred_on=record.done_on,
            counterparty=record.provider or "",
            reference=record.invoice_number or "",
            file=_file(receipts.get(record.id)),
        )
        for record, item in db.execute(
            select(InventoryMaintenance, InventoryItem)
            .join(InventoryItem, InventoryItem.id == InventoryMaintenance.item_id)
            .where(InventoryMaintenance.id.in_(ids)),
            execution_options=FRESH,
        ).tuples()
    }


def _find_items(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the items bought in a period, also those retired since.

    :param db: Database session.
    :param group_ids: Groups to look in.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    return db.scalars(
        select(InventoryItem.id).where(
            InventoryItem.group_id.in_(group_ids),
            InventoryItem.purchase_cost > 0,
            InventoryItem.purchase_date.between(first, last),
        )
    ).all()


def _find_maintenance(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the maintenance records with a cost finished in a period.

    :param db: Database session.
    :param group_ids: Groups to look in.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    return db.scalars(
        select(InventoryMaintenance.id).where(
            InventoryMaintenance.group_id.in_(group_ids),
            InventoryMaintenance.status == MaintenanceStatus.DONE,
            InventoryMaintenance.cost > 0,
            InventoryMaintenance.done_on.between(first, last),
        )
    ).all()


ITEM_PURCHASES = AccountingSource(
    kind=ITEM_SOURCE,
    topic="item_purchase",
    label=_l("Kauf von Inventar"),
    permission=WRITE,
    read_permission=READ,
    models=(InventoryItem, InventoryAttachment),
    touched=_item_touched,
    load=_load_items,
    find=_find_items,
)
REPAIRS = AccountingSource(
    kind=MAINTENANCE_SOURCE,
    topic="repair",
    label=_l("Wartung und Reparatur"),
    permission=WRITE,
    # The page of a record is its form
    read_permission=WRITE,
    models=(InventoryMaintenance, InventoryAttachment, InventoryItem),
    touched=_maintenance_touched,
    load=_load_maintenance,
    find=_find_maintenance,
)
