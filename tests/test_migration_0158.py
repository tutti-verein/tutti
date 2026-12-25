# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0158 (what a status means, #1066) with the default names and one the club chose."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0157"
AFTER = "0158"

SETUP = """
INSERT INTO accounts (id, name, state, created_at)
VALUES ('00000000-0000-0000-0000-0000000000aa', 'A', 'active', now());
INSERT INTO register_values (id, account_id, kind, name, position)
SELECT gen_random_uuid(), '00000000-0000-0000-0000-0000000000aa', kind, name, 0
FROM (VALUES ('status', 'AKTIV'), ('status', 'Passiv/Fördernd'), ('status', 'Austritt'),
             ('status', 'Verstorben'), ('function', 'Gast')) AS v (kind, name);
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0158").render_as_string(hide_password=False)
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


def test_the_names_give_the_meaning(migration_database: tuple[Config, Engine]) -> None:
    """Known names of a status get their meaning, a chosen one and other lists stay without."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.execute(text(SETUP))

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        found = dict(db.execute(text("SELECT name, meaning FROM register_values")).tuples().all())
    assert found == {
        "AKTIV": "active",
        "Passiv/Fördernd": "supporting",
        "Austritt": None,
        "Verstorben": "deceased",
        "Gast": None,
    }
    for wrong in ("meaning = 'nonsense'", "meaning = 'guest', kind = 'area'"):
        with pytest.raises(IntegrityError, match="ck_register_values"), engine.begin() as db:
            db.execute(text(f"UPDATE register_values SET {wrong}"))

    command.downgrade(config, BEFORE)
