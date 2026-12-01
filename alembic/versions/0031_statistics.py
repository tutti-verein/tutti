# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the daily statistics table, the download counter and the last day a member was seen

Revision ID: 0031
Revises: 0030
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``usage_daily`` and ``download_daily`` and adds ``memberships.last_seen_on``."""
    op.create_table(
        "usage_daily",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_usage_daily_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "group_id", "day", "metric", name=op.f("pk_usage_daily")
        ),
    )
    op.create_table(
        "download_daily",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("score_set_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_download_daily_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["score_set_id"],
            ["score_sets.id"],
            name=op.f("fk_download_daily_score_set_id_score_sets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "score_set_id", "day", name=op.f("pk_download_daily")),
    )
    op.create_index(
        "ix_usage_daily_group_id_metric_day", "usage_daily", ["group_id", "metric", "day"]
    )
    op.add_column("memberships", sa.Column("last_seen_on", sa.Date(), nullable=True))


def downgrade() -> None:
    """Drops the statistics, their history is lost."""
    op.drop_column("memberships", "last_seen_on")
    op.drop_index("ix_usage_daily_group_id_metric_day", table_name="usage_daily")
    op.drop_table("download_daily")
    op.drop_table("usage_daily")
