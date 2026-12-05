# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of the inventory for the offline sync of the app (#208).

A changed item gets the next change number of its primary group in ``change_seq``. Besides, every
group that sees the item gets a row in ``inventory_sync_entries`` with the next number of its own
counter: the primary group and the groups a grant covers it for (whole inventory or its
category). A group that saw the item before the change and no longer does (category changed,
moved to another group, deleted) gets the row marked ``deleted``. "Saw before" is what the old
primary group and category give under the current grants, plus every group that still has a live
row. Categories are synced only to their own group.

A new short link code (``LinkKind.created``), a part joining or leaving a set and a change of
the name or inspection interval of a category renumber the items concerned too, their form in the
API changed.

Within one change the groups are numbered in the order of their ids. Changes of several items in
one transaction can still lock group rows in another order; Postgres then aborts one of two
concurrent transactions, which only happens when two groups that share items write at once.

Grants are not followed item by item: a new, changed or removed grant, and switching the module on
or off in a group that gives grants, raises ``groups.change_floor`` of the groups concerned to a
new number, so their next delta answers ``cursor_expired`` and the app syncs in full. These are
rare acts of the board, a full sync is the simple and safe answer.

Rows must be written through the session; bulk ``update()`` and ``delete()`` statements fire no
events and must not be used on ``inventory_items``, ``inventory_categories`` or
``inventory_shares``. Importing this module registers the events.
"""

import uuid
from collections.abc import Collection, Iterable

from sqlalchemy import Connection, event, inspect, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.change_seq import has_changes, next_change
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryShare,
    InventorySyncEntry,
)
from tutti.models.base import utc_now

MODULE_KEY = "inventar"
# Kinds of rows in inventory_sync_entries and of entries in the sync
ITEM = "item"
CATEGORY = "category"


def _receivers(
    connection: Connection, owner_id: uuid.UUID, category_id: uuid.UUID | None
) -> set[uuid.UUID]:
    """Finds the groups a grant of the owner covers an item for.

    Account and module switch are not checked here: the sync checks visibility again when it
    reads, a row too many only costs a lookup there.

    :param connection: Connection of the flush.
    :param owner_id: Primary group of the item.
    :param category_id: Category of the item, ``None`` for none.
    :return: Ids of the receiving groups.
    """
    scope = InventoryShare.category_id.is_(None)
    if category_id is not None:
        scope = or_(scope, InventoryShare.category_id == category_id)
    rows = connection.execute(
        select(InventoryShare.recipient_group_id).where(InventoryShare.group_id == owner_id, scope)
    ).scalars()
    return set(rows)


def _live_rows(connection: Connection, kind: str, object_id: uuid.UUID) -> set[uuid.UUID]:
    """Finds the groups whose app was told last that it has the object.

    :param connection: Connection of the flush.
    :param kind: ``item`` or ``category``.
    :param object_id: The object.
    :return: Ids of the groups with a row that is not ``deleted``.
    """
    rows = connection.execute(
        select(InventorySyncEntry.group_id).where(
            InventorySyncEntry.kind == kind,
            InventorySyncEntry.object_id == object_id,
            InventorySyncEntry.deleted.is_(False),
        )
    ).scalars()
    return set(rows)


def _write_entry(
    connection: Connection,
    group_id: uuid.UUID,
    kind: str,
    object_ids: uuid.UUID | Collection[uuid.UUID],
    *,
    deleted: bool,
    seq: int | None = None,
) -> None:
    """Writes or overwrites the rows of one group for some objects with one new change number.

    Objects with the same number are ordered by kind and id in the sync.

    :param connection: Connection of the flush.
    :param group_id: The group that sees (or saw) the objects.
    :param kind: ``item`` or ``category``.
    :param object_ids: The object, or several.
    :param deleted: Whether the objects are gone for the group.
    :param seq: Change number already taken for this group in the same change, else a new one.
    """
    ids = [object_ids] if isinstance(object_ids, uuid.UUID) else sorted(object_ids)
    if not ids:
        return
    number = seq if seq is not None else next_change(connection, group_id)
    if number is None:
        # The group is gone (deleted in the same flush), nobody is left to tell
        return
    now = utc_now()
    statement = insert(InventorySyncEntry).values(
        [
            {
                "id": uuid.uuid4(),
                "group_id": group_id,
                "kind": kind,
                "object_id": object_id,
                "change_seq": number,
                "deleted": deleted,
                "changed_at": now,
            }
            for object_id in ids
        ]
    )
    connection.execute(
        statement.on_conflict_do_update(
            index_elements=["group_id", "kind", "object_id"],
            set_={
                "change_seq": statement.excluded.change_seq,
                "deleted": statement.excluded.deleted,
                "changed_at": statement.excluded.changed_at,
            },
        )
    )


def publish_item(
    connection: Connection,
    item_id: uuid.UUID,
    now: tuple[uuid.UUID, uuid.UUID | None] | None,
    before: Iterable[tuple[uuid.UUID, uuid.UUID | None]] = (),
    target: InventoryItem | None = None,
    *,
    new: bool = False,
) -> None:
    """Numbers a change of an item and tells every group that sees it, or saw it.

    The primary group's number also goes into ``inventory_items.change_seq``. Groups are numbered
    in the order of their ids, the primary group among them: two changes that touch the same
    groups lock their rows in the same order and cannot deadlock each other.

    :param connection: Connection of the flush.
    :param item_id: The item.
    :param now: Primary group and category after the change, ``None`` when it was deleted.
    :param before: Primary group and category before the change, as far as they may differ.
    :param target: The flushed item, kept in step with its new number; ``None`` when not loaded.
    :param new: The item was just inserted, no group has a row for it yet.
    """
    audience: set[uuid.UUID] = set()
    if now is not None:
        audience = {now[0], *_receivers(connection, *now)}
    saw = set() if new else _live_rows(connection, ITEM, item_id)
    for owner_id, category_id in before:
        saw |= {owner_id, *_receivers(connection, owner_id, category_id)}
    for group_id in sorted(audience | saw):
        seq = next_change(connection, group_id)
        if now is not None and group_id == now[0]:
            connection.execute(
                update(InventoryItem).where(InventoryItem.id == item_id).values(change_seq=seq)
            )
            if target is not None:
                # Keep the object in step without a second flush
                target.__dict__["change_seq"] = seq
        _write_entry(connection, group_id, ITEM, item_id, deleted=group_id not in audience, seq=seq)


def mark_item_changed(connection, item_id) -> None:  # noqa: ANN001
    """Gives an item a new change number without loading it, e.g. for a loan or a part.

    :param connection: Connection of the flush.
    :param item_id: Id of the item; an item that is gone (deleted in the same flush) is skipped.
    """
    row = connection.execute(
        select(InventoryItem.group_id, InventoryItem.category_id).where(InventoryItem.id == item_id)
    ).first()
    if row is None:
        return
    publish_item(connection, item_id, (row.group_id, row.category_id))


def renumber_items(
    connection: Connection,
    owner_id: uuid.UUID,
    category_id: uuid.UUID | None,
    item_ids: Collection[uuid.UUID],
) -> None:
    """Gives many items of one group and category one new number per group that sees them.

    For changes that leave visibility as it is, e.g. a renamed category: one number and one
    statement per group instead of a round per item.

    :param connection: Connection of the flush.
    :param owner_id: Primary group of the items.
    :param category_id: Their common category, ``None`` for none.
    :param item_ids: The items.
    """
    if not item_ids:
        return
    for group_id in sorted({owner_id, *_receivers(connection, owner_id, category_id)}):
        seq = next_change(connection, group_id)
        if seq is None:
            continue
        if group_id == owner_id:
            connection.execute(
                update(InventoryItem)
                .where(InventoryItem.id.in_(list(item_ids)))
                .values(change_seq=seq)
            )
        _write_entry(connection, group_id, ITEM, item_ids, deleted=False, seq=seq)


def _touch_parents(
    connection: Connection, item_id: uuid.UUID, parent_ids: Iterable[uuid.UUID | None]
) -> None:
    """Renumbers the main items a part joined or left, their list of parts changed.

    :param connection: Connection of the flush.
    :param item_id: The part itself, skipped.
    :param parent_ids: Old and new main item, ``None`` for none.
    """
    for parent_id in sorted({p for p in parent_ids if p is not None and p != item_id}):
        mark_item_changed(connection, parent_id)


def _old_value(target: object, key: str, current: object) -> object:
    """Reads the value an attribute had before the flush.

    :param target: The flushed object.
    :param key: Name of the attribute.
    :param current: Its value now, returned when it did not change.
    :return: The old value.
    """
    history = inspect(target).attrs[key].history
    return history.deleted[0] if history.deleted else current


@event.listens_for(InventoryItem, "after_insert")
def numbered_on_insert(mapper, connection, target: InventoryItem) -> None:  # noqa: ANN001
    """Numbers a new item and tells the groups that see it.

    :param mapper: Mapper of the item (unused).
    :param connection: Connection of the flush.
    :param target: The new item.
    """
    publish_item(
        connection, target.id, (target.group_id, target.category_id), target=target, new=True
    )
    _touch_parents(connection, target.id, [target.parent_id])


@event.listens_for(InventoryItem, "after_update")
def numbered_on_update(mapper, connection, target: InventoryItem) -> None:  # noqa: ANN001
    """Numbers an item whose columns changed, a touch through a relationship alone is skipped.

    :param mapper: Mapper of the item (unused).
    :param connection: Connection of the flush.
    :param target: The changed item.
    """
    if not has_changes(target):
        return
    old = (
        _old_value(target, "group_id", target.group_id),
        _old_value(target, "category_id", target.category_id),
    )
    publish_item(connection, target.id, (target.group_id, target.category_id), [old], target)
    state = inspect(target)
    parent = state.attrs["parent_id"].history
    if parent.has_changes():
        _touch_parents(connection, target.id, [*parent.deleted, *parent.added])
    if any(state.attrs[key].history.has_changes() for key in ("group_id", "category_id", "number")):
        # Who sees the item, or its number, changed: the set it belongs to lists it differently
        _touch_parents(connection, target.id, [*parent.deleted, target.parent_id])
        parts = connection.execute(
            select(InventoryItem.id).where(InventoryItem.parent_id == target.id)
        ).scalars()
        for part_id in sorted(parts):
            mark_item_changed(connection, part_id)


@event.listens_for(InventoryItem, "after_delete")
def gone_on_delete(mapper, connection, target: InventoryItem) -> None:  # noqa: ANN001
    """Tells every group that saw a deleted item that it is gone.

    :param mapper: Mapper of the item (unused).
    :param connection: Connection of the flush.
    :param target: The deleted item.
    """
    publish_item(connection, target.id, None, [(target.group_id, target.category_id)])
    _touch_parents(connection, target.id, [target.parent_id])


@event.listens_for(InventoryCategory, "after_insert")
def category_on_insert(mapper, connection, target: InventoryCategory) -> None:  # noqa: ANN001
    """Tells the group of a new category.

    :param mapper: Mapper of the category (unused).
    :param connection: Connection of the flush.
    :param target: The new category.
    """
    _write_entry(connection, target.group_id, CATEGORY, target.id, deleted=False)


@event.listens_for(InventoryCategory, "after_update")
def category_on_update(mapper, connection, target: InventoryCategory) -> None:  # noqa: ANN001
    """Tells the group of a changed category; a new name or inspection also reaches its items.

    Items carry the name of their category and take its inspection interval for the next
    inspection; whether they are inspected at all follows its lists of kinds and intervals
    (#488). Groups the items are shared with see no category of their own.

    :param mapper: Mapper of the category (unused).
    :param connection: Connection of the flush.
    :param target: The changed category.
    """
    if not has_changes(target):
        return
    _write_entry(connection, target.group_id, CATEGORY, target.id, deleted=False)
    state = inspect(target)
    if any(
        state.attrs[key].history.has_changes()
        for key in ("name", "check_interval_months", "check_kinds", "check_intervals")
    ):
        items = connection.execute(
            select(InventoryItem.id).where(InventoryItem.category_id == target.id)
        ).scalars()
        renumber_items(connection, target.group_id, target.id, list(items))


@event.listens_for(InventoryCategory, "after_delete")
def category_on_delete(mapper, connection, target: InventoryCategory) -> None:  # noqa: ANN001
    """Tells the group that a category is gone.

    :param mapper: Mapper of the category (unused).
    :param connection: Connection of the flush.
    :param target: The deleted category.
    """
    _write_entry(connection, target.group_id, CATEGORY, target.id, deleted=True)


def force_full_sync(connection: Connection, group_ids: Iterable[uuid.UUID]) -> None:
    """Makes the next delta of some groups answer ``cursor_expired``, so their apps sync in full.

    The floor goes to a fresh change number: every cursor handed out before is below it.

    :param connection: Connection of the flush.
    :param group_ids: The groups.
    """
    for group_id in sorted(set(group_ids)):
        seq = next_change(connection, group_id)
        if seq is None:
            continue
        connection.execute(update(Group).where(Group.id == group_id).values(change_floor=seq))


@event.listens_for(InventoryShare, "after_insert")
@event.listens_for(InventoryShare, "after_update")
@event.listens_for(InventoryShare, "after_delete")
def grant_changes_sync(mapper, connection, target: InventoryShare) -> None:  # noqa: ANN001
    """Lets the receiving group of a new, changed or removed grant sync in full.

    :param mapper: Mapper of the grant (unused).
    :param connection: Connection of the flush.
    :param target: The grant.
    """
    groups = {target.recipient_group_id}
    if inspect(target).attrs["recipient_group_id"].history.deleted:
        groups |= set(inspect(target).attrs["recipient_group_id"].history.deleted)
    force_full_sync(connection, groups)


@event.listens_for(Group, "after_update")
def module_switch_changes_sync(mapper, connection, target: Group) -> None:  # noqa: ANN001
    """Lets the partners of a group sync in full when its grants change meaning.

    Grants of a group without the module are not in effect, so switching it on or off changes
    what the receivers see. A group that moves to another account loses its grants across the
    border. A new name changes ``owner_name`` of every item it shares.

    :param mapper: Mapper of the group (unused).
    :param connection: Connection of the flush.
    :param target: The changed group.
    """
    state = inspect(target)
    modules = state.attrs["enabled_modules"].history
    account = state.attrs["account_id"].history
    switched = modules.has_changes() and (
        (MODULE_KEY in (modules.deleted[0] if modules.deleted else []))
        != (MODULE_KEY in (target.enabled_modules or []))
    )
    renamed = state.attrs["name"].history.has_changes()
    if not switched and not account.has_changes() and not renamed:
        return
    receivers = set(
        connection.execute(
            select(InventoryShare.recipient_group_id).where(InventoryShare.group_id == target.id)
        ).scalars()
    )
    if not switched and not account.has_changes():
        # Only owner_name of the shared items changed, only their receivers see it
        force_full_sync(connection, receivers)
        return
    givers = connection.execute(
        select(InventoryShare.group_id).where(InventoryShare.recipient_group_id == target.id)
    ).scalars()
    force_full_sync(connection, {target.id, *receivers, *givers})


def items_got_codes(db: Session, item_ids: Collection[uuid.UUID]) -> None:
    """Renumbers items that just got a short link code, so ``short_code`` reaches the app.

    Hooked into ``LinkKind.created`` of ``links.LINK_KIND``: codes are stored with a plain
    insert that fires no mapper event.

    :param db: Database session that stored the codes.
    :param item_ids: The items.
    """
    connection = db.connection()
    for item_id in sorted(item_ids):
        mark_item_changed(connection, item_id)
