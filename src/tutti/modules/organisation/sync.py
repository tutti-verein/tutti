# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the planning of a group since a cursor, for the offline sync of the app (#451).

The app keeps the plans of a group offline for the day of the event, often without a good
network: projects, work packages, tasks, milestones, checklists with their items, notes, the
list of documents and the shift plan (``events.SYNC_KINDS``). The shift plan comes with names only,
as every reader of the plan sees it, never with fields of the card index (decision of 06.12.2026).
The card index, contacts and the list to bring stay online; they hold personal data of people
without an account. Feedback entries (#620) travel so the app keeps what it captured offline, but
each account gets only the entries it wrote (``OWN_KINDS``): the evaluation of all entries stays
online. The same holds for the photos of an entry, which are documents naming it
(``documents.visible_to``): the list of documents keeps them from everybody but the people who may
see the entry. A deletion record of an entry or photo reaches everybody, for an id the app never
had it is moot.

Known gap: ``visible_to`` applies to a photo in a delta only when its own ``change_seq`` moves.
A change of the lead of a project does not move it (it changes the project, not its photos) and
does not expire cursors. After the change the new lead lacks the photos of other people's
entries and the former lead keeps those already synced until a full sync. The lead gets
the photos of foreign entries (they are documents of the project they may see), the entries
themselves never, they stay online. The change is not rebuilt here, the app syncs in full after
it (``docs/api/ablaeufe.md``).

Without a cursor the app gets a full sync: every object of these kinds, ordered by kind (in the
order of ``SYNC_KINDS``) and id, page by page. The cursor remembers the change number the full sync
started at; after the last page the app continues from there with deltas, so whatever changed
meanwhile still reaches it. A delta lists the rows and deletion records (``PlanningSyncDeletion``)
of the group with a change number after the cursor. Every change takes a number of its own in
the group (``tutti.change_seq``), so the number alone orders a delta.

A cursor is refused with ``CursorExpiredError`` (the app then syncs in full) when it is damaged,
ahead of the group's counter, older than ``groups.change_floor`` (expired deletion records of any
module) or from before the last change of rights in the group (``groups.rights_version``). A
cursor carries no group: one of another group is only numbers.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import delete, func, literal, select, union_all, update
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import Group, PlanningSyncDeletion
from tutti.models.base import utc_now
from tutti.modules.organisation.documents import visible_to
from tutti.modules.organisation.events import DOCUMENT, FEEDBACK, SYNC_KINDS

# Deletion records are kept this long; a cursor older than that needs a full sync (as for the
# scores and the inventory)
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
FULL = "full"
DELTA = "delta"
# Kinds in the order of a full sync: parents before their contents
KIND_ORDER = list(SYNC_KINDS)
# Kinds an account only gets its own rows of, by the column naming the account (#620)
OWN_KINDS = {FEEDBACK: "author_id"}


