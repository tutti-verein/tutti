# SPDX-License-Identifier: AGPL-3.0-or-later
"""Change numbers per group for the offline sync of the native app.

Every module whose objects the app keeps offline gives a changed row the next number of
``groups.change_seq``. Raising it locks the group row until the transaction ends, so a reader never
sees number 7 before number 6 is committed and a cursor cannot skip a change. The mapper events
that call this live in the modules (``modules/noten/sync/events.py``,
``modules/inventar/events.py``).

Two requests of a group must lock in the same order, the group first and their rows afterwards,
or each waits for the other. ``lock_groups_before_flush`` does that for every table of a module.

The order for the whole app, whatever a transaction needs of it (#1213):

0. the advisory lock that keeps the groups in their account (``groups/account_lock.py``):
   ``stay_in_account`` for whoever changes the card index, ``lock_for_move`` for a move, for a
   group that gets other books (``buchhaltung/assignment.py``), for deleting the account and for
   the import of members, which writes many people one after the other and so cannot keep to steps
   6 to 8
1. the entry of the group that leads a module for its books (``AccountModuleGroup``)
2. an import job, or a fee run (``mitglieder/fee_runs.py``)
3. the loans, all it needs by id; whoever ends a membership takes those of the member, their
   reference to it is emptied (``lock_groups_needed`` with ``loans``), and whoever takes a set
   back those of its parts (``loans/service.py``, ``lock_returning``)
4. the groups, all it needs in one go and by id: ``lock_groups``, or ``lock_groups_needed`` when
   the groups follow from rows that may change meanwhile. An item of the inventory needs its owner
   and everybody who sees it (``modules/inventar/events.py``, ``lock_items``, #1259)
5. the rows of the groups (planning, committee, inventory, scores, memberships)
6. the card index of the members: the people, all it needs by id (``mitglieder/moving.py`` does
   that before every flush), then the values, fields and rows of a person. It belongs to the
   account, but areas, functions and logins decide on memberships, so whatever changes those finds
   out the groups before it changes anything (``mitglieder/membership_sync.py``). A name or a photo
   locks no group. Whoever refers to a person locks them here as well, a donor for example before
   the books (``buchhaltung/donors.py``, #1259).
7. the counters of the account (``quotas/usage.py``)
8. the row of the account, with the change number of the card index and the books

Moving a group (``groups/accounts.py``) follows it as well. Do not take a lock of an earlier step
after one of a later step. A row that refers to a group or an account locks its key, too, wherever
it is written; that only bothers whoever deletes the group or the account, and whoever counts the
members or groups of an account against a limit (``quotas/usage.py``), which has to wait for them.

Whoever waited reads again what it loaded before: ``db.lock_row`` for a row that needs a lock of its
own, ``db.read_again`` where the lock of the group or the books is enough. Both answer 404 when the
row is gone.

Deleting an account (``groups/account_deletion.py``) needs groups, counters and accounts in full,
against such references as well. No order fits all of them, so it waits for one row at a time and
holds no other row meanwhile, only the lock of step 0. What goes along with the groups is locked
only by the cascade, after the groups: the entries of step 1, import jobs and loans. Whoever holds
one of those and then needs the group can still collide with the deletion.
"""

import uuid
from collections.abc import Callable, Collection

from sqlalchemy import Connection, event, inspect, select, update
from sqlalchemy.orm import Session

from tutti.models import Group, Loan


def next_change(connection: Connection, group_id: uuid.UUID) -> int | None:
    """Hands out the next change number of a group and locks its row until commit.

    :param connection: Connection of the flush.
    :param group_id: The group.
    :return: The number, ``None`` when the group is gone.
    """
    return connection.execute(
        update(Group)
        .where(Group.id == group_id)
        .values(change_seq=Group.change_seq + 1)
        .returning(Group.change_seq)
    ).scalar()


def lock_groups(session: Session, group_ids: Collection[uuid.UUID]) -> None:
    """Locks group rows until commit, as ``next_change`` will, but before anything else is written.

    Whoever writes an object first and raises the number afterwards can deadlock with a
    transaction that holds the group already and waits for the object. Groups are locked in a
    fixed order, so two callers with several groups cannot lock them crosswise.

    :param session: Session of the transaction; nothing is flushed.
    :param group_ids: The groups; none is fine.
    """
    if group_ids:
        lock_groups_on(session.connection(), group_ids)


