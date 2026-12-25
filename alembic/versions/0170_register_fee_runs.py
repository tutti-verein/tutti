# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the fee runs of the member records

A run charges the fees that fall due and collects them by direct debit: the runs with their kinds
and exclusions, what members owe, whose fee of which period is charged, the direct debits and their
charges. The club gets the bank account the debits are credited to, the bank data of a member say
whether the account changed since the mandate was signed.

Refs #720

Revision ID: 0170
Revises: 0165
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0170"
down_revision: str | None = "0165"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the tables and the columns of the settings."""
    op.create_table(
        "register_fee_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("due_from", sa.Date(), nullable=False),
        sa.Column("due_to", sa.Date(), nullable=False),
        sa.Column("collect_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("reference", sa.String(length=35), nullable=True),
        sa.Column("creditor_id", sa.String(length=35), server_default="", nullable=False),
        sa.Column("file_token", sa.Text(), server_default="", nullable=False),
        sa.Column("charge_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "charge_total",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("debit_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "debit_total",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_by_id", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status = 'draft' OR (reference IS NOT NULL AND closed_at IS NOT NULL)",
            name=op.f("ck_register_fee_runs_closed"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'closed', 'cancelled')", name=op.f("ck_register_fee_runs_status")
        ),
        sa.CheckConstraint("due_from <= due_to", name=op.f("ck_register_fee_runs_due_order")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_runs_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_id"],
            ["users.id"],
            name=op.f("fk_register_fee_runs_closed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_register_fee_runs_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_register_fee_runs_group_id_groups"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_fee_runs")),
        sa.UniqueConstraint("account_id", "reference", name="uq_register_fee_runs_reference"),
    )
    op.create_index(
        op.f("ix_register_fee_runs_account_id"), "register_fee_runs", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_register_fee_runs_group_id"), "register_fee_runs", ["group_id"], unique=False
    )
    op.create_table(
        "register_fee_debits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("payer_person_id", sa.Uuid(), nullable=True),
        sa.Column("payer_name", sa.String(length=250), nullable=False),
        sa.Column("payer_number", sa.String(length=32), nullable=False),
        sa.Column("holder_name", sa.String(length=250), nullable=False),
        sa.Column("mandate_reference", sa.String(length=35), nullable=False),
        sa.Column("mandate_date", sa.Date(), nullable=False),
        sa.Column("sequence", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("end_to_end_id", sa.String(length=35), nullable=False),
        sa.Column("purpose", sa.String(length=140), nullable=False),
        sa.Column("first_used_before", sa.Date(), nullable=True),
        sa.Column("last_used_before", sa.Date(), nullable=True),
        sa.Column("returned_on", sa.Date(), nullable=True),
        sa.Column("return_reason", sa.String(length=200), server_default="", nullable=False),
        sa.Column("return_fee", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.CheckConstraint(
            "sequence IN ('first', 'recurring')", name=op.f("ck_register_fee_debits_sequence")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_register_fee_debits_amount")),
        sa.CheckConstraint(
            "return_fee IS NULL OR return_fee >= 0", name=op.f("ck_register_fee_debits_return_fee")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_debits_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["payer_person_id"],
            ["register_people.id"],
            name=op.f("fk_register_fee_debits_payer_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["register_fee_runs.id"],
            name=op.f("fk_register_fee_debits_run_id_register_fee_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_fee_debits")),
        sa.UniqueConstraint(
            "account_id", "end_to_end_id", name="uq_register_fee_debits_end_to_end"
        ),
    )
    op.create_index(
        op.f("ix_register_fee_debits_account_id"),
        "register_fee_debits",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_debits_payer_person_id"),
        "register_fee_debits",
        ["payer_person_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_debits_run_id"), "register_fee_debits", ["run_id"], unique=False
    )
    op.create_table(
        "register_fee_run_exclusions",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_run_exclusions_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_fee_run_exclusions_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["register_fee_runs.id"],
            name=op.f("fk_register_fee_run_exclusions_run_id_register_fee_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "person_id", name=op.f("pk_register_fee_run_exclusions")),
    )
    op.create_index(
        op.f("ix_register_fee_run_exclusions_account_id"),
        "register_fee_run_exclusions",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_run_exclusions_person_id"),
        "register_fee_run_exclusions",
        ["person_id"],
        unique=False,
    )
    op.create_table(
        "register_fee_run_kinds",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("fee_kind_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_run_kinds_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fee_kind_id"],
            ["register_fee_kinds.id"],
            name=op.f("fk_register_fee_run_kinds_fee_kind_id_register_fee_kinds"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["register_fee_runs.id"],
            name=op.f("fk_register_fee_run_kinds_run_id_register_fee_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "fee_kind_id", name=op.f("pk_register_fee_run_kinds")),
    )
    op.create_index(
        op.f("ix_register_fee_run_kinds_account_id"),
        "register_fee_run_kinds",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_run_kinds_fee_kind_id"),
        "register_fee_run_kinds",
        ["fee_kind_id"],
        unique=False,
    )
    op.create_table(
        "register_fee_charges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("payer_person_id", sa.Uuid(), nullable=True),
        sa.Column("payer_name", sa.String(length=250), nullable=False),
        sa.Column("payer_number", sa.String(length=32), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("person_name", sa.String(length=250), nullable=False),
        sa.Column("person_number", sa.String(length=32), nullable=False),
        sa.Column("fee_kind_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=True),
        sa.Column("period_to", sa.Date(), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("to_collect", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("paid_via", sa.String(length=16), nullable=True),
        sa.Column("bank_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(status = 'paid') = (paid_on IS NOT NULL AND paid_via IS NOT NULL)",
            name=op.f("ck_register_fee_charges_paid"),
        ),
        sa.CheckConstraint(
            "paid_via IN ('direct_debit', 'transfer', 'cash')",
            name=op.f("ck_register_fee_charges_paid_via"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'paid')", name=op.f("ck_register_fee_charges_status")
        ),
        sa.CheckConstraint(
            "(fee_kind_id IS NULL) = (period_from IS NULL) "
            "AND (period_from IS NULL) = (period_to IS NULL)",
            name=op.f("ck_register_fee_charges_period"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_register_fee_charges_amount")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_charges_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["bank_transaction_id"],
            ["accounting_bank_transactions.id"],
            name=op.f("fk_register_fee_charges_bank_transaction_id_accounting_bank_transactions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fee_kind_id"],
            ["register_fee_kinds.id"],
            name=op.f("fk_register_fee_charges_fee_kind_id_register_fee_kinds"),
        ),
        sa.ForeignKeyConstraint(
            ["payer_person_id"],
            ["register_people.id"],
            name=op.f("fk_register_fee_charges_payer_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_fee_charges_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["register_fee_runs.id"],
            name=op.f("fk_register_fee_charges_run_id_register_fee_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_fee_charges")),
    )
    op.create_index(
        "ix_register_fee_charges_account_id_status",
        "register_fee_charges",
        ["account_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_charges_bank_transaction_id"),
        "register_fee_charges",
        ["bank_transaction_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_charges_fee_kind_id"),
        "register_fee_charges",
        ["fee_kind_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_charges_payer_person_id"),
        "register_fee_charges",
        ["payer_person_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_charges_person_id"),
        "register_fee_charges",
        ["person_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_charges_run_id"), "register_fee_charges", ["run_id"], unique=False
    )
    op.create_table(
        "register_fee_coverage",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("fee_kind_id", sa.Uuid(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("charge_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_coverage_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["charge_id"],
            ["register_fee_charges.id"],
            name=op.f("fk_register_fee_coverage_charge_id_register_fee_charges"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fee_kind_id"],
            ["register_fee_kinds.id"],
            name=op.f("fk_register_fee_coverage_fee_kind_id_register_fee_kinds"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_fee_coverage_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "person_id", "fee_kind_id", "period_from", name=op.f("pk_register_fee_coverage")
        ),
    )
    op.create_index(
        op.f("ix_register_fee_coverage_account_id"),
        "register_fee_coverage",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_coverage_charge_id"),
        "register_fee_coverage",
        ["charge_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_coverage_fee_kind_id"),
        "register_fee_coverage",
        ["fee_kind_id"],
        unique=False,
    )
    op.create_table(
        "register_fee_debit_charges",
        sa.Column("debit_id", sa.Uuid(), nullable=False),
        sa.Column("charge_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_debit_charges_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["charge_id"],
            ["register_fee_charges.id"],
            name=op.f("fk_register_fee_debit_charges_charge_id_register_fee_charges"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["debit_id"],
            ["register_fee_debits.id"],
            name=op.f("fk_register_fee_debit_charges_debit_id_register_fee_debits"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "debit_id", "charge_id", name=op.f("pk_register_fee_debit_charges")
        ),
    )
    op.create_index(
        op.f("ix_register_fee_debit_charges_account_id"),
        "register_fee_debit_charges",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_register_fee_debit_charges_charge_id"),
        "register_fee_debit_charges",
        ["charge_id"],
        unique=False,
    )
    op.create_index(
        "uq_register_fee_debit_charges_active",
        "register_fee_debit_charges",
        ["charge_id"],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    op.add_column(
        "register_bank_accounts",
        sa.Column(
            "mandate_outdated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "register_bank_accounts",
        sa.Column("last_mandate_reference", sa.String(length=35), nullable=True),
    )
    op.add_column(
        "register_bank_accounts", sa.Column("last_mandate_date", sa.Date(), nullable=True)
    )
    op.add_column(
        "register_settings", sa.Column("iban_token", sa.Text(), server_default="", nullable=False)
    )
    op.add_column(
        "register_settings",
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
    )
    op.add_column(
        "register_settings",
        sa.Column("account_holder", sa.String(length=100), server_default="", nullable=False),
    )


def downgrade() -> None:
    """Drops them again; what was charged and collected is lost."""
    op.drop_column("register_bank_accounts", "last_mandate_date")
    op.drop_column("register_bank_accounts", "last_mandate_reference")
    op.drop_column("register_bank_accounts", "mandate_outdated")
    op.drop_column("register_settings", "account_holder")
    op.drop_column("register_settings", "iban_hint")
    op.drop_column("register_settings", "iban_token")
    op.drop_index(
        "uq_register_fee_debit_charges_active",
        table_name="register_fee_debit_charges",
        postgresql_where=sa.text("active"),
    )
    op.drop_index(
        op.f("ix_register_fee_debit_charges_charge_id"), table_name="register_fee_debit_charges"
    )
    op.drop_index(
        op.f("ix_register_fee_debit_charges_account_id"), table_name="register_fee_debit_charges"
    )
    op.drop_table("register_fee_debit_charges")
    op.drop_index(op.f("ix_register_fee_coverage_fee_kind_id"), table_name="register_fee_coverage")
    op.drop_index(op.f("ix_register_fee_coverage_charge_id"), table_name="register_fee_coverage")
    op.drop_index(op.f("ix_register_fee_coverage_account_id"), table_name="register_fee_coverage")
    op.drop_table("register_fee_coverage")
    op.drop_index(op.f("ix_register_fee_charges_run_id"), table_name="register_fee_charges")
    op.drop_index(op.f("ix_register_fee_charges_person_id"), table_name="register_fee_charges")
    op.drop_index(
        op.f("ix_register_fee_charges_payer_person_id"), table_name="register_fee_charges"
    )
    op.drop_index(op.f("ix_register_fee_charges_fee_kind_id"), table_name="register_fee_charges")
    op.drop_index(
        op.f("ix_register_fee_charges_bank_transaction_id"), table_name="register_fee_charges"
    )
    op.drop_index("ix_register_fee_charges_account_id_status", table_name="register_fee_charges")
    op.drop_table("register_fee_charges")
    op.drop_index(
        op.f("ix_register_fee_run_kinds_fee_kind_id"), table_name="register_fee_run_kinds"
    )
    op.drop_index(op.f("ix_register_fee_run_kinds_account_id"), table_name="register_fee_run_kinds")
    op.drop_table("register_fee_run_kinds")
    op.drop_index(
        op.f("ix_register_fee_run_exclusions_person_id"), table_name="register_fee_run_exclusions"
    )
    op.drop_index(
        op.f("ix_register_fee_run_exclusions_account_id"), table_name="register_fee_run_exclusions"
    )
    op.drop_table("register_fee_run_exclusions")
    op.drop_index(op.f("ix_register_fee_debits_run_id"), table_name="register_fee_debits")
    op.drop_index(op.f("ix_register_fee_debits_payer_person_id"), table_name="register_fee_debits")
    op.drop_index(op.f("ix_register_fee_debits_account_id"), table_name="register_fee_debits")
    op.drop_table("register_fee_debits")
    op.drop_index(op.f("ix_register_fee_runs_group_id"), table_name="register_fee_runs")
    op.drop_index(op.f("ix_register_fee_runs_account_id"), table_name="register_fee_runs")
    op.drop_table("register_fee_runs")
