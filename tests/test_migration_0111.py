# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0111 (search indexes of the committee lead with the group, #793).

The database is migrated to 0110; the upgrade replaces the ten search indexes with composite
ones that start with ``group_id`` (``btree_gin``), the downgrade restores the plain ones, and the
rows stay. Needs its own database because the shared one always sits at the newest revision.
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
    own = url.set(database=f"{url.database}_m0111").render_as_string(hide_password=False)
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


def _search_index_definitions(engine: Engine) -> dict[str, str]:
    """Reads the definitions of the search indexes of the committee tables.

    :param engine: Engine of the migrated database.
    :return: Definition (``CREATE INDEX …``) by index name.
    """
    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE indexname LIKE 'ix_committee_%_search_%'"
            )
        )
        return {name: definition for name, definition in rows}


def test_the_indexes_lead_with_the_group_and_the_downgrade_restores_them(
    migration_database: tuple[Config, Engine],
) -> None:
    """Ten indexes before and after; upgrading puts ``group_id`` first, downgrading removes it."""
    config, engine = migration_database
    command.upgrade(config, "0110")
    before = _search_index_definitions(engine)
    assert len(before) == 10
    assert all("(group_id," not in definition for definition in before.values())

    command.upgrade(config, "0111")

    after = _search_index_definitions(engine)
    assert set(after) == set(before)
    assert all("USING gin (group_id, " in definition for definition in after.values())

    command.downgrade(config, "0110")

    assert _search_index_definitions(engine) == before
