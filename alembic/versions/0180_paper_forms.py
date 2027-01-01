# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep the texts of blank forms on paper

The declaration of joining has its own texts for every legal entity (``joining_form``, only what
differs from the built-in ones), the sheet for expenses a note and a footer. Everything is empty at
first, so every club gets the built-in texts.

Refs #1429

Revision ID: 0180
Revises: 0179
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0180"
down_revision: str | None = "0179"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITIES = ("register_settings", "register_creditors")
SETTINGS = "accounting_settings"
TEXTS = ("expense_sheet_note", "expense_sheet_footer")


def upgrade() -> None:
    """Adds the texts, empty for everybody."""
    for table in ENTITIES:
        op.add_column(
            table,
            sa.Column(
                "joining_form",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'{}'::jsonb"),
                nullable=False,
            ),
        )
    for name in TEXTS:
        op.add_column(SETTINGS, sa.Column(name, sa.String(1000), server_default="", nullable=False))


def downgrade() -> None:
    """Drops the texts."""
    for name in reversed(TEXTS):
        op.drop_column(SETTINGS, name)
    for table in reversed(ENTITIES):
        op.drop_column(table, "joining_form")
