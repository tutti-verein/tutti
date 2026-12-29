# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let honours count supporting years and the whole membership

Two new bases of the rule, the active years the whole membership asks for and a limit after the
end of the counted time. Honours that are there keep their rule: no minimum and no limit.
A person can also want no further honours (``no_honours``, off for everybody at first).

Refs #1404, #1410

Revision ID: 0179
Revises: 0178
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0179"
down_revision: str | None = "0178"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HONOURS = "register_honours"
PEOPLE = "register_people"
OLD = ("active_years", "member_years", "function_years", "none")
NEW = ("supporting_years", "total_years")


def _allow(bases: Sequence[str]) -> None:
    """Sets which bases a rule may have.

    :param bases: The values.
    """
    listed = ", ".join(f"'{basis}'" for basis in bases)
    op.drop_constraint(op.f("ck_register_honours_basis"), HONOURS, type_="check")
    op.create_check_constraint(op.f("ck_register_honours_basis"), HONOURS, f"basis IN ({listed})")


def upgrade() -> None:
    """Adds the bases, the two parts of the rule and the note on the person."""
    _allow(OLD + NEW)
    op.add_column(
        HONOURS,
        sa.Column("min_active_years", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(HONOURS, sa.Column("max_years_after_end", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_register_honours_min_active_years"),
        HONOURS,
        "min_active_years = 0 OR (min_active_years > 0 AND basis = 'total_years')",
    )
    op.create_check_constraint(
        op.f("ck_register_honours_max_years_after_end"),
        HONOURS,
        "max_years_after_end IS NULL OR (max_years_after_end > 0 AND basis <> 'none')",
    )
    op.add_column(
        PEOPLE,
        sa.Column("no_honours", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Drops both parts and the note; an honour with a new basis stays without a rule."""
    op.drop_column(PEOPLE, "no_honours")
    op.drop_constraint(op.f("ck_register_honours_max_years_after_end"), HONOURS, type_="check")
    op.drop_constraint(op.f("ck_register_honours_min_active_years"), HONOURS, type_="check")
    op.drop_column(HONOURS, "max_years_after_end")
    op.drop_column(HONOURS, "min_active_years")
    op.execute(
        "UPDATE register_honours SET basis = 'none', years = NULL "
        "WHERE basis IN ('supporting_years', 'total_years')"
    )
    _allow(OLD)
