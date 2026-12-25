# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0151 (rights version raised once per statement, #1017).

Every change that can alter the rights of a member has to raise ``groups.rights_version``, or
cached permissions would outlive it. The same changes run at 0151 and again after the downgrade.
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

SETUP = """
INSERT INTO accounts (id, name, state, created_at)
VALUES ('00000000-0000-0000-0000-0000000000aa', 'A', 'active', now());
INSERT INTO groups (id, slug, name, account_id, print_primary_color, print_accent_color,
                    print_font, created_at)
SELECT md5(slug)::uuid, slug, slug, '00000000-0000-0000-0000-0000000000aa', '#000000', '#000000',
       'serif', now() FROM unnest(ARRAY['one', 'two', 'three']) AS slug;
INSERT INTO users (id, oidc_subject, display_name, is_admin, created_at, last_login_at)
VALUES ('00000000-0000-0000-0000-0000000000bb', 's', 'A', false, now(), now());
INSERT INTO roles (id, group_id, name)
SELECT md5(slug || name)::uuid, md5(slug)::uuid, name
FROM unnest(ARRAY['one', 'two', 'three']) AS slug, unnest(ARRAY['r', 's']) AS name;
INSERT INTO memberships (id, user_id, group_id)
SELECT md5(slug || 'm')::uuid, '00000000-0000-0000-0000-0000000000bb', md5(slug)::uuid
FROM unnest(ARRAY['one', 'two', 'three']) AS slug;
"""
# The user goes and takes the memberships of every group along, so only cascades raise the versions
USER_GONE = "DELETE FROM users"
CASCADES = ("DELETE FROM roles", "DELETE FROM memberships", USER_GONE)

# Statement and the groups whose version it raises; "three" is never touched
CHANGES = [
    (
        "INSERT INTO role_permissions (role_id, permission) SELECT md5(slug || 'r')::uuid, key "
        "FROM unnest(ARRAY['one', 'two']) AS slug, unnest(ARRAY['a', 'b', 'c']) AS key",
        {"one", "two"},
    ),
    ("UPDATE role_permissions SET permission = 'd' WHERE permission = 'c'", {"one", "two"}),
    (
        "DELETE FROM role_permissions WHERE permission = 'd' AND role_id = md5('oner')::uuid",
        {"one"},
    ),
    (
        "INSERT INTO membership_roles (membership_id, role_id) "
        "SELECT md5(slug || 'm')::uuid, md5(slug || 'r')::uuid "
        "FROM unnest(ARRAY['one', 'two']) AS slug",
        {"one", "two"},
    ),
    (
        "UPDATE membership_roles SET role_id = md5('twos')::uuid "
        "WHERE membership_id = md5('twom')::uuid",
        {"two"},
    ),
    ("DELETE FROM membership_roles WHERE membership_id = md5('twom')::uuid", {"two"}),
    # Both with rows that go by cascade
    ("DELETE FROM roles WHERE id = md5('oner')::uuid", {"one"}),
    ("DELETE FROM memberships WHERE group_id = md5('one')::uuid", {"one"}),
    ("DELETE FROM role_permissions WHERE permission = 'none'", set()),
    (USER_GONE, {"two", "three"}),
    # The group is gone before its rows are, that must not fail
    ("DELETE FROM groups WHERE slug = 'two'", set()),
]


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0151").render_as_string(hide_password=False)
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


def versions(db: Connection) -> dict[str, int]:
    """Reads the rights version of every group.

    :param db: Open connection.
    :return: Version by slug.
    """
    return {
        slug: version
        for slug, version in db.execute(text("SELECT slug, rights_version FROM groups"))
    }


def check_changes(engine: Engine, *, once: bool) -> None:
    """Runs every change and compares which versions rose, then takes all of it back.

    :param engine: Engine of the migrated database.
    :param once: Whether a statement raises a version by one, however many rows it touches.
    """
    with engine.connect() as db:
        db.execute(text(SETUP))
        for statement, expected in CHANGES:
            before = versions(db)
            db.execute(text(statement))
            after = versions(db)
            assert {slug for slug in after if after[slug] > before[slug]} == expected, statement
            # A cascade is a statement of its own and may raise the version once more
            if once and not statement.startswith(CASCADES):
                assert all(after[slug] == before[slug] + 1 for slug in expected), statement
        db.rollback()


def test_a_waiting_change_still_raises_the_version(
    migration_database: tuple[Config, Engine],
) -> None:
    """Another transaction holds the group, as every change with a number does; none gets lost."""
    config, engine = migration_database
    command.upgrade(config, "0151")
    with engine.begin() as db:
        db.execute(text(SETUP))
    grant = text("INSERT INTO role_permissions VALUES (md5('oner')::uuid, 'a')")

    def change() -> None:
        """Grants a permission in a transaction of its own."""
        with engine.begin() as other:
            other.execute(grant)

    with ThreadPoolExecutor(1) as pool, engine.connect() as db:
        db.execute(text("UPDATE groups SET change_seq = change_seq + 1, rights_version = 5"))
        waiting = pool.submit(change)
        with pytest.raises(TimeoutError):
            waiting.result(timeout=0.5)
        db.commit()
        waiting.result(timeout=10)
        assert versions(db) == {"one": 6, "two": 5, "three": 5}


def test_every_change_of_rights_raises_the_version(
    migration_database: tuple[Config, Engine],
) -> None:
    """Also a statement over two groups and a cascade; the downgrade brings the old triggers."""
    config, engine = migration_database
    command.upgrade(config, "0151")
    check_changes(engine, once=True)
    engine.dispose()
    command.downgrade(config, "0150")
    check_changes(engine, once=False)
    engine.dispose()
    command.upgrade(config, "0151")
    check_changes(engine, once=True)
