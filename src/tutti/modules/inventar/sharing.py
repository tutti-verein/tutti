# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sharing the inventory with other groups of the same account and moving items there (#227).

Every item belongs to exactly one primary group (``InventoryItem.group_id``). The primary group
can grant another group of its account access to its whole inventory or to single categories
(``InventoryShare``), at one of three levels: read, issue, write. What a member of the receiving
group may do with a shared item is the level of the grant and their own permissions in their
group, whichever is less. A grant is only in effect while the module is switched on in the
primary group and both groups belong to the same account.

Routes, the API and later the list, the offline sync and the short links (#201, #202, #208,
#213) load items only through ``visible_items`` and ``item_for_group``, so a shared item
behaves the same everywhere. Deleting and moving an item stay with the primary group.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, case, event, exists, func, inspect, or_, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.display_text import shown
from tutti.error_codes import coded
from tutti.filestore import FileStore
from tutti.history.service import record_event
from tutti.i18n import N_, _, _l, ngettext
from tutti.loans.reservations import describe
from tutti.loans.reservations import find as find_reservations
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    ItemCondition,
    Loan,
    MaintenanceKind,
    RecipientKind,
    ShareLevel,
)
from tutti.modules import ModuleNeededError
from tutti.modules.inventar.access import ISSUE, READ, WRITE
from tutti.modules.inventar.attachment_storage import has_attachments, move_files
from tutti.modules.inventar.events import lock_items
from tutti.modules.inventar.maintenance import OPEN_STATUSES
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    InventoryConflict,
    InventoryError,
    categories,
    category_in_group,
)
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.stored_text import source_text, stored_label

MODULE_KEY = "inventar"
# Kind of the grants in the history (``object_events``)
SHARE_HISTORY_KIND = "inventar.share"
# German names of the levels, in rising order
LEVEL_LABELS = {
    ShareLevel.READ: _l("Ansehen"),
    ShareLevel.ISSUE: _l("Ansehen und ausgeben"),
    ShareLevel.WRITE: _l("Ansehen, ausgeben und bearbeiten"),
}
# What a grant of the whole inventory is called in the history; new events store no category for
# it, events from before #586 stored this German text
WHOLE_STOCK = N_("Gesamter Bestand")
# Inventory permissions a level allows at most
LEVEL_PERMISSIONS = {
    ShareLevel.READ: frozenset({READ}),
    ShareLevel.ISSUE: frozenset({READ, ISSUE}),
    ShareLevel.WRITE: frozenset({READ, ISSUE, WRITE}),
}
# Rank of the levels, so several grants on one item give the highest
_RANK = {level: rank for rank, level in enumerate(LEVEL_LABELS)}
# Offered page sizes of the lists and the default
PAGE_SIZES = (10, 25, 50, 100)
PAGE_SIZE = 25
# Highest page asked for; keeps the offset far below the range of bigint
MAX_PAGE = 100_000
# Sort orders of the lists with their German names
SORTS = {
    "number": _l("Inventarnummer"),
    "name": _l("Bezeichnung"),
    "category": _l("Kategorie"),
    "condition": _l("Zustand"),
    "location": _l("Standort"),
    "checked": _l("Letzte Prüfung"),
}
# Which items a list shows: in use (default), of those the issued or the not issued ones (#209)
# or those in repair (#212), retired ones, or all
STATUSES = {
    "": _l("In Benutzung"),
    "issued": _l("Ausgegeben"),
    "available": _l("Verfügbar"),
    "repair": _l("In Reparatur"),
    "retired": _l("Ausgesondert"),
    "all": _l("Alle"),
}
# Own items or those other groups share
ORIGINS = {"": _l("Alle"), "own": _l("Eigene"), "shared": _l("Von anderen Gruppen")}


@dataclass(frozen=True)
class ItemFilters:
    """Search, filters, sort order and page of an item list, as given in the query string.

    :param query: Text searched in inventory number, name, serial number, maker and model.
    :param category_id: Only items of this category.
    :param condition: Only items in this condition.
    :param location: Only items kept there, whatever the case.
    :param size: Only items of this size (extra field ``size``, #211), whatever the case.
    :param cut: Only items of this cut (extra field ``cut``, #493), whatever the case.
    :param name: Only items with exactly this name, whatever the case and runs of spaces (#211).
    :param origin: ``own``, ``shared`` or empty for both.
    :param status: Empty for items in use, ``issued`` or ``available`` for those of them with at
        least one unit out or free (whichever group issued them; a stock partly out is both,
        #483), ``repair`` for those with an open
        repair, ``retired`` or ``all``.
    :param sort: One of ``SORTS``.
    :param page: Page, starting at 1.
    :param per_page: One of ``PAGE_SIZES``.
    """

    query: str = ""
    category_id: uuid.UUID | None = None
    condition: ItemCondition | None = None
    location: str = ""
    size: str = ""
    cut: str = ""
    name: str = ""
    origin: str = ""
    status: str = ""
    sort: str = "number"
    page: int = 1
    per_page: int = PAGE_SIZE


@dataclass(frozen=True)
class CategoryOption:
    """A category the filter of a list offers, labelled so that equal names stay apart (#364).

    :param id: Id of the category, the value of the filter.
    :param label: Its name; a category of another group adds that group's name in brackets.
    """

    id: uuid.UUID
    label: str


