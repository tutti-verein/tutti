# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the import of the history of members (#1376): API, rules and the pages.

The workbook has the sheets ``history_reading`` describes. The rules that matter: people are found
by their number and never mixed up, what Tutti says stays, the same workbook twice changes nothing,
a leaving never cuts something off without a word, fees and bank data need
``mitglieder.beitraege`` and never reach whoever may not see them. All people, numbers and
accounts are invented.
"""

# ruff: noqa: F811
import io
import json
import random
import re
from datetime import date
from typing import Any

import httpx2
import openpyxl
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from tests.helpers import large_csv
from tests.test_inventar_import_pages import form_of
from tests.test_register_honours_pages import sign_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti import data_crypto, table_import
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import (
    HonourIssuer,
    RegisterAreaPeriod,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterInstrument,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.fees import MandateState, add_months, mandate_state

API = "/api/v1/g/beispiel/register/import/history"
PAGE = "/g/beispiel/register/import/history"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
IBAN = "DE89370400440532013000"
OTHER_IBAN = "AT611904300234573201"

Book = dict[str, list[list[Any]]]

PERIOD_HEAD = [
    "Mitgliedsnummer",
    "Nachname",
    "Vorname",
    "Art",
    "Wert",
    "Von",
    "Bis",
    "Zählt für Ehrungen",
    "Bemerkung",
]
BANK_HEAD = [
    "Mitgliedsnummer",
    "Zahlungsart",
    "IBAN",
    "BIC",
    "Kontoinhaber",
    "Mandatsreferenz",
    "Mandat vom",
    "Mandat zuletzt genutzt",
]
BOOK: Book = {
    "Angaben": [
        ["Mitgliedsnummer", "Familienstand", "Hochzeitstag", "Notiz"],
        ["12", "verheiratet", date(2010, 6, 5), "Erste Zeile"],
        ["12", None, None, "Zweite Zeile"],
    ],
    "Zeiträume": [
        PERIOD_HEAD,
        ["12", "Beispiel", "Anna", "Status", "Aktiv", "01.09.1998", None, "ja", None],
        ["12", "Beispiel", "Anna", "Bereich", "Jugendkapelle", "01.09.1998", "31.12.2004", "", ""],
        ["12", "Beispiel", "Anna", "Funktion", "Kassier(in)", "01.03.2010", "28.02.2014", "", "x"],
        ["12", "Beispiel", "Anna", "Instrument", "Trompete", None, None, "", ""],
        ["13", "Früher", "Otto", "Status", "Ausgetreten", "01.01.2001", None, "", ""],
        ["13", "Früher", "Otto", "Status", "Aktiv", "01.05.1980", "31.12.2000", "ja", ""],
    ],
    "Ehrungen": [
        ["Mitgliedsnummer", "Ehrung", "Verliehen am", "Anlass", "Verliehen von", "Bemerkung"],
        ["12", "Nadel Bronze", "05.05.2008", "Frühjahrskonzert", "Verband", None],
    ],
    "Qualifikationen": [
        ["Mitgliedsnummer", "Qualifikation", "Erworben am", "Gültig bis", "Bemerkung"],
        ["12", "Leistungsabzeichen D2 (Silber)", "01.07.2002", None, None],
    ],
    "Beziehungen": [
        ["Mitgliedsnummer", "Beziehung", "Andere Mitgliedsnummer"],
        ["12", "Elternteil", "13"],
        ["13", "Kind", "12"],
    ],
    "Beiträge": [
        ["Mitgliedsnummer", "Beitragsart", "Betrag", "Befreit", "Von", "Bis", "Bemerkung"],
        ["12", "Erwachsene", "25,00", "nein", None, None, None],
    ],
    "Bankdaten": [
        BANK_HEAD,
        ["12", "Lastschrift", IBAN, "COBADEFFXXX", "Anna Beispiel", "M-12", "01.02.2014", None],
    ],
}


@pytest.fixture(autouse=True)
def bank_key(settings: Settings) -> None:
    """Gives the app a key for the bank data, as a deployment has.

    :param settings: Settings of the test; the app of the test shares the instance.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())


@pytest.fixture
def club(env: Env) -> Env:
    """Adds the two people the workbook is about; the member may also see fees and bank data.

    :param env: The test world.
    :return: The world.
    """
    env.person("12", "Anna Maria", "Beispiel")
    env.person("13", "Otto", "Früher")
    env.give(BOARD_KEY)
    return env


