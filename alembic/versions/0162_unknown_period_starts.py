# SPDX-License-Identifier: AGPL-3.0-or-later
"""Allow periods and qualifications without a known day

Lists of other programs name a status, an area or a course without the day it began. The day is
now empty then, as it could be for an instrument before.

Refs #722

Revision ID: 0162
Revises: 0161
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0162"
down_revision: str | None = "0161"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("register_status_periods", "valid_from"),
    ("register_area_periods", "valid_from"),
    ("register_function_periods", "valid_from"),
    ("register_qualifications", "obtained_on"),
)


def upgrade() -> None:
    """Drops the obligation of the four columns; the rows stay as they are."""
    for table, column in COLUMNS:
        op.alter_column(table, column, existing_type=sa.Date(), nullable=True)


def downgrade() -> None:
    """Requires a day again; an unknown one becomes 1 January 1900, or the end when earlier."""
    for table, column in COLUMNS:
        op.execute(
            f"UPDATE {table} SET {column} = LEAST(DATE '1900-01-01', valid_to) "
            f"WHERE {column} IS NULL"
        )
        op.alter_column(table, column, existing_type=sa.Date(), nullable=False)
