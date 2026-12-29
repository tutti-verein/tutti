# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gives a group of an account other books (#1389).

Every group belongs to the main books of its account until somebody assigns it to those of another
legal entity, e.g. of the friends' association. What was booked stays where it is, also expense
claims and their history; what is still open is proposed in the new books. The group follows the
order of locks of a move to another account (``groups/accounts.py``), it is the same step on a
smaller scale.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.error_codes import coded
from tutti.groups.account_lock import GROUP_MOVED, has_moved, lock_for_move
from tutti.groups.accounts import AccountError, hand_over_history, last_books_group_error
from tutti.i18n import _
from tutti.models import AccountingBooks, AccountModuleGroup, Group, PlanningCashRegister
from tutti.modules.buchhaltung import sources
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.books import legal_name
from tutti.modules.buchhaltung.start import only_group_of_books


def lock_assignment(db: Session, account_id: uuid.UUID, group_ids: Collection[uuid.UUID]) -> None:
    """Locks what changes with the books of some groups, besides the books, which come last.

    :param db: Database session that holds ``lock_for_move``.
    :param account_id: Account of the groups; all of its groups are locked.
    :param group_ids: The groups that get other books.
    """
    entry, register = AccountModuleGroup, PlanningCashRegister
    for query in (
        select(entry.module_key)
        .where(entry.group_id.in_(group_ids))
        .order_by(entry.books_id, entry.module_key),
        select(Group.id).where(Group.account_id == account_id).order_by(Group.id),
        select(register.id).where(register.group_id.in_(group_ids)).order_by(register.id),
    ):
        db.execute(query.with_for_update(key_share=True))


def assign_group(
    db: Session,
    settings: Settings,
    group: Group,
    books: AccountingBooks,
    *,
    deleting: bool = False,
) -> None:
    """Moves a group to other books of its account.

    A group that led its former books switches the module off and gives them free, like one that
    leaves the account. The route checks who may do this.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param books: Its books from now on.
    :param deleting: Its former books are about to be deleted, so they need no group any more.
    :raises AccountError: When the books belong to another account, the group has just moved or
        nobody would reach its former books any more; the caller rolls back.
    """
    # Here, because it reads the module registry, which imports this file
    from tutti.accounting_sources.service import source_of
    from tutti.modules.leading import account_history_kinds, release

    account_id = group.account_id
    lock_for_move(db, account_id)
    if books.account_id != account_id or has_moved(db, group, account_id):
        raise coded(AccountError(_(GROUP_MOVED), "group_id"), "conflict")
    db.refresh(group, ["accounting_books_id"])
    former_id = group.books_id
    if former_id == books.id:
        return
    if not deleting and only_group_of_books(db, group):
        raise last_books_group_error(legal_name(db, former_id))
    lock_assignment(db, account_id, [group.id])
    open_sources = sources.leave(db, former_id, group.id, keep_done=True)
    release(db, group)
    hand_over_history(db, group, {MODULE_KEY: account_history_kinds()[MODULE_KEY]})
    group.accounting_books_id = None if books.id == account_id else books.id
    db.flush()
    for kind, ids in open_sources.items():
        if (source := source_of(kind)) is not None:
            sources.sync(db, settings, source, ids, source.load(db, ids))
