# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0166 (counter of the expense claims and debtor of the payment files, #1060)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0162"
AFTER = "0166"

# Three clubs: A deleted its latest claim, B has claims without a history, C never had one
A, B, C = (f"00000000-0000-0000-0000-0000000000{end}" for end in ("aa", "bb", "cc"))
CLUB = """
INSERT INTO accounts (id, name, state, created_at) VALUES ('{0}', 'Verein {1}', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{0}', '{0}', '{1}', '{1}', '#000000', '#000000', 'serif', now());
INSERT INTO accounting_settings (account_id, created_at, updated_at) VALUES ('{0}', now(), now());
"""
CLAIM = """
INSERT INTO accounting_expense_claims (id, account_id, number, member_name, status, amount,
    spent_on, purpose, iban_token, storage_key, filename, content_type, size, change_seq,
    created_at, updated_at)
VALUES (gen_random_uuid(), '{0}', {1}, 'Anna Beispiel', 'submitted', 10, '2026-05-01', 'Kaffee',
    '', '{0}/{1}', 'bon.pdf', 'application/pdf', 1, {1}, now(), now());
"""
EVENT = """
INSERT INTO object_events (id, group_id, kind, object_id, event, occurred_at, data)
VALUES (gen_random_uuid(), '{0}', '{1}', gen_random_uuid(), 'created', now(), '{2}');
"""
PAYMENT = f"""
INSERT INTO accounting_ledger_accounts (id, account_id, number, name, kind, created_at, updated_at)
VALUES ('{A}', '{A}', '18000', 'Bank', 'money', now(), now());
INSERT INTO accounting_money_accounts (id, account_id, ledger_account_id, name, kind, iban_token,
    iban_hint, created_at, updated_at)
VALUES ('{A}', '{A}', '{A}', 'Vereinskonto', 'bank', 'geheim', 'DE … 3000', now(), now());
INSERT INTO accounting_expense_payments (id, account_id, money_account_id, reference, execute_on,
    created_at)
VALUES ('{A}', '{A}', '{A}', 'TUTTI-1', '2026-05-20', now());
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0166").render_as_string(hide_password=False)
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


def test_numbers_go_on_and_files_keep_their_debtor(
    migration_database: tuple[Config, Engine],
) -> None:
    """The counter starts at the highest number ever given, per club, also that of a deleted one."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        for club, slug in ((A, "a"), (B, "b"), (C, "c")):
            db.exec_driver_sql(CLUB.format(club, slug))
        for club, number in ((A, 1), (A, 2), (B, 7)):
            db.exec_driver_sql(CLAIM.format(club, number))
        for kind, data in (
            ("buchhaltung.expense", '{"number": "AL-00002"}'),
            ("buchhaltung.expense", '{"number": "AL-00005"}'),
            # Neither a number of a claim nor the history of one
            ("buchhaltung.expense", '{"number": "unbekannt"}'),
            ("buchhaltung.expense", "{}"),
            ("buchhaltung.donation_receipt", '{"number": "AL-00099"}'),
        ):
            db.exec_driver_sql(EVENT.format(A, kind, data))
        db.exec_driver_sql(PAYMENT)

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        counters = dict(
            db.execute(text("SELECT account_id::text, last_claim_number FROM accounting_settings"))
            .tuples()
            .all()
        )
        assert counters == {A: 5, B: 7, C: 0}
        payment = db.execute(
            text("SELECT debtor_name, iban_token, iban_hint FROM accounting_expense_payments")
        ).one()
        assert tuple(payment) == ("Verein a", "geheim", "DE … 3000")

    command.downgrade(config, BEFORE)
    command.upgrade(config, AFTER)
