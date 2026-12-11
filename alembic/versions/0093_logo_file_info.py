# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember name, time and uploader of the group logo

Refs #743

Revision ID: 0093
Revises: 0092
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0093"
down_revision: str | None = "0092"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``groups.logo_original_name``, ``logo_uploaded_at`` and ``logo_uploaded_by_id``.

    All three are nullable; logos uploaded before keep ``NULL`` (the settings then show only what
    the file itself tells). The uploader is deleted from the column when the user is deleted.
    Adding nullable columns without default only changes the catalog, the table is locked for a
    moment at most.
    """
    op.add_column("groups", sa.Column("logo_original_name", sa.String(length=255), nullable=True))
    op.add_column(
        "groups", sa.Column("logo_uploaded_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("groups", sa.Column("logo_uploaded_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_groups_logo_uploaded_by_id_users",
        "groups",
        "users",
        ["logo_uploaded_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops the three logo columns; name, time and uploader of the current logo are lost."""
    op.drop_constraint("fk_groups_logo_uploaded_by_id_users", "groups", type_="foreignkey")
    op.drop_column("groups", "logo_uploaded_by_id")
    op.drop_column("groups", "logo_uploaded_at")
    op.drop_column("groups", "logo_original_name")
