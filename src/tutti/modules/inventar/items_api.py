# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the items and categories below ``/api/v1/g/{slug}/inventory`` (#202).

The app reads and keeps the inventory like the web pages, with the same services: items load
only through ``sharing.search_items``, ``sharing.item_for_group`` and
``sharing.items_by_number``, so items other groups share appear with their owner and level, and
an item the group does not see answers 404. What a member may do with a shared item is the level
of the grant and their own permissions (``sharing.allowed_permissions``); deleting stays with the
primary group. Reading needs ``inventar.lesen`` (checked by the module registry), writing
``inventar.schreiben``. Purchase data is shown only to members who may change the item, like on
its page.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.links.service import links_for, may_create_links
from tutti.loans.api import LoanOut, loan_out
from tutti.models import (
    AccountState,
    AttachmentKind,
    Group,
    InventoryAttachment,
    InventoryCategory,
    InventoryItem,
    ItemCondition,
    Loan,
)
from tutti.modules.inventar.access import ISSUE, WRITE, ApiInventoryWriteAccess
from tutti.modules.inventar.attachments import attachments_of, may_see_documents
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.loans import label_of, open_item_loans
from tutti.modules.inventar.maintenance import CheckState, check_states
from tutti.modules.inventar.service import (
    InventoryConflict,
    InventoryError,
    ItemValues,
    categories,
    category_in_group,
    create_category,
    create_item,
    delete_category,
    delete_item,
    ensure_default_categories,
    restore_item,
    retire_item,
    update_category,
    update_item,
)
from tutti.modules.inventar.sets import (
    ONLY_PRIMARY,
    set_parent,
    visible_parent_ids,
    visible_part_ids,
)
from tutti.modules.inventar.sharing import (
    MAX_PAGE,
    ORIGINS,
    PAGE_SIZE,
    PAGE_SIZES,
    SORTS,
    STATUSES,
    ItemFilters,
    VisibleItem,
    allowed_permissions,
    item_for_group,
    items_by_number,
    may_categorise,
    search_items,
)
from tutti.modules.inventar.sizes import set_sizes
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemType
from tutti.purchase import PurchaseError, parse_purchase

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])

ONLY_PRIMARY_GROUP = "Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen."
NO_WRITE_GRANT = "Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand zu ändern."
WRONG_CATEGORY = "In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben."


# --- models ---------------------------------------------------------------------------------


class ItemFieldOut(BaseModel):
    """An extra field of an area, stored in ``details`` of its items under ``key``."""

    key: str = Field(description="Key in `details`, e.g. `tuning`")
    label: str = Field(description="German label, e.g. `Stimmung`")
    max_length: int


class AreaOut(BaseModel):
    """An area of the inventory with its extra fields."""

    key: str = Field(
        description="`instrument`, `uniform`, `sheet_music`, `technology`, `event` or `other`"
    )
    label: str = Field(description="German name, e.g. `Instrumente`")
    prefix: str = Field(description="Prefix of inventory numbers of items without a category")
    fields: list[ItemFieldOut]


class CategoryOut(BaseModel):
    """A category of the group in one area."""

    id: uuid.UUID
    area: str = Field(description="Key of the area, see `AreaOut.key`")
    name: str
    number_prefix: str = Field(description="Prefix of the inventory numbers, e.g. `BL`")
    position: int
    check_interval_months: int | None = Field(
        description="Months between two inspections of its items, empty for none (#212)"
    )
    size_label: str | None = Field(
        description="What the sizes of its items measure, e.g. `Konfektionsgröße` (#211)"
    )
    size_options: list[str] = Field(
        description="Sizes its items come in, in this order; suggested, not enforced (#211)"
    )
    fields: list[ItemFieldOut] = Field(description="Extra fields of the area of the category")


class CategoriesOut(BaseModel):
    """The areas with their extra fields and the categories of the group."""

    areas: list[AreaOut]
    categories: list[CategoryOut]


class CategoryInput(BaseModel):
    """A new category."""

    area: str = Field(description="Key of the area, see `AreaOut.key`")
    name: str = Field(max_length=100)
    number_prefix: str | None = Field(
        None, max_length=10, description="Prefix of the numbers; the prefix of the area if empty"
    )
    check_interval_months: int | None = Field(
        None, ge=1, le=120, description="Months between two inspections of its items"
    )
    size_label: str | None = Field(
        None, max_length=50, description="What the sizes measure; only areas with sizes (#211)"
    )
    size_options: list[str] = Field(
        default_factory=list,
        max_length=60,
        description="Sizes in their order; only areas with sizes (#211)",
    )


