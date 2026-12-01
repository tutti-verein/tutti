# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give every piece to an account; an empty account means the reference catalog

Revision ID: 0028
Revises: 0027
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``pieces.account_id`` and hangs every existing piece on the account of its groups.

    An installation has exactly one account at this point (migration 0027 created "Standard"),
    so the catalog stays shared between its groups as before.
    """
    # The column stays nullable on purpose: NULL means "reference catalog of the operator"
    op.add_column("pieces", sa.Column("account_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE pieces SET account_id = (SELECT id FROM accounts ORDER BY created_at, id LIMIT 1)"
    )
    op.create_foreign_key(
        op.f("fk_pieces_account_id_accounts"), "pieces", "accounts", ["account_id"], ["id"]
    )
    op.create_index("ix_pieces_account_id", "pieces", ["account_id"])


def downgrade() -> None:
    """Drops the column, pieces are shared by all groups again."""
    op.drop_index("ix_pieces_account_id", table_name="pieces")
    op.drop_constraint(op.f("fk_pieces_account_id_accounts"), "pieces", type_="foreignkey")
    op.drop_column("pieces", "account_id")
