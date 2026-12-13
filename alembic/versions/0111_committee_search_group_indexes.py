# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lead the GIN indexes of the committee search with the group

Refs #793

The GIN indexes of the search (migration 0100, #600, and 0104, #752) hold the entries of every
group, so a word found in many groups returns the rows of all of them from the index and the
filter by group only follows at the recheck. This migration replaces them with composite indexes
``(group_id, <expression>)`` (extension ``btree_gin``, a trusted extension that the owner of the
database may create, like ``pg_trgm`` in 0001), so a search reads only the entries of its group.
The expressions are those of 0100 and 0104 and of ``models/committee.py`` (``search_indexes``);
PostgreSQL uses an expression index only for the same expression. No data changes. ``DROP INDEX``
takes an ACCESS EXCLUSIVE lock and the whole migration runs in one transaction, so the five tables
are locked (reads and writes) until all new indexes are built: seconds, up to tens of seconds for
large data. That is acceptable because migrations run at deploy before the app starts, so no
request waits on the lock; ``CONCURRENTLY`` is deliberately not used (it cannot run in the
transaction and would leave the search without indexes or with invalid ones if it failed midway).

Revision ID: 0111
Revises: 0110
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0111"
down_revision: str | None = "0110"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table and the columns that are searched, in the order they are joined (as in 0100 and 0104)
SEARCHED: dict[str, tuple[str, ...]] = {
    "committee_items": ("title", "preparation", "result"),
    "committee_decisions": ("text", "condition"),
    "committee_tasks": ("title", "note"),
    "committee_topics": ("title", "description"),
    "committee_bylaw_paragraphs": ("text",),
}


def _text(columns: tuple[str, ...]) -> str:
    """Joins the searched columns into one text, ``NULL`` as empty.

    :param columns: Names of the columns.
    :return: SQL expression of type text.
    """
    return " || ' ' || ".join(f"coalesce({name}, '')" for name in columns)


def _create(table: str, group_first: bool) -> None:
    """Creates the full-text and the trigram index of a table, with or without ``group_id``.

    :param table: Name of the table.
    :param group_first: Whether the indexes lead with ``group_id``.
    """
    text = _text(SEARCHED[table])
    lead = "group_id, " if group_first else ""
    op.execute(
        f"CREATE INDEX ix_{table}_search_vector ON {table} "
        f"USING gin ({lead}to_tsvector('german'::regconfig, {text}))"
    )
    op.execute(
        f"CREATE INDEX ix_{table}_search_trigrams ON {table} "
        f"USING gin ({lead}f_unaccent(lower({text})) gin_trgm_ops)"
    )


def _drop(table: str) -> None:
    """Drops the two search indexes of a table.

    :param table: Name of the table.
    """
    op.execute(f"DROP INDEX ix_{table}_search_trigrams")
    op.execute(f"DROP INDEX ix_{table}_search_vector")


def upgrade() -> None:
    """Replaces the search indexes with ones that lead with the group."""
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gin")
    for table in SEARCHED:
        _drop(table)
        _create(table, group_first=True)


def downgrade() -> None:
    """Restores the search indexes of 0100 and 0104; the extension stays."""
    for table in SEARCHED:
        _drop(table)
        _create(table, group_first=False)
