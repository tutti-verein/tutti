# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the object_links table for short links (QR codes on printed labels)

Revision ID: 0037
Revises: 0036
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``object_links`` with a unique code and one link per object."""
    op.create_table(
        "object_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_object_links_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_links")),
        sa.UniqueConstraint("code", name=op.f("uq_object_links_code")),
        sa.UniqueConstraint("kind", "object_id", name="uq_object_links_object"),
    )
    op.create_index(op.f("ix_object_links_group_id"), "object_links", ["group_id"])


def downgrade() -> None:
    """Drops ``object_links``, issued codes are lost (printed labels stop working)."""
    op.drop_index(op.f("ix_object_links_group_id"), table_name="object_links")
    op.drop_table("object_links")