def workbook(book: Book) -> bytes:
    """Writes a workbook.

    :param book: Rows by sheet, the header first.
    :return: The file.
    """
    file = openpyxl.Workbook()
    file.remove(file.worksheets[0])
    for name, rows in book.items():
        sheet = file.create_sheet(name)
        for row in rows:
            sheet.append(row)
    target = io.BytesIO()
    file.save(target)
    return target.getvalue()


def send(env: Env, step: str, book: Book, **options: Any) -> httpx2.Response:
    """Sends a workbook to a step of the import.

    :param env: The test world.
    :param step: ``analyze`` or ``apply``.
    :param book: Rows by sheet.
    :param options: Choices of the client.
    :return: The answer.
    """
    return env.client.post(
        f"{API}/{step}",
        files=[("files", ("geschichte.xlsx", workbook(book), XLSX))],
        data={"options": json.dumps(options)} if options else {},
        headers=env.headers,
    )


def run(env: Env, step: str, book: Book, **options: Any) -> dict:
    """Sends a workbook to a step that has to work.

    :param env: The test world.
    :param step: ``analyze`` or ``apply``.
    :param book: Rows by sheet.
    :param options: Choices of the client.
    :return: The report.
    """
    response = send(env, step, book, **options)
    assert response.status_code == 200, response.text
    env.db.expire_all()
    return response.json()


def periods(*rows: tuple[str, str, str, str | None, str | None]) -> Book:
    """Builds a workbook with periods only.

    :param rows: Number, kind, value, first and last day.
    :return: The workbook.
    """
    return {
        "Zeiträume": [
            ["Mitgliedsnummer", "Art", "Wert", "Von", "Bis"],
            *([*row] for row in rows),
        ]
    }


def total(env: Env, model: type) -> int:
    """Counts the rows of a table.

    :param env: The test world.
    :param model: The table.
    :return: Their number.
    """
    env.db.expire_all()
    return env.db.scalar(select(func.count()).select_from(model)) or 0


def entries(report: dict, number: str = "") -> list[tuple[str, str]]:
    """Reads what happens to the entries of a report.

    :param report: The report.
    :param number: Beginning of the label of a person, empty for all.
    :return: Kind and action.
    """
    return [
        (entry["kind"], entry["action"])
        for person in report["people"]
        if person["label"].startswith(number)
        for entry in person["entries"]
    ]


def reasons(report: dict) -> list[str]:
    """Reads why entries are left out.

    :param report: The report.
    :return: The reasons.
    """
    return [e["reason"] for p in report["people"] for e in p["entries"] if e["action"] == "skip"]


def test_analyze_writes_nothing(club: Env) -> None:
    """The check names every entry and new name, and the card index stays as it is."""
    report = run(club, "analyze", BOOK, fees_from="2027-01-01")
    assert report["outcome"] is None and report["dropped"] == [] and report["notices"] == []
    assert {name["source"] for name in report["names"] if name["target"] == "new"} == {
        "Jugendkapelle",
        "Nadel Bronze",
        "Erwachsene",
    }
    assert reasons(report) == []
    for model in (RegisterStatusPeriod, RegisterPersonHonour, RegisterFeeKind, RegisterBankAccount):
        assert total(club, model) == 0
    # The note may hold anything, and an account is only hinted at
    assert "Erste Zeile" not in json.dumps(report) and IBAN not in json.dumps(report)


