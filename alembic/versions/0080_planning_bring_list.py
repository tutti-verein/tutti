# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the list to bring of a project (#544)

Creates ``planning_bring_categories`` (categories such as "Kuchen" or "Salat" per project and day
of the shift plan with the number needed and an order) and ``planning_bring_pledges`` (who brings
what: a person of the card index or a name in free text, sort, number, hint and "unsicher"). The
tables start empty, nothing has to move; the share of a template lives in
``planning_templates.extras``.

Revision ID: 0080
Revises: 0079
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0080"
down_revision: str | None = "0079"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    """Builds the columns every new table shares: creation, change and change number.

    :return: ``created_at``, ``updated_at`` and ``change_seq``.
    """
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    ]


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    """Builds a foreign key named by the convention of the models.

    :param table: Table that holds the key.
    :param column: Column of the key.
    :param target: Referenced table, its column is ``id``.
    :param ondelete: ``CASCADE`` or ``SET NULL``.
    :return: The constraint.
    """
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    """Creates the two tables with keys and indexes."""
    op.create_table(
        "planning_bring_categories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("day_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("needed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "needed >= 0 AND needed <= 999",
            name=op.f("ck_planning_bring_categories_needed_range"),
        ),
        _fk("planning_bring_categories", "group_id", "groups", "CASCADE"),
        _fk("planning_bring_categories", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_bring_categories", "day_id", "planning_shift_days", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_bring_categories")),
        sa.UniqueConstraint("day_id", "name", name=op.f("uq_planning_bring_categories_day_id")),
    )
    op.create_index(
        "ix_planning_bring_categories_project_id", "planning_bring_categories", ["project_id"]
    )
    op.create_index(
        "ix_planning_bring_categories_group_id_change_seq",
        "planning_bring_categories",
        ["group_id", "change_seq"],
    )

    op.create_table(
        "planning_bring_pledges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("variety", sa.String(length=200), nullable=True),
        sa.Column("quantity", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("hint", sa.String(length=200), nullable=True),
        sa.Column("tentative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "quantity >= 1 AND quantity <= 99",
            name=op.f("ck_planning_bring_pledges_quantity_range"),
        ),
        sa.CheckConstraint(
            "person_id IS NULL OR name IS NULL",
            name=op.f("ck_planning_bring_pledges_person_or_name"),
        ),
        _fk("planning_bring_pledges", "group_id", "groups", "CASCADE"),
        _fk("planning_bring_pledges", "category_id", "planning_bring_categories", "CASCADE"),
        _fk("planning_bring_pledges", "person_id", "planning_people", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_bring_pledges")),
    )
    op.create_index(
        "ix_planning_bring_pledges_category_id", "planning_bring_pledges", ["category_id"]
    )
    op.create_index("ix_planning_bring_pledges_person_id", "planning_bring_pledges", ["person_id"])
    op.create_index(
        "ix_planning_bring_pledges_group_id_change_seq",
        "planning_bring_pledges",
        ["group_id", "change_seq"],
    )


def downgrade() -> None:
    """Drops the two tables; every list to bring is lost, templates keep their share in extras."""
    op.drop_table("planning_bring_pledges")
    op.drop_table("planning_bring_categories")
