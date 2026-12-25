# SPDX-License-Identifier: AGPL-3.0-or-later
"""Count expense claims and keep who pays a payment file

The number of a deleted expense claim was given to the next one. The counter starts at the highest
number a club has given, the history also knows those of deleted claims.

A payment file changed when the IBAN of its money account or the name of the club did, although
its reference stayed. Existing files get the values of today, those are what a download gives now.

Refs #1060

Revision ID: 0166
Revises: 0162
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0166"
down_revision: str | None = "0162"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS = "accounting_settings"
PAYMENTS = "accounting_expense_payments"


def upgrade() -> None:
    """Adds counter and payer and fills both from what is there."""
    op.add_column(
        SETTINGS, sa.Column("last_claim_number", sa.Integer(), server_default="0", nullable=False)
    )
    op.execute(
        sa.text(
            "UPDATE accounting_settings AS books SET last_claim_number = given.number "
            "FROM (SELECT account_id, max(number) AS number FROM ("
            "SELECT account_id, number FROM accounting_expense_claims "
            "UNION ALL "
            "SELECT groups.account_id, "
            "CAST(substring(event.data->>'number' FROM '^AL-([0-9]{1,9})$') AS integer) "
            "FROM object_events AS event JOIN groups ON groups.id = event.group_id "
            "WHERE event.kind = 'buchhaltung.expense'"
            ") AS every GROUP BY account_id) AS given "
            "WHERE given.account_id = books.account_id AND given.number IS NOT NULL"
        )
    )
    op.add_column(PAYMENTS, sa.Column("debtor_name", sa.Text(), server_default="", nullable=False))
    op.add_column(PAYMENTS, sa.Column("iban_token", sa.Text(), server_default="", nullable=False))
    op.add_column(
        PAYMENTS, sa.Column("iban_hint", sa.String(length=40), server_default="", nullable=False)
    )
    op.execute(
        sa.text(
            "UPDATE accounting_expense_payments AS payment SET debtor_name = accounts.name, "
            "iban_token = money.iban_token, iban_hint = money.iban_hint "
            "FROM accounting_money_accounts AS money, accounts "
            "WHERE money.id = payment.money_account_id AND accounts.id = payment.account_id"
        )
    )


def downgrade() -> None:
    """Drops both again."""
    op.drop_column(PAYMENTS, "iban_hint")
    op.drop_column(PAYMENTS, "iban_token")
    op.drop_column(PAYMENTS, "debtor_name")
    op.drop_column(SETTINGS, "last_claim_number")