class CategoryPatch(BaseModel):
    """Changes to a category; fields left out stay.

    ``null`` keeps name and prefix, both are required values, and clears the interval, the size
    label and the sizes. Existing inventory numbers stay as they are when the prefix changes,
    items keep their sizes when the list of sizes changes.
    """

    name: str | None = Field(None, max_length=100)
    number_prefix: str | None = Field(None, max_length=10)
    check_interval_months: int | None = Field(
        None, ge=1, le=120, description="Months between two inspections of its items"
    )
    size_label: str | None = Field(
        None, max_length=50, description="What the sizes measure; only areas with sizes (#211)"
    )
    size_options: list[str] | None = Field(
        None, max_length=60, description="Sizes in their order; only areas with sizes (#211)"
    )


class ItemPurchaseOut(BaseModel):
    """Purchase data of an item, only for members who may change it."""

    purchase_date: date | None
    purchase_shop: str | None
    invoice_number: str | None
    purchase_cost: Decimal | None = Field(description="Euros with two decimals")
    receipt_filename: str | None = Field(description="Name of the receipt, empty without one")
    receipt_content_type: str | None
    receipt_size_bytes: int | None
    receipt_attachment_id: uuid.UUID | None = Field(
        None,
        description="Document marked as invoice of the purchase (#203), its file under "
        "attachments; empty without one",
    )


class ItemPurchaseInput(BaseModel):
    """Purchase data of an item; replaces all four fields, the receipt stays."""

    purchase_date: date | None = None
    purchase_shop: str | None = Field(None, max_length=200)
    invoice_number: str | None = Field(None, max_length=200)
    purchase_cost: Decimal | None = Field(None, ge=0, le=Decimal("99999999.99"), decimal_places=2)


class AttachmentOut(BaseModel):
    """A photo or document of an item (#203); documents only for members who may change it."""

    id: uuid.UUID
    kind: AttachmentKind = Field(description="`photo` or `document`")
    title: str | None
    filename: str = Field(description="Name offered on download")
    content_type: str = Field(description="Media type of the stored file")
    size_bytes: int
    sha256: str = Field(description="Checksum of the stored file, hex; unchanged file, same value")
    position: int = Field(description="Order among the attachments of its kind")
    is_cover: bool = Field(description="The photo shown in lists, at most one per item")
    purchase_receipt: bool = Field(
        description="The document is the invoice of the purchase, at most one per item"
    )
    maintenance_id: uuid.UUID | None = Field(
        description="Maintenance record it belongs to; only the primary group sees it"
    )
    file_url: str = Field(description="Path of the file, answers Range")
    preview_url: str | None = Field(description="Path of a JPEG preview, empty without one")
    created_at: datetime
    updated_at: datetime


def attachment_out(
    ctx: GroupContext, visible: VisibleItem, attachment: InventoryAttachment
) -> AttachmentOut:
    """Turns an attachment into its JSON form, with paths under the group of the request.

    :param ctx: Group context of the request.
    :param visible: Its item as the group sees it.
    :param attachment: The attachment, already filtered by ``may_see_documents``.
    :return: Response model.
    """
    base = (
        f"/api/v1/g/{ctx.group.slug}/inventory/items/{attachment.item_id}"
        f"/attachments/{attachment.id}"
    )
    return AttachmentOut(
        id=attachment.id,
        kind=attachment.kind,
        title=attachment.title,
        filename=attachment.filename,
        content_type=attachment.content_type,
        size_bytes=attachment.size_bytes,
        sha256=attachment.sha256,
        position=attachment.position,
        is_cover=attachment.is_cover,
        purchase_receipt=attachment.purchase_receipt,
        maintenance_id=None if visible.shared else attachment.maintenance_id,
        file_url=f"{base}/file",
        preview_url=f"{base}/preview" if attachment.preview_stored_name else None,
        created_at=attachment.created_at,
        updated_at=attachment.updated_at,
    )


def item_attachments(
    db: DbSession, ctx: GroupContext, found: Sequence[VisibleItem]
) -> dict[uuid.UUID, list[InventoryAttachment]]:
    """Loads the attachments of some items, documents only where the member may change the item.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param found: Items as the group sees them.
    :return: Attachments by item id.
    """
    documents = {
        visible.item.id for visible in found if may_see_documents(visible, ctx.permissions)
    }
    return attachments_of(db, [visible.item.id for visible in found], documents=documents)


