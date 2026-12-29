# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give the books of a club a level of their own

Until now every account had exactly one set of books, so the tables hung on the account. A club and
its friends' association are two legal entities in one account and need books of their own. The new
table ``accounting_books`` names them, and every table of the books gets ``books_id``.

The main books of an account carry the id of the account. All rows therefore keep their meaning, and
so do the hashes of the audit log, which contain that id. A trigger creates them with the account.

``account_id`` stays in the tables: instances of the version before go on working during an update.
A trigger derives the books of a row that names only the account, and the account of every other
row. The unique keys and indexes start with the books from now on.

The rows are taken over by rewriting the tables, which fires no trigger, so locked entries and
closed years need no exception. The tables of the books stay locked until all of them are done, and
so do changes to accounts: a few seconds with 100,000 entries. The rest of the app goes on.

Refs #1388

Revision ID: 0176
Revises: 0175
"""

from collections.abc import Sequence
from typing import NamedTuple

import sqlalchemy as sa
from alembic import op

revision: str = "0176"
down_revision: str | None = "0175"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class Keys(NamedTuple):
    """What of a table starts with the books. Every list of columns leaves them out.

    :param primary: Further columns of the primary key, ``None`` when it is the id of the row.
    :param unique: Columns by end of the name of a unique key. A name that starts with ``=`` does
        not name the books.
    :param indexes: Columns of the indexes, which are named after them.
    """

    primary: tuple[str, ...] | None = None
    unique: dict[str, tuple[str, ...]] = {}
    indexes: tuple[tuple[str, ...], ...] = ()


ONLY_BOOKS: tuple[tuple[str, ...], ...] = ((),)
TABLES = {
    "accounting_audit_log": Keys(unique={"seq": ("seq",)}),
    "accounting_audit_marks": Keys(indexes=(("state",),)),
    "accounting_audit_samples": Keys(indexes=ONLY_BOOKS),
    "accounting_audits": Keys(indexes=(("starts_on",),)),
    "accounting_bank_imports": Keys(indexes=ONLY_BOOKS),
    "accounting_bank_links": Keys(indexes=ONLY_BOOKS),
    "accounting_bank_rules": Keys(indexes=ONLY_BOOKS),
    "accounting_bank_transactions": Keys(indexes=(("status",),)),
    "accounting_budget_lines": Keys(indexes=ONLY_BOOKS),
    "accounting_cost_centers": Keys(
        unique={
            "code": ("code",),
            "group_id": ("group_id",),
            "project": ("planning_project_id",),
        }
    ),
    "accounting_documents": Keys(indexes=(("change_seq",), ("sha256",))),
    "accounting_donation_receipt_items": Keys(indexes=ONLY_BOOKS),
    "accounting_donation_receipts": Keys(unique={"=number": ("year", "number")}),
    "accounting_donation_settings": Keys(primary=()),
    "accounting_donations": Keys(indexes=(("donated_on",),)),
    "accounting_donors": Keys(unique={"=person_id": ("person_id",)}, indexes=(("name",),)),
    "accounting_entries": Keys(indexes=(("booked_on",), ("change_seq",))),
    "accounting_entry_documents": Keys(indexes=ONLY_BOOKS),
    "accounting_entry_lines": Keys(indexes=ONLY_BOOKS),
    "accounting_expense_claims": Keys(
        unique={"=number": ("number",), "=client_id": ("client_id",)}, indexes=(("status",),)
    ),
    "accounting_expense_drafts": Keys(indexes=(("user_id",),)),
    "accounting_expense_payments": Keys(indexes=ONLY_BOOKS),
    "accounting_fiscal_years": Keys(unique={"name": ("name",)}, indexes=(("starts_on",),)),
    "accounting_ledger_accounts": Keys(unique={"number": ("number",)}),
    "accounting_ledger_groups": Keys(unique={"name": ("direction", "name")}),
    "accounting_money_accounts": Keys(indexes=ONLY_BOOKS),
    "accounting_opening_balances": Keys(indexes=ONLY_BOOKS),
    "accounting_payout_details": Keys(primary=("user_id",)),
    "accounting_proposal_accounts": Keys(primary=("topic",)),
    "accounting_proposal_lines": Keys(indexes=ONLY_BOOKS),
    "accounting_proposals": Keys(
        unique={"=source": ("source_kind", "source_id")}, indexes=(("status",),)
    ),
    "accounting_recurring_entries": Keys(indexes=(("next_on",),)),
    "accounting_recurring_lines": Keys(indexes=ONLY_BOOKS),
    "accounting_settings": Keys(primary=()),
    "accounting_sync_deletions": Keys(indexes=(("change_seq",),)),
    "accounting_vat_periods": Keys(unique={"valid_from": ("valid_from",)}),
}
# The one table whose rows go with the account, nothing in it has to be kept
CASCADING = "accounting_sync_deletions"

CREATE_MAIN_BOOKS = """
    CREATE FUNCTION accounting_main_books() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO accounting_books (id, account_id, created_at, updated_at)
        VALUES (NEW.id, NEW.id, now(), now());
        RETURN NULL;
    END
    $$
