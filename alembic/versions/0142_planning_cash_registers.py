# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cash registers of events

Refs #698

Registers of a project with their kinds of income, counts, expenses, people and confirmations; a
proposal of the bookkeeping learns the money account.

Revision ID: 0142
Revises: 0141
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0142"
down_revision: str | None = "0141"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the tables and adds the columns that point to them."""
    op.create_table(
        "planning_cash_registers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("area_id", sa.Uuid(), nullable=True),
        sa.Column("money_account_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("open", "closed", name="cashregisterstatus", native_enum=False, length=16),
            server_default="open",
            nullable=False,
        ),
        sa.Column("split_basis", sa.String(length=300), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("protocol_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["area_id"],
            ["planning_shift_areas.id"],
            name=op.f("fk_planning_cash_registers_area_id_planning_shift_areas"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_registers_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_planning_cash_registers_money_account_id_accounting_money_accounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_cash_registers_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["protocol_id"],
            ["planning_attachments.id"],
            name=op.f("fk_planning_cash_registers_protocol_id_planning_attachments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_registers")),
    )
    op.create_index(
        op.f("ix_planning_cash_registers_area_id"),
        "planning_cash_registers",
        ["area_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_registers_group_id"),
        "planning_cash_registers",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_registers_money_account_id"),
        "planning_cash_registers",
        ["money_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_planning_cash_registers_project_id_position",
        "planning_cash_registers",
        ["project_id", "position"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_registers_protocol_id"),
        "planning_cash_registers",
        ["protocol_id"],
        unique=False,
    )
    op.create_table(
        "planning_cash_confirmations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("counted", sa.Boolean(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_confirmations_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_cash_confirmations_register_id_planning_cash_registers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_planning_cash_confirmations_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_confirmations")),
        sa.UniqueConstraint(
            "register_id", "user_id", name="uq_planning_cash_confirmations_register_id_user_id"
        ),
    )
    op.create_index(
        op.f("ix_planning_cash_confirmations_group_id"),
        "planning_cash_confirmations",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_confirmations_user_id"),
        "planning_cash_confirmations",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "planning_cash_counts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("float", "skim", "final", name="cashcountkind", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column(
            "pieces",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_planning_cash_counts_amount_not_negative")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_planning_cash_counts_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_counts_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_cash_counts_register_id_planning_cash_registers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_counts")),
    )
    op.create_index(
        op.f("ix_planning_cash_counts_group_id"), "planning_cash_counts", ["group_id"], unique=False
    )
    op.create_index(
        "ix_planning_cash_counts_register_id_counted_at",
        "planning_cash_counts",
        ["register_id", "counted_at"],
        unique=False,
    )
    op.create_index(
        "uq_planning_cash_counts_register_id_kind",
        "planning_cash_counts",
        ["register_id", "kind"],
        unique=True,
        postgresql_where=sa.text("kind <> 'skim'"),
    )
    op.create_table(
        "planning_cash_expenses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.String(length=200), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("receipt_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_planning_cash_expenses_amount_positive")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_planning_cash_expenses_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_expenses_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id"],
            ["planning_attachments.id"],
            name=op.f("fk_planning_cash_expenses_receipt_id_planning_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_cash_expenses_register_id_planning_cash_registers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_expenses")),
    )
    op.create_index(
        op.f("ix_planning_cash_expenses_group_id"),
        "planning_cash_expenses",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_expenses_receipt_id"),
        "planning_cash_expenses",
        ["receipt_id"],
        unique=False,
    )
    op.create_index(
        "ix_planning_cash_expenses_register_id_created_at",
        "planning_cash_expenses",
        ["register_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "planning_cash_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=100), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=True),
        sa.Column(
            "sphere",
            sa.Enum(
                "ideal",
                "asset_management",
                "purpose_business",
                "commercial",
                name="sphere",
                native_enum=False,
            ),
            nullable=True,
        ),
        sa.Column(
            "tax_key",
            sa.Enum(
                "not_taxable",
                "exempt",
                "exempt_counting",
                "small_business",
                "output_reduced",
                "output_standard",
                "input_reduced",
                "input_standard",
                "reverse_charge",
                "no_input_tax",
                name="taxkey",
                native_enum=False,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_planning_cash_lines_amount_not_negative")),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_lines_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_planning_cash_lines_ledger_account_id_accounting_ledger_accounts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_cash_lines_register_id_planning_cash_registers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_lines")),
    )
    op.create_index(
        op.f("ix_planning_cash_lines_group_id"), "planning_cash_lines", ["group_id"], unique=False
    )
    op.create_index(
        op.f("ix_planning_cash_lines_ledger_account_id"),
        "planning_cash_lines",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_planning_cash_lines_register_id_position",
        "planning_cash_lines",
        ["register_id", "position"],
        unique=False,
    )
    op.create_table(
        "planning_cash_people",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=True),
        sa.Column("count_id", sa.Uuid(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.CheckConstraint(
            "(register_id IS NULL) <> (count_id IS NULL)",
            name=op.f("ck_planning_cash_people_one_parent"),
        ),
        sa.ForeignKeyConstraint(
            ["count_id"],
            ["planning_cash_counts.id"],
            name=op.f("fk_planning_cash_people_count_id_planning_cash_counts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_cash_people_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_planning_cash_people_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_cash_people_register_id_planning_cash_registers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_cash_people")),
    )
    op.create_index(
        op.f("ix_planning_cash_people_count_id"), "planning_cash_people", ["count_id"], unique=False
    )
    op.create_index(
        op.f("ix_planning_cash_people_group_id"), "planning_cash_people", ["group_id"], unique=False
    )
    op.create_index(
        op.f("ix_planning_cash_people_membership_id"),
        "planning_cash_people",
        ["membership_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_cash_people_register_id"),
        "planning_cash_people",
        ["register_id"],
        unique=False,
    )
    op.add_column("accounting_proposals", sa.Column("money_account_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_accounting_proposals_money_account_id"),
        "accounting_proposals",
        ["money_account_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_accounting_proposals_money_account_id_accounting_money_accounts"),
        "accounting_proposals",
        "accounting_money_accounts",
        ["money_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("planning_attachments", sa.Column("cash_register_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_planning_attachments_cash_register_id"),
        "planning_attachments",
        ["cash_register_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_planning_attachments_cash_register_id_planning_cash_registers"),
        "planning_attachments",
        "planning_cash_registers",
        ["cash_register_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    """Drops the registers with everything counted; their files stay in the file store."""
    # A receipt without its register would show among the documents of the project
    op.execute("DELETE FROM planning_attachments WHERE cash_register_id IS NOT NULL")
    op.drop_constraint(
        op.f("fk_planning_attachments_cash_register_id_planning_cash_registers"),
        "planning_attachments",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_planning_attachments_cash_register_id"), table_name="planning_attachments"
    )
    op.drop_column("planning_attachments", "cash_register_id")
    op.drop_constraint(
        op.f("fk_accounting_proposals_money_account_id_accounting_money_accounts"),
        "accounting_proposals",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_accounting_proposals_money_account_id"), table_name="accounting_proposals"
    )
    op.drop_column("accounting_proposals", "money_account_id")
    op.drop_index(op.f("ix_planning_cash_people_register_id"), table_name="planning_cash_people")
    op.drop_index(op.f("ix_planning_cash_people_membership_id"), table_name="planning_cash_people")
    op.drop_index(op.f("ix_planning_cash_people_group_id"), table_name="planning_cash_people")
    op.drop_index(op.f("ix_planning_cash_people_count_id"), table_name="planning_cash_people")
    op.drop_table("planning_cash_people")
    op.drop_index("ix_planning_cash_lines_register_id_position", table_name="planning_cash_lines")
    op.drop_index(
        op.f("ix_planning_cash_lines_ledger_account_id"), table_name="planning_cash_lines"
    )
    op.drop_index(op.f("ix_planning_cash_lines_group_id"), table_name="planning_cash_lines")
    op.drop_table("planning_cash_lines")
    op.drop_index(
        "ix_planning_cash_expenses_register_id_created_at", table_name="planning_cash_expenses"
    )
    op.drop_index(op.f("ix_planning_cash_expenses_receipt_id"), table_name="planning_cash_expenses")
    op.drop_index(op.f("ix_planning_cash_expenses_group_id"), table_name="planning_cash_expenses")
    op.drop_table("planning_cash_expenses")
    op.drop_index(
        "uq_planning_cash_counts_register_id_kind",
        table_name="planning_cash_counts",
        postgresql_where=sa.text("kind <> 'skim'"),
    )
    op.drop_index(
        "ix_planning_cash_counts_register_id_counted_at", table_name="planning_cash_counts"
    )
    op.drop_index(op.f("ix_planning_cash_counts_group_id"), table_name="planning_cash_counts")
    op.drop_table("planning_cash_counts")
    op.drop_index(
        op.f("ix_planning_cash_confirmations_user_id"), table_name="planning_cash_confirmations"
    )
    op.drop_index(
        op.f("ix_planning_cash_confirmations_group_id"), table_name="planning_cash_confirmations"
    )
    op.drop_table("planning_cash_confirmations")
    op.drop_index(
        op.f("ix_planning_cash_registers_protocol_id"), table_name="planning_cash_registers"
    )
    op.drop_index(
        "ix_planning_cash_registers_project_id_position", table_name="planning_cash_registers"
    )
    op.drop_index(
        op.f("ix_planning_cash_registers_money_account_id"), table_name="planning_cash_registers"
    )
    op.drop_index(op.f("ix_planning_cash_registers_group_id"), table_name="planning_cash_registers")
    op.drop_index(op.f("ix_planning_cash_registers_area_id"), table_name="planning_cash_registers")
    op.drop_table("planning_cash_registers")