def test_everything_the_workbook_says(club: Env) -> None:
    """All kinds of entries are written, a period that is over keeps its end."""
    report = run(club, "apply", BOOK, fees_from="2027-01-01")
    assert report["outcome"]["problems"] == []
    assert (report["outcome"]["people"], report["outcome"]["names"]) == (2, 3)
    db = club.db
    anna, otto = (
        db.scalars(select(RegisterPerson).where(RegisterPerson.member_number == number)).one()
        for number in ("12", "13")
    )
    assert (anna.marital_status, anna.wedding_date) == ("verheiratet", date(2010, 6, 5))
    assert anna.memo == "Erste Zeile\nZweite Zeile"

    def days(model: type, person: RegisterPerson) -> list[tuple[str, date | None, date | None]]:
        found = db.execute(
            select(RegisterValue.name, model.valid_from, model.valid_to)
            .join(RegisterValue, RegisterValue.id == model.value_id)
            .where(model.person_id == person.id)
            .order_by(model.valid_from)
        )
        return [tuple(row) for row in found]

    assert days(RegisterStatusPeriod, anna) == [("Aktiv", date(1998, 9, 1), None)]
    assert days(RegisterAreaPeriod, anna) == [
        ("Jugendkapelle", date(1998, 9, 1), date(2004, 12, 31))
    ]
    assert days(RegisterFunctionPeriod, anna) == [
        ("Kassier(in)", date(2010, 3, 1), date(2014, 2, 28))
    ]
    # The leaving stands first in the workbook and is written last
    assert days(RegisterStatusPeriod, otto) == [
        ("Aktiv", date(1980, 5, 1), date(2000, 12, 31)),
        ("Ausgetreten", date(2001, 1, 1), None),
    ]
    assert total(club, RegisterInstrument) == 1

    honour = db.scalars(select(RegisterPersonHonour)).one()
    assert (honour.awarded_on, honour.occasion) == (date(2008, 5, 5), "Frühjahrskonzert")
    catalogue = db.scalars(select(RegisterHonour).where(RegisterHonour.name == "Nadel Bronze"))
    assert catalogue.one().issuer == HonourIssuer.ASSOCIATION
    assert db.scalars(select(RegisterPersonQualification)).one().obtained_on == date(2002, 7, 1)
    # Told from both sides, but it is one relation: Otto is the parent of Anna
    relation = db.scalars(select(RegisterRelation)).one()
    assert (relation.person_a_id, relation.person_b_id) == (otto.id, anna.id)
    fee = db.scalars(select(RegisterPersonFee)).one()
    assert (fee.person_id, fee.valid_from, fee.amount) == (anna.id, date(2027, 1, 1), None)
    assert str(db.scalars(select(RegisterFeeKind)).one().amount) == "25.00"
    bank = db.scalars(select(RegisterBankAccount)).one()
    assert (bank.mandate_reference, bank.mandate_date) == ("M-12", date(2014, 2, 1))


def test_the_same_workbook_again_changes_nothing(club: Env) -> None:
    """The second run finds everything and every name again."""
    run(club, "apply", BOOK, fees_from="2027-01-01")
    again = run(club, "analyze", BOOK, fees_from="2027-01-01")
    assert again["importable"] == 0
    assert {action for _kind, action in entries(again)} == {"same"}
    assert all(name["target"] not in ("", "new", "skip") for name in again["names"])


def test_tutti_keeps_what_it_says(club: Env) -> None:
    """Master data and bank data that are there stay, an empty start of a period is filled in."""
    anna = club.db.scalars(select(RegisterPerson).where(RegisterPerson.member_number == "12")).one()
    anna.memo = "Von Hand"
    active = club.value(ValueKind.STATUS, "Aktiv")
    club.db.add(RegisterStatusPeriod(person_id=anna.id, value_id=active.id))
    club.db.commit()
    url = f"/api/v1/g/beispiel/register/people/{anna.id}/bank"
    stored = club.client.patch(url, json={"iban": OTHER_IBAN}, headers=club.headers)
    assert stored.status_code == 200, stored.text

    report = run(club, "apply", BOOK, fees_from="2027-01-01")
    assert ("status", "change") in entries(report, "Beispiel")
    assert "In Tutti steht etwas anderes." in reasons(report)
    assert "Bankdaten sind schon da." in reasons(report)
    assert total(club, RegisterPerson) == 2 and anna.memo == "Von Hand"
    mine = club.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == anna.id)
    ).one()
    assert mine.valid_from == date(1998, 9, 1)
    assert club.db.scalars(select(RegisterBankAccount)).one().mandate_reference != "M-12"


def test_a_start_that_is_filled_in_does_not_change_the_next_run(club: Env) -> None:
    """What one import writes and leaves out, the same workbook finds again (review of #1376)."""
    run(club, "apply", periods(("12", "Status", "Aktiv", None, None)))
    book = periods(
        ("12", "Status", "Aktiv", "01.01.1990", "31.12.1995"),
        ("12", "Status", "Aktiv", "01.01.2005", None),
    )
    report = run(club, "apply", book)
    assert sorted(action for _kind, action in entries(report)) == ["add", "change"]
    again = run(club, "analyze", book)
    assert {action for _kind, action in entries(again)} == {"same"}