def lock_groups_needed(
    session: Session,
    needed: Callable[[], set[uuid.UUID]],
    loans: Callable[[], set[uuid.UUID]] = set,
) -> set[uuid.UUID]:
    """Locks groups that follow from rows somebody else may change until the locks are there.

    The groups are read again once they are locked. When another one is needed by then, all are
    given back and locked anew together: adding it alone would break the order by id. The same
    goes for the loans, which come before the groups. Call it before the transaction locks or
    changes anything else, but after ``stay_in_account``: what was locked before the call stays
    locked when the groups are given back.

    :param session: Session of the transaction; pending changes are flushed.
    :param needed: Reads the groups from the database, not from objects loaded before.
    :param loans: Reads the loans of the memberships that may end, always after ``needed``.
    :return: The locked groups, empty when none is needed. Rows read before the call may be old.
    """
    wanted, loan_ids = needed(), loans()
    while wanted or loan_ids:
        # The locks taken in a savepoint are given back with it
        savepoint = session.begin_nested()
        _lock_loans(session, loan_ids)
        lock_groups(session, wanted)
        missing, new_loans = needed() - wanted, loans() - loan_ids
        if not missing and not new_loans:
            savepoint.commit()
            break
        savepoint.rollback()
        wanted, loan_ids = wanted | missing, loan_ids | new_loans
    return wanted


def _lock_loans(session: Session, loan_ids: Collection[uuid.UUID]) -> None:
    """Locks loans until commit, before the groups (#1221).

    :param session: Session of the transaction.
    :param loan_ids: The loans; none is fine.
    """
    if loan_ids:
        query = select(Loan.id).where(Loan.id.in_(loan_ids)).order_by(Loan.id)
        session.execute(query.with_for_update(key_share=True))


def loans_of_members(session: Session, membership_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Finds the loans that name a membership, for ``lock_groups_needed`` before it ends.

    Loans that came back count as well: the end of a membership empties the reference of all.

    :param session: Database session.
    :param membership_ids: The memberships.
    :return: Ids of the loans.
    """
    return set(
        session.scalars(select(Loan.id).where(Loan.recipient_membership_id.in_(membership_ids)))
    )


def lock_groups_on(connection: Connection, group_ids: Collection[uuid.UUID]) -> None:
    """Does the work of ``lock_groups`` for a mapper event, which only has the connection.

    :param connection: Connection of the transaction.
    :param group_ids: The groups.
    """
    connection.execute(
        select(Group.id)
        .where(Group.id.in_(group_ids))
        .order_by(Group.id)
        .with_for_update(key_share=True)
    ).all()


def lock_groups_before_flush(table_prefix: str) -> None:
    """Makes every flush lock the groups of a module's rows before it writes the first of them.

    Call it once per module, next to its mapper events. Also the tables without a change number
    count: their rows renumber another one, or carry the name of a member who leaves. Code that
    locks rows itself (``with_for_update``, bulk ``update()``), or reads something it decides on,
    calls ``lock_groups`` before it.

    :param table_prefix: What the names of the module's tables start with, e.g. ``planning_``; all
        of them have a ``group_id``.
    """

    @event.listens_for(Session, "before_flush")
    def lock_written(session: Session, flush_context, instances) -> None:  # noqa: ANN001
        """Locks the groups of the new, changed and deleted rows.

        :param session: Session being flushed.
        :param flush_context: Unused.
        :param instances: Unused.
        """
        written = (*session.new, *session.dirty, *session.deleted)
        groups = {obj.group_id for obj in written if obj.__tablename__.startswith(table_prefix)}
        lock_groups(session, groups - {None})


def has_changes(target: object) -> bool:
    """Tells whether a flushed object changed any of its columns.

    ``after_update`` also fires for objects that were only touched through a relationship.

    :param target: The object.
    :return: True when a column attribute has a net change.
    """
    state = inspect(target)
    return any(
        state.attrs[prop.key].history.has_changes()
        for prop in state.mapper.column_attrs
        if prop.key != "change_seq"
    )
