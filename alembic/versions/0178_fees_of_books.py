# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let fees, mandates and direct debits belong to a legal entity

A fee kind, a fee run and a charge name the books their money goes into, empty for those of the
club itself. A person can give a mandate to a further legal entity (``register_mandates``), which
has a creditor identifier and a bank account of its own (``register_creditors``). Each of them,
the club too, can say that honorary members pay it no fee (``honorary_exempt``, off at first).

Nothing that is there changes: all of it is about the club, and an instance of the version before
that writes during an update means the club, too.

Refs #1391, #1409

Revision ID: 0178
Revises: 0177
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0178"
down_revision: str | None = "0177"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OF_BOOKS = ("register_fee_kinds", "register_fee_runs", "register_fee_charges")
MANDATES, CREDITORS = "register_mandates", "register_creditors"
SETTINGS = "register_settings"


def _honorary_exempt() -> sa.Column:
    """Builds the column that says whether honorary members pay no fee.

    :return: The column, off for what is there.
    """
    return sa.Column(
        "honorary_exempt", sa.Boolean(), server_default=sa.text("false"), nullable=False
    )


def _of_further_books(table: str) -> tuple[sa.schema.SchemaItem, ...]:
    """Builds the columns and references of a row about further books.

    :param table: Name of the table.
    :return: Columns and constraints without the primary key.
    """
    return (
        sa.Column("books_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f(f"fk_{table}_account_id_accounts"),
            ondelete="CASCADE",
        ),
        # Both columns: never the books of another account
        sa.ForeignKeyConstraint(
            ["books_id", "account_id"],
            ["accounting_books.id", "accounting_books.account_id"],
            name=op.f(f"fk_{table}_books_id_accounting_books"),
            ondelete="CASCADE",
        ),
    )


def upgrade() -> None:
    """Adds the books to the fees and the tables of further legal entities."""
    for table in OF_BOOKS:
        op.add_column(table, sa.Column("accounting_books_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_accounting_books_id_accounting_books"),
            table,
            "accounting_books",
            ["accounting_books_id", "account_id"],
            ["id", "account_id"],
            ondelete="SET NULL (accounting_books_id)",
        )
        op.create_index(op.f(f"ix_{table}_accounting_books_id"), table, ["accounting_books_id"])

    op.create_table(
        MANDATES,
        sa.Column("person_id", sa.Uuid(), nullable=False),
        *_of_further_books(MANDATES),
        sa.Column("mandate_reference", sa.String(length=35), nullable=True),
        sa.Column("mandate_date", sa.Date(), nullable=True),
        sa.Column("mandate_first_used", sa.Date(), nullable=True),
        sa.Column("mandate_last_used", sa.Date(), nullable=True),
        sa.Column(
            "mandate_outdated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("last_mandate_reference", sa.String(length=35), nullable=True),
        sa.Column("last_mandate_date", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f(f"fk_{MANDATES}_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("person_id", "books_id", name=op.f(f"pk_{MANDATES}")),
        sa.UniqueConstraint("books_id", "mandate_reference", name=op.f(f"uq_{MANDATES}_reference")),
    )
    op.create_index(op.f(f"ix_{MANDATES}_account_id"), MANDATES, ["account_id"])

    op.create_table(
        CREDITORS,
        *_of_further_books(CREDITORS),
        sa.Column("creditor_id", sa.String(length=35), server_default="", nullable=False),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("account_holder", sa.String(length=100), server_default="", nullable=False),
        _honorary_exempt(),
        sa.PrimaryKeyConstraint("books_id", name=op.f(f"pk_{CREDITORS}")),
    )
    op.create_index(op.f(f"ix_{CREDITORS}_account_id"), CREDITORS, ["account_id"])
    op.add_column(SETTINGS, _honorary_exempt())


def downgrade() -> None:
    """Drops the tables and columns; the fees of further legal entities become those of the club."""
    op.drop_column(SETTINGS, "honorary_exempt")
    op.drop_table(CREDITORS)
    op.drop_table(MANDATES)
    for table in reversed(OF_BOOKS):
        op.drop_index(op.f(f"ix_{table}_accounting_books_id"), table_name=table)
        op.drop_constraint(
            op.f(f"fk_{table}_accounting_books_id_accounting_books"), table, type_="foreignkey"
        )
        op.drop_column(table, "accounting_books_id")
