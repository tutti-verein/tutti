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
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import ApiError, refusal, refused_field
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.clock import today
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.i18n import N_, _
from tutti.links.service import links_for, may_create_links
from tutti.loans.api import LoanOut, loan_out
from tutti.loans.batch_api import problems_error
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
from tutti.modules.inventar.checks import MAX_KIND_LENGTH, intervals_of, kinds_of
from tutti.modules.inventar.field_values import (
    MAX_OPTIONS,
    SIZE_KEY,
    UNIT_KEY,
    check_value_options,
    listed_fields,
    options_of,
    set_free_fields,
    set_options,
)
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.loans import issued_units, label_of, open_item_loans
from tutti.modules.inventar.maintenance import CheckState, check_states, checks_enabled
from tutti.modules.inventar.retire_reason import shown_reason
from tutti.modules.inventar.service import (
    MAX_CHECK_INTERVAL,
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
    MAX_PARTS_AT_ONCE,
    ONLY_PRIMARY,
    PartsRefused,
    add_parts,
    set_candidates,
    set_parent,
    visible_parent_ids,
    visible_part_ids,
)
from tutti.modules.inventar.sharing import (
    ItemFilters,
    VisibleItem,
    allowed_permissions,
    item_for_group,
    items_by_number,
    may_categorise,
    search_items,
)
from tutti.modules.inventar.sizes import set_sizes
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, AreaKey, ItemType
from tutti.purchase import PurchaseError, at_purchase, parse_purchase
from tutti.stored_text import in_source_language

# What the services check (#1233); the listed fields are those of all areas
CheckKind = Annotated[str, Shown(max_length=MAX_KIND_LENGTH)]
CheckInterval = Annotated[int, Shown(minimum=1, maximum=MAX_CHECK_INTERVAL)]
_LISTED = {field.key: field for area in TYPES_BY_KEY for field in listed_fields(area)}
ListedKey = Annotated[str, Shown(one_of=lambda: _LISTED)]
ListedValue = Annotated[str, Shown(max_length=max(field.max_length for field in _LISTED.values()))]
ListedSize = Annotated[str, Shown(max_length=_LISTED[SIZE_KEY].max_length)]
# The extra fields of an item; how many and how long follows from its area
MAX_AREA_FIELDS = max(len(area.fields) for area in ITEM_TYPES)
Details = Annotated[
    dict[
        str,
        Annotated[
            str, Shown(max_length=max(f.max_length for area in ITEM_TYPES for f in area.fields))
        ]
        | None,
    ],
    Shown(max_items=MAX_AREA_FIELDS),
]
ListedValues = Annotated[
    dict[str, Annotated[list[ListedValue], Shown(max_items=MAX_OPTIONS)]],
    Shown(max_items=MAX_AREA_FIELDS),
]

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])

ONLY_PRIMARY_GROUP = N_("Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen.")
NO_WRITE_GRANT = N_("Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand zu ändern.")
WRONG_CATEGORY = N_("In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben.")


# --- models ---------------------------------------------------------------------------------


class ItemFieldOut(ResponseModel):
    """An extra field of an area, stored in ``details`` of its items under ``key``."""

    key: str = Field(description="Key in `details`, e.g. `tuning`")
    label: str = Field(description="German label, e.g. `Stimmung`")
    max_length: int
    listed: bool = Field(
        description="Whether each category lists values for the field (#485): `size_options` "
        "for `size`, `value_options` for the others; other values only when the category "
        "names the field in `free_fields`"
    )
    default_options: list[str] = Field(
        description="Values a new category lists for the field when it is created without "
        '`value_options`, e.g. `["Herren", "Damen", "Unisex", "Kinder"]` for `cut` (#493); '
        "empty for none"
    )


class AreaOut(ResponseModel):
    """An area of the inventory with its extra fields."""

    key: str = Field(
        description="`instrument`, `clothing`, `office`, `technology`, `event` or `other`"
    )
    label: str = Field(description="German name, e.g. `Instrumente`")
    prefix: str = Field(description="Prefix of inventory numbers of items without a category")
    fields: list[ItemFieldOut]


