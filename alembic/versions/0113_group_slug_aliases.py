# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep the former slugs of renamed groups

Refs #830

Creates ``group_slug_aliases``: when a group changes its slug, the old one stays here so that
``/g/<old>/...`` can redirect and the name stays blocked for new groups. The table is new and
empty, so the upgrade takes no lock on existing tables. The downgrade drops it and loses the
recorded old slugs (old links stop working).

Revision ID: 0113
Revises: 0112
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0113"
down_revision: str | None = "0112"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``group_slug_aliases`` with a unique slug and an index on ``group_id``."""
    op.create_table(
        "group_slug_aliases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_group_slug_aliases_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_slug_aliases")),
        sa.UniqueConstraint("slug", name=op.f("uq_group_slug_aliases_slug")),
    )
    op.create_index(
        op.f("ix_group_slug_aliases_group_id"), "group_slug_aliases", ["group_id"], unique=False
    )


def downgrade() -> None:
    """Drops ``group_slug_aliases``; the recorded old slugs are lost."""
    op.drop_index(op.f("ix_group_slug_aliases_group_id"), table_name="group_slug_aliases")
    op.drop_table("group_slug_aliases")
