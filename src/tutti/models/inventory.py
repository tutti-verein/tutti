# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tables of the module "Inventar": categories and items of a group (#200).

An item belongs to exactly one area (``tutti.modules.inventar.types``) and optionally to one
category of its group inside that area. The group of an item is its primary group, sharing with
other groups of the account comes with #227. Fields every area has are columns, the extra fields
of an area live in ``details`` and are checked against the area by the service. Whether an item is
lent or in repair is not stored here but derived from loans and maintenance records (#212), the
next inspection from the last one and the interval of the item or its category.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.conditions import Condition
from tutti.models.base import Base, string_enum, utc_now
from tutti.models.group import Membership

# Condition of an item; the list lives in the core because loans of every module use it (#492)
ItemCondition = Condition


class InventoryCategory(Base):
    """A category inside one area of the inventory of a group, e.g. "Blechblasinstrument"."""

    __tablename__ = "inventory_categories"
    __table_args__ = (
        CheckConstraint("check_interval_months >= 1", name="check_interval_positive"),
        # Names are unique per area and group, whatever the case, as the service checks
        Index(
            "uq_inventory_categories_group_id_area_name",
            "group_id",
            "area",
            func.lower(text("name")),
            unique=True,
        ),
        Index("ix_inventory_categories_group_id_area", "group_id", "area"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Key of the area (ItemType.key); areas are fixed in code, so no table of their own
    area: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    # Prefix of new inventory numbers in this category, e.g. "IN" gives IN-0001
    number_prefix: Mapped[str] = mapped_column(String(10))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Default months between two inspections of its items (#212); empty or one of
    # ``check_intervals`` (#488), an item may choose another one of the list
    check_interval_months: Mapped[int | None] = mapped_column(Integer)
    # Kinds of inspection its items may get, e.g. ["Elektroprüfung (DGUV V3)"] (#488)
    check_kinds: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Intervals in whole months its items may get, sorted and each once (#488); with
    # ``check_kinds`` empty as well its items are not inspected at all
    check_intervals: Mapped[list[int]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Sizes its items come in, in this order; the item form offers only these (#485)
    size_options: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Keys of the listed fields whose items may carry a value outside the list, e.g. ["size"]
    # (#485); a listed field not named here is a closed list
    free_fields: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Values of the other listed extra fields by key, e.g. {"colour": ["Schwarz"]} (#485)
    value_options: Mapped[dict[str, list[str]]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InventoryItem(Base):
    """One item of the inventory, or a stock of equal things when ``quantity`` is above 1."""

    __tablename__ = "inventory_items"
    __table_args__ = (
        # Inventory numbers are unique per group, whatever the case ("in-0001" is IN-0001)
        Index(
            "uq_inventory_items_group_id_number",
            "group_id",
            func.lower(text("number")),
            unique=True,
        ),
        Index("ix_inventory_items_group_id_area", "group_id", "area"),
        Index("ix_inventory_items_group_id_change_seq", "group_id", "change_seq"),
        # 0 is a stock whose units were all written off as lost (#483)
        CheckConstraint("quantity >= 0", name="quantity_not_negative"),
        CheckConstraint("purchase_cost >= 0", name="purchase_cost_not_negative"),
        CheckConstraint("replacement_value >= 0", name="replacement_value_not_negative"),
        CheckConstraint("check_interval_months >= 1", name="check_interval_positive"),
        CheckConstraint("parent_id <> id", name="parent_not_self"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    area: Mapped[str] = mapped_column(String(32))
    # Main item of a set (#211), e.g. the instrument of instrument, case and mouthpiece; one
    # level only and in the same primary group, both checked by ``sets.py``
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_items.id", ondelete="SET NULL"), index=True
    )
    # A category in use cannot be deleted, the service moves or empties its items first
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_categories.id"), index=True
    )
    number: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    manufacturer: Mapped[str | None] = mapped_column(String(200))
    model: Mapped[str | None] = mapped_column(String(200))
    serial_number: Mapped[str | None] = mapped_column(String(100))
    # Stock of equal things (e.g. 40 chairs); lending and scanning only for single items
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    unit: Mapped[str] = mapped_column(String(20), default="Stück", server_default="Stück")
    condition: Mapped[ItemCondition | None] = mapped_column(string_enum(ItemCondition))
    location: Mapped[str | None] = mapped_column(String(200))
    # Last inspection or service; by hand or from a finished maintenance record (#212)
    last_checked_on: Mapped[date | None] = mapped_column(Date)
    # Months between two inspections, before the interval of the category (#212); one of the
    # category's ``check_intervals`` (#488), an older value stays until it is changed
    check_interval_months: Mapped[int | None] = mapped_column(Integer)
    # Kind of inspection, one of the category's ``check_kinds`` (#488)
    check_kind: Mapped[str | None] = mapped_column(String(100))
    # Euros with cents, what a replacement would cost today (insurance)
    replacement_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Extra fields of the area (ItemType.fields), checked by the service
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    # Instruments may point to the global list, so scores and inventory share the names
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL")
    )
    note: Mapped[str | None]
    # Retired instead of deleted: the item and its history stay, it leaves the lists
    retired_on: Mapped[date | None] = mapped_column(Date)
    retired_reason: Mapped[str | None] = mapped_column(String(200))
    # Purchase data as on score sets (tutti.purchase)
    purchase_date: Mapped[date | None] = mapped_column(Date)
    purchase_shop: Mapped[str | None]
    invoice_number: Mapped[str | None]
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    receipt_stored_name: Mapped[str | None]
    receipt_filename: Mapped[str | None]
    receipt_content_type: Mapped[str | None]
    receipt_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    # Change number in the group for the offline sync of the app (#208), set by mapper events
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))

    category: Mapped[InventoryCategory | None] = relationship()


class ShareLevel(StrEnum):
    """How far a grant reaches into the receiving group; each level includes the one before."""

    READ = "read"
    ISSUE = "issue"
    WRITE = "write"


class InventoryShare(Base):
    """A grant of the primary group to another group of the same account (#227).

    Without ``category_id`` the grant covers the whole inventory of the primary group, otherwise
    the items of that one category. What a member of the receiving group may do is the level of
    the grant and their own permissions in their group, whichever is less.
    """

    __tablename__ = "inventory_shares"
    __table_args__ = (
        # One grant per receiving group and scope; the zero id stands for "whole inventory"
        Index(
            "uq_inventory_shares_scope",
            "group_id",
            "recipient_group_id",
            func.coalesce(
                text("category_id"), text("'00000000-0000-0000-0000-000000000000'::uuid")
            ),
            unique=True,
        ),
        Index("ix_inventory_shares_recipient_group_id", "recipient_group_id"),
        CheckConstraint("group_id <> recipient_group_id", name="not_to_itself"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Primary group, the owner of the items
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    recipient_group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE")
    )
    # Only this category, or the whole inventory when empty
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_categories.id", ondelete="CASCADE")
    )
    level: Mapped[ShareLevel] = mapped_column(string_enum(ShareLevel))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    category: Mapped[InventoryCategory | None] = relationship()


class MaintenanceKind(StrEnum):
    """What a maintenance record is about (#212)."""

    MAINTENANCE = "maintenance"
    REPAIR = "repair"
    INSPECTION = "inspection"


class MaintenanceStatus(StrEnum):
    """Where a maintenance record stands, the values of the sheet "Reparaturen-Wartung"."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    DEFERRED = "deferred"


class ReportKind(StrEnum):
    """What a member reported about an item issued to them (#425)."""

    DAMAGE = "damage"
    LOSS = "loss"


class InventoryMaintenance(Base):
    """A service, repair or inspection of one item (#212).

    Records belong to the primary group of the item and move with it. A repair that is open or in
    progress puts the item "in Reparatur"; a finished service or inspection sets
    ``last_checked_on`` of the item. ``next_due_on`` overrides the interval for the next
    inspection, like "nächste Wartung" of the sheet.

    A record a member reported under "Meine Ausrüstung" (#425) carries ``report_kind`` and the
    membership that reported it, which may belong to a partner group that issued the item. The
    kind stays when the member leaves, so the record still reads as a member's report.
    ``report_text`` keeps the member's words: ``description`` is the work, which those who look
    after the item extend with workshop or costs, and the member never sees those.
    """

    __tablename__ = "inventory_maintenance"
    __table_args__ = (
        Index("ix_inventory_maintenance_item_id", "item_id"),
        Index("ix_inventory_maintenance_group_id_status", "group_id", "status"),
        CheckConstraint("cost >= 0", name="cost_not_negative"),
        CheckConstraint("done_on IS NULL OR done_on >= reported_on", name="done_after_reported"),
        # A reporting member only comes with the kind of the report
        CheckConstraint(
            "reported_by_membership_id IS NULL OR report_kind IS NOT NULL", name="report_has_kind"
        ),
        # A report keeps the member's words, and only a report has them
        CheckConstraint("(report_kind IS NULL) = (report_text IS NULL)", name="report_has_text"),
        # The member's own reports under "Meine Ausrüstung" (#425)
        Index("ix_inventory_maintenance_reported_by_membership_id", "reported_by_membership_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Primary group of the item; set again when the item moves to another group
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory_items.id", ondelete="CASCADE"))
    kind: Mapped[MaintenanceKind] = mapped_column(string_enum(MaintenanceKind))
    status: Mapped[MaintenanceStatus] = mapped_column(string_enum(MaintenanceStatus))
    # Damage or work, "Schaden / Wartungsarbeit" of the sheet
    description: Mapped[str] = mapped_column(String(500))
    reported_on: Mapped[date] = mapped_column(Date)
    done_on: Mapped[date | None] = mapped_column(Date)
    result: Mapped[str | None]
    # Company or person who did the work
    provider: Mapped[str | None] = mapped_column(String(200))
    invoice_number: Mapped[str | None] = mapped_column(String(200))
    # Euros with cents
    cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Next inspection as agreed, before the interval of item or category
    next_due_on: Mapped[date | None] = mapped_column(Date)
    # Kind of inspection of an inspection record, one of the category's ``check_kinds`` (#488)
    check_kind: Mapped[str | None] = mapped_column(String(100))
    note: Mapped[str | None]
    # Damage or loss a member reported (#425); empty for records of those who look after it
    report_kind: Mapped[ReportKind | None] = mapped_column(string_enum(ReportKind))
    # Membership that reported it, in the group that issued the item; empty once it is gone
    reported_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    # Text of the report as the member sent it, never changed; what the member reads
    report_text: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    reported_by: Mapped[Membership | None] = relationship()


class AttachmentKind(StrEnum):
    """What an attachment of an item is: who sees it follows from this."""

    # Seen by everyone who sees the item, also a partner group
    PHOTO = "photo"
    # Manuals, invoices, inspection reports; seen only with write access, like purchase data
    DOCUMENT = "document"


class InventoryAttachment(Base):
    """A photo or document of one item in the file store (#203).

    Files are stored under the primary group of the item (``attachment_key``) and move with it.
    At most one photo is the cover, shown in lists; one document may be the invoice of the
    purchase, it then counts as the receipt of the purchase data. A link to a maintenance record
    falls away when the record is deleted, the file stays with the item. Stored and preview size
    both count towards the storage quota (``quotas/events.py``).
    """

    __tablename__ = "inventory_attachments"
    __table_args__ = (
        Index("ix_inventory_attachments_item_id_position", "item_id", "position"),
        Index("ix_inventory_attachments_group_id", "group_id"),
        Index("ix_inventory_attachments_maintenance_id", "maintenance_id"),
        # At most one cover and one purchase receipt per item
        Index(
            "uq_inventory_attachments_item_id_cover",
            "item_id",
            unique=True,
            postgresql_where=text("is_cover"),
        ),
        Index(
            "uq_inventory_attachments_item_id_purchase_receipt",
            "item_id",
            unique=True,
            postgresql_where=text("purchase_receipt"),
        ),
        CheckConstraint("NOT is_cover OR kind = 'photo'", name="cover_is_photo"),
        CheckConstraint("NOT purchase_receipt OR kind = 'document'", name="receipt_is_document"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Primary group of the item; set again when the item moves to another group
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory_items.id", ondelete="CASCADE"))
    maintenance_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_maintenance.id", ondelete="SET NULL")
    )
    kind: Mapped[AttachmentKind] = mapped_column(string_enum(AttachmentKind))
    title: Mapped[str | None] = mapped_column(String(200))
    # Name of the upload, offered again on download
    filename: Mapped[str] = mapped_column(String(255))
    # Generated names in the file store, see attachment_key
    stored_name: Mapped[str] = mapped_column(String(64))
    preview_stored_name: Mapped[str | None] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    preview_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Checksum of the stored bytes, lets the app skip files it already has
    sha256: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    is_cover: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    purchase_receipt: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class InventoryCount(Base):
    """A stocktaking ("Inventur") of the own items of a group, one area and/or location (#241).

    Starting it copies the items in use into entries with their quantity as target. While
    ``finished_at`` is empty the entries are checked off; finishing writes the results to the
    items (last inspection, condition, optionally the counted quantity) and their history.
    """

    __tablename__ = "inventory_counts"
    __table_args__ = (Index("ix_inventory_counts_group_id_finished_at", "group_id", "finished_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Key of the area (ItemType.key), empty for all areas
    area: Mapped[str | None] = mapped_column(String(32))
    # Location as on the items, compared without case; empty for all locations
    location: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    entries: Mapped[list["InventoryCountEntry"]] = relationship(
        back_populates="count",
        cascade="all, delete-orphan",
        order_by="InventoryCountEntry.number",
    )


class InventoryCountEntry(Base):
    """One item of a stocktaking: target from the start, result from the check (#241).

    Number, name and unit are copied at the start, so the list stays readable when the item is
    deleted later (``item_id`` becomes empty then). ``counted_quantity`` is empty until the item is
    checked, 0 means missing. Items found that were not on the list get an entry that is not
    ``listed``, with target 0; a stock that was out completely is on the list with target 0 (#1148).
    ``shelf_quantity`` is what should have lain in the store when a stock was counted, because units
    go out and come back while a count is open (#1075).
    """

    __tablename__ = "inventory_count_entries"
    __table_args__ = (
        # An item is on a list once; deleted items (empty id) do not collide
        Index("uq_inventory_count_entries_count_id_item_id", "count_id", "item_id", unique=True),
        CheckConstraint("expected_quantity >= 0", name="expected_not_negative"),
        CheckConstraint("counted_quantity >= 0", name="counted_not_negative"),
        CheckConstraint("shelf_quantity >= 0", name="shelf_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    count_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inventory_counts.id", ondelete="CASCADE")
    )
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory_items.id", ondelete="SET NULL"), index=True
    )
    number: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(20))
    # Single item (quantity 1 at the start): found or missing; otherwise a stock that is counted
    single: Mapped[bool]
    # On the list from the start; an item found that was not on it has no target (#1148)
    listed: Mapped[bool]
    expected_quantity: Mapped[int] = mapped_column(Integer)
    counted_quantity: Mapped[int | None] = mapped_column(Integer)
    # Stock minus the units out at the moment of counting; empty for single and unchecked items
    shelf_quantity: Mapped[int | None] = mapped_column(Integer)
    # Condition seen while counting, written to the item when the count is finished
    condition: Mapped[ItemCondition | None] = mapped_column(string_enum(ItemCondition))
    # Remark or measure ("Maßnahme/Bemerkung" of the sheet)
    note: Mapped[str | None]
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    count: Mapped[InventoryCount] = relationship(back_populates="entries")


class InventorySyncEntry(Base):
    """What a group's app learns about one item or category in the offline sync (#208).

    One row per group and object, overwritten on every change: the change number of that group
    (``groups.change_seq``) and whether the object is gone for the group. The group is the one
    that sees the object, not its owner: an item shared with two other groups has three rows, each
    numbered by the counter of its own group. So one cursor per group covers own and shared
    items, and a group that loses sight of an item (category changed, moved to another group,
    deleted) gets ``deleted`` with a new number. Written only by the mapper events in
    ``modules/inventar/events.py``; deleted rows expire after the retention of the sync.
    """

    __tablename__ = "inventory_sync_entries"
    __table_args__ = (
        Index(
            "uq_inventory_sync_entries_group_id_kind_object_id",
            "group_id",
            "kind",
            "object_id",
            unique=True,
        ),
        Index("ix_inventory_sync_entries_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # "item" or "category"
    kind: Mapped[str] = mapped_column(String(16))
    # No foreign key: the row outlives a deleted item to report it
    object_id: Mapped[uuid.UUID]
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted: Mapped[bool] = mapped_column(default=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
