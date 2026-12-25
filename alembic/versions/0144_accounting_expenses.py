# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expense claims of members

Refs #699

Claims with their receipt, payment files for the bank and the remembered bank data of a member; the
limit for a second approval and the reference a bank gives back with a payment.

Revision ID: 0144
Revises: 0143
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0144"
down_revision: str | None = "0143"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the tables and adds the columns."""
    op.create_table(
        "accounting_expense_payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=35), nullable=False),
        sa.Column("execute_on", sa.Date(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_expense_payments_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_payments_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_expense_payments_money_account_id_accounting_money_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_expense_payments")),
        sa.UniqueConstraint("reference", name="uq_accounting_expense_payments_reference"),
    )
    op.create_index(
        "ix_accounting_expense_payments_account_id",
        "accounting_expense_payments",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_expense_payments_money_account_id"),
        "accounting_expense_payments",
        ["money_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_payout_details",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("iban_token", sa.Text(), nullable=False),
        sa.Column("iban_hint", sa.String(length=40), nullable=False),
        sa.Column("account_holder", sa.String(length=70), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_payout_details_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_accounting_payout_details_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "user_id", name=op.f("pk_accounting_payout_details")),
    )
    op.create_index(
        op.f("ix_accounting_payout_details_user_id"),
        "accounting_payout_details",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "accounting_expense_claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("member_name", sa.String(length=200), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "submitted",
                "question",
                "second_approval",
                "approved",
                "handed_over",
                "reimbursed",
                "rejected",
                "donated",
                name="expensestatus",
                native_enum=False,
                length=16,
            ),
            server_default="submitted",
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("spent_on", sa.Date(), nullable=False),
        sa.Column("purpose", sa.String(length=200), nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("account_holder", sa.String(length=70), server_default="", nullable=False),
        sa.Column("donate", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("storage_key", sa.String(length=300), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("question", sa.String(length=500), server_default="", nullable=False),
        sa.Column("answer", sa.String(length=500), server_default="", nullable=False),
        sa.Column("reason", sa.String(length=500), server_default="", nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_id", sa.Uuid(), nullable=True),
        sa.Column("second_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("second_approved_by_id", sa.Uuid(), nullable=True),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("told_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notice", sa.String(length=16), server_default="", nullable=False),
        sa.Column("notice_tries", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_accounting_expense_claims_amount_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_expense_claims_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_claims_approved_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_expense_claims_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_claims_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_expense_claims_ledger_account_id_accounting_ledger_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["accounting_expense_payments.id"],
            name=op.f("fk_accounting_expense_claims_payment_id_accounting_expense_payments"),
        ),
        sa.ForeignKeyConstraint(
            ["second_approved_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_claims_second_approved_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_claims_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_expense_claims")),
        sa.UniqueConstraint("account_id", "number", name="uq_accounting_expense_claims_number"),
    )
    op.create_index(
        "ix_accounting_expense_claims_account_id_status",
        "accounting_expense_claims",
        ["account_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_expense_claims_cost_center_id"),
        "accounting_expense_claims",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_expense_claims_ledger_account_id"),
        "accounting_expense_claims",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_expense_claims_notice",
        "accounting_expense_claims",
        ["notice"],
        unique=False,
        postgresql_where=sa.text("notice <> ''"),
    )
    op.create_index(
        op.f("ix_accounting_expense_claims_payment_id"),
        "accounting_expense_claims",
        ["payment_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_expense_claims_user_id",
        "accounting_expense_claims",
        ["user_id"],
        unique=False,
    )
    op.add_column(
        "accounting_bank_transactions",
        sa.Column("payment_reference", sa.String(length=35), server_default="", nullable=False),
    )
    op.add_column(
        "accounting_settings",
        sa.Column("second_approval_from", sa.Numeric(precision=10, scale=2), nullable=True),
    )
    op.add_column("accounting_settings", sa.Column("expenses_told_on", sa.Date(), nullable=True))


def downgrade() -> None:
    """Drops them again; the topic of the proposals is unknown before."""
    op.execute("DELETE FROM accounting_proposals WHERE source_kind = 'buchhaltung.expense'")
    op.execute("DELETE FROM accounting_proposal_accounts WHERE topic = 'expense'")
    op.drop_column("accounting_settings", "expenses_told_on")
    op.drop_column("accounting_settings", "second_approval_from")
    op.drop_column("accounting_bank_transactions", "payment_reference")
    op.drop_index("ix_accounting_expense_claims_user_id", table_name="accounting_expense_claims")
    op.drop_index(
        op.f("ix_accounting_expense_claims_payment_id"), table_name="accounting_expense_claims"
    )
    op.drop_index(
        "ix_accounting_expense_claims_notice",
        table_name="accounting_expense_claims",
        postgresql_where=sa.text("notice <> ''"),
    )
    op.drop_index(
        op.f("ix_accounting_expense_claims_ledger_account_id"),
        table_name="accounting_expense_claims",
    )
    op.drop_index(
        op.f("ix_accounting_expense_claims_cost_center_id"), table_name="accounting_expense_claims"
    )
    op.drop_index(
        "ix_accounting_expense_claims_account_id_status", table_name="accounting_expense_claims"
    )
    op.drop_table("accounting_expense_claims")
    op.drop_index(
        op.f("ix_accounting_payout_details_user_id"), table_name="accounting_payout_details"
    )
    op.drop_table("accounting_payout_details")
    op.drop_index(
        op.f("ix_accounting_expense_payments_money_account_id"),
        table_name="accounting_expense_payments",
    )
    op.drop_index(
        "ix_accounting_expense_payments_account_id", table_name="accounting_expense_payments"
    )
    op.drop_table("accounting_expense_payments")
