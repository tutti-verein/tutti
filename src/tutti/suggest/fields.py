# SPDX-License-Identifier: AGPL-3.0-or-later
"""Description of a field with suggestions and the shared query for distinct values.

Imports nothing of the modules, so the module registry can use it.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.access import GroupContext

# At least this trigram similarity counts as a similar spelling ("Rundel" and "Rundl")
SIMILARITY = 0.3


@dataclass(frozen=True)
class Suggestion:
    """One existing value.

    :param value: The value as it is stored, this spelling is taken over.
    :param count: How many entries use it.
    """

    value: str
    count: int


@dataclass(frozen=True)
class SuggestField:
    """A field of a module whose input suggests existing values.

    :param key: Identifier in the URL, ``<module>.<field>`` (``noten.composer``).
    :param label: German name of the field.
    :param permission: Permission needed to get suggestions, usually the write permission of the
        module, because suggestions belong to forms.
    :param query: Returns the suggestions for a group context, the text typed so far and a limit.
    """

    key: str
    label: str
    permission: str
    query: Callable[[Session, GroupContext, str, int], list[Suggestion]]


def distinct_values(
    db: Session,
    column: InstrumentedAttribute[str | None],
    conditions: Sequence[ColumnElement[bool]],
    text: str,
    limit: int,
) -> list[Suggestion]:
    """Finds the distinct values of a column that match the text typed so far.

    Without text the most used values come first. With text, values containing it (ignoring case
    and accents) and values with a similar spelling match; those starting with it come first, then
    the more similar ones, then the more used ones, so variants of a name stand side by side.

    :param db: Database session.
    :param column: Text column to read, e.g. ``Piece.composer``.
    :param conditions: Conditions that limit the rows to those the user may see.
    :param text: Text typed so far, may be empty.
    :param limit: Most suggestions to return.
    :return: The suggestions.
    """
    count = func.count().label("uses")
    statement = (
        select(column, count)
        .where(*conditions, column.is_not(None), func.trim(column) != "")
        .group_by(column)
    )
    needle_text = text.strip()
    if not needle_text:
        statement = statement.order_by(count.desc(), column)
    else:
        normalized = func.f_unaccent(func.lower(column))
        needle = func.f_unaccent(func.lower(needle_text))
        position = func.strpos(normalized, needle)
        similarity = func.similarity(normalized, needle)
        statement = statement.where((position > 0) | (similarity >= SIMILARITY)).order_by(
            case((position == 1, 0), (position > 0, 1), else_=2),
            similarity.desc(),
            count.desc(),
            column,
        )
    return [Suggestion(value, uses) for value, uses in db.execute(statement.limit(limit))]
