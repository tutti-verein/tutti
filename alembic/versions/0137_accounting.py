# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tables of the books of a club

Refs #692

Creates the ``accounting_*`` tables of the module Buchhaltung: settings, VAT status by date, fiscal
years, ledger accounts, money accounts with opening balances, cost centers, receipts, entries with
their lines and the proposals of other modules. They belong to the account and have no ``CASCADE``
from it: books are never deleted by accident. ``accounts.accounting_change_seq`` counts the changes
for the offline sync of the apps. All tables start empty.

Revision ID: 0137
Revises: 0136
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0137"
down_revision: str | None = "0136"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Values of the enums of the models at the time of this migration
COST_CENTER_KIND = ("group", "project", "custom")
DOCUMENT_KIND = ("invoice", "receipt", "bank_statement", "cash_count", "donation", "other")
ENTRY_DIRECTION = ("in", "out", "transfer")
ENTRY_STATUS = ("draft", "booked")
FISCAL_YEAR_STATUS = ("open", "closed")
LEDGER_KIND = ("income", "expense", "asset", "money", "transit", "tax")
MONEY_ACCOUNT_KIND = ("bank", "cash", "paypal", "other")
PROPOSAL_TOPIC = ("score_purchase", "item_purchase", "repair", "cash_desk")
PROPOSAL_STATUS = ("open", "accepted", "rejected", "changed")
SPHERE = ("ideal", "asset_management", "purpose_business", "commercial")
TAX_KEY = (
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
)
VAT_STATUS = ("small_business", "standard")


def _one_of(table: str, column: str, values: tuple[str, ...]) -> sa.CheckConstraint:
    """Builds the check that a column holds a value of its enum; ``NULL`` passes.

    :param table: Name of the table.
    :param column: Name of the column.
    :param values: Allowed values.
    :return: The constraint, named as the naming convention does.
    """
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=op.f(f"ck_{table}_{column}"))


