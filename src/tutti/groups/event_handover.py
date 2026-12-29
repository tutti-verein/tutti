# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hands new history events of an account to a group that is still in it (#1100, #1204).

An event hangs on a group. The history of what belongs to the account, like the books or the card
index, stays with the club when that group leaves it (``move_group``). A request that had to wait
for such a move still names the group it began with, so its events change hands as well.
"""

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from tutti.groups.accounts import remaining_group
from tutti.models import Group, ObjectEvent


def owners_of(
    session: Session, model: type[Any], ids: Collection[uuid.UUID], owner: str = "account_id"
) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the accounts or books of objects, in one query for all the session does not know.

    :param session: Session being flushed, without autoflush.
    :param model: Class of the objects.
    :param ids: Ids of the objects.
    :param owner: Column with what the objects belong to, ``books_id`` for those of the books.
    :return: Id of the owner by object id; an object that is gone is missing.
    """
    if not ids:
        return {}
    wanted = set(ids)
    known = {row.id: row for row in session.new if isinstance(row, model) and row.id in wanted}
    for object_id in wanted - known.keys():
        if (row := session.identity_map.get(identity_key(model, object_id))) is not None:
            known[object_id] = row
    # Past the attribute: that would read every expired object again, one by one
    found = {
        object_id: owner_id
        for object_id, row in known.items()
        if (owner_id := row.__dict__.get(owner)) is not None
    }
    if missing := wanted - found.keys():
        rows = session.execute(select(model.id, getattr(model, owner)).where(model.id.in_(missing)))
        found.update(rows.tuples().all())
    return found


def hand_over(
    session: Session,
    entries: Collection[tuple[ObjectEvent, uuid.UUID]],
    module_key: str,
    *,
    of_books: bool = False,
) -> None:
    """Gives events to a group of the club when theirs has just moved away.

    Call it once nobody can move the group any more.

    :param session: Session being flushed, without autoflush.
    :param entries: The new events, each with the account of its object, or with its books.
    :param module_key: The module of the objects; a group that has it on comes first.
    :param of_books: The objects belong to books, not to the whole account.
    """
    if not entries:
        return
    # The group in the session is as old as the request, the database knows better
    owner = Group.books_id if of_books else Group.account_id
    groups = select(Group.id, owner).where(
        Group.id.in_({entry.group_id for entry, _owner in entries})
    )
    now = dict(session.execute(groups).tuples().all())
    heirs: dict[uuid.UUID, uuid.UUID | None] = {}
    for entry, owner_id in entries:
        left = entry.group_id
        if now.get(left, owner_id) == owner_id:
            continue
        if left not in heirs:
            heirs[left] = remaining_group(session, owner_id, left, module_key, of_books=of_books)
        if (heir := heirs[left]) is not None:
            entry.group_id = heir
