# SPDX-License-Identifier: AGPL-3.0-or-later
"""Access links of the card index and the source of a membership

Refs #713

Creates ``register_access_links`` (personal single-use links that let a person link their login
to their record; only the hash of the token is stored) and adds ``memberships.source``
(``manual`` or ``register``), so the sync of the card index only touches the memberships it made
itself. Every existing membership is ``manual``.

Revision ID: 0123
Revises: 0122
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0123"
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the column ``memberships.source`` and the table of the access links."""
    op.add_column(
        "memberships",
        sa.Column("source", sa.String(length=16), server_default="manual", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_memberships_source"), "memberships", "source IN ('manual', 'register')"
    )
    op.create_table(
        "register_access_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_id", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_access_links_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_access_links_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_register_access_links_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["used_by_id"],
            ["users.id"],
            name=op.f("fk_register_access_links_used_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_access_links")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_register_access_links_token_hash")),
    )
    op.create_index(
        op.f("ix_register_access_links_account_id"), "register_access_links", ["account_id"]
    )
    op.create_index(
        op.f("ix_register_access_links_person_id"), "register_access_links", ["person_id"]
    )


def downgrade() -> None:
    """Drops the table of the access links and the column ``memberships.source``."""
    op.drop_table("register_access_links")
    op.drop_constraint(op.f("ck_memberships_source"), "memberships", type_="check")
    op.drop_column("memberships", "source")
