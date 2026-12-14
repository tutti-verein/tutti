# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0117 (setlist types per group instead of the fixed occasions, #853).

The database is migrated to 0116 and filled with groups and setlists of every old kind; the
upgrade gives each group its three types (English for the demo group ``exampleton``) and maps the
setlists, the downgrade maps them back by position. Needs its own database because the shared one
always sits at the newest revision.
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
    own = url.set(database=f"{url.database}_m0117").render_as_string(hide_password=False)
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


def test_setlists_get_their_type_and_go_back_by_position(
    migration_database: tuple[Config, Engine],
) -> None:
    """Old kinds map to the matching type; the downgrade maps the position back."""
    config, engine = migration_database
    command.upgrade(config, "0116")
    with engine.begin() as db:
        account = db.execute(
            text(
                "INSERT INTO accounts (id, name, state, created_at) "
                "VALUES (gen_random_uuid(), 'A', 'active', now()) RETURNING id"
            )
        ).scalar_one()
        for slug in ("musterhausen", "exampleton"):
            group_id = db.execute(
                text(
                    "INSERT INTO groups (id, slug, name, account_id, print_primary_color, "
                    "print_accent_color, print_font, created_at) VALUES (gen_random_uuid(), "
                    ":slug, :slug, :account, '#000000', '#000000', 'serif', now()) RETURNING id"
                ),
                {"slug": slug, "account": account},
            ).scalar_one()
            for kind in ("concert", "rehearsal", "parade", "repertoire"):
                db.execute(
                    text(
                        "INSERT INTO setlists (id, group_id, name, kind, status, created_at) "
                        "VALUES (gen_random_uuid(), :group, :name, :kind, 'planned', now())"
                    ),
                    {"group": group_id, "name": f"{slug}-{kind}", "kind": kind},
                )

    command.upgrade(config, "0117")

    with engine.connect() as db:
        types = db.execute(
            text(
                "SELECT g.slug, t.name, t.position FROM setlist_types t "
                "JOIN groups g ON g.id = t.group_id ORDER BY g.slug, t.position"
            )
        ).all()
        mapped = db.execute(
            text(
                "SELECT s.name, s.kind, t.name FROM setlists s "
                "LEFT JOIN setlist_types t ON t.id = s.type_id ORDER BY s.name"
            )
        ).all()
    assert [(slug, name) for slug, name, _ in types] == [
        ("exampleton", "Concert"),
        ("exampleton", "Rehearsal"),
        ("exampleton", "Parade"),
        ("musterhausen", "Konzert"),
        ("musterhausen", "Probe"),
        ("musterhausen", "Umzug"),
    ]
    assert [tuple(row) for row in mapped] == [
        ("exampleton-concert", "event", "Concert"),
        ("exampleton-parade", "event", "Parade"),
        ("exampleton-rehearsal", "event", "Rehearsal"),
        ("exampleton-repertoire", "repertoire", None),
        ("musterhausen-concert", "event", "Konzert"),
        ("musterhausen-parade", "event", "Umzug"),
        ("musterhausen-rehearsal", "event", "Probe"),
        ("musterhausen-repertoire", "repertoire", None),
    ]

    command.downgrade(config, "0116")

    with engine.connect() as db:
        kinds = dict(db.execute(text("SELECT name, kind FROM setlists")).all())
        tables = db.execute(text("SELECT to_regclass('setlist_types')")).scalar_one()
    assert kinds["musterhausen-rehearsal"] == "rehearsal"
    assert kinds["exampleton-parade"] == "parade"
    assert kinds["musterhausen-concert"] == "concert"
    assert kinds["musterhausen-repertoire"] == "repertoire"
    assert tables is None


def test_a_folder_has_no_type_and_an_event_has_one(
    migration_database: tuple[Config, Engine],
) -> None:
    """The CHECK refuses an event without a type and a folder with one."""
    config, engine = migration_database
    command.upgrade(config, "0117")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(
            text(f'ALTER DATABASE "{engine.url.database}" SET session_replication_role = replica')
        )
    engine.dispose()

    insert = text(
        "INSERT INTO setlists (id, group_id, name, kind, status, created_at, type_id) "
        "VALUES (gen_random_uuid(), gen_random_uuid(), 'x', :kind, 'planned', now(), "
        "CASE WHEN :typed THEN gen_random_uuid() END)"
    )
    for kind, typed in (("event", False), ("repertoire", True)):
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(insert, {"kind": kind, "typed": typed})
    with engine.begin() as db:
        db.execute(insert, {"kind": "repertoire", "typed": False})
