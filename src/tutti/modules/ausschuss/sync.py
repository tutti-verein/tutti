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
module), of another member or group, or from before the last change of the caller's rights or of
the members of the group (``sync_view``).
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
from tutti.models import CommitteeSyncDeletion, Group
from tutti.modules.ausschuss.events import BYLAW_VERSION, SYNC_KINDS
from tutti.modules.ausschuss.visibility import public_only


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    purge_records(
        db,
        GROUP_NUMBERS,
        group.id,
        CommitteeSyncDeletion,
        CommitteeSyncDeletion.group_id == group.id,
        CommitteeSyncDeletion.deleted_at < expired_before(),
    )


def changes_since(
    db: Session,
    group: Group,
    view: str,
    cursor_text: str | None,
    limit: int,
    *,
    with_bylaws: bool = True,
) -> ChangePage:
    """Lists what changed in the committee of a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param view: Who asks with which rights, see ``sync_view.view_of``.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :param with_bylaws: Whether the caller may read the regulations; without it their versions and
        deletion records are left out. The route passes ``can_read_bylaws``, which
        ``ausschuss.lesen`` (required by the sync) includes, so today it only guards; it would
        matter if the sync ever opened to callers without that right.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    kinds = {
        kind: table for kind, table in SYNC_KINDS.items() if with_bylaws or kind != BYLAW_VERSION
    }
    cursor, _current = opened(db, GROUP_NUMBERS, group.id, view, cursor_text, kinds)
    if cursor.mode == FULL:
        queries = {
            kind: public_only(select(table.id).where(table.group_id == group.id), table)
            for kind, table in kinds.items()
        }
        return page_of(cursor, by_id(db, cursor, limit, queries), limit)
    parts = [
        public_only(
            numbered(cursor, table.change_seq, kind, table.id, False).where(
                table.group_id == group.id
            ),
            table,
        )
        for kind, table in kinds.items()
    ]
    record = CommitteeSyncDeletion
    gone = numbered(cursor, record.change_seq, record.kind, record.object_id, True).where(
        record.group_id == group.id, record.kind.in_(list(kinds))
    )
    return page_of(cursor, by_number(db, cursor, limit, *parts, gone), limit)
