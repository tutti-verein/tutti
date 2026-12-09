# SPDX-License-Identifier: AGPL-3.0-or-later
"""Store the detail of role log entries as language-neutral data

Refs #586

Revision ID: 0090
Revises: 0089
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0090"
down_revision: str | None = "0089"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``role_audit_log.detail_data`` (JSONB, nullable).

    Existing entries keep their German ``detail`` text and get no data; the page falls back to
    the text for them. No data is moved. Adding a nullable column without default only changes
    the catalog, so the table is locked for a moment at most.
    """
    op.add_column(
        "role_audit_log",
        sa.Column("detail_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Drops ``role_audit_log.detail_data``; the data of entries written since is lost.

    The ``detail`` text of those entries is empty or missing, so they show less after a downgrade.
    """
    op.drop_column("role_audit_log", "detail_data")
