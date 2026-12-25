# SPDX-License-Identifier: AGPL-3.0-or-later
"""The common core of the offline syncs: cursor, pages and expiry of deletion records (#1091).

Six modules keep their objects offline in the app (scores, inventory, planning, committee, card
index, books). They differ in what they deliver and to whom, the way of paging is the same:

- Every change takes the next number of its counter (``Numbers``): ``groups.change_seq``, or the
  counter of the account for the card index and the books. The row of the counter stays locked
  until commit, so a lower number is never committed after a higher one (``tutti.change_seq``).
- Without a cursor the app gets a full sync: everything there is, page by page. The cursor remembers
  the number the full sync started at; after the last page the app continues from there with
  deltas, so whatever changed meanwhile still reaches it.
- A delta lists changed objects and deletion records with a number after the cursor, oldest first.
- Deletion records are kept for ``CHANGES_RETENTION``. Dropping them raises the floor of the counter
  past their numbers; a cursor from before the floor missed some and cannot go on.

A cursor that cannot go on is refused with ``CursorExpiredError``, the app then syncs in full: when
it is damaged, ahead of the counter, older than the floor or of another view. The view says who
asks and with which rights (``tutti.sync_view``), as nothing numbers the objects again when these
change.

A module builds its queries, reads a page with ``by_id`` (full) or ``by_number`` (delta) and hands
the rows to ``page_of``.
"""