class CategoryOut(ResponseModel):
    """A category of the group in one area."""

    id: uuid.UUID
    area: str = Field(description="Key of the area, see `AreaOut.key`")
    name: str
    number_prefix: str = Field(description="Prefix of the inventory numbers, e.g. `BL`")
    position: int
    check_interval_months: int | None = Field(
        description="Default months between two inspections of its items, empty for none "
        "(#212); one of `check_intervals` (#488)"
    )
    check_kinds: list[str] = Field(
        description="Kinds of inspection its items may get, e.g. `Elektroprüfung (DGUV V3)` "
        "(#488); with `check_intervals` empty as well its items are not inspected"
    )
    check_intervals: list[int] = Field(
        description="Intervals in months its items may get, ascending (#488)"
    )
    size_options: list[str] = Field(
        description="Sizes its items come in, in this order (#211); without `size` in "
        "`free_fields` an item may only get one of them (#485)"
    )
    value_options: dict[str, list[str]] = Field(
        description='Values of the other listed fields by key, e.g. `{"colour": '
        '["Schwarz"]}`; without the key in `free_fields` an item may only get one of them (#485). '
        'Under `unit` the units of its items besides the implicit "Stück" (#527)'
    )
    free_fields: list[str] = Field(
        description="Keys of the listed fields whose items may carry a value outside the list, "
        'e.g. `["size"]` (#485); `unit` for other units (#527)'
    )
    fields: list[ItemFieldOut] = Field(description="Extra fields of the area of the category")


class CategoriesOut(ResponseModel):
    """The areas with their extra fields and the categories of the group."""

    areas: list[AreaOut]
    categories: list[CategoryOut]


class CategoryInput(RequestModel):
    """A new category."""

    area: AreaKey = Field(description="Key of the area, see `AreaOut.key`")
    name: str = Field(max_length=100)
    number_prefix: str | None = Field(
        None, max_length=10, description="Prefix of the numbers; the prefix of the area if empty"
    )
    check_interval_months: int | None = Field(
        None,
        ge=1,
        le=120,
        description="Default months between two inspections of its items; added to "
        "`check_intervals` when that is left out, otherwise it must be one of them (#488)",
    )
    check_kinds: list[CheckKind] = Field(
        default_factory=list, max_length=60, description="Kinds of inspection (#488)"
    )
    check_intervals: list[CheckInterval] = Field(
        default_factory=list,
        max_length=60,
        description="Intervals in months its items may get, 1 to 120 (#488)",
    )
    size_options: list[ListedSize] = Field(
        default_factory=list,
        max_length=60,
        description="Sizes in their order; only areas with sizes (#211)",
    )
    value_options: ListedValues = Field(
        default_factory=dict,
        description="Values of the other listed fields by key (#485), see `ItemFieldOut.listed`; "
        "a listed field left out has no list. Without `value_options` the category starts with "
        '`ItemFieldOut.default_options` (#493). `unit` lists units besides "Stück", which is '
        "always allowed and dropped from the list (#527)",
    )
    free_fields: list[ListedKey] = Field(
        default_factory=list,
        max_length=10,
        description="Keys of listed fields that allow values outside the list (#485), `unit` "
        "for other units (#527)",
    )


