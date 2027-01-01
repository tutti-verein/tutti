# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of inventory items (#225): what happened to each item, written while it is flushed.

A ``before_flush`` listener looks at the items of the flush and adds events to it, so every way
of changing an item is recorded the same way: pages, API and later the import. Changed fields
carry old and new value, extra fields of the area appear as ``details.<key>``. Retiring, taking
back a retirement and moving to another group are events of their own. Loans (the import #204,
issuing #209) and maintenance (#212, ``maintenance.py``) write into the same history. Joining
or leaving a set (#211, ``sets.py``) is an event of the part and of its main item. Deleting
an item removes its loans and the names of free-text recipients like for score sets, retiring
removes those names, moving takes history, loans and maintenance records to the new group.
The short link of an item (#217) moves with it as well, a printed label keeps working; deleting
the item removes the link, its code answers 404 from then on.

Like ``events.py`` this relies on items being written through the session; bulk ``update()`` and
``delete()`` statements bypass it. Grants keep their own history (kind ``inventar.share``),
because they cover a category or the whole inventory and not one item.
"""

import uuid
from typing import Any

from sqlalchemy import event, inspect, update
from sqlalchemy.orm import Session

from tutti.history.found import name_with
from tutti.history.kinds import HistoryKind
from tutti.history.service import is_suspended, jsonable, record_event
from tutti.i18n import _l
from tutti.links.service import forget_links
from tutti.loans.service import anonymise_objects, forget_object
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    ObjectEvent,
    ObjectLink,
)
from tutti.modules.inventar.access import WRITE
from tutti.modules.inventar.history_objects import find_items
from tutti.modules.inventar.history_text import item_event, present_item_event
from tutti.modules.inventar.maintenance import HISTORY_FIELDS as MAINTENANCE_FIELDS
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.types import ITEM_TYPES

# Kind of items in the history (and later in loans and short links)
ITEM_KIND = ITEM_LOAN_KIND

# Columns of an item that appear in the history, with their German names; the category is
# recorded by name, retiring and the owning group as events of their own
ITEM_FIELDS: dict[str, str] = {
    "name": _l("Bezeichnung"),
    "number": _l("Inventarnummer"),
    "manufacturer": _l("Hersteller"),
    "model": _l("Modell"),
    "serial_number": _l("Seriennummer"),
    "quantity": _l("Menge"),
    "unit": _l("Einheit"),
    "condition": _l("Zustand"),
    "location": _l("Standort"),
    "last_checked_on": _l("Zuletzt geprüft"),
    "check_interval_months": _l("Prüfintervall (Monate)"),
    "check_kind": _l("Prüfart"),
    "replacement_value": _l("Wiederbeschaffungswert"),
    "note": _l("Bemerkung"),
    "purchase_date": _l("Kaufdatum"),
    "purchase_shop": _l("Shop"),
    "invoice_number": _l("Rechnungsnummer"),
    "purchase_cost": _l("Kosten"),
    "receipt_filename": _l("Beleg"),
}

# Extra fields of every area, stored under ``details.<key>``; a key used by two areas keeps the
# label of the first. Former fields (#466) keep their label, older entries still name them
DETAIL_FIELDS: dict[str, str] = {}
for _item_type in ITEM_TYPES:
    for _field in (*_item_type.fields, *_item_type.former_fields):
        DETAIL_FIELDS.setdefault(f"details.{_field.key}", _field.label)

HISTORY_KIND = HistoryKind(
    key=ITEM_KIND,
    label=_l("Gegenstand"),
    # Like the score sets: the history names who had an item, so only those who look after it
    read_permission=WRITE,
    write_permission=WRITE,
    events={
        "retired": _l("Ausgesondert"),
        "restored": _l("Wieder aufgenommen"),
        "moved": _l("Umgebucht"),
        # Items are issued, not lent (#209); the events themselves come from tutti.loans
        "loaned": _l("Ausgegeben"),
        # Records of maintenance.py (#212)
        "maintenance_added": _l("Wartung eingetragen"),
        "maintenance_changed": _l("Wartung geändert"),
        "maintenance_deleted": _l("Wartung gelöscht"),
        # Damage or loss a member reported under "Meine Ausrüstung" (#425), a new repair
        "damage_reported": _l("Schaden gemeldet"),
        # Result of a stocktaking, written when it is finished (#241, counts.py)
        "counted": _l("Inventur"),
        # Sets (#211, sets.py): on the part and on its main item, ``item`` names the other one
        "set_joined": _l("In Satz aufgenommen"),
        "set_left": _l("Aus Satz genommen"),
        "part_added": _l("Teil hinzugefügt"),
        "part_removed": _l("Teil entfernt"),
    },
    fields={
        **ITEM_FIELDS,
        "category": _l("Kategorie"),
        **DETAIL_FIELDS,
        **{f"maintenance.{key}": label for key, label in MAINTENANCE_FIELDS.items()},
    },
    # Costs of maintenance are formatted by present_item_event, old events stored them as text
    amounts=frozenset({"replacement_value", "purchase_cost"}),
    # Keys, raw values and the German labels of older events in the language of the reader
    present=present_item_event,
    event_text=item_event,
    find_objects=find_items,
    name_in=name_with("number"),
)


def _shown(name: str, value: Any) -> Any:
    """Turns a stored value into what the history keeps.

    A condition stays its key (#581); ``history_text`` names it in the language of the reader,
    also the German names of older events.

    :param name: Column name.
    :param value: Stored value.
    :return: The value made JSON-compatible.
    """
    return jsonable(value)


def _old_and_new(item: InventoryItem, name: str) -> tuple[Any, Any, bool]:
    """Reads the value of a column before and after this flush.

    :param item: A persistent item of the flush.
    :param name: Column name.
    :return: Old value, new value and whether the column changed at all.
    """
    history = inspect(item).attrs[name].history
    if not history.has_changes():
        return None, None, False
    old = history.deleted[0] if history.deleted else None
    new = history.added[0] if history.added else None
    return old, new, True


def _category_name(session: Session, category_id: uuid.UUID | None) -> str | None:
    """Names a category for the history.

    :param session: Session of the flush.
    :param category_id: Id of the category, ``None`` for none.
    :return: Its name, ``None`` without one.
    """
    if category_id is None:
        return None
    category = session.get(InventoryCategory, category_id)
    return category.name if category is not None else None


def _group_name(session: Session, group_id: uuid.UUID | None) -> str | None:
    """Names a group for the history of a move.

    :param session: Session of the flush.
    :param group_id: Id of the group.
    :return: Its name, ``None`` when it cannot be found.
    """
    if group_id is None:
        return None
    group = session.get(Group, group_id)
    return group.name if group is not None else None


def _master_data(session: Session, item: InventoryItem) -> dict[str, Any]:
    """Collects what a created or deleted item is remembered by.

    :param session: Session of the flush.
    :param item: The item.
    :return: Name, number, category, quantity and location.
    """
    category = item.category
    return {
        "name": item.name,
        "number": item.number,
        "category": category.name
        if category is not None
        else _category_name(session, item.category_id),
        "quantity": item.quantity,
        "unit": item.unit,
        "location": item.location,
    }


def _changes(session: Session, item: InventoryItem) -> dict[str, list[Any]]:
    """Collects the changed fields of an item, extra fields and category included.

    :param session: Session of the flush.
    :param item: A persistent item of the flush.
    :return: ``{field: [old, new]}`` for every field whose value really changed.
    """
    changed: dict[str, list[Any]] = {}
    for name in ITEM_FIELDS:
        old, new, touched = _old_and_new(item, name)
        if touched and old != new:
            changed[name] = [_shown(name, old), _shown(name, new)]
    old, new, touched = _old_and_new(item, "category_id")
    if touched and old != new:
        changed["category"] = [_category_name(session, old), _category_name(session, new)]
    elif not touched:
        # Code that sets the relationship (move_item) leaves category_id to the flush, after
        # this listener: the column still holds the old id, the relationship the new category.
        # The old category of the relationship may be unloaded, so the column names it.
        _, new_category, relation_touched = _old_and_new(item, "category")
        new_id = new_category.id if new_category is not None else None
        if relation_touched and new_id != item.category_id:
            changed["category"] = [
                _category_name(session, item.category_id),
                new_category.name if new_category is not None else None,
            ]
    old, new, touched = _old_and_new(item, "details")
    if touched:
        before, after = old or {}, new or {}
        for key in sorted(set(before) | set(after)):
            if before.get(key) != after.get(key):
                changed[f"details.{key}"] = [jsonable(before.get(key)), jsonable(after.get(key))]
    return changed


def _record(session: Session, item: InventoryItem, event_name: str, /, **data: Any) -> None:
    """Adds one event of an item to the flush.

    :param session: Session of the flush.
    :param item: The item; a new one gets its id here.
    :param event_name: What happened.
    :param data: Details of the event.
    """
    if item.id is None:
        item.id = uuid.uuid4()
    record_event(
        session,
        group_id=item.group_id,
        kind=ITEM_KIND,
        object_id=item.id,
        event=event_name,
        data=data,
    )


def _item_label(item: InventoryItem) -> str:
    """Names an item of a set in the history of the other one.

    :param item: The item.
    :return: Inventory number and name.
    """
    return " ".join(part for part in (item.number, item.name) if part)


def _record_on_parent(
    session: Session, parent_id: uuid.UUID, event_name: str, part: InventoryItem
) -> None:
    """Adds an event of a set to the history of its main item.

    :param session: Session of the flush.
    :param parent_id: Id of the main item; nothing is written when it is deleted in this flush.
    :param event_name: ``part_added`` or ``part_removed``.
    :param part: The part.
    """
    parent = session.get(InventoryItem, parent_id)
    if parent is None or parent in session.deleted:
        return
    record_event(
        session,
        group_id=parent.group_id,
        kind=ITEM_KIND,
        object_id=parent.id,
        event=event_name,
        data={"item": _item_label(part)},
    )


def _record_set(session: Session, item: InventoryItem) -> None:
    """Records that an item joined or left a set, on both sides.

    :param session: Session of the flush.
    :param item: A persistent item of the flush.
    """
    old, new, touched = _old_and_new(item, "parent_id")
    if not touched or old == new:
        return
    for parent_id, own_event, parent_event in (
        (old, "set_left", "part_removed"),
        (new, "set_joined", "part_added"),
    ):
        if parent_id is None:
            continue
        parent = session.get(InventoryItem, parent_id)
        _record(session, item, own_event, item=_item_label(parent) if parent else None)
        _record_on_parent(session, parent_id, parent_event, item)


def _record_update(session: Session, item: InventoryItem) -> bool:
    """Records the events of a changed item: move, retiring and changed fields.

    :param session: Session of the flush.
    :param item: A persistent item of the flush.
    :return: Whether the item is retired in this flush.
    """
    old_group, new_group, touched = _old_and_new(item, "group_id")
    if touched and old_group is not None and old_group != new_group:
        # The history moves with the item: the new primary group looks after it from now on
        session.execute(
            update(ObjectEvent)
            .where(ObjectEvent.kind == ITEM_KIND, ObjectEvent.object_id == item.id)
            .values(group_id=new_group)
        )
        # So do its own loans, or the new group would not see who has it (#204); loans another
        # group made of a shared item stay with that group, it takes the item back (#209)
        session.execute(
            update(Loan)
            .where(Loan.kind == ITEM_KIND, Loan.object_id == item.id, Loan.group_id == old_group)
            .values(group_id=new_group)
        )
        # Maintenance records belong to the primary group as well (#212)
        session.execute(
            update(InventoryMaintenance)
            .where(InventoryMaintenance.item_id == item.id)
            .values(group_id=new_group)
        )
        # The code belongs to the primary group (links.py): the label on the item stays valid
        session.execute(
            update(ObjectLink)
            .where(ObjectLink.kind == ITEM_KIND, ObjectLink.object_id == item.id)
            .values(group_id=new_group)
        )
        _record(
            session,
            item,
            "moved",
            **{"from": _group_name(session, old_group), "to": _group_name(session, new_group)},
        )
    old_day, new_day, touched = _old_and_new(item, "retired_on")
    retired = touched and old_day is None and new_day is not None
    if retired:
        _record(session, item, "retired", on=new_day, reason=item.retired_reason)
    elif touched and old_day is not None and new_day is None:
        _record(session, item, "restored", on=old_day)
    _record_set(session, item)
    changed = _changes(session, item)
    if changed:
        _record(session, item, "updated", changes=changed)
    return retired


@event.listens_for(Session, "before_flush")
def record_item_history(session: Session, flush_context: object, instances: object) -> None:
    """Adds the history events of the inventory items changed in this flush.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    if is_suspended(session):
        return
    for obj in list(session.new):
        if isinstance(obj, InventoryItem):
            _record(session, obj, "created", **_master_data(session, obj))
    for obj in list(session.deleted):
        if isinstance(obj, InventoryItem):
            _record(session, obj, "deleted", **_master_data(session, obj))
            forget_object(session.connection(), ITEM_KIND, obj.id)
            forget_links(session.connection(), ITEM_KIND, obj.id)
            # A deleted part leaves its set; the main item remembers it
            if obj.parent_id is not None:
                _record_on_parent(session, obj.parent_id, "part_removed", obj)
    retired = [
        obj.id
        for obj in list(session.dirty)
        if isinstance(obj, InventoryItem)
        and session.is_modified(obj)
        and _record_update(session, obj)
    ]
    if retired:
        # Names of free-text recipients do not outlive the item (#204); an issued item cannot
        # be retired (``service.retire_items``), so only returned loans lose their names.
        # All at once, a finished count may retire hundreds (#1076)
        anonymise_objects(session.connection(), ITEM_KIND, retired)
