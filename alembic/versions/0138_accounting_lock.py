# SPDX-License-Identifier: AGPL-3.0-or-later
"""Locking of the books, their audit log and the retention

Refs #695

Adds the day up to which the books are locked, the mark of a receipt whose file no longer matches
its checksum, the result of the last check of the books, the switch of the app admin that lifts the
retention of an account, and the table
``accounting_audit_log``. The database itself guards what is locked, so a mistake in the code
changes nothing:

- a locked entry, its lines, its links and receipts, a closed fiscal year and its opening balances
  refuse ``UPDATE`` and ``DELETE``; a few columns that say nothing about the books stay free
  (``TG_ARGV``), e.g. the reference to a user who is deleted;
- nothing gets into a locked period afterwards, the day the books are locked up to only moves
  forward, and the opening balances of a year that began before it stay;
- the audit log only takes new rows. A trigger numbers them and chains them by hash, so a missing or
  changed row shows (``accounting_audit_hash``);
- the group that leads the books cannot be deleted while something is booked.

Deleting is only possible after ``SET LOCAL tutti.retention_lifted = 'on'``, which the deletion of
an account, the factory reset and the deletion of an expired fiscal year do after their checks.

Revision ID: 0138
Revises: 0137
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0138"
down_revision: str | None = "0137"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = (
    """
    CREATE FUNCTION tutti_retention_lifted() RETURNS boolean LANGUAGE sql STABLE AS $$
        SELECT coalesce(current_setting('tutti.retention_lifted', true), '') = 'on'
    $$
    """,
    # Refuses a change; an update of nothing but the columns in TG_ARGV passes
    """
    CREATE FUNCTION accounting_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'DELETE' AND tutti_retention_lifted() THEN
            RETURN OLD;
        END IF;
        IF TG_OP = 'UPDATE' AND to_jsonb(NEW) - TG_ARGV = to_jsonb(OLD) - TG_ARGV THEN
            RETURN NEW;
        END IF;
        -- An entry whose reversed entry goes with its expired year loses the reference
        IF TG_OP = 'UPDATE' AND tutti_retention_lifted()
            AND to_jsonb(NEW) - 'reversal_of_id' - TG_ARGV
                = to_jsonb(OLD) - 'reversal_of_id' - TG_ARGV
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END
    $$
    """,
    # Lines and links of a locked entry: nothing is added, changed or removed
    """
    CREATE FUNCTION accounting_frozen_part() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        entry_ids uuid[] := '{}';
    BEGIN
        IF TG_OP <> 'INSERT' THEN entry_ids := entry_ids || OLD.entry_id; END IF;
        IF TG_OP <> 'DELETE' THEN entry_ids := entry_ids || NEW.entry_id; END IF;
        IF NOT (TG_OP = 'DELETE' AND tutti_retention_lifted()) AND EXISTS (
            SELECT 1 FROM accounting_entries
            WHERE id = ANY (entry_ids) AND locked_at IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_frozen_document() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF (TG_OP = 'DELETE' AND tutti_retention_lifted())
            OR (TG_OP = 'UPDATE' AND to_jsonb(NEW) - TG_ARGV = to_jsonb(OLD) - TG_ARGV)
            OR NOT EXISTS (
                SELECT 1 FROM accounting_entry_documents link
                JOIN accounting_entries entry ON entry.id = link.entry_id
                WHERE link.document_id = OLD.id AND entry.locked_at IS NOT NULL
            )
        THEN
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END IF;
        RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_frozen_balance() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        year_ids uuid[] := '{}';
    BEGIN
        IF TG_OP <> 'INSERT' THEN year_ids := year_ids || OLD.fiscal_year_id; END IF;
        IF TG_OP <> 'DELETE' THEN year_ids := year_ids || NEW.fiscal_year_id; END IF;
        IF NOT (TG_OP = 'DELETE' AND tutti_retention_lifted()) AND EXISTS (
            SELECT 1 FROM accounting_fiscal_years WHERE id = ANY (year_ids) AND status = 'closed'
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        -- Adding one stays possible: closing a year carries its balances into a year whose first
        -- days may be locked already
        IF TG_OP <> 'INSERT' AND NOT tutti_retention_lifted() AND EXISTS (
            SELECT 1 FROM accounting_fiscal_years fiscal_year
            JOIN accounting_settings books ON books.account_id = fiscal_year.account_id
            WHERE fiscal_year.id = OLD.fiscal_year_id
                AND fiscal_year.starts_on <= books.locked_until
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $$
    """,
    # Locking marks the entries first and moves the day afterwards, so an unmarked one is late
    """
    CREATE FUNCTION accounting_locked_period() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM accounting_settings
            WHERE account_id = NEW.account_id AND locked_until >= NEW.booked_on
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_locked_day() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT tutti_retention_lifted()
            AND (TG_OP = 'DELETE' OR coalesce(NEW.locked_until, '-infinity') < OLD.locked_until)
        THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'The books are never emptied: % on % refused', TG_OP, TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END
    $$
    """,
    # The hash of a row of the log: SHA-256 over the previous hash and every column as JSON
    """
    CREATE FUNCTION accounting_audit_hash(
        prev_hash text, account_id uuid, seq integer, occurred_at timestamptz, actor_id uuid,
        actor_name text, action text, object_kind text, object_id uuid, label text, data jsonb
    ) RETURNS text LANGUAGE sql STABLE AS $$
        SELECT encode(
            sha256(
                convert_to(
                    jsonb_build_array(
                        prev_hash, account_id, seq, extract(epoch FROM occurred_at), actor_id,
                        actor_name, action, object_kind, object_id, label, data
                    )::text,
                    'UTF8'
                )
            ),
            'hex'
        )
    $$
    """,
    # Whoever writes to the books holds the lock on the account, so there is one last row
    """
    CREATE FUNCTION accounting_audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        last_row record;
    BEGIN
        SELECT log.seq, log.hash INTO last_row FROM accounting_audit_log log
        WHERE log.account_id = NEW.account_id ORDER BY log.seq DESC LIMIT 1;
        NEW.seq := coalesce(last_row.seq, 0) + 1;
        NEW.prev_hash := coalesce(last_row.hash, '');
        NEW.hash := accounting_audit_hash(
            NEW.prev_hash, NEW.account_id, NEW.seq, NEW.occurred_at, NEW.actor_id, NEW.actor_name,
            NEW.action, NEW.object_kind, NEW.object_id, NEW.label, NEW.data
        );
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_audit_only_insert() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'DELETE' AND tutti_retention_lifted() THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'The audit log only takes new rows: % refused', TG_OP
            USING ERRCODE = 'restrict_violation';
    END
    $$
    """,
    """
    CREATE FUNCTION accounting_keep_leading_group() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT tutti_retention_lifted() AND EXISTS (
            SELECT 1 FROM account_module_groups lead_row
            JOIN accounting_entries entry ON entry.account_id = lead_row.account_id
            WHERE lead_row.group_id = OLD.id AND lead_row.module_key = 'buchhaltung'
                AND entry.status = 'booked'
        ) THEN
            RAISE EXCEPTION 'The group leads the books of its club and cannot be deleted'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END
    $$
    """,
)

TRIGGERS = {
    "accounting_entries": (
        "BEFORE UPDATE OR DELETE ON accounting_entries FOR EACH ROW "
        "WHEN (OLD.locked_at IS NOT NULL) EXECUTE FUNCTION accounting_frozen("
        "'exported_at', 'change_seq', 'updated_at', 'created_by_id', 'booked_by_id')"
    ),
    "accounting_entry_lines": (
        "BEFORE INSERT OR UPDATE OR DELETE ON accounting_entry_lines FOR EACH ROW "
        "EXECUTE FUNCTION accounting_frozen_part()"
    ),
    "accounting_entry_documents": (
        "BEFORE INSERT OR UPDATE OR DELETE ON accounting_entry_documents FOR EACH ROW "
        "EXECUTE FUNCTION accounting_frozen_part()"
    ),
    # The file may move to another key, its checksum stays
    "accounting_documents": (
        "BEFORE UPDATE OR DELETE ON accounting_documents FOR EACH ROW "
        "EXECUTE FUNCTION accounting_frozen_document("
        "'storage_key', 'source_storage_key', 'file_error_at', 'change_seq', 'updated_at', "
        "'uploaded_by_id')"
    ),
    "accounting_fiscal_years": (
        "BEFORE UPDATE OR DELETE ON accounting_fiscal_years FOR EACH ROW "
        "WHEN (OLD.status = 'closed') EXECUTE FUNCTION accounting_frozen("
        "'change_seq', 'updated_at', 'closed_by_id')"
    ),
    "accounting_opening_balances": (
        "BEFORE INSERT OR UPDATE OR DELETE ON accounting_opening_balances FOR EACH ROW "
        "EXECUTE FUNCTION accounting_frozen_balance()"
    ),
    "accounting_audit_log": (
        "BEFORE UPDATE OR DELETE ON accounting_audit_log FOR EACH ROW "
        "EXECUTE FUNCTION accounting_audit_only_insert()"
    ),
    "accounting_settings": (
        "BEFORE UPDATE OR DELETE ON accounting_settings FOR EACH ROW "
        "WHEN (OLD.locked_until IS NOT NULL) EXECUTE FUNCTION accounting_locked_day()"
    ),
    "groups": (
        "BEFORE DELETE ON groups FOR EACH ROW EXECUTE FUNCTION accounting_keep_leading_group()"
    ),
}

NEVER_EMPTIED = tuple(table for table in TRIGGERS if table != "groups")


def upgrade() -> None:
    """Adds the columns, the audit log and the triggers."""
    op.add_column(
        "accounts",
        sa.Column("retention_lifted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("accounting_settings", sa.Column("locked_until", sa.Date(), nullable=True))
    op.add_column(
        "accounting_settings",
        sa.Column("integrity_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "accounting_settings",
        sa.Column("integrity_findings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "accounting_documents",
        sa.Column("file_error_at", sa.DateTime(timezone=True), nullable=True),
    )
    # A locked reversal stays negative after the reversed entry was deleted with its expired year
    op.drop_constraint(
        op.f("ck_accounting_entries_amount_positive"), "accounting_entries", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_accounting_entries_amount_positive"),
        "accounting_entries",
        "amount > 0 OR reversal_of_id IS NOT NULL OR locked_at IS NOT NULL",
    )
    op.create_table(
        "accounting_audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        # No reference to the users: the log keeps who it was after the user is gone
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("object_kind", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=True),
        sa.Column("label", sa.String(length=300), server_default="", nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_audit_log_account_id_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_audit_log")),
        sa.UniqueConstraint("account_id", "seq", name="uq_accounting_audit_log_account_id_seq"),
    )
    op.create_index(
        "ix_accounting_audit_log_object_id", "accounting_audit_log", ["object_id"], unique=False
    )
    for statement in FUNCTIONS:
        op.execute(statement)
    for table, definition in TRIGGERS.items():
        op.execute(f"CREATE TRIGGER {table}_keep_books {definition}")
    op.execute(
        "CREATE TRIGGER accounting_audit_log_chain BEFORE INSERT ON accounting_audit_log "
        "FOR EACH ROW EXECUTE FUNCTION accounting_audit_chain()"
    )
    op.execute(
        "CREATE TRIGGER accounting_entries_locked_period BEFORE INSERT OR UPDATE "
        "ON accounting_entries FOR EACH ROW WHEN (NEW.locked_at IS NULL) "
        "EXECUTE FUNCTION accounting_locked_period()"
    )
    for table in NEVER_EMPTIED:
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION accounting_no_truncate()"
        )


def downgrade() -> None:
    """Drops the triggers, the audit log and the columns; what was locked can be changed again."""
    for table in NEVER_EMPTIED:
        op.execute(f"DROP TRIGGER {table}_no_truncate ON {table}")
    op.execute("DROP TRIGGER accounting_entries_locked_period ON accounting_entries")
    op.execute("DROP TRIGGER accounting_audit_log_chain ON accounting_audit_log")
    for table in TRIGGERS:
        op.execute(f"DROP TRIGGER {table}_keep_books ON {table}")
    op.drop_table("accounting_audit_log")
    for name in (
        "accounting_keep_leading_group()",
        "accounting_no_truncate()",
        "accounting_locked_day()",
        "accounting_locked_period()",
        "accounting_audit_only_insert()",
        "accounting_audit_chain()",
        "accounting_audit_hash(text, uuid, integer, timestamptz, uuid, text, text, text, uuid, "
        "text, jsonb)",
        "accounting_frozen_balance()",
        "accounting_frozen_document()",
        "accounting_frozen_part()",
        "accounting_frozen()",
        "tutti_retention_lifted()",
    ):
        op.execute(f"DROP FUNCTION {name}")
    op.drop_constraint(
        op.f("ck_accounting_entries_amount_positive"), "accounting_entries", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_accounting_entries_amount_positive"),
        "accounting_entries",
        "amount > 0 OR reversal_of_id IS NOT NULL",
        # A locked reversal whose entry went with its expired year breaks the old rule
        postgresql_not_valid=True,
    )
    op.drop_column("accounting_documents", "file_error_at")
    op.drop_column("accounting_settings", "integrity_findings")
    op.drop_column("accounting_settings", "integrity_checked_at")
    op.drop_column("accounting_settings", "locked_until")
    op.drop_column("accounts", "retention_lifted_at")
