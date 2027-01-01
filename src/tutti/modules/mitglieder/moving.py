# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a change of the card index locks, and a group that moves to another account (#1100).

The card index belongs to the account. Whoever changes it holds the groups of the account in place
(``stay_in_account``) before the first row is written, and then all people the flush numbers, in
the order of their ids (#1227). A ``before_flush`` listener does that, as changes come from many
places. Whoever changes people in several flushes locks them together before. When the change had
to wait for a move, the group of its request may be gone: the event of the person then goes to a
group that stayed, like the older ones the move handed over. Importing this module registers the
listener.
"""

import uuid
from collections.abc import Callable

from sqlalchemy import event
from sqlalchemy.orm import Session

from tutti.change_seq import has_changes
from tutti.groups.account_lock import has_moved, stay_in_account
from tutti.groups.accounts import remaining_group
from tutti.groups.event_handover import hand_over, owners_of
from tutti.models import (
    Group,
    ObjectEvent,
    RegisterField,
    RegisterPerson,
    RegisterRelation,
    RegisterValue,
    User,
)
from tutti.modules.mitglieder.access import MODULE_KEY
from tutti.modules.mitglieder.events import (
    SHEET_PARTS,
    holders,
    lock_people,
    shown_with_picture,
    wards,
)
from tutti.modules.mitglieder.history import PERSON_KIND


def group_of_club(db: Session, account_id: uuid.UUID, group: Group) -> Group | None:
    """Gives the group of a request, or the one that takes over when it has just moved away.

    For what a request writes next to the event of a person; call it after ``stay_in_account``.

    :param db: Database session.
    :param account_id: The club.
    :param group: Group of the request, one of the club when it was loaded.
    :return: The group to write to, ``None`` when the club has no other one.
    """
    if not has_moved(db, group, account_id):
        return group
    heir = remaining_group(db, account_id, group.id, MODULE_KEY)
    return db.get(Group, heir) if heir is not None else None


def lock_people_found(
    session: Session, find: Callable[[], set[uuid.UUID]], *, deleting: bool = False
) -> None:
    """Locks the people a query finds until commit, together and by id.

    They are looked for again after the wait: somebody may have joined them meanwhile. Then all are
    given back and locked anew.

    :param session: Session of the transaction, nothing is flushed; the advisory lock of the
        account is there already.
    :param find: Reads the ids of the people from the database.
    :param deleting: Some of them are about to be deleted, which takes a stronger lock.
    """
    connection = session.connection()
    people = find()
    while people:
        # A savepoint of the connection: one of the session would flush
        savepoint = connection.begin_nested()
        lock_people(session, people, deleting=deleting)
        missing = find() - people
        if not missing:
            savepoint.commit()
            return
        savepoint.rollback()
        people |= missing


def _numbered_people(session: Session) -> set[uuid.UUID]:
    """Finds the stored people that get a new change number in this flush (``events``).

    Of a relation both people, as the row refers to both and either may be about to be deleted.

    :param session: Session being flushed.
    :return: Their ids.
    """
    found: set[uuid.UUID | None] = set()
    changed = [row for row in session.dirty if has_changes(row)]
    for row in (*session.new, *changed, *session.deleted):
        if isinstance(row, RegisterPerson):
            found.add(row.id)
        elif isinstance(row, SHEET_PARTS):
            found.add(row.person_id)
        elif isinstance(row, RegisterRelation):
            found |= {row.person_a_id, row.person_b_id}
    for row in (*changed, *session.deleted):
        if isinstance(row, RegisterValue | RegisterField):
            found |= holders(session.connection(), row)
        elif isinstance(row, User):
            found.update(shown_with_picture(session.connection(), row))
    for row in session.deleted:
        if isinstance(row, RegisterPerson):
            found |= wards(session.connection(), row.id)
    return found - {None}


@event.listens_for(Session, "before_flush")
def hold_groups(session: Session, flush_context: object, instances: object) -> None:
    """Locks before the flush writes anything, and gives events of people to a group of the club.

    Asks again in every flush: a savepoint that is taken back frees its locks.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    accounts = set()
    people = set()
    for row in (*session.new, *session.dirty, *session.deleted):
        if isinstance(row, RegisterPerson | RegisterValue | RegisterField | RegisterRelation):
            accounts.add(row.account_id)
        elif isinstance(row, SHEET_PARTS):
            people.add(row.person_id)
    with session.no_autoflush:
        for row in session.dirty:
            if isinstance(row, User):
                people.update(shown_with_picture(session.connection(), row))
    entries = [
        row for row in session.new if isinstance(row, ObjectEvent) and row.kind == PERSON_KIND
    ]
    people.update(entry.object_id for entry in entries)
    with session.no_autoflush:
        account_of = owners_of(session, RegisterPerson, people - {None})
        for account_id in sorted((accounts | set(account_of.values())) - {None}):
            stay_in_account(session, account_id)
        lock_people_found(
            session,
            lambda: _numbered_people(session),
            deleting=any(isinstance(row, RegisterPerson) for row in session.deleted),
        )
        known = [(row, account_of[row.object_id]) for row in entries if row.object_id in account_of]
        hand_over(session, known, MODULE_KEY)
