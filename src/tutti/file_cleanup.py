# SPDX-License-Identifier: AGPL-3.0-or-later
"""Removes stored files only once the database agrees, for services that do not commit (#203).

Services change rows and leave the commit to the route. A file that goes with a deleted row must
stay until the commit has really happened, otherwise a failed commit leaves a row without its
file. A file written for a new row must go again when its rows are rolled back, otherwise it lies
in the store with no row pointing to it.

``delete_after_commit`` and ``delete_after_rollback`` note keys for the innermost real
transaction, the outermost one or a savepoint (``begin_nested``). When that transaction ends:

- a savepoint that rolls back removes the files written inside it and forgets the deletions
  noted inside it, the rows they belong to are back;
- a savepoint that is released hands both lists to the transaction around it, nothing is
  final yet;
- the outermost transaction removes the files of deleted rows after a commit, and the files
  written for new rows after anything else: a rollback or a session closed without a commit
  (``get_db`` closes the session after an exception), both leave the database without them.

Failures are logged, never raised: the database is already final at that point.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

from tutti.filestore import FileStore

logger = logging.getLogger(__name__)

PENDING = "tutti.file_cleanup"

Keys = list[tuple[FileStore, list[str]]]


@dataclass
class _Pending:
    """Files noted for one transaction.

    :ivar after_commit: Files of deleted rows, removed after the outermost commit.
    :ivar after_rollback: Files of new rows, removed when their rows are rolled back.
    :ivar committed: Set when the transaction committed (or the savepoint was released).
    """

    after_commit: Keys = field(default_factory=list)
    after_rollback: Keys = field(default_factory=list)
    committed: bool = False


def _pending(db: Session) -> dict[SessionTransaction, _Pending]:
    """Gives the notes of the session, one entry per open transaction with notes.

    :param db: Database session.
    :return: The dictionary kept in ``Session.info``.
    """
    return db.info.setdefault(PENDING, {})


def _current(db: Session) -> SessionTransaction:
    """Finds the transaction a note belongs to: the innermost savepoint, else the outermost one.

    Flushes run in subtransactions without a savepoint; they are never a target, their rows
    stand or fall with the transaction around them.

    :param db: Database session.
    :return: The transaction, begun if the session had none yet.
    """
    return db.get_nested_transaction() or db.get_transaction() or db.begin()


def _note(db: Session, store: FileStore, keys: Iterable[str], *, after_commit: bool) -> None:
    """Adds keys to one of the two lists of the current transaction.

    :param db: Database session.
    :param store: The store holding the files.
    :param keys: Keys of the files, empty ones are skipped.
    :param after_commit: ``True`` for files of deleted rows, ``False`` for files of new rows.
    """
    keys = [key for key in keys if key]
    if not keys:
        return
    pending = _pending(db).setdefault(_current(db), _Pending())
    (pending.after_commit if after_commit else pending.after_rollback).append((store, keys))


def delete_after_commit(db: Session, store: FileStore, keys: Iterable[str]) -> None:
    """Removes files once the outermost transaction has been committed; a rollback keeps them.

    :param db: Database session of the change.
    :param store: The store holding the files.
    :param keys: Keys of the files, empty ones are skipped.
    """
    _note(db, store, keys, after_commit=True)


def delete_after_rollback(db: Session, store: FileStore, keys: Iterable[str]) -> None:
    """Removes freshly written files when their rows are rolled back; a commit keeps them.

    :param db: Database session of the change.
    :param store: The store holding the files.
    :param keys: Keys of the files, empty ones are skipped.
    """
    _note(db, store, keys, after_commit=False)


def _remove(keys: Keys) -> None:
    """Removes files and logs the ones that cannot go.

    :param keys: Stores with the keys of their files.
    """
    for store, names in keys:
        for key in names:
            try:
                store.delete(key)
            except Exception:  # noqa: BLE001  (the database is final, a stray file is no reason to fail)
                logger.exception("Datei %s ließ sich nicht löschen", key)


def _enclosing(transaction: SessionTransaction) -> SessionTransaction | None:
    """Finds the savepoint or outermost transaction around a released savepoint.

    :param transaction: The savepoint.
    :return: The next real transaction outwards, ``None`` if there is none.
    """
    parent = transaction.parent
    while parent is not None and not parent.nested and parent.parent is not None:
        parent = parent.parent
    return parent


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    """Marks the transaction that just committed or the savepoint that was just released.

    SQLAlchemy fires this event for both, before it closes the transaction.

    :param session: The session.
    """
    pending = session.info.get(PENDING)
    if not pending:
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction in pending:
        pending[transaction].committed = True


@event.listens_for(Session, "after_transaction_end")
def _ended(session: Session, transaction: SessionTransaction) -> None:
    """Acts on the notes of a transaction once it has ended.

    :param session: The session.
    :param transaction: The transaction that ended (subtransactions of a flush have no notes).
    """
    pending = session.info.get(PENDING)
    if not pending or transaction not in pending:
        return
    notes = pending.pop(transaction)
    if not notes.committed:
        _remove(notes.after_rollback)
        return
    if transaction.nested:
        outer = _enclosing(transaction)
        if outer is not None:
            target = pending.setdefault(outer, _Pending())
            target.after_commit.extend(notes.after_commit)
            target.after_rollback.extend(notes.after_rollback)
            return
    _remove(notes.after_commit)
