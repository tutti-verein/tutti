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
from before the last change of the caller's rights or of the members of the group the sync runs in
(``sync_view``): what a sheet shows depends on the rights of the caller (memo, restricted
fields), so the app fetches everything again after a change of rights.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.change_sync import (
    FULL,
    ChangePage,
    Numbers,
    by_id,
    by_number,
    expired_before,
    numbered,
    opened,
    page_of,
    purge_records,
)
from tutti.models import Account, RegisterPerson, RegisterSyncDeletion

# A sheet takes more work than the objects of the other syncs, so the pages are smaller
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
# The one kind of this sync
PERSON = "person"
REGISTER_NUMBERS = Numbers(Account, Account.register_change_seq, Account.register_change_floor)


def purge_deleted(db: Session, account_id: uuid.UUID) -> None:
    """Drops expired deletion records of an account and raises its floor past them.

    :param db: Database session, the caller commits.
    :param account_id: The account.
    """
    purge_records(
        db,
        REGISTER_NUMBERS,
        account_id,
        RegisterSyncDeletion,
        RegisterSyncDeletion.account_id == account_id,
        RegisterSyncDeletion.deleted_at < expired_before(),
    )


def changes_since(
    db: Session, account_id: uuid.UUID, view: str, cursor_text: str | None, limit: int
) -> ChangePage:
    """Lists which people changed, are new or gone after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param account_id: The club whose card index is listed.
    :param view: Who asks with which rights, see ``sync_view.view_of``.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or does not fit the group.
    """
    cursor, _current = opened(db, REGISTER_NUMBERS, account_id, view, cursor_text, [PERSON])
    person, record = RegisterPerson, RegisterSyncDeletion
    if cursor.mode == FULL:
        people = select(person.id).where(person.account_id == account_id)
        return page_of(cursor, by_id(db, cursor, limit, {PERSON: people}), limit)
    changed = numbered(cursor, person.change_seq, PERSON, person.id, False).where(
        person.account_id == account_id
    )
    gone = numbered(cursor, record.change_seq, PERSON, record.person_id, True).where(
        record.account_id == account_id
    )
    return page_of(cursor, by_number(db, cursor, limit, changed, gone), limit)
