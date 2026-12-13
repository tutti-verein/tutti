# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add links of agenda items and decisions to projects of the organisation

Refs #772

``committee_item_links`` (the table exists since 0095, the state taken over is kept in
``status_snapshot`` and ``taken_at``) gets ``created_by_id`` (who linked, ``SET NULL``) and an index
on ``kind`` and ``ref_id`` for the way back from a project to the minutes. The new table
``committee_decision_links`` links a decision to a project the same way (kind and id only, the
title copied as ``label``, no foreign key into the tables of another module).

Data: existing links keep their values and get no author; there are no decision links yet.

Revision ID: 0110
Revises: 0109
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0110"
down_revision: str | None = "0109"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the author and the index to the item links and creates the decision links."""
    op.add_column("committee_item_links", sa.Column("created_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_committee_item_links_created_by_id_users"),
        "committee_item_links",
        "users",
        ["created_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_committee_item_links_kind_ref_id",
        "committee_item_links",
        ["kind", "ref_id"],
        unique=False,
    )
    op.create_table(
        "committee_decision_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("ref_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_committee_decision_links_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["committee_decisions.id"],
            name=op.f("fk_committee_decision_links_decision_id_committee_decisions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_decision_links_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_decision_links")),
        sa.UniqueConstraint(
            "decision_id", "kind", "ref_id", name=op.f("uq_committee_decision_links_decision_id")
        ),
    )
    op.create_index(
        "ix_committee_decision_links_group_id", "committee_decision_links", ["group_id"]
    )
    op.create_index(
        "ix_committee_decision_links_kind_ref_id", "committee_decision_links", ["kind", "ref_id"]
    )


def downgrade() -> None:
    """Drops the decision links and the additions to the item links."""
    op.drop_index("ix_committee_decision_links_kind_ref_id", table_name="committee_decision_links")
    op.drop_index("ix_committee_decision_links_group_id", table_name="committee_decision_links")
    op.drop_table("committee_decision_links")
    op.drop_index("ix_committee_item_links_kind_ref_id", table_name="committee_item_links")
    op.drop_constraint(
        op.f("fk_committee_item_links_created_by_id_users"),
        "committee_item_links",
        type_="foreignkey",
    )
    op.drop_column("committee_item_links", "created_by_id")
