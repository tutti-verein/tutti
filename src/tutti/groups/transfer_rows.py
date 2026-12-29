# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the rows of a module that travels as whole tables in the account export (#706, #1042).

The bookkeeping and the member records write every table as columns and rows into a file of their
own instead of describing each object. The archive is untrusted, so every value is read by the type
of its column here; where a reference may lead is up to the module.
"""

import uuid
from collections.abc import Iterator, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Integer,
    Numeric,
    String,
    Uuid,
)

# Rows of one statement
BATCH = 500
# Whoever counts months or days from an imported date shall not run out of the calendar
YEARS = range(1900, 2201)


# Kind of the books of a further legal entity in the ``objects`` of an import (#1391)
BOOKS_KIND = "accounting.books"


def target_of(column: Column[Any]) -> str:
    """Names the table a column refers to.

    :param column: The column.
    :return: Name of the table, empty for a plain value.
    """
    return next((key.column.table.name for key in column.foreign_keys), "")


def _has_nul(value: Any) -> bool:
    """Looks for the NUL character, Postgres takes none in JSON either.

    :param value: A JSON value.
    :return: Whether a text or key in it has one.
    """
    if isinstance(value, str):
        return "\0" in value
    if isinstance(value, dict):
        return any(_has_nul(key) or _has_nul(each) for key, each in value.items())
    return isinstance(value, list) and any(_has_nul(each) for each in value)


def read_value(column: Column[Any], raw: Any, years: range = YEARS) -> Any:
    """Reads a value of the file by the type of its column.

    :param column: The column.
    :param raw: The value.
    :param years: Years a date may have.
    :return: The value for the database.
    :raises ValueError: For one that does not fit.
    """
    kind = column.type
    if raw is None:
        return None
    if isinstance(kind, ARRAY):
        if not isinstance(raw, list) or any(each is None for each in raw):
            raise ValueError(column.name)
        return [read_value(Column(column.name, kind.item_type), each, years) for each in raw]
    if isinstance(kind, Boolean):
        if not isinstance(raw, bool):
            raise ValueError(column.name)
        return raw
    if isinstance(kind, Integer):
        if type(raw) is not int:
            raise ValueError(column.name)
        return raw
    if isinstance(kind, JSON):
        if _has_nul(raw):
            raise ValueError(column.name)
        return raw
    if not isinstance(raw, str) or "\0" in raw:
        raise ValueError(column.name)
    if isinstance(kind, Enum):
        assert kind.enum_class is not None
        return kind.enum_class(raw)
    if isinstance(kind, Uuid):
        return uuid.UUID(raw)
    if isinstance(kind, Numeric):
        number = Decimal(raw)
        if not number.is_finite() or number != round(number, kind.scale or 0):
            raise ValueError(column.name)
        return number
    if isinstance(kind, DateTime):
        moment = datetime.fromisoformat(raw)
        if moment.tzinfo is None or moment.year not in years:
            raise ValueError(column.name)
        return moment
    if isinstance(kind, Date):
        day = date.fromisoformat(raw)
        if day.year not in years:
            raise ValueError(column.name)
        return day
    if isinstance(kind, String):
        if kind.length is not None and len(raw) > kind.length:
            raise ValueError(column.name)
        return raw
    raise ValueError(column.name)


def batches(rows: Sequence[Any]) -> Iterator[Sequence[Any]]:
    """Splits rows for the statements.

    :param rows: The rows.
    :return: Parts of at most ``BATCH``.
    """
    for start in range(0, len(rows), BATCH):
        yield rows[start : start + BATCH]
