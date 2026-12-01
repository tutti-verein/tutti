# SPDX-License-Identifier: AGPL-3.0-or-later
"""Change numbers per group for the offline sync of the native app.

Every module whose objects the app keeps offline gives a changed row the next number of
``groups.change_seq``. Raising it locks the group row until the transaction ends, so a reader never
sees number 7 before number 6 is committed and a cursor cannot skip a change. The mapper events
that call this live in the modules (``modules/noten/sync/events.py``,
``modules/inventar/events.py``).
"""

import uuid

from sqlalchemy import Connection, inspect, update

from tutti.models import Group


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