class ItemOut(BaseModel):
    """An item as the group of the member sees it, own or shared."""

    id: uuid.UUID
    area: str = Field(description="Key of the area, see `AreaOut.key`")
    number: str = Field(description="Inventory number, unique in its primary group")
    name: str
    category_id: uuid.UUID | None
    category_name: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    quantity: int
    unit: str
    condition: ItemCondition | None = Field(
        description="`new`, `very_good`, `good`, `used`, `needs_repair` or `defective`; "
        "empty when unknown"
    )
    location: str | None
    last_checked_on: date | None
    check_interval_months: int | None = Field(
        description="Months between two inspections; empty takes the one of the category (#212)"
    )
    next_check_on: date | None = Field(
        description="Next inspection: agreed in the last finished service or inspection, else "
        "the last inspection plus the interval; empty without either"
    )
    never_checked: bool = Field(description="Whether it has an interval but no inspection yet")
    in_repair: bool = Field(description="Whether a repair of it is open or in progress (#212)")
    replacement_value: Decimal | None = Field(description="Euros with two decimals")
    details: dict[str, Any] = Field(description="Extra fields of the area by key")
    instrument_id: uuid.UUID | None = Field(description="Only for instruments")
    note: str | None
    retired_on: date | None = Field(description="Day of retiring; empty while in use")
    retired_reason: str | None
    group_id: uuid.UUID = Field(description="Primary group, the owner of the item")
    shared: bool = Field(description="Whether another group shares the item with this one")
    owner_name: str | None = Field(description="Name of the primary group of a shared item")
    share_level: str | None = Field(
        description="`read`, `issue` or `write` for a shared item, empty for an own one"
    )
    permissions: list[str] = Field(
        description="Inventory permissions of the member on this item, grant included"
    )
    purchase: ItemPurchaseOut | None = Field(description="Only for members who may change the item")
    issued: bool = Field(description="Whether the item is issued, by this or another group (#209)")
    issued_until: date | None = Field(description="Planned return of an issued item, if any")
    loan: LoanOut | None = Field(
        description="The open loan, only for members who may issue the item and only when this "
        "group issued it"
    )
    parent_id: uuid.UUID | None = Field(
        description="Main item of the set this item is a part of (#211); empty for none and "
        "when the group does not see the main item"
    )
    part_ids: list[uuid.UUID] = Field(
        description="Parts of the set this item is the main item of, as far as the group sees "
        "them, by inventory number; empty for none"
    )
    short_code: str | None = Field(
        None,
        description="Code of the short link (QR code, #217); the address follows short_link_url "
        "of GET /api/v1/server. Only own items have one: GET of the item and printing its label "
        "create it, other answers show it once it exists; empty for shared items",
    )
    attachments: list[AttachmentOut] = Field(
        default_factory=list,
        description="Photos for everyone who sees the item, documents only with write access "
        "(#203); photos first, then by position",
    )
    created_at: datetime
    updated_at: datetime


class ItemPage(BaseModel):
    """One page of the item list."""

    items: list[ItemOut]
    total: int
    page: int
    per_page: int


class ItemInput(BaseModel):
    """A new item."""

    area: str = Field(description="Key of the area, see `AreaOut.key`")
    name: str = Field(max_length=200)
    number: str | None = Field(
        None, max_length=32, description="Empty takes the next number of the category's prefix"
    )
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(None, max_length=200)
    model: str | None = Field(None, max_length=200)
    serial_number: str | None = Field(None, max_length=100)
    quantity: int = Field(1, ge=1, le=1_000_000)
    unit: str | None = Field(None, max_length=20)
    condition: ItemCondition | None = None
    location: str | None = Field(None, max_length=200)
    last_checked_on: date | None = None
    check_interval_months: int | None = Field(
        None, ge=1, le=120, description="Months between two inspections, before the category's"
    )
    replacement_value: Decimal | None = Field(
        None, ge=0, le=Decimal("99999999.99"), decimal_places=2
    )
    details: dict[str, str | None] = Field(
        default_factory=dict, description="Extra fields of the area by key"
    )
    instrument_id: uuid.UUID | None = Field(None, description="Only for instruments")
    note: str | None = Field(None, max_length=5000)
    purchase: ItemPurchaseInput | None = None