def random_book(dice: random.Random, rows: int) -> Book:
    """Writes a workbook whose rows repeat, overlap and leave out days.

    :param dice: The source of the choices.
    :param rows: Rows per sheet.
    :return: The workbook.
    """
    days = [None, "01.01.1990", "01.01.2000", "01.01.2010"]
    ends = [None, "31.12.1999", "31.12.2005", "31.12.2015"]

    def span() -> list[str | None]:
        since, until = dice.choice(days), dice.choice(ends)
        return [since, until if not since or not until or since[6:] <= until[6:] else None]

    def remark() -> str:
        return dice.choice(["", "", "a", "b"])

    values = [("Status", "Aktiv"), ("Status", "Ausgetreten"), ("Bereich", "Chor")]
    book: Book = {
        "Zeiträume": [PERIOD_HEAD],
        "Qualifikationen": [BOOK["Qualifikationen"][0]],
        "Ehrungen": [BOOK["Ehrungen"][0]],
        "Beiträge": [BOOK["Beiträge"][0]],
    }
    for _place in range(rows):
        number = dice.choice(["12", "13"])
        kind, value = dice.choice(values)
        counts = dice.choice(["", "ja", "nein"]) if kind == "Status" else ""
        book["Zeiträume"].append([number, "", "", kind, value, *span(), counts, remark()])
        book["Qualifikationen"].append([number, "Kurs", *span(), remark()])
        day = dice.choice(days[1:])
        book["Ehrungen"].append([number, "Nadel", day, dice.choice(["", "Fest"]), "", remark()])
        amount = dice.choice(["", "25,00", "30,00"])
        since = dice.choice([None, "01.01.2028"])
        book["Beiträge"].append([number, "Neu", amount, "", since, None, remark()])
    return book


@pytest.mark.parametrize("seed", range(12))
def test_any_workbook_finds_itself_again(club: Env, seed: int) -> None:
    """Whatever is there and in whatever order the rows come: the second run writes nothing."""
    dice = random.Random(seed)
    if seed % 2:
        run(club, "apply", random_book(dice, 2), fees_from="2027-01-01")
    book = random_book(dice, 6)
    first = run(club, "apply", book, fees_from="2027-01-01")
    assert first["outcome"]["problems"] == []
    assert first["outcome"]["entries"] == first["importable"]
    again = run(club, "analyze", book, fees_from="2027-01-01")
    written = [e for p in again["people"] for e in p["entries"] if e["action"] in ("add", "change")]
    assert written == []


def test_rows_that_repeat_each_other_become_one(club: Env) -> None:
    """The second row completes the first, a row without a day joins the one that has it."""
    head = BOOK["Qualifikationen"][0]
    book: Book = {
        "Zeiträume": [
            PERIOD_HEAD,
            ["12", "", "", "Bereich", "Chor", None, "31.12.2010", "", "X"],
            ["12", "", "", "Bereich", "Chor", "01.01.1990", "31.12.2010", "", ""],
        ],
        "Qualifikationen": [
            head,
            ["12", "Kurs", "01.01.2015", None, ""],
            ["12", "Kurs", "01.01.2015", "31.12.2017", "Y"],
            ["12", "Kurs", "01.01.2015", None, "Z"],
        ],
        "Beiträge": [
            BOOK["Beiträge"][0],
            ["12", "Neu", "", "", None, None, None],
            ["13", "Neu", "25,00", "", None, None, None],
        ],
    }
    report = run(club, "apply", book, fees_from="2027-01-01")
    assert reasons(report) == ["Steht in der Datei zweimal und weicht ab: Bemerkung."]
    area = club.db.scalars(select(RegisterAreaPeriod)).one()
    assert (area.valid_from, area.remark) == (date(1990, 1, 1), "X")
    course = club.db.scalars(select(RegisterPersonQualification)).one()
    assert (course.valid_to, course.remark) == (date(2017, 12, 31), "Y")
    assert total(club, RegisterPersonFee) == 2
    assert run(club, "analyze", book, fees_from="2027-01-01")["importable"] == 0


def test_a_later_course_is_one_of_its_own(club: Env) -> None:
    """Filling in its day would end the old one before it was obtained."""
    head = BOOK["Qualifikationen"][0]
    run(club, "apply", {"Qualifikationen": [head, ["12", "Kurs", None, "31.12.2012", None]]})
    later: Book = {"Qualifikationen": [head, ["12", "Kurs", "01.01.2015", "31.12.2017", None]]}
    assert run(club, "apply", later)["outcome"]["entries"] == 1
    assert total(club, RegisterPersonQualification) == 2


