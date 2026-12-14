# SPDX-License-Identifier: AGPL-3.0-or-later
"""Templates for setlists and repertoire folders

Refs #854

A template keeps the entries (pieces and headings) of a setlist or a folder under a name of the
group, so a new setlist or folder can start from it. ``setlist_templates.kind`` is ``event`` for
setlist templates and ``repertoire`` for folder templates. A piece line keeps the title it had; the
database empties its score set when that is deleted, and the title lets the service report it.

Revision ID: 0118
Revises: 0117
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0118"
down_revision: str | None = "0117"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``setlist_templates`` and ``setlist_template_entries``."""
    op.create_table(
        "setlist_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('event', 'repertoire')", name=op.f("ck_setlist_templates_kind")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_setlist_templates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_setlist_templates")),
        sa.UniqueConstraint("group_id", "id", name=op.f("uq_setlist_templates_group_id_id")),
        sa.UniqueConstraint(
            "group_id", "kind", "name", name=op.f("uq_setlist_templates_group_kind_name")
        ),
    )
    op.create_index(op.f("ix_setlist_templates_group_id"), "setlist_templates", ["group_id"])

    op.create_table(
        "setlist_template_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("score_set_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("text", sa.String(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('piece', 'heading')", name=op.f("ck_setlist_template_entries_kind")
        ),
        sa.CheckConstraint(
            "kind = 'piece' OR score_set_id IS NULL",
            name=op.f("ck_setlist_template_entries_heading_has_no_score_set"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id", "template_id"],
            ["setlist_templates.group_id", "setlist_templates.id"],
            ondelete="CASCADE",
            name="fk_setlist_template_entries_template",
        ),
        # Only the score set column is emptied, the group stays (PostgreSQL 15 and later)
        sa.ForeignKeyConstraint(
            ["group_id", "score_set_id"],
            ["score_sets.group_id", "score_sets.id"],
            ondelete="SET NULL (score_set_id)",
            name="fk_setlist_template_entries_score_set",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_setlist_template_entries")),
    )
    op.create_index(
        op.f("ix_setlist_template_entries_template_id"),
        "setlist_template_entries",
        ["template_id"],
    )
    op.create_index(
        op.f("ix_setlist_template_entries_score_set_id"),
        "setlist_template_entries",
        ["score_set_id"],
    )


def downgrade() -> None:
    """Drops both tables with their templates."""
    op.drop_table("setlist_template_entries")
    op.drop_table("setlist_templates")
