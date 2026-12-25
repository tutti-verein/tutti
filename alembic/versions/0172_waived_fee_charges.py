# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a club waive an open fee

A charge gets a third state beside open and paid, with the day and the reason.

Refs #1225

Revision ID: 0172
Revises: 0171
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0172"
down_revision: str | None = "0171"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "register_fee_charges"
STATUS = f"ck_{TABLE}_status"
WAIVED = f"ck_{TABLE}_waived"


def upgrade() -> None:
    """Adds the state and its columns; what is charged stays as it is."""
    op.add_column(TABLE, sa.Column("waived_on", sa.Date(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("waive_reason", sa.String(length=200), server_default="", nullable=False),
    )
    op.drop_constraint(op.f(STATUS), TABLE, type_="check")
    op.create_check_constraint(op.f(STATUS), TABLE, "status IN ('open', 'paid', 'waived')")
    op.create_check_constraint(
        op.f(WAIVED),
        TABLE,
        "(status = 'waived') = (waived_on IS NOT NULL) "
        "AND (status = 'waived' OR waive_reason = '')",
    )


def downgrade() -> None:
    """Opens waived charges again, day and reason are lost; no run collects them by itself."""
    op.drop_constraint(op.f(WAIVED), TABLE, type_="check")
    op.execute(f"UPDATE {TABLE} SET status = 'open', to_collect = false WHERE status = 'waived'")
    op.drop_constraint(op.f(STATUS), TABLE, type_="check")
    op.create_check_constraint(op.f(STATUS), TABLE, "status IN ('open', 'paid')")
    op.drop_column(TABLE, "waive_reason")
    op.drop_column(TABLE, "waived_on")
