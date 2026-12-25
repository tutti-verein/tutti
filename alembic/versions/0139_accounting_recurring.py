# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recurring entries of the books

Refs #1004

Adds the templates of payments that come again and again (``accounting_recurring_entries`` with
their lines). A draft made from one names the template and the date it was made for; both together
are unique, so two instances never make the same draft. The template may be deleted while a locked
entry names it: the trigger that guards locked entries lets the reference go.

Revision ID: 0139
Revises: 0138
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0139"
down_revision: str | None = "0138"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RHYTHM = ("monthly", "quarterly", "half_yearly", "yearly")
ENTRY_DIRECTION = ("in", "out", "transfer")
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
# Columns of a locked entry that may still change (0138)
FREE = ("exported_at", "change_seq", "updated_at", "created_by_id", "booked_by_id")


def _one_of(table: str, column: str, values: tuple[str, ...]) -> sa.CheckConstraint:
    """Builds the check that a column holds a value of its enum; ``NULL`` passes.

    :param table: Name of the table.
    :param column: Name of the column.
    :param values: Allowed values.
    :return: The constraint, named as the naming convention does.
    """
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=op.f(f"ck_{table}_{column}"))


def _guard_entries(free: tuple[str, ...]) -> None:
    """Replaces the trigger that keeps locked entries as they are.

    :param free: Columns that may still change.
    """
    columns = ", ".join(f"'{name}'" for name in free)
    op.execute("DROP TRIGGER accounting_entries_keep_books ON accounting_entries")
    op.execute(
        "CREATE TRIGGER accounting_entries_keep_books BEFORE UPDATE OR DELETE "
        "ON accounting_entries FOR EACH ROW WHEN (OLD.locked_at IS NOT NULL) "
        f"EXECUTE FUNCTION accounting_frozen({columns})"
    )


