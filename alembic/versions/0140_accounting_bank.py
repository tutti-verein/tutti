# SPDX-License-Identifier: AGPL-3.0-or-later
"""Statements of the bank and their reconciliation

Refs #696

Adds the uploaded statements (``accounting_bank_imports``) with their transactions, the links
between a transaction and the entries it paid, and the rules that fill in a new entry. A money
account remembers which columns of a CSV file of its bank mean what (``csv_mapping``).

Revision ID: 0140
Revises: 0139
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0140"
down_revision: str | None = "0139"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


FILE_FORMAT = ("camt", "csv")
TRANSACTION_STATUS = ("open", "matched", "booked")
ENTRY_DIRECTION = ("in", "out", "transfer")


def _one_of(table: str, column: str, values: tuple[str, ...]) -> sa.CheckConstraint:
    """Builds the check that a column holds a value of its enum.

    :param table: Name of the table.
    :param column: Name of the column.
    :param values: Allowed values.
    :return: The constraint, named as the naming convention does.
    """
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=op.f(f"ck_{table}_{column}"))


def upgrade() -> None:
    """Creates the tables of the statements and the column mapping of a money account."""
    op.create_table(
        "accounting_bank_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("file_format", sa.String(length=16), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("opening_balance", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("closing_balance", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("turnover", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("transaction_count", sa.Integer(), nullable=False),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column("ignored_count", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_bank_imports_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_bank_imports_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["accounting_documents.id"],
            name=op.f("fk_accounting_bank_imports_document_id_accounting_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_bank_imports_money_account_id_accounting_money_accounts"),
        ),
        _one_of("accounting_bank_imports", "file_format", FILE_FORMAT),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_bank_imports")),
        sa.UniqueConstraint("document_id", name="uq_accounting_bank_imports_document_id"),
    )
    op.create_index(
        "ix_accounting_bank_imports_account_id",
        "accounting_bank_imports",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_bank_imports_money_account_id_ends_on",
        "accounting_bank_imports",
        ["money_account_id", "ends_on"],
        unique=False,
    )
    op.create_table(
        "accounting_bank_transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("booked_on", sa.Date(), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("fee", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("counterparty", sa.String(length=200), server_default="", nullable=False),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("purpose", sa.String(length=1000), server_default="", nullable=False),
        sa.Column("booking_text", sa.String(length=100), server_default="", nullable=False),
        sa.Column("reference", sa.String(length=100), server_default="", nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "amount <> 0", name=op.f("ck_accounting_bank_transactions_amount_not_zero")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_bank_transactions_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["accounting_bank_imports.id"],
            name=op.f("fk_accounting_bank_transactions_import_id_accounting_bank_imports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_bank_transactions_money_account_id_accounting_money_accounts"),
        ),
        _one_of("accounting_bank_transactions", "status", TRANSACTION_STATUS),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_bank_transactions")),
    )
    op.create_index(
        "ix_accounting_bank_transactions_account_id_status",
        "accounting_bank_transactions",
        ["account_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_bank_transactions_import_id",
        "accounting_bank_transactions",
        ["import_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_bank_transactions_money_account_id_booked_on",
        "accounting_bank_transactions",
        ["money_account_id", "booked_on"],
        unique=False,
    )
    op.create_table(
        "accounting_bank_links",
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_bank_links_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_bank_links_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_bank_links_entry_id_accounting_entries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["accounting_bank_transactions.id"],
            name=op.f("fk_accounting_bank_links_transaction_id_accounting_bank_transactions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "transaction_id", "entry_id", name=op.f("pk_accounting_bank_links")
        ),
    )
    op.create_index(
        op.f("ix_accounting_bank_links_account_id"),
        "accounting_bank_links",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_bank_links_entry_id"),
        "accounting_bank_links",
        ["entry_id"],
        unique=False,
    )
    op.create_table(
        "accounting_bank_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("counterparty", sa.String(length=200), server_default="", nullable=False),
        sa.Column("search_text", sa.String(length=100), server_default="", nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "direction <> 'transfer'", name=op.f("ck_accounting_bank_rules_no_transfer")
        ),
        sa.CheckConstraint(
            "iban_token <> '' OR search_text <> ''",
            name=op.f("ck_accounting_bank_rules_has_condition"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_bank_rules_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_bank_rules_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_bank_rules_ledger_account_id_accounting_ledger_accounts"),
        ),
        _one_of("accounting_bank_rules", "direction", ENTRY_DIRECTION),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_bank_rules")),
    )
    op.create_index(
        "ix_accounting_bank_rules_account_id", "accounting_bank_rules", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_accounting_bank_rules_cost_center_id"),
        "accounting_bank_rules",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_bank_rules_ledger_account_id"),
        "accounting_bank_rules",
        ["ledger_account_id"],
        unique=False,
    )
    op.add_column(
        "accounting_money_accounts",
        sa.Column("csv_mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Drops the statements; their files stay as receipts, the entries as they are."""
    op.drop_column("accounting_money_accounts", "csv_mapping")
    op.drop_index(
        op.f("ix_accounting_bank_rules_ledger_account_id"), table_name="accounting_bank_rules"
    )
    op.drop_index(
        op.f("ix_accounting_bank_rules_cost_center_id"), table_name="accounting_bank_rules"
    )
    op.drop_index("ix_accounting_bank_rules_account_id", table_name="accounting_bank_rules")
    op.drop_table("accounting_bank_rules")
    op.drop_index(op.f("ix_accounting_bank_links_entry_id"), table_name="accounting_bank_links")
    op.drop_index(op.f("ix_accounting_bank_links_account_id"), table_name="accounting_bank_links")
    op.drop_table("accounting_bank_links")
    op.drop_index(
        "ix_accounting_bank_transactions_money_account_id_booked_on",
        table_name="accounting_bank_transactions",
    )
    op.drop_index(
        "ix_accounting_bank_transactions_import_id", table_name="accounting_bank_transactions"
    )
    op.drop_index(
        "ix_accounting_bank_transactions_account_id_status",
        table_name="accounting_bank_transactions",
    )
    op.drop_table("accounting_bank_transactions")
    op.drop_index(
        "ix_accounting_bank_imports_money_account_id_ends_on", table_name="accounting_bank_imports"
    )
    op.drop_index("ix_accounting_bank_imports_account_id", table_name="accounting_bank_imports")
    op.drop_table("accounting_bank_imports")