def test_everything_that_is_empty_is_filled_in(club: Env) -> None:
    """End and remark of a qualification come with its day, the remark of a period too."""
    head = BOOK["Qualifikationen"][0]
    name = "Erste Hilfe"
    run(club, "apply", {"Qualifikationen": [head, ["12", name, None, None, None]]})
    run(club, "apply", periods(("12", "Bereich", "Chor", "01.01.2000", None)))
    book: Book = {
        "Qualifikationen": [head, ["12", name, "10.02.2024", "10.02.2026", "Kurs"]],
        "Zeiträume": [PERIOD_HEAD, ["12", "", "", "Bereich", "Chor", "01.01.2000", "", "", "Alt"]],
    }
    report = run(club, "apply", book)
    assert report["outcome"]["problems"] == []
    assert entries(report) == [("area", "change"), ("qualification", "change")]
    held = club.db.scalars(select(RegisterPersonQualification)).one()
    assert (held.obtained_on, held.valid_to) == (date(2024, 2, 10), date(2026, 2, 10))
    assert held.remark == "Kurs"
    assert club.db.scalars(select(RegisterAreaPeriod)).one().remark == "Alt"
    assert run(club, "analyze", book)["importable"] == 0


def test_what_differs_is_named_and_stays(club: Env) -> None:
    """A row that is there with other details does not count as the same without a word."""
    run(club, "apply", BOOK, fees_from="2027-01-01")
    fee, bank = BOOK["Beiträge"], BOOK["Bankdaten"]
    book: Book = {
        "Zeiträume": [
            PERIOD_HEAD,
            ["12", "", "", "Status", "Aktiv", "01.09.1998", "", "nein", ""],
            ["12", "", "", "Funktion", "Kassier(in)", "01.03.2010", "28.02.2014", "", "y"],
        ],
        "Ehrungen": [BOOK["Ehrungen"][0], ["12", "Nadel Bronze", "05.05.2008", "Ball", "", ""]],
        "Beiträge": [fee[0], ["12", "Erwachsene", "30,00", "", None, None, None]],
        "Bankdaten": [bank[0], ["12", "Bar", IBAN, "", "", "M-12", "01.02.2015", None]],
    }
    report = run(club, "apply", book, fees_from="2027-01-01")
    assert report["importable"] == 0
    assert reasons(report) == [
        "In Tutti weicht ab: Zählt für Ehrungen.",
        "In Tutti weicht ab: Bemerkung.",
        "In Tutti weicht ab: Anlass.",
        "In Tutti weicht ab: Zahlungsart, Mandat vom.",
        "In Tutti weicht ab: Betrag.",
    ]
    assert club.db.scalars(select(RegisterPersonFee)).one().amount is None


def test_a_period_that_overlaps_the_same_one_is_left_out(club: Env) -> None:
    """Two spans of the same status with other days would count twice for the honours."""
    run(club, "apply", periods(("12", "Status", "Aktiv", "01.01.2000", None)))
    report = run(club, "apply", periods(("12", "Status", "Aktiv", "01.01.1990", "31.12.2005")))
    assert report["importable"] == 0 and "In Tutti steht dafür schon" in reasons(report)[0]
    before = run(club, "apply", periods(("12", "Status", "Aktiv", "01.01.1990", "31.12.1995")))
    assert before["outcome"]["entries"] == 1


@pytest.mark.parametrize(
    ("since", "until", "fits"),
    [("01.01.1990", "31.12.1999", True), ("01.01.1990", None, False), (None, None, False)],
)
def test_a_leaving_never_ends_something_without_a_word(
    club: Env, since: str | None, until: str | None, fits: bool
) -> None:
    """What still runs after the leaving is a contradiction the club has to solve."""
    book = periods(
        ("12", "Status", "Ausgetreten", "01.01.2000", None),
        ("12", "Status", "Aktiv", since, until),
    )
    report = run(club, "apply", book)
    assert report["outcome"]["problems"] == []
    kept = club.db.scalars(
        select(RegisterStatusPeriod.valid_to).order_by(RegisterStatusPeriod.valid_from)
    ).all()
    if fits:
        assert kept == [date(1999, 12, 31), None]
    else:
        assert kept == [None] and "Passt nicht zu" in reasons(report)[0]