class CategoryPatch(RequestModel):
    """Changes to a category; fields left out stay.

    Name and prefix need a value. ``null`` only clears the interval of inspection, an empty list
    or object clears the others. Existing inventory numbers stay as they are when the prefix
    changes, items keep their sizes, values, kinds and intervals when the lists change.
    """

    name: Omittable[str] = Field(None, max_length=100)
    number_prefix: Omittable[str] = Field(None, max_length=10)
    check_interval_months: int | None = Field(
        None,
        ge=1,
        le=120,
        description="Default months between two inspections of its items; added to "
        "`check_intervals` when that is left out, otherwise it must be one of them (#488)",
    )
    check_kinds: Omittable[list[CheckKind]] = Field(
        None, max_length=60, description="Kinds of inspection (#488); replaces the stored ones"
    )
    check_intervals: Omittable[list[CheckInterval]] = Field(
        None,
        max_length=60,
        description="Intervals in months (#488); replaces the stored ones, a default no longer "
        "listed is cleared when `check_interval_months` is left out",
    )
    size_options: Omittable[list[ListedSize]] = Field(
        None, max_length=60, description="Sizes in their order; only areas with sizes (#211)"
    )
    value_options: Omittable[ListedValues] = Field(
        None,
        description="Values of the other listed fields by key (#485); a key left out loses "
        'its list, except `unit` (units besides "Stück", #527), which stays when left out',
    )
    free_fields: Omittable[list[ListedKey]] = Field(
        None,
        max_length=10,
        description="Keys of listed fields that allow values outside the list (#485), `unit` "
        "for other units (#527); replaces the stored keys",
    )


class ItemPurchaseOut(ResponseModel):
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


class ItemPurchaseInput(RequestModel):
    """Purchase data of an item; replaces all four fields, the receipt stays."""

    purchase_date: HistoricDay | None = None
    purchase_shop: str | None = Field(
        None,
        max_length=200,
        description="Shop from the shop list of the group (`/shops`); another value is 422 "
        "unless the item had it before (#490)",
    )
    invoice_number: str | None = Field(None, max_length=200)
    purchase_cost: Decimal | None = Field(None, ge=0, le=Decimal("99999999.99"), decimal_places=2)


class AttachmentOut(ResponseModel):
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
    file_path: str = Field(description="Path of the file, answers Range")
    preview_path: str | None = Field(description="Path of a JPEG preview, empty without one")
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
        file_path=f"{base}/file",
        preview_path=f"{base}/preview" if attachment.preview_stored_name else None,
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


