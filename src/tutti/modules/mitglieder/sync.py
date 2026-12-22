# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the card index since a cursor, for the offline sync of the app (#726).

The app keeps the people of the club offline as master sheets. The sync is built like the sync of
the committee (``ausschuss/sync.py``), with one difference: the card index belongs to the club, so
the change numbers are those of the account (``accounts.register_change_seq``, ``events.py``)
and the deletion records are ``RegisterSyncDeletion``.

Without a cursor the app gets a full sync: every person, ordered by id, page by page. The cursor
remembers the change number the full sync started at; after the last page the app continues from
there with deltas, so whatever changed meanwhile still reaches it. A delta lists the people and
deletion records of the account with a change number after the cursor, oldest first.

A cursor is refused with ``CursorExpiredError`` (the app then syncs in full) when it is damaged,
ahead of the counter, older than ``accounts.register_change_floor`` (expired deletion records) or
from before the last change of rights in the group the sync runs in (``groups.rights_version``):
what a sheet shows depends on the rights of the caller (memo, restricted fields), so the app
fetches everything again after a change of rights.
"""

import base64
import binascii
import json
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import delete, func, literal, select, union_all, update
from sqlalchemy.orm import Session

from tutti.models import Account, Group, RegisterPerson, RegisterSyncDeletion
from tutti.models.base import utc_now

# Deletion records are kept this long; a cursor older than that needs a full sync
CHANGES_RETENTION = timedelta(days=90)
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
FULL = "full"
DELTA = "delta"


class CursorExpiredError(Exception):
    """The cursor is too old, damaged or does not fit the group: sync in full."""


@dataclass(frozen=True)
class Cursor:
    """Where a sync of the card index stands.

    :param mode: ``full`` while a full sync pages through all people, then ``delta``.
    :param start: Change number the full sync started at (``full`` only).
    :param seq: Change number of the last entry delivered (``delta`` only).
    :param rights: ``groups.rights_version`` of the group when the sync started.
    :param last_id: Id of the last person of a full sync, empty before the first.
    """

    mode: str
    start: int
    seq: int
    rights: int
    last_id: str = ""

    def encode(self) -> str:
        """Turns the cursor into the opaque text the app keeps.

        :return: URL-safe base64 without padding.
        """
        raw = json.dumps([self.mode, self.start, self.seq, self.rights, self.last_id])
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str) -> "Cursor":
        """Reads a cursor the app sent back.

        :param text: The opaque text.
        :return: The cursor.
        :raises CursorExpiredError: When the text is no cursor of this sync.
        """
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            mode, start, seq, rights, last_id = json.loads(raw)
            if mode not in (FULL, DELTA) or not all(
                isinstance(n, int) and not isinstance(n, bool) for n in (start, seq, rights)
            ):
                raise ValueError(mode)
            if last_id:
                uuid.UUID(str(last_id))
            return cls(mode, start, seq, rights, str(last_id))
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
            raise CursorExpiredError("unreadable cursor") from error


@dataclass
class ChangePage:
    """One page of changes of the card index.

    :param cursor: Cursor for the next call.
    :param has_more: Whether another page follows right away.
    :param full: Whether the page belongs to a full sync.
    :param changed: Ids of new or changed people, in order.
    :param deleted: Ids of deleted people.
    """

    cursor: Cursor
    has_more: bool
    full: bool
    changed: list[uuid.UUID] = field(default_factory=list)
    deleted: list[uuid.UUID] = field(default_factory=list)


def purge_deleted(db: Session, account_id: uuid.UUID) -> None:
    """Drops expired deletion records of an account and raises its floor past them.

    :param db: Database session, the caller commits.
    :param account_id: The account.
    """
    cutoff = utc_now() - CHANGES_RETENTION
    removed = (
        db.execute(
            delete(RegisterSyncDeletion)
            .where(
                RegisterSyncDeletion.account_id == account_id,
                RegisterSyncDeletion.deleted_at < cutoff,
            )
            .returning(RegisterSyncDeletion.change_seq)
        )
        .scalars()
        .all()
    )
    newest = max(removed, default=None)
    if newest is not None:
        db.execute(
            update(Account)
            .where(Account.id == account_id)
            .values(register_change_floor=func.greatest(Account.register_change_floor, newest))
        )


def _delta_page(
    db: Session, account_id: uuid.UUID, seq: int, limit: int
) -> list[tuple[int, uuid.UUID, bool]]:
    """Reads the next changes and deletion records of an account after a change number.

    :param db: Database session.
    :param account_id: The account.
    :param seq: Change number of the last entry delivered.
    :param limit: Entries to read.
    :return: Change number, person id and whether it is a deletion, in change order.
    """
    listing = union_all(
        select(
            RegisterPerson.change_seq.label("seq"),
            RegisterPerson.id.label("person_id"),
            literal(False).label("deleted"),
        ).where(RegisterPerson.account_id == account_id, RegisterPerson.change_seq > seq),
        select(
            RegisterSyncDeletion.change_seq.label("seq"),
            RegisterSyncDeletion.person_id.label("person_id"),
            literal(True).label("deleted"),
        ).where(
            RegisterSyncDeletion.account_id == account_id, RegisterSyncDeletion.change_seq > seq
        ),
    ).subquery()
    rows = db.execute(
        select(listing.c.seq, listing.c.person_id, listing.c.deleted)
        .order_by(listing.c.seq, listing.c.person_id)
        .limit(limit)
    ).all()
    return [(row[0], row[1], row[2]) for row in rows]


def changes_since(
    db: Session, group: Group, account_id: uuid.UUID, cursor_text: str | None, limit: int
) -> ChangePage:
    """Lists which people changed, are new or gone after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group the app syncs in; its rights version is part of the cursor.
    :param account_id: The club whose card index is listed.
    :param cursor_text: Cursor of the previous call, ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    current, floor = db.execute(
        select(Account.register_change_seq, Account.register_change_floor).where(
            Account.id == account_id
        )
    ).one()
    rights = db.scalar(select(Group.rights_version).where(Group.id == group.id)) or 0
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
        query = select(RegisterPerson.id).where(RegisterPerson.account_id == account_id)
        if cursor.last_id:
            query = query.where(RegisterPerson.id > uuid.UUID(cursor.last_id))
        ids = list(db.scalars(query.order_by(RegisterPerson.id).limit(limit + 1)))
        page.has_more = len(ids) > limit
        page.changed = ids[:limit]
        if page.changed:
            page.cursor = Cursor(FULL, cursor.start, 0, rights, str(page.changed[-1]))
        if not page.has_more:
            # The listing is complete: continue with everything since it started
            page.cursor = Cursor(DELTA, 0, cursor.start, rights)
    else:
        rows = _delta_page(db, account_id, cursor.seq, limit + 1)
        page.has_more = len(rows) > limit
        rows = rows[:limit]
        page.changed = [person_id for _seq, person_id, deleted in rows if not deleted]
        present = set(page.changed)
        # A person listed as changed on this page is there now: the record is older news
        page.deleted = [
            person_id for _seq, person_id, deleted in rows if deleted and person_id not in present
        ]
        if rows:
            page.cursor = Cursor(DELTA, 0, rows[-1][0], rights)
    return page