@pytest.mark.parametrize("payer", [False, True])
def test_a_leaving_that_would_end_fees_is_left_out(club: Env, payer: bool) -> None:
    """Ending a fee is a decision of the club, also of one that is paid for somebody else."""
    run(club, "apply", {"Beiträge": BOOK["Beiträge"]}, fees_from="2027-01-01")
    fee = club.db.scalars(select(RegisterPersonFee)).one()
    if payer:
        otto = select(RegisterPerson).where(RegisterPerson.member_number == "13")
        fee.payer_person_id = club.db.scalars(otto).one().id
        club.db.commit()
    number = "13" if payer else "12"
    book = periods((number, "Status", "Ausgetreten", "01.01.2001", None))
    report = run(club, "apply", book)
    assert reasons(report) == ["Damit würde 1 Beitrag enden. Beende ihn zuerst in Tutti."]
    assert total(club, RegisterStatusPeriod) == 0 and total(club, RegisterPersonFee) == 1
    # One that is over ends nothing, the person is back
    over = periods((number, "Status", "Ausgetreten", "01.01.2001", "31.12.2004"))
    assert run(club, "apply", over)["outcome"]["entries"] == 1
    assert total(club, RegisterPersonFee) == 1


def test_a_return_after_a_leaving_without_a_start(club: Env) -> None:
    """Whoever begins after the end of a leaving does not contradict it."""
    book = periods(
        ("12", "Status", "Ausgetreten", None, "31.12.2004"),
        ("12", "Status", "Aktiv", "01.01.2005", None),
    )
    report = run(club, "apply", book)
    assert reasons(report) == [] and report["outcome"]["problems"] == []
    assert total(club, RegisterStatusPeriod) == 2


def test_rows_of_nobody_or_somebody_else_are_named(club: Env) -> None:
    """A number nobody has and a number with another name both stay out."""
    book: Book = {
        "Zeiträume": [
            PERIOD_HEAD,
            ["99", "", "", "Status", "Aktiv", "01.01.2000", "", "", ""],
            ["13", "Muster", "Otto", "Status", "Aktiv", "01.01.2000", "", "", ""],
            ["12", "BEISPIEL", "Anna", "Status", "Aktiv", "01.01.2000", "", "", ""],
        ]
    }
    report = run(club, "analyze", book)
    assert [row["source"] for row in report["dropped"]] == [
        "geschichte · Zeiträume, Zeile 2",
        "geschichte · Zeiträume, Zeile 3",
    ]
    assert entries(report) == [("status", "add")]


@pytest.mark.parametrize(
    ("sheet", "header", "row", "reason"),
    [
        ("Zeiträume", PERIOD_HEAD[:1] + PERIOD_HEAD[3:7], ["12", "Rang", "x", "", ""], "Rang"),
        ("Zeiträume", PERIOD_HEAD[:1] + PERIOD_HEAD[3:7], ["12", "Status", "", "", ""], "fehlt"),
        (
            "Zeiträume",
            PERIOD_HEAD[:1] + PERIOD_HEAD[3:7],
            ["12", "Status", "Aktiv", "neulich", ""],
            "neulich",
        ),
        (
            "Zeiträume",
            PERIOD_HEAD[:1] + PERIOD_HEAD[3:7],
            ["12", "Status", "Aktiv", "01.01.2001", "01.01.2000"],
            "vor dem Beginn",
        ),
        ("Bankdaten", BANK_HEAD[:1] + BANK_HEAD[2:3], ["12", "DE00123"], "IBAN"),
        ("Bankdaten", BANK_HEAD[:1] + BANK_HEAD[5:6], ["12", "M-1"], "fehlt die IBAN"),
        ("Beiträge", ["Mitgliedsnummer", "Beitragsart", "Betrag"], ["12", "Neu", "viel"], ""),
        (
            "Bankdaten",
            BANK_HEAD[:1] + BANK_HEAD[2:3] + BANK_HEAD[7:],
            ["12", IBAN, "01.01.2020"],
            "Einzug",
        ),
    ],
)
def test_a_row_that_cannot_be_read_is_named(
    club: Env, sheet: str, header: list[str], row: list[str], reason: str
) -> None:
    """One bad row does not stop the others."""
    report = run(club, "analyze", {sheet: [header, row]})
    assert len(report["dropped"]) == 1 and report["people"] == []
    assert reason in report["dropped"][0]["reason"]


def test_unknown_sheets_and_columns(club: Env) -> None:
    """They are named and left out; without any known sheet or a needed column it is refused."""
    book = {**periods(("12", "Status", "Aktiv", "01.01.2000", None)), "Fotos": [["x"], ["y"]]}
    book["Zeiträume"][0].append("Farbe")
    report = run(club, "analyze", book)
    assert [sheet["kind"] for sheet in report["sheets"]] == ["period", ""]
    assert "Fotos" in " ".join(report["notices"]) and "Farbe" in " ".join(report["notices"])
    assert send(club, "analyze", {"Fotos": [["x"], ["y"]]}).status_code == 422
    missing = send(club, "analyze", {"Ehrungen": [["Mitgliedsnummer", "Ehrung"], ["12", "Nadel"]]})
    assert missing.status_code == 422 and "Ehrungen" in missing.text


