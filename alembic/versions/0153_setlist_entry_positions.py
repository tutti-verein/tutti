# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give every line of a setlist its own position

Refs #1083

Two saves of a setlist at the same time left the lines of both behind, each position twice. The
constraint makes that impossible. Lists that are mixed already are counted anew in the order they
were shown; a folder, which lists each score set once, loses the second line of a score set. What
belongs to an event setlist cannot be told from outside, there both lines stay. Changed setlists
get a new change number, so the apps fetch them again.

Revision ID: 0153
Revises: 0152
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0153"
down_revision: str | None = "0152"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "uq_setlist_entries_setlist_id_position"

# The old version still saves while this runs and takes these tables in no fixed order. When one
# of its saves crosses this, Postgres refuses one of the two; the container then ends and its
# restart policy runs this again
LOCK = "LOCK TABLE groups, setlists, setlist_entries IN SHARE ROW EXCLUSIVE MODE"

REMEMBER = """
CREATE TEMPORARY TABLE mixed_setlists ON COMMIT DROP AS
SELECT DISTINCT setlist_id AS id FROM (
    SELECT setlist_id FROM setlist_entries GROUP BY setlist_id, position HAVING count(*) > 1
    UNION ALL
    SELECT e.setlist_id FROM setlist_entries e JOIN setlists s ON s.id = e.setlist_id
    WHERE s.kind = 'repertoire' AND e.score_set_id IS NOT NULL
    GROUP BY e.setlist_id, e.score_set_id HAVING count(*) > 1
) AS found
"""

DROP_REPEATS = """
DELETE FROM setlist_entries WHERE id IN (
    SELECT id FROM (
        SELECT e.id, row_number() OVER (
            PARTITION BY e.setlist_id, e.score_set_id ORDER BY e.position, e.added_at, e.id
        ) AS nth
        FROM setlist_entries e
        JOIN setlists s ON s.id = e.setlist_id
        JOIN mixed_setlists m ON m.id = s.id
        WHERE s.kind = 'repertoire' AND e.score_set_id IS NOT NULL
    ) AS counted WHERE nth > 1
)
"""

RENUMBER = """
UPDATE setlist_entries SET position = counted.nth - 1
FROM (
    SELECT e.id, row_number() OVER (
        PARTITION BY e.setlist_id ORDER BY e.position, e.added_at, e.id
    ) AS nth
    FROM setlist_entries e JOIN mixed_setlists m ON m.id = e.setlist_id
) AS counted
WHERE setlist_entries.id = counted.id
"""

NUMBER_GROUPS = """
UPDATE groups SET change_seq = change_seq + 1
WHERE id IN (SELECT s.group_id FROM setlists s JOIN mixed_setlists m ON m.id = s.id)
"""

NUMBER_SETLISTS = """
UPDATE setlists SET change_seq = groups.change_seq
FROM groups, mixed_setlists
WHERE groups.id = setlists.group_id AND mixed_setlists.id = setlists.id
"""


def upgrade() -> None:
    """Cleans mixed setlists up and adds the constraint."""
    for statement in (LOCK, REMEMBER, DROP_REPEATS, RENUMBER, NUMBER_GROUPS, NUMBER_SETLISTS):
        op.execute(statement)
    op.create_unique_constraint(
        CONSTRAINT,
        "setlist_entries",
        ["setlist_id", "position"],
        deferrable=True,
        initially="DEFERRED",
    )


def downgrade() -> None:
    """Removes the constraint; the cleaned lists stay."""
    op.drop_constraint(CONSTRAINT, "setlist_entries", type_="unique")
