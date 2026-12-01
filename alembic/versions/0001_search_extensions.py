# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add search extensions and German collation

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates unaccent, pg_trgm, the immutable ``f_unaccent`` and the German collation."""
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    # unaccent() itself is only STABLE and therefore unusable in an index expression
    op.execute(
        """
        CREATE FUNCTION f_unaccent(input text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        RETURN public.unaccent('public.unaccent'::regdictionary, input)
        """
    )
    op.execute("CREATE COLLATION german (provider = icu, locale = 'de-DE')")


def downgrade() -> None:
    """Drops the collation, the function and both extensions."""
    op.execute("DROP COLLATION german")
    op.execute("DROP FUNCTION f_unaccent(text)")
    op.execute("DROP EXTENSION pg_trgm")
    op.execute("DROP EXTENSION unaccent")
