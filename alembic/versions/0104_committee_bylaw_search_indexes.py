# SPDX-License-Identifier: AGPL-3.0-or-later
"""Index the paragraphs of the regulations for the search

Refs #752

Adds the two GIN indexes of the search of the committee (#600, migration 0100) to the paragraphs
of the regulations: one on the German full-text vector of the text and one on its lower-case,
accent-free form for trigrams. The expressions equal those of ``models/committee.py``
(``search_indexes``), because PostgreSQL uses an expression index only for the same expression.
No data changes; the table is small, so building the indexes without ``CONCURRENTLY`` is harmless.

Revision ID: 0104
Revises: 0103
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0104"
down_revision: str | None = "0103"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "committee_bylaw_paragraphs"
TEXT = "coalesce(text, '')"


def upgrade() -> None:
    """Creates the full-text and the trigram index of the paragraph text."""
    op.execute(
        f"CREATE INDEX ix_{TABLE}_search_vector ON {TABLE} "
        f"USING gin (to_tsvector('german'::regconfig, {TEXT}))"
    )
    op.execute(
        f"CREATE INDEX ix_{TABLE}_search_trigrams ON {TABLE} "
        f"USING gin (f_unaccent(lower({TEXT})) gin_trgm_ops)"
    )


def downgrade() -> None:
    """Drops the indexes."""
    op.execute(f"DROP INDEX ix_{TABLE}_search_trigrams")
    op.execute(f"DROP INDEX ix_{TABLE}_search_vector")
