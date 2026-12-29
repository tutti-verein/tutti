# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mandates for a further legal entity in the workbook with the history of members (#1391).

The sheet with the bank data names the legal entity a mandate is for. A person has one account, so
several rows of a person may bring one mandate each, and a mandate for another account is left out.
All people, numbers and accounts are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from tests.test_register_fee_entities import NAME, add_friends
from tests.test_register_history_import import (
    BANK_HEAD,
    IBAN,
    OTHER_IBAN,
    Book,
    bank_key,  # noqa: F401
    club,  # noqa: F401
    reasons,
    run,
    total,
)
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import PaymentMethod, RegisterBankAccount, RegisterMandate

HEAD = [*BANK_HEAD, "Rechtsträger"]


@pytest.fixture
def friends(club: Env, settings: Settings) -> uuid.UUID:
    """Adds the friends' association to the club of the import.

    :param club: The world with the two people of the workbook.
    :param settings: Settings of the app.
    :return: Id of its books.
    """
    books_id = add_friends(club.db, settings, club.group.account_id)
    club.db.commit()
    return books_id


def line(
    entity: str | None, reference: str, iban: str | None = IBAN, *, number: str = "12"
) -> list[object]:
    """Writes a row of the sheet with the bank data.

    :param entity: Name of the legal entity, ``None`` for the club itself.
    :param reference: Mandate reference.
    :param iban: The account, ``None`` for an empty cell.
    :param number: Member number.
    :return: The cells.
    """
    return [number, "Lastschrift", iban, "", "", reference, "01.02.2025", None, entity]


def bank(*rows: list[object]) -> Book:
    """Builds a workbook with bank data only.

    :param rows: The rows.
    :return: The workbook.
    """
    return {"Bankdaten": [HEAD, *rows]}


def test_two_rows_bring_one_account_and_two_mandates(club: Env, friends: uuid.UUID) -> None:
    """The order of the rows does not matter, and the same workbook twice changes nothing."""
    book = bank(line(NAME, "FV-12", None), line("beispiel", "M-12"))
    # The club itself is called like the account, an empty cell means the same
    book["Bankdaten"][2][-1] = None
    report = run(club, "analyze", book)
    texts = [entry["text"] for entry in report["people"][0]["entries"]]
    assert reasons(report) == [] and any(NAME in text for text in texts)
    assert total(club, RegisterMandate) == 0

    assert run(club, "apply", book)["outcome"]["problems"] == []
    account = club.db.scalars(select(RegisterBankAccount)).one()
    mandate = club.db.scalars(select(RegisterMandate)).one()
    assert (account.mandate_reference, mandate.mandate_reference) == ("M-12", "FV-12")
    assert (mandate.books_id, mandate.mandate_date) == (friends, date(2025, 2, 1))
    assert mandate.person_id == account.person_id

    again = run(club, "apply", book)
    assert again["importable"] == 0 and reasons(again) == []
    assert (total(club, RegisterBankAccount), total(club, RegisterMandate)) == (1, 1)


def test_the_row_of_the_association_brings_the_account(club: Env, friends: uuid.UUID) -> None:
    """Whoever pays only the association gets the account without a mandate for the club."""
    assert run(club, "apply", bank(line(NAME, "FV-12")))["outcome"]["problems"] == []
    account = club.db.scalars(select(RegisterBankAccount)).one()
    assert account.iban_token and account.payment_method == PaymentMethod.DIRECT_DEBIT
    assert account.mandate_reference is None and account.mandate_date is None
    assert club.db.scalars(select(RegisterMandate)).one().mandate_reference == "FV-12"


def test_what_does_not_fit_is_left_out_with_a_reason(club: Env, friends: uuid.UUID) -> None:
    """An unknown name, a second row, another account and a mandate without one are named."""
    cases = {
        "Diesen Rechtsträger gibt es in Tutti nicht.": [line("Verein Unbekannt", "X-1")],
        "Für die Person gibt es schon eine Zeile.": [line(NAME, "FV-1"), line(NAME, "FV-2")],
        "Das Mandat gilt für ein anderes Konto als das gespeicherte.": [
            line(None, "M-12"),
            line(NAME, "FV-12", OTHER_IBAN),
        ],
        "Zum Mandat fehlt die IBAN.": [line(NAME, "FV-12", None)],
        "Diese Mandatsreferenz hat schon jemand anderes.": [
            line(NAME, "FV-1"),
            line(NAME, "FV-1", OTHER_IBAN, number="13"),
        ],
        "Die Zeile enthält kein Mandat.": [
            ["12", "Lastschrift", IBAN, "", "", "", None, None, NAME]
        ],
    }
    for reason, rows in cases.items():
        assert reasons(run(club, "analyze", bank(*rows))) == [reason], reason


def test_a_name_two_legal_entities_have_says_nothing(club: Env, friends: uuid.UUID) -> None:
    """After the account was renamed like the association, the row is left out, not guessed."""
    club.group.account.name = NAME.upper()
    club.db.commit()
    report = run(club, "apply", bank(line(NAME, "FV-12")))
    assert reasons(report) == ["So heißen in Tutti mehrere Rechtsträger."]
    assert (total(club, RegisterBankAccount), total(club, RegisterMandate)) == (0, 0)


def test_a_reference_may_repeat_for_another_legal_entity(club: Env, friends: uuid.UUID) -> None:
    """Each has references of its own, so the same one is no conflict."""
    book = bank(line(None, "M-12"), line(NAME, "M-12"))
    assert reasons(run(club, "apply", book)) == []
    assert total(club, RegisterMandate) == 1


def test_a_stored_account_gets_the_mandate_and_keeps_the_rest(
    club: Env, friends: uuid.UUID
) -> None:
    """A later workbook adds the association; what differs from a stored mandate is only named."""
    run(club, "apply", bank(line(None, "M-12")))
    other = run(club, "analyze", bank(line(NAME, "FV-12", OTHER_IBAN)))
    assert reasons(other) == ["Das Mandat gilt für ein anderes Konto als das gespeicherte."]
    assert run(club, "apply", bank(line(NAME, "FV-12", None)))["outcome"]["problems"] == []
    assert club.db.scalars(select(RegisterBankAccount)).one().mandate_reference == "M-12"

    changed = run(club, "apply", bank(line(NAME, "FV-99", None)))
    assert changed["importable"] == 0 and "Mandatsreferenz" in str(changed["people"])
    assert club.db.scalars(select(RegisterMandate)).one().mandate_reference == "FV-12"
