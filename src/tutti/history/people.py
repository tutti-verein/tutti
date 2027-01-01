# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which names of people the history pages show (#1258, #1265).

An event holds the name of a person and no id, and it never changes. The page therefore shows a
name only as long as the person is a member of the group or still entered in the object itself,
otherwise the history would keep naming people who left.
"""

import uuid
from collections.abc import Callable, Collection

from sqlalchemy import Select, select, union
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import Membership, User


def known_people(db: Session, group_id: uuid.UUID, *entered: Select) -> frozenset[str]:
    """Loads the names the history of an object may show.

    :param db: Database session.
    :param group_id: Group whose members count.
    :param entered: Queries for the names entered in the object, one column each.
    :return: The names as they are now.
    """
    members = (
        select(User.display_name)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group_id)
    )
    return frozenset(name for name in db.scalars(union(members, *entered)) if name)


def people_by_object(
    db: Session, group_id: uuid.UUID, object_ids: Collection[uuid.UUID], *entered: Select
) -> dict[uuid.UUID, frozenset[str]]:
    """Does the same as ``known_people`` for many objects with two queries (#1458).

    :param db: Database session.
    :param group_id: Group whose members count.
    :param object_ids: The objects.
    :param entered: Queries for the names entered in the objects, two columns each: the id of the
        object and the name.
    :return: The names by the id of the object.
    """
    members = known_people(db, group_id)
    names: dict[uuid.UUID, set[str]] = {object_id: set() for object_id in object_ids}
    if names:
        for object_id, name in db.execute(union(*entered)).tuples():
            if name:
                names[object_id].add(name)
    return {object_id: members | found for object_id, found in names.items()}


def person_words(people: Collection[str]) -> Callable[[object], str]:
    """Makes the words of a person.

    People are compared by name. Known limit: a member who was renamed since counts as no longer
    entered under the former name, and a former person shows when somebody entered has the same
    name.

    :param people: Names the reader may see.
    :return: The name of somebody known, else that the person is no longer entered.
    """
    return lambda value: (
        # An imported event may hold a list or an object here, which no set can look up
        value if isinstance(value, str) and value in people else _("nicht mehr eingetragene Person")
    )
