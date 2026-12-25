# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0162 (periods and qualifications without a known day, #722)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0161"
AFTER = "0162"

A = "00000000-0000-0000-0000-0000000000aa"
SETUP = f"""
INSERT INTO accounts (id, name, state, created_at) VALUES ('{A}', 'A', 'active', now());
INSERT INTO register_values (id, account_id, kind, name, position)
VALUES ('{A}', '{A}', 'area', 'Verein', 0);
INSERT INTO register_people (id, account_id, member_number, created_at, updated_at)
VALUES ('{A}', '{A}', '1', now(), now());
INSERT INTO register_area_periods (id, person_id, value_id, valid_from, valid_to)
VALUES (gen_random_uuid(), '{A}', '{A}', NULL, '1890-05-01'),
    (gen_random_uuid(), '{A}', '{A}', NULL, NULL),
    (gen_random_uuid(), '{A}', '{A}', '2001-02-03', NULL);
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0162").render_as_string(hide_password=False)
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


def test_the_way_back_gives_every_period_a_day(migration_database: tuple[Config, Engine]) -> None:
    """An unknown start becomes 1 January 1900, or the end when that is earlier."""
    config, engine = migration_database
    command.upgrade(config, AFTER)
    with engine.begin() as db:
        db.exec_driver_sql(SETUP)

    command.downgrade(config, BEFORE)

    with engine.begin() as db:
        days = db.execute(
            text("SELECT valid_from FROM register_area_periods ORDER BY valid_from")
        ).scalars()
        assert [str(day) for day in days] == ["1890-05-01", "1900-01-01", "2001-02-03"]
