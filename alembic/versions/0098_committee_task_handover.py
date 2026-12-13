# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a committee task point to the task it was handed over to

Refs #597

Adds ``handover_kind`` and ``handover_id`` to ``committee_tasks``: a task handed to a project of
the organisation stays in the minutes and keeps kind and id of the new task, like
``committee_appointments.link_kind``. A CHECK keeps both together. Existing tasks have none.

Revision ID: 0098
Revises: 0097
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0098"
down_revision: str | None = "0097"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the reference of a handed-over task."""
    op.add_column(
        "committee_tasks", sa.Column("handover_kind", sa.String(length=64), nullable=True)
    )
    op.add_column("committee_tasks", sa.Column("handover_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        op.f("ck_committee_tasks_handover_kind_and_id_together"),
        "committee_tasks",
        "(handover_kind IS NULL) = (handover_id IS NULL)",
    )


def downgrade() -> None:
    """Drops the reference; the new tasks stay where they are."""
    op.drop_constraint(
        op.f("ck_committee_tasks_handover_kind_and_id_together"), "committee_tasks", type_="check"
    )
    op.drop_column("committee_tasks", "handover_id")
    op.drop_column("committee_tasks", "handover_kind")
