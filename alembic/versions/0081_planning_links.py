# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add reservations and references of projects to other modules (#453)

Creates ``planning_reservations`` (an object of a reservable loan kind, e.g. an inventory item,
kept for a period of a project, with the units of a stock) and ``planning_references`` (objects of
another module a project uses, so far setlists). Both store kind and id only, without a foreign
key into the other module. The tables start empty, nothing has to move.

Revision ID: 0081
Revises: 0080
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0081"
down_revision: str | None = "0080"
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


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    """Builds a foreign key named by the convention of the models, deleting along.

    :param table: Table that holds the key.
    :param column: Column of the key.
    :param target: Referenced table, its column is ``id``.
    :return: The constraint.
    """
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete="CASCADE"
    )


def upgrade() -> None:
    """Creates the two tables with keys and indexes."""
    op.create_table(
        "planning_reservations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "quantity >= 1 AND quantity <= 9999",
            name=op.f("ck_planning_reservations_quantity_range"),
        ),
        sa.CheckConstraint(
            "ends_on >= starts_on", name=op.f("ck_planning_reservations_period_order")
        ),
        _fk("planning_reservations", "group_id", "groups"),
        _fk("planning_reservations", "project_id", "planning_projects"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_reservations")),
    )
    op.create_index("ix_planning_reservations_project_id", "planning_reservations", ["project_id"])
    op.create_index(
        "ix_planning_reservations_kind_object_id",
        "planning_reservations",
        ["kind", "object_id"],
    )
    op.create_index(
        "ix_planning_reservations_group_id_change_seq",
        "planning_reservations",
        ["group_id", "change_seq"],
    )

    op.create_table(
        "planning_references",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _fk("planning_references", "group_id", "groups"),
        _fk("planning_references", "project_id", "planning_projects"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_references")),
        sa.UniqueConstraint(
            "project_id", "kind", "object_id", name=op.f("uq_planning_references_project_id")
        ),
    )
    op.create_index(
        "ix_planning_references_kind_object_id", "planning_references", ["kind", "object_id"]
    )
    op.create_index(
        "ix_planning_references_group_id_change_seq",
        "planning_references",
        ["group_id", "change_seq"],
    )


def downgrade() -> None:
    """Drops the two tables; every reservation and reference of a project is lost."""
    op.drop_table("planning_references")
    op.drop_table("planning_reservations")
