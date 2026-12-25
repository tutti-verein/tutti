# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audits of the books

Refs #704

What the auditors of a club check, draw and note. With its report an audit is closed; from then on
triggers refuse every change, as with locked entries (functions of 0138).

Revision ID: 0147
Revises: 0146
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0147"
down_revision: str | None = "0146"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUDITS = "accounting_audits"
PARTS = ("accounting_audit_samples", "accounting_audit_marks")
# Samples and marks of a closed audit: nothing is added, changed or removed
FUNCTION = """
    CREATE FUNCTION accounting_frozen_audit_part() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        audit_ids uuid[] := '{}';
    BEGIN
        IF TG_OP <> 'INSERT' THEN audit_ids := audit_ids || OLD.audit_id; END IF;
        IF TG_OP <> 'DELETE' THEN audit_ids := audit_ids || NEW.audit_id; END IF;
        IF NOT (TG_OP = 'DELETE' AND tutti_retention_lifted()) AND EXISTS (
            SELECT 1 FROM accounting_audits WHERE id = ANY (audit_ids) AND closed_at IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'The audit is closed: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $$
"""


def upgrade() -> None:
    """Creates the tables and freezes closed audits."""
    op.create_table(
        "accounting_audits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("fiscal_year_id", sa.Uuid(), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("first_auditor_id", sa.Uuid(), nullable=True),
        sa.Column("first_auditor_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("second_auditor_id", sa.Uuid(), nullable=True),
        sa.Column("second_auditor_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column(
            "advice",
            sa.Enum("discharge", "no_discharge", name="auditadvice", native_enum=False, length=16),
            nullable=True,
        ),
        sa.Column("findings", sa.Text(), server_default="", nullable=False),
        sa.Column("storage_key", sa.String(length=300), nullable=True),
        sa.Column("size", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("sha256", sa.String(length=64), server_default="", nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(closed_at IS NULL) = (storage_key IS NULL) "
            "AND (closed_at IS NULL) = (advice IS NULL)",
            name=op.f("ck_accounting_audits_closed_has_report"),
        ),
        sa.CheckConstraint("ends_on >= starts_on", name=op.f("ck_accounting_audits_period")),
        sa.CheckConstraint(
            "second_auditor_id <> first_auditor_id", name=op.f("ck_accounting_audits_two_people")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_accounting_audits_account_id_accounts")
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_audits_closed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_audits_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["first_auditor_id"],
            ["users.id"],
            name=op.f("fk_accounting_audits_first_auditor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fiscal_year_id"],
            ["accounting_fiscal_years.id"],
            name=op.f("fk_accounting_audits_fiscal_year_id_accounting_fiscal_years"),
        ),
        sa.ForeignKeyConstraint(
            ["second_auditor_id"],
            ["users.id"],
            name=op.f("fk_accounting_audits_second_auditor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_audits")),
    )
    op.create_index(
        "ix_accounting_audits_account_id_starts_on",
        "accounting_audits",
        ["account_id", "starts_on"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_audits_fiscal_year_id"),
        "accounting_audits",
        ["fiscal_year_id"],
        unique=False,
    )
    op.create_table(
        "accounting_audit_samples",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("audit_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("random", "amount", name="auditsamplekind", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("seed", sa.Integer(), nullable=True),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("min_amount", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("population", sa.Integer(), nullable=False),
        sa.Column("drawn", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(kind = 'random') = (seed IS NOT NULL AND size IS NOT NULL) "
            "AND (kind = 'amount') = (min_amount IS NOT NULL)",
            name=op.f("ck_accounting_audit_samples_kind_has_values"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_audit_samples_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["accounting_audits.id"],
            name=op.f("fk_accounting_audit_samples_audit_id_accounting_audits"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_audit_samples")),
    )
    op.create_index(
        op.f("ix_accounting_audit_samples_account_id"),
        "accounting_audit_samples",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_audit_samples_audit_id"),
        "accounting_audit_samples",
        ["audit_id"],
        unique=False,
    )
    op.create_table(
        "accounting_audit_marks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("audit_id", sa.Uuid(), nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("sampled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "open",
                "checked",
                "question",
                "answered",
                "finding",
                name="auditmarkstate",
                native_enum=False,
                length=16,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column(
            "notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("entry_digest", sa.String(length=64), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_audit_marks_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["accounting_audits.id"],
            name=op.f("fk_accounting_audit_marks_audit_id_accounting_audits"),
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["accounting_entries.id"],
            name=op.f("fk_accounting_audit_marks_entry_id_accounting_entries"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_audit_marks")),
        sa.UniqueConstraint("audit_id", "entry_id", name="uq_accounting_audit_marks_entry"),
    )
    op.create_index(
        "ix_accounting_audit_marks_account_id_state",
        "accounting_audit_marks",
        ["account_id", "state"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_audit_marks_entry_id"),
        "accounting_audit_marks",
        ["entry_id"],
        unique=False,
    )
    op.execute(FUNCTION)
    # Only users that are gone still change a closed audit
    op.execute(
        f"CREATE TRIGGER {AUDITS}_keep_closed BEFORE UPDATE OR DELETE ON {AUDITS} FOR EACH ROW "
        "WHEN (OLD.closed_at IS NOT NULL) EXECUTE FUNCTION accounting_frozen("
        "'first_auditor_id', 'second_auditor_id', 'closed_by_id', 'created_by_id', 'updated_at')"
    )
    for table in PARTS:
        op.execute(
            f"CREATE TRIGGER {table}_keep_closed BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION accounting_frozen_audit_part()"
        )
    for table in (AUDITS, *PARTS):
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION accounting_no_truncate()"
        )


def downgrade() -> None:
    """Drops the tables with their triggers; the files of the reports stay."""
    op.drop_index(op.f("ix_accounting_audit_marks_entry_id"), table_name="accounting_audit_marks")
    op.drop_index("ix_accounting_audit_marks_account_id_state", table_name="accounting_audit_marks")
    op.drop_table("accounting_audit_marks")
    op.drop_index(
        op.f("ix_accounting_audit_samples_audit_id"), table_name="accounting_audit_samples"
    )
    op.drop_index(
        op.f("ix_accounting_audit_samples_account_id"), table_name="accounting_audit_samples"
    )
    op.drop_table("accounting_audit_samples")
    op.drop_index(op.f("ix_accounting_audits_fiscal_year_id"), table_name="accounting_audits")
    op.drop_index("ix_accounting_audits_account_id_starts_on", table_name="accounting_audits")
    op.drop_table("accounting_audits")
    op.execute("DROP FUNCTION accounting_frozen_audit_part()")
