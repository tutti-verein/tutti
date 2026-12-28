# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0175 (layout of the start page "Für mich", #1365).

The database is migrated to 0174 and filled with memberships that hid tiles; the upgrade hides the
blocks that took the place of two of them and leaves the layout of the tiles alone. Needs its own
database because the shared one always sits at the newest revision.
"""

import json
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
    own = url.set(database=f"{url.database}_m0175").render_as_string(hide_password=False)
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


def test_hidden_tiles_stay_hidden_as_blocks(migration_database: tuple[Config, Engine]) -> None:
    """Folder and minutes to sign are carried over, other tiles are not, stored layouts stay."""
    config, engine = migration_database
    command.upgrade(config, "0174")
    # Only the layout columns matter here: skip the foreign keys to users and groups, also for the
    # connection of the migration (the database is dropped after the test)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()
    layouts = [
        {"tiles": {}, "hidden": ["ausschuss-sign", "folder", "scores"]},
        {"tiles": {"mine": ["folder"]}, "hidden": ["scores"]},
        None,
    ]
    insert = text(
        "INSERT INTO memberships (id, user_id, group_id, overview_prefs) VALUES "
        "(gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), CAST(:layout AS jsonb))"
    )
    with engine.begin() as db:
        for layout in layouts:
            db.execute(insert, {"layout": layout and json.dumps(layout)})

    command.upgrade(config, "0175")

    with engine.connect() as db:
        rows = db.execute(text("SELECT overview_prefs, home_prefs FROM memberships")).all()
    after = {json.dumps(tiles): blocks for tiles, blocks in rows}
    assert after == {
        json.dumps(layouts[0]): {"order": [], "hidden": ["folder", "signatures"]},
        json.dumps(layouts[1]): None,
        "null": None,
    }
