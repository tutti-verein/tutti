# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0065 (lists of makers, models, locations and shops, #490) against a database of its own.

The test database is migrated to 0064 only, filled with items, counts and score sets that carry
the values, then upgraded to 0065. It checks ``_learn_values``: makers per area, models per area
and maker, locations (also those of counts) and shops (of items and score sets) become lists,
each value once whatever the case, and a downgrade drops the table again. It needs its own
database because the shared one always sits at the newest revision.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0065").render_as_string(hide_password=False)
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


def run(db: Connection, sql: str, **params: Any) -> None:
    """Executes one statement.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    """
    db.execute(text(sql), params)


def insert_group(db: Connection, account: uuid.UUID, slug: str) -> uuid.UUID:
    """Inserts a group.

    :param db: Connection to the database at revision 0064.
    :param account: Owning account.
    :param slug: Slug and name.
    :return: Id of the group.
    """
    group = uuid.uuid4()
    run(
        db,
        "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
        "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, :s, :s, "
        "'#000000', '#111111', 'x', now(), :a, 1, 1)",
        i=group, s=slug, a=account,
    )  # fmt: skip
    return group


def insert_item(
    db: Connection,
    group: uuid.UUID,
    number: str,
    area: str,
    manufacturer: str | None = None,
    model: str | None = None,
    location: str | None = None,
    shop: str | None = None,
) -> None:
    """Inserts an inventory item with the values the lists learn from.

    :param db: Connection to the database at revision 0064.
    :param group: Owning group.
    :param number: Inventory number.
    :param area: Area key.
    :param manufacturer: Maker.
    :param model: Model.
    :param location: Location.
    :param shop: Shop of the purchase.
    """
    run(
        db,
        "INSERT INTO inventory_items (id, group_id, area, number, name, manufacturer, model, location, "
        "purchase_shop, details, created_at, updated_at, change_seq) VALUES (:i, :g, :a, :n, :n, :m, :mo, :l, :s, "
        "'{}', now(), now(), 1)",
        i=uuid.uuid4(), g=group, a=area, n=number, m=manufacturer, mo=model, l=location, s=shop,
    )  # fmt: skip


def lists_of(engine: Engine) -> dict[tuple[str, str, str], list[str]]:
    """Reads every stored list.

    :param engine: Engine of the migrated database.
    :return: Values by group slug, kind and scope.
    """
    with engine.connect() as db:
        result = db.execute(
            text(
                "SELECT g.slug, v.kind, v.scope, v.values FROM value_lists v "
                "JOIN groups g ON g.id = v.group_id"
            )
        ).all()
    return {(row.slug, row.kind, row.scope): row.values for row in result}


def fill_0064(engine: Engine) -> None:
    """Inserts two groups with items, counts and score sets at revision 0064.

    :param engine: Engine of the database at revision 0064.
    """
    with engine.begin() as db:
        account = uuid.uuid4()
        run(
            db,
            "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
            i=account,
        )
        g1 = insert_group(db, account, "beispielstadt")
        g2 = insert_group(db, account, "musterhausen")
        insert_item(
            db,
            g1,
            "IN-1",
            "instrument",
            "Blechwerk Beispiel",
            "TH-300",
            "Probenraum",
            "Musikhaus Muster",
        )
        insert_item(
            db, g1, "IN-2", "instrument", "blechwerk  beispiel", "th-300", "probenraum", None
        )
        insert_item(db, g1, "IN-3", "instrument", "Blechwerk Beispiel", "TH-400", "Lager", None)
        insert_item(db, g1, "IN-4", "instrument", "Holzklang Muster", None, None, None)
        insert_item(db, g1, "U-1", "clothing", "Blechwerk Beispiel", "Festjacke", None, "  ")
        insert_item(db, g1, "IN-5", "instrument", None, "Ohne Hersteller", None, None)
        insert_item(db, g1, "IN-6", "instrument", None, None, None, "z" * 300)
        insert_item(
            db,
            g2,
            "IN-1",
            "instrument",
            "Tonwerk Muster",
            None,
            "Technikraum",
            "Notenversand Muster",
        )
        run(
            db,
            "INSERT INTO inventory_counts (id, group_id, location, started_at, updated_at) "
            "VALUES (:i, :g, 'Dachboden', now(), now())",
            i=uuid.uuid4(), g=g1,
        )  # fmt: skip
        piece = uuid.uuid4()
        run(
            db,
            "INSERT INTO pieces (id, account_id, title, tags) VALUES (:i, :a, 'Marsch', '{}')",
            i=piece,
            a=account,
        )
        run(
            db,
            "INSERT INTO score_sets (id, group_id, piece_id, status, purchase_shop, created_at, change_seq) "
            "VALUES (:i, :g, :p, 'complete', 'Notenversand Muster', now(), 1)",
            i=uuid.uuid4(), g=g1, p=piece,
        )  # fmt: skip


