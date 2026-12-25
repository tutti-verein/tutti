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

Cash registers (#706) go to whoever may see them (``cash.visible_to``). Somebody taken off a
register must lose it again, so a delta names a changed register they may not see as deleted.
Members who only hold ``organisation.eigene`` cannot call this sync; their app keeps the answer of
``GET /organisation/cash-registers``, the few open registers they work at.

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
module), of another member or group, or from before the last change of the caller's rights or of
the members of the group (``sync_view``).
"""

from sqlalchemy import not_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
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
from tutti.models import Group, PlanningSyncDeletion
from tutti.modules.organisation import cash
from tutti.modules.organisation.documents import visible_to
from tutti.modules.organisation.events import CASH_REGISTER, DOCUMENT, FEEDBACK, SYNC_KINDS
from tutti.sync_view import view_of

# Kinds an account only gets its own rows of, by the column naming the account (#620)
OWN_KINDS = {FEEDBACK: "author_id"}


def _restricted(query, table: type, kind: str, viewer: GroupContext):  # noqa: ANN001, ANN202
    """Limits a query of one kind to the rows the member syncing may keep offline.

    :param query: Select statement on the table of the kind.
    :param table: Model of the kind.
    :param kind: Kind of the rows.
    :param viewer: Group context of the member syncing.
    :return: The query, restricted to own rows for a kind in ``OWN_KINDS`` and without the photos
        of feedback entries the member may not see for the documents. Of the cash registers a full
        sync gets the visible ones only; a delta lists the others as deleted (``changes_since``).
    """
    if kind == DOCUMENT:
        return query.where(visible_to(viewer))
    if kind == CASH_REGISTER:
        return query.where(cash.visible_to(viewer))
    column = OWN_KINDS.get(kind)
    if column is None:
        return query
    return query.where(getattr(table, column) == viewer.user.id)


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    purge_records(
        db,
        GROUP_NUMBERS,
        group.id,
        PlanningSyncDeletion,
        PlanningSyncDeletion.group_id == group.id,
        PlanningSyncDeletion.deleted_at < expired_before(),
    )


def changes_since(
    db: Session, group: Group, cursor_text: str | None, limit: int, viewer: GroupContext
) -> ChangePage:
    """Lists what changed in the planning of a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :param viewer: Group context of the member syncing; of the kinds in ``OWN_KINDS`` it gets its
        own rows only, of the documents not the photos of feedback it may not see.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    view = view_of(db, viewer)
    cursor, _current = opened(db, GROUP_NUMBERS, group.id, view, cursor_text, SYNC_KINDS)
    if cursor.mode == FULL:
        queries = {
            kind: _restricted(
                select(table.id).where(table.group_id == group.id), table, kind, viewer
            )
            for kind, table in SYNC_KINDS.items()
        }
        return page_of(cursor, by_id(db, cursor, limit, queries), limit)
    parts = [
        _restricted(
            numbered(cursor, table.change_seq, kind, table.id, False).where(
                table.group_id == group.id
            ),
            table,
            kind,
            viewer,
        )
        for kind, table in SYNC_KINDS.items()
    ]
    register = SYNC_KINDS[CASH_REGISTER]
    hidden = numbered(cursor, register.change_seq, CASH_REGISTER, register.id, True).where(
        register.group_id == group.id, not_(cash.visible_to(viewer))
    )
    record = PlanningSyncDeletion
    gone = numbered(cursor, record.change_seq, record.kind, record.object_id, True).where(
        record.group_id == group.id
    )
    return page_of(cursor, by_number(db, cursor, limit, *parts, hidden, gone), limit)
