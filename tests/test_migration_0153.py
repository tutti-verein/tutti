# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0153 (one position per line of a setlist, #1083) with lists two saves had mixed."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0152"
AFTER = "0153"

SETUP = """
INSERT INTO accounts (id, name, state, created_at)
VALUES ('00000000-0000-0000-0000-0000000000aa', 'A', 'active', now());
INSERT INTO groups (id, slug, name, account_id, print_primary_color, print_accent_color,
                    print_font, change_seq, created_at)
SELECT md5(slug)::uuid, slug, slug, '00000000-0000-0000-0000-0000000000aa', '#000000', '#000000',
       'serif', 10, now() FROM unnest(ARRAY['mixed', 'fine']) AS slug;
INSERT INTO pieces (id, account_id, title, tags)
SELECT md5(title)::uuid, '00000000-0000-0000-0000-0000000000aa', title, '{}'
FROM unnest(ARRAY['A', 'B', 'C']) AS title;
INSERT INTO score_sets (id, group_id, piece_id, status, created_at)
SELECT md5(slug || title)::uuid, md5(slug)::uuid, md5(title)::uuid, 'complete', now()
FROM unnest(ARRAY['mixed', 'fine']) AS slug, unnest(ARRAY['A', 'B', 'C']) AS title;
INSERT INTO setlist_types (id, group_id, name, position, created_at)
VALUES (md5('type')::uuid, md5('mixed')::uuid, 'Fest', 0, now());
INSERT INTO setlists (id, group_id, name, kind, type_id, status, change_seq, created_at) VALUES
    (md5('folder')::uuid, md5('mixed')::uuid, 'folder', 'repertoire', NULL, 'planned', 3, now()),
    (md5('event')::uuid, md5('mixed')::uuid, 'event', 'event', md5('type')::uuid, 'planned', 4,
     now()),
    (md5('clean')::uuid, md5('fine')::uuid, 'clean', 'repertoire', NULL, 'planned', 5, now());
"""

# Setlist, position, title: "folder" and "event" hold A B and B C, "clean" has only a gap
LINES = [
    ("folder", "mixed", 0, "A"),
    ("folder", "mixed", 0, "B"),
    ("folder", "mixed", 1, "B"),
    ("folder", "mixed", 1, "C"),
    ("event", "mixed", 0, "A"),
    ("event", "mixed", 0, "B"),
    ("event", "mixed", 1, "B"),
    ("event", "mixed", 1, "C"),
    ("clean", "fine", 0, "A"),
    ("clean", "fine", 2, "C"),
]
INSERT = text(
    "INSERT INTO setlist_entries (id, group_id, setlist_id, position, kind, score_set_id, added_at)"
    " VALUES (gen_random_uuid(), md5(:slug)::uuid, md5(:setlist)::uuid, :position, 'piece',"
    " md5(:slug || :title)::uuid, now() + :nth * interval '1 second')"
)


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0153").render_as_string(hide_password=False)
    recreate_database(own)
    config = Config(REPOSITORY_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", own.replace("%", "%%"))
    engine = create_engine(own)
    yield config, engine
    engine.dispose()
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{make_url(own).database}" WITH (FORCE)'))
    maintenance.dispose()


def lines_of(db: Connection, setlist: str) -> list[tuple[int, str]]:
    """Reads the lines of a setlist.

    :param db: Open connection.
    :param setlist: Its name.
    :return: Position and title per line, in order.
    """
    query = text(
        "SELECT e.position, p.title FROM setlist_entries e "
        "JOIN score_sets s ON s.id = e.score_set_id JOIN pieces p ON p.id = s.piece_id "
        "WHERE e.setlist_id = md5(:setlist)::uuid ORDER BY e.position"
    )
    return [tuple(row) for row in db.execute(query, {"setlist": setlist})]


def test_mixed_setlists_are_counted_anew(migration_database: tuple[Config, Engine]) -> None:
    """A folder loses repeated pieces, an event keeps every line, an intact list stays as it is."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.execute(text(SETUP))
        for nth, (setlist, slug, position, title) in enumerate(LINES):
            values = {"setlist": setlist, "slug": slug, "position": position, "title": title}
            db.execute(INSERT, {**values, "nth": nth})

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        assert lines_of(db, "folder") == [(0, "A"), (1, "B"), (2, "C")]
        assert lines_of(db, "event") == [(0, "A"), (1, "B"), (2, "B"), (3, "C")]
        assert lines_of(db, "clean") == [(0, "A"), (2, "C")]
        numbers = dict(db.execute(text("SELECT name, change_seq FROM setlists")).tuples().all())
        assert numbers == {"folder": 11, "event": 11, "clean": 5}
        groups = dict(db.execute(text("SELECT slug, change_seq FROM groups")).tuples().all())
        assert groups == {"mixed": 11, "fine": 10}

    again = {"setlist": "clean", "slug": "fine", "position": 0, "title": "B", "nth": 0}
    with pytest.raises(IntegrityError, match="uq_setlist_entries"), engine.begin() as db:
        db.execute(INSERT, again)

    command.downgrade(config, BEFORE)
    with engine.begin() as db:
        db.execute(INSERT, again)
