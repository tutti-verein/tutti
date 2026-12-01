# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add quota profiles, usage counters and bookings

Revision ID: 0030
Revises: 0029
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the quota tables and seeds the storage counter from the files that exist."""
    op.create_table(
        "quota_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("max_storage_bytes", sa.BigInteger(), nullable=True),
        sa.Column("max_members", sa.Integer(), nullable=True),
        sa.Column("max_groups", sa.Integer(), nullable=True),
        sa.Column("max_import_pages_month", sa.Integer(), nullable=True),
        sa.Column("max_vision_pages_month", sa.Integer(), nullable=True),
        sa.Column("modules", postgresql.ARRAY(sa.String()), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quota_profiles")),
        sa.UniqueConstraint("name", name=op.f("uq_quota_profiles_name")),
    )
    op.add_column("accounts", sa.Column("quota_profile_id", sa.Uuid(), nullable=True))
    op.add_column(
        "accounts",
        sa.Column("quota_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_accounts_quota_profile_id_quota_profiles"),
        "accounts",
        "quota_profiles",
        ["quota_profile_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "account_usage",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("metric", sa.String(length=24), nullable=False),
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_usage_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "metric", "period", name=op.f("pk_account_usage")),
    )
    op.create_table(
        "usage_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("metric", sa.String(length=24), nullable=False),
        sa.Column("delta", sa.BigInteger(), nullable=False),
        sa.Column("ref", sa.String(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_usage_events_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_usage_events_group_id_groups"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_events")),
    )
    op.create_index("ix_usage_events_account_id_at", "usage_events", ["account_id", "at"])
    # The counters start with what exists; the nightly reconciliation keeps them right
    op.execute(
        "INSERT INTO account_usage (account_id, metric, period, value, updated_at) "
        "SELECT g.account_id, 'storage', DATE '1970-01-01', "
        "COALESCE(SUM(f.size_bytes), 0), now() "
        "FROM groups g LEFT JOIN score_sets s ON s.group_id = g.id "
        "LEFT JOIN score_files f ON f.score_set_id = s.id GROUP BY g.account_id"
    )


def downgrade() -> None:
    """Drops the quota tables; the limits and counters are lost."""
    op.drop_index("ix_usage_events_account_id_at", table_name="usage_events")
    op.drop_table("usage_events")
    op.drop_table("account_usage")
    op.drop_constraint(
        op.f("fk_accounts_quota_profile_id_quota_profiles"), "accounts", type_="foreignkey"
    )
    op.drop_column("accounts", "quota_overrides")
    op.drop_column("accounts", "quota_profile_id")
    op.drop_table("quota_profiles")
