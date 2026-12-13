# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the general meeting (kind, periods, head counts, motions, discharge, elections)

Refs #755

Five columns at ``committee_templates`` and ``committee_meetings`` (a meeting copies them from its
template): ``kind`` (``committee`` or ``general_assembly``), ``notice_days``, ``notice_form``,
``motion_days`` and ``extraordinary``. One CHECK ``assembly_days`` on each table keeps the periods
between 0 and 365 days.

``committee_meetings`` gets ``published_on``, ``voters_present`` and ``guests`` (CHECK
``head_counts``: not negative). ``committee_topics`` gets the motion columns ``is_motion``,
``received_on`` and ``motion_by``. ``committee_decisions`` gets ``kind`` (``general``,
``discharge``, ``bylaw_change``), ``discharge_body``, ``bylaw_version_id`` (``SET NULL``, indexed)
and ``announced``.

Two new tables: ``committee_elections`` (one place of one office at a meeting) and
``committee_election_candidates`` (candidates with votes, at most one elected per election).

Data: existing rows get the defaults (committee meeting, general decision, no motion, not
announced, no periods). Nothing is recalculated.

Revision ID: 0108
Revises: 0107
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0108"
down_revision: str | None = "0107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables that carry the rules of a general meeting
ASSEMBLY_TABLES = ("committee_templates", "committee_meetings")

ASSEMBLY_DAYS_CHECK = (
    "(notice_days IS NULL OR (notice_days >= 0 AND notice_days <= 365)) "
    "AND (motion_days IS NULL OR (motion_days >= 0 AND motion_days <= 365))"
)


def _assembly_columns() -> list[sa.Column]:
    """Builds the five columns of the general meeting; new objects each call.

    :return: The columns; ``kind`` and ``extraordinary`` have defaults so existing rows are filled.
    """
    return [
        sa.Column(
            "kind",
            sa.Enum(
                "committee",
                "general_assembly",
                name="meetingkind",
                native_enum=False,
                length=16,
            ),
            server_default="committee",
            nullable=False,
        ),
        sa.Column("notice_days", sa.Integer(), nullable=True),
        sa.Column("notice_form", sa.String(length=200), nullable=True),
        sa.Column("motion_days", sa.Integer(), nullable=True),
        sa.Column("extraordinary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    ]


def upgrade() -> None:
    """Adds the columns to the existing tables and creates the two election tables."""
    for table in ASSEMBLY_TABLES:
        for column in _assembly_columns():
            op.add_column(table, column)
        op.create_check_constraint(op.f(f"ck_{table}_assembly_days"), table, ASSEMBLY_DAYS_CHECK)

    op.add_column("committee_meetings", sa.Column("published_on", sa.Date(), nullable=True))
    op.add_column("committee_meetings", sa.Column("voters_present", sa.Integer(), nullable=True))
    op.add_column("committee_meetings", sa.Column("guests", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_committee_meetings_head_counts"),
        "committee_meetings",
        "(voters_present IS NULL OR voters_present >= 0) AND (guests IS NULL OR guests >= 0)",
    )

    op.add_column(
        "committee_topics",
        sa.Column("is_motion", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("committee_topics", sa.Column("received_on", sa.Date(), nullable=True))
    op.add_column("committee_topics", sa.Column("motion_by", sa.String(length=200), nullable=True))

    op.add_column(
        "committee_decisions",
        sa.Column(
            "kind",
            sa.Enum(
                "general",
                "discharge",
                "bylaw_change",
                name="decisionkind",
                native_enum=False,
                length=16,
            ),
            server_default="general",
            nullable=False,
        ),
    )
    op.add_column(
        "committee_decisions", sa.Column("discharge_body", sa.String(length=200), nullable=True)
    )
    op.add_column("committee_decisions", sa.Column("bylaw_version_id", sa.Uuid(), nullable=True))
    op.add_column(
        "committee_decisions",
        sa.Column("announced", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_committee_decisions_bylaw_version_id_committee_bylaw_versions"),
        "committee_decisions",
        "committee_bylaw_versions",
        ["bylaw_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_committee_decisions_bylaw_version_id", "committee_decisions", ["bylaw_version_id"]
    )

    op.create_table(
        "committee_elections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("office_id", sa.Uuid(), nullable=True),
        sa.Column("office_name", sa.String(length=200), nullable=False),
        sa.Column("seat_id", sa.Uuid(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("by_election", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("term_starts_on", sa.Date(), nullable=True),
        sa.Column("accepted", sa.Boolean(), nullable=True),
        sa.Column("adopted_seat_id", sa.Uuid(), nullable=True),
        sa.Column("adopted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_elections_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_elections_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["office_id"],
            ["committee_offices.id"],
            name=op.f("fk_committee_elections_office_id_committee_offices"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["seat_id"],
            ["committee_seats.id"],
            name=op.f("fk_committee_elections_seat_id_committee_seats"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["adopted_seat_id"],
            ["committee_seats.id"],
            name=op.f("fk_committee_elections_adopted_seat_id_committee_seats"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_elections")),
    )
    op.create_index("ix_committee_elections_meeting_id", "committee_elections", ["meeting_id"])
    op.create_index("ix_committee_elections_office_id", "committee_elections", ["office_id"])
    op.create_index("ix_committee_elections_seat_id", "committee_elections", ["seat_id"])
    op.create_index(
        "ix_committee_elections_adopted_seat_id", "committee_elections", ["adopted_seat_id"]
    )

    op.create_table(
        "committee_election_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("votes", sa.Integer(), nullable=True),
        sa.Column("elected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "membership_id IS NULL OR name IS NULL",
            name=op.f("ck_committee_election_candidates_membership_id_or_name"),
        ),
        sa.CheckConstraint(
            "votes IS NULL OR votes >= 0",
            name=op.f("ck_committee_election_candidates_votes_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_election_candidates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["election_id"],
            ["committee_elections.id"],
            name=op.f("fk_committee_election_candidates_election_id_committee_elections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_election_candidates_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_election_candidates")),
    )
    op.create_index(
        "ix_committee_election_candidates_election_id",
        "committee_election_candidates",
        ["election_id"],
    )
    op.create_index(
        "ix_committee_election_candidates_membership_id",
        "committee_election_candidates",
        ["membership_id"],
    )
    # At most one elected candidate per election
    op.create_index(
        "uq_committee_election_candidates_elected",
        "committee_election_candidates",
        ["election_id"],
        unique=True,
        postgresql_where=sa.text("elected"),
    )


def downgrade() -> None:
    """Drops the election tables and all added columns; elections and motions are lost."""
    op.drop_table("committee_election_candidates")
    op.drop_table("committee_elections")

    op.drop_index("ix_committee_decisions_bylaw_version_id", table_name="committee_decisions")
    op.drop_constraint(
        op.f("fk_committee_decisions_bylaw_version_id_committee_bylaw_versions"),
        "committee_decisions",
        type_="foreignkey",
    )
    for column in ("announced", "bylaw_version_id", "discharge_body", "kind"):
        op.drop_column("committee_decisions", column)

    for column in ("motion_by", "received_on", "is_motion"):
        op.drop_column("committee_topics", column)

    op.drop_constraint(
        op.f("ck_committee_meetings_head_counts"), "committee_meetings", type_="check"
    )
    for column in ("guests", "voters_present", "published_on"):
        op.drop_column("committee_meetings", column)

    for table in ASSEMBLY_TABLES:
        op.drop_constraint(op.f(f"ck_{table}_assembly_days"), table, type_="check")
        for column in ("extraordinary", "motion_days", "notice_form", "notice_days", "kind"):
            op.drop_column(table, column)
