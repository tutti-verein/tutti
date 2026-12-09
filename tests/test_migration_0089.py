# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0089 (source of the profile picture, #611) against a database of its own.

The database is migrated to 0088 and filled with a user who has a picture; the upgrade adds
``users.picture_source`` and leaves the existing picture without a source (the data cannot tell
whether the identity provider or Gravatar delivered it). The downgrade drops the column and keeps
the picture. Also checks the upgrade of an empty database and that models and migrations agree on
the column. It needs its own database because the shared one always sits at the newest revision.
"""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database
from tutti.models import User


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0089").render_as_string(hide_password=False)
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


def columns(engine: Engine) -> set[str]:
    """Lists the columns of ``users``.

    :param engine: Engine of the test database.
    :return: Column names.
    """
    return {column["name"] for column in inspect(engine).get_columns("users")}


def test_upgrade_on_an_empty_database_and_back(migration_database: tuple[Config, Engine]) -> None:
    """The column appears with the upgrade and goes with the downgrade."""
    config, engine = migration_database
    command.upgrade(config, "0088")
    assert "picture_source" not in columns(engine)

    command.upgrade(config, "0089")
    assert "picture_source" in columns(engine)

    command.downgrade(config, "0088")
    assert "picture_source" not in columns(engine)


def test_existing_pictures_stay_without_a_source(
    migration_database: tuple[Config, Engine],
) -> None:
    """A picture from before is kept, its source stays empty; the downgrade keeps the picture."""
    config, engine = migration_database
    command.upgrade(config, "0088")
    with engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO users (id, oidc_subject, display_name, is_admin, created_at, "
                "last_login_at, picture_sha256, picture_type, onboarding) VALUES "
                "(gen_random_uuid(), 'abc', 'Ada', false, now(), now(), 'abc123', 'png', 'done')"
            )
        )

    command.upgrade(config, "0089")
    with engine.connect() as db:
        row = db.execute(text("SELECT picture_sha256, picture_source FROM users")).one()
    assert (row.picture_sha256, row.picture_source) == ("abc123", None)

    command.downgrade(config, "0088")
    with engine.connect() as db:
        assert db.execute(text("SELECT picture_sha256 FROM users")).scalar_one() == "abc123"


def test_model_and_migration_agree_on_the_column(
    migration_database: tuple[Config, Engine],
) -> None:
    """Same type and length in the model and in the migrated database."""
    config, engine = migration_database
    command.upgrade(config, "head")
    migrated = next(
        column
        for column in inspect(engine).get_columns("users")
        if column["name"] == "picture_source"
    )
    model = User.__table__.c.picture_source

    assert migrated["nullable"] is model.nullable is True
    assert migrated["type"].length == model.type.length == 16