def test_the_user_assigns_names(club: Env) -> None:
    """A chosen target is used and remembered, ``skip`` too; an instrument is never created."""
    book = periods(
        ("12", "Status", "Aktives Mitglied", "01.01.2000", None),
        ("12", "Bereich", "Ehemalige", "01.01.2000", None),
        ("12", "Instrument", "Zauberhorn", None, None),
    )
    active = str(club.value(ValueKind.STATUS, "Aktiv").id)
    names = [
        {"kind": "status", "source": "Aktives Mitglied", "target": active},
        {"kind": "area", "source": "Ehemalige", "target": "skip"},
        {"kind": "instrument", "source": "Zauberhorn", "target": "new"},
    ]
    report = run(club, "apply", book, names=names)
    assert report["outcome"]["entries"] == 1 and report["outcome"]["names"] == 0
    assert str(club.db.scalars(select(RegisterStatusPeriod)).one().value_id) == active
    again = run(club, "analyze", book)
    assert {name["source"]: name["target"] for name in again["names"]} == {
        "Aktives Mitglied": active,
        "Ehemalige": "skip",
        "Zauberhorn": "",
    }


def test_a_name_left_out_before_can_be_created_later(club: Env) -> None:
    """The later choice replaces the remembered ``skip``."""
    book = periods(("12", "Bereich", "Ehemalige", "01.01.2000", None))
    name = {"kind": "area", "source": "Ehemalige"}
    run(club, "apply", book, names=[{**name, "target": "skip"}])
    report = run(club, "apply", book, names=[{**name, "target": "new"}])
    assert report["outcome"]["names"] == 1
    assert run(club, "analyze", book)["names"][0]["target"] not in ("", "new", "skip")


def test_fees_need_a_first_day(club: Env) -> None:
    """Without one nothing is charged; the answer says what is missing."""
    fees_only = {"Beiträge": BOOK["Beiträge"]}
    assert reasons(run(club, "analyze", fees_only)) == ["Wähle, ab wann die Beiträge gelten."]
    assert run(club, "analyze", fees_only, fees_from="2027-01-01")["importable"] == 1


def test_without_the_right_no_fees_and_no_bank_data(club: Env, settings: Settings) -> None:
    """The sheets are dropped before anything is planned or a page is built."""
    club.give("mitglieder")
    report = run(club, "apply", BOOK, fees_from="2027-01-01")
    assert not {"fee", "bank"} & {kind for kind, _action in entries(report)}
    assert "Recht „Beiträge“" in " ".join(report["notices"])
    assert total(club, RegisterBankAccount) == total(club, RegisterPersonFee) == 0
    sign_in(club, settings)
    page = upload(club, BOOK)
    assert page.status_code == 200
    assert IBAN not in page.text and "Erwachsene" not in page.text


def test_bank_data_wait_for_the_key(club: Env, settings: Settings) -> None:
    """Without the key they are left out and everything else is written."""
    settings.data_encryption_key = SecretStr("")
    report = run(club, "apply", BOOK)
    assert "DATA_ENCRYPTION_KEY" in " ".join(reasons(report))
    assert report["outcome"]["problems"] == []
    assert total(club, RegisterBankAccount) == 0 and total(club, RegisterPersonHonour) == 1


@pytest.mark.parametrize(("months", "expired"), [(None, True), (40, True), (12, False)])
def test_the_last_collection_keeps_an_old_mandate_alive(
    club: Env, months: int | None, expired: bool
) -> None:
    """A mandate of 2014 has expired unless something was collected within 36 months."""
    used = add_months(today(), -months) if months else None
    row = [*BOOK["Bankdaten"][1][:-1], used]
    report = run(club, "apply", {"Bankdaten": [BANK_HEAD, row]})
    assert ("verfallen" in report["people"][0]["entries"][0]["text"]) is expired
    bank = club.db.scalars(select(RegisterBankAccount)).one()
    assert (mandate_state(bank) == MandateState.EXPIRED) is expired


