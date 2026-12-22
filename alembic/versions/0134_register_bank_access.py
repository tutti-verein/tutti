# SPDX-License-Identifier: AGPL-3.0-or-later
"""Log of the access to bank data of the member records

Refs #724

Creates ``register_bank_access``: who opened, changed, deleted or took bank data into an
information file, and when. No bank value is stored in it.

Revision ID: 0134
Revises: 0133
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0134"
down_revision: str | None = "0133"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table."""
    op.create_table(
        "register_bank_access",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("member_number", sa.String(length=40), server_default="", nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("user_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_bank_access_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_bank_access_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_register_bank_access_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_bank_access")),
    )
    op.create_index(
        "ix_register_bank_access_account_id_at", "register_bank_access", ["account_id", "at"]
    )


def downgrade() -> None:
    """Drops the table."""
    op.drop_index("ix_register_bank_access_account_id_at", table_name="register_bank_access")
    op.drop_table("register_bank_access")
