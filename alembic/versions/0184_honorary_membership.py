# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let an honour have several conditions and make somebody an honorary member

A new basis "conditions": each condition asks for years of membership and, if wanted, for years in
the offices the club picks for the honour; one of them is enough. Another switch says that the
honour is the honorary membership, so honorary members are not suggested for it again. Nothing
changes for the honours that are there.

Refs #1441

Revision ID: 0184
Revises: 0183
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0184"
down_revision: str | None = "0183"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HONOURS = "register_honours"
CONDITIONS = "register_honour_conditions"
OFFICES = "register_honour_offices"
OLD = (
    "active_years",
    "member_years",
    "function_years",
    "supporting_years",
    "total_years",
    "none",
)


def _rule(bases: Sequence[str], without_years: Sequence[str]) -> None:
    """Sets which bases a rule may have and which of them have no years and no limit.

    :param bases: All bases.
    :param without_years: Those whose honours have neither ``years`` nor ``max_years_after_end``.
    """
    listed = ", ".join(f"'{basis}'" for basis in bases)
    bare = ", ".join(f"'{basis}'" for basis in without_years)
    for name, rule in (
        ("basis", f"basis IN ({listed})"),
        (
            "rule",
            f"(basis IN ({bare}) AND years IS NULL) OR (basis NOT IN ({bare}) AND years > 0)",
        ),
        (
            "max_years_after_end",
            f"max_years_after_end IS NULL OR (max_years_after_end > 0 AND basis NOT IN ({bare}))",
        ),
    ):
        op.drop_constraint(op.f(f"ck_register_honours_{name}"), HONOURS, type_="check")
        op.create_check_constraint(op.f(f"ck_register_honours_{name}"), HONOURS, rule)


def upgrade() -> None:
    """Adds the basis, the switch and the tables of the conditions and the offices."""
    _rule((*OLD, "conditions"), ("none", "conditions"))
    op.add_column(
        HONOURS,
        sa.Column("grants_honorary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        CONDITIONS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("honour_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("member_years", sa.Integer(), nullable=False),
        sa.Column("office_years", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "member_years > 0 AND office_years >= 0",
            name=op.f("ck_register_honour_conditions_years"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_honour_conditions_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["honour_id"],
            ["register_honours.id"],
            name=op.f("fk_register_honour_conditions_honour_id_register_honours"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_honour_conditions")),
    )
    op.create_table(
        OFFICES,
        sa.Column("honour_id", sa.Uuid(), nullable=False),
        sa.Column("value_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_honour_offices_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["honour_id"],
            ["register_honours.id"],
            name=op.f("fk_register_honour_offices_honour_id_register_honours"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["value_id"],
            ["register_values.id"],
            name=op.f("fk_register_honour_offices_value_id_register_values"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("honour_id", "value_id", name=op.f("pk_register_honour_offices")),
    )
    for table, column in (
        (CONDITIONS, "account_id"),
        (CONDITIONS, "honour_id"),
        (OFFICES, "account_id"),
        (OFFICES, "value_id"),
    ):
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column])


def downgrade() -> None:
    """Drops the conditions; an honour that has some stays without a rule."""
    op.drop_table(OFFICES)
    op.drop_table(CONDITIONS)
    op.drop_column(HONOURS, "grants_honorary")
    # An honour without a rule cannot leave out the time in another club either
    op.execute(
        "UPDATE register_honours SET basis = 'none', own_club_only = false "
        "WHERE basis = 'conditions'"
    )
    _rule(OLD, ("none",))
