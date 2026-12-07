# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the closing day to planning projects (#443)

Adds ``planning_projects.closed_on`` and the CHECK ``closed_on_status`` that ties it to the statuses
``done`` and ``cancelled``. Existing finished or cancelled projects get the day of their last change
(``updated_at``, or ``created_at`` if that is empty) before the CHECK is added.

Revision ID: 0073
Revises: 0072
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0073"
down_revision: str | None = "0072"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``closed_on``, fills it for finished and cancelled projects, then adds the CHECK."""
    op.add_column("planning_projects", sa.Column("closed_on", sa.Date(), nullable=True))
    op.execute(
        "UPDATE planning_projects "
        "SET closed_on = COALESCE(updated_at, created_at)::date "
        "WHERE status IN ('done', 'cancelled')"
    )
    op.create_check_constraint(
        op.f("ck_planning_projects_closed_on_status"),
        "planning_projects",
        "(closed_on IS NOT NULL) = (status IN ('done', 'cancelled'))",
    )


def downgrade() -> None:
    """Drops the CHECK and the column. The closing days are lost."""
    op.drop_constraint(
        op.f("ck_planning_projects_closed_on_status"), "planning_projects", type_="check"
    )
    op.drop_column("planning_projects", "closed_on")
