# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the inventory a group sees since a cursor, for the offline sync of the app (#208).

Without a cursor the app gets a full sync: the categories of the group and every item it sees
(own and shared, retired ones too), ordered by kind and id, page by page. The cursor remembers
the change number the full sync started at; after the last page the app continues from there
with deltas, so whatever changed meanwhile still reaches it.

A delta reads the rows of ``inventory_sync_entries`` of the group (see ``events``) after the
cursor, ordered by ``(change_seq, kind, object_id)``. A row that is not ``deleted`` is checked
again when it is read: an item the group no longer sees is reported as deleted, so a row too many
in the feed never shows anything outside the group.

A cursor is refused with ``CursorExpiredError`` (the app then syncs in full) when it is damaged,
ahead of the group's counter, older than ``groups.change_floor`` (expired deletion rows, or a
grant changed, see ``events.force_full_sync``), of another member or group, or from before the last
change of the caller's rights or of the members of the group (``sync_view``): what a member
may see of an item (purchase data, recipient, ``permissions``) depends on them.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.change_sync import (
    FULL,
    GROUP_NUMBERS,
    ChangePage,
    by_id,
    by_number,
    expired_before,
    numbered,
    opened,
    page_of,
    purge_records,
)
from tutti.models import Group, InventoryCategory, InventorySyncEntry
from tutti.modules.inventar.events import CATEGORY, ITEM
from tutti.modules.inventar.sharing import visible_ids


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deleted rows of a group and raises its floor past them.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    purge_records(
        db,
        GROUP_NUMBERS,
        group.id,
        InventorySyncEntry,
        InventorySyncEntry.group_id == group.id,
        InventorySyncEntry.deleted.is_(True),
        InventorySyncEntry.changed_at < expired_before(),
    )


def changes_since(
    db: Session, group: Group, view: str, cursor_text: str | None, limit: int
) -> ChangePage:
    """Lists what changed in the inventory a group sees after a cursor, at most ``limit`` entries.

    Live rows of a delta are listed as changed; the caller loads them with ``items_by_id`` and
    reports an item it cannot load as deleted (``ChangePage.changed`` may name such items).

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param view: Who asks with which rights, see ``sync_view.view_of``.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    cursor, _current = opened(db, GROUP_NUMBERS, group.id, view, cursor_text, (CATEGORY, ITEM))
    if cursor.mode == FULL:
        queries = {
            CATEGORY: select(InventoryCategory.id).where(InventoryCategory.group_id == group.id),
            ITEM: visible_ids(group),
        }
        return page_of(cursor, by_id(db, cursor, limit, queries), limit)
    row = InventorySyncEntry
    feed = numbered(cursor, row.change_seq, row.kind, row.object_id, row.deleted).where(
        row.group_id == group.id
    )
    return page_of(cursor, by_number(db, cursor, limit, feed), limit)
