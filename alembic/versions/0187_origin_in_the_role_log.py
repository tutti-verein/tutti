# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the origin to the log of the roles

The change log of the group shows the entries of the role log among the others (#1458), so they tell
as well where a change was made (web, app, assistant). Older entries stay without it.

Refs #1458

Revision ID: 0187
Revises: 0186
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0187"
down_revision: str | None = "0186"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "role_audit_log"
ORIGINS = ("web", "app", "assistant")


def upgrade() -> None:
    """Adds the column."""
    op.add_column(TABLE, sa.Column("origin", sa.String(length=16), nullable=True))
    values = ", ".join(f"'{origin}'" for origin in ORIGINS)
    op.create_check_constraint(
        op.f("ck_role_audit_log_origin"), TABLE, f"origin IS NULL OR origin IN ({values})"
    )


def downgrade() -> None:
    """Takes the column away; the origins of the entries are lost."""
    op.drop_constraint(op.f("ck_role_audit_log_origin"), TABLE, type_="check")
    op.drop_column(TABLE, "origin")
