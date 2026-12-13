# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the regulations of the club (statute and others) to the committee

Refs #752

Four tables: ``committee_bylaws`` (a regulation, at most one statute per group),
``committee_bylaw_versions`` (draft, adopted, in force, superseded; at most one draft and one
version in force per regulation), ``committee_bylaw_sections`` and ``committee_bylaw_paragraphs``
(the outline of a version). Nothing is migrated: no group has regulations yet.

Revision ID: 0103
Revises: 0102
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0103"
down_revision: str | None = "0102"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the four tables with their indexes."""
    op.create_table(
        "committee_bylaws",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "statute",
                "procedure",
                "youth",
                "fees",
                "other",
                name="bylawkind",
                native_enum=False,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("sort", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_bylaws_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_bylaws")),
    )
    op.create_index("ix_committee_bylaws_group_id_sort", "committee_bylaws", ["group_id", "sort"])
    op.create_index(
        "uq_committee_bylaws_group_id_statute",
        "committee_bylaws",
        ["group_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'statute'"),
    )

    op.create_table(
        "committee_bylaw_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bylaw_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "adopted",
                "in_force",
                "superseded",
                name="bylawstatus",
                native_enum=False,
                length=16,
            ),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("adopted_on", sa.Date(), nullable=True),
        sa.Column("adopted_by", sa.String(length=200), nullable=True),
        sa.Column("in_force_from", sa.Date(), nullable=True),
        sa.Column("decision_id", sa.Uuid(), nullable=True),
        sa.Column("based_on_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status = 'draft' OR adopted_on IS NOT NULL",
            name=op.f("ck_committee_bylaw_versions_adopted_has_day"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('in_force', 'superseded') OR in_force_from IS NOT NULL",
            name=op.f("ck_committee_bylaw_versions_in_force_has_day"),
        ),
        sa.ForeignKeyConstraint(
            ["bylaw_id"],
            ["committee_bylaws.id"],
            name=op.f("fk_committee_bylaw_versions_bylaw_id_committee_bylaws"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_bylaw_versions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["committee_decisions.id"],
            name=op.f("fk_committee_bylaw_versions_decision_id_committee_decisions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["based_on_id"],
            ["committee_bylaw_versions.id"],
            name=op.f("fk_committee_bylaw_versions_based_on_id_committee_bylaw_versions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_committee_bylaw_versions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_bylaw_versions")),
    )
    for column in ("bylaw_id", "group_id", "decision_id", "based_on_id", "created_by_id"):
        op.create_index(
            f"ix_committee_bylaw_versions_{column}", "committee_bylaw_versions", [column]
        )
    op.create_index(
        "uq_committee_bylaw_versions_bylaw_id_draft",
        "committee_bylaw_versions",
        ["bylaw_id"],
        unique=True,
        postgresql_where=sa.text("status = 'draft'"),
    )
    op.create_index(
        "uq_committee_bylaw_versions_bylaw_id_in_force",
        "committee_bylaw_versions",
        ["bylaw_id"],
        unique=True,
        postgresql_where=sa.text("status = 'in_force'"),
    )

    op.create_table(
        "committee_bylaw_sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("sort", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("heading", sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["committee_bylaw_versions.id"],
            name=op.f("fk_committee_bylaw_sections_version_id_committee_bylaw_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_bylaw_sections_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_bylaw_sections")),
        sa.UniqueConstraint(
            "version_id", "number", name=op.f("uq_committee_bylaw_sections_version_id")
        ),
    )
    op.create_index(
        "ix_committee_bylaw_sections_version_id_sort",
        "committee_bylaw_sections",
        ["version_id", "sort"],
    )
    op.create_index(
        "ix_committee_bylaw_sections_group_id", "committee_bylaw_sections", ["group_id"]
    )

    op.create_table(
        "committee_bylaw_paragraphs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("sort", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("number", sa.String(length=20), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["section_id"],
            ["committee_bylaw_sections.id"],
            name=op.f("fk_committee_bylaw_paragraphs_section_id_committee_bylaw_sections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_bylaw_paragraphs_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_bylaw_paragraphs")),
    )
    op.create_index(
        "ix_committee_bylaw_paragraphs_section_id_sort",
        "committee_bylaw_paragraphs",
        ["section_id", "sort"],
    )
    op.create_index(
        "ix_committee_bylaw_paragraphs_group_id", "committee_bylaw_paragraphs", ["group_id"]
    )


def downgrade() -> None:
    """Drops the four tables; every regulation is lost."""
    op.drop_table("committee_bylaw_paragraphs")
    op.drop_table("committee_bylaw_sections")
    op.drop_table("committee_bylaw_versions")
    op.drop_table("committee_bylaws")
