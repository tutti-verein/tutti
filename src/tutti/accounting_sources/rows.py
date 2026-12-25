# SPDX-License-Identifier: AGPL-3.0-or-later
"""Looks at the rows of a flush for the sources of the modules (#697)."""

from collections.abc import Iterable

from sqlalchemy import inspect
from sqlalchemy.orm import Session


def is_new(row: object) -> bool:
    """Tells whether a flush inserts a row; asking ``session.new`` builds that set every time.

    :param row: A row of the session.
    :return: Whether the database does not have it yet.
    """
    return inspect(row).pending


def matters(session: Session, row: object, names: Iterable[str]) -> bool:
    """Tells whether a flush changes something of a row the books need to know.

    :param session: Session being flushed.
    :param row: A new, changed or deleted row.
    :param names: Attributes that matter.
    :return: ``True`` for a new or deleted row and for a change of one of the attributes.
    """
    if is_new(row) or row in session.deleted:
        return True
    attributes = inspect(row).attrs
    return any(attributes[name].history.has_changes() for name in names)


def values_around(row: object, name: str) -> set[object]:
    """Reads the value of an attribute before and after a flush.

    :param row: The row.
    :param name: Name of the attribute.
    :return: Both values, one when it did not change; ``None`` is left out.
    """
    history = inspect(row).attrs[name].history
    return {value for value in history.sum() if value is not None}
