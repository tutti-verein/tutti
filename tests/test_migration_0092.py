# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0092 (overview layouts without area order, renamed tile keys, #735).

The database is migrated to 0091 and filled with memberships whose ``overview_prefs`` hold an
``areas`` list and the old tile keys; the upgrade drops ``areas`` and renames the keys in ``tiles``
and ``hidden``. Needs its own database because the shared one always sits at the newest revision.
"""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0092").render_as_string(hide_password=False)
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


def test_layouts_lose_areas_and_old_tile_keys(migration_database: tuple[Config, Engine]) -> None:
    """``areas`` goes, the two old tile keys are renamed, other layouts stay as they are."""
    config, engine = migration_database
    command.upgrade(config, "0091")
    # Only the layout column matters here: skip the foreign keys to users and groups, also for the
    # connection of the migration (the database is dropped after the test)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()
    layouts = {
        "old": '{"areas": ["b", "a"], "tiles": {"mine": ["my-tasks", "folder"]}, '
        '"hidden": ["my-equipment"]}',
        "plain": '{"tiles": {"music": ["setlists"]}, "hidden": ["folder"]}',
    }
    with engine.begin() as db:
        for layout in layouts.values():
            db.execute(
                text(
                    "INSERT INTO memberships (id, user_id, group_id, overview_prefs) "
                    "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
                    "CAST(:layout AS jsonb))"
                ).bindparams(layout=layout)
            )
        db.execute(
            text(
                "INSERT INTO memberships (id, user_id, group_id) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid())"
            )
        )

    command.upgrade(config, "0092")

    with engine.connect() as db:
        stored = [
            row[0]
            for row in db.execute(
                text("SELECT overview_prefs FROM memberships ORDER BY overview_prefs::text")
            )
        ]
    assert {
        "tiles": {"mine": ["organisation-mine", "folder"]},
        "hidden": ["inventory-mine"],
    } in stored
    assert {"tiles": {"music": ["setlists"]}, "hidden": ["folder"]} in stored
    assert stored.count(None) == 1
    assert len(stored) == 3
