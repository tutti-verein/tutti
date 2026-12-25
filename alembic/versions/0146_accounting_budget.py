# SPDX-License-Identifier: AGPL-3.0-or-later
"""Groups of ledger accounts and the budget

Refs #701

The groups order the chart of accounts for the budget and the report for the assembly (#703). A
club gets those of the shipped chart when it loads the chart, nothing is filled in here.

Revision ID: 0146
Revises: 0145
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0146"
down_revision: str | None = "0145"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the groups and the budget lines and lets a ledger account name its group."""
    op.create_table(
        "accounting_ledger_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "direction",
            sa.Enum("in", "out", "transfer", name="entrydirection", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "direction <> 'transfer'", name=op.f("ck_accounting_ledger_groups_has_side")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_ledger_groups_account_id_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_ledger_groups")),
        sa.UniqueConstraint(
            "account_id", "direction", "name", name="uq_accounting_ledger_groups_account_id_name"
        ),
    )
    op.create_table(
        "accounting_budget_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("fiscal_year_id", sa.Uuid(), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=True),
        sa.Column("ledger_group_id", sa.Uuid(), nullable=True),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("note", sa.String(length=200), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(ledger_account_id IS NULL) <> (ledger_group_id IS NULL)",
            name=op.f("ck_accounting_budget_lines_account_or_group"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_accounting_budget_lines_amount_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_budget_lines_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_budget_lines_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["fiscal_year_id"],
            ["accounting_fiscal_years.id"],
            name=op.f("fk_accounting_budget_lines_fiscal_year_id_accounting_fiscal_years"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_budget_lines_ledger_account_id_accounting_ledger_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_group_id"],
            ["accounting_ledger_groups.id"],
            name=op.f("fk_accounting_budget_lines_ledger_group_id_accounting_ledger_groups"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_budget_lines")),
        sa.UniqueConstraint(
            "fiscal_year_id",
            "ledger_account_id",
            "ledger_group_id",
            "cost_center_id",
            name="uq_accounting_budget_lines_target",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        op.f("ix_accounting_budget_lines_account_id"),
        "accounting_budget_lines",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_budget_lines_cost_center_id"),
        "accounting_budget_lines",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_budget_lines_ledger_account_id"),
        "accounting_budget_lines",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_budget_lines_ledger_group_id"),
        "accounting_budget_lines",
        ["ledger_group_id"],
        unique=False,
    )
    op.add_column(
        "accounting_ledger_accounts", sa.Column("ledger_group_id", sa.Uuid(), nullable=True)
    )
    op.create_index(
        op.f("ix_accounting_ledger_accounts_ledger_group_id"),
        "accounting_ledger_accounts",
        ["ledger_group_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_accounting_ledger_accounts_ledger_group_id_accounting_ledger_groups"),
        "accounting_ledger_accounts",
        "accounting_ledger_groups",
        ["ledger_group_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops both tables, plans and groups are lost."""
    op.drop_constraint(
        op.f("fk_accounting_ledger_accounts_ledger_group_id_accounting_ledger_groups"),
        "accounting_ledger_accounts",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_accounting_ledger_accounts_ledger_group_id"),
        table_name="accounting_ledger_accounts",
    )
    op.drop_column("accounting_ledger_accounts", "ledger_group_id")
    op.drop_index(
        op.f("ix_accounting_budget_lines_ledger_group_id"), table_name="accounting_budget_lines"
    )
    op.drop_index(
        op.f("ix_accounting_budget_lines_ledger_account_id"), table_name="accounting_budget_lines"
    )
    op.drop_index(
        op.f("ix_accounting_budget_lines_cost_center_id"), table_name="accounting_budget_lines"
    )
    op.drop_index(
        op.f("ix_accounting_budget_lines_account_id"), table_name="accounting_budget_lines"
    )
    op.drop_table("accounting_budget_lines")
    op.drop_table("accounting_ledger_groups")
