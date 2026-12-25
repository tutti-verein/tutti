# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offline sync of the books and the cash registers for the apps

Refs #706

Adds the floor of the change numbers of the books to ``accounts``, the table of what was deleted,
the change number of the cash registers and the ids an app chooses for expense claims, counts and
expenses it captured offline. Nothing is renumbered: the first sync of the books is always a full
one, and cash registers come with the same release as their sync, so no app missed one.

Revision ID: 0148
Revises: 0147
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0148"
down_revision: str | None = "0147"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DELETIONS = "accounting_sync_deletions"
# Table, columns and name of the constraint that keeps an id of an app unique
CLIENT_IDS = (
    ("accounting_expense_claims", "account_id", "uq_accounting_expense_claims_client_id"),
    ("planning_cash_counts", "register_id", "uq_planning_cash_counts_register_id_client_id"),
    ("planning_cash_expenses", "register_id", "uq_planning_cash_expenses_register_id_client_id"),
)


def upgrade() -> None:
    """Adds the columns, the indexes and the table."""
    op.add_column(
        "accounts",
        sa.Column("accounting_change_floor", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "planning_cash_registers",
        sa.Column("change_seq", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.create_index(
        "ix_planning_cash_registers_group_id_change_seq",
        "planning_cash_registers",
        ["group_id", "change_seq"],
    )
    for table, owner, name in CLIENT_IDS:
        op.add_column(table, sa.Column("client_id", sa.Uuid(), nullable=True))
        op.create_unique_constraint(name, table, [owner, "client_id"])
    op.create_table(
        DELETIONS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f(f"fk_{DELETIONS}_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{DELETIONS}")),
    )
    op.create_index(
        f"ix_{DELETIONS}_account_id_change_seq", DELETIONS, ["account_id", "change_seq"]
    )
    op.create_index(op.f(f"ix_{DELETIONS}_deleted_at"), DELETIONS, ["deleted_at"])


def downgrade() -> None:
    """Removes them again."""
    op.drop_table(DELETIONS)
    for table, _owner, name in reversed(CLIENT_IDS):
        op.drop_constraint(name, table, type_="unique")
        op.drop_column(table, "client_id")
    op.drop_index(
        "ix_planning_cash_registers_group_id_change_seq", table_name="planning_cash_registers"
    )
    op.drop_column("planning_cash_registers", "change_seq")
    op.drop_column("accounts", "accounting_change_floor")
