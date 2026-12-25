# SPDX-License-Identifier: AGPL-3.0-or-later
"""The audit log of the books survives a move to another installation

Refs #706

The hash of a row of ``accounting_audit_log`` covers the account it was written in, but an imported
account has an id of its own. ``origin_account_id`` keeps the former one for the rows that came with
an import, so their hashes stay right. The trigger that numbers and chains new rows leaves them as
they are while ``SET LOCAL tutti.books_import = 'on'`` is set, which only the import of an account
does; ``audit.check_books`` checks the chain afterwards.

Revision ID: 0149
Revises: 0148
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0149"
down_revision: str | None = "0148"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What the trigger did since 0138: the next number and the hash over the row before
CHAIN = """
        SELECT log.seq, log.hash INTO last_row FROM accounting_audit_log log
        WHERE log.account_id = NEW.account_id ORDER BY log.seq DESC LIMIT 1;
        NEW.seq := coalesce(last_row.seq, 0) + 1;
        NEW.prev_hash := coalesce(last_row.hash, '');
        NEW.hash := accounting_audit_hash(
            NEW.prev_hash, NEW.account_id, NEW.seq, NEW.occurred_at, NEW.actor_id, NEW.actor_name,
            NEW.action, NEW.object_kind, NEW.object_id, NEW.label, NEW.data
        );
        RETURN NEW;
"""


def _replace(before: str = "") -> None:
    """Defines the function of the trigger.

    :param before: Statements that run before a row is numbered.
    """
    op.execute(
        f"""
    CREATE OR REPLACE FUNCTION accounting_audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        last_row record;
    BEGIN{before}{CHAIN}    END
    $$
    """
    )


def upgrade() -> None:
    """Adds the column and lets the import of an account bring rows with their hashes."""
    op.add_column("accounting_audit_log", sa.Column("origin_account_id", sa.Uuid(), nullable=True))
    _replace("""
        IF coalesce(current_setting('tutti.books_import', true), '') = 'on' THEN
            RETURN NEW;
        END IF;
        NEW.origin_account_id := NULL;""")


def downgrade() -> None:
    """Drops the column again; the chain of imported books counts as broken from then on."""
    _replace()
    op.drop_column("accounting_audit_log", "origin_account_id")
