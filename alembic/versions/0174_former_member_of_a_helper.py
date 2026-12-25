# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep whose helper card it was when a membership ends

A helper taken over from the members lost every link when the membership ended or the login was cut
from the card index, so the phone number and the note stayed when the data of the person were
erased. The new column keeps the person. It is no link to the card index: the card shows what is
stored on it, as before. Cards whose membership ended earlier cannot be assigned any more.

Refs #1152

Revision ID: 0174
Revises: 0172
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0174"
down_revision: str | None = "0172"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the column, empty for all cards."""
    op.add_column(
        "planning_people", sa.Column("former_register_person_id", sa.Uuid(), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_planning_people_former_register_person_id_register_people"),
        "planning_people",
        "register_people",
        ["former_register_person_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_planning_people_former_register_person_id"),
        "planning_people",
        ["former_register_person_id"],
    )


def downgrade() -> None:
    """Drops the column with its index and foreign key."""
    op.drop_index(op.f("ix_planning_people_former_register_person_id"), "planning_people")
    op.drop_constraint(
        op.f("fk_planning_people_former_register_person_id_register_people"),
        "planning_people",
        type_="foreignkey",
    )
    op.drop_column("planning_people", "former_register_person_id")
