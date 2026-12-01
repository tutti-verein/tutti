# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of a group since a cursor, for the offline sync of the native app.

Score sets, setlists and deletion records carry a change number of their group (see ``events``).
A page lists them ordered by ``(change_seq, kind, id)`` and ends with a cursor that names the
last entry. The cursor is opaque for the app: base64 of a small JSON object.

Without a cursor the app gets a full sync: every score set and setlist, no deletion records, and
the cursor remembers the number the full sync started at. After the last page the app continues
from that number, so whatever changed or was deleted meanwhile reaches it as a delta. A cursor
from before the newest expired deletion record (``groups.change_floor``) or one ahead of the
group's counter is refused with ``CursorExpiredError``; the app then syncs in full. A cursor carries
no group: one of another group is only numbers and can never reveal anything outside this group.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, literal, select, tuple_, union_all, update
from sqlalchemy.orm import Session

from tutti.models import Group, ScoreSet, Setlist, SyncDeletion
from tutti.models.base import utc_now
from tutti.modules.noten.sync.events import SCORE_SET, SETLIST

# Deletion records are kept this long; a cursor older than that needs a full sync
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
# Kind of a deletion record in the listing; kinds sort by name at the same change number
DELETED = "deleted"
FULL = "full"
DELTA = "delta"


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or ahead of the group: sync in full."""


@dataclass(frozen=True)
class Cursor:
    """Where a sync stands.

    :param mode: ``full`` while a full sync pages through all objects, then ``delta``.
    :param start: Change number the full sync started at (``full`` only).
    :param seq: Change number of the last entry delivered.
    :param kind: Kind of the last entry, breaks ties at the same number.
    :param last_id: Id of the last entry, breaks ties at the same number and kind.
    """

    mode: str
    start: int
    seq: int
    kind: str = ""
    last_id: str = ""

    def encode(self) -> str:
        """Turns the cursor into the opaque text the app keeps.

        :return: URL-safe base64 without padding.
        """
        raw = json.dumps([self.mode, self.start, self.seq, self.kind, self.last_id])
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str) -> "Cursor":
        """Reads a cursor the app sent back.

        :param text: The opaque text.
        :return: The cursor.
        :raises CursorExpiredError: When the text is no cursor of this server.
        """
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            mode, start, seq, kind, last_id = json.loads(raw)
            if mode not in (FULL, DELTA) or not all(isinstance(n, int) for n in (start, seq)):
                raise ValueError(mode)
            if kind:
                uuid.UUID(str(last_id))
            return cls(mode, start, seq, str(kind), str(last_id))
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
            raise CursorExpiredError("unreadable cursor") from error


@dataclass(frozen=True)
class ChangePage:
    """One page of changes.

    :param score_set_ids: Changed or new score sets, in change order.
    :param setlist_ids: Changed or new setlists, in change order.
    :param deleted: Pairs of kind and id of deleted score sets and setlists.
    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    """

    score_set_ids: list[uuid.UUID]
    setlist_ids: list[uuid.UUID]
    deleted: list[tuple[str, uuid.UUID]]
    cursor: Cursor
    has_more: bool
    full: bool


def purge_deletions(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    cutoff = utc_now() - CHANGES_RETENTION
    removed = (
        db.execute(
            delete(SyncDeletion)
            .where(SyncDeletion.group_id == group.id, SyncDeletion.deleted_at < cutoff)
            .returning(SyncDeletion.change_seq)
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


def changes_since(db: Session, group: Group, cursor_text: str | None, limit: int) -> ChangePage:
    """Lists what changed in a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param cursor_text: Cursor of the previous call, ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is too old or does not fit the group.
    """
    current, floor = db.execute(
        select(Group.change_seq, Group.change_floor).where(Group.id == group.id)
    ).one()
    if cursor_text is None:
        cursor = Cursor(FULL, current, -1)
    else:
        cursor = Cursor.decode(cursor_text)
        if cursor.seq > current or cursor.start > current:
            raise CursorExpiredError("cursor from the future")
        if cursor.mode == DELTA and cursor.seq < floor:
            raise CursorExpiredError("deletion records expired")

    entries = [
        select(
            ScoreSet.change_seq.label("seq"),
            literal(SCORE_SET).label("kind"),
            ScoreSet.id.label("id"),
        ).where(ScoreSet.group_id == group.id),
        select(
            Setlist.change_seq.label("seq"),
            literal(SETLIST).label("kind"),
            Setlist.id.label("id"),
        ).where(Setlist.group_id == group.id),
    ]
    if cursor.mode == DELTA:
        entries.append(
            select(
                SyncDeletion.change_seq.label("seq"),
                literal(DELETED).label("kind"),
                SyncDeletion.id.label("id"),
            ).where(SyncDeletion.group_id == group.id)
        )
    combined = union_all(*entries).subquery()
    query = select(combined.c.seq, combined.c.kind, combined.c.id)
    if cursor.kind:
        query = query.where(
            tuple_(combined.c.seq, combined.c.kind, combined.c.id)
            > tuple_(literal(cursor.seq), literal(cursor.kind), literal(uuid.UUID(cursor.last_id)))
        )
    else:
        query = query.where(combined.c.seq > cursor.seq)
    rows = db.execute(
        query.order_by(combined.c.seq, combined.c.kind, combined.c.id).limit(limit + 1)
    ).all()
    has_more = len(rows) > limit
    rows = rows[:limit]

    deletion_ids = [row.id for row in rows if row.kind == DELETED]
    deletions = {
        d.id: (d.kind, d.object_id)
        for d in db.scalars(select(SyncDeletion).where(SyncDeletion.id.in_(deletion_ids)))
    }
    if rows:
        last = rows[-1]
        next_cursor = Cursor(cursor.mode, cursor.start, last.seq, last.kind, str(last.id))
    else:
        next_cursor = cursor
    if not has_more and next_cursor.mode == FULL:
        # The full listing is complete: continue with everything since it started, deletions
        # included, so nothing that changed during the paging is lost
        next_cursor = Cursor(DELTA, 0, cursor.start)
    return ChangePage(
        score_set_ids=[row.id for row in rows if row.kind == SCORE_SET],
        setlist_ids=[row.id for row in rows if row.kind == SETLIST],
        deleted=[deletions[row.id] for row in rows if row.kind == DELETED],
        cursor=next_cursor,
        has_more=has_more,
        full=cursor.mode == FULL,
    )
