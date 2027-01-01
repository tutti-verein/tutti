# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the change log of the group (#1458) shows of an object: its name and its page.

An event only holds the id of its object. The module of a kind looks up the names of a whole page of
the log at once (``HistoryKind.find_objects``), so the number of queries does not grow with the
entries. What is gone is named after its own events (``name_in``), as far as they know a name.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from textwrap import shorten
from typing import TYPE_CHECKING, Any

from sqlalchemy import Select, select
from sqlalchemy.orm import InstrumentedAttribute, Session

if TYPE_CHECKING:
    from tutti.access import GroupContext
    from tutti.history.kinds import HistoryKind

# Longer names, e.g. the text of a decision, are cut; the list only has to tell what it was
NAME_LENGTH = 90
# Details of an event that name its object, the first one with text counts. The values are what the
# history of the object shows for the same event
NAME_KEYS = (
    "title",
    "name",
    "filename",
    "subject",
    "text",
    "office_name",
    "label",
    "person",
    "recipient",
    "number",
)


@dataclass(frozen=True)
class FoundObject:
    """An object of the log that still exists.

    :param name: Its name as the reader may see it.
    :param path: Its page below ``/g/{slug}``, starting with a slash; empty when it has none the
        reader may open.
    :param kind: The kind with the names of people this object may show (``history.people``),
        ``None`` for the kind as it is.
    """

    name: str
    path: str = ""
    kind: "HistoryKind | None" = None


type FoundObjects = dict[uuid.UUID, FoundObject]
type FindObjects = Callable[
    [Session, "GroupContext", "HistoryKind", Collection[uuid.UUID]], FoundObjects
]


def short_name(*parts: object) -> str:
    """Joins the parts of a name on one line of limited length.

    :param parts: Number and title or the like; empty ones are left out.
    :return: The name.
    """
    return shorten(" ".join(str(part) for part in parts if part), NAME_LENGTH, placeholder="…")


def name_in(data: Mapping[str, Any]) -> str:
    """Reads the name of an object from the details of one of its events.

    :param data: Stored details, an imported event may hold anything.
    :return: The name, empty without one.
    """
    values = (data.get(key) for key in NAME_KEYS)
    return short_name(
        next((value for value in values if isinstance(value, str) and value.strip()), "")
    )


def name_with(number_key: str) -> Callable[[Mapping[str, Any]], str]:
    """Makes a ``name_in`` for objects that carry a number in front of their name.

    :param number_key: Detail with the number.
    :return: Reads number and name, empty without a name.
    """

    def read(data: Mapping[str, Any]) -> str:
        """Reads number and name from the details of an event.

        :param data: Stored details.
        :return: The name.
        """
        name, number = name_in(data), data.get(number_key)
        return short_name(number if isinstance(number, str) and name != number else "", name)

    return read


def found_rows(db: Session, query: Select, path: str) -> FoundObjects:
    """Names the objects of a query.

    :param db: Database session.
    :param query: Selects the id of each object and the parts of its name.
    :param path: Page of an object with ``{}`` for its id, empty without one.
    :return: The objects by id.
    """
    return {
        object_id: FoundObject(short_name(*parts), path.format(object_id))
        for object_id, *parts in db.execute(query)
    }


def named_in_group(
    name: InstrumentedAttribute[Any], path: str, *, opens_with: str | None = None
) -> FindObjects:
    """Makes the ``find_objects`` of a kind whose table holds the group and the name.

    :param name: Column with the name.
    :param path: Page of an object with ``{}`` for its id.
    :param opens_with: Permission the page needs besides the one to read the history.
    :return: The function.
    """
    model = name.class_

    def find(
        db: Session, ctx: "GroupContext", kind: "HistoryKind", ids: Collection[uuid.UUID]
    ) -> FoundObjects:
        """Finds the objects of the group.

        :param db: Database session.
        :param ctx: Group context.
        :param kind: The kind.
        :param ids: Their ids.
        :return: The objects by id.
        """
        query = select(model.id, name).where(model.group_id == ctx.group.id, model.id.in_(ids))
        return found_rows(db, query, path if opens_with is None or ctx.can(opens_with) else "")

    return find
