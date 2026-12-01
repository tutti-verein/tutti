# SPDX-License-Identifier: AGPL-3.0-or-later
"""Declarative base with a fixed naming convention and shared column helpers.

The naming convention keeps constraint names stable, so Alembic migrations can refer
to them by name.
"""

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import Enum, MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utc_now() -> datetime:
    """Returns the current time in UTC, used as column default.

    :return: Timezone-aware timestamp.
    """
    return datetime.now(UTC)


def string_enum(enum_class: type[StrEnum]) -> Enum:
    """Stores the enum value as plain text; the migration adds a CHECK constraint.

    :param enum_class: String enum whose values are stored.
    :return: Column type for ``mapped_column``.
    """
    return Enum(
        enum_class,
        native_enum=False,
        length=16,
        values_callable=lambda members: [member.value for member in members],
    )


class Base(DeclarativeBase):
    """Base class of all models, carrying the shared metadata."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
