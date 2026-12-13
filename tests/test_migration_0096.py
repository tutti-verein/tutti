# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0096 (free text of ``member_kind`` onto the three keys, #596).

The database is migrated to 0095 and filled with birthdays whose ``member_kind`` is old free text;
the upgrade maps the known words onto ``active``, ``supporting`` and ``honorary`` and empties
everything else. Needs its own database because the shared one always sits at the newest revision.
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
    own = url.set(database=f"{url.database}_m0096").render_as_string(hide_password=False)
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


def test_member_kind_free_text_is_mapped(migration_database: tuple[Config, Engine]) -> None:
    """Known words (any case) become a key, unknown text and empty values become ``NULL``."""
    config, engine = migration_database
    command.upgrade(config, "0095")
    # Only the kind matters here: skip the foreign key to groups, also for the migration
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()
    words = ["passiv", "Ehrenmitglied", "aktiv", "honorary member", " Active ", "Gönner", None]
    with engine.begin() as db:
        for number, word in enumerate(words):
            db.execute(
                text(
                    "INSERT INTO committee_birthdays "
                    "(id, group_id, name, day, member_kind, created_at, updated_at) "
                    "VALUES (gen_random_uuid(), gen_random_uuid(), :name, DATE '2000-01-01', "
                    ":kind, now(), now())"
                ).bindparams(name=f"n{number}", kind=word)
            )

    command.upgrade(config, "0096")

    with engine.connect() as db:
        stored = [
            row[0]
            for row in db.execute(text("SELECT member_kind FROM committee_birthdays ORDER BY name"))
        ]
    assert stored == ["supporting", "honorary", "active", "honorary", "active", None, None]
