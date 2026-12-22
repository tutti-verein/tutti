# SPDX-License-Identifier: AGPL-3.0-or-later
"""Catalogue of honours and the honours of the people of the card index

Refs #717

Adds ``register_honours`` (the catalogue of a club: name, issuer, rule) and
``register_person_honours`` (planned or awarded honours of a person, with the certificate in the
file store).

Revision ID: 0128
Revises: 0127
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0128"
down_revision: str | None = "0127"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the catalogue table and the table of the honours of the people."""
    op.create_table(
        "register_honours",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("issuer", sa.String(length=16), server_default="verein", nullable=False),
        sa.Column("basis", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("years", sa.Integer(), nullable=True),
        sa.Column("function_value_id", sa.Uuid(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "issuer IN ('verband', 'verein', 'kreis')", name=op.f("ck_register_honours_issuer")
        ),
        sa.CheckConstraint(
            "basis IN ('active_years', 'member_years', 'function_years', 'none')",
            name=op.f("ck_register_honours_basis"),
        ),
        sa.CheckConstraint(
            "(basis = 'none' AND years IS NULL) OR (basis <> 'none' AND years > 0)",
            name=op.f("ck_register_honours_rule"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_honours_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["function_value_id"],
            ["register_values.id"],
            name=op.f("fk_register_honours_function_value_id_register_values"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_honours")),
    )
    op.create_index(
        "uq_register_honours_account_name",
        "register_honours",
        ["account_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_table(
        "register_person_honours",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("honour_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("awarded_on", sa.Date(), nullable=True),
        sa.Column("occasion", sa.String(length=200), server_default="", nullable=False),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.Column("certificate_key", sa.String(length=255), nullable=True),
        sa.Column("certificate_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("certificate_type", sa.String(length=64), server_default="", nullable=False),
        sa.Column(
            "certificate_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('planned', 'awarded')", name=op.f("ck_register_person_honours_state")
        ),
        sa.CheckConstraint(
            "(state = 'planned' AND year IS NOT NULL) OR "
            "(state = 'awarded' AND awarded_on IS NOT NULL)",
            name=op.f("ck_register_person_honours_dated"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_person_honours_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_person_honours_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["honour_id"],
            ["register_honours.id"],
            name=op.f("fk_register_person_honours_honour_id_register_honours"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_register_person_honours_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_person_honours")),
        sa.UniqueConstraint(
            "person_id", "honour_id", name=op.f("uq_register_person_honours_person_honour")
        ),
    )
    op.create_index(
        op.f("ix_register_person_honours_account_id"), "register_person_honours", ["account_id"]
    )
    op.create_index(
        op.f("ix_register_person_honours_person_id"), "register_person_honours", ["person_id"]
    )
    op.create_index(
        op.f("ix_register_person_honours_honour_id"), "register_person_honours", ["honour_id"]
    )


def downgrade() -> None:
    """Drops the honour tables with everything in them."""
    op.drop_table("register_person_honours")
    op.drop_table("register_honours")