@dataclass(frozen=True)
class VisibleItem:
    """An item as one group sees it: its own, or shared with it by another group.

    :param item: The item.
    :param level: Level of the grant, ``None`` for an item of the group itself.
    :param owner_name: Name of the primary group of a shared item, ``None`` for an own item.
    """

    item: InventoryItem
    level: ShareLevel | None = None
    owner_name: str | None = None

    @property
    def shared(self) -> bool:
        """Tells whether the item belongs to another group.

        :return: ``True`` for a shared item.
        """
        return self.level is not None


def allowed_permissions(visible: VisibleItem, permissions: frozenset[str]) -> frozenset[str]:
    """Works out what a member may do with an item, from their permissions and the grant.

    :param visible: The item as the group of the member sees it.
    :param permissions: Permissions of the member in their group (``GroupContext.permissions``).
    :return: The inventory permissions in effect; for an own item those of the member.
    """
    own = permissions & LEVEL_PERMISSIONS[ShareLevel.WRITE]
    if visible.level is None:
        return own
    return own & LEVEL_PERMISSIONS[visible.level]


def _module_on():
    """Builds the condition that the module is switched on in the primary group of a grant.

    Grants of a group that switched the inventory off stay stored but are not in effect.

    :return: SQL condition over the primary group joined as ``Group``.
    """
    return Group.enabled_modules.any(MODULE_KEY)


def received_grants(db: Session, group: Group) -> list[InventoryShare]:
    """Lists the grants in effect that other groups gave this group.

    :param db: Database session.
    :param group: The receiving group.
    :return: Grants by name of the primary group, whole inventory before categories.
    """
    query = (
        select(InventoryShare)
        .join(Group, Group.id == InventoryShare.group_id)
        .where(
            InventoryShare.recipient_group_id == group.id,
            Group.account_id == group.account_id,
            _module_on(),
        )
        .order_by(func.lower(Group.name), InventoryShare.category_id.is_not(None))
    )
    return list(db.scalars(query))


def given_grants(db: Session, group: Group) -> list[InventoryShare]:
    """Lists the grants the group gave to other groups.

    :param db: Database session.
    :param group: The primary group.
    :return: Grants by name of the receiving group, whole inventory before categories.
    """
    query = (
        select(InventoryShare)
        .join(Group, Group.id == InventoryShare.recipient_group_id)
        .where(InventoryShare.group_id == group.id, Group.account_id == group.account_id)
        .order_by(func.lower(Group.name), InventoryShare.category_id.is_not(None))
    )
    return list(db.scalars(query))


def partner_groups(db: Session, group: Group) -> list[Group]:
    """Lists the groups the inventory can be shared with or moved to: the others of the account.

    :param db: Database session.
    :param group: The primary group.
    :return: Groups of the same account without this one, by name.
    """
    query = select(Group).where(Group.account_id == group.account_id, Group.id != group.id)
    return list(db.scalars(query.order_by(func.lower(Group.name))))


def _level_of(grants: list[InventoryShare], item: InventoryItem) -> ShareLevel | None:
    """Finds the highest level the grants give on one item.

    :param grants: Grants in effect for the receiving group.
    :param item: An item of another group.
    :return: The level, or ``None`` when no grant covers the item.
    """
    levels = [
        grant.level
        for grant in grants
        if grant.group_id == item.group_id
        and (grant.category_id is None or grant.category_id == item.category_id)
    ]
    return max(levels, key=_RANK.__getitem__) if levels else None


def categories_for_item(
    db: Session, group: Group, visible: VisibleItem
) -> tuple[list[InventoryCategory], bool]:
    """Lists the categories a group may put an item into without losing its grant on it.

    An own item may go into every category of the group. A shared item keeps the categories of
    its primary group, but only those a grant at its level covers: otherwise a group with a grant
    on one category could move the item out of its own reach.

    :param db: Database session.
    :param group: The group that edits.
    :param visible: The item as this group sees it.
    :return: The categories of the area, and whether "no category" is allowed too.
    """
    item = visible.item
    owner = db.get(Group, item.group_id)
    assert owner is not None
    choices = categories(db, owner, item.area)
    if visible.level is None:
        return choices, True
    covering = [
        grant
        for grant in received_grants(db, group)
        if grant.group_id == item.group_id and _RANK[grant.level] >= _RANK[visible.level]
    ]
    if any(grant.category_id is None for grant in covering):
        return choices, True
    allowed = {grant.category_id for grant in covering}
    return [category for category in choices if category.id in allowed], False


def _visible_condition(group: Group):
    """Builds the condition for items a group sees: its own and those covered by a grant in effect.

    :param group: The group looking.
    :return: SQL condition over ``InventoryItem``.
    """
    owner = select(Group.id).where(
        Group.id == InventoryShare.group_id,
        Group.account_id == group.account_id,
        _module_on(),
    )
    shared = exists(
        select(InventoryShare.id).where(
            InventoryShare.recipient_group_id == group.id,
            InventoryShare.group_id == InventoryItem.group_id,
            or_(
                InventoryShare.category_id.is_(None),
                InventoryShare.category_id == InventoryItem.category_id,
            ),
            exists(owner),
        )
    )
    return or_(InventoryItem.group_id == group.id, shared)