class ItemPatch(BaseModel):
    """Changes to an item; fields left out stay, ``null`` clears a field.

    ``details`` replaces all extra fields, ``purchase`` all four purchase fields. The area of an
    item never changes.
    """

    name: str | None = Field(None, max_length=200)
    number: str | None = Field(None, max_length=32)
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(None, max_length=200)
    model: str | None = Field(None, max_length=200)
    serial_number: str | None = Field(None, max_length=100)
    quantity: int | None = Field(None, ge=1, le=1_000_000)
    unit: str | None = Field(None, max_length=20)
    condition: ItemCondition | None = None
    location: str | None = Field(None, max_length=200)
    last_checked_on: date | None = None
    check_interval_months: int | None = Field(
        None, ge=1, le=120, description="Months between two inspections, before the category's"
    )
    replacement_value: Decimal | None = Field(
        None, ge=0, le=Decimal("99999999.99"), decimal_places=2
    )
    details: dict[str, str | None] | None = None
    instrument_id: uuid.UUID | None = None
    note: str | None = Field(None, max_length=5000)
    purchase: ItemPurchaseInput | None = None
    parent_id: uuid.UUID | None = Field(
        None,
        description="Puts the item into the set of this main item of the group, `null` takes it "
        "out (#211); only the primary group, only single items, one level",
    )


class RetireInput(BaseModel):
    """Retiring an item."""

    retired_on: date | None = Field(None, description="Day of retiring, today if empty")
    reason: str | None = Field(None, max_length=200, description="e.g. `verkauft`")


# --- helpers --------------------------------------------------------------------------------


def field_out(area: ItemType) -> list[ItemFieldOut]:
    """Lists the extra fields of an area.

    :param area: The area.
    :return: Its fields in form order.
    """
    return [
        ItemFieldOut(key=field.key, label=field.label, max_length=field.max_length)
        for field in area.fields
    ]


def category_out(category: InventoryCategory) -> CategoryOut:
    """Turns a category into its JSON form.

    :param category: The category.
    :return: Response model.
    """
    return CategoryOut(
        id=category.id,
        area=category.area,
        name=category.name,
        number_prefix=category.number_prefix,
        position=category.position,
        check_interval_months=category.check_interval_months,
        size_label=category.size_label,
        size_options=list(category.size_options or []),
        fields=field_out(TYPES_BY_KEY[category.area]),
    )


