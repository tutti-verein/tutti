# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0165 (general meetings in existing calendar links, #1223) with four choices."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0164"
AFTER = "0165"

# The name of the user says what their link shows
CHOICES = {
    "tasks": ["organisation.tasks"],
    "several": ["organisation.events", "ausschuss.meetings"],
    "has it": ["ausschuss.assemblies", "ausschuss.tasks"],
    "nothing": [],
}


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0165").render_as_string(hide_password=False)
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


def choices(engine: Engine) -> dict[str, list[str]]:
    """Reads what every link shows.

    :param engine: Engine of the test database.
    :return: Kinds by the name of the user.
    """
    with engine.begin() as db:
        rows = db.execute(
            text(
                "SELECT u.display_name, f.kinds FROM calendar_feeds f "
                "JOIN users u ON u.id = f.user_id"
            )
        )
        return dict(rows.tuples().all())


def test_existing_links_get_the_general_meetings_but_an_empty_choice_stays_empty(
    migration_database: tuple[Config, Engine],
) -> None:
    """Only what is missing is added, once; the way back leaves the rest of the choice."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        for name, kinds in CHOICES.items():
            db.execute(
                text(
                    "WITH person AS (INSERT INTO users (id, oidc_subject, display_name, "
                    "is_admin, created_at, last_login_at) "
                    "VALUES (gen_random_uuid(), :name, :name, false, now(), now()) "
                    "RETURNING id) INSERT INTO calendar_feeds (id, user_id, token_hash, kinds, "
                    "created_at) SELECT gen_random_uuid(), id, :name, :kinds, now() FROM person"
                ),
                {"name": name, "kinds": kinds},
            )

    command.upgrade(config, AFTER)

    assert choices(engine) == {
        "tasks": ["organisation.tasks", "ausschuss.assemblies"],
        "several": ["organisation.events", "ausschuss.meetings", "ausschuss.assemblies"],
        "has it": ["ausschuss.assemblies", "ausschuss.tasks"],
        "nothing": [],
    }

    command.downgrade(config, BEFORE)

    assert choices(engine) == {**CHOICES, "has it": ["ausschuss.tasks"]}
