# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add purchase data and the receipt reference to score sets

Revision ID: 0036
Revises: 0035
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the nullable purchase and receipt columns and the cost check to ``score_sets``."""
    op.add_column("score_sets", sa.Column("purchase_date", sa.Date(), nullable=True))
    op.add_column("score_sets", sa.Column("purchase_shop", sa.String(), nullable=True))
    op.add_column("score_sets", sa.Column("invoice_number", sa.String(), nullable=True))
    op.add_column(
        "score_sets", sa.Column("purchase_cost", sa.Numeric(precision=10, scale=2), nullable=True)
    )
    op.add_column("score_sets", sa.Column("receipt_stored_name", sa.String(), nullable=True))
    op.add_column("score_sets", sa.Column("receipt_filename", sa.String(), nullable=True))
    op.add_column("score_sets", sa.Column("receipt_content_type", sa.String(), nullable=True))
    op.add_column("score_sets", sa.Column("receipt_size_bytes", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_score_sets_purchase_cost_not_negative"), "score_sets", "purchase_cost >= 0"
    )


def downgrade() -> None:
    """Drops the check and the columns again; the stored purchase data is lost."""
    op.drop_constraint(
        op.f("ck_score_sets_purchase_cost_not_negative"), "score_sets", type_="check"
    )
    for column in (
        "receipt_size_bytes",
        "receipt_content_type",
        "receipt_filename",
        "receipt_stored_name",
        "purchase_cost",
        "invoice_number",
        "purchase_shop",
        "purchase_date",
    ):
        op.drop_column("score_sets", column)