def visible_ids(group: Group) -> Select[tuple[uuid.UUID]]:
    """Selects the ids of every item a group sees, retired ones too, for the full sync.

    :param group: The group looking.
    :return: The query.
    """
    return select(InventoryItem.id).where(_visible_condition(group))


def _owner_names(db: Session, grants: list[InventoryShare]) -> dict[uuid.UUID, str]:
    """Names the primary groups of a list of grants.

    :param db: Database session.
    :param grants: Grants in effect.
    :return: Group id to name.
    """
    ids = {grant.group_id for grant in grants}
    if not ids:
        return {}
    rows = db.execute(select(Group.id, Group.name).where(Group.id.in_(ids))).tuples()
    return {group_id: name for group_id, name in rows}


def _view(
    group: Group, item: InventoryItem, grants: list[InventoryShare], names: dict[uuid.UUID, str]
) -> VisibleItem:
    """Wraps an item for the group looking at it.

    :param group: The group looking.
    :param item: An item it may see.
    :param grants: Grants in effect for the group.
    :param names: Names of the primary groups by id.
    :return: The item with level and owner.
    """
    if item.group_id == group.id:
        return VisibleItem(item)
    return VisibleItem(item, _level_of(grants, item), names.get(item.group_id))


def visible_items(
    db: Session,
    group: Group,
    area: str | None = None,
    include_retired: bool = False,
    *,
    shared: bool | None = None,
) -> list[VisibleItem]:
    """Lists the items a group sees, its own and the shared ones, by inventory number.

    :param db: Database session.
    :param group: The group looking.
    :param area: Only the items of this area, or all.
    :param include_retired: Whether retired items are listed too.
    :param shared: ``True`` only shared items, ``False`` only own ones, ``None`` both.
    :return: The items with level and owner.
    """
    if shared is False:
        condition = InventoryItem.group_id == group.id
    elif shared is True:
        condition = _visible_condition(group) & (InventoryItem.group_id != group.id)
    else:
        condition = _visible_condition(group)
    query = select(InventoryItem).where(condition)
    if area is not None:
        query = query.where(InventoryItem.area == area)
    if not include_retired:
        query = query.where(InventoryItem.retired_on.is_(None))
    found = list(db.scalars(query.order_by(func.lower(InventoryItem.number))))
    grants = received_grants(db, group) if any(i.group_id != group.id for i in found) else []
    names = _owner_names(db, grants)
    return [_view(group, item, grants, names) for item in found]


def _filtered(query: Select, group: Group, filters: ItemFilters) -> Select:
    """Adds the filters of the list to a query over ``InventoryItem``.

    :param query: Query over the items the group sees.
    :param group: The group looking.
    :param filters: Filters from the query string.
    :return: The narrowed query.
    """
    if filters.origin == "own":
        query = query.where(InventoryItem.group_id == group.id)
    elif filters.origin == "shared":
        query = query.where(InventoryItem.group_id != group.id)
    if filters.status == "retired":
        query = query.where(InventoryItem.retired_on.is_not(None))
    elif filters.status != "all":
        query = query.where(InventoryItem.retired_on.is_(None))
    if filters.status in {"issued", "available"}:
        # Units out over every group; a stock is issued with one unit out and available while
        # one unit is still free (#483), a single item is one or the other
        out = (
            select(func.coalesce(func.sum(Loan.quantity), 0))
            .where(
                Loan.kind == ITEM_LOAN_KIND,
                Loan.object_id == InventoryItem.id,
                Loan.returned_on.is_(None),
            )
            .scalar_subquery()
        )
        query = query.where(out > 0 if filters.status == "issued" else out < InventoryItem.quantity)
    if filters.status == "repair":
        query = query.where(
            exists(
                select(InventoryMaintenance.id).where(
                    InventoryMaintenance.item_id == InventoryItem.id,
                    InventoryMaintenance.kind == MaintenanceKind.REPAIR,
                    InventoryMaintenance.status.in_(OPEN_STATUSES),
                )
            )
        )
    needle = filters.query.strip().lower()
    if needle:
        pattern = "%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(
            or_(
                *(
                    func.lower(column).like(pattern, escape="\\")
                    for column in (
                        InventoryItem.number,
                        InventoryItem.name,
                        InventoryItem.serial_number,
                        InventoryItem.manufacturer,
                        InventoryItem.model,
                    )
                )
            )
        )
    if filters.category_id is not None:
        query = query.where(InventoryItem.category_id == filters.category_id)
    if filters.condition is not None:
        query = query.where(InventoryItem.condition == filters.condition)
    if filters.location:
        query = query.where(func.lower(InventoryItem.location) == filters.location.lower())
    for key, wanted in (("size", filters.size), ("cut", filters.cut)):
        if wanted:
            value = func.lower(func.trim(InventoryItem.details[key].astext))
            query = query.where(value == wanted.strip().lower())
    if filters.name.strip():
        name = func.lower(func.regexp_replace(func.trim(InventoryItem.name), r"\s+", " ", "g"))
        query = query.where(name == " ".join(filters.name.lower().split()))
    return query


