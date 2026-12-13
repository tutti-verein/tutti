# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0099 (address of a committee document, so a link needs no file, #599).

The database is migrated to 0098 and filled with a document; the upgrade keeps it with an empty
address, the downgrade removes the links, which have no file. Needs its own database because the
shared one always sits at the newest revision.
"""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0099").render_as_string(hide_password=False)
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


INSERT = (
    "INSERT INTO committee_documents (id, group_id, meeting_id, kind, filename, stored_name, "
    "content_type, size_bytes, preview_size_bytes, sha256, created_at, updated_at{extra}) "
    "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'document', :name, :stored, "
    "'application/pdf', :size, 0, :sha, now(), now(){value})"
)


def test_documents_keep_their_files_and_links_go_on_downgrade(
    migration_database: tuple[Config, Engine],
) -> None:
    """Existing rows get no address; links vanish when the column is dropped."""
    config, engine = migration_database
    command.upgrade(config, "0098")
    # Only the document matters here: skip the foreign keys, also for the migration
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()
    with engine.begin() as db:
        db.execute(
            text(INSERT.format(extra="", value="")),
            {"name": "alt.pdf", "stored": "a.pdf", "sha": "0" * 64, "size": 10},
        )

    command.upgrade(config, "0099")

    with engine.begin() as db:
        assert db.execute(text("SELECT url FROM committee_documents")).scalars().all() == [None]
        db.execute(
            text(INSERT.format(extra=", url", value=", 'https://example.org/x'")),
            {"name": "x", "stored": "", "sha": "", "size": 0},
        )

    command.downgrade(config, "0098")

    with engine.connect() as db:
        names = db.execute(text("SELECT filename FROM committee_documents")).scalars().all()
    assert names == ["alt.pdf"]


def test_a_file_and_a_link_cannot_be_mixed(migration_database: tuple[Config, Engine]) -> None:
    """The CHECK refuses a link with a file or sizes and a file without a stored name."""
    config, engine = migration_database
    command.upgrade(config, "0099")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()
    link = ", 'https://example.org/x'"

    def insert(extra: str, value: str, stored: str, size: int) -> None:
        with engine.begin() as db:
            db.execute(
                text(INSERT.format(extra=extra, value=value)),
                {"name": "x", "stored": stored, "sha": "", "size": size},
            )

    insert("", "", "a.pdf", 10)
    insert(", url", link, "", 0)
    for extra, value, stored, size in (
        ("", "", "", 10),  # a file without a stored name
        (", url", link, "a.pdf", 0),  # a link with a file
        (", url", link, "", 5),  # a link with a size
    ):
        with pytest.raises(IntegrityError):
            insert(extra, value, stored, size)
