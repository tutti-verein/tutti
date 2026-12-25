# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migrations 0170 and 0171 (fee runs of the member records and what the books propose, #720)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0165"
RUNS = "0170"
BOOKS = "0171"

# A uses the shipped chart, B an own one, C archived the account of the membership fees
A, B, C = (f"00000000-0000-0000-0000-0000000000{end}" for end in ("aa", "bb", "cc"))
CLUB = """
INSERT INTO accounts (id, name, state, created_at) VALUES ('{0}', 'Verein {1}', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{0}', '{0}', '{1}', '{1}', '#000000', '#000000', 'serif', now());
INSERT INTO accounting_settings (account_id, chart, created_at, updated_at)
VALUES ('{0}', '{2}', now(), now());
INSERT INTO accounting_ledger_accounts (id, account_id, number, name, kind, archived, created_at,
    updated_at)
VALUES ('{0}', '{0}', '40000', 'Mitgliedsbeiträge', 'income', {3}, now(), now());
"""
MEMBER = f"""
INSERT INTO register_people (id, account_id, member_number, first_name, last_name, created_at,
    updated_at)
VALUES ('{A}', '{A}', '1', 'Anna', 'Beispiel', now(), now());
INSERT INTO register_bank_accounts (person_id, account_id, payment_method, iban_token, iban_hint,
    mandate_reference, mandate_date, updated_at)
VALUES ('{A}', '{A}', 'direct_debit', 'geheim', 'DE … 3000', 'M1', '2026-01-02', now());
INSERT INTO register_settings (account_id, creditor_id) VALUES ('{A}', 'DE98ZZZ09999999999');
"""
CHARGED = f"""
INSERT INTO register_fee_runs (id, account_id, group_id, title, due_from, due_to, collect_on,
    status, reference, created_at, closed_at)
VALUES ('{A}', '{A}', '{A}', 'Beiträge', '2027-01-01', '2027-03-31', '2027-04-01', 'closed',
    'TUTTI-1', now(), now());
INSERT INTO register_fee_charges (id, account_id, run_id, payer_person_id, payer_name,
    payer_number, person_id, person_name, person_number, title, due_on, amount, created_at)
VALUES ('{A}', '{A}', '{A}', '{A}', 'Anna Beispiel', '1', '{A}', 'Anna Beispiel', '1',
    'Jahresbeitrag', '2027-01-01', 30, now());
"""
PROPOSED = f"""
INSERT INTO accounting_proposals (id, account_id, source_kind, source_id, direction, amount,
    text, status, created_at, updated_at)
VALUES ('{A}', '{A}', 'mitglieder.fee_run', '{A}', 'in', 30, 'Beiträge', 'open', now(), now()),
    ('{B}', '{A}', 'inventar.item', '{B}', 'out', 9, 'Notenständer', 'open', now(), now());
INSERT INTO accounting_proposal_accounts (account_id, topic, ledger_account_id, created_at,
    updated_at)
VALUES ('{A}', 'expense', '{A}', now(), now()), ('{A}', 'repair', '{A}', now(), now());
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0170").render_as_string(hide_password=False)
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


def test_fee_runs_come_and_go(migration_database: tuple[Config, Engine]) -> None:
    """The bank data of the members stay as they are, both ways, also with a run in between."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A, "a", "skr42", "false"))
        db.exec_driver_sql(MEMBER)

    command.upgrade(config, RUNS)

    with engine.begin() as db:
        bank = db.execute(
            text(
                "SELECT iban_token, mandate_reference, mandate_outdated, last_mandate_date"
                " FROM register_bank_accounts"
            )
        ).one()
        assert tuple(bank) == ("geheim", "M1", False, None)
        club = db.execute(
            text("SELECT creditor_id, iban_token, account_holder FROM register_settings")
        ).one()
        assert tuple(club) == ("DE98ZZZ09999999999", "", "")
        db.exec_driver_sql(CHARGED)

    command.downgrade(config, BEFORE)

    assert not [each for each in inspect(engine).get_table_names() if "fee_run" in each]
    with engine.begin() as db:
        kept = db.execute(
            text("SELECT iban_token, mandate_reference, mandate_date FROM register_bank_accounts")
        ).one()
        assert (kept[0], kept[1], str(kept[2])) == ("geheim", "M1", "2026-01-02")
        assert db.scalar(text("SELECT creditor_id FROM register_settings")) == "DE98ZZZ09999999999"
    command.upgrade(config, RUNS)


def test_the_books_learn_the_membership_fees(migration_database: tuple[Config, Engine]) -> None:
    """Only a club with the shipped chart gets the account; the way back drops what is new."""
    config, engine = migration_database
    command.upgrade(config, RUNS)
    with engine.begin() as db:
        for club, slug, chart, archived in (
            (A, "a", "skr42", "false"),
            (B, "b", "", "false"),
            (C, "c", "skr42", "true"),
        ):
            db.exec_driver_sql(CLUB.format(club, slug, chart, archived))

    command.upgrade(config, BOOKS)

    topics = text("SELECT account_id::text, topic FROM accounting_proposal_accounts ORDER BY topic")
    with engine.begin() as db:
        assert db.execute(topics).tuples().all() == [(A, "membership_fee")]
        db.exec_driver_sql(PROPOSED)

    command.downgrade(config, RUNS)

    with engine.begin() as db:
        assert db.execute(topics).tuples().all() == [(A, "repair")]
        left = db.scalars(text("SELECT source_kind FROM accounting_proposals")).all()
        assert left == ["inventar.item"]
    command.upgrade(config, BOOKS)
    with engine.begin() as db:
        assert db.execute(topics).tuples().all() == [(A, "membership_fee"), (A, "repair")]
