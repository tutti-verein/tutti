# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0061 (conditions of loans only from the fixed list, #492) against its own database.

The test database is migrated to 0060 only, filled with loans whose conditions are free text,
then upgraded to 0061 and downgraded again. It needs its own database because the shared one
always sits at the newest revision.
"""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from tests.conftest import REPOSITORY_ROOT, recreate_database

# Stored text at issue and at return, and the key each must become (None: cleared)
CASES = {
    "key": ("good", "good", "needs_repair", "needs_repair"),
    "label": ("Gut", "good", "Reparaturbedürftig", "needs_repair"),
    "case_and_spaces": ("  sehr GUT ", "very_good", "defekt", "defective"),
    "spelling": ("reparatur-beduerftig", "needs_repair", "Very good", "very_good"),
    "free_text": ("gut, mit Koffer", None, "Ventil klemmt", None),
    "empty": (None, None, "", None),
}


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0061").render_as_string(hide_password=False)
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


def fill_0060(db: Connection) -> dict[str, uuid.UUID]:
    """Inserts a group with one loan per case of ``CASES``.

    :param db: Connection to the database at revision 0060.
    :return: Loan id per case.
    """
    account, group = uuid.uuid4(), uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'T', 'active', now())"
        ),
        {"i": account},
    )
    db.execute(
        text(
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, "
            "'beispielstadt', 'Beispielstadt', '#000000', '#111111', 'x', now(), :a, 1, 1)"
        ),
        {"i": group, "a": account},
    )
    loans = {}
    for case, (out, _out_key, back, _in_key) in CASES.items():
        loans[case] = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO loans (id, group_id, kind, object_id, recipient_kind, recipient_name, "
                "issued_on, returned_on, condition_out, condition_in, created_at) VALUES (:i, :g, "
                "'inventar.item', :o, 'text', 'Frieda Muster', '2026-01-01', '2026-02-01', "
                ":out, :back, now())"
            ),
            {"i": loans[case], "g": group, "o": uuid.uuid4(), "out": out, "back": back},
        )
    return loans


def conditions(engine: Engine) -> dict[uuid.UUID, tuple[str | None, str | None]]:
    """Reads the conditions of all loans.

    :param engine: Engine of the test database.
    :return: Condition at issue and at return per loan id.
    """
    with engine.connect() as db:
        rows = db.execute(text("SELECT id, condition_out, condition_in FROM loans")).all()
    return {row.id: (row.condition_out, row.condition_in) for row in rows}


def test_upgrade_maps_keys_labels_and_spellings_and_clears_free_text(
    migration_database: tuple[Config, Engine],
) -> None:
    """Keys and labels (case, spaces, hyphens, umlauts written out) become keys, the rest NULL."""
    config, engine = migration_database
    command.upgrade(config, "0060")
    with engine.begin() as db:
        loans = fill_0060(db)
    command.upgrade(config, "0061")

    stored = conditions(engine)
    for case, (_out, out_key, _back, in_key) in CASES.items():
        assert stored[loans[case]] == (out_key, in_key), case


def test_upgrade_adds_checks_that_refuse_other_values(
    migration_database: tuple[Config, Engine],
) -> None:
    """After 0061 the columns only take the keys of the list."""
    config, engine = migration_database
    command.upgrade(config, "0060")
    with engine.begin() as db:
        loans = fill_0060(db)
    command.upgrade(config, "0061")

    for column in ("condition_out", "condition_in"):
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(
                text(f"UPDATE loans SET {column} = 'Gut' WHERE id = :i"), {"i": loans["key"]}
            )
    with engine.begin() as db:
        db.execute(
            text("UPDATE loans SET condition_out = 'defective' WHERE id = :i"), {"i": loans["key"]}
        )


def test_downgrade_writes_the_german_labels_back(
    migration_database: tuple[Config, Engine],
) -> None:
    """0060 again: keys become German labels, cleared text stays empty, free text is allowed."""
    config, engine = migration_database
    command.upgrade(config, "0060")
    with engine.begin() as db:
        loans = fill_0060(db)
    command.upgrade(config, "0061")
    command.downgrade(config, "0060")

    stored = conditions(engine)
    assert stored[loans["label"]] == ("Gut", "Reparaturbedürftig")
    assert stored[loans["case_and_spaces"]] == ("Sehr gut", "Defekt")
    assert stored[loans["free_text"]] == (None, None)
    with engine.begin() as db:
        db.execute(
            text("UPDATE loans SET condition_in = :t WHERE id = :i"),
            {"t": "x" * 200, "i": loans["key"]},
        )
