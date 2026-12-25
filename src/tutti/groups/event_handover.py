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


def accounts_of(
    session: Session, model: type[Any], ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the accounts of objects, in one query for all the session does not know.

    :param session: Session being flushed, without autoflush.
    :param model: Class of the objects, with an ``account_id``.
    :param ids: Ids of the objects.
    :return: Account id by object id; an object that is gone is missing.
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
        object_id: account_id
        for object_id, row in known.items()
        if (account_id := row.__dict__.get("account_id")) is not None
    }
    if missing := wanted - found.keys():
        rows = session.execute(select(model.id, model.account_id).where(model.id.in_(missing)))
        found.update(rows.tuples().all())
    return found


def hand_over(
    session: Session, entries: Collection[tuple[ObjectEvent, uuid.UUID]], module_key: str
) -> None:
    """Gives events to a group of the club when theirs has just moved away.

    Call it once nobody can move the group any more.

    :param session: Session being flushed, without autoflush.
    :param entries: The new events, each with the account of its object.
    :param module_key: The module of the objects; a group that has it on comes first.
    """
    if not entries:
        return
    # The group in the session is as old as the request, the database knows better
    groups = select(Group.id, Group.account_id).where(
        Group.id.in_({entry.group_id for entry, _account in entries})
    )
    now = dict(session.execute(groups).tuples().all())
    heirs: dict[uuid.UUID, uuid.UUID | None] = {}
    for entry, account_id in entries:
        left = entry.group_id
        if now.get(left, account_id) == account_id:
            continue
        if left not in heirs:
            heirs[left] = remaining_group(session, account_id, left, module_key)
        if (heir := heirs[left]) is not None:
            entry.group_id = heir
