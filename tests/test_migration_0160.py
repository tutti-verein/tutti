# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0160 (anonymised loans of retired items, #1077)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0159"
AFTER = "0160"

A = "00000000-0000-0000-0000-0000000000aa"
SETUP = f"""
INSERT INTO accounts (id, name, state, created_at) VALUES ('{A}', 'A', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{A}', '{A}', 'a', 'A', '#000000', '#000000', 'serif', now());
INSERT INTO register_people (id, account_id, member_number, created_at, updated_at)
VALUES ('{A}', '{A}', '1', now(), now());
INSERT INTO loans (id, group_id, kind, object_id, recipient_kind, recipient_register_person_id,
    recipient_name, issued_on, quantity, created_at)
SELECT gen_random_uuid(), '{A}', 'inventar.item', gen_random_uuid(), 'register', '{A}', name,
    '2026-01-01', 1, now()
FROM (VALUES ('anonymised'), ('Anonymisiert'), ('Max Muster')) AS v (name);
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0160").render_as_string(hide_password=False)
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


def test_anonymised_loans_lose_the_person(migration_database: tuple[Config, Engine]) -> None:
    """Both spellings are unlinked, a loan with a name keeps its person."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(SETUP)

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        linked = db.execute(
            text("SELECT recipient_name FROM loans WHERE recipient_register_person_id IS NOT NULL")
        ).scalars()
        assert list(linked) == ["Max Muster"]
