# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the shift plan of a project (#541)

Creates ``planning_shift_days`` (set-up, event and tear-down days of a project),
``planning_shift_areas`` (areas such as "Kasse" or "Spülen"), ``planning_shifts`` (a shift of an
area on a day with start, end or "bis Schluss", helpers needed and a version against lost
updates), ``planning_shift_assignments`` (people of the card index or placeholders of a group in
a shift) and ``planning_shift_roles`` (responsible people, first and last of a day). The tables
start empty, nothing has to move; the share of a template lives in ``planning_templates.extras``.

Revision ID: 0079
Revises: 0078
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0079"
down_revision: str | None = "0078"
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


def _quarter_hour(table: str, column: str) -> sa.CheckConstraint:
    """Builds the CHECK that keeps a time column on a quarter of an hour.

    :param table: Table of the column, part of the name.
    :param column: Name of the ``time`` column.
    :return: The constraint; an empty value passes.
    """
    return sa.CheckConstraint(
        f"{column} IS NULL OR (extract(minute FROM {column})::int % 15 = 0 "
        f"AND extract(second FROM {column}) = 0)",
        name=op.f(f"ck_{table}_{column}_quarter_hour"),
    )


def _enum(name: str, *values: str) -> sa.Enum:
    """Builds the plain-text enum with its CHECK, as the models' ``string_enum`` stores it.

    :param name: Name of the enum (lower-cased class name), part of the CHECK name.
    :param values: Allowed values.
    :return: Column type.
    """
    return sa.Enum(*values, name=name, native_enum=False, length=16, create_constraint=True)


def _change_index(table: str) -> None:
    """Creates the index the offline sync reads changes with.

    :param table: The table.
    """
    op.create_index(f"ix_{table}_group_id_change_seq", table, ["group_id", "change_seq"])


def upgrade() -> None:
    """Creates the five tables with keys and indexes."""
    op.create_table(
        "planning_shift_days",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "kind",
            _enum("shiftdaykind", "setup", "event", "teardown"),
            server_default="event",
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=True),
        *_timestamps(),
        _fk("planning_shift_days", "group_id", "groups", "CASCADE"),
        _fk("planning_shift_days", "project_id", "planning_projects", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_shift_days")),
        sa.UniqueConstraint("project_id", "day", name=op.f("uq_planning_shift_days_project_id")),
    )
    _change_index("planning_shift_days")

    op.create_table(
        "planning_shift_areas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("color", sa.String(length=16), nullable=True),
        *_timestamps(),
        _fk("planning_shift_areas", "group_id", "groups", "CASCADE"),
        _fk("planning_shift_areas", "project_id", "planning_projects", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_shift_areas")),
        sa.UniqueConstraint("project_id", "name", name=op.f("uq_planning_shift_areas_project_id")),
    )
    _change_index("planning_shift_areas")

    op.create_table(
        "planning_shifts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("area_id", sa.Uuid(), nullable=False),
        sa.Column("day_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.Time(), nullable=False),
        sa.Column("ends_at", sa.Time(), nullable=True),
        sa.Column("until_close", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("needed", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_timestamps(),
        _quarter_hour("planning_shifts", "starts_at"),
        _quarter_hour("planning_shifts", "ends_at"),
        sa.CheckConstraint(
            "needed >= 1 AND needed <= 99", name=op.f("ck_planning_shifts_needed_range")
        ),
        sa.CheckConstraint(
            "until_close = (ends_at IS NULL)", name=op.f("ck_planning_shifts_end_or_until_close")
        ),
        _fk("planning_shifts", "group_id", "groups", "CASCADE"),
        _fk("planning_shifts", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_shifts", "area_id", "planning_shift_areas", "CASCADE"),
        _fk("planning_shifts", "day_id", "planning_shift_days", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_shifts")),
    )
    op.create_index("ix_planning_shifts_day_id_area_id", "planning_shifts", ["day_id", "area_id"])
    op.create_index("ix_planning_shifts_project_id", "planning_shifts", ["project_id"])
    _change_index("planning_shifts")

    op.create_table(
        "planning_shift_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("shift_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("placeholder", sa.String(length=200), nullable=True),
        sa.Column("places", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("starts_at", sa.Time(), nullable=True),
        sa.Column("ends_at", sa.Time(), nullable=True),
        sa.Column("tentative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_timestamps(),
        _quarter_hour("planning_shift_assignments", "starts_at"),
        _quarter_hour("planning_shift_assignments", "ends_at"),
        sa.CheckConstraint(
            "places >= 1 AND places <= 99",
            name=op.f("ck_planning_shift_assignments_places_range"),
        ),
        sa.CheckConstraint(
            "person_id IS NULL OR placeholder IS NULL",
            name=op.f("ck_planning_shift_assignments_person_or_placeholder"),
        ),
        sa.CheckConstraint(
            "places = 1 OR placeholder IS NOT NULL",
            name=op.f("ck_planning_shift_assignments_places_of_placeholder"),
        ),
        _fk("planning_shift_assignments", "group_id", "groups", "CASCADE"),
        _fk("planning_shift_assignments", "shift_id", "planning_shifts", "CASCADE"),
        _fk("planning_shift_assignments", "person_id", "planning_people", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_shift_assignments")),
        sa.UniqueConstraint(
            "shift_id", "person_id", name=op.f("uq_planning_shift_assignments_shift_id")
        ),
    )
    op.create_index(
        "ix_planning_shift_assignments_person_id", "planning_shift_assignments", ["person_id"]
    )
    _change_index("planning_shift_assignments")

    op.create_table(
        "planning_shift_roles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("day_id", sa.Uuid(), nullable=False),
        sa.Column("area_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            _enum("shiftrolekind", "lead", "first", "last"),
            server_default="lead",
            nullable=False,
        ),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.String(length=200), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "kind <> 'lead' OR area_id IS NOT NULL",
            name=op.f("ck_planning_shift_roles_lead_has_area"),
        ),
        sa.CheckConstraint(
            "person_id IS NULL OR membership_id IS NULL",
            name=op.f("ck_planning_shift_roles_one_person"),
        ),
        _fk("planning_shift_roles", "group_id", "groups", "CASCADE"),
        _fk("planning_shift_roles", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_shift_roles", "day_id", "planning_shift_days", "CASCADE"),
        _fk("planning_shift_roles", "area_id", "planning_shift_areas", "CASCADE"),
        _fk("planning_shift_roles", "person_id", "planning_people", "SET NULL"),
        _fk("planning_shift_roles", "membership_id", "memberships", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_shift_roles")),
    )
    op.create_index("ix_planning_shift_roles_day_id", "planning_shift_roles", ["day_id"])
    op.create_index("ix_planning_shift_roles_person_id", "planning_shift_roles", ["person_id"])
    _change_index("planning_shift_roles")


def downgrade() -> None:
    """Drops the five tables; every shift plan is lost, templates keep their share in extras."""
    for table in (
        "planning_shift_roles",
        "planning_shift_assignments",
        "planning_shifts",
        "planning_shift_areas",
        "planning_shift_days",
    ):
        op.drop_table(table)