def _restricted(query, table: type, kind: str, viewer: GroupContext):  # noqa: ANN001, ANN202
    """Limits a query of one kind to the rows the member syncing may keep offline.

    :param query: Select statement on the table of the kind.
    :param table: Model of the kind.
    :param kind: Kind of the rows.
    :param viewer: Group context of the member syncing.
    :return: The query, restricted to own rows for a kind in ``OWN_KINDS`` and without the photos
        of feedback entries the member may not see for the documents.
    """
    if kind == DOCUMENT:
        return query.where(visible_to(viewer))
    column = OWN_KINDS.get(kind)
    if column is None:
        return query
    return query.where(getattr(table, column) == viewer.user.id)


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or does not fit the group: sync in full."""


@dataclass(frozen=True)
class Cursor:
    """Where a sync of the planning stands.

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
        :raises CursorExpiredError: When the text is no planning cursor of this server.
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
    """One page of changes of the planning.

    :param changed: Ids of new or changed objects by kind, in order.
    :param deleted: Pairs of kind and id of deleted objects.
    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    """

    cursor: Cursor
    has_more: bool
    full: bool
    changed: dict[str, list[uuid.UUID]] = field(default_factory=dict)
    deleted: list[tuple[str, uuid.UUID]] = field(default_factory=list)


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    The floor is shared with the sync of the scores and the inventory, it only ever grows.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    cutoff = utc_now() - CHANGES_RETENTION
    removed = (
        db.execute(
            delete(PlanningSyncDeletion)
            .where(
                PlanningSyncDeletion.group_id == group.id,
                PlanningSyncDeletion.deleted_at < cutoff,
            )
            .returning(PlanningSyncDeletion.change_seq)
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
    db: Session, group: Group, cursor: Cursor, limit: int, viewer: GroupContext
) -> list[tuple[str, uuid.UUID]]:
    """Reads the next entries of a full sync: kind after kind, each by id.

    :param db: Database session.
    :param group: The group syncing.
    :param viewer: Group context of the member syncing, for the kinds in ``OWN_KINDS`` and the
        documents.
    :param cursor: Where the full sync stands.
    :param limit: Entries to read, one more tells whether another page follows.
    :return: Pairs of kind and id.
    """
    entries: list[tuple[str, uuid.UUID]] = []
    first = KIND_ORDER.index(cursor.kind) if cursor.kind else 0
    after = uuid.UUID(cursor.last_id) if cursor.kind else None
    for kind in KIND_ORDER[first:]:
        if len(entries) >= limit:
            break
        table = SYNC_KINDS[kind]
        query = _restricted(select(table.id).where(table.group_id == group.id), table, kind, viewer)
        if after is not None:
            query = query.where(table.id > after)
        ids = db.scalars(query.order_by(table.id).limit(limit - len(entries))).all()
        entries += [(kind, object_id) for object_id in ids]
        after = None
    return entries


def _delta_page(
    db: Session, group: Group, seq: int, limit: int, viewer: GroupContext
) -> list[tuple[int, str, uuid.UUID, bool]]:
    """Reads the next changes and deletion records of a group after a change number.

    :param db: Database session.
    :param group: The group syncing.
    :param viewer: Group context of the member syncing, for the kinds in ``OWN_KINDS`` and the
        documents.
    :param seq: Change number of the last entry delivered.
    :param limit: Entries to read.
    :return: Change number, kind, id and whether it is a deletion, in change order.
    """
    parts = [
        _restricted(
            select(
                table.change_seq.label("seq"),
                literal(kind).label("kind"),
                table.id.label("object_id"),
                literal(False).label("deleted"),
            ).where(table.group_id == group.id, table.change_seq > seq),
            table,
            kind,
            viewer,
        )
        for kind, table in SYNC_KINDS.items()
    ]
    parts.append(
        select(
            PlanningSyncDeletion.change_seq.label("seq"),
            PlanningSyncDeletion.kind.label("kind"),
            PlanningSyncDeletion.object_id.label("object_id"),
            literal(True).label("deleted"),
        ).where(PlanningSyncDeletion.group_id == group.id, PlanningSyncDeletion.change_seq > seq)
    )
    listing = union_all(*parts).subquery()
    rows = db.execute(
        select(listing.c.seq, listing.c.kind, listing.c.object_id, listing.c.deleted)
        .order_by(listing.c.seq, listing.c.kind, listing.c.object_id)
        .limit(limit)
    ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def changes_since(
    db: Session, group: Group, cursor_text: str | None, limit: int, viewer: GroupContext
) -> ChangePage:
    """Lists what changed in the planning of a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param viewer: Group context of the member syncing; of the kinds in ``OWN_KINDS`` it gets its
        own rows only, of the documents not the photos of feedback it may not see.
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

    page = ChangePage(cursor=cursor, has_more=False, full=cursor.mode == FULL)
    if cursor.mode == FULL:
        entries = _full_page(db, group, cursor, limit + 1, viewer)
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
        rows = _delta_page(db, group, cursor.seq, limit + 1, viewer)
        page.has_more = len(rows) > limit
        rows = rows[:limit]
        for _seq, kind, object_id, deleted in rows:
            if deleted:
                page.deleted.append((kind, object_id))
            else:
                page.changed.setdefault(kind, []).append(object_id)
        if rows:
            page.cursor = Cursor(DELTA, 0, rows[-1][0], rights)
    return page