import base64
import binascii
import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import (
    ColumnElement,
    Select,
    delete,
    func,
    literal,
    select,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.models import Group
from tutti.models.base import utc_now

# Deletion records are kept this long; a cursor older than that needs a full sync
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
FULL = "full"
DELTA = "delta"


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or of another view: sync in full."""


@dataclass(frozen=True)
class Numbers:
    """A counter of changes and its floor.

    :param owner: Table with the counter, ``Group`` or ``Account``.
    :param seq: Column with the number of the last change.
    :param floor: Column with the newest number of a deletion record that was dropped.
    """

    owner: type[Any]
    seq: InstrumentedAttribute[int]
    floor: InstrumentedAttribute[int]


GROUP_NUMBERS = Numbers(Group, Group.change_seq, Group.change_floor)


@dataclass(frozen=True)
class Cursor:
    """Where a sync stands.

    :param mode: ``full`` while a full sync pages through all objects, then ``delta``.
    :param start: Change number the full sync started at (``full`` only).
    :param seq: Change number of the last entry delivered.
    :param view: Who asked with which rights when the sync started, see ``tutti.sync_view``.
    :param kind: Kind of the last entry delivered, empty before the first.
    :param last_id: Id of the last entry delivered.
    """

    mode: str
    start: int
    seq: int
    view: str
    kind: str = ""
    last_id: str = ""

    def encode(self) -> str:
        """Turns the cursor into the opaque text the app keeps.

        :return: URL-safe base64 without padding.
        """
        raw = json.dumps([self.mode, self.start, self.seq, self.view, self.kind, self.last_id])
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str, kinds: Collection[str] | None = None) -> "Cursor":
        """Reads a cursor the app sent back.

        :param text: The opaque text.
        :param kinds: Kinds the sync delivers to the caller; ``None`` takes any.
        :return: The cursor.
        :raises CursorExpiredError: When the text is no cursor of this sync.
        """
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            mode, start, seq, view, kind, last_id = json.loads(raw)
            if mode not in (FULL, DELTA) or not all(type(n) is int for n in (start, seq)):
                raise ValueError(mode)
            # Rows from before the numbering carry 0, a listing starts below that
            if start < 0 or seq < -1:
                raise ValueError(seq)
            if kind != "":
                if kinds is not None and kind not in kinds:
                    raise ValueError(kind)
                uuid.UUID(str(last_id))
            return cls(mode, start, seq, str(view), str(kind), str(last_id))
        except (ValueError, TypeError, RecursionError, binascii.Error) as error:
            raise CursorExpiredError("unreadable cursor") from error


class Entry(NamedTuple):
    """One line of a page: an object that is new or changed, or one that is gone."""

    seq: int
    kind: str
    object_id: uuid.UUID
    deleted: bool


@dataclass
class ChangePage:
    """One page of changes.

    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    :param changed: Ids of new or changed objects by kind, in order.
    :param deleted: Pairs of kind and id of objects that are gone.
    """

    cursor: Cursor
    has_more: bool
    full: bool
    changed: dict[str, list[uuid.UUID]] = field(default_factory=dict)
    deleted: list[tuple[str, uuid.UUID]] = field(default_factory=list)

    def ids(self, kind: str) -> list[uuid.UUID]:
        """Lists the new and changed objects of a kind.

        :param kind: The kind.
        :return: Their ids in order.
        """
        return self.changed.get(kind, [])


def expired_before() -> datetime:
    """Tells which deletion records are too old to be kept.

    :return: Records from before this time can go.
    """
    return utc_now() - CHANGES_RETENTION


def purge_records(
    db: Session,
    numbers: Numbers,
    owner_id: uuid.UUID,
    record: type[Any],
    *expired: ColumnElement[bool],
) -> None:
    """Drops expired deletion records and raises the floor past them.

    Several modules share the floor of a group, it only ever grows.

    :param db: Database session, the caller commits.
    :param numbers: The counter the records took their numbers from.
    :param owner_id: The group or account.
    :param record: Table of the records.
    :param expired: Which of them go, the group or account included.
    """
    removed = db.scalars(delete(record).where(*expired).returning(record.change_seq)).all()
    if removed:
        db.execute(
            update(numbers.owner)
            .where(numbers.owner.id == owner_id)
            .values({numbers.floor: func.greatest(numbers.floor, max(removed))})
        )


def opened(
    db: Session,
    numbers: Numbers,
    owner_id: uuid.UUID,
    view: str,
    text: str | None,
    kinds: Collection[str],
) -> tuple[Cursor, int]:
    """Reads the cursor of a request or starts a full sync.

    :param db: Database session.
    :param numbers: The counter of the sync, read fresh.
    :param owner_id: The group or account.
    :param view: Who asks with which rights, see ``tutti.sync_view``.
    :param text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param kinds: Kinds the sync delivers to the caller.
    :return: The cursor and the number of the last change.
    :raises CursorExpiredError: When the cursor cannot go on.
    """
    current, floor = db.execute(
        select(numbers.seq, numbers.floor).where(numbers.owner.id == owner_id)
    ).one()
    if not text:
        # Rows from before the numbering carry 0, so a listing by number starts below that
        return Cursor(FULL, current, -1, view), current
    cursor = Cursor.decode(text, kinds)
    if cursor.view != view:
        raise CursorExpiredError("rights changed")
    if cursor.seq > current or cursor.start > current:
        raise CursorExpiredError("cursor from the future")
    # A full sync that started before the floor missed what the floor stands for
    if (cursor.start if cursor.mode == FULL else cursor.seq) < floor:
        raise CursorExpiredError("changes expired")
    return cursor, current


def by_id(
    db: Session, cursor: Cursor, limit: int, queries: Mapping[str, Select[Any]]
) -> list[Entry]:
    """Reads the next entries of a full sync: kind after kind, each by id.

    :param db: Database session.
    :param cursor: Where the full sync stands.
    :param limit: Entries per page.
    :param queries: Query for the ids by kind, parents before their contents.
    :return: One entry more than a page when another one follows.
    """
    entries: list[Entry] = []
    kinds = list(queries)
    after = uuid.UUID(cursor.last_id) if cursor.kind else None
    for kind in kinds[kinds.index(cursor.kind) if cursor.kind else 0 :]:
        missing = limit + 1 - len(entries)
        if missing <= 0:
            break
        query = queries[kind]
        column = query.selected_columns[0]
        if after is not None:
            query = query.where(column > after)
        ids = db.scalars(query.order_by(column).limit(missing)).all()
        entries += [Entry(cursor.seq, kind, object_id, False) for object_id in ids]
        after = None
    return entries


def numbered(
    cursor: Cursor,
    seq: InstrumentedAttribute[int],
    kind: str | InstrumentedAttribute[str],
    object_id: InstrumentedAttribute[uuid.UUID],
    deleted: bool | InstrumentedAttribute[bool],
) -> Select[Any]:
    """Selects the rows of a table as entries for ``by_number``; the caller adds conditions.

    :param cursor: Where the sync stands.
    :param seq: Column with the change number.
    :param kind: Kind of the objects, or the column naming it.
    :param object_id: Column with the id of the object.
    :param deleted: Whether the objects are gone, or the column telling it.
    :return: The query.
    """
    return select(
        seq.label("seq"),
        (literal(kind) if isinstance(kind, str) else kind).label("kind"),
        object_id.label("object_id"),
        (literal(deleted) if isinstance(deleted, bool) else deleted).label("deleted"),
        # Narrows by the index of the table; ``by_number`` leaves out what was delivered already
    ).where(seq >= cursor.seq)


def by_number(db: Session, cursor: Cursor, limit: int, *parts: Select[Any]) -> list[Entry]:
    """Reads the next entries in the order of their change numbers.

    :param db: Database session.
    :param cursor: Where the sync stands; kind and id break ties at the same number.
    :param limit: Entries per page.
    :param parts: Queries built with ``numbered``.
    :return: One entry more than a page when another one follows.
    """
    listing = union_all(*parts).subquery().c
    key = (listing.seq, listing.kind, listing.object_id)
    query = select(*key, listing.deleted)
    if cursor.kind:
        last = (literal(cursor.seq), literal(cursor.kind), literal(uuid.UUID(cursor.last_id)))
        query = query.where(tuple_(*key) > tuple_(*last))
    else:
        query = query.where(listing.seq > cursor.seq)
    return [Entry(*row) for row in db.execute(query.order_by(*key).limit(limit + 1))]


def page_of(cursor: Cursor, entries: Sequence[Entry], limit: int) -> ChangePage:
    """Builds the page from the entries read after the cursor.

    :param cursor: Where the sync stood before the page.
    :param entries: Entries from ``by_id`` or ``by_number``, at most one more than a page.
    :param limit: Entries per page.
    :return: The page with the cursor for the next call.
    """
    page = ChangePage(cursor, has_more=len(entries) > limit, full=cursor.mode == FULL)
    entries = entries[:limit]
    for entry in entries:
        if not entry.deleted:
            page.changed.setdefault(entry.kind, []).append(entry.object_id)
    present = {(kind, object_id) for kind, ids in page.changed.items() for object_id in ids}
    # An object listed as changed on this page is there now: the deletion record is older news
    page.deleted = [
        (entry.kind, entry.object_id)
        for entry in entries
        if entry.deleted and (entry.kind, entry.object_id) not in present
    ]
    if page.full and not page.has_more:
        # The listing is complete: continue with everything since it started
        page.cursor = Cursor(DELTA, 0, cursor.start, cursor.view)
    elif entries:
        last = entries[-1]
        page.cursor = replace(cursor, seq=last.seq, kind=last.kind, last_id=str(last.object_id))
    return page
