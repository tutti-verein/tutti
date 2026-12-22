# SPDX-License-Identifier: AGPL-3.0-or-later
"""Relations between the people of the card index

Refs #716

Adds ``register_values.reverse_name`` and ``register_values.guardian`` (the second name of a
relation kind and whether it makes a person guardian of a minor) and the table
``register_relations`` (one row per relation between two people).

Revision ID: 0127
Revises: 0126
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0127"
down_revision: str | None = "0126"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the two value columns and the relation table."""
    op.add_column(
        "register_values",
        sa.Column("reverse_name", sa.String(length=120), server_default="", nullable=False),
    )
    op.add_column(
        "register_values",
        sa.Column("guardian", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "register_relations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_a_id", sa.Uuid(), nullable=False),
        sa.Column("kind_value_id", sa.Uuid(), nullable=False),
        sa.Column("person_b_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "person_a_id <> person_b_id", name=op.f("ck_register_relations_distinct_people")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_relations_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_a_id"],
            ["register_people.id"],
            name=op.f("fk_register_relations_person_a_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_b_id"],
            ["register_people.id"],
            name=op.f("fk_register_relations_person_b_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["kind_value_id"],
            ["register_values.id"],
            name=op.f("fk_register_relations_kind_value_id_register_values"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_register_relations_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_relations")),
        sa.UniqueConstraint(
            "person_a_id",
            "kind_value_id",
            "person_b_id",
            name=op.f("uq_register_relations_triple"),
        ),
    )
    for column in ("account_id", "person_a_id", "kind_value_id", "person_b_id"):
        op.create_index(op.f(f"ix_register_relations_{column}"), "register_relations", [column])


def downgrade() -> None:
    """Drops the relation table and the two value columns."""
    op.drop_table("register_relations")
    op.drop_column("register_values", "guardian")
    op.drop_column("register_values", "reverse_name")
