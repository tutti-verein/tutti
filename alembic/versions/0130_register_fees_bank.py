# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fee kinds, fees of people, bank data and settings of the member records

Refs #719

Adds ``register_fee_kinds`` (what the club charges), ``register_person_fees`` (a kind assigned to
a person for a time), ``register_bank_accounts`` (payment method, encrypted IBAN and SEPA mandate
of a person) and ``register_settings`` (creditor identifier of the club).

Revision ID: 0130
Revises: 0129
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0130"
down_revision: str | None = "0129"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the four tables with their keys, checks and indexes."""
    op.create_table(
        "register_fee_kinds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("rhythm", sa.String(length=16), nullable=False),
        sa.Column("due_month", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("due_day", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("suggest_max_age", sa.Integer(), nullable=True),
        sa.Column("suggest_status_id", sa.Uuid(), nullable=True),
        sa.Column("family", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "rhythm IN ('yearly', 'half_yearly', 'quarterly', 'monthly')",
            name=op.f("ck_register_fee_kinds_rhythm"),
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_register_fee_kinds_amount")),
        sa.CheckConstraint(
            "due_month BETWEEN 1 AND 12", name=op.f("ck_register_fee_kinds_due_month")
        ),
        sa.CheckConstraint("due_day BETWEEN 1 AND 28", name=op.f("ck_register_fee_kinds_due_day")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_fee_kinds_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["suggest_status_id"],
            ["register_values.id"],
            name=op.f("fk_register_fee_kinds_suggest_status_id_register_values"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_fee_kinds")),
        sa.UniqueConstraint("account_id", "name", name=op.f("uq_register_fee_kinds_name")),
    )
    op.create_index(op.f("ix_register_fee_kinds_account_id"), "register_fee_kinds", ["account_id"])
    op.create_table(
        "register_person_fees",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("fee_kind_id", sa.Uuid(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("exempt", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("payer_person_id", sa.Uuid(), nullable=True),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f("ck_register_person_fees_order")
        ),
        sa.CheckConstraint(
            "amount IS NULL OR amount >= 0", name=op.f("ck_register_person_fees_amount")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_person_fees_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_person_fees_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fee_kind_id"],
            ["register_fee_kinds.id"],
            name=op.f("fk_register_person_fees_fee_kind_id_register_fee_kinds"),
        ),
        sa.ForeignKeyConstraint(
            ["payer_person_id"],
            ["register_people.id"],
            name=op.f("fk_register_person_fees_payer_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_person_fees")),
    )
    op.create_index(
        op.f("ix_register_person_fees_account_id"), "register_person_fees", ["account_id"]
    )
    op.create_index(
        op.f("ix_register_person_fees_person_id"), "register_person_fees", ["person_id"]
    )
    op.create_index(
        op.f("ix_register_person_fees_fee_kind_id"), "register_person_fees", ["fee_kind_id"]
    )
    op.create_table(
        "register_bank_accounts",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column(
            "payment_method", sa.String(length=16), server_default="transfer", nullable=False
        ),
        sa.Column("iban_token", sa.Text(), server_default="", nullable=False),
        sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False),
        sa.Column("bic", sa.String(length=11), server_default="", nullable=False),
        sa.Column("holder_name", sa.String(length=100), server_default="", nullable=False),
        sa.Column("holder_person_id", sa.Uuid(), nullable=True),
        sa.Column("mandate_reference", sa.String(length=35), nullable=True),
        sa.Column("mandate_date", sa.Date(), nullable=True),
        sa.Column("mandate_first_used", sa.Date(), nullable=True),
        sa.Column("mandate_last_used", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "payment_method IN ('direct_debit', 'transfer', 'cash')",
            name=op.f("ck_register_bank_accounts_payment_method"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_bank_accounts_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_bank_accounts_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["holder_person_id"],
            ["register_people.id"],
            name=op.f("fk_register_bank_accounts_holder_person_id_register_people"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("person_id", name=op.f("pk_register_bank_accounts")),
        sa.UniqueConstraint(
            "account_id",
            "mandate_reference",
            name=op.f("uq_register_bank_accounts_mandate_reference"),
        ),
    )
    op.create_index(
        op.f("ix_register_bank_accounts_account_id"), "register_bank_accounts", ["account_id"]
    )
    op.create_table(
        "register_settings",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("creditor_id", sa.String(length=35), server_default="", nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_settings_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_register_settings")),
    )


def downgrade() -> None:
    """Drops the four tables with everything in them."""
    op.drop_table("register_settings")
    op.drop_table("register_bank_accounts")
    op.drop_table("register_person_fees")
    op.drop_table("register_fee_kinds")