def item_out(
    ctx: GroupContext,
    visible: VisibleItem,
    loan: Loan | None = None,
    state: CheckState | None = None,
    part_ids: list[uuid.UUID] | None = None,
    parent_id: uuid.UUID | None = None,
    short_code: str | None = None,
    attachments: Sequence[InventoryAttachment] = (),
) -> ItemOut:
    """Turns an item into its JSON form, as far as the member may see it.

    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param loan: Its open loan (``open_item_loans``), ``None`` when it is not issued.
    :param state: Next inspection and repair (``maintenance.check_states``), ``None`` for none.
    :param part_ids: Parts the group sees (``sets.visible_part_ids``), ``None`` for none.
    :param parent_id: Main item if the group sees it (``sets.visible_parent_ids``).
    :param short_code: Code of its short link (``item_codes``), ``None`` for none.
    :param attachments: Its attachments as the member may see them (``item_attachments``).
    :return: Response model; who has the item only for those who may issue it here.
    """
    item = visible.item
    state = state or CheckState()
    allowed = allowed_permissions(visible, ctx.permissions)
    shown_loan = (
        loan_out(loan, label_of(item))
        if loan is not None and ISSUE in allowed and loan.group_id == ctx.group.id
        else None
    )
    purchase = None
    if WRITE in allowed:
        # The receipt is the document marked as invoice (#203)
        receipt = next((a for a in attachments if a.purchase_receipt), None)
        purchase = ItemPurchaseOut(
            purchase_date=item.purchase_date,
            purchase_shop=item.purchase_shop,
            invoice_number=item.invoice_number,
            purchase_cost=item.purchase_cost,
            receipt_filename=receipt.filename if receipt else None,
            receipt_content_type=receipt.content_type if receipt else None,
            receipt_size_bytes=receipt.size_bytes if receipt else None,
            receipt_attachment_id=receipt.id if receipt else None,
        )
    return ItemOut(
        id=item.id,
        area=item.area,
        number=item.number,
        name=item.name,
        category_id=item.category_id,
        category_name=item.category.name if item.category is not None else None,
        manufacturer=item.manufacturer,
        model=item.model,
        serial_number=item.serial_number,
        quantity=item.quantity,
        unit=item.unit,
        condition=item.condition,
        location=item.location,
        last_checked_on=item.last_checked_on,
        check_interval_months=item.check_interval_months,
        next_check_on=state.next_check_on,
        never_checked=state.never_checked,
        in_repair=state.in_repair,
        replacement_value=item.replacement_value,
        details=dict(item.details or {}),
        instrument_id=item.instrument_id,
        note=item.note,
        retired_on=item.retired_on,
        retired_reason=item.retired_reason,
        group_id=item.group_id,
        shared=visible.shared,
        owner_name=visible.owner_name,
        share_level=visible.level.value if visible.level is not None else None,
        permissions=sorted(allowed),
        purchase=purchase,
        issued=loan is not None,
        issued_until=loan.due_on if loan is not None else None,
        loan=shown_loan,
        parent_id=parent_id,
        part_ids=part_ids or [],
        short_code=short_code,
        attachments=[attachment_out(ctx, visible, a) for a in attachments],
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def item_codes(
    db: DbSession, group: Group, found: Sequence[VisibleItem], *, create: bool = False
) -> dict[uuid.UUID, str]:
    """Looks up the short link codes of the own items among some items (#217).

    :param db: Database session of the request; new codes are flushed, the caller commits.
    :param group: The group looking.
    :param found: Items as the group sees them; shared ones never get a code here.
    :param create: Store codes for own items without one (not in a read-only account).
    :return: Code by item id.
    """
    own = [visible.item.id for visible in found if not visible.shared]
    return links_for(db, group.id, ITEM_LINK_KIND, own, create=create and may_create_links(group))


def item_out_of(
    db: DbSession, ctx: GroupContext, visible: VisibleItem, *, create_code: bool = False
) -> ItemOut:
    """Turns one item into its JSON form with its open loan and maintenance state.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param create_code: Create the short link of an own item when it has none; the caller
        commits.
    :return: Response model, see ``item_out``.
    """
    item_id = visible.item.id
    loan = open_item_loans(db, [item_id]).get(item_id)
    parts = visible_part_ids(db, ctx.group, [item_id]).get(item_id)
    parent = visible_parent_ids(db, ctx.group, [visible.item]).get(item_id)
    code = item_codes(db, ctx.group, [visible], create=create_code).get(item_id)
    attachments = item_attachments(db, ctx, [visible]).get(item_id, [])
    return item_out(
        ctx,
        visible,
        loan,
        check_states(db, [visible.item]).get(item_id),
        parts,
        parent,
        code,
        attachments,
    )


def unprocessable(error: InventoryError | PurchaseError) -> HTTPException:
    """Turns a rejected value into the answer of the API.

    :param error: Error of the service, with a German message.
    :return: 409 for a number or name already in use, otherwise 422, with the message.
    """
    if isinstance(error, InventoryConflict):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error))


def area_or_422(key: str) -> ItemType:
    """Finds an area by its key for a request body.

    :param key: Key sent.
    :return: The area.
    :raises HTTPException: 422 for an unknown key.
    """
    found = TYPES_BY_KEY.get(key)
    if found is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Diesen Bereich gibt es nicht.")
    return found


def purchase_values(data: ItemPurchaseInput | None, item: InventoryItem | None) -> Any:
    """Checks the purchase data of a request, or keeps those of the item.

    :param data: Purchase data sent, ``None`` when left out.
    :param item: The item being changed, ``None`` for a new one.
    :return: Checked ``PurchaseValues``.
    :raises PurchaseError: for a day in the future or too long texts.
    """
    if data is None:
        if item is None:
            return parse_purchase(None, None, None, None)
        return parse_purchase(
            item.purchase_date, item.purchase_shop, item.invoice_number, item.purchase_cost
        )
    return parse_purchase(
        data.purchase_date, data.purchase_shop, data.invoice_number, data.purchase_cost
    )


def check_checked_on(day: date | None) -> None:
    """Rejects a last inspection in the future, like the form.

    :param day: Day sent.
    :raises InventoryError: for a day after today.
    """
    if day is not None and day > today():
        raise InventoryError("Die letzte Prüfung liegt in der Zukunft.", field="last_checked_on")


def may_store(group: Group) -> bool:
    """Tells whether a GET may store the default categories of a group.

    :param group: The group.
    :return: ``False`` for a read-only account, which takes reads only.
    """
    return group.account.state != AccountState.READ_ONLY