"""
# Books that do not exist leave the account empty, the foreign key or NOT NULL refuses the row
FILL_BOOKS = """
    CREATE FUNCTION accounting_fill_books() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        NEW.books_id := coalesce(NEW.books_id, NEW.account_id);
        SELECT account_id INTO NEW.account_id FROM accounting_books WHERE id = NEW.books_id;
        RETURN NEW;
    END
    $$
"""


def _replace_functions(scope: str) -> None:
    """Defines the functions of the triggers that look for other rows of the same books.

    They are those of 0138 and 0149 but for the column.

    :param scope: ``books_id``, or ``account_id`` for the way back.
    """
    op.execute(f"""
    CREATE OR REPLACE FUNCTION accounting_frozen_balance() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        year_ids uuid[] := '{{}}';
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
            JOIN accounting_settings books ON books.{scope} = fiscal_year.{scope}
            WHERE fiscal_year.id = OLD.fiscal_year_id
                AND fiscal_year.starts_on <= books.locked_until
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END
    $$
    """)
    op.execute(f"""
    CREATE OR REPLACE FUNCTION accounting_locked_period() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM accounting_settings
            WHERE {scope} = NEW.{scope} AND locked_until >= NEW.booked_on
        ) THEN
            RAISE EXCEPTION 'The books are locked: % on % refused', TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
    END
    $$
    """)
    op.execute(f"""
    CREATE OR REPLACE FUNCTION accounting_audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        last_row record;
    BEGIN
        IF coalesce(current_setting('tutti.books_import', true), '') = 'on' THEN
            RETURN NEW;
        END IF;
        NEW.origin_account_id := NULL;
        SELECT log.seq, log.hash INTO last_row FROM accounting_audit_log log
        WHERE log.{scope} = NEW.{scope} ORDER BY log.seq DESC LIMIT 1;
        NEW.seq := coalesce(last_row.seq, 0) + 1;
        NEW.prev_hash := coalesce(last_row.hash, '');
        NEW.hash := accounting_audit_hash(
            NEW.prev_hash, NEW.{scope}, NEW.seq, NEW.occurred_at, NEW.actor_id, NEW.actor_name,
            NEW.action, NEW.object_kind, NEW.object_id, NEW.label, NEW.data
        );
        RETURN NEW;
    END
    $$
    """)
    # Its index leads with the books, so the entries of a club are found through them
    entries = (
        "accounting_books books ON books.account_id = lead_row.account_id "
        "JOIN accounting_entries entry ON entry.books_id = books.id"
        if scope == "books_id"
        else "accounting_entries entry ON entry.account_id = lead_row.account_id"
    )
    op.execute(f"""
    CREATE OR REPLACE FUNCTION accounting_keep_leading_group() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT tutti_retention_lifted() AND EXISTS (
            SELECT 1 FROM account_module_groups lead_row JOIN {entries}
            WHERE lead_row.group_id = OLD.id AND lead_row.module_key = 'buchhaltung'
                AND entry.status = 'booked'
        ) THEN
            RAISE EXCEPTION 'The group leads the books of its club and cannot be deleted'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END
    $$
    """)


def _move_keys(table: str, keys: Keys, old: str, new: str) -> None:
    """Lets the keys and indexes of a table start with another column.

    :param table: The table.
    :param keys: Its keys and indexes.
    :param old: Column they start with now, ``account_id`` or ``books_id``.
    :param new: Column they start with afterwards.
    """
    if keys.primary is not None:
        op.drop_constraint(op.f(f"pk_{table}"), table, type_="primary")
        op.create_primary_key(op.f(f"pk_{table}"), table, [new, *keys.primary])
    for ending, columns in keys.unique.items():
        plain = ending.startswith("=")
        names = [
            f"uq_{table}_{ending[1:] if plain else f'{scope}_{ending}'}" for scope in (old, new)
        ]
        op.drop_constraint(names[0], table, type_="unique")
        op.create_unique_constraint(names[1], table, [new, *columns])
    for columns in keys.indexes:
        op.drop_index("_".join((f"ix_{table}", old, *columns)), table_name=table)
        op.create_index("_".join((f"ix_{table}", new, *columns)), table, [new, *columns])
    if table == "accounting_donation_receipts":
        op.drop_index("ix_accounting_donation_receipts_queued", table_name=table)
        op.create_index(
            "ix_accounting_donation_receipts_queued",
            table,
            [new],
            postgresql_where=sa.text("mail_state = 'queued'"),
        )


def upgrade() -> None:
    """Creates the books of every account and points the tables to them."""
    op.create_table(
        "accounting_books",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_books_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_books")),
    )
    op.create_index(op.f("ix_accounting_books_account_id"), "accounting_books", ["account_id"])
    # The trigger first: an account added meanwhile waits for its lock and gets its books from it
    op.execute(CREATE_MAIN_BOOKS)
    op.execute(
        "CREATE TRIGGER accounts_main_books AFTER INSERT ON accounts FOR EACH ROW "
        "EXECUTE FUNCTION accounting_main_books()"
    )
    op.execute(
        "INSERT INTO accounting_books (id, account_id, created_at, updated_at) "
        "SELECT id, id, now(), now() FROM accounts"
    )
    op.execute(FILL_BOOKS)
    for table, keys in TABLES.items():
        op.add_column(table, sa.Column("books_id", sa.Uuid(), nullable=True))
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN books_id TYPE uuid USING account_id, "
            "ALTER COLUMN books_id SET NOT NULL"
        )
        op.create_foreign_key(
            op.f(f"fk_{table}_books_id_accounting_books"),
            table,
            "accounting_books",
            ["books_id"],
            ["id"],
            ondelete="CASCADE" if table == CASCADING else None,
        )
        _move_keys(table, keys, "account_id", "books_id")
        # Triggers fire in the order of their names: before those that read the books of the row
        op.execute(
            f"CREATE TRIGGER {table}_books BEFORE INSERT ON {table} FOR EACH ROW "
            "EXECUTE FUNCTION accounting_fill_books()"
        )
    _replace_functions("books_id")


def downgrade() -> None:
    """Hangs the tables on the account again; the names of the books are lost.

    :raises RuntimeError: When an account has further books, their rows would mix with those of the
        club.
    """
    further = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM accounting_books WHERE id <> account_id")
    )
    if further:
        raise RuntimeError(f"{further} sets of books besides the main ones, delete them first")
    _replace_functions("account_id")
    for table, keys in TABLES.items():
        op.execute(f"DROP TRIGGER {table}_books ON {table}")
        _move_keys(table, keys, "books_id", "account_id")
        op.drop_column(table, "books_id")
    op.execute("DROP FUNCTION accounting_fill_books()")
    op.execute("DROP TRIGGER accounts_main_books ON accounts")
    op.execute("DROP FUNCTION accounting_main_books()")
    op.drop_table("accounting_books")
