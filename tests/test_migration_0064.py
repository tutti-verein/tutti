# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0064 (inventory area "uniform" becomes "clothing", #494) against a database of its own.

The test database is migrated to 0063 only, filled with items of the former area and the rows
that carry the area key (categories, counts, loan terms, usage figures), then upgraded to 0064
and downgraded again. It needs its own database because the shared one always sits at the
newest revision.
"""

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

JACKET_DETAILS = {"size": "52", "colour": "Dunkelblau", "cut": "Herren"}


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0064").render_as_string(hide_password=False)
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


def rows(db: Connection, sql: str, **params: Any) -> list[Any]:
    """Runs a query.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    :return: All rows.
    """
    return list(db.execute(text(sql), params).all())


def insert_item(
    db: Connection, group: uuid.UUID, number: str, area: str, details: str = "{}"
) -> uuid.UUID:
    """Inserts an inventory item with only the mandatory columns.

    :param db: Connection to the database at revision 0063.
    :param group: Owning group.
    :param number: Inventory number.
    :param area: Area key.
    :param details: JSON text of the extra fields.
    :return: Id of the item.
    """
    item = uuid.uuid4()
    run(
        db,
        "INSERT INTO inventory_items (id, group_id, area, number, name, details, "
        "created_at, updated_at, change_seq) VALUES (:i, :g, :a, :n, :n, "
        "CAST(:d AS jsonb), now(), now(), 1)",
        i=item, g=group, a=area, n=number, d=details,
    )  # fmt: skip
    return item


def fill_0063(db: Connection) -> dict[str, Any]:
    """Inserts two groups with items, categories, counts, terms, usage and sync entries.

    :param db: Connection to the database at revision 0063.
    :return: Ids the assertions need.
    """
    ids: dict[str, Any] = {key: uuid.uuid4() for key in ("account", "g1", "g2")}
    run(
        db,
        "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
        i=ids["account"],
    )
    for key, slug, seq in (("g1", "beispielstadt", 5), ("g2", "musterhausen", 7)):
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, :s, :s, "
            "'#000000', '#111111', 'x', now(), :a, :seq, 2)",
            i=ids[key], s=slug, a=ids["account"], seq=seq,
        )  # fmt: skip

    g1 = ids["g1"]
    ids["jacket"] = insert_item(
        db, g1, "U-1", "uniform", '{"size": "52", "colour": "Dunkelblau", "cut": "Herren"}'
    )
    ids["other_area"] = insert_item(db, g1, "IN-1", "instrument", '{"tuning": "B"}')

    run(
        db,
        "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, created_at, value_options) "
        "VALUES (:i, :g, 'uniform', 'Uniform', 'U', 0, now(), CAST(:o AS jsonb))",
        i=uuid.uuid4(), g=g1, o='{"cut": ["Herren", "Damen"]}',
    )  # fmt: skip
    run(
        db,
        "INSERT INTO inventory_counts (id, group_id, area, started_at, updated_at) "
        "VALUES (:i, :g, 'uniform', now(), now())",
        i=uuid.uuid4(), g=g1,
    )  # fmt: skip
    for scope in ("inventar.uniform", "inventar.instrument"):
        run(
            db,
            "INSERT INTO loan_terms (id, group_id, scope, text, updated_at) VALUES (:i, :g, :s, 'Text', now())",
            i=uuid.uuid4(), g=g1, s=scope,
        )  # fmt: skip
    for metric in ("inventar.items_uniform", "inventar.value_uniform", "inventar.sizes_free"):
        run(
            db,
            "INSERT INTO usage_daily (account_id, group_id, day, metric, value) VALUES (:a, :g, :d, :m, 3)",
            a=ids["account"], g=g1, d=date(2026, 12, 1), m=metric,
        )  # fmt: skip

    # Only group 1 has synced inventory objects
    run(
        db,
        "INSERT INTO inventory_sync_entries (id, group_id, kind, object_id, change_seq, deleted, changed_at) "
        "VALUES (:i, :g, 'item', :o, 1, false, now())",
        i=uuid.uuid4(), g=g1, o=ids["jacket"],
    )  # fmt: skip
    return ids


def migrate_filled(config: Config, engine: Engine) -> dict[str, Any]:
    """Migrates to 0063, fills the database and upgrades to 0064.

    :param config: Alembic config of the test database.
    :param engine: Engine of the test database.
    :return: Ids from ``fill_0063``.
    """
    command.upgrade(config, "0063")
    with engine.begin() as db:
        ids = fill_0063(db)
    command.upgrade(config, "0064")
    return ids


def test_upgrade_moves_items_to_clothing_and_keeps_their_fields(
    migration_database: tuple[Config, Engine],
) -> None:
    """0064 sets the area of uniform items to clothing, details and other areas stay."""
    config, engine = migration_database
    ids = migrate_filled(config, engine)

    with engine.connect() as db:
        items = {row.id: row for row in rows(db, "SELECT id, area, details FROM inventory_items")}

    assert (items[ids["jacket"]].area, items[ids["jacket"]].details) == (
        "clothing",
        JACKET_DETAILS,
    )
    assert (items[ids["other_area"]].area, items[ids["other_area"]].details) == (
        "instrument",
        {"tuning": "B"},
    )


def test_upgrade_renames_area_in_categories_counts_terms_and_usage(
    migration_database: tuple[Config, Engine],
) -> None:
    """0064 moves categories (name and lists stay), counts, loan terms and usage metrics."""
    config, engine = migration_database
    migrate_filled(config, engine)

    with engine.connect() as db:
        categories = rows(db, "SELECT area, name, value_options FROM inventory_categories")
        assert [(c.area, c.name, c.value_options) for c in categories] == [
            ("clothing", "Uniform", {"cut": ["Herren", "Damen"]})
        ]
        assert [r.area for r in rows(db, "SELECT area FROM inventory_counts")] == ["clothing"]
        scopes = {r.scope for r in rows(db, "SELECT scope FROM loan_terms")}
        assert scopes == {"inventar.clothing", "inventar.instrument"}
        metrics = {r.metric for r in rows(db, "SELECT metric FROM usage_daily")}
        assert metrics == {
            "inventar.items_clothing",
            "inventar.value_clothing",
            "inventar.sizes_free",
        }


def test_upgrade_raises_sync_floor_only_for_groups_with_synced_objects(
    migration_database: tuple[Config, Engine],
) -> None:
    """Groups with inventory sync entries get change_seq + 1 as both number and floor, others stay."""
    config, engine = migration_database
    migrate_filled(config, engine)

    with engine.connect() as db:
        groups = {
            r.slug: (r.change_seq, r.change_floor)
            for r in rows(db, "SELECT slug, change_seq, change_floor FROM groups")
        }
    assert groups == {"beispielstadt": (6, 6), "musterhausen": (7, 2)}


def test_downgrade_restores_area_and_keys(
    migration_database: tuple[Config, Engine],
) -> None:
    """Downgrading to 0063 brings area and keys back to uniform and raises the floor again."""
    config, engine = migration_database
    ids = migrate_filled(config, engine)

    command.downgrade(config, "0063")

    with engine.connect() as db:
        areas = {r.id: r.area for r in rows(db, "SELECT id, area FROM inventory_items")}
        assert areas == {ids["jacket"]: "uniform", ids["other_area"]: "instrument"}
        assert [r.area for r in rows(db, "SELECT area FROM inventory_categories")] == ["uniform"]
        assert [r.area for r in rows(db, "SELECT area FROM inventory_counts")] == ["uniform"]
        scopes = {r.scope for r in rows(db, "SELECT scope FROM loan_terms")}
        assert scopes == {"inventar.uniform", "inventar.instrument"}
        metrics = {r.metric for r in rows(db, "SELECT metric FROM usage_daily")}
        assert metrics == {
            "inventar.items_uniform",
            "inventar.value_uniform",
            "inventar.sizes_free",
        }
        seqs = {
            r.slug: (r.change_seq, r.change_floor)
            for r in rows(db, "SELECT slug, change_seq, change_floor FROM groups")
        }
        assert seqs["beispielstadt"] == (7, 7)
        assert seqs["musterhausen"] == (7, 2)
