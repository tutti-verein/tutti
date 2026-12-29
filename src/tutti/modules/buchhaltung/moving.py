# SPDX-License-Identifier: AGPL-3.0-or-later
"""The history of the books while the leading group leaves them (#1204, #1389).

The books belong to the account, their events hang on the leading group. It leaves them for another
account (``move_group``) or for other books of the same one (``assign_group``). Both lock the
former books before the group leaves, so with the books locked nobody moves it:
whoever changes them is through before the move, which then hands the event over with the older
ones, or finds out here that the group is gone. A ``before_flush`` listener does that, as events
come from many places. It needs no lock of its own; only a correction, which changes nothing in
the books, has not locked them before. Importing this module registers the listener.
"""

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tutti.groups.event_handover import hand_over, owners_of
from tutti.models import (
    AccountingBooks,
    AccountingDocument,
    AccountingDonation,
    AccountingEntry,
    AccountingExpenseClaim,
    ObjectEvent,
)
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, DONATION_KIND, ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books

# What has a history that stays with the club, by kind
BOOKS_KINDS = {
    ENTRY_KIND: AccountingEntry,
    DOCUMENT_KIND: AccountingDocument,
    DONATION_KIND: AccountingDonation,
    EXPENSE_KIND: AccountingExpenseClaim,
}


@event.listens_for(Session, "before_flush")
def keep_history(session: Session, flush_context: object, instances: object) -> None:
    """Gives new events of the books to a group of the club.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    by_kind: dict[str, list[ObjectEvent]] = {}
    for row in session.new:
        if isinstance(row, ObjectEvent) and row.kind in BOOKS_KINDS:
            by_kind.setdefault(row.kind, []).append(row)
    if not by_kind:
        return
    with session.no_autoflush:
        entries = []
        for kind, rows in by_kind.items():
            ids = {row.object_id for row in rows}
            books_of = owners_of(session, BOOKS_KINDS[kind], ids, "books_id")
            entries += [(row, books_of[row.object_id]) for row in rows if row.object_id in books_of]
        found = {books_id for _row, books_id in entries}
        books = select(AccountingBooks.id, AccountingBooks.account_id)
        clubs = dict(session.execute(books.where(AccountingBooks.id.in_(found))).tuples().all())
        # The lock is on the account, so its id gives the order
        for books_id in sorted(clubs, key=clubs.__getitem__):
            lock_books(session, books_id)
        hand_over(session, entries, MODULE_KEY, of_books=True)
