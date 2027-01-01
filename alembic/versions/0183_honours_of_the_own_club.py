# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tell the time in another club and the last honour of a club apart

A status can stand for the time in another club of the association and an honour can leave that
time out. Two settings of the club say that an active honour stands for the supporting steps up
to the same years, and that honorary members get no further honours of the club. Everything is
off at first, so the honours falling due stay as they are.

Refs #1440, #1442

Revision ID: 0183
Revises: 0182
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0183"
down_revision: str | None = "0182"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALUES = "register_values"
HONOURS = "register_honours"
SETTINGS = "register_settings"


def _switch(name: str) -> sa.Column:
    """Describes a new switch that is off in every row.

    :param name: Name of the column.
    :return: The column.
    """
    return sa.Column(name, sa.Boolean(), server_default=sa.text("false"), nullable=False)


def upgrade() -> None:
    """Adds the switch of a status, the one of an honour and the two settings."""
    op.add_column(VALUES, _switch("other_club"))
    op.create_check_constraint(
        op.f("ck_register_values_other_club_of_status"),
        VALUES,
        "NOT other_club OR kind = 'status'",
    )
    op.add_column(HONOURS, _switch("own_club_only"))
    op.create_check_constraint(
        op.f("ck_register_honours_own_club_only"),
        HONOURS,
        "NOT own_club_only OR basis NOT IN ('none', 'function_years')",
    )
    op.add_column(SETTINGS, _switch("active_covers_supporting"))
    op.add_column(SETTINGS, _switch("honorary_ends_club_honours"))


def downgrade() -> None:
    """Drops the switches; the time in another club counts for every honour again."""
    op.drop_column(SETTINGS, "honorary_ends_club_honours")
    op.drop_column(SETTINGS, "active_covers_supporting")
    op.drop_constraint(op.f("ck_register_honours_own_club_only"), HONOURS, type_="check")
    op.drop_column(HONOURS, "own_club_only")
    op.drop_constraint(op.f("ck_register_values_other_club_of_status"), VALUES, type_="check")
    op.drop_column(VALUES, "other_club")
