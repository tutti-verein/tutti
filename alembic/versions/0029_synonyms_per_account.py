# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let accounts have their own instrument synonyms next to the operator's standard ones

Revision ID: 0029
Revises: 0028
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``instrument_synonyms.account_id`` and splits the unique spelling by scope.

    Existing synonyms stay without an account: they are the standard synonyms of the operator,
    which includes spellings that groups added or the import assistant learned earlier. They
    only name instruments, so sharing them is harmless, and the single account keeps its
    recognition as before.
    """
    # NULL means "standard synonym of the operator", it counts for every account
    op.add_column("instrument_synonyms", sa.Column("account_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_instrument_synonyms_account_id_accounts"),
        "instrument_synonyms",
        "accounts",
        ["account_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_index("uq_instrument_synonyms_lower_synonym", table_name="instrument_synonyms")
    op.create_index(
        "uq_instrument_synonyms_standard_synonym",
        "instrument_synonyms",
        [sa.text("lower(synonym)")],
        unique=True,
        postgresql_where=sa.text("account_id IS NULL"),
    )
    op.create_index(
        "uq_instrument_synonyms_account_synonym",
        "instrument_synonyms",
        ["account_id", sa.text("lower(synonym)")],
        unique=True,
        postgresql_where=sa.text("account_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Removes the synonyms of accounts and restores the global unique spelling."""
    op.execute("DELETE FROM instrument_synonyms WHERE account_id IS NOT NULL")
    op.drop_index("uq_instrument_synonyms_account_synonym", table_name="instrument_synonyms")
    op.drop_index("uq_instrument_synonyms_standard_synonym", table_name="instrument_synonyms")
    op.create_index(
        "uq_instrument_synonyms_lower_synonym",
        "instrument_synonyms",
        [sa.text("lower(synonym)")],
        unique=True,
    )
    op.drop_constraint(
        op.f("fk_instrument_synonyms_account_id_accounts"),
        "instrument_synonyms",
        type_="foreignkey",
    )
    op.drop_column("instrument_synonyms", "account_id")
