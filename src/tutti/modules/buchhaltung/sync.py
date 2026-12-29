# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the books since a cursor, for the offline sync of the apps (#706).

Two apps ask here (``Scope``):

- the treasurer keeps the books offline: master data, receipts (without the files), entries,
  proposals and the expense claims of the club (``events.SYNC_KINDS``),
- a member keeps the own expense claims, and hears of nothing else.

Both read the change numbers of the account (``accounts.accounting_change_seq``, ``events.py``).
Without a cursor the app gets a full sync: every object, ordered by kind and id, page by page. The
cursor remembers the change number the full sync started at; after the last page the app continues
from there with deltas, so whatever changed meanwhile still reaches it. A delta lists the objects
and the deletion records (``AccountingSyncDeletion``) with a change number after the cursor, oldest
first.

A cursor is refused with ``CursorExpiredError`` (the app then syncs in full) when it is damaged,
ahead of the counter, older than ``accounts.accounting_change_floor`` (expired deletion records),
of another scope or member, or from before the last change of the caller's rights or of the members
of the group the sync runs in (``sync_view``). What a treasurer who lost the right keeps on the
phone is for the app to delete, once the server answers 403.
"""

import uuid
from dataclasses import dataclass, replace

from sqlalchemy import Select, select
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
from tutti.models import Account, AccountingExpenseClaim, AccountingSyncDeletion
from tutti.modules.buchhaltung.books import account_of
from tutti.modules.buchhaltung.events import EXPENSE, SYNC_KINDS

BOOK_NUMBERS = Numbers(Account, Account.accounting_change_seq, Account.accounting_change_floor)


@dataclass(frozen=True)
class Scope:
    """What a sync delivers.

    :param books_id: The books that are read.
    :param user_id: The member who keeps the own expense claims, ``None`` for the whole books.
    """

    books_id: uuid.UUID
    user_id: uuid.UUID | None = None

    @property
    def name(self) -> str:
        """Names the scope in a cursor, so none of another scope is taken.

        :return: The ids.
        """
        return f"{self.books_id}:{self.user_id or ''}"

    @property
    def kinds(self) -> list[str]:
        """Lists the kinds of objects in the order of a full sync.

        :return: Keys of ``SYNC_KINDS``.
        """
        return list(SYNC_KINDS) if self.user_id is None else [EXPENSE]

    def rows(self, query: Select, table: type) -> Select:
        """Limits a query to the objects of the scope.

        :param query: Query on the table of a kind.
        :param table: Its model.
        :return: The limited query.
        """
        query = query.where(table.books_id == self.books_id)
        if self.user_id is not None:
            query = query.where(AccountingExpenseClaim.user_id == self.user_id)
        return query

    def deletions(self, query: Select) -> Select:
        """Limits a query to the deletion records the scope may hear of.

        :param query: Query on ``AccountingSyncDeletion``.
        :return: The limited query.
        """
        query = query.where(AccountingSyncDeletion.books_id == self.books_id)
        if self.user_id is not None:
            query = query.where(
                AccountingSyncDeletion.kind == EXPENSE,
                AccountingSyncDeletion.owner_id == self.user_id,
            )
        return query


def purge_deleted(db: Session, books_id: uuid.UUID) -> None:
    """Drops expired deletion records of an account and raises its floor past them.

    :param db: Database session, the caller commits.
    :param books_id: The books.
    """
    # Counter and floor belong to the account, so the records of all its books go together
    account_id = account_of(db, books_id)
    purge_records(
        db,
        BOOK_NUMBERS,
        account_id,
        AccountingSyncDeletion,
        AccountingSyncDeletion.account_id == account_id,
        AccountingSyncDeletion.deleted_at < expired_before(),
    )


def changes_since(
    db: Session, scope: Scope, view: str, cursor_text: str | None, limit: int
) -> ChangePage:
    """Lists what changed after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param scope: What the sync delivers.
    :param view: Who asks with which rights, see ``sync_view.view_of``.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is damaged, too old or of another scope.
    """
    cursor, current = opened(
        db,
        BOOK_NUMBERS,
        account_of(db, scope.books_id),
        f"{scope.name}:{view}",
        cursor_text,
        scope.kinds,
    )
    if cursor.mode == FULL:
        queries = {
            kind: scope.rows(select(SYNC_KINDS[kind].id), SYNC_KINDS[kind]) for kind in scope.kinds
        }
        return page_of(cursor, by_id(db, cursor, limit, queries), limit)
    parts = [
        scope.rows(numbered(cursor, table.change_seq, kind, table.id, False), table)
        for kind, table in SYNC_KINDS.items()
        if kind in scope.kinds
    ]
    record = AccountingSyncDeletion
    gone = scope.deletions(numbered(cursor, record.change_seq, record.kind, record.object_id, True))
    page = page_of(cursor, by_number(db, cursor, limit, *parts, gone), limit)
    if not page.has_more and page.cursor.seq < current:
        # Everything up to the number read before the listing was in it, even what the scope hides.
        # An app that syncs often thus never falls behind the floor
        page.cursor = replace(page.cursor, seq=current, kind="", last_id="")
    return page