def upgrade() -> None:
    """Creates the templates and the reference of an entry to its template."""
    op.create_table(
        "accounting_recurring_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("rhythm", sa.String(length=16), nullable=False),
        sa.Column("next_on", sa.Date(), nullable=False),
        sa.Column("due_day", sa.SmallInteger(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("paused", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("money_account_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_money_account_id", sa.Uuid(), nullable=True),
        sa.Column("counterparty", sa.String(length=200), server_default="", nullable=False),
        sa.Column("text", sa.String(length=500), server_default="", nullable=False),
        sa.Column("no_document_reason", sa.String(length=200), server_default="", nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(direction = 'transfer') = (transfer_money_account_id IS NOT NULL)",
            name=op.f("ck_accounting_recurring_entries_transfer_has_target"),
        ),
        sa.CheckConstraint(
            "amount > 0", name=op.f("ck_accounting_recurring_entries_amount_positive")
        ),
        sa.CheckConstraint(
            "due_day BETWEEN 1 AND 31", name=op.f("ck_accounting_recurring_entries_due_day")
        ),
        sa.CheckConstraint(
            "transfer_money_account_id <> money_account_id",
            name=op.f("ck_accounting_recurring_entries_transfer_moves"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_recurring_entries_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_accounting_recurring_entries_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f("fk_accounting_recurring_entries_money_account_id_accounting_money_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["transfer_money_account_id"],
            ["accounting_money_accounts.id"],
            name=op.f(
                "fk_accounting_recurring_entries_transfer_money_account_id_accounting_money_accounts"
            ),
        ),
        _one_of("accounting_recurring_entries", "rhythm", RHYTHM),
        _one_of("accounting_recurring_entries", "direction", ENTRY_DIRECTION),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_recurring_entries")),
    )
    op.create_index(
        "ix_accounting_recurring_entries_account_id_next_on",
        "accounting_recurring_entries",
        ["account_id", "next_on"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_recurring_entries_money_account_id"),
        "accounting_recurring_entries",
        ["money_account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_recurring_entries_transfer_money_account_id"),
        "accounting_recurring_entries",
        ["transfer_money_account_id"],
        unique=False,
    )
    op.create_table(
        "accounting_recurring_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("recurring_entry_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("sphere", sa.String(length=16), nullable=True),
        sa.Column("tax_key", sa.String(length=16), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("text", sa.String(length=200), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "amount <> 0", name=op.f("ck_accounting_recurring_lines_amount_not_zero")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_recurring_lines_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_recurring_lines_cost_center_id_accounting_cost_centers"),
        ),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"],
            ["accounting_ledger_accounts.id"],
            name=op.f("fk_accounting_recurring_lines_ledger_account_id_accounting_ledger_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["recurring_entry_id"],
            ["accounting_recurring_entries.id"],
            name=op.f(
                "fk_accounting_recurring_lines_recurring_entry_id_accounting_recurring_entries"
            ),
            ondelete="CASCADE",
        ),
        _one_of("accounting_recurring_lines", "sphere", SPHERE),
        _one_of("accounting_recurring_lines", "tax_key", TAX_KEY),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_recurring_lines")),
    )
    op.create_index(
        op.f("ix_accounting_recurring_lines_account_id"),
        "accounting_recurring_lines",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_recurring_lines_cost_center_id"),
        "accounting_recurring_lines",
        ["cost_center_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_accounting_recurring_lines_ledger_account_id"),
        "accounting_recurring_lines",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_accounting_recurring_lines_recurring_entry_id_position",
        "accounting_recurring_lines",
        ["recurring_entry_id", "position"],
        unique=False,
    )
    op.add_column("accounting_entries", sa.Column("recurring_entry_id", sa.Uuid(), nullable=True))
    op.add_column("accounting_entries", sa.Column("recurring_on", sa.Date(), nullable=True))
    op.create_unique_constraint(
        "uq_accounting_entries_recurring",
        "accounting_entries",
        ["recurring_entry_id", "recurring_on"],
    )
    op.create_foreign_key(
        op.f("fk_accounting_entries_recurring_entry_id_accounting_recurring_entries"),
        "accounting_entries",
        "accounting_recurring_entries",
        ["recurring_entry_id"],
        ["id"],
        ondelete="SET NULL",
    )
    _guard_entries((*FREE, "recurring_entry_id"))


def downgrade() -> None:
    """Drops the templates; the drafts made from them stay."""
    _guard_entries(FREE)
    op.drop_constraint(
        op.f("fk_accounting_entries_recurring_entry_id_accounting_recurring_entries"),
        "accounting_entries",
        type_="foreignkey",
    )
    op.drop_constraint("uq_accounting_entries_recurring", "accounting_entries", type_="unique")
    op.drop_column("accounting_entries", "recurring_on")
    op.drop_column("accounting_entries", "recurring_entry_id")
    op.drop_index(
        "ix_accounting_recurring_lines_recurring_entry_id_position",
        table_name="accounting_recurring_lines",
    )
    op.drop_index(
        op.f("ix_accounting_recurring_lines_ledger_account_id"),
        table_name="accounting_recurring_lines",
    )
    op.drop_index(
        op.f("ix_accounting_recurring_lines_cost_center_id"),
        table_name="accounting_recurring_lines",
    )
    op.drop_index(
        op.f("ix_accounting_recurring_lines_account_id"), table_name="accounting_recurring_lines"
    )
    op.drop_table("accounting_recurring_lines")
    op.drop_index(
        op.f("ix_accounting_recurring_entries_transfer_money_account_id"),
        table_name="accounting_recurring_entries",
    )
    op.drop_index(
        op.f("ix_accounting_recurring_entries_money_account_id"),
        table_name="accounting_recurring_entries",
    )
    op.drop_index(
        "ix_accounting_recurring_entries_account_id_next_on",
        table_name="accounting_recurring_entries",
    )
    op.drop_table("accounting_recurring_entries")
