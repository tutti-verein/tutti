# SPDX-License-Identifier: AGPL-3.0-or-later
"""Index the texts of the committee for the search

Refs #600

Adds two GIN indexes to each table the search of the committee reads (agenda items, decisions,
tasks and topics): one on the German full-text vector of the searched columns and one on their
lower-case, accent-free text for trigrams (``gin_trgm_ops``, typos). The expressions are spelled
out here and must equal those of ``models/committee.py`` (``search_indexes``) character for
character in meaning, because PostgreSQL uses an expression index only for the same expression.
No data changes. ``CREATE INDEX`` runs without ``CONCURRENTLY`` and briefly blocks writes to the
four tables while it builds; at the size of a committee's minutes that is a matter of
milliseconds and harmless.

Revision ID: 0100
Revises: 0099
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0100"
down_revision: str | None = "0099"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table and the columns that are searched, in the order they are joined
SEARCHED: dict[str, tuple[str, ...]] = {
    "committee_items": ("title", "preparation", "result"),
    "committee_decisions": ("text", "condition"),
    "committee_tasks": ("title", "note"),
    "committee_topics": ("title", "description"),
}


def _text(columns: tuple[str, ...]) -> str:
    """Joins the searched columns into one text, ``NULL`` as empty.

    :param columns: Names of the columns.
    :return: SQL expression of type text.
    """
    return " || ' ' || ".join(f"coalesce({name}, '')" for name in columns)


def upgrade() -> None:
    """Creates the full-text and the trigram index of every searched table."""
    for table, columns in SEARCHED.items():
        op.execute(
            f"CREATE INDEX ix_{table}_search_vector ON {table} "
            f"USING gin (to_tsvector('german'::regconfig, {_text(columns)}))"
        )
        op.execute(
            f"CREATE INDEX ix_{table}_search_trigrams ON {table} "
            f"USING gin (f_unaccent(lower({_text(columns)})) gin_trgm_ops)"
        )


def downgrade() -> None:
    """Drops the indexes."""
    for table in SEARCHED:
        op.execute(f"DROP INDEX ix_{table}_search_trigrams")
        op.execute(f"DROP INDEX ix_{table}_search_vector")
