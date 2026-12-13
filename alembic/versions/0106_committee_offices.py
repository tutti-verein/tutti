# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the offices of the committee with terms and the settings of the module

Refs #753

``committee_offices`` (an office by the regulations: places, term, filling), ``committee_settings``
(day of the next general meeting and the switches of the hints, one row per group) and four columns
at ``committee_seats``: ``office_id`` (``SET NULL``), ``elected_on``, ``elected_until``, ``kind``.

Data: the free-text function of the seats becomes an office where that is clean. Per group every
distinct function (trimmed, upper and lower case alike) gets one office of that name with
``seats_max`` the number of seats that hold it now (not ended, at least 1, at most 50) and
``seats_min`` 1, or 0 when no seat holds it any more (an abolished function); the default term and
filling by election; the seats of that function point at it. The function text
stays on the seats. Seats without a function stay without an office. Terms stay empty: nobody
knows when a past election was.

Revision ID: 0106
Revises: 0105
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0106"
down_revision: str | None = "0105"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the two tables, adds the seat columns and turns the seat functions into offices."""
    op.create_table(
        "committee_offices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("seats_min", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("seats_max", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("in_committee", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "appointment",
            sa.Enum(
                "elected",
                "appointed",
                name="officeappointment",
                native_enum=False,
                length=16,
            ),
            server_default="elected",
            nullable=False,
        ),
        sa.Column("term_years", sa.Integer(), server_default=sa.text("2"), nullable=False),
        sa.Column("is_chair", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("bylaw_ref", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "seats_min >= 0 AND seats_max >= seats_min",
            name=op.f("ck_committee_offices_seats_range"),
        ),
        sa.CheckConstraint("seats_max <= 50", name=op.f("ck_committee_offices_seats_max_limit")),
        sa.CheckConstraint(
            "term_years >= 1 AND term_years <= 10",
            name=op.f("ck_committee_offices_term_years_range"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_offices_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_offices")),
    )
    # Names are unique per group whatever the case (the service checks it, the index settles races)
    op.create_index(
        "uq_committee_offices_group_id_name",
        "committee_offices",
        ["group_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_index(
        "ix_committee_offices_group_id_position", "committee_offices", ["group_id", "position"]
    )

    op.create_table(
        "committee_settings",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("next_assembly_on", sa.Date(), nullable=True),
        sa.Column(
            "hint_many_offices", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "hint_chair_staffing", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "hint_auditor_in_committee",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_settings_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", name=op.f("pk_committee_settings")),
    )

    op.add_column("committee_seats", sa.Column("office_id", sa.Uuid(), nullable=True))
    op.add_column("committee_seats", sa.Column("elected_on", sa.Date(), nullable=True))
    op.add_column("committee_seats", sa.Column("elected_until", sa.Date(), nullable=True))
    op.add_column(
        "committee_seats",
        sa.Column(
            "kind",
            sa.Enum(
                "elected",
                "appointed",
                "by_election",
                "acting",
                name="seatkind",
                native_enum=False,
                length=16,
            ),
            server_default="elected",
            nullable=False,
        ),
    )
    op.create_foreign_key(
        op.f("fk_committee_seats_office_id_committee_offices"),
        "committee_seats",
        "committee_offices",
        ["office_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_committee_seats_office_id", "committee_seats", ["office_id"])
    op.create_check_constraint(
        op.f("ck_committee_seats_term"),
        "committee_seats",
        "elected_until IS NULL OR elected_on IS NULL OR elected_until >= elected_on",
    )

    _offices_from_functions()


def _offices_from_functions() -> None:
    """Creates one office per distinct seat function of a group and links the seats."""
    connection = op.get_bind()
    # One office per group and function; the name is the first spelling, ordered by position
    connection.execute(
        sa.text(
            """
            INSERT INTO committee_offices
                (id, group_id, name, seats_min, seats_max, position, created_at, updated_at)
            SELECT gen_random_uuid(), group_id, name, LEAST(1, running),
                   LEAST(50, GREATEST(1, running)), rank - 1, now(), now()
            FROM (
                SELECT group_id,
                       (array_agg(trim(function) ORDER BY position, created_at))[1] AS name,
                       count(*) FILTER (
                           WHERE active_to IS NULL OR active_to >= current_date
                       ) AS running,
                       row_number() OVER (
                           PARTITION BY group_id ORDER BY min(position), min(created_at)
                       ) AS rank
                FROM committee_seats
                WHERE function IS NOT NULL AND trim(function) <> ''
                GROUP BY group_id, lower(trim(function))
            ) AS functions
            """
        )
    )
    connection.execute(
        sa.text(
            """
            UPDATE committee_seats AS seat
            SET office_id = office.id
            FROM committee_offices AS office
            WHERE office.group_id = seat.group_id
              AND lower(office.name) = lower(trim(seat.function))
            """
        )
    )


def downgrade() -> None:
    """Drops the seat columns and both tables; the seat functions stay as text."""
    op.drop_constraint(op.f("ck_committee_seats_term"), "committee_seats", type_="check")
    op.drop_index("ix_committee_seats_office_id", table_name="committee_seats")
    op.drop_constraint(
        op.f("fk_committee_seats_office_id_committee_offices"),
        "committee_seats",
        type_="foreignkey",
    )
    op.drop_column("committee_seats", "kind")
    op.drop_column("committee_seats", "elected_until")
    op.drop_column("committee_seats", "elected_on")
    op.drop_column("committee_seats", "office_id")
    op.drop_table("committee_settings")
    op.drop_index("ix_committee_offices_group_id_position", table_name="committee_offices")
    op.drop_table("committee_offices")