def get_visible_item(item_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> VisibleItem:
    """Loads the item of the path as the group sees it, own or shared.

    :param item_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item with level and owner.
    :raises HTTPException: 404 for an item the group does not see.
    """
    try:
        return item_for_group(db, ctx.group, item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ItemByPath = Annotated[VisibleItem, Depends(get_visible_item)]


def require_write(ctx: GroupContext, visible: VisibleItem) -> None:
    """Checks that the member may change the item, also through the grant of a shared one.

    :param ctx: Group context of a member with ``inventar.schreiben``.
    :param visible: The item.
    :raises HTTPException: 403 when the grant only allows reading or issuing.
    """
    if WRITE not in allowed_permissions(visible, ctx.permissions):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NO_WRITE_GRANT)


def get_category(
    category_id: uuid.UUID, ctx: ApiInventoryWriteAccess, db: DbSession
) -> InventoryCategory:
    """Loads the category of the path, restricted to the group.

    :param category_id: Id from the path.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The category.
    :raises HTTPException: 404 for a category of another group.
    """
    try:
        return category_in_group(db, ctx.group, category_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


CategoryByPath = Annotated[InventoryCategory, Depends(get_category)]


# --- items ----------------------------------------------------------------------------------


@router.get("/items")
def list_items(
    ctx: ApiGroupAccess,
    db: DbSession,
    area: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    category_id: uuid.UUID | None = None,
    condition: ItemCondition | None = None,
    location: Annotated[str, Query(max_length=200)] = "",
    size: Annotated[str, Query(max_length=100)] = "",
    name: Annotated[str, Query(max_length=200)] = "",
    origin: Annotated[str, Query(max_length=16)] = "",
    status_filter: Annotated[str, Query(alias="status", max_length=16)] = "",
    sort: Annotated[str, Query(max_length=16)] = "number",
    page: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1,
    per_page: Annotated[int, Query()] = PAGE_SIZE,
) -> ItemPage:
    """Lists the items the group sees, own and shared, with the filters of the list page.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Only this area (`AreaOut.key`), all areas when empty.
    :param q: Text searched in inventory number, name, serial number, maker and model.
    :param category_id: Only items of this category.
    :param condition: Only items in this condition.
    :param location: Only items kept there, whatever the case.
    :param size: Only items of this size (extra field ``size``), whatever the case (#211).
    :param name: Only items with exactly this name, whatever the case and runs of spaces.
    :param origin: ``own`` or ``shared``; empty for both.
    :param status_filter: Empty for items in use, ``issued`` or ``available`` for those of them
        with or without an open loan, ``retired`` or ``all``.
    :param sort: ``number``, ``name``, ``category``, ``condition``, ``location`` or ``checked``.
    :param page: Page, starting at 1.
    :param per_page: 10, 25, 50 or 100.
    :return: One page of items.
    :raises HTTPException: 422 for an unknown area, origin, status, sort order or page size.
    """
    if area is not None and area not in TYPES_BY_KEY:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Diesen Bereich gibt es nicht.")
    if origin not in ORIGINS or status_filter not in STATUSES or sort not in SORTS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Unbekannte Herkunft, Status oder Sortierung."
        )
    if per_page not in PAGE_SIZES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "per_page muss 10, 25, 50 oder 100 sein."
        )
    filters = ItemFilters(
        query=q.strip(),
        category_id=category_id,
        condition=condition,
        location=location.strip(),
        size=size.strip(),
        name=name.strip(),
        origin=origin,
        status=status_filter,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    found, total = search_items(db, ctx.group, area, filters)
    loans = open_item_loans(db, [visible.item.id for visible in found])
    states = check_states(db, [visible.item for visible in found])
    parts = visible_part_ids(db, ctx.group, [visible.item.id for visible in found])
    parents = visible_parent_ids(db, ctx.group, [visible.item for visible in found])
    codes = item_codes(db, ctx.group, found)
    attachments = item_attachments(db, ctx, found)
    return ItemPage(
        items=[
            item_out(
                ctx,
                visible,
                loans.get(visible.item.id),
                states.get(visible.item.id),
                parts.get(visible.item.id),
                parents.get(visible.item.id),
                codes.get(visible.item.id),
                attachments.get(visible.item.id, ()),
            )
            for visible in found
        ],
        total=total,
        page=page,
        per_page=per_page,
    )


# ":path" lets a number with a slash through, numbers are free text
@router.get("/items/by-number/{inventory_number:path}")
def get_item_by_number(ctx: ApiGroupAccess, db: DbSession, inventory_number: str) -> ItemOut:
    """Finds an item by the inventory number on its label, whatever the case.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param inventory_number: Number from the label, e.g. ``BL-0012``.
    :return: The own item with that number, otherwise the one item another group shares.
    :raises HTTPException: 404 when the group sees no such item, 409 when only shared items of
        several groups carry the number.
    """
    # Stored numbers have at most 32 characters, a longer one matches nothing
    found = items_by_number(db, ctx.group, inventory_number) if len(inventory_number) <= 32 else []
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if len(found) > 1 and found[0].shared:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Mehrere Gruppen haben einen Gegenstand mit dieser Nummer. Bitte in der Liste suchen.",
        )
    return item_out_of(db, ctx, found[0])


