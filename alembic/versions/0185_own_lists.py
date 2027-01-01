# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a club make lists of its own

A list stores which people (the filters), in which order and with which columns, never the people
themselves. Deleting a value, a custom field or an instrument leaves the list behind with the name
of what is gone, so it can say what is missing.

Refs #1439

Revision ID: 0185
Revises: 0184
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0185"
down_revision: str | None = "0184"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LISTS = "register_own_lists"
COLUMNS = "register_own_list_columns"
KINDS = (
    "number",
    "name",
    "first_name",
    "last_name",
    "street",
    "postal_code",
    "city",
    "birthday",
    "age",
    "mobile",
    "phone",
    "email",
    "status",
    "areas",
    "functions",
    "instruments",
    "joined",
    "member_years",
    "field",
    "blank",
)
GROUPINGS = ("area", "status", "function", "instrument", "city")


def _listed(values: Sequence[str]) -> str:
    """Writes values for an ``IN`` of a check.

    :param values: The values.
    :return: The values in quotes, separated by commas.
    """
    return ", ".join(f"'{value}'" for value in values)


def _text(name: str, length: int, default: str = "") -> sa.Column:
    """Builds a text column that is never empty of a value.

    :param name: Name of the column.
    :param length: Longest text.
    :param default: The value of a row that names none.
    :return: The column.
    """
    return sa.Column(name, sa.String(length=length), server_default=default, nullable=False)


def _flag(name: str) -> sa.Column:
    """Builds a switch that is off by default.

    :param name: Name of the column.
    :return: The column.
    """
    return sa.Column(name, sa.Boolean(), server_default=sa.text("false"), nullable=False)


def _reference(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    """Builds a foreign key with the name of the convention.

    :param table: The table.
    :param column: The column.
    :param target: The table it refers to, by its ``id``.
    :param ondelete: What happens when the row there is deleted.
    :return: The constraint.
    """
    return sa.ForeignKeyConstraint(
        [column],
        [f"{target}.id"],
        name=op.f(f"fk_{table}_{column}_{target}"),
        ondelete=ondelete,
    )


def upgrade() -> None:
    """Adds the lists and their columns."""
    op.create_table(
        LISTS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        _text("description", 500),
        _text("query", 200),
        sa.Column("status_id", sa.Uuid(), nullable=True),
        _text("status_name", 120),
        sa.Column("area_id", sa.Uuid(), nullable=True),
        _text("area_name", 120),
        sa.Column("function_id", sa.Uuid(), nullable=True),
        _text("function_name", 120),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        _text("instrument_name", 120),
        sa.Column("field_id", sa.Uuid(), nullable=True),
        _text("field_name", 120),
        _text("field_value", 500),
        _flag("unguarded"),
        _text("incomplete", 16),
        _flag("former"),
        sa.Column("age_from", sa.Integer(), nullable=True),
        sa.Column("age_to", sa.Integer(), nullable=True),
        sa.Column("birth_month", sa.Integer(), nullable=True),
        _text("sort", 16, "name"),
        sa.Column("group_by", sa.String(length=16), nullable=True),
        _flag("landscape"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "birth_month IS NULL OR birth_month BETWEEN 1 AND 12",
            name=op.f(f"ck_{LISTS}_birth_month"),
        ),
        sa.CheckConstraint(
            "incomplete IN ('', 'any', 'contacts', 'mandate')", name=op.f(f"ck_{LISTS}_incomplete")
        ),
        sa.CheckConstraint(
            f"group_by IN ({_listed(GROUPINGS)})", name=op.f(f"ck_{LISTS}_group_by")
        ),
        _reference(LISTS, "account_id", "accounts", "CASCADE"),
        _reference(LISTS, "status_id", "register_values", "SET NULL"),
        _reference(LISTS, "area_id", "register_values", "SET NULL"),
        _reference(LISTS, "function_id", "register_values", "SET NULL"),
        _reference(LISTS, "instrument_id", "instruments", "SET NULL"),
        _reference(LISTS, "field_id", "register_fields", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{LISTS}")),
    )
    op.create_index(
        "uq_register_own_lists_account_name",
        LISTS,
        ["account_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_table(
        COLUMNS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("list_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("field_id", sa.Uuid(), nullable=True),
        _text("label", 120),
        sa.CheckConstraint(f"kind IN ({_listed(KINDS)})", name=op.f(f"ck_{COLUMNS}_kind")),
        _reference(COLUMNS, "account_id", "accounts", "CASCADE"),
        _reference(COLUMNS, "list_id", LISTS, "CASCADE"),
        _reference(COLUMNS, "field_id", "register_fields", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{COLUMNS}")),
    )
    for column in ("account_id", "list_id"):
        op.create_index(op.f(f"ix_{COLUMNS}_{column}"), COLUMNS, [column])


def downgrade() -> None:
    """Drops the lists the clubs made."""
    op.drop_table(COLUMNS)
    op.drop_table(LISTS)
