# SPDX-License-Identifier: AGPL-3.0-or-later
"""Share the address book between modules

The address book of the committee becomes the one of the group: only the names change, the entries
and the links of the letters to them stay.

Refs #1435

Revision ID: 0182
Revises: 0181
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0182"
down_revision: str | None = "0181"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table, old name and new name of each constraint; the table already has its new name
CONSTRAINTS = (
    ("addresses", "pk_committee_addresses", "pk_addresses"),
    ("addresses", "fk_committee_addresses_group_id_groups", "fk_addresses_group_id_groups"),
    (
        "committee_letter_recipients",
        "fk_committee_letter_recipients_address_id_committee_addresses",
        "fk_committee_letter_recipients_address_id_addresses",
    ),
)


def upgrade() -> None:
    """Renames the table with its index and constraints."""
    op.rename_table("committee_addresses", "addresses")
    op.execute(
        "ALTER INDEX ix_committee_addresses_group_id_name RENAME TO ix_addresses_group_id_name"
    )
    for table, old, new in CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new}")


def downgrade() -> None:
    """Gives the old names back."""
    for table, old, new in CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {new} TO {old}")
    op.execute(
        "ALTER INDEX ix_addresses_group_id_name RENAME TO ix_committee_addresses_group_id_name"
    )
    op.rename_table("addresses", "committee_addresses")
