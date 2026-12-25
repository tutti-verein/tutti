# SPDX-License-Identifier: AGPL-3.0-or-later
"""The history of the books while the leading group moves to another account (#1204).

The books belong to the account, their events hang on the leading group. A move locks the books of
the old account before the group leaves (``move_group``), so with the books locked nobody moves it:
whoever changes them is through before the move, which then hands the event over with the older
ones, or finds out here that the group is gone. A ``before_flush`` listener does that, as events
come from many places. It needs no lock of its own; only a correction, which changes nothing in
the books, has not locked them before. Importing this module registers the listener.
"""

from sqlalchemy import event
from sqlalchemy.orm import Session

from tutti.groups.event_handover import accounts_of, hand_over
from tutti.models import (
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
            account_of = accounts_of(session, BOOKS_KINDS[kind], {row.object_id for row in rows})
            entries += [
                (row, account_of[row.object_id]) for row in rows if row.object_id in account_of
            ]
        for account_id in sorted({account_id for _row, account_id in entries}):
            lock_books(session, account_id)
        hand_over(session, entries, MODULE_KEY)
