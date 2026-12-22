# SPDX-License-Identifier: AGPL-3.0-or-later
"""Link of a helper to a person of the member records

Refs #721

Adds ``planning_people.register_person_id``: a helper of the card index of helpers may point at a
person of the member records. Name, phone, email and circle then come from there (as far as the
person shares them); the stored values stay as the fallback while the module is off.

Revision ID: 0131
Revises: 0130
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0131"
down_revision: str | None = "0130"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the column with its key and a unique key per group."""
    op.add_column("planning_people", sa.Column("register_person_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_planning_people_register_person_id_register_people",
        "planning_people",
        "register_people",
        ["register_person_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_planning_people_group_id_register_person_id",
        "planning_people",
        ["group_id", "register_person_id"],
    )


def downgrade() -> None:
    """Removes the column again."""
    op.drop_constraint(
        "uq_planning_people_group_id_register_person_id", "planning_people", type_="unique"
    )
    op.drop_constraint(
        "fk_planning_people_register_person_id_register_people",
        "planning_people",
        type_="foreignkey",
    )
    op.drop_column("planning_people", "register_person_id")
