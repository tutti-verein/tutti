# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans to people of the member records

Refs #721

Adds the recipient kind ``register`` and ``loans.recipient_register_person_id``: a loan can go to a
person of the member records who has no login (a child of the youth band). The name is kept on the
loan like for a member, so the loan reads right after the person was deleted.

Revision ID: 0132
Revises: 0131
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0132"
down_revision: str | None = "0131"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allows the new kind and adds the column with its key."""
    op.drop_constraint(op.f("ck_loans_recipientkind"), "loans", type_="check")
    op.create_check_constraint(
        op.f("ck_loans_recipientkind"), "loans", "recipient_kind IN ('member', 'text', 'register')"
    )
    op.add_column("loans", sa.Column("recipient_register_person_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_loans_recipient_register_person_id_register_people",
        "loans",
        "register_people",
        ["recipient_register_person_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_loans_recipient_register_person_id", "loans", ["recipient_register_person_id"]
    )


def downgrade() -> None:
    """Turns register recipients into free text and removes the column."""
    op.drop_index("ix_loans_recipient_register_person_id", table_name="loans")
    op.drop_constraint(
        "fk_loans_recipient_register_person_id_register_people", "loans", type_="foreignkey"
    )
    op.drop_column("loans", "recipient_register_person_id")
    op.execute("UPDATE loans SET recipient_kind = 'text' WHERE recipient_kind = 'register'")
    op.drop_constraint(op.f("ck_loans_recipientkind"), "loans", type_="check")
    op.create_check_constraint(
        op.f("ck_loans_recipientkind"), "loans", "recipient_kind IN ('member', 'text')"
    )
