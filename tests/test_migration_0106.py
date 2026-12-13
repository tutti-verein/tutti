# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0106 (offices of the committee, #753): seat functions become offices.

The database is migrated to 0105 and filled with seats; the upgrade groups the functions per
group and links the seats, the downgrade drops the tables and keeps the function texts. Needs its
own database because the shared one always sits at the newest revision.
"""

import uuid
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
    own = url.set(database=f"{url.database}_m0106").render_as_string(hide_password=False)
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


def _seat(
    db,
    group: uuid.UUID,
    function: str | None,
    position: int = 0,
    active_to: str | None = None,
) -> uuid.UUID:
    """Inserts a seat of a group with a function and optional last day.

    :param db: Connection of the migrated database.
    :param group: Group id.
    :param function: Free-text function, may be ``None`` or blank.
    :param position: Position in the line-up.
    :param active_to: Last day as ISO text, ``None`` for a running seat.
    :return: Id of the seat.
    """
    seat_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO committee_seats (id, group_id, name, function, position, active_to, "
            "created_at, updated_at) VALUES (:id, :group, 'Person', :function, :position, "
            "CAST(:active_to AS date), now(), now())"
        ),
        {
            "id": seat_id,
            "group": group,
            "function": function,
            "position": position,
            "active_to": active_to,
        },
    )
    return seat_id


def _group(db) -> uuid.UUID:
    """Inserts an account with one group, so the foreign keys of the new tables hold.

    :param db: Connection of the migrated database.
    :return: Id of the group.
    """
    account, group = uuid.uuid4(), uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO accounts (id, name, state, created_at) "
            "VALUES (:id, 'Konto', 'active', now())"
        ),
        {"id": account},
    )
    db.execute(
        text(
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id) VALUES (:id, :slug, 'Gruppe', '#000000', "
            "'#000000', 'serif', now(), :account)"
        ),
        {"id": group, "slug": f"g-{group.hex[:8]}", "account": account},
    )
    return group


def _offices(engine: Engine) -> dict[tuple[uuid.UUID, str], tuple[int, int]]:
    """Reads the offices as ``(group, name) -> (seats_min, seats_max)``.

    :param engine: Engine of the migrated database.
    :return: The offices by group and name.
    """
    with engine.connect() as db:
        rows = db.execute(
            text("SELECT group_id, name, seats_min, seats_max FROM committee_offices")
        )
        return {(row[0], row[1]): (row[2], row[3]) for row in rows}


def _prepared(config: Config, engine: Engine) -> None:
    """Migrates to 0105.

    :param config: Alembic config.
    :param engine: Engine of the database.
    """
    command.upgrade(config, "0105")


def test_functions_group_case_and_whitespace_insensitive(
    migration_database: tuple[Config, Engine],
) -> None:
    """Spelling and padding do not split an office; the first spelling names it."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        seat_ids = [
            _seat(db, group, "Kassier", 0),
            _seat(db, group, "  kassier ", 1),
            _seat(db, group, "KASSIER", 2),
        ]

    command.upgrade(config, "0106")

    assert _offices(engine) == {(group, "Kassier"): (1, 3)}
    with engine.connect() as db:
        linked = db.execute(
            text("SELECT count(*) FROM committee_seats WHERE office_id IS NOT NULL")
        )
        assert linked.scalar_one() == len(seat_ids)
        functions = set(db.execute(text("SELECT function FROM committee_seats")).scalars())
    assert functions == {"Kassier", "  kassier ", "KASSIER"}


def test_empty_and_missing_functions_stay_without_an_office(
    migration_database: tuple[Config, Engine],
) -> None:
    """NULL, empty and blank functions create no office and stay unlinked."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        _seat(db, group, None)
        _seat(db, group, "")
        _seat(db, group, "   ")

    command.upgrade(config, "0106")

    assert _offices(engine) == {}
    with engine.connect() as db:
        linked = db.execute(
            text("SELECT count(*) FROM committee_seats WHERE office_id IS NOT NULL")
        )
        assert linked.scalar_one() == 0


def test_the_same_function_in_two_groups_makes_two_offices(
    migration_database: tuple[Config, Engine],
) -> None:
    """Offices belong to a group; each seat points at the office of its own group."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        first, second = _group(db), _group(db)
        _seat(db, first, "Kassier")
        _seat(db, second, "Kassier")
        _seat(db, second, "Kassier", 1)

    command.upgrade(config, "0106")

    assert _offices(engine) == {(first, "Kassier"): (1, 1), (second, "Kassier"): (1, 2)}
    with engine.connect() as db:
        crossing = db.execute(
            text(
                "SELECT count(*) FROM committee_seats AS seat JOIN committee_offices AS office "
                "ON office.id = seat.office_id WHERE office.group_id <> seat.group_id"
            )
        )
        assert crossing.scalar_one() == 0


def test_only_running_seats_count_for_the_places(
    migration_database: tuple[Config, Engine],
) -> None:
    """Ended seats link to the office but do not raise its places; no running seat means 0 to 1."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        _seat(db, group, "Kassier", 0, active_to="2001-01-01")
        _seat(db, group, "Kassier", 1, active_to="2002-01-01")
        _seat(db, group, "Kassier", 2)
        _seat(db, group, "Jugendwart", 3, active_to="2003-01-01")

    command.upgrade(config, "0106")

    assert _offices(engine) == {(group, "Kassier"): (1, 1), (group, "Jugendwart"): (0, 1)}
    with engine.connect() as db:
        linked = db.execute(
            text("SELECT count(*) FROM committee_seats WHERE office_id IS NOT NULL")
        )
        assert linked.scalar_one() == 4


def test_places_are_capped_at_fifty(migration_database: tuple[Config, Engine]) -> None:
    """More than 50 running seats still satisfy the CHECK of the table."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        for number in range(60):
            _seat(db, group, "Beisitzer", number)

    command.upgrade(config, "0106")

    assert _offices(engine) == {(group, "Beisitzer"): (1, 50)}


def test_more_than_fifty_historic_seats_do_not_raise_the_places(
    migration_database: tuple[Config, Engine],
) -> None:
    """A long chronicle of ended seats leaves the office at one place."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        for number in range(60):
            _seat(db, group, "Kassier", number, active_to="2000-01-01")
        _seat(db, group, "Kassier", 60)

    command.upgrade(config, "0106")

    assert _offices(engine) == {(group, "Kassier"): (1, 1)}


def test_downgrade_drops_the_tables_and_keeps_the_function_texts(
    migration_database: tuple[Config, Engine],
) -> None:
    """Going back removes offices and the new columns; the seats and their functions stay."""
    config, engine = migration_database
    _prepared(config, engine)
    with engine.begin() as db:
        group = _group(db)
        _seat(db, group, "Kassier")

    command.upgrade(config, "0106")
    command.downgrade(config, "0105")

    with engine.connect() as db:
        tables = set(
            db.execute(
                text("SELECT tablename FROM pg_tables WHERE tablename LIKE 'committee_%'")
            ).scalars()
        )
        columns = set(
            db.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'committee_seats'"
                )
            ).scalars()
        )
        functions = list(db.execute(text("SELECT function FROM committee_seats")).scalars())
    assert "committee_offices" not in tables
    assert "committee_settings" not in tables
    assert columns.isdisjoint({"office_id", "elected_on", "elected_until", "kind"})
    assert functions == ["Kassier"]
