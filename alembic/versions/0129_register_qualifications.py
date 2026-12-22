# SPDX-License-Identifier: AGPL-3.0-or-later
"""Qualifications and teacher data of the people of the card index

Refs #718

Adds ``register_qualifications`` (a badge, course or card of a person with its day, expiry and
proof in the file store) and ``register_teachers`` (instruments, students, weekly hours and
hourly rate of a person who teaches).

Revision ID: 0129
Revises: 0128
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0129"
down_revision: str | None = "0128"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table of the qualifications and the table of the teacher data."""
    op.create_table(
        "register_qualifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("kind_value_id", sa.Uuid(), nullable=False),
        sa.Column("obtained_on", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.Column("proof_key", sa.String(length=255), nullable=True),
        sa.Column("proof_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("proof_type", sa.String(length=64), server_default="", nullable=False),
        sa.Column("proof_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= obtained_on",
            name=op.f("ck_register_qualifications_order"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_qualifications_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_qualifications_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["kind_value_id"],
            ["register_values.id"],
            name=op.f("fk_register_qualifications_kind_value_id_register_values"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_register_qualifications_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_qualifications")),
    )
    op.create_index(
        op.f("ix_register_qualifications_account_id"), "register_qualifications", ["account_id"]
    )
    op.create_index(
        op.f("ix_register_qualifications_person_id"), "register_qualifications", ["person_id"]
    )
    op.create_index(
        op.f("ix_register_qualifications_kind_value_id"),
        "register_qualifications",
        ["kind_value_id"],
    )
    op.create_table(
        "register_teachers",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("instruments", sa.String(length=255), server_default="", nullable=False),
        sa.Column("students", sa.Integer(), nullable=True),
        sa.Column("weekly_hours", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("hourly_rate", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "students IS NULL OR students >= 0", name=op.f("ck_register_teachers_students")
        ),
        sa.CheckConstraint(
            "weekly_hours IS NULL OR weekly_hours >= 0",
            name=op.f("ck_register_teachers_weekly_hours"),
        ),
        sa.CheckConstraint(
            "hourly_rate IS NULL OR hourly_rate >= 0", name=op.f("ck_register_teachers_hourly_rate")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_teachers_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_teachers_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("person_id", name=op.f("pk_register_teachers")),
    )
    op.create_index(op.f("ix_register_teachers_account_id"), "register_teachers", ["account_id"])


def downgrade() -> None:
    """Drops both tables with everything in them."""
    op.drop_table("register_teachers")
    op.drop_table("register_qualifications")
