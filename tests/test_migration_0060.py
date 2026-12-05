# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0060 (stocks go out in parts, quantity may reach 0, #483) on its own database.

The test database is migrated to 0059 only, then upgraded to 0060 and downgraded again, to check
that the new check constraint ``quantity >= 0`` allows an emptied stock and that the downgrade
raises such a quantity to 1. It needs its own database because the shared one always sits at
the newest revision.
"""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.conftest import REPOSITORY_ROOT, recreate_database
from tests.test_migration_0058 import insert_item, rows, run


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0060").render_as_string(hide_password=False)
    recreate_database(own)
    config = Config(REPOSITORY_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", own.replace("%", "%%"))
    engine = create_engine(own)
    yield config, engine
    engine.dispose()
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        name = make_url(own).database
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    maintenance.dispose()


def insert_group_with_item(engine: Engine) -> uuid.UUID:
    """Inserts one group and one item at revision 0059.

    :param engine: Engine of the test database.
    :return: Id of the item.
    """
    account, group = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as db:
        run(
            db,
            "INSERT INTO accounts (id, name, state, created_at) "
            "VALUES (:i, 'Test', 'active', now())",
            i=account,
        )
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) "
            "VALUES (:i, 'beispielstadt', "
            "'Beispielstadt', '#000000', '#111111', 'x', now(), :a, 1, 1)",
            i=group, a=account,
        )  # fmt: skip
        return insert_item(db, group, "1", "technology")


def test_upgrade_allows_quantity_zero_but_not_negative(
    migration_database: tuple[Config, Engine],
) -> None:
    """After 0060 an item may have quantity 0, a negative quantity is still refused."""
    config, engine = migration_database
    command.upgrade(config, "0059")
    item = insert_group_with_item(engine)

    command.upgrade(config, "0060")

    with engine.begin() as db:
        run(db, "UPDATE inventory_items SET quantity = 0 WHERE id = :i", i=item)
    with pytest.raises(IntegrityError), engine.begin() as db:
        run(db, "UPDATE inventory_items SET quantity = -1 WHERE id = :i", i=item)
    with engine.connect() as db:
        assert rows(db, "SELECT quantity FROM inventory_items")[0].quantity == 0


def test_downgrade_raises_an_emptied_stock_to_one(
    migration_database: tuple[Config, Engine],
) -> None:
    """Downgrading to 0059 turns quantity 0 into 1 and keeps the old ``quantity >= 1`` check."""
    config, engine = migration_database
    command.upgrade(config, "0059")
    item = insert_group_with_item(engine)
    command.upgrade(config, "0060")
    with engine.begin() as db:
        run(db, "UPDATE inventory_items SET quantity = 0 WHERE id = :i", i=item)

    command.downgrade(config, "0059")

    with engine.connect() as db:
        assert rows(db, "SELECT quantity FROM inventory_items")[0].quantity == 1
    with pytest.raises(IntegrityError), engine.begin() as db:
        run(db, "UPDATE inventory_items SET quantity = 0 WHERE id = :i", i=item)