def search_items(
    db: Session,
    group: Group,
    area: str | None,
    filters: ItemFilters,
    where: ColumnElement[bool] | None = None,
) -> tuple[list[VisibleItem], int]:
    """Finds the items the group sees, filtered, sorted and one page of them.

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of the area, ``None`` for all areas (API, #202).
    :param filters: Search, filters, sort order and page from the query string.
    :param where: Further condition over ``InventoryItem``, e.g. the candidates of a set (#631).
    :return: The items of the page with level and owner, and the number of all matching items.
    """
    query = select(InventoryItem).where(_visible_condition(group))
    if where is not None:
        query = query.where(where)
    if area is not None:
        query = query.where(InventoryItem.area == area)
    query = _filtered(query, group, filters)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    number = func.lower(InventoryItem.number)
    if filters.sort == "name":
        order = [func.lower(InventoryItem.name), number]
    elif filters.sort == "category":
        query = query.outerjoin(
            InventoryCategory, InventoryCategory.id == InventoryItem.category_id
        )
        order = [InventoryCategory.name.is_(None), func.lower(InventoryCategory.name), number]
    elif filters.sort == "condition":
        rank = case(
            *((InventoryItem.condition == c, i) for i, c in enumerate(ItemCondition)),
            else_=len(ItemCondition),
        )
        order = [rank, number]
    elif filters.sort == "location":
        order = [InventoryItem.location.is_(None), func.lower(InventoryItem.location), number]
    elif filters.sort == "checked":
        # Longest ago first: what needs looking at next stands on top
        order = [InventoryItem.last_checked_on.is_not(None), InventoryItem.last_checked_on, number]
    else:
        order = [number]
    found = list(
        db.scalars(
            # Numbers are unique in one group only, shared items bring those of others
            query.order_by(*order, InventoryItem.id)
            .offset((filters.page - 1) * filters.per_page)
            .limit(filters.per_page)
        )
    )
    grants = received_grants(db, group) if any(i.group_id != group.id for i in found) else []
    names = _owner_names(db, grants)
    return [_view(group, item, grants, names) for item in found], total


def filter_options(db: Session, group: Group, area: str) -> tuple[list[CategoryOption], list[str]]:
    """Collects the categories and storage locations the filters of a list offer.

    A partner group may share a category named like one of the group's own ("Beschallung" in
    both), so a category of another group carries that group's name.

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of the area.
    :return: Categories of the group in the area and those of shared items it sees, sorted by
        name, and the storage locations of the items it sees (by name, each once).
    """
    visible = select(InventoryItem.category_id).where(
        _visible_condition(group), InventoryItem.area == area
    )
    found = db.execute(
        select(InventoryCategory.id, InventoryCategory.name, InventoryCategory.group_id, Group.name)
        .join(Group, Group.id == InventoryCategory.group_id)
        .where(
            InventoryCategory.area == area,
            or_(InventoryCategory.group_id == group.id, InventoryCategory.id.in_(visible)),
        )
        # Own categories before a partner's of the same name
        .order_by(func.lower(InventoryCategory.name), InventoryCategory.group_id != group.id)
    ).tuples()
    categories = [
        CategoryOption(category_id, name if owner == group.id else f"{name} ({owner_name})")
        for category_id, name, owner, owner_name in found
    ]
    locations = db.scalars(
        select(func.min(InventoryItem.location))
        .where(
            _visible_condition(group),
            InventoryItem.area == area,
            InventoryItem.location.is_not(None),
        )
        .group_by(func.lower(InventoryItem.location))
        .order_by(func.lower(InventoryItem.location))
    )
    return categories, list(locations)


def detail_values(db: Session, group: Group, area: str, key: str) -> list[str]:
    """Collects the values of an extra field of the items a group sees in an area, for a filter.

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of the area.
    :param key: Key of the extra field, e.g. ``size`` or ``cut`` (#493).
    :return: Each value once whatever the case, retired items included, unsorted.
    """
    value = func.trim(InventoryItem.details[key].astext)
    return list(
        db.scalars(
            select(func.min(value))
            .where(_visible_condition(group), InventoryItem.area == area, value != "")
            .group_by(func.lower(value))
        )
    )


def size_values(db: Session, group: Group, area: str) -> list[str]:
    """Collects the sizes of the items a group sees in an area, for the size filter (#211).

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of the area.
    :return: Each size once whatever the case, retired items included, unsorted; the caller
        sorts with ``sizes.natural_key``.
    """
    return detail_values(db, group, area, "size")


def cut_values(db: Session, group: Group, area: str) -> list[str]:
    """Collects the cuts of the items a group sees in an area, for the cut filter (#493).

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of the area.
    :return: Each cut once whatever the case, the default cuts in their order first (Herren,
        Damen, Unisex, Kinder), then the others alphabetically.
    """
    order = {value.lower(): index for index, value in enumerate(CUT_OPTIONS)}
    return sorted(
        detail_values(db, group, area, "cut"),
        key=lambda value: (order.get(value.lower(), len(order)), value.lower()),
    )


def items_by_number(db: Session, group: Group, number: str) -> list[VisibleItem]:
    """Finds the items the group sees by their inventory number, whatever the case (#202).

    Numbers are unique within a group, so there is at most one own item; items shared by other
    groups may carry the same number and come after it, by the name of their group.

    :param db: Database session.
    :param group: The group looking.
    :param number: Inventory number as printed on a label.
    :return: The own item first, then shared ones; empty when nothing matches.
    """
    found = list(
        db.scalars(
            select(InventoryItem).where(
                _visible_condition(group),
                func.lower(InventoryItem.number) == number.strip().lower(),
            )
        )
    )
    grants = received_grants(db, group) if any(i.group_id != group.id for i in found) else []
    names = _owner_names(db, grants)
    views = [_view(group, item, grants, names) for item in found]
    return sorted(views, key=lambda view: (view.shared, (view.owner_name or "").lower()))