def test_upgrade_fills_the_lists_from_the_values_in_use(
    migration_database: tuple[Config, Engine],
) -> None:
    """Makers, models, locations and shops are listed once whatever the case, per group and scope."""
    config, engine = migration_database
    command.upgrade(config, "0064")
    fill_0064(engine)

    command.upgrade(config, "0065")

    stored = lists_of(engine)
    # The commonest spelling stays, sorted alphabetically; a shop over 200 characters is left out
    assert stored[("beispielstadt", "manufacturer", "instrument")] == [
        "Blechwerk Beispiel",
        "Holzklang Muster",
    ]
    assert stored[("beispielstadt", "manufacturer", "clothing")] == ["Blechwerk Beispiel"]
    assert stored[("beispielstadt", "model", "instrument/blechwerk beispiel")] == [
        "TH-300",
        "TH-400",
    ]
    assert stored[("beispielstadt", "model", "clothing/blechwerk beispiel")] == ["Festjacke"]
    # A model without a maker has no list
    assert not any("Ohne Hersteller" in values for values in stored.values())
    assert stored[("beispielstadt", "location", "")] == [
        "Dachboden",
        "Lager",
        "Probenraum",
    ]
    assert stored[("beispielstadt", "shop", "")] == ["Musikhaus Muster", "Notenversand Muster"]
    assert stored[("musterhausen", "manufacturer", "instrument")] == ["Tonwerk Muster"]
    assert stored[("musterhausen", "location", "")] == ["Technikraum"]
    assert stored[("musterhausen", "shop", "")] == ["Notenversand Muster"]
    assert ("musterhausen", "model", "instrument/tonwerk muster") not in stored


def test_upgrade_keeps_at_most_200_values_and_the_most_used(
    migration_database: tuple[Config, Engine],
) -> None:
    """A list is capped at 200 values; the most used ones stay."""
    config, engine = migration_database
    command.upgrade(config, "0064")
    with engine.begin() as db:
        account = uuid.uuid4()
        run(
            db,
            "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
            i=account,
        )
        group = insert_group(db, account, "beispielstadt")
        for number in range(205):
            insert_item(db, group, f"IN-{number}", "instrument", None, None, f"Raum {number:03d}")
        for number in range(3):
            insert_item(db, group, f"IN-X{number}", "instrument", None, None, "Der Häufige")

    command.upgrade(config, "0065")

    places = lists_of(engine)[("beispielstadt", "location", "")]
    assert len(places) == 200
    assert "Der Häufige" in places


def test_downgrade_drops_the_table(migration_database: tuple[Config, Engine]) -> None:
    """Going back removes ``value_lists``; the items keep their values."""
    config, engine = migration_database
    command.upgrade(config, "0065")

    command.downgrade(config, "0064")

    with engine.connect() as db:
        assert db.execute(text("SELECT to_regclass('value_lists')")).scalar() is None