class ItemOut(ResponseModel):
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
    check_kind: str | None = Field(
        None, description="Kind of inspection, one of the category's `check_kinds` (#488)"
    )
    checks_enabled: bool = Field(
        False,
        description="Whether its category inspects its items (#488): it lists kinds or "
        "intervals of inspection; without, `next_check_on` is empty and `never_checked` false",
    )
    next_check_on: date | None = Field(
        description="Next inspection: agreed in the last finished service or inspection, else "
        "the last inspection plus the interval; empty without either and when its category "
        "does not inspect (#488)"
    )
    never_checked: bool = Field(
        description="Whether it has an interval but no inspection yet; false when its category "
        "does not inspect (#488)"
    )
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
    issued: bool = Field(
        description="Whether the item is issued, by this or another group (#209); for a stock "
        "whether at least one unit is out (#483)"
    )
    issued_until: date | None = Field(
        description="Planned return of an issued item, if any; for a stock the earliest"
    )
    issued_quantity: int = Field(
        description="Units out over every group; 0 or 1 for a single item (#483)"
    )
    free_quantity: int = Field(
        description="Units still free to issue: quantity minus units out, never below 0 (#483)"
    )
    loan: LoanOut | None = Field(
        description="The open loan of a single item, only for members who may issue the item and "
        "only when this group issued it; empty for a stock, see loans"
    )
    loans: list[LoanOut] = Field(
        description="Every open loan this group made of the item, several for a stock (#483), "
        "only for members who may issue it"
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


class ItemPage(PageOut[ItemOut]):
    """One page of the item list."""


class ItemInput(RequestModel):
    """A new item."""

    area: AreaKey = Field(description="Key of the area, see `AreaOut.key`")
    name: str = Field(max_length=200)
    number: str | None = Field(
        None, max_length=32, description="Empty takes the next number of the category's prefix"
    )
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(
        None,
        max_length=200,
        description="Maker from the list of its area (`…/inventory/value-lists`); another value "
        "is 422 unless the item had it before (#490)",
    )
    model: str | None = Field(
        None,
        max_length=200,
        description="Model from the list of its maker, which needs a maker; another value is "
        "422 unless the item had this maker and model before (#490)",
    )
    serial_number: str | None = Field(None, max_length=100)
    quantity: int = Field(1, ge=0, le=1_000_000)
    unit: str | None = Field(
        None,
        max_length=20,
        description='Unit; empty is "Stück", which every category allows. Another unit must be '
        "in `value_options.unit` of the category unless it names `unit` in `free_fields`, "
        'otherwise 422 at `unit`; without category only "Stück" (#527)',
    )
    condition: ItemCondition | None = None
    location: str | None = Field(
        None,
        max_length=200,
        description="Location from the list of the group (`…/inventory/value-lists`); another "
        "value is 422 unless the item had it before (#490)",
    )
    last_checked_on: date | None = None
    check_interval_months: int | None = Field(
        None,
        ge=1,
        le=120,
        description="Months between two inspections, before the category's; one of the "
        "category's `check_intervals` (#488)",
    )
    check_kind: str | None = Field(
        None, max_length=100, description="Kind of inspection, one of the category's (#488)"
    )
    replacement_value: Decimal | None = Field(
        None, ge=0, le=Decimal("99999999.99"), decimal_places=2
    )
    details: Details = Field(default_factory=dict, description="Extra fields of the area by key")
    instrument_id: uuid.UUID | None = Field(None, description="Only for instruments")
    note: str | None = Field(None, max_length=5000)
    purchase: ItemPurchaseInput | None = None
    parent_id: uuid.UUID | None = Field(
        None,
        description="Makes the new item a part of the set of this main item of the group (#631), "
        "with the rules of `parent_id` in `ItemPatch`; if the set refuses it, nothing is created "
        "(422)",
    )


class PartsInput(RequestModel):
    """Items to add to a set."""

    item_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_PARTS_AT_ONCE,
        description="Ids of the items that become parts, all or none; see "
        "`GET …/items/{id}/part-candidates` for the items that can",
    )


class ItemPatch(RequestModel):
    """Changes to an item; fields left out stay, ``null`` clears an optional field.

    ``details`` replaces all extra fields, ``purchase`` all four purchase fields. The area of an
    item never changes.
    """

    name: Omittable[str] = Field(None, max_length=200)
    number: Omittable[str] = Field(None, max_length=32)
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(
        None,
        max_length=200,
        description="Maker from the list of its area (`…/inventory/value-lists`); another value "
        "is 422 unless the item had it before (#490)",
    )
    model: str | None = Field(
        None,
        max_length=200,
        description="Model from the list of its maker, which needs a maker; another value is "
        "422 unless the item had this maker and model before (#490)",
    )
    serial_number: str | None = Field(None, max_length=100)
    quantity: Omittable[int] = Field(None, ge=0, le=1_000_000)
    unit: Omittable[str] = Field(
        None,
        max_length=20,
        description='Unit from `value_options.unit` of the category or "Stück"; another is 422 '
        "at `unit` unless the category names `unit` in `free_fields` or the item had this "
        "unit before (#527)",
    )
    condition: ItemCondition | None = None
    location: str | None = Field(
        None,
        max_length=200,
        description="Location from the list of the group (`…/inventory/value-lists`); another "
        "value is 422 unless the item had it before (#490)",
    )
    last_checked_on: date | None = None
    check_interval_months: int | None = Field(
        None,
        ge=1,
        le=120,
        description="Months between two inspections, before the category's; one of the "
        "category's `check_intervals` (#488)",
    )
    check_kind: str | None = Field(
        None, max_length=100, description="Kind of inspection, one of the category's (#488)"
    )
    replacement_value: Decimal | None = Field(
        None, ge=0, le=Decimal("99999999.99"), decimal_places=2
    )
    details: Omittable[Details] = None
    instrument_id: uuid.UUID | None = None
    note: str | None = Field(None, max_length=5000)
    purchase: ItemPurchaseInput | None = None
    parent_id: uuid.UUID | None = Field(
        None,
        description="Puts the item into the set of this main item of the group, `null` takes it "
        "out (#211); only the primary group, only single items, one level",
    )


