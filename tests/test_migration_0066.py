# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0066 (``folder_exports.since`` in its own revision, #508) on a database of its own.

Covers both kinds of databases: one that ran 0053 before #414 (no column, the case of the test
stack) and one that ran the edited 0053 with the column. Both end up with the column, and the
downgrade removes it again.
"""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0066").render_as_string(hide_password=False)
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


def has_since(engine: Engine) -> bool:
    """Tells whether ``folder_exports`` has the column ``since``.

    :param engine: Engine of the migration database.
    :return: True when the column exists.
    """
    with engine.connect() as connection:
        return "since" in {c["name"] for c in inspect(connection).get_columns("folder_exports")}


def test_upgrade_adds_since_to_a_database_without_it(
    migration_database: tuple[Config, Engine],
) -> None:
    """A database that ran 0053 before #414 gets the column, the downgrade drops it."""
    config, engine = migration_database
    command.upgrade(config, "0065")
    assert not has_since(engine)

    command.upgrade(config, "0066")
    assert has_since(engine)

    command.downgrade(config, "0065")
    assert not has_since(engine)


def test_upgrade_keeps_a_database_that_already_has_since(
    migration_database: tuple[Config, Engine],
) -> None:
    """A database that ran the edited 0053 (column already there) upgrades without an error."""
    config, engine = migration_database
    command.upgrade(config, "0065")
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE folder_exports ADD COLUMN since DATE"))

    command.upgrade(config, "0066")
    assert has_since(engine)
