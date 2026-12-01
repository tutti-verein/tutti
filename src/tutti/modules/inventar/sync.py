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
grant changed, see ``events.force_full_sync``) or from before the last change of rights in the
group (``groups.rights_version``): what a member may see of an item (purchase data, recipient,
``permissions``) depends on them. A cursor carries no group, one of another group is only numbers.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.orm import Session

from tutti.models import Group, InventoryCategory, InventorySyncEntry
from tutti.models.base import utc_now
from tutti.modules.inventar.events import CATEGORY, ITEM
from tutti.modules.inventar.sharing import visible_item_ids

# Deleted rows are kept this long; a cursor older than that needs a full sync (as for the scores)
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
FULL = "full"
DELTA = "delta"


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or does not fit the group: sync in full."""


@dataclass(frozen=True)
class Cursor:
    """Where a sync of the inventory stands.

    :param mode: ``full`` while a full sync pages through all objects, then ``delta``.
    :param start: Change number the full sync started at (``full`` only).
    :param seq: Change number of the last entry delivered (``delta`` only).
    :param rights: ``groups.rights_version`` when the sync started.
    :param kind: Kind of the last entry (``category`` or ``item``), empty before the first.
    :param last_id: Id of the last entry, breaks ties at the same number and kind.
    """

    mode: str
    start: int
    seq: int
    rights: int
    kind: str = ""
    last_id: str = ""

    def encode(self) -> str:
        """Turns the cursor into the opaque text the app keeps.

        :return: URL-safe base64 without padding.
        """
        raw = json.dumps([self.mode, self.start, self.seq, self.rights, self.kind, self.last_id])
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str) -> "Cursor":
        """Reads a cursor the app sent back.

        :param text: The opaque text.
        :return: The cursor.
        :raises CursorExpiredError: When the text is no inventory cursor of this server.
        """
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            mode, start, seq, rights, kind, last_id = json.loads(raw)
            numbers = (start, seq, rights)
            if mode not in (FULL, DELTA) or not all(isinstance(n, int) for n in numbers):
                raise ValueError(mode)
            if kind not in ("", CATEGORY, ITEM):
                raise ValueError(kind)
            if kind:
                uuid.UUID(str(last_id))
            return cls(mode, start, seq, rights, str(kind), str(last_id))
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
            raise CursorExpiredError("unreadable cursor") from error


@dataclass(frozen=True)
class ChangePage:
    """One page of changes of the inventory.

    :param item_ids: Changed or new items the group sees, in order.
    :param category_ids: Changed or new categories of the group, in order.
    :param deleted: Pairs of kind and id of items and categories gone for the group.
    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    """

    item_ids: list[uuid.UUID]
    category_ids: list[uuid.UUID]
    deleted: list[tuple[str, uuid.UUID]]
    cursor: Cursor
    has_more: bool
    full: bool


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deleted rows of a group and raises its floor past them.

    The floor is shared with the sync of the scores, it only ever grows.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    cutoff = utc_now() - CHANGES_RETENTION
    removed = (
        db.execute(
            delete(InventorySyncEntry)
            .where(
                InventorySyncEntry.group_id == group.id,
                InventorySyncEntry.deleted.is_(True),
                InventorySyncEntry.changed_at < cutoff,
            )
            .returning(InventorySyncEntry.change_seq)
        )
        .scalars()
        .all()
    )
    newest = max(removed, default=None)
    if newest is not None:
        db.execute(
            update(Group)
            .where(Group.id == group.id)
            .values(change_floor=func.greatest(Group.change_floor, newest))
        )


def _full_page(
    db: Session, group: Group, cursor: Cursor, limit: int
) -> list[tuple[str, uuid.UUID]]:
    """Reads the next entries of a full sync: categories first, then items, each by id.

    :param db: Database session.
    :param group: The group syncing.
    :param cursor: Where the full sync stands.
    :param limit: Entries to read, one more tells whether another page follows.
    :return: Pairs of kind and id.
    """
    entries: list[tuple[str, uuid.UUID]] = []
    after = uuid.UUID(cursor.last_id) if cursor.kind else None
    if cursor.kind in ("", CATEGORY):
        query = select(InventoryCategory.id).where(InventoryCategory.group_id == group.id)
        if after is not None:
            query = query.where(InventoryCategory.id > after)
        ids = db.scalars(query.order_by(InventoryCategory.id).limit(limit)).all()
        entries += [(CATEGORY, category_id) for category_id in ids]
        after = None
    if len(entries) < limit:
        ids = visible_item_ids(db, group, after=after, limit=limit - len(entries))
        entries += [(ITEM, item_id) for item_id in ids]
    return entries


def _delta_page(db: Session, group: Group, cursor: Cursor, limit: int) -> list[InventorySyncEntry]:
    """Reads the next rows of the feed of a group after the cursor.

    :param db: Database session.
    :param group: The group syncing.
    :param cursor: Where the delta stands.
    :param limit: Rows to read.
    :return: The rows in change order.
    """
    query = select(InventorySyncEntry).where(InventorySyncEntry.group_id == group.id)
    key = tuple_(
        InventorySyncEntry.change_seq, InventorySyncEntry.kind, InventorySyncEntry.object_id
    )
    if cursor.kind:
        query = query.where(key > tuple_(cursor.seq, cursor.kind, uuid.UUID(cursor.last_id)))
    else:
        query = query.where(InventorySyncEntry.change_seq > cursor.seq)
    order = (InventorySyncEntry.change_seq, InventorySyncEntry.kind, InventorySyncEntry.object_id)
    return list(db.scalars(query.order_by(*order).limit(limit)))


def changes_since(db: Session, group: Group, cursor_text: str | None, limit: int) -> ChangePage:
    """Lists what changed in the inventory a group sees after a cursor, at most ``limit`` entries.

    Live rows of a delta are listed as changed; the caller loads them with ``items_by_id`` and
    reports an item it cannot load as deleted (``ChangePage.item_ids`` may name such items).

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param cursor_text: Cursor of the previous call, ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    current, floor, rights = db.execute(
        select(Group.change_seq, Group.change_floor, Group.rights_version).where(
            Group.id == group.id
        )
    ).one()
    if cursor_text is None:
        cursor = Cursor(FULL, current, 0, rights)
    else:
        cursor = Cursor.decode(cursor_text)
        if cursor.seq > current or cursor.start > current:
            raise CursorExpiredError("cursor from the future")
        if cursor.rights != rights:
            raise CursorExpiredError("rights changed")
        # A full sync that started before the floor missed what the floor stands for
        if (cursor.start if cursor.mode == FULL else cursor.seq) < floor:
            raise CursorExpiredError("changes expired")

    item_ids: list[uuid.UUID] = []
    category_ids: list[uuid.UUID] = []
    deleted: list[tuple[str, uuid.UUID]] = []
    if cursor.mode == FULL:
        entries = _full_page(db, group, cursor, limit + 1)
        has_more = len(entries) > limit
        entries = entries[:limit]
        for kind, object_id in entries:
            (category_ids if kind == CATEGORY else item_ids).append(object_id)
        if entries:
            kind, last = entries[-1]
            next_cursor = Cursor(FULL, cursor.start, 0, rights, kind, str(last))
        else:
            next_cursor = cursor
        if not has_more:
            # The listing is complete: continue with everything since it started
            next_cursor = Cursor(DELTA, 0, cursor.start, rights)
    else:
        rows = _delta_page(db, group, cursor, limit + 1)
        has_more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            if row.deleted:
                deleted.append((row.kind, row.object_id))
            else:
                (category_ids if row.kind == CATEGORY else item_ids).append(row.object_id)
        if rows:
            last_row = rows[-1]
            next_cursor = Cursor(
                DELTA, 0, last_row.change_seq, rights, last_row.kind, str(last_row.object_id)
            )
        else:
            next_cursor = cursor
    return ChangePage(
        item_ids=item_ids,
        category_ids=category_ids,
        deleted=deleted,
        cursor=next_cursor,
        has_more=has_more,
        full=cursor.mode == FULL,
    )
