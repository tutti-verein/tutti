# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the card index of helpers and their requests (#542)

Creates ``planning_people`` (people of a group who help at events, with or without an account),
``planning_requests`` (a person asked for a project, with the answer) and ``planning_settings``
(settings of the module per group, so far the years after which the card index suggests deleting
a person nobody asked). The tables start empty, nothing has to move; the circles of the card
index live in ``value_lists`` (kind ``circle``) and need no change of the schema.

Revision ID: 0078
Revises: 0077
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0078"
down_revision: str | None = "0077"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    """Builds the columns both new tables of rows share: creation, change and change number.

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
    """Creates the three tables with keys and indexes."""
    op.create_table(
        "planning_people",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("first_name", sa.String(length=100), nullable=True),
        sa.Column("last_name", sa.String(length=100), nullable=False),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("circle", sa.String(length=200), nullable=True),
        sa.Column("affiliation", sa.String(length=200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_timestamps(),
        _fk("planning_people", "group_id", "groups", "CASCADE"),
        _fk("planning_people", "membership_id", "memberships", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_people")),
        sa.UniqueConstraint("group_id", "membership_id", name=op.f("uq_planning_people_group_id")),
    )
    op.create_index(
        "ix_planning_people_group_id_last_name", "planning_people", ["group_id", "last_name"]
    )
    op.create_index(
        "ix_planning_people_group_id_change_seq", "planning_people", ["group_id", "change_seq"]
    )

    op.create_table(
        "planning_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "asked",
                "yes",
                "no",
                name="requeststatus",
                native_enum=False,
                length=16,
                create_constraint=True,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column("requested_by_membership_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by_name", sa.String(length=200), nullable=True),
        sa.Column("requested_on", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("shifts", sa.Integer(), nullable=True),
        sa.Column("wishes", sa.Text(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "shifts IS NULL OR (shifts >= 0 AND shifts <= 99)",
            name=op.f("ck_planning_requests_shifts_range"),
        ),
        _fk("planning_requests", "group_id", "groups", "CASCADE"),
        _fk("planning_requests", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_requests", "person_id", "planning_people", "SET NULL"),
        _fk("planning_requests", "requested_by_membership_id", "memberships", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_requests")),
        sa.UniqueConstraint(
            "project_id", "person_id", name=op.f("uq_planning_requests_project_id")
        ),
    )
    op.create_index(
        "ix_planning_requests_project_id_status", "planning_requests", ["project_id", "status"]
    )
    op.create_index("ix_planning_requests_person_id", "planning_requests", ["person_id"])
    op.create_index(
        "ix_planning_requests_group_id_change_seq",
        "planning_requests",
        ["group_id", "change_seq"],
    )

    op.create_table(
        "planning_settings",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column(
            "helper_retention_years", sa.Integer(), server_default=sa.text("3"), nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "helper_retention_years >= 1 AND helper_retention_years <= 20",
            name=op.f("ck_planning_settings_helper_retention_years_range"),
        ),
        _fk("planning_settings", "group_id", "groups", "CASCADE"),
        sa.PrimaryKeyConstraint("group_id", name=op.f("pk_planning_settings")),
    )


def downgrade() -> None:
    """Drops the three tables; the card index, its requests and the settings are lost.

    The list of circles stays in ``value_lists``, the history of requests in ``object_events``.
    """
    op.drop_table("planning_settings")
    op.drop_table("planning_requests")
    op.drop_table("planning_people")
