# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0100 (indexes for the search of the committee, #600).

The database is migrated to 0099 and filled with a topic; the upgrade adds the two GIN indexes of
every searched table and keeps the row, the downgrade drops them. Needs its own database because
the shared one always sits at the newest revision.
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
    own = url.set(database=f"{url.database}_m0100").render_as_string(hide_password=False)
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


INDEXES = {
    f"ix_{table}_search_{kind}"
    for table in ("committee_items", "committee_decisions", "committee_tasks", "committee_topics")
    for kind in ("vector", "trigrams")
}


def _search_indexes(engine: Engine) -> set[str]:
    """Lists the search indexes of the committee tables that exist.

    :param engine: Engine of the migrated database.
    :return: Names of the indexes.
    """
    with engine.connect() as db:
        names = db.execute(
            text("SELECT indexname FROM pg_indexes WHERE indexname LIKE 'ix_committee_%_search_%'")
        )
        return set(names.scalars())


def test_the_indexes_come_and_go_and_keep_the_rows(
    migration_database: tuple[Config, Engine],
) -> None:
    """Upgrading adds the eight indexes, downgrading drops them; a topic stays."""
    config, engine = migration_database
    command.upgrade(config, "0099")
    with engine.begin() as db:
        db.execute(text("ALTER TABLE committee_topics DISABLE TRIGGER ALL"))
        db.execute(
            text(
                "INSERT INTO committee_topics (id, group_id, title, status, confidential, "
                "created_at, updated_at, change_seq) VALUES (gen_random_uuid(), "
                "gen_random_uuid(), 'Dachsanierung', 'requested', false, now(), now(), 0)"
            )
        )
    assert _search_indexes(engine) == set()

    command.upgrade(config, "0100")

    assert _search_indexes(engine) == INDEXES
    with engine.connect() as db:
        hits = db.execute(
            text(
                "SELECT count(*) FROM committee_topics WHERE to_tsvector('german'::regconfig, "
                "COALESCE(title, '') || ' ' || COALESCE(description, '')) @@ "
                "websearch_to_tsquery('german'::regconfig, 'Dachsanierungen')"
            )
        ).scalar_one()
    assert hits == 1

    command.downgrade(config, "0099")

    assert _search_indexes(engine) == set()
    with engine.connect() as db:
        assert db.execute(text("SELECT count(*) FROM committee_topics")).scalar_one() == 1