class RetireInput(RequestModel):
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
        ItemFieldOut(
            key=field.key,
            label=str(field.label),
            max_length=field.max_length,
            listed=field.listed,
            default_options=list(field.default_options),
        )
        for field in area.fields
    ]


def set_value_options(category: InventoryCategory, data: dict[str, list[str]]) -> None:
    """Replaces the lists of the listed fields other than the size of a category (#485).

    :param category: The category.
    :param data: Lists by field key; a listed field left out loses its list, except the units
        (``unit``, #527), which stay when the key is left out.
    :raises InventoryError: for a key without list in the area, a value that is too long or too
        many values (the API answers 422).
    """
    checked = check_value_options(category.area, data)
    for item_field in listed_fields(category.area):
        # The units are replaced only when sent (#527), so older clients keep them
        if item_field.key == UNIT_KEY and UNIT_KEY not in data:
            continue
        if item_field.key != SIZE_KEY:
            set_options(category, item_field.key, checked.get(item_field.key, []))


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
        check_kinds=kinds_of(category),
        check_intervals=intervals_of(category),
        size_options=list(category.size_options or []),
        value_options={
            key: options_of(category, key)
            for key in (category.value_options or {})
            if options_of(category, key)
        },
        free_fields=list(category.free_fields or []),
        fields=field_out(TYPES_BY_KEY[category.area]),
    )


