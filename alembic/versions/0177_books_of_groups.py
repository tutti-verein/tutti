# SPDX-License-Identifier: AGPL-3.0-or-later
"""Assign groups to books and let every set of books have a leading group

A group belongs to the main books of its account unless it names others. The leading group of a
module is one per set of books instead of one per account. Nothing changes for the rows that are
there: all of them are about the main books.

``account_module_groups`` keeps ``account_id``. Instances of the version before go on naming only
the account during an update, the trigger of 0176 derives the books.

Refs #1389

Revision ID: 0177
Revises: 0176
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0177"
down_revision: str | None = "0176"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEAD = "account_module_groups"


def _keep_leading_group(books: str) -> None:
    """Defines the trigger function that keeps the leading group of books with entries.

    It is the one of 0176 but for the join.

    :param books: Condition that finds the books of the row ``lead_row``.
    """
    op.execute(f"""
    CREATE OR REPLACE FUNCTION accounting_keep_leading_group() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT tutti_retention_lifted() AND EXISTS (
            SELECT 1 FROM account_module_groups lead_row
            JOIN accounting_books books ON {books}
            JOIN accounting_entries entry ON entry.books_id = books.id
            WHERE lead_row.group_id = OLD.id AND lead_row.module_key = 'buchhaltung'
                AND entry.status = 'booked'
        ) THEN
            RAISE EXCEPTION 'The group leads the books of its club and cannot be deleted'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END
    $$
    """)


def upgrade() -> None:
    """Adds the books to the groups and to the leading groups."""
    op.create_unique_constraint(
        op.f("uq_accounting_books_id"), "accounting_books", ["id", "account_id"]
    )
    op.add_column("groups", sa.Column("accounting_books_id", sa.Uuid(), nullable=True))
    # Both columns: a group never points to the books of another account
    op.create_foreign_key(
        op.f("fk_groups_accounting_books_id_accounting_books"),
        "groups",
        "accounting_books",
        ["accounting_books_id", "account_id"],
        ["id", "account_id"],
        ondelete="SET NULL (accounting_books_id)",
    )
    op.create_index(op.f("ix_groups_accounting_books_id"), "groups", ["accounting_books_id"])

    op.add_column(LEAD, sa.Column("books_id", sa.Uuid(), nullable=True))
    op.execute(f"UPDATE {LEAD} SET books_id = account_id")
    op.alter_column(LEAD, "books_id", nullable=False)
    op.create_foreign_key(
        op.f(f"fk_{LEAD}_books_id_accounting_books"),
        LEAD,
        "accounting_books",
        ["books_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(op.f(f"pk_{LEAD}"), LEAD, type_="primary")
    op.create_primary_key(op.f(f"pk_{LEAD}"), LEAD, ["books_id", "module_key"])
    op.create_index(op.f(f"ix_{LEAD}_account_id"), LEAD, ["account_id"])
    op.execute(
        f"CREATE TRIGGER {LEAD}_books BEFORE INSERT ON {LEAD} FOR EACH ROW "
        "EXECUTE FUNCTION accounting_fill_books()"
    )
    _keep_leading_group("books.id = lead_row.books_id")


def downgrade() -> None:
    """Goes back to one leading group per account.

    :raises RuntimeError: When a group belongs to further books or leads some.
    """
    further = op.get_bind().scalar(
        sa.text(
            "SELECT (SELECT count(*) FROM groups WHERE accounting_books_id <> account_id) "
            f"+ (SELECT count(*) FROM {LEAD} WHERE books_id <> account_id)"
        )
    )
    if further:
        raise RuntimeError(f"{further} groups with books besides the main ones, move them first")
    _keep_leading_group("books.account_id = lead_row.account_id")
    op.execute(f"DROP TRIGGER {LEAD}_books ON {LEAD}")
    op.drop_index(op.f(f"ix_{LEAD}_account_id"), table_name=LEAD)
    op.drop_constraint(op.f(f"pk_{LEAD}"), LEAD, type_="primary")
    op.create_primary_key(op.f(f"pk_{LEAD}"), LEAD, ["account_id", "module_key"])
    op.drop_column(LEAD, "books_id")
    op.drop_column("groups", "accounting_books_id")
    op.drop_constraint(op.f("uq_accounting_books_id"), "accounting_books", type_="unique")