def may_categorise(
    db: Session, group: Group, visible: VisibleItem, category_id: uuid.UUID | None
) -> bool:
    """Tells whether a group may put an item into a category without losing its grant on it.

    :param db: Database session.
    :param group: The group that edits.
    :param visible: The item as this group sees it.
    :param category_id: The chosen category, ``None`` for none.
    :return: ``True`` for an own item, and for a shared one the grant still covers afterwards.
    """
    if not visible.shared:
        return True
    choices, uncategorised = categories_for_item(db, group, visible)
    if category_id is None:
        return uncategorised
    return any(category.id == category_id for category in choices)


def item_for_group(db: Session, group: Group, item_id: uuid.UUID) -> VisibleItem:
    """Loads an item the group sees, its own or a shared one.

    :param db: Database session.
    :param group: The group looking.
    :param item_id: Id of the item.
    :return: The item with level and owner.
    :raises LookupError: when the item does not exist or is neither own nor shared with the group.
    """
    item = db.scalar(
        select(InventoryItem).where(InventoryItem.id == item_id, _visible_condition(group))
    )
    if item is None:
        raise LookupError(item_id)
    grants = [] if item.group_id == group.id else received_grants(db, group)
    return _view(group, item, grants, _owner_names(db, grants))


def items_by_id(
    db: Session, group: Group, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, VisibleItem]:
    """Loads several items the group sees at once, retired ones included, for lists of loans.

    :param db: Database session.
    :param group: The group looking.
    :param item_ids: Ids of the items.
    :return: The items with level and owner by id; ids the group does not see are missing.
    """
    if not item_ids:
        return {}
    found = list(
        db.scalars(
            select(InventoryItem).where(
                InventoryItem.id.in_(list(item_ids)), _visible_condition(group)
            )
        )
    )
    grants = received_grants(db, group) if any(i.group_id != group.id for i in found) else []
    names = _owner_names(db, grants)
    return {item.id: _view(group, item, grants, names) for item in found}


def grant_in_group(db: Session, group: Group, share_id: uuid.UUID) -> InventoryShare:
    """Loads a grant the group gave.

    :param db: Database session.
    :param group: The primary group.
    :param share_id: Id of the grant.
    :return: The grant.
    :raises LookupError: when it does not exist or another group gave it.
    """
    share = db.get(InventoryShare, share_id)
    if share is None or share.group_id != group.id:
        raise LookupError(share_id)
    return share


def _partner(db: Session, group: Group, partner_id: uuid.UUID) -> Group:
    """Loads another group of the same account.

    :param db: Database session.
    :param group: The primary group.
    :param partner_id: Id of the other group.
    :return: The other group.
    :raises InventoryError: for the group itself or a group of another account, with one message
        for both, so nothing tells whether a group of another account exists.
    """
    partner = db.get(Group, partner_id)
    if partner is None or partner.id == group.id or partner.account_id != group.account_id:
        raise InventoryError(
            _("Diese Gruppe gibt es in diesem Konto nicht."), field="recipient_group_id"
        )
    return partner


def _describe(share: InventoryShare, recipient: Group) -> dict[str, str | None]:
    """Collects what the history keeps about a grant: names and keys, not ids.

    The entry stays readable after the grant, the group or the category is gone. The level is
    stored as its key and the whole inventory as no category; ``present_share_event`` names
    them in the language of the reader (#586).

    :param share: The grant.
    :param recipient: Its receiving group.
    :return: Fields of the history event.
    """
    return {
        "recipient": recipient.name,
        "category": share.category.name if share.category is not None else None,
        "level": share.level.value,
    }


def _level_text(value: object) -> object:
    """Names a level stored as key or, before #586, as German label.

    :param value: Stored value.
    :return: The label in the language of the request, unknown values unchanged.
    """
    return stored_label(value, LEVEL_LABELS)


