# SPDX-License-Identifier: AGPL-3.0-or-later
"""Consents and change notices of the own master sheet

Refs #715

Creates ``register_consents`` (what a person consented to, with when and by whom it was last
changed) and ``register_change_notices`` (a note for the keeper that a member changed a part of
their own sheet, without the values).

Revision ID: 0125
Revises: 0124
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0125"
down_revision: str | None = "0124"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the tables of the consents and the change notices."""
    op.create_table(
        "register_consents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("granted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_by_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('photo_web', 'photo_tutti', 'association', 'birthday')",
            name=op.f("ck_register_consents_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_consents_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_id"],
            ["users.id"],
            name=op.f("fk_register_consents_changed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_consents")),
        sa.UniqueConstraint("person_id", "kind", name=op.f("uq_register_consents_person_kind")),
    )
    op.create_index(op.f("ix_register_consents_person_id"), "register_consents", ["person_id"])
    op.create_table(
        "register_change_notices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("part", sa.String(length=16), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_by_id", sa.Uuid(), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_by_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "part IN ('address', 'contact', 'sharing', 'consent')",
            name=op.f("ck_register_change_notices_part"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_change_notices_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_change_notices_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_id"],
            ["users.id"],
            name=op.f("fk_register_change_notices_changed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["done_by_id"],
            ["users.id"],
            name=op.f("fk_register_change_notices_done_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_change_notices")),
    )
    op.create_index(
        op.f("ix_register_change_notices_account_id"), "register_change_notices", ["account_id"]
    )
    op.create_index(
        op.f("ix_register_change_notices_person_id"), "register_change_notices", ["person_id"]
    )
    # One open notice per person and part, also under concurrent changes
    op.create_index(
        "uq_register_change_notices_open",
        "register_change_notices",
        ["person_id", "part"],
        unique=True,
        postgresql_where=sa.text("done_at IS NULL"),
    )


def downgrade() -> None:
    """Drops the tables of the change notices and the consents."""
    op.drop_table("register_change_notices")
    op.drop_table("register_consents")
