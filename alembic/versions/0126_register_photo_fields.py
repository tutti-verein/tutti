# SPDX-License-Identifier: AGPL-3.0-or-later
"""Photo size and custom fields of the card index

Refs #716

Adds ``register_people.photo_size_bytes`` (the size of the photo, counted in the storage of the
account), the tables ``register_fields`` (the custom fields of a club) and
``register_field_values`` (their values per person) and the change part ``photo`` for the notices
of "Meine Daten".

Revision ID: 0126
Revises: 0125
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0126"
down_revision: str | None = "0125"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the photo size, the two field tables and widens the check of the change parts."""
    op.add_column(
        "register_people",
        sa.Column("photo_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.create_table(
        "register_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column(
            "choices",
            postgresql.ARRAY(sa.String(length=120)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("visibility", sa.String(length=16), server_default="lesen", nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('text', 'number', 'date', 'bool', 'choice')",
            name=op.f("ck_register_fields_kind"),
        ),
        sa.CheckConstraint(
            "visibility IN ('lesen', 'bearbeiten')", name=op.f("ck_register_fields_visibility")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fields_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_fields")),
    )
    op.create_index(
        "uq_register_fields_account_name",
        "register_fields",
        ["account_id", sa.text("lower(name)")],
        unique=True,
    )
    op.create_table(
        "register_field_values",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("field_id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_field_values_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["field_id"],
            ["register_fields.id"],
            name=op.f("fk_register_field_values_field_id_register_fields"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_field_values")),
        sa.UniqueConstraint(
            "person_id", "field_id", name=op.f("uq_register_field_values_person_field")
        ),
    )
    op.create_index(
        op.f("ix_register_field_values_person_id"), "register_field_values", ["person_id"]
    )
    op.create_index(
        op.f("ix_register_field_values_field_id"), "register_field_values", ["field_id"]
    )
    op.drop_constraint(op.f("ck_register_change_notices_part"), "register_change_notices", "check")
    op.create_check_constraint(
        op.f("ck_register_change_notices_part"),
        "register_change_notices",
        "part IN ('address', 'contact', 'sharing', 'consent', 'photo')",
    )


def downgrade() -> None:
    """Drops the field tables and the photo size; notices of the part ``photo`` are deleted."""
    op.execute("DELETE FROM register_change_notices WHERE part = 'photo'")
    op.drop_constraint(op.f("ck_register_change_notices_part"), "register_change_notices", "check")
    op.create_check_constraint(
        op.f("ck_register_change_notices_part"),
        "register_change_notices",
        "part IN ('address', 'contact', 'sharing', 'consent')",
    )
    op.drop_table("register_field_values")
    op.drop_table("register_fields")
    op.drop_column("register_people", "photo_size_bytes")