def item_out(
    ctx: GroupContext,
    visible: VisibleItem,
    loans: Sequence[Loan] = (),
    state: CheckState | None = None,
    part_ids: list[uuid.UUID] | None = None,
    parent_id: uuid.UUID | None = None,
    short_code: str | None = None,
    attachments: Sequence[InventoryAttachment] = (),
) -> ItemOut:
    """Turns an item into its JSON form, as far as the member may see it.

    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param loans: Its open loans of every group (``open_item_loans``), empty when it is not
        issued, several for a stock (#483).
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
    shown = [
        loan_out(loan, label_of(item))
        for loan in loans
        if ISSUE in allowed and loan.group_id == ctx.group.id
    ]
    stock = item.quantity != 1 or any(loan.stock for loan in loans)
    out = issued_units(loans)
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
        check_kind=item.check_kind,
        checks_enabled=checks_enabled(item.category),
        next_check_on=state.next_check_on,
        never_checked=state.never_checked,
        in_repair=state.in_repair,
        replacement_value=item.replacement_value,
        details=dict(item.details or {}),
        instrument_id=item.instrument_id,
        note=item.note,
        retired_on=item.retired_on,
        retired_reason=in_source_language(lambda: shown_reason(item.retired_reason)),
        group_id=item.group_id,
        shared=visible.shared,
        owner_name=visible.owner_name,
        share_level=visible.level.value if visible.level is not None else None,
        permissions=sorted(allowed),
        purchase=purchase,
        issued=bool(loans),
        issued_until=min((loan.due_on for loan in loans if loan.due_on), default=None),
        issued_quantity=out,
        free_quantity=max(item.quantity - out, 0),
        loan=shown[0] if shown and not stock else None,
        loans=shown,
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
    loans = open_item_loans(db, [item_id]).get(item_id, [])
    parts = visible_part_ids(db, ctx.group, [item_id]).get(item_id)
    parent = visible_parent_ids(db, ctx.group, [visible.item]).get(item_id)
    code = item_codes(db, ctx.group, [visible], create=create_code).get(item_id)
    attachments = item_attachments(db, ctx, [visible]).get(item_id, [])
    return item_out(
        ctx,
        visible,
        loans,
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
        return refusal(status.HTTP_409_CONFLICT, error)
    return refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)


def area_or_422(key: str) -> ItemType:
    """Finds an area by its key for a request body.

    :param key: Key sent.
    :return: The area.
    :raises HTTPException: 422 for an unknown key.
    """
    found = TYPES_BY_KEY.get(key)
    if found is None:
        raise refused_field("area", _("Diesen Bereich gibt es nicht."))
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
        raise InventoryError(_("Die letzte Prüfung liegt in der Zukunft."), field="last_checked_on")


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
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(NO_WRITE_GRANT))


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
    paging: Paging,
    area: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    category_id: uuid.UUID | None = None,
    condition: ItemCondition | None = None,
    location: Annotated[str, Query(max_length=200)] = "",
    size: Annotated[str, Query(max_length=100)] = "",
    cut: Annotated[str, Query(max_length=100)] = "",
    name: Annotated[str, Query(max_length=200)] = "",
    origin: Literal["own", "shared"] | None = None,
    status_filter: Annotated[
        Literal["issued", "available", "repair", "retired", "all"] | None, Query(alias="status")
    ] = None,
    sort: Literal["number", "name", "category", "condition", "location", "checked"] = "number",
) -> ItemPage:
    """Lists the items the group sees, own and shared, with the filters of the list page.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param area: Only this area (`AreaOut.key`), all areas when empty.
    :param q: Text searched in inventory number, name, serial number, maker and model.
    :param category_id: Only items of this category.
    :param condition: Only items in this condition.
    :param location: Only items kept there, whatever the case.
    :param size: Only items of this size (extra field ``size``), whatever the case (#211).
    :param cut: Only items of this cut (extra field ``cut``), whatever the case (#493).
    :param name: Only items with exactly this name, whatever the case and runs of spaces.
    :param origin: ``own`` or ``shared``; without it both.
    :param status_filter: Without it the items in use, ``issued``, ``available`` or ``repair``
        for some of them, ``retired`` or ``all``.
    :param sort: ``number``, ``name``, ``category``, ``condition``, ``location`` or ``checked``.
    :return: One page of items.
    :raises HTTPException: 422 for an unknown area.
    """
    if area is not None and area not in TYPES_BY_KEY:
        raise refused_field("area", _("Diesen Bereich gibt es nicht."))
    filters = ItemFilters(
        query=q.strip(),
        category_id=category_id,
        condition=condition,
        location=location.strip(),
        size=size.strip(),
        cut=cut.strip(),
        name=name.strip(),
        origin=origin or "",
        status=status_filter or "",
        sort=sort,
        page=paging.page,
        per_page=paging.per_page,
    )
    found, total = search_items(db, ctx.group, area, filters)
    loans = open_item_loans(db, [visible.item.id for visible in found])
    states = check_states(db, [visible.item for visible in found])
    parts = visible_part_ids(db, ctx.group, [visible.item.id for visible in found])
    parents = visible_parent_ids(db, ctx.group, [visible.item for visible in found])
    codes = item_codes(db, ctx.group, found)
    attachments = item_attachments(db, ctx, found)
    return ItemPage(
        **paging.of(
            found,
            total,
            lambda visible: item_out(
                ctx,
                visible,
                loans.get(visible.item.id, []),
                states.get(visible.item.id),
                parts.get(visible.item.id),
                parents.get(visible.item.id),
                codes.get(visible.item.id),
                attachments.get(visible.item.id, ()),
            ),
        )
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
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ambiguous",
            _(
                "Mehrere Gruppen haben einen Gegenstand mit dieser Nummer. "
                "Bitte in der Liste suchen."
            ),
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
    :raises HTTPException: 409 for an inventory number in use, 422 for an unknown area or a value
        the inventory cannot take, ``parent_id`` included (a set that refuses the item).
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
            check_kind=data.check_kind,
            replacement_value=data.replacement_value,
            details=dict(data.details),
            instrument_id=data.instrument_id,
            note=data.note,
            purchase=purchase_values(data.purchase, None),
        )
        item = create_item(db, ctx.group, area.key, values)
        if data.parent_id is not None:
            # Same rules as PATCH; a refused set undoes the creation (the rollback below)
            set_parent(db, ctx.group, item, data.parent_id)
    except (InventoryError, PurchaseError) as error:
        db.rollback()
        raise unprocessable(at_purchase(error)) from error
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
        and ``parent_id``; 409 for an inventory number in use, an item in another set or a category
        that would hide the item from a partner group that still has it issued; 422 for
        a value the inventory cannot take, a category that would take a shared item out of the
        grant or a set ``sets.add_part`` refuses.
    """
    require_write(ctx, visible)
    item = visible.item
    sent = data.model_fields_set
    if "parent_id" in sent and visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY))

    def pick(name: str, current: Any) -> Any:
        """Takes the sent value of a field, or the current one when it was left out."""
        return getattr(data, name) if name in sent else current

    try:
        name = pick("name", item.name)
        if name is None:
            raise InventoryError(_("Die Bezeichnung fehlt."), field="name")
        quantity = pick("quantity", item.quantity)
        if quantity is None:
            raise InventoryError(_("Die Anzahl fehlt."), field="quantity")
        last_checked_on = pick("last_checked_on", item.last_checked_on)
        check_checked_on(last_checked_on)
        values = ItemValues(
            name=name,
            number=pick("number", item.number),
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
            check_kind=pick("check_kind", item.check_kind),
            replacement_value=pick("replacement_value", item.replacement_value),
            details=dict(pick("details", item.details) or {}),
            instrument_id=pick("instrument_id", item.instrument_id),
            note=pick("note", item.note),
            purchase=purchase_values(data.purchase if "purchase" in sent else None, item),
        )
        if not may_categorise(db, ctx.group, visible, values.category_id):
            raise InventoryError(_(WRONG_CATEGORY), field="category_id")
        # The set first: a quantity is refused for items of a set, so taking an item out and
        # giving it a quantity work in one request
        if "parent_id" in sent:
            set_parent(db, ctx.group, item, data.parent_id)
        update_item(db, item, values)
    except (InventoryError, PurchaseError) as error:
        db.rollback()
        raise unprocessable(at_purchase(error)) from error
    db.commit()
    return item_out_of(db, ctx, item_for_group(db, ctx.group, item.id))