def upgrade() -> None:
    """Creates the tables and the counter."""
    op.create_table(
        "accounting_ledger_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(length=8), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column(
            "sphere",
            sa.String(length=16),
            nullable=True,
        ),
        sa.Column(
            "default_tax_key",
            sa.String(length=16),
            nullable=True,
        ),
        sa.Column("from_chart", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_ledger_accounts_account_id_accounts"),
        ),
        _one_of("accounting_ledger_accounts", "kind", LEDGER_KIND),
        _one_of("accounting_ledger_accounts", "sphere", SPHERE),
        _one_of("accounting_ledger_accounts", "default_tax_key", TAX_KEY),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_ledger_accounts")),
        sa.UniqueConstraint(
            "account_id", "number", name="uq_accounting_ledger_accounts_account_id_number"
        ),
    )
    op.create_table(
        "accounting_settings",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column(
            "fiscal_year_start_month",
            sa.SmallInteger(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("nonprofit", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("tax_number", sa.String(length=30), server_default="", nullable=False),
        sa.Column("tax_office", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "datev_consultant_number", sa.String(length=7), server_default="", nullable=False
        ),
        sa.Column("datev_client_number", sa.String(length=5), server_default="", nullable=False),
        sa.Column(
            "account_number_length", sa.SmallInteger(), server_default=sa.text("5"), nullable=False
        ),
        sa.Column("chart", sa.String(length=16), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "account_number_length BETWEEN 4 AND 8",
            name=op.f("ck_accounting_settings_account_number_length"),
        ),
        sa.CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12",
            name=op.f("ck_accounting_settings_fiscal_year_start_month"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_accounting_settings_account_id_accounts")
        ),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_accounting_settings")),
    )
    op.create_table(
        "accounting_vat_periods",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_vat_periods_account_id_accounts"),
        ),
        _one_of("accounting_vat_periods", "status", VAT_STATUS),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_vat_periods")),
        sa.UniqueConstraint(
            "account_id", "valid_from", name="uq_accounting_vat_periods_account_id_valid_from"
        ),
    )
    op.create_table(
        "accounting_money_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_money_accounts_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_money_accounts_ledger_account_id_accounting_ledger_accounts"),
        ),
        _one_of("accounting_money_accounts", "kind", MONEY_ACCOUNT_KIND),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_money_accounts")),
    )
    op.create_index(
        "ix_accounting_money_accounts_account_id",
        "accounting_money_accounts",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_money_accounts_ledger_account_id"),
        "accounting_money_accounts",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(length=300), nullable=True),
        sa.Column("source_storage_key", sa.String(length=300), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("document_date", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("issuer", sa.String(length=200), server_default="", nullable=False),
        sa.Column("datev_guid", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_id", sa.Uuid(), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(storage_key IS NULL) <> (source_storage_key IS NULL)",
            name=op.f("ck_accounting_documents_one_storage_key"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_documents_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_documents_uploaded_by_id_users"),
            ondelete="SET NULL",
        ),
        _one_of("accounting_documents", "kind", DOCUMENT_KIND),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_documents")),
    )
    op.create_index(
        "ix_accounting_documents_account_id_change_seq",
        "accounting_documents",
        ["account_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_documents_account_id_sha256",
        "accounting_documents",
        ["account_id", "sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_documents_source_storage_key"),
        "accounting_documents",
        ["source_storage_key"],
        unique=False,
    )
    op.create_table(
        "accounting_fiscal_years",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=20), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="open",
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_id", sa.Uuid(), nullable=True),
        sa.Column("last_number", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "ends_on > starts_on", name=op.f("ck_accounting_fiscal_years_ends_after_start")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_fiscal_years_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_fiscal_years_closed_by_id_users"),
            ondelete="SET NULL",
        ),
        _one_of("accounting_fiscal_years", "status", FISCAL_YEAR_STATUS),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_fiscal_years")),
        sa.UniqueConstraint(
            "account_id", "name", name="uq_accounting_fiscal_years_account_id_name"
        ),
    )
    op.create_index(
        "ix_accounting_fiscal_years_account_id_starts_on",
        "accounting_fiscal_years",
        ["account_id", "starts_on"],
        unique=False,
    )
    op.create_table(
        "accounting_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("fiscal_year_id", sa.Uuid(), nullable=True),
        sa.Column("number", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("booked_on", sa.Date(), nullable=False),
        sa.Column("document_date", sa.Date(), nullable=True),
        sa.Column("service_date", sa.Date(), nullable=True),
        sa.Column("document_number", sa.String(length=50), server_default="", nullable=False),
        sa.Column("external_reference", sa.String(length=100), server_default="", nullable=False),
        sa.Column("counterparty", sa.String(length=200), server_default="", nullable=False),
        sa.Column("text", sa.String(length=500), server_default="", nullable=False),
        sa.Column("no_document_reason", sa.String(length=200), server_default="", nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column(
            "direction",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("transfer_money_account_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("reversal_of_id", sa.Uuid(), nullable=True),
        sa.Column("booked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("booked_by_id", sa.Uuid(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(direction = 'transfer') = (transfer_money_account_id IS NOT NULL)",
            name=op.f("ck_accounting_entries_transfer_has_target"),
        ),
        sa.CheckConstraint(
            "(status = 'booked') = (number IS NOT NULL AND fiscal_year_id IS NOT NULL)",
            name=op.f("ck_accounting_entries_booked_has_number"),
        ),
        sa.CheckConstraint(
            "amount > 0 OR reversal_of_id IS NOT NULL",
            name=op.f("ck_accounting_entries_amount_positive"),
        ),
        sa.CheckConstraint(
            "transfer_money_account_id <> money_account_id",
            name=op.f("ck_accounting_entries_transfer_moves"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_accounting_entries_account_id_accounts")
        ),
        sa.ForeignKeyConstraint(
            ["booked_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_entries_booked_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_entries_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fiscal_year_id"],
            ["accounting_fiscal_years.id"],
            name=op.f("fk_accounting_entries_fiscal_year_id_accounting_fiscal_years"),
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_entries_money_account_id_accounting_money_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["reversal_of_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_entries_reversal_of_id_accounting_entries"),
        ),
        sa.ForeignKeyConstraint(
            ["transfer_money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_entries_transfer_money_account_id_accounting_money_accounts"),
        ),
        _one_of("accounting_entries", "status", ENTRY_STATUS),
        _one_of("accounting_entries", "direction", ENTRY_DIRECTION),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_entries")),
        sa.UniqueConstraint(
            "fiscal_year_id", "number", name="uq_accounting_entries_fiscal_year_id_number"
        ),
        sa.UniqueConstraint("reversal_of_id", name="uq_accounting_entries_reversal_of_id"),
    )
    op.create_index(
        "ix_accounting_entries_account_id_booked_on",
        "accounting_entries",
        ["account_id", "booked_on"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_entries_account_id_change_seq",
        "accounting_entries",
        ["account_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_entries_money_account_id"),
        "accounting_entries",
        ["money_account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_entries_transfer_money_account_id"),
        "accounting_entries",
        ["transfer_money_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_proposal_accounts",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("topic", sa.String(length=16), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_proposal_accounts_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f(
                "fk_accounting_proposal_accounts_ledger_account_id_accounting_ledger_accounts"
            ),
            ondelete="CASCADE",
        ),
        _one_of("accounting_proposal_accounts", "topic", PROPOSAL_TOPIC),
        sa.PrimaryKeyConstraint(
            "account_id", "topic", name=op.f("pk_accounting_proposal_accounts")
        ),
    )
    op.create_index(
        op.f("ix_accounting_proposal_accounts_ledger_account_id"),
        "accounting_proposal_accounts",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_opening_balances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("fiscal_year_id", sa.Uuid(), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_opening_balances_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["fiscal_year_id"],
            ["accounting_fiscal_years.id"],
            name=op.f("fk_accounting_opening_balances_fiscal_year_id_accounting_fiscal_years"),
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_opening_balances_money_account_id_accounting_money_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_opening_balances")),
        sa.UniqueConstraint(
            "fiscal_year_id",
            "money_account_id",
            name="uq_accounting_opening_balances_year_money_account",
        ),
    )
    op.create_index(
        op.f("ix_accounting_opening_balances_account_id"),
        "accounting_opening_balances",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_opening_balances_money_account_id"),
        "accounting_opening_balances",
        ["money_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_cost_centers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=36), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("planning_project_id", sa.Uuid(), nullable=True),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_cost_centers_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_accounting_cost_centers_group_id_groups"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["planning_project_id"],
            ["planning_projects.id"],
            name=op.f("fk_accounting_cost_centers_planning_project_id_planning_projects"),
            ondelete="SET NULL",
        ),
        _one_of("accounting_cost_centers", "kind", COST_CENTER_KIND),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_cost_centers")),
        sa.UniqueConstraint(
            "account_id", "code", name="uq_accounting_cost_centers_account_id_code"
        ),
        sa.UniqueConstraint(
            "account_id", "group_id", name="uq_accounting_cost_centers_account_id_group_id"
        ),
        sa.UniqueConstraint(
            "account_id",
            "planning_project_id",
            name="uq_accounting_cost_centers_account_id_project",
        ),
    )
    op.create_index(
        "ix_accounting_cost_centers_group_id", "accounting_cost_centers", ["group_id"], unique=False
    )
    op.create_index(
        "ix_accounting_cost_centers_planning_project_id",
        "accounting_cost_centers",
        ["planning_project_id"],
        unique=False,
    )
    op.create_table(
        "accounting_entry_documents",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_entry_documents_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["accounting_documents.id"],
            name=op.f("fk_accounting_entry_documents_document_id_accounting_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_entry_documents_entry_id_accounting_entries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "entry_id", "document_id", name=op.f("pk_accounting_entry_documents")
        ),
    )
    op.create_index(
        op.f("ix_accounting_entry_documents_account_id"),
        "accounting_entry_documents",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_entry_documents_document_id"),
        "accounting_entry_documents",
        ["document_id"],
        unique=False,
    )
    op.create_table(
        "accounting_proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("source_kind", sa.String(length=40), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column(
            "direction",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=True),
        sa.Column("text", sa.String(length=500), server_default="", nullable=False),
        sa.Column("counterparty", sa.String(length=200), server_default="", nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="open",
            nullable=False,
        ),
        sa.Column("entry_id", sa.Uuid(), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_proposals_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["accounting_documents.id"],
            name=op.f("fk_accounting_proposals_document_id_accounting_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_proposals_entry_id_accounting_entries"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_accounting_proposals_group_id_groups"),
            ondelete="SET NULL",
        ),
        _one_of("accounting_proposals", "direction", ENTRY_DIRECTION),
        _one_of("accounting_proposals", "status", PROPOSAL_STATUS),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_proposals")),
        sa.UniqueConstraint(
            "account_id", "source_kind", "source_id", name="uq_accounting_proposals_source"
        ),
    )
    op.create_index(
        "ix_accounting_proposals_account_id_status",
        "accounting_proposals",
        ["account_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_proposals_document_id"),
        "accounting_proposals",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_proposals_entry_id"), "accounting_proposals", ["entry_id"], unique=False
    )
    op.create_index(
        op.f("ix_accounting_proposals_group_id"), "accounting_proposals", ["group_id"], unique=False
    )
    op.create_table(
        "accounting_entry_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column(
            "sphere",
            sa.String(length=16),
            nullable=True,
        ),
        sa.Column(
            "tax_key",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column(
            "tax_rate",
            sa.Numeric(precision=4, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("net_amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("text", sa.String(length=200), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_accounting_entry_lines_amount_not_zero")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_entry_lines_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_entry_lines_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_entry_lines_entry_id_accounting_entries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_entry_lines_ledger_account_id_accounting_ledger_accounts"),
        ),
        _one_of("accounting_entry_lines", "sphere", SPHERE),
        _one_of("accounting_entry_lines", "tax_key", TAX_KEY),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_entry_lines")),
    )
    op.create_index(
        op.f("ix_accounting_entry_lines_account_id"),
        "accounting_entry_lines",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_entry_lines_cost_center_id"),
        "accounting_entry_lines",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_entry_lines_entry_id_position",
        "accounting_entry_lines",
        ["entry_id", "position"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_entry_lines_ledger_account_id"),
        "accounting_entry_lines",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_proposal_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("proposal_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("text", sa.String(length=200), server_default="", nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=True),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column(
            "sphere",
            sa.String(length=16),
            nullable=True,
        ),
        sa.Column(
            "tax_key",
            sa.String(length=16),
            nullable=True,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "amount <> 0", name=op.f("ck_accounting_proposal_lines_amount_not_zero")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_proposal_lines_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_proposal_lines_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_proposal_lines_ledger_account_id_accounting_ledger_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["accounting_proposals.id"],
            name=op.f("fk_accounting_proposal_lines_proposal_id_accounting_proposals"),
            ondelete="CASCADE",
        ),
        _one_of("accounting_proposal_lines", "sphere", SPHERE),
        _one_of("accounting_proposal_lines", "tax_key", TAX_KEY),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_proposal_lines")),
    )
    op.create_index(
        op.f("ix_accounting_proposal_lines_account_id"),
        "accounting_proposal_lines",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_proposal_lines_cost_center_id"),
        "accounting_proposal_lines",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_proposal_lines_ledger_account_id"),
        "accounting_proposal_lines",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_proposal_lines_proposal_id_position",
        "accounting_proposal_lines",
        ["proposal_id", "position"],
        unique=False,
    )
    op.add_column(
        "accounts",
        sa.Column(
            "accounting_change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
    )


def downgrade() -> None:
    """Drops the tables of the books and the counter, all entries and receipts are lost."""
    op.drop_column("accounts", "accounting_change_seq")
    op.drop_table("accounting_proposal_lines")
    op.drop_table("accounting_entry_lines")
    op.drop_table("accounting_proposals")
    op.drop_table("accounting_entry_documents")
    op.drop_table("accounting_cost_centers")
    op.drop_table("accounting_opening_balances")
    op.drop_table("accounting_proposal_accounts")
    op.drop_table("accounting_entries")
    op.drop_table("accounting_fiscal_years")
    op.drop_table("accounting_documents")
    op.drop_table("accounting_money_accounts")
    op.drop_table("accounting_vat_periods")
    op.drop_table("accounting_settings")
    op.drop_table("accounting_ledger_accounts")
