# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps a group in its account while somebody works on data that belong to the account (#1100).

``move_group`` changes rows of a group, the card index of its old account and the account itself.
A change of the card index locks some of the same rows, in the order its own work needs. So both
take one advisory lock per account first, before any row: changes share it, a move has it alone.
A move therefore waits until the changes under way are done, and later ones wait for the move and
then see where the group is. Take it before the first row a move locks, too, otherwise the two
still wait for each other. The lock ends with the transaction.

The import of members has the lock alone, too: it changes many people in one transaction and no
other change of the card index may come in between (#722).
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import Group

GROUP_MOVED = N_(
    "Die Gruppe ist gerade in ein anderes Konto umgezogen. Bitte versuche es noch einmal."
)


class GroupMovedError(Exception):
    """The group left its account while the change waited; ``str()`` is the message for the user."""

    api_code = "conflict"

    def __init__(self) -> None:
        """Builds the message."""
        super().__init__(_(GROUP_MOVED))


def _key(account_id: uuid.UUID) -> object:
    """Builds the number Postgres knows the lock of an account by.

    :param account_id: The account.
    :return: SQL expression.
    """
    return func.hashtextextended(f"account_groups:{account_id}", 0)


def stay_in_account(db: Session, account_id: uuid.UUID) -> None:
    """Keeps the groups of an account in it until the transaction ends; waits for a move.

    Many changes at the same time do not hold each other up. Safe to call again.

    :param db: Database session; nothing is flushed.
    :param account_id: The account whose data are about to change.
    """
    with db.no_autoflush:
        db.execute(select(func.pg_advisory_xact_lock_shared(_key(account_id))))


def lock_for_move(db: Session, account_id: uuid.UUID) -> None:
    """Waits for everybody who works on the data of an account and keeps new ones out.

    :param db: Database session.
    :param account_id: The account a group is about to leave, or whose members are imported.
    """
    db.execute(select(func.pg_advisory_xact_lock(_key(account_id))))


def has_moved(db: Session, group: Group, account_id: uuid.UUID) -> bool:
    """Tells whether a group is in another account by now; asks the database, not the session.

    The group of a request is as old as the request. Call it under one of the locks above, only
    then the answer still holds when the change is written.

    :param db: Database session; nothing is flushed.
    :param group: The group as the request loaded it.
    :param account_id: The account it was in.
    :return: ``False`` also for a group that is not stored yet.
    """
    with db.no_autoflush:
        now = db.scalar(select(Group.account_id).where(Group.id == group.id))
    return now is not None and now != account_id