def primary_main_item(visible: VisibleItem) -> InventoryItem:
    """Returns the item of the path as the main item of a set, for the group that owns it.

    :param visible: Item from the path.
    :return: The item.
    :raises HTTPException: 403 for a shared item, only its primary group changes its set.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY))
    return visible.item


@router.get("/items/{item_id}/part-candidates")
def list_part_candidates(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    visible: ItemByPath,
    area: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    category_id: uuid.UUID | None = None,
) -> ItemPage:
    """Lists the items that can become parts of the set of this item (#631).

    These are the items of the group that `POST …/items/{id}/parts` accepts: single items, not
    retired, in no set yet, no main item of parts and not the item itself. Search and filters
    work like those of `GET …/items`.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param visible: The main item from the path.
    :param area: Only this area (`AreaOut.key`), all areas when empty.
    :param q: Text searched in inventory number, name, serial number, maker and model.
    :param category_id: Only items of this category.
    :return: One page of items, empty when the item cannot be a main item (itself a part,
        retired or a stock).
    :raises HTTPException: 403 for a shared item, 422 for an unknown area.
    """
    main = primary_main_item(visible)
    if area is not None and area not in TYPES_BY_KEY:
        raise refused_field("area", _("Diesen Bereich gibt es nicht."))
    filters = ItemFilters(
        query=q.strip(), category_id=category_id, page=paging.page, per_page=paging.per_page
    )
    found, total = set_candidates(db, ctx.group, main, area, filters)
    loans = open_item_loans(db, [item.item.id for item in found])
    states = check_states(db, [item.item for item in found])
    parts = visible_part_ids(db, ctx.group, [item.item.id for item in found])
    parents = visible_parent_ids(db, ctx.group, [item.item for item in found])
    codes = item_codes(db, ctx.group, found)
    attachments = item_attachments(db, ctx, found)
    return ItemPage(
        **paging.of(
            found,
            total,
            lambda item: item_out(
                ctx,
                item,
                loans.get(item.item.id, []),
                states.get(item.item.id),
                parts.get(item.item.id),
                parents.get(item.item.id),
                codes.get(item.item.id),
                attachments.get(item.item.id, ()),
            ),
        )
    )


@router.post("/items/{item_id}/parts")
def post_parts(
    data: PartsInput, ctx: ApiInventoryWriteAccess, db: DbSession, visible: ItemByPath
) -> ItemOut:
    """Adds several items to the set of this item, all or none (#631).

    :param data: Ids of the new parts.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: The main item from the path.
    :return: The main item with its new `part_ids`.
    :raises HTTPException: 403 for a shared item, 422 when the main item cannot have parts or an
        item cannot join: `detail` has `message` and `problems`, one entry per refused id
        (`object_id`, `label`, `error`, `reserved`); nothing is added then.
    """
    require_write(ctx, visible)
    main = primary_main_item(visible)
    try:
        add_parts(db, main, data.item_ids)
    except PartsRefused as error:
        db.rollback()
        places = {item_id: place for place, item_id in enumerate(data.item_ids)}
        raise problems_error(
            str(error),
            error.problems,
            [(f"item_ids.{places[each.object_id]}", each.reason) for each in error.problems],
        ) from error
    db.commit()
    return item_out_of(db, ctx, item_for_group(db, ctx.group, main.id))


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
        raise refused_field("retired_on", _("Das Datum liegt in der Zukunft."))
    try:
        retire_item(db, visible.item, day, data.reason)
    except InventoryError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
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
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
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
    :raises HTTPException: 403 for an item another group shares, 409 for one that is still
        issued.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY_GROUP))
    try:
        delete_item(db, visible.item, file_store(request.app.state.settings))
    except InventoryError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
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
            AreaOut(key=area.key, label=str(area.label), prefix=area.prefix, fields=field_out(area))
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
            db,
            ctx.group,
            area.key,
            data.name,
            data.number_prefix,
            data.check_interval_months,
            check_kinds=data.check_kinds,
            check_intervals=data.check_intervals,
            # Clients before #488 send only the default, it becomes the list
            learn_default="check_intervals" not in data.model_fields_set,
        )
        set_sizes(category, data.size_options)
        # Without value_options the category keeps the default lists of its area (#493)
        if "value_options" in data.model_fields_set:
            set_value_options(category, data.value_options)
        set_free_fields(category, data.free_fields)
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
    sent = data.model_fields_set
    default = (
        data.check_interval_months
        if "check_interval_months" in sent
        else category.check_interval_months
    )
    if (
        "check_intervals" in sent
        and "check_interval_months" not in sent
        and default not in (data.check_intervals or [])
    ):
        # The kept default left the new list
        default = None
    try:
        update_category(
            db,
            category,
            data.name if data.name is not None else category.name,
            data.number_prefix if data.number_prefix is not None else category.number_prefix,
            default,
            check_kinds=(data.check_kinds or []) if "check_kinds" in sent else None,
            check_intervals=(data.check_intervals or []) if "check_intervals" in sent else None,
            # Clients before #488 send only the default, it joins the list
            learn_default="check_intervals" not in sent,
        )
        set_sizes(
            category,
            (data.size_options or [])
            if "size_options" in data.model_fields_set
            else list(category.size_options or []),
        )
        if "value_options" in data.model_fields_set:
            set_value_options(category, data.value_options or {})
        if "free_fields" in data.model_fields_set:
            set_free_fields(category, data.free_fields or [])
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
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