def test_apply_refuses_what_nobody_has_seen(club: Env) -> None:
    """A card index that has changed since the check answers 409 and stays as it is."""
    book = periods(("12", "Status", "Aktiv", "01.01.2000", None))
    seen = run(club, "analyze", book)["digest"]
    run(club, "apply", periods(("12", "Status", "Aktiv", "01.01.2000", None)))
    refused = send(club, "apply", book, checked=seen)
    assert refused.status_code == 409 and total(club, RegisterStatusPeriod) == 1


def test_only_who_may_import(club: Env) -> None:
    """Without the rights of the import both steps are refused."""
    club.give(None)
    for step in ("analyze", "apply"):
        assert send(club, step, BOOK).status_code == 403


def upload(env: Env, book: Book) -> httpx2.Response:
    """Uploads a workbook on the page.

    :param env: The test world, signed in.
    :param book: Rows by sheet.
    :return: The answer.
    """
    return env.client.post(PAGE, files=[("history", ("geschichte.xlsx", workbook(book), XLSX))])


def fields_of(html: str) -> dict[str, str]:
    """Reads the fields of the review page as a browser submits them, the day of the fees too.

    :param html: Page body.
    :return: Value by field.
    """
    fields = form_of(html, "/check")
    if day := re.search(r'type="date"[^>]*name="fees_from" value="([^"]*)"', html):
        fields["fees_from"] = day[1]
    return fields


def test_from_the_upload_to_the_card_index(club: Env, settings: Settings) -> None:
    """The page asks for a day for the fees, shows the report and writes exactly that."""
    sign_in(club, settings)
    start = club.client.get("/g/beispiel/register/import")
    assert f'action="{PAGE}"' in start.text and 'name="history"' in start.text

    review = upload(club, BOOK)
    assert review.status_code == 200, review.text
    assert total(club, RegisterStatusPeriod) == 0
    fields = fields_of(review.text)
    # Nothing is charged for this year or earlier unless the user says so
    assert fields["fees_from"] == f"{today().year + 1}-01-01"
    checked = club.client.post(f"{PAGE}/check", data=fields)
    assert fields_of(checked.text)["checked"] == fields["checked"]

    done = club.client.post(f"{PAGE}/confirm", data=fields, follow_redirects=False)
    assert done.status_code == 303, done.text
    assert total(club, RegisterStatusPeriod) == 3 and total(club, RegisterBankAccount) == 1
    assert "bei 2 Personen" in club.client.get(done.headers["location"]).text

    again = fields_of(upload(club, BOOK).text)
    twice = club.client.post(f"{PAGE}/confirm", data=again)
    assert twice.status_code == 400 and "Es gibt nichts zu übernehmen." in twice.text


def test_a_choice_changed_at_the_last_moment_is_shown_first(club: Env, settings: Settings) -> None:
    """Confirming writes only what the page has shown."""
    sign_in(club, settings)
    fields = fields_of(upload(club, {"Beiträge": BOOK["Beiträge"]}).text)
    changed = {**fields, "fees_from": "2030-01-01"}
    answer = club.client.post(f"{PAGE}/confirm", data=changed)
    assert answer.status_code == 400 and "noch einmal" in answer.text
    assert total(club, RegisterPersonFee) == 0


def test_a_broken_file_stands_at_its_own_field(club: Env, settings: Settings) -> None:
    """The message belongs to the workbook, not to the lists next to it."""
    sign_in(club, settings)
    answer = upload(club, {"Fotos": [["x"], ["y"]]})
    assert answer.status_code == 400 and 'id="history-error"' in answer.text
    broken = club.client.post(f"{PAGE}/check", data={"sheets": "kein JSON"})
    assert broken.status_code == 400


def test_a_large_history_reaches_the_next_step(
    club: Env, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its text is longer than a form field may be (#1384); what does not fit is refused at once."""
    sign_in(club, settings)
    text = large_csv(
        ["Mitgliedsnummer", "Art", "Wert", "Von"], ["12", "Status", "Aktiv", "01.09.1998"]
    )
    book = {"Zeiträume": [line.split(";") for line in text.splitlines()]}
    review = upload(club, book)
    checked = club.client.post(f"{PAGE}/check", data=fields_of(review.text))
    assert checked.status_code == 200, checked.text
    assert fields_of(checked.text)["sheets"] == fields_of(review.text)["sheets"]

    monkeypatch.setattr(table_import, "MAX_PACKED", 20)
    refused = upload(club, BOOK)
    assert refused.status_code == 400 and 'id="history-error"' in refused.text
    assert "Teile sie in mehrere Dateien auf" in refused.text
