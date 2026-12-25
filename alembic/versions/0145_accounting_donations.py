# SPDX-License-Identifier: AGPL-3.0-or-later
"""Donations and receipts

Refs #700

Donors, their donations, the issued receipts and what a club has to set up for them. An issued
receipt is frozen by the trigger functions of 0138: only a cancellation and the mail change it.

Revision ID: 0145
Revises: 0144
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0145"
down_revision: str | None = "0144"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RECEIPTS, ITEMS = "accounting_donation_receipts", "accounting_donation_receipt_items"
# What of a receipt may still change: the mail, and users that are gone
MAIL = (
    "'mail_state', 'mail_to', 'mail_tries', 'mailed_at', 'updated_at', "
    "'issued_by_id', 'cancelled_by_id'"
)
TRIGGERS = {
    "accounting_donation_receipts_keep_books": (
        f"BEFORE UPDATE OR DELETE ON {RECEIPTS} FOR EACH ROW WHEN (OLD.cancelled_at IS NULL) "
        f"EXECUTE FUNCTION accounting_frozen({MAIL}, 'cancelled_at', 'cancel_reason')"
    ),
    # A cancellation is final
    "accounting_donation_receipts_keep_cancelled": (
        f"BEFORE UPDATE OR DELETE ON {RECEIPTS} FOR EACH ROW WHEN (OLD.cancelled_at IS NOT NULL) "
        f"EXECUTE FUNCTION accounting_frozen({MAIL})"
    ),
    "accounting_donation_receipt_items_keep_books": (
        f"BEFORE UPDATE OR DELETE ON {ITEMS} FOR EACH ROW EXECUTE FUNCTION accounting_frozen()"
    ),
    "accounting_donation_receipts_no_truncate": (
        f"BEFORE TRUNCATE ON {RECEIPTS} FOR EACH STATEMENT "
        "EXECUTE FUNCTION accounting_no_truncate()"
    ),
    "accounting_donation_receipt_items_no_truncate": (
        f"BEFORE TRUNCATE ON {ITEMS} FOR EACH STATEMENT EXECUTE FUNCTION accounting_no_truncate()"
    ),
}


def upgrade() -> None:
    """Creates the tables and freezes what was issued."""
    op.create_table(
        "accounting_donation_settings",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("club_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("street", sa.String(length=200), server_default="", nullable=False),
        sa.Column("postal_code", sa.String(length=32), server_default="", nullable=False),
        sa.Column("city", sa.String(length=120), server_default="", nullable=False),
        sa.Column(
            "notice_kind",
            sa.Enum(
                "exemption",
                "assessment",
                "statutes",
                name="noticekind",
                native_enum=False,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("notice_date", sa.Date(), nullable=True),
        sa.Column("notice_period", sa.String(length=40), server_default="", nullable=False),
        sa.Column("purposes", sa.String(length=400), server_default="", nullable=False),
        sa.Column("fees_deductible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("machine_reported_on", sa.Date(), nullable=True),
        sa.Column("signer", sa.String(length=120), server_default="", nullable=False),
        sa.Column("signature_key", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_donation_settings_account_id_accounts"),
        ),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_accounting_donation_settings")),
    )
    op.create_table(
        "accounting_donors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=250), nullable=False),
        sa.Column("street", sa.String(length=200), server_default="", nullable=False),
        sa.Column("postal_code", sa.String(length=32), server_default="", nullable=False),
        sa.Column("city", sa.String(length=120), server_default="", nullable=False),
        sa.Column("country", sa.String(length=120), server_default="", nullable=False),
        sa.Column("email", sa.String(length=254), server_default="", nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_accounting_donors_account_id_accounts")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_accounting_donors_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_accounting_donors_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_donors")),
        sa.UniqueConstraint("account_id", "person_id", name="uq_accounting_donors_person_id"),
    )
    op.create_index(
        "ix_accounting_donors_account_id_name",
        "accounting_donors",
        ["account_id", "name"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_donors_person_id", "accounting_donors", ["person_id"], unique=False
    )
    op.create_index("ix_accounting_donors_user_id", "accounting_donors", ["user_id"], unique=False)
    op.create_table(
        "accounting_donation_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "money",
                "in_kind",
                "collective",
                name="donationreceiptkind",
                native_enum=False,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("donor_id", sa.Uuid(), nullable=False),
        sa.Column("donor_name", sa.String(length=250), nullable=False),
        sa.Column("donor_street", sa.String(length=200), nullable=False),
        sa.Column("donor_postal_code", sa.String(length=32), nullable=False),
        sa.Column("donor_city", sa.String(length=120), nullable=False),
        sa.Column("donor_country", sa.String(length=120), server_default="", nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("issued_by_id", sa.Uuid(), nullable=True),
        sa.Column("issued_by_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("machine_made", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("storage_key", sa.String(length=300), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("replaces_id", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_id", sa.Uuid(), nullable=True),
        sa.Column("cancel_reason", sa.String(length=300), server_default="", nullable=False),
        sa.Column(
            "mail_state",
            sa.Enum(
                "none", "queued", "sent", "failed", name="receiptmail", native_enum=False, length=16
            ),
            server_default="none",
            nullable=False,
        ),
        sa.Column("mail_to", sa.String(length=254), server_default="", nullable=False),
        sa.Column("mail_tries", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("mailed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(cancelled_at IS NULL) = (cancel_reason = '')",
            name=op.f("ck_accounting_donation_receipts_cancelled"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_donation_receipts_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_donation_receipts_cancelled_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["donor_id"],
            ["accounting_donors.id"],
            name=op.f("fk_accounting_donation_receipts_donor_id_accounting_donors"),
        ),
        sa.ForeignKeyConstraint(
            ["issued_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_donation_receipts_issued_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["replaces_id"],
            ["accounting_donation_receipts.id"],
            name=op.f("fk_accounting_donation_receipts_replaces_id_accounting_donation_receipts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_donation_receipts")),
        sa.UniqueConstraint(
            "account_id", "year", "number", name="uq_accounting_donation_receipts_number"
        ),
    )
    op.create_index(
        "ix_accounting_donation_receipts_donor_id",
        "accounting_donation_receipts",
        ["donor_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_donation_receipts_queued",
        "accounting_donation_receipts",
        ["account_id"],
        unique=False,
        postgresql_where=sa.text("mail_state = 'queued'"),
    )
    op.create_index(
        "ix_accounting_donation_receipts_replaces_id",
        "accounting_donation_receipts",
        ["replaces_id"],
        unique=False,
    )
    op.create_table(
        "accounting_donations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("donor_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "money",
                "in_kind",
                "expense_waiver",
                name="donationkind",
                native_enum=False,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("donated_on", sa.Date(), nullable=False),
        sa.Column("purpose", sa.String(length=200), server_default="", nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=True),
        sa.Column("claim_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.String(length=300), server_default="", nullable=False),
        sa.Column("age", sa.String(length=100), server_default="", nullable=False),
        sa.Column("condition", sa.String(length=100), server_default="", nullable=False),
        sa.Column("purchase_price", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column(
            "origin",
            sa.Enum(
                "business",
                "private",
                "unknown",
                name="donationorigin",
                native_enum=False,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("valuation", sa.String(length=300), server_default="", nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(kind = 'in_kind') = (origin IS NOT NULL)",
            name=op.f("ck_accounting_donations_origin_only_for_in_kind"),
        ),
        sa.CheckConstraint(
            "entry_id IS NULL OR kind = 'money'",
            name=op.f("ck_accounting_donations_entry_only_for_money"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_accounting_donations_amount_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_donations_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["accounting_expense_claims.id"],
            name=op.f("fk_accounting_donations_claim_id_accounting_expense_claims"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_donations_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["accounting_documents.id"],
            name=op.f("fk_accounting_donations_document_id_accounting_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["donor_id"],
            ["accounting_donors.id"],
            name=op.f("fk_accounting_donations_donor_id_accounting_donors"),
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_donations_entry_id_accounting_entries"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_donations")),
        sa.UniqueConstraint("claim_id", name="uq_accounting_donations_claim_id"),
    )
    op.create_index(
        "ix_accounting_donations_account_id_donated_on",
        "accounting_donations",
        ["account_id", "donated_on"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_donations_document_id", "accounting_donations", ["document_id"], unique=False
    )
    op.create_index(
        "ix_accounting_donations_donor_id", "accounting_donations", ["donor_id"], unique=False
    )
    op.create_index(
        "ix_accounting_donations_entry_id", "accounting_donations", ["entry_id"], unique=False
    )
    op.create_table(
        "accounting_donation_receipt_items",
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("donation_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_donation_receipt_items_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["donation_id"],
            ["accounting_donations.id"],
            name=op.f("fk_accounting_donation_receipt_items_donation_id_accounting_donations"),
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id"],
            ["accounting_donation_receipts.id"],
            name=op.f(
                "fk_accounting_donation_receipt_items_receipt_id_accounting_donation_receipts"
            ),
        ),
        sa.PrimaryKeyConstraint(
            "receipt_id", "donation_id", name=op.f("pk_accounting_donation_receipt_items")
        ),
    )
    op.create_index(
        "ix_accounting_donation_receipt_items_account_id",
        "accounting_donation_receipt_items",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_donation_receipt_items_donation_id",
        "accounting_donation_receipt_items",
        ["donation_id"],
        unique=False,
    )
    for name, definition in TRIGGERS.items():
        op.execute(f"CREATE TRIGGER {name} {definition}")


def downgrade() -> None:
    """Drops the tables again, with their triggers; the files of the receipts stay."""
    op.drop_index(
        "ix_accounting_donation_receipt_items_donation_id",
        table_name="accounting_donation_receipt_items",
    )
    op.drop_index(
        "ix_accounting_donation_receipt_items_account_id",
        table_name="accounting_donation_receipt_items",
    )
    op.drop_table("accounting_donation_receipt_items")
    op.drop_index("ix_accounting_donations_entry_id", table_name="accounting_donations")
    op.drop_index("ix_accounting_donations_donor_id", table_name="accounting_donations")
    op.drop_index("ix_accounting_donations_document_id", table_name="accounting_donations")
    op.drop_index(
        "ix_accounting_donations_account_id_donated_on", table_name="accounting_donations"
    )
    op.drop_table("accounting_donations")
    op.drop_index(
        "ix_accounting_donation_receipts_replaces_id", table_name="accounting_donation_receipts"
    )
    op.drop_index(
        "ix_accounting_donation_receipts_queued",
        table_name="accounting_donation_receipts",
        postgresql_where=sa.text("mail_state = 'queued'"),
    )
    op.drop_index(
        "ix_accounting_donation_receipts_donor_id", table_name="accounting_donation_receipts"
    )
    op.drop_table("accounting_donation_receipts")
    op.drop_index("ix_accounting_donors_user_id", table_name="accounting_donors")
    op.drop_index("ix_accounting_donors_person_id", table_name="accounting_donors")
    op.drop_index("ix_accounting_donors_account_id_name", table_name="accounting_donors")
    op.drop_table("accounting_donors")
    op.drop_table("accounting_donation_settings")