@router.get("/items/{item_id}")
def get_item(ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath) -> ItemOut:
    """Returns an item the group sees; creates the short link of an own item on first use.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: The item with its open loan.
    """
    out = item_out_of(db, ctx, visible, create_code=True)
    db.commit()
    return out


@router.post("/items", status_code=status.HTTP_201_CREATED)
def post_item(data: ItemInput, ctx: ApiInventoryWriteAccess, db: DbSession) -> ItemOut:
    """Creates an item in the group.

    :param data: Values of the item.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The new item.
    :raises HTTPException: 409 for an inventory number in use, 422 for an unknown area or a
        value the inventory cannot take.
    """
    area = area_or_422(data.area)
    try:
        check_checked_on(data.last_checked_on)
        values = ItemValues(
            name=data.name,
            number=data.number,
            category_id=data.category_id,
            manufacturer=data.manufacturer,
            model=data.model,
            serial_number=data.serial_number,
            quantity=data.quantity,
            unit=data.unit,
            condition=data.condition,
            location=data.location,
            last_checked_on=data.last_checked_on,
            check_interval_months=data.check_interval_months,
            replacement_value=data.replacement_value,
            details=dict(data.details),
            instrument_id=data.instrument_id,
            note=data.note,
            purchase=purchase_values(data.purchase, None),
        )
        item = create_item(db, ctx.group, area.key, values)
    except (InventoryError, PurchaseError) as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return item_out_of(db, ctx, item_for_group(db, ctx.group, item.id))


@router.patch("/items/{item_id}")
def patch_item(
    data: ItemPatch, ctx: ApiInventoryWriteAccess, db: DbSession, visible: ItemByPath
) -> ItemOut:
    """Changes an item; fields left out stay as they are.

    :param data: Fields to change.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: The changed item.
    :raises HTTPException: 403 for a shared item without a grant to write, or for a shared item
        and ``parent_id``; 409 for an inventory number in use or an item in another set; 422 for
        a value the inventory cannot take, a category that would take a shared item out of the
        grant or a set ``sets.add_part`` refuses.
    """
    require_write(ctx, visible)
    item = visible.item
    sent = data.model_fields_set
    if "parent_id" in sent and visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_PRIMARY)

    def pick(name: str, current: Any) -> Any:
        """Takes the sent value of a field, or the current one when it was left out."""
        return getattr(data, name) if name in sent else current

    try:
        name = pick("name", item.name)
        if name is None:
            raise InventoryError("Die Bezeichnung fehlt.", field="name")
        quantity = pick("quantity", item.quantity)
        if quantity is None:
            raise InventoryError("Die Anzahl fehlt.", field="quantity")
        number = pick("number", item.number)
        last_checked_on = pick("last_checked_on", item.last_checked_on)
        check_checked_on(last_checked_on)
        values = ItemValues(
            name=name,
            # An empty number would ask for a new one; an existing item keeps its label
            number=number if number and number.strip() else item.number,
            category_id=pick("category_id", item.category_id),
            manufacturer=pick("manufacturer", item.manufacturer),
            model=pick("model", item.model),
            serial_number=pick("serial_number", item.serial_number),
            quantity=quantity,
            unit=pick("unit", item.unit),
            condition=pick("condition", item.condition),
            location=pick("location", item.location),
            last_checked_on=last_checked_on,
            check_interval_months=pick("check_interval_months", item.check_interval_months),
            replacement_value=pick("replacement_value", item.replacement_value),
            details=dict(pick("details", item.details) or {}),
            instrument_id=pick("instrument_id", item.instrument_id),
            note=pick("note", item.note),
            purchase=purchase_values(data.purchase if "purchase" in sent else None, item),
        )
        if not may_categorise(db, ctx.group, visible, values.category_id):
            raise InventoryError(WRONG_CATEGORY, field="category_id")
        # The set first: a quantity is refused for items of a set, so taking an item out and
        # giving it a quantity work in one request
        if "parent_id" in sent:
            set_parent(db, ctx.group, item, data.parent_id)
        update_item(db, item, values)
    except (InventoryError, PurchaseError) as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return item_out_of(db, ctx, item_for_group(db, ctx.group, item.id))


