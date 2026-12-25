# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let the books propose what a fee run collected

The new topic gets the ledger account of the membership fees where the club uses the SKR 42. The
check of the topics also learns the one of the expense claims, which was missing.

Refs #720

Revision ID: 0171
Revises: 0170
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0171"
down_revision: str | None = "0170"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "accounting_proposal_accounts"
BEFORE = ("score_purchase", "item_purchase", "repair", "cash_desk")
AFTER = (*BEFORE, "expense", "membership_fee")
# "Mitgliedsbeiträge" of the SKR 42
LEDGER = "40000"


def _allow(topics: tuple[str, ...]) -> None:
    """Replaces the check of the topics.

    :param topics: Allowed values.
    """
    name = op.f(f"ck_{TABLE}_topic")
    op.drop_constraint(name, TABLE, type_="check")
    op.create_check_constraint(name, TABLE, f"topic IN ({', '.join(map(repr, topics))})")


def upgrade() -> None:
    """Allows the topics and chooses the usual ledger account of the books that have it."""
    _allow(AFTER)
    op.execute(
        f"""
        INSERT INTO {TABLE} (account_id, topic, ledger_account_id, created_at, updated_at)
        SELECT ledger.account_id, 'membership_fee', ledger.id, now(), now()
        FROM accounting_ledger_accounts AS ledger
        JOIN accounting_settings AS settings ON settings.account_id = ledger.account_id
        WHERE settings.chart = 'skr42' AND ledger.number = '{LEDGER}'
          AND ledger.kind = 'income' AND NOT ledger.archived
        """
    )


def downgrade() -> None:
    """Forgets the accounts and proposals of the topics the check did not know."""
    op.execute("DELETE FROM accounting_proposals WHERE source_kind = 'mitglieder.fee_run'")
    op.execute(f"DELETE FROM {TABLE} WHERE topic IN ('expense', 'membership_fee')")
    _allow(BEFORE)
