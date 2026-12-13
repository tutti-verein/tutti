# SPDX-License-Identifier: AGPL-3.0-or-later
"""Responsible people per committee rubric and per topic

Refs #842

Adds ``committee_rubric_responsibles`` and ``committee_topic_responsibles``: members of the group
who are responsible for a rubric of the agenda or for a single topic. The responsibles of a rubric
apply to all its topics, a topic adds its own, reminders go to both together. A responsible is a
membership; leaving the group removes the row (``ON DELETE CASCADE``). Both tables are new and
empty, nothing is moved. The downgrade drops them and loses the responsibles.

Revision ID: 0114
Revises: 0113
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0114"
down_revision: str | None = "0113"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create(table: str, parent: str, parent_table: str) -> None:
    """Creates one responsibles table with its keys and indexes.

    :param table: Name of the new table.
    :param parent: Name of the parent without ``_id`` (``rubric`` or ``topic``).
    :param parent_table: Table the parent key points to.
    """
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column(f"{parent}_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f(f"fk_{table}_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f(f"fk_{table}_membership_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            [f"{parent}_id"],
            [f"{parent_table}.id"],
            name=op.f(f"fk_{table}_{parent}_id_{parent_table}"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint(f"{parent}_id", "membership_id", name=op.f(f"uq_{table}_{parent}_id")),
    )
    op.create_index(f"ix_{table}_{parent}_id", table, [f"{parent}_id"], unique=False)
    op.create_index(f"ix_{table}_membership_id", table, ["membership_id"], unique=False)


def upgrade() -> None:
    """Creates the tables of the responsibles of rubrics and topics."""
    _create("committee_rubric_responsibles", "rubric", "committee_rubrics")
    _create("committee_topic_responsibles", "topic", "committee_topics")


def downgrade() -> None:
    """Drops both tables; the responsibles are lost."""
    for table, parent in (
        ("committee_topic_responsibles", "topic"),
        ("committee_rubric_responsibles", "rubric"),
    ):
        op.drop_index(f"ix_{table}_membership_id", table_name=table)
        op.drop_index(f"ix_{table}_{parent}_id", table_name=table)
        op.drop_table(table)