@router.post("/items/{item_id}/retire")
def post_retire(
    data: RetireInput, ctx: ApiInventoryWriteAccess, db: DbSession, visible: ItemByPath
) -> ItemOut:
    """Retires an item: it leaves the lists in use, its history stays.

    :param data: Day and reason.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: The retired item.
    :raises HTTPException: 403 for a shared item without a grant to write, 409 for an item
        retired already or still issued, 422 for a day in the future.
    """
    require_write(ctx, visible)
    day = data.retired_on or today()
    if day > today():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Das Datum liegt in der Zukunft."
        )
    try:
        retire_item(db, visible.item, day, data.reason)
    except InventoryError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    db.commit()
    return item_out_of(db, ctx, visible)


@router.post("/items/{item_id}/restore")
def post_restore(ctx: ApiInventoryWriteAccess, db: DbSession, visible: ItemByPath) -> ItemOut:
    """Takes back a retirement made by mistake.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: The item, in use again.
    :raises HTTPException: 403 for a shared item without a grant to write, 409 for an item that
        is not retired.
    """
    require_write(ctx, visible)
    try:
        restore_item(db, visible.item)
    except InventoryError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    db.commit()
    return item_out_of(db, ctx, visible)


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_item(
    request: Request, ctx: ApiInventoryWriteAccess, db: DbSession, visible: ItemByPath
) -> Response:
    """Deletes an item entered by mistake; everything else is retired instead.

    :param request: Current request, for the file store of its attachments.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: Empty answer.
    :raises HTTPException: 403 for an item another group shares.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_PRIMARY_GROUP)
    delete_item(db, visible.item, file_store(request.app.state.settings))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- categories -----------------------------------------------------------------------------


@router.get("/categories")
def list_categories(ctx: ApiGroupAccess, db: DbSession) -> CategoriesOut:
    """Lists the areas with their extra fields and the categories of the group.

    The first call of a group without categories creates the default ones, like the web pages,
    unless the account is read-only.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Areas and categories by area and position.
    """
    if may_store(ctx.group) and ensure_default_categories(db, ctx.group):
        db.commit()
    return CategoriesOut(
        areas=[
            AreaOut(key=area.key, label=area.label, prefix=area.prefix, fields=field_out(area))
            for area in TYPES_BY_KEY.values()
        ],
        categories=[category_out(category) for category in categories(db, ctx.group)],
    )


@router.post("/categories", status_code=status.HTTP_201_CREATED)
def post_category(data: CategoryInput, ctx: ApiInventoryWriteAccess, db: DbSession) -> CategoryOut:
    """Creates a category at the end of its area.

    :param data: Area, name and prefix.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The new category.
    :raises HTTPException: 409 for a name in use, 422 for an unknown area, a wrong prefix or
        sizes in an area without sizes.
    """
    area = area_or_422(data.area)
    try:
        category = create_category(
            db, ctx.group, area.key, data.name, data.number_prefix, data.check_interval_months
        )
        set_sizes(category, data.size_label, data.size_options)
        db.flush()
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return category_out(category)


@router.patch("/categories/{category_id}")
def patch_category(
    data: CategoryPatch, ctx: ApiInventoryWriteAccess, db: DbSession, category: CategoryByPath
) -> CategoryOut:
    """Renames a category or changes its prefix; existing numbers stay.

    :param data: Fields to change.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :return: The changed category.
    :raises HTTPException: 409 for a name in use, 422 for a wrong prefix or sizes in an area
        without sizes.
    """
    try:
        update_category(
            db,
            category,
            data.name if data.name is not None else category.name,
            data.number_prefix if data.number_prefix is not None else category.number_prefix,
            data.check_interval_months
            if "check_interval_months" in data.model_fields_set
            else category.check_interval_months,
        )
        set_sizes(
            category,
            data.size_label if "size_label" in data.model_fields_set else category.size_label,
            (data.size_options or [])
            if "size_options" in data.model_fields_set
            else list(category.size_options or []),
        )
        db.flush()
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return category_out(category)


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_category(
    ctx: ApiInventoryWriteAccess, db: DbSession, category: CategoryByPath
) -> Response:
    """Deletes a category no item uses, retired ones included.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :return: Empty answer.
    :raises HTTPException: 409 while items are in it.
    """
    try:
        delete_category(db, category)
    except InventoryError as error:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
