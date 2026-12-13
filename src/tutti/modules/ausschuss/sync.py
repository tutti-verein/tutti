# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the committee of a group since a cursor, for the offline sync of the app (#601).

The app keeps meetings, topics, agenda items, decisions, tasks, the list of documents, the
appointments and the readable versions of the regulations (in force or superseded, #800) of a
group offline (``events.SYNC_KINDS``), and the closed minutes of a meeting as a whole
(``sync_api``). It is built like the sync of the planning (``organisation/sync.py``, #451):

Without a cursor the app gets a full sync: every object of these kinds, ordered by kind (in the
order of ``SYNC_KINDS``, parents before their contents) and id, page by page. The cursor remembers
the change number the full sync started at; after the last page the app continues from there with
deltas, so whatever changed meanwhile still reaches it. A delta lists the rows and deletion
records (``CommitteeSyncDeletion``) of the group with a change number after the cursor. Every
change takes a number of its own in the group (``tutti.change_seq``), so the number alone orders a
delta.

Confidential objects never travel, not even to a reader with ``ausschuss.vertraulich`` (decision
of the issue: they stay online). The listing leaves out confidential items and topics and what
hangs at a confidential item (``visibility.public_only``). An item that becomes confidential, with
its decisions, tasks and documents, leaves a deletion record for everybody (``events``): the app
drops what it holds. It comes back as a change when the flag is taken away. A deletion record
and a change of the same object on one page cannot both be right: the change is the newer state
(it can only be there when the object is public now), so the deletion is left out of that page.

A caller who may not read the regulations (``ausschuss.satzung``, ``ausschuss.lesen`` or
``ausschuss.vorlagen``) gets neither their versions nor their deletion records: ``changes_since``
leaves the kind out (``kinds``). A version that leaves the statuses in force and superseded leaves
a deletion record like an item that becomes confidential.

A cursor is refused with ``CursorExpiredError`` (the app then syncs in full) when it is damaged,
ahead of the group's counter, older than ``groups.change_floor`` (expired deletion records of any
module) or from before the last change of rights in the group (``groups.rights_version``, raised
by database triggers whenever a role, its permissions or a membership changes). A cursor carries no
group: one of another group is only numbers.
"""

import base64
import binascii
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import delete, func, literal, select, union_all, update
from sqlalchemy.orm import Session

from tutti.models import CommitteeSyncDeletion, Group
from tutti.models.base import utc_now
from tutti.modules.ausschuss.events import BYLAW_VERSION, SYNC_KINDS
from tutti.modules.ausschuss.visibility import public_only

# Deletion records are kept this long; a cursor older than that needs a full sync (as for the
# planning, the scores and the inventory)
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
FULL = "full"
DELTA = "delta"
# Kinds in the order of a full sync: parents before their contents
KIND_ORDER = list(SYNC_KINDS)


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or does not fit the group: sync in full."""


@dataclass(frozen=True)
class Cursor:
    """Where a sync of the committee stands.

    :param mode: ``full`` while a full sync pages through all objects, then ``delta``.
    :param start: Change number the full sync started at (``full`` only).
    :param seq: Change number of the last entry delivered (``delta`` only).
    :param rights: ``groups.rights_version`` when the sync started.
    :param kind: Kind of the last entry of a full sync, empty before the first.
    :param last_id: Id of the last entry of a full sync.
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
        :raises CursorExpiredError: When the text is no committee cursor of this server.
        """
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            mode, start, seq, rights, kind, last_id = json.loads(raw)
            numbers = (start, seq, rights)
            if mode not in (FULL, DELTA) or not all(isinstance(n, int) for n in numbers):
                raise ValueError(mode)
            if kind not in ("", *KIND_ORDER):
                raise ValueError(kind)
            if kind:
                uuid.UUID(str(last_id))
            return cls(mode, start, seq, rights, str(kind), str(last_id))
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
            raise CursorExpiredError("unreadable cursor") from error


@dataclass
class ChangePage:
    """One page of changes of the committee.

    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    :param changed: Ids of new or changed objects by kind, in order.
    :param deleted: Pairs of kind and id of deleted objects.
    """

    cursor: Cursor
    has_more: bool
    full: bool
    changed: dict[str, list[uuid.UUID]] = field(default_factory=dict)
    deleted: list[tuple[str, uuid.UUID]] = field(default_factory=list)


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    The floor is shared with the sync of the planning, the scores and the inventory, it only ever
    grows.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    cutoff = utc_now() - CHANGES_RETENTION
    removed = (
        db.execute(
            delete(CommitteeSyncDeletion)
            .where(
                CommitteeSyncDeletion.group_id == group.id,
                CommitteeSyncDeletion.deleted_at < cutoff,
            )
            .returning(CommitteeSyncDeletion.change_seq)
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
    db: Session, group: Group, cursor: Cursor, limit: int, kinds: Sequence[str]
) -> list[tuple[str, uuid.UUID]]:
    """Reads the next entries of a full sync: kind after kind, each by id.

    :param db: Database session.
    :param group: The group syncing.
    :param cursor: Where the full sync stands.
    :param limit: Entries to read, one more tells whether another page follows.
    :param kinds: Kinds the caller may see.
    :return: Pairs of kind and id, without confidential objects.
    """
    entries: list[tuple[str, uuid.UUID]] = []
    first = KIND_ORDER.index(cursor.kind) if cursor.kind else 0
    after = uuid.UUID(cursor.last_id) if cursor.kind else None
    for kind in KIND_ORDER[first:]:
        if len(entries) >= limit:
            break
        if kind not in kinds:
            continue
        table = SYNC_KINDS[kind]
        query = public_only(select(table.id).where(table.group_id == group.id), table)
        if after is not None:
            query = query.where(table.id > after)
        ids = db.scalars(query.order_by(table.id).limit(limit - len(entries))).all()
        entries += [(kind, object_id) for object_id in ids]
        after = None
    return entries


def _delta_page(
    db: Session, group: Group, seq: int, limit: int, kinds: Sequence[str]
) -> list[tuple[int, str, uuid.UUID, bool]]:
    """Reads the next changes and deletion records of a group after a change number.

    :param db: Database session.
    :param group: The group syncing.
    :param seq: Change number of the last entry delivered.
    :param limit: Entries to read.
    :param kinds: Kinds the caller may see; the others are left out, deletion records included.
    :return: Change number, kind, id and whether it is a deletion, in change order; confidential
        objects are not among the changes.
    """
    parts = [
        public_only(
            select(
                table.change_seq.label("seq"),
                literal(kind).label("kind"),
                table.id.label("object_id"),
                literal(False).label("deleted"),
            ).where(table.group_id == group.id, table.change_seq > seq),
            table,
        )
        for kind, table in SYNC_KINDS.items()
        if kind in kinds
    ]
    parts.append(
        select(
            CommitteeSyncDeletion.change_seq.label("seq"),
            CommitteeSyncDeletion.kind.label("kind"),
            CommitteeSyncDeletion.object_id.label("object_id"),
            literal(True).label("deleted"),
        ).where(
            CommitteeSyncDeletion.group_id == group.id,
            CommitteeSyncDeletion.change_seq > seq,
            CommitteeSyncDeletion.kind.in_(list(kinds)),
        )
    )
    listing = union_all(*parts).subquery()
    rows = db.execute(
        select(listing.c.seq, listing.c.kind, listing.c.object_id, listing.c.deleted)
        .order_by(listing.c.seq, listing.c.kind, listing.c.object_id)
        .limit(limit)
    ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def changes_since(
    db: Session,
    group: Group,
    cursor_text: str | None,
    limit: int,
    *,
    with_bylaws: bool = True,
) -> ChangePage:
    """Lists what changed in the committee of a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param cursor_text: Cursor of the previous call, ``None`` for a full sync.
    :param limit: Entries per page.
    :param with_bylaws: Whether the caller may read the regulations; without it their versions and
        deletion records are left out. The route passes ``can_read_bylaws``, which
        ``ausschuss.lesen`` (required by the sync) includes, so today it only guards; it would
        matter if the sync ever opened to callers without that right.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    kinds = [kind for kind in KIND_ORDER if with_bylaws or kind != BYLAW_VERSION]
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

    page = ChangePage(cursor=cursor, has_more=False, full=cursor.mode == FULL)
    if cursor.mode == FULL:
        entries = _full_page(db, group, cursor, limit + 1, kinds)
        page.has_more = len(entries) > limit
        entries = entries[:limit]
        for kind, object_id in entries:
            page.changed.setdefault(kind, []).append(object_id)
        if entries:
            kind, last = entries[-1]
            page.cursor = Cursor(FULL, cursor.start, 0, rights, kind, str(last))
        if not page.has_more:
            # The listing is complete: continue with everything since it started
            page.cursor = Cursor(DELTA, 0, cursor.start, rights)
    else:
        rows = _delta_page(db, group, cursor.seq, limit + 1, kinds)
        page.has_more = len(rows) > limit
        rows = rows[:limit]
        for _seq, kind, object_id, deleted in rows:
            if not deleted:
                page.changed.setdefault(kind, []).append(object_id)
        present = {(kind, object_id) for kind, ids in page.changed.items() for object_id in ids}
        for _seq, kind, object_id, deleted in rows:
            # An object listed as changed on this page is there now: the record is older news
            if deleted and (kind, object_id) not in present:
                page.deleted.append((kind, object_id))
        if rows:
            page.cursor = Cursor(DELTA, 0, rows[-1][0], rights)
    return page
