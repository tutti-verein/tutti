# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add accounts above the groups

Revision ID: 0027
Revises: 0026
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATE_CHECK = "state IN ('active', 'read_only', 'deletion')"
EXPORT_STATE_CHECK = "state IN ('queued', 'running', 'done', 'failed')"


def upgrade() -> None:
    """Creates the account tables and hangs every existing group on an account "Standard"."""
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(STATE_CHECK, name=op.f("ck_accounts_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
    )
    op.create_table(
        "account_owners",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_owners_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_account_owners_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "user_id", name=op.f("pk_account_owners")),
    )
    op.create_table(
        "account_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("file_name", sa.String(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(EXPORT_STATE_CHECK, name=op.f("ck_account_exports_state")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_exports_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_account_exports_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_exports")),
    )

    op.add_column("groups", sa.Column("account_id", sa.Uuid(), nullable=True))
    op.execute(
        "INSERT INTO accounts (id, name, state, created_at) "
        "VALUES (gen_random_uuid(), 'Standard', 'active', now())"
    )
    op.execute("UPDATE groups SET account_id = (SELECT id FROM accounts LIMIT 1)")
    op.alter_column("groups", "account_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_groups_account_id_accounts"), "groups", "accounts", ["account_id"], ["id"]
    )


def downgrade() -> None:
    """Drops the accounts, groups lose their assignment, owners and exports are lost."""
    op.drop_constraint(op.f("fk_groups_account_id_accounts"), "groups", type_="foreignkey")
    op.drop_column("groups", "account_id")
    op.drop_table("account_exports")
    op.drop_table("account_owners")
    op.drop_table("accounts")