def present_share_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes the details of an event of a grant in the language of the request (#586).

    :param event: Stored event.
    :param data: Stored details: ``recipient``, ``category`` (none for the whole inventory) and
        ``level``, for ``updated`` the level as old and new value. Events from before #586 hold
        the German labels.
    :return: New details with scope and level named.
    """
    result = dict(data)
    if "category" in data and data["category"] in (None, source_text(WHOLE_STOCK)):
        result["category"] = shown(WHOLE_STOCK)
    level = data.get("level")
    if isinstance(level, list):
        result["level"] = [_level_text(value) for value in level]
    elif level is not None:
        result["level"] = _level_text(level)
    return result


def set_grant(
    db: Session,
    group: Group,
    recipient_id: uuid.UUID,
    level: ShareLevel,
    category_id: uuid.UUID | None = None,
) -> InventoryShare:
    """Grants another group access to the inventory or one category, or changes the level.

    :param db: Database session, the caller commits.
    :param group: The primary group.
    :param recipient_id: Id of the receiving group, of the same account.
    :param level: Level of the grant.
    :param category_id: Only this category of the primary group, or the whole inventory.
    :return: The new or changed grant.
    :raises InventoryError: for a group outside the account or the group itself.
    :raises LookupError: for a category of another group.
    """
    recipient = _partner(db, group, recipient_id)
    category = category_in_group(db, group, category_id) if category_id is not None else None
    # Locks the primary group, so two requests for the same scope cannot both insert a row and who
    # sees an item stays as it is for whoever holds that lock (``events.lock_items``). The other
    # group will sync in full, both in one go against groups that share with each other (#1259)
    lock_groups(db, {group.id, recipient.id})
    share = db.scalar(
        select(InventoryShare).where(
            InventoryShare.group_id == group.id,
            InventoryShare.recipient_group_id == recipient.id,
            InventoryShare.category_id.is_(None)
            if category is None
            else InventoryShare.category_id == category.id,
        )
    )
    if share is not None:
        if share.level != level:
            old = share.level
            share.level = level
            record_event(
                db,
                group_id=group.id,
                kind=SHARE_HISTORY_KIND,
                object_id=share.id,
                event="updated",
                data={
                    **_describe(share, recipient),
                    "level": [old.value, level.value],
                },
            )
        return share
    share = InventoryShare(
        id=uuid.uuid4(),
        group_id=group.id,
        recipient_group_id=recipient.id,
        category=category,
        level=level,
    )
    db.add(share)
    record_event(
        db,
        group_id=group.id,
        kind=SHARE_HISTORY_KIND,
        object_id=share.id,
        event="created",
        data=_describe(share, recipient),
    )
    return share


def revoke_grant(db: Session, share: InventoryShare, note: str | None = None) -> None:
    """Takes a grant back; the receiving group no longer sees the items it covered.

    :param db: Database session, the caller commits.
    :param share: The grant, loaded with ``grant_in_group``.
    :param note: Why it was taken back when not by hand, kept in the history.
    :raises InventoryConflict: while the receiving group has issued items the grant covers: it
        would no longer see what it has to take back (#209).
    """
    issued = (
        select(func.count())
        .select_from(Loan)
        .join(InventoryItem, InventoryItem.id == Loan.object_id)
        .where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.returned_on.is_(None),
            Loan.group_id == share.recipient_group_id,
            InventoryItem.group_id == share.group_id,
        )
    )
    if share.category_id is not None:
        issued = issued.where(InventoryItem.category_id == share.category_id)
    count = db.scalar(issued) or 0
    if count:
        raise coded(
            InventoryConflict(
                ngettext(
                    "Die Gruppe hat aus dieser Freigabe noch einen Gegenstand ausgegeben. "
                    "Sie muss ihn zuerst zurücknehmen.",
                    "Die Gruppe hat aus dieser Freigabe noch {count} Gegenstände ausgegeben. "
                    "Sie muss sie zuerst zurücknehmen.",
                    count,
                ).format(count=count)
            ),
            "already_lent",
        )
    recipient = db.get(Group, share.recipient_group_id)
    record_event(
        db,
        group_id=share.group_id,
        kind=SHARE_HISTORY_KIND,
        object_id=share.id,
        event="deleted",
        data=_describe(share, recipient) if recipient is not None else {},
        note=note,
    )
    db.delete(share)


def check_partner_loans(
    db: Session, item_ids: Collection[uuid.UUID], owner_id: uuid.UUID, category_id: uuid.UUID | None
) -> None:
    """Refuses a change that would hide an item from a partner group that has issued it (#1074).

    ``revoke_grant`` refuses the same: the group would no longer see what it has to take back.

    :param db: Database session.
    :param item_ids: The items that change.
    :param owner_id: Their primary group after the change.
    :param category_id: Their category after the change.
    :raises InventoryConflict: when a group has issued one of them and no grant covers it then.
    """
    covered = exists(
        select(InventoryShare.id).where(
            InventoryShare.group_id == owner_id,
            InventoryShare.recipient_group_id == Loan.group_id,
            exists(select(Group.id).where(Group.id == owner_id, _module_on())),
            or_(
                InventoryShare.category_id.is_(None),
                InventoryShare.category_id == category_id,
            ),
        )
    )
    number = db.scalar(
        select(InventoryItem.number)
        .join(Loan, Loan.object_id == InventoryItem.id)
        .where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id.in_(item_ids),
            Loan.returned_on.is_(None),
            Loan.group_id.not_in([InventoryItem.group_id, owner_id]),
            ~covered,
        )
        .order_by(InventoryItem.number)
        .limit(1)
    )
    if number is not None:
        # Without the name of the group: whoever edits may belong to another partner group
        raise coded(
            InventoryConflict(
                _(
                    "Eine Partnergruppe hat {number} noch ausgegeben und könnte den Gegenstand "
                    "danach nicht mehr sehen. Sie muss ihn zuerst zurücknehmen."
                ).format(number=number),
                field="category_id",
            ),
            "already_lent",
        )


def _issued_by_grant(db: Session, condition: ColumnElement[bool]) -> int:
    """Counts the items a partner group has issued and sees only through a grant.

    :param db: Database session.
    :param condition: Condition on ``Loan`` and ``InventoryItem``, which items count.
    :return: Their number.
    """
    covered = exists(
        select(InventoryShare.id).where(
            InventoryShare.group_id == InventoryItem.group_id,
            InventoryShare.recipient_group_id == Loan.group_id,
            or_(
                InventoryShare.category_id.is_(None),
                InventoryShare.category_id == InventoryItem.category_id,
            ),
        )
    )
    query = (
        select(func.count(Loan.object_id.distinct()))
        .join(InventoryItem, InventoryItem.id == Loan.object_id)
        .where(Loan.kind == ITEM_LOAN_KIND, Loan.returned_on.is_(None), condition, covered)
    )
    return db.scalar(query) or 0


def check_group_leaves(db: Session, group: Group) -> None:
    """Refuses to move a group to another account while a grant of it is in use (#1189).

    The grants between the group and those of its old account go with the move
    (``drop_grants_across_accounts``). Whoever has issued an item through one, the group or a
    partner, could not take it back afterwards.

    :param db: Database session, the group is locked.
    :param group: The group, still in the old account.
    :raises ModuleNeededError: while such an item is out; it says how many, not where, and when the
        inventory has to be switched on again to take it back.
    """
    shared = or_(InventoryItem.group_id == group.id, Loan.group_id == group.id)
    count = _issued_by_grant(db, shared)
    if count:
        off = exists(
            select(Group.id).where(
                Group.id.in_([InventoryItem.group_id, Loan.group_id]), ~_module_on()
            )
        )
        hint = (
            " "
            + _(
                "In einer der beteiligten Gruppen ist das Inventar ausgeschaltet. Für die "
                "Rücknahme muss es dort wieder eingeschaltet werden."
            )
            if _issued_by_grant(db, and_(shared, off))
            else ""
        )
        raise coded(
            ModuleNeededError(
                ngettext(
                    "Die Gruppe kann noch nicht umziehen: Über eine Freigabe zwischen ihr und "
                    "einer Partnergruppe ist noch ein Gegenstand ausgegeben. Er muss zuerst "
                    "zurückgenommen werden.",
                    "Die Gruppe kann noch nicht umziehen: Über Freigaben zwischen ihr und "
                    "Partnergruppen sind noch {count} Gegenstände ausgegeben. Sie müssen zuerst "
                    "zurückgenommen werden.",
                    count,
                ).format(count=count)
                + hint
            ),
            "already_lent",
        )


def check_module_off(db: Session, group: Group) -> None:
    """Refuses to switch the inventory of a group off while a partner group needs it (#1110).

    The grants of a group without the module have no effect, so a partner group could not take back
    what it has issued. ``revoke_grant`` and ``check_partner_loans`` refuse the same.

    :param db: Database session, the group is locked.
    :param group: The primary group.
    :raises ModuleNeededError: while a partner group has issued items a grant covers; it says how
        many, not to whom.
    """
    count = _issued_by_grant(db, InventoryItem.group_id == group.id)
    if count:
        raise coded(
            ModuleNeededError(
                ngettext(
                    "Das Inventar lässt sich noch nicht ausschalten: Eine Partnergruppe hat einen "
                    "freigegebenen Gegenstand ausgegeben. Sie muss ihn zuerst zurücknehmen.",
                    "Das Inventar lässt sich noch nicht ausschalten: Partnergruppen haben {count} "
                    "freigegebene Gegenstände ausgegeben. Sie müssen sie zuerst zurücknehmen.",
                    count,
                ).format(count=count)
            ),
            "already_lent",
        )


def issued_by_partners(db: Session, group: Group) -> set[uuid.UUID]:
    """Lists the items of a group that a partner group has issued now.

    :param db: Database session.
    :param group: The primary group.
    :return: Ids of the items.
    """
    return set(
        db.scalars(
            select(Loan.object_id)
            .join(InventoryItem, InventoryItem.id == Loan.object_id)
            .where(
                Loan.kind == ITEM_LOAN_KIND,
                Loan.returned_on.is_(None),
                InventoryItem.group_id == group.id,
                Loan.group_id != group.id,
            )
        )
    )


def move_item(
    db: Session,
    source: Group,
    item: InventoryItem,
    target: Group,
    category_id: uuid.UUID | None = None,
    store: FileStore | None = None,
) -> InventoryItem:
    """Moves an item to another group of the same account, which becomes its primary group.

    Only the primary group moves its items: a group that sees the item through a grant, even at
    level write, cannot take it. The caller checks that the person may write in both groups. The
    old group gets no deletion record for its offline copy yet, that comes with #208.
    Grants of the old group no longer cover the item, those of the new one do. The category of
    the old group does not travel: the item takes the given category of the new group, or none.
    A main item takes its parts along (#211), they lose their category; a part moved alone
    leaves its set. Attachments (#203) are copied below the new group, the old files go after the
    commit. An item or part the group issued to a member stays until it is taken back (#341),
    its loan would otherwise name a member of the old group.

    :param db: Database session, the caller commits.
    :param source: The acting group, which must be the primary group of the item.
    :param item: The item.
    :param target: The new primary group.
    :param category_id: Category of the new group in the area of the item, or none.
    :param store: File store with the attachments; may be left out when there are none.
    :return: The moved item.
    :raises InventoryError: for a group outside the account, the same group, a number the new
        group already uses (for the item or one of its parts) or a category of another area.
    :raises InventoryConflict: when the item or one of its parts is issued to a member (#341) or
        reserved from today on (#1077), or
        a partner group has issued it and would no longer see it (#1074).
    :raises LookupError: for an item of another group or a category that is not one of the new
        group.
    :raises ValueError: when the moving items have attachments and no store is given.
    """
    if item.group_id != source.id:
        raise LookupError(item.id)
    if target.id == source.id or target.account_id != source.account_id:
        raise InventoryError(_("Diese Gruppe gibt es in diesem Konto nicht."))
    category: InventoryCategory | None = None
    if category_id is not None:
        category = category_in_group(db, target, category_id)
        if category.area != item.area:
            raise InventoryError(_("Die Kategorie gehört zu einem anderen Bereich."))
    # The same lock as when numbering, so no item takes the number in the new group meanwhile;
    # the old group too, so no part joins the set while it moves (sets.py locks it), both in a
    # fixed order against deadlocks
    lock_items(db, [item.id], [source.id, target.id])
    parts = list(db.scalars(select(InventoryItem).where(InventoryItem.parent_id == item.id)))
    # Lower-case number of each moving item to its own spelling, for the message
    numbers = {moving.number.lower(): moving.number for moving in (item, *parts)}
    taken = db.scalar(
        select(InventoryItem.number)
        .where(
            InventoryItem.group_id == target.id,
            func.lower(InventoryItem.number).in_(list(numbers)),
        )
        .limit(1)
    )
    if taken is not None:
        raise coded(
            InventoryError(
                _("Die Inventarnummer {number} gibt es in der Gruppe {group} schon.").format(
                    number=numbers[taken.lower()], group=target.name
                )
            ),
            "already_exists",
        )
    moving_ids = [moving.id for moving in (item, *parts)]
    # A loan to a member points at the membership in this group, which the new group does not
    # have; the item comes back first (#341). Loans to a name in free text move along.
    issued = db.scalar(
        select(InventoryItem.number)
        .join(Loan, Loan.object_id == InventoryItem.id)
        .where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id.in_(moving_ids),
            Loan.group_id == source.id,
            Loan.returned_on.is_(None),
            Loan.recipient_kind == RecipientKind.MEMBER,
        )
        .limit(1)
    )
    if issued is not None:
        raise coded(
            InventoryConflict(
                _(
                    "{number} ist an ein Mitglied ausgegeben. Nimm den Gegenstand zuerst zurück, "
                    "dann lässt er sich umbuchen."
                ).format(number=issued)
            ),
            "already_lent",
        )
    # Only the group that reserved an item may cancel it, so the new owner could never issue it
    held = [
        found
        for found in find_reservations(db, ITEM_LOAN_KIND, moving_ids, today(), None)
        if found.reservation.group_id != target.id
    ]
    if held:
        reserved = {moving.id: moving.number for moving in (item, *parts)}
        raise coded(
            InventoryConflict(
                _(
                    "Vorgemerkt: {names}. Erst wenn die Vormerkung aufgehoben ist, lässt sich "
                    "der Gegenstand umbuchen."
                ).format(
                    names="; ".join(
                        f"{reserved[found.reservation.object_id]} {describe(found, source.id)}"
                        for found in held
                    )
                )
            ),
            "reserved",
        )
    check_partner_loans(db, [item.id], target.id, category_id)
    if parts:
        check_partner_loans(db, [part.id for part in parts], target.id, None)
    if store is not None:
        move_files(db, store, moving_ids, target.id)
    elif has_attachments(db, moving_ids):
        raise ValueError("move_item needs the file store for the attachments")
    # A set lives in one primary group: a part moved alone leaves it
    item.parent_id = None
    item.group_id = target.id
    item.category = category
    for part in parts:
        part.group_id = target.id
        part.category = None
    return item


@event.listens_for(Session, "before_flush")
def drop_grants_across_accounts(session: Session, flush_context, instances) -> None:  # noqa: ANN001
    """Removes the grants of a group that moved to another account, with an entry in the history.

    Reading already ignores grants across accounts, but kept rows would show up in the list of
    the primary group and come back to life if the group returned. The core moves groups
    (``groups.accounts.move_group``) and knows nothing of the inventory, so the module listens.

    :param session: Session about to flush.
    :param flush_context: Flush context (unused).
    :param instances: Objects passed to ``flush`` (unused).
    """
    moved = [
        obj
        for obj in session.dirty
        if isinstance(obj, Group) and inspect(obj).attrs.account_id.history.has_changes()
    ]
    if not moved:
        return
    with session.no_autoflush:
        for group in moved:
            shares = session.scalars(
                select(InventoryShare).where(
                    or_(
                        InventoryShare.group_id == group.id,
                        InventoryShare.recipient_group_id == group.id,
                    )
                )
            ).all()
            for share in shares:
                owner = session.get(Group, share.group_id)
                recipient = session.get(Group, share.recipient_group_id)
                if owner is None or recipient is None or owner.account_id == recipient.account_id:
                    continue
                record_event(
                    session,
                    group_id=share.group_id,
                    kind=SHARE_HISTORY_KIND,
                    object_id=share.id,
                    event="deleted",
                    data=_describe(share, recipient),
                    note="Die Gruppen gehören nicht mehr zum selben Konto.",
                )
                session.delete(share)
