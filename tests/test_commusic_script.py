# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the converter for the database of Commusic (#1378).

``scripts/commusic.py`` runs on made-up tables instead of an Access file: its library is only
installed on the computer of a club. The last test sends the files through the real import, so
script and import keep speaking the same language. All people and accounts are invented.
"""

# ruff: noqa: F811
import importlib.util
import io
import json
import stat
import sys
import zipfile
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import openpyxl
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from tests.accounting_helpers import Books
from tests.factories import make_user
from tests.test_buchhaltung_setup_pages import books  # noqa: F401
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti import data_crypto
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import (
    AccountingEntry,
    RegisterBankAccount,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
)
from tutti.modules.buchhaltung.annual_report import annual_report
from tutti.modules.buchhaltung.books_import.planning import BooksOptions, analyze
from tutti.modules.buchhaltung.books_import.reading import read_file
from tutti.modules.buchhaltung.books_import.writing import apply_books
from tutti.modules.buchhaltung.years import list_years

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "commusic.py"
TODAY = date(2026, 12, 28)
IBAN = "DE89 3704 0044 0532 0130 00"
JPEG = b"\xff\xd8\xff\xe0 no real photo"
Tables = dict[str, list[dict[str, Any]]]


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Loads the script, which is no part of the package.

    :return: The module.
    """
    spec = importlib.util.spec_from_file_location("commusic", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses look their module up
    sys.modules["commusic"] = module
    spec.loader.exec_module(module)
    return module


def person(number: int, last_name: str, first_name: str, **more: Any) -> dict[str, Any]:
    """Builds a row of ``COMPersonen``.

    :param number: Number of the person.
    :param last_name: Last name.
    :param first_name: First name.
    :param more: Further columns; ``_`` stands for a space.
    :return: The row.
    """
    row = {"Nummer": number, "Name": last_name, "Vorname": first_name, "Geschlecht (Nr)": 1}
    return row | {name.replace("_", " "): value for name, value in more.items()}


def status(number: int, kind: int, since: str | None, until: str | None = None) -> dict[str, Any]:
    """Builds a row of ``COMPStatus``.

    :param number: Number of the person.
    :param kind: Number of the status.
    :param since: First day.
    :param until: Last day.
    :return: The row.
    """
    return {
        "Person (Nr)": number,
        "Status (Nr)": kind,
        "Von": since and f"{since} 00:00:00",
        "Bis": until and f"{until} 00:00:00",
        "Ehrungsanspruch (Nr)": -1,
    }


@pytest.fixture
def tables() -> Tables:
    """Makes up a club: Anna is a member, Otto has left, Berta has died.

    :return: The tables.
    """
    bank = {"IBAN": IBAN, "BIC": "COBADEFFXXX", "Zahlungsart (Nr)": 5, "Mandatsreferenz": "M 1"}
    address = {"Straße/Postfach": "Musterweg 1", "PLZ": "12345", "Ort": "Beispielstadt"}
    return {
        "COMPersonen": [
            person(1, "Beispiel", "Anna", Geburtsdatum="1980-05-04 00:00:00", Bild=JPEG)
            | {**bank, **address, "Mandat Datum": "2014-11-03", "Familienstand (Nr)": 2}
            | {"Memo": "=Erste Zeile\r\n" + "Wort " * 150},
            person(2, "Früher", "Otto") | bank | address,
            person(3, "Muster", "Berta") | bank | {"Verstorben am": "2010-06-15 00:00:00"},
        ],
        "COMStatus": [
            {"Nummer": 1, "Status": "Aktives Mitglied"},
            {"Nummer": 2, "Status": "Förderndes Mitglied"},
        ],
        "COMPStatus": [
            status(1, 1, "1995-01-01"),
            status(2, 1, "1970-01-01", "1999-12-31"),
            status(3, 2, "1960-01-01"),
        ],
        "COMBereiche": [{"Nummer": 7, "Bereich": "Jugendkapelle"}],
        "COMPBereiche": [
            {"Person (Nr)": 2, "Bereich (Nr)": 7, "Von": None, "Bis": "2001-03-31 00:00:00"}
        ],
        "COMFamilienstände": [{"Nummer": 2, "Familienstand": "verheiratet"}],
        "COMBesetzung": [{"Nummer": 4, "Instrument": "Trompete"}],
        "COMPInstrumente": [{"Person (Nr)": 1, "Rangfolge": 1, "Instrument (Nr)": 4}],
        "COMPTelefone": [
            {"Person (Nr)": 1, "Anschluss (Nr)": 7, "Telefon": "0151 000000"},
            {"Person (Nr)": 1, "Anschluss (Nr)": 9, "Telefon": "anna@example.org"},
            {"Person (Nr)": 2, "Anschluss (Nr)": 1, "Telefon": "07000 1"},
        ],
        "COMEhrungen": [{"Nummer": 5, "Ehrung": "Vereinsnadel Bronze"}],
        "COMPEhrungen": [
            {"Person (Nr)": 2, "Ehrung (Nr)": 5, "Datum": "1995-05-01", "Bemerkung": "Ball"}
        ],
        "COMElternKind": [{"Elternteil (Nr)": 2, "Kind (Nr)": 1}],
        "COMBeiträge": [
            {"Nummer": 1, "Beitrag": 0, "Bezeichnung": "Aktives Mitglied "},
            {"Nummer": 3, "Beitrag": 250000, "Bezeichnung": "Förderndes Mitglied"},
        ],
        "COMPBeiträge": [
            {"Person (Nr)": 1, "Beitrag (Nr)": 1},
            {"Person (Nr)": 1, "Beitrag (Nr)": 3},
            {"Person (Nr)": 2, "Beitrag (Nr)": 3},
        ],
    }


def convert(script: ModuleType, tables: Tables, last_collection: date | None = None) -> Any:
    """Converts the tables.

    :param script: The script.
    :param tables: The database.
    :param last_collection: Day of the last direct debit.
    :return: The rows of the files.
    """
    return script.Members(tables, today=TODAY, last_collection=last_collection).convert()


def of(result: Any, sheet: str, number: int) -> list[list[Any]]:
    """Reads the rows of a person without number and names.

    :param result: The result.
    :param sheet: Sheet of the history.
    :param number: Member number.
    :return: The cells.
    """
    return [row[3:] for row in result.history[sheet] if row[0] == str(number)]


def hints(result: Any) -> str:
    """Reads the hints of the check list.

    :param result: The result.
    :return: The texts.
    """
    return "\n".join(row[3] for row in result.checks)


def test_a_member_comes_with_everything(script: ModuleType, tables: Tables) -> None:
    """Contacts, fees and the mandate belong to who is a member today."""
    result = convert(script, tables, date(2026, 3, 1))
    assert result.people[0][:5] == ["1", "Frau", "Anna", "Beispiel", ""]
    assert result.people[0][5] == date(1980, 5, 4) and "Musterweg 1" in result.people[0]
    assert [row[3:] for row in result.contacts] == [
        ["", "0151 000000", "", ""],
        ["", "", "", "anna@example.org"],
    ]
    assert of(result, "Zeiträume", 1) == [
        ["Status", "Aktiv", date(1995, 1, 1), None, "ja", ""],
        ["Instrument", "Trompete", None, None, "", ""],
    ]
    # A kind without an amount is no fee
    assert of(result, "Beiträge", 1) == [["Förderndes Mitglied", "25,00", None, None]]
    assert of(result, "Bankdaten", 1) == [
        [
            "Lastschrift",
            IBAN.replace(" ", ""),
            "COBADEFFXXX",
            "",
            "M 1",
            date(2014, 11, 3),
            date(2026, 3, 1),
        ]
    ]
    assert result.history["Beziehungen"] == [["1", "Beispiel", "Anna", "Elternteil", "2"]]
    notes = [row[2] for row in of(result, "Angaben", 1)]
    assert len(notes) > 1 and all(len(note) <= script.MAX_CELL for note in notes)
    assert " ".join(notes).split() == tables["COMPersonen"][0]["Memo"].split()
    assert result.photos == {1: JPEG} and result.checks == []


def test_the_stored_use_of_a_mandate_goes_before_the_given_day(
    script: ModuleType, tables: Tables
) -> None:
    """The field of a person counts, the option only for who has none (#1401)."""
    anna = tables["COMPersonen"][0]
    given = date(2026, 3, 1)

    def used(stored: str | None, last_collection: date | None) -> Any:
        anna["Mandat letzte Benutzung"] = stored
        return of(convert(script, tables, last_collection), "Bankdaten", 1)[0][-1]

    assert used("2025-04-15 00:00:00", given) == used("2025-04-15", None) == date(2025, 4, 15)
    assert used(None, given) == used("1899-12-30 00:00:00", given) == given
    # A day before the signature belongs to an earlier mandate
    assert used("2012-04-15", given) is None
    # A typing mistake would keep the mandate alive for years
    assert used("2062-04-15", given) == given and used("2062-04-15", None) is None
    assert "in der Zukunft" in hints(convert(script, tables))
    anna["Zahlungsart (Nr)"] = 1
    assert used("2025-04-15", given) is None


def test_former_and_deceased_come_without_contacts(script: ModuleType, tables: Tables) -> None:
    """Their history and honours stay, the leaving begins on the day after the last end."""
    result = convert(script, tables)
    for row in result.people[1:]:
        assert not any(row[7:11])
    assert {row[0] for row in result.contacts} == {"1"}
    for sheet in ("Beiträge", "Bankdaten"):
        assert {row[0] for row in result.history[sheet]} == {"1"}
    assert of(result, "Zeiträume", 2)[-1][:4] == ["Status", "Ausgetreten", date(2001, 4, 1), None]
    assert of(result, "Ehrungen", 2) == [
        ["Vereinsnadel Bronze", date(1995, 5, 1), "Verein", "Ball"]
    ]
    assert [row[1:4] for row in of(result, "Zeiträume", 3)] == [
        ["Passiv/Fördernd", date(1960, 1, 1), date(2010, 6, 14)],
        ["Verstorben", date(2010, 6, 15), None],
    ]
    assert result.counts == {"Mitglieder": 1, "Ehemalige": 1, "Verstorbene": 1}


def test_what_it_cannot_decide_is_listed(script: ModuleType, tables: Tables) -> None:
    """Odd days and accounts are left out and named, an open area keeps a leaving away."""
    anna, otto, _berta = tables["COMPersonen"]
    # The day with the number 1980, somebody has typed a year only
    anna |= {"Geburtsdatum": "1905-06-02 00:00:00", "IBAN": "DE00 1234"}
    otto["Geburtsdatum"] = "(Invalid Date)"
    tables["COMPBereiche"][0]["Bis"] = None
    tables["COMPersonen"].append({**person(4, "beispiel", "Anna"), "Geburtsdatum": "1905-06-02"})
    tables["COMPersonen"][3]["Geburtsdatum"] = anna["Geburtsdatum"]
    result = convert(script, tables)
    assert result.people[0][5] is None and result.people[1][5] is None
    # How a member pays stays, account and mandate do not
    assert of(result, "Bankdaten", 1) == [["Lastschrift", "", "", "", "", None, None]]
    assert "Ausgetreten" not in str(of(result, "Zeiträume", 2))
    found = hints(result)
    for text in (
        "nur das Jahr 1980",
        "Geburtsdatum: kein gültiges Datum",
        "IBAN ist ungültig",
        "noch offen: Bereich Jugendkapelle",
        "wie Nummer 1",
        "Weder Status noch Bereich",
    ):
        assert text in found


def test_a_period_without_its_end_does_not_run(script: ModuleType, tables: Tables) -> None:
    """An end that cannot be read must not turn somebody into a member again."""
    tables["COMPStatus"][1]["Bis"] = "(Invalid Date)"
    result = convert(script, tables)
    assert result.counts["Ehemalige"] == 1
    assert "das Ende fehlt" in hints(result)
    # The area ended in 2001, but the status may have lasted longer
    assert "Ausgetreten" not in str(of(result, "Zeiträume", 2))
    assert "der Tag des Austritts ist offen" in hints(result)


@pytest.mark.parametrize("day", ["(Invalid Date)", "1905-07-02 00:00:00"])
def test_a_death_on_an_unknown_day_makes_no_member(
    script: ModuleType, tables: Tables, day: str
) -> None:
    """Neither contacts nor a running status are left, what is missing stands in the check list."""
    tables["COMPersonen"][2]["Verstorben am"] = day
    result = convert(script, tables)
    assert result.counts == {"Mitglieder": 1, "Ehemalige": 1, "Verstorbene": 1}
    assert of(result, "Zeiträume", 3) == of(result, "Bankdaten", 3) == []
    assert "nicht übernommen wurden: Status Passiv/Fördernd seit 01.01.1960" in hints(result)


def test_day_zero_of_access_is_no_day(script: ModuleType, tables: Tables) -> None:
    """Access writes it into an empty field."""
    tables["COMPersonen"][0]["Verstorben am"] = "1899-12-30 00:00:00"
    result = convert(script, tables)
    assert result.counts["Mitglieder"] == 1 and result.checks == []


def test_a_running_status_of_the_left_is_no_membership(script: ModuleType, tables: Tables) -> None:
    """A club may have a status of its own for who has left; its day counts."""
    tables["COMStatus"].append({"Nummer": 9, "Status": "Ausgetreten"})
    tables["COMPStatus"].append(status(2, 9, "2003-01-01"))
    result = convert(script, tables)
    assert result.counts["Ehemalige"] == 1 and of(result, "Bankdaten", 2) == []
    left = [row for row in of(result, "Zeiträume", 2) if row[1] == "Ausgetreten"]
    assert [row[2] for row in left] == [date(2003, 1, 1)]


@pytest.mark.parametrize("day", ["(Invalid Date)", "1905-07-19 00:00:00"])
def test_a_fee_with_an_unknown_end_stays_out(script: ModuleType, tables: Tables, day: str) -> None:
    """Without its end it would be charged for ever."""
    tables["COMPBeiträge"][1]["endet am"] = day
    result = convert(script, tables)
    assert result.history["Beiträge"] == []
    assert "Beitrag Förderndes Mitglied: das Ende fehlt" in hints(result)


def test_what_is_left_out_is_named(script: ModuleType, tables: Tables) -> None:
    """Nothing gets lost without a word."""
    anna, otto, _berta = tables["COMPersonen"]
    anna |= {"IBAN": "", "Zahlungsart (Nr)": 4}
    otto["Memo"] = "Neue Nummer 07000 123456"
    tables["COMPTelefone"].append({"Person (Nr)": 1, "Anschluss (Nr)": 77, "Telefon": "Funk 3"})
    tables["COMPInstrumente"].append({"Person (Nr)": 1, "Instrument (Nr)": 99})
    tables["COMPInstrumente"][0]["Bemerkung"] = "lang " * 80
    tables["COMPQualifikationen"] = [
        {"Person (Nr)": 1, "Qualifikation (Nr)": 5},
        {"Person (Nr)": 1, "Qualifikation (Nr)": 999},
    ]
    tables["COMElternKind"].append({"Elternteil (Nr)": 88, "Kind (Nr)": 1})
    tables["COMPStatus"][0]["Ehrungsanspruch (Nr)"] = None
    result = convert(script, tables)
    found = hints(result)
    for text in (
        "Kontakt unbekannter Art, bleibt weg: Funk 3",
        "Unbekannte Zahlungsart",
        "Mandat ohne IBAN",
        "Instrument ohne Namen",
        "Qualifikation ohne Namen",
        "die andere Person gibt es nicht",
        "vielleicht Kontakt- oder Bankdaten",
    ):
        assert found.count(text) == 1, text
    assert "Trompete: lang lang" in str(of(result, "Angaben", 1))
    # Tutti asks the kind of the status whether the years count
    assert of(result, "Zeiträume", 1)[0][4] == ""


def test_a_damaged_table_stops_the_script(script: ModuleType) -> None:
    """A missing value would move the names to the numbers of other people."""
    assert script.rows_of("T", {"a": [1, 2], "b": [3, 4]}) == [{"a": 1, "b": 3}, {"a": 2, "b": 4}]
    assert script.rows_of("T", {}) == []
    with pytest.raises(script.CommusicError, match="beschädigt"):
        script.rows_of("T", {"a": [1, 2], "b": [3]})


def test_too_many_rows_are_announced(script: ModuleType) -> None:
    """Tutti would refuse the file, the script says so before."""
    result = script.Result()
    result.history["Zeiträume"] = [[]] * 2001
    lines = [line for line in script.summary(result) if line.startswith("Achtung")]
    assert len(lines) == 1 and "Ein Blatt in geschichte.xlsx hat 2001" in lines[0]


@pytest.mark.parametrize("size", [499, 500, 501, 1300])
def test_a_long_note_keeps_every_word(script: ModuleType, size: int) -> None:
    """The cells are short enough and nothing gets lost, without a space either."""
    for text in ("x" * size, "Wort " * (size // 5), "Zeile eins\n" * (size // 11)):
        cells = list(script.pieces(text))
        assert all(0 < len(cell) <= 500 for cell in cells)
        assert "".join("".join(cells).split()) == "".join(text.split())


def run(script: ModuleType, tables: Tables, folder: Path, *arguments: str) -> int:
    """Runs the script like the command line, with the tables instead of a database.

    :param script: The script.
    :param tables: The database.
    :param folder: Folder of the test.
    :param arguments: Further arguments.
    :return: Exit code.
    """
    source = folder / "Datenbank.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("Verein001.mdb", b"made up")

    def read(path: Path, names: Iterable[str]) -> Tables:
        assert path.read_bytes() == b"made up"
        return {name: tables.get(name, []) for name in names}

    return script.main([str(source), "--ziel", str(folder / "ziel"), *arguments], read)


def test_the_files_are_private_and_the_output_names_nobody(
    script: ModuleType, tables: Tables, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the user may read them, a second run replaces them, a formula stays a text."""
    tables["COMPersonen"][1]["Geburtsdatum"] = "(Invalid Date)"
    assert run(script, tables, tmp_path) == run(script, tables, tmp_path) == 0
    folder = tmp_path / "ziel"
    names = {path.name for path in folder.iterdir()}
    assert names == {"mitglieder.xlsx", "geschichte.xlsx", "fotos.zip", "pruefen.xlsx"}
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()} == {0o600}
    # Without photos and doubts nothing of the last run stays behind
    bare = {**tables, "COMPersonen": [{**tables["COMPersonen"][0], "Bild": None}]}
    bare |= {name: [] for name in ("COMPStatus", "COMPBeiträge", "COMElternKind")}
    bare["COMPStatus"] = [status(1, 1, "1995-01-01")]
    again = tmp_path / "zweiter"
    again.mkdir()
    assert run(script, tables, again) == run(script, bare, again) == 0
    assert {path.name for path in (again / "ziel").iterdir()} == {
        "mitglieder.xlsx",
        "geschichte.xlsx",
    }
    output = capsys.readouterr().out
    assert "Mitglieder: 1" in output
    assert not any(name in output for name in ("Anna", "Beispiel", "Otto", "Früher", "Berta"))
    book = openpyxl.load_workbook(folder / "geschichte.xlsx")
    assert str(book["Angaben"]["F2"].value).startswith("=Erste") is True
    assert book["Angaben"]["F2"].data_type == "s"
    assert zipfile.ZipFile(folder / "fotos.zip").namelist() == ["1.jpg"]


def test_wrong_arguments_are_explained(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing file, a ZIP file without a database and a day in the future."""
    target = ["--ziel", str(tmp_path / "ziel")]
    assert script.main([str(tmp_path / "fehlt.mdb"), *target]) == 1
    empty = tmp_path / "leer.zip"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("lies mich.txt", "nichts")
    assert script.main([str(empty), *target]) == 1
    errors = capsys.readouterr().err
    assert "gibt es nicht" in errors and "0 .mdb-Dateien" in errors
    later = (date.today() + timedelta(days=2)).isoformat()
    with pytest.raises(SystemExit):
        script.main([str(empty), *target, "--letzter-einzug", later])


def test_tutti_imports_the_files(
    script: ModuleType, tables: Tables, tmp_path: Path, env: Env, settings: Settings
) -> None:
    """Both workbooks go through the import without a question, twice they change nothing."""
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    env.give(BOARD_KEY)
    assert run(script, tables, tmp_path, "--letzter-einzug", "2026-03-01") == 0

    def send(step: str, name: str, **options: Any) -> dict[str, Any]:
        response = env.client.post(
            f"/api/v1/g/beispiel/register/import/{step}",
            files=[("files", (name, io.BytesIO((tmp_path / "ziel" / name).read_bytes())))],
            data={"options": json.dumps(options)} if options else {},
            headers=env.headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    people = send("apply", "mitglieder.xlsx")
    assert people["outcome"]["created"] == 3 and people["outcome"]["problems"] == []
    history = send("history/apply", "geschichte.xlsx", fees_from="2027-01-01")
    assert history["dropped"] == [] and history["notices"] == []
    assert history["outcome"]["problems"] == []
    assert [e for p in history["people"] for e in p["entries"] if e["action"] == "skip"] == []
    again = send("history/analyze", "geschichte.xlsx", fees_from="2027-01-01")
    assert again["importable"] == 0

    env.db.expire_all()
    anna, otto = (
        env.db.scalars(select(RegisterPerson).where(RegisterPerson.member_number == number)).one()
        for number in ("1", "2")
    )
    assert anna.memo.startswith("=Erste Zeile") and anna.city == "Beispielstadt"
    assert otto.city in (None, "")
    names = env.db.scalars(
        select(RegisterValue.name)
        .join(RegisterStatusPeriod, RegisterStatusPeriod.value_id == RegisterValue.id)
        .where(RegisterStatusPeriod.person_id == otto.id)
        .order_by(RegisterStatusPeriod.valid_from)
    ).all()
    assert names == ["Aktiv", "Ausgetreten"]
    bank = env.db.scalars(select(RegisterBankAccount)).one()
    assert (bank.person_id, bank.mandate_reference) == (anna.id, "M1")
    assert bank.mandate_last_used == date(2026, 3, 1)


# ---- the books ---------------------------------------------------------------------------------


def account(
    client: int, number: int, kind: int, name: str, opening: str = "0", closing: str = "0"
) -> dict[str, Any]:
    """Builds a row of ``COMBuKontenrahmen``.

    :param client: Number of the year.
    :param number: Number of the account.
    :param kind: Kind in Commusic, 1 for an asset, 3 for income, 4 for expenses, 5 for openings.
    :param name: Its name.
    :param opening: Opening balance in euros.
    :param closing: Closing balance in euros.
    :return: The row.
    """
    return {
        "Mandant (Nr)": client,
        "Nummer": number,
        "Art (Nr)": kind,
        "Bereich (Nr)": {3: 1, 4: 3}.get(kind, 0),
        "Bezeichnung": name,
        "Eröffnungssaldo": int(Decimal(opening) * 10_000),
        "Saldo": int(Decimal(closing) * 10_000),
    }


def document(
    client: int, number: int, day: str, money: int, *lines: tuple[int, str], **more: Any
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Builds a document with its lines.

    :param client: Number of the year.
    :param number: Number of the document.
    :param day: Its day.
    :param money: Account it starts from.
    :param lines: Account and amount in euros.
    :param more: Further columns of every line.
    :return: Row of ``COMBuBuchungen`` and rows of ``COMBuSplittungen``.
    """
    return (
        {
            "Mandant (Nr)": client,
            "Nummer": number,
            "von Konto (Nr)": money,
            "Datum": f"{day} 00:00:00",
            "Buchungstext": f"Text {number}",
        },
        [
            {
                "Mandant (Nr)": client,
                "Beleg (Nr)": number,
                "Zeile im Beleg": index,
                "an Konto (Nr)": other,
                "Bruttobetrag": int(Decimal(amount) * 10_000),
                "Steuersatz": 0.0,
            }
            | more
            for index, (other, amount) in enumerate(lines, start=1)
        ],
    )


def ledger(
    years: list[dict[str, Any]],
    accounts: list[dict[str, Any]],
    documents: list[tuple[dict[str, Any], list[dict[str, Any]]]],
) -> Tables:
    """Puts the tables of the books together.

    :param years: Rows of ``COMBuMandanten``.
    :param accounts: Rows of ``COMBuKontenrahmen``.
    :param documents: What ``document`` returns.
    :return: The tables.
    """
    return {
        "COMBuMandanten": years,
        "COMBuKontenrahmen": accounts,
        "COMBuBuchungen": [head for head, _lines in documents],
        "COMBuSplittungen": [line for _head, lines in documents for line in lines],
        "COMBuVeranstaltungen": [
            {"Mandant (Nr)": 1, "Nummer": 0, "Veranstaltung": "Keine"},
            {"Mandant (Nr)": 1, "Nummer": 2, "Veranstaltung": "Sommerfest"},
        ],
    }


@pytest.fixture
def book_tables() -> Tables:
    """Makes up the books: a club with two years under two names and a second club.

    :return: The tables.
    """
    return ledger(
        [
            # The year of the first client is wrong, its documents say 2023
            {"Nummer": 1, "Jahr": 2025, "Mandant": "MV Beispielstadt"},
            {"Nummer": 2, "Jahr": 2024, "Mandant": "Stadtkapelle Beispielstadt "},
            {"Nummer": 3, "Jahr": 2024, "Mandant": "Förderverein Ä & Ö"},
        ],
        [
            account(1, 1000, 1, "Barkasse", "0", "0"),
            account(1, 1200, 1, "Giro Sparkasse", "0", "1030"),
            account(1, 3100, 3, "Beiträge"),
            account(1, 4010, 4, "Noten"),
            account(1, 9100, 5, "Eröffnung"),
            account(1, 500, 1, "Verstärker", "300", "300"),
            account(2, 1000, 1, "Tagesgeld", "0", "10"),
            account(2, 1200, 1, "Giro Sparkasse", "1030", "1020"),
            account(3, 1200, 1, "Vereinskonto", "7", "12"),
            account(3, 3100, 3, "Spenden"),
        ],
        [
            document(1, 1, "2023-01-01", 1200, (9100, "1000")),
            document(1, 2, "2023-02-01", 1200, (3100, "100")),
            document(
                1,
                3,
                "2023-03-01",
                1200,
                (4010, "-20"),
                (4010, "-20"),
                **{"Veranstaltung (Nr)": 2, "Steuersatz": 7.0, "Bereich (Nr)": 4},
            ),
            document(1, 4, "2023-04-01", 1200, (1000, "-50")),
            document(1, 5, "2023-05-01", 1000, (4010, "-50")),
            # Income first: the amount is what the income grows by
            document(1, 6, "2023-06-01", 3100, (1200, "20")),
            document(2, 1, "2024-01-05", 1000, (1200, "10")),
            document(3, 1, "2024-01-06", 1200, (3100, "5")),
        ],
    )


def test_the_books_come_by_club_and_year(script: ModuleType, book_tables: Tables) -> None:
    """Years are joined by their balances, signs and accounts follow the money."""
    club, other = script.Books(book_tables).convert()
    assert (club.name, other.name) == ("Stadtkapelle Beispielstadt", "Förderverein Ä & Ö")
    assert list(club.entries) == [2023, 2024]
    # An empty account that goes on under another name is another account
    assert club.money == {
        "1000": ("Barkasse", "Kasse"),
        "1200": ("Giro Sparkasse", "Bank"),
        "1000-2": ("Tagesgeld", "Bank"),
    }
    assert club.ledgers == {
        "3100": ("Beiträge", "Einnahme", "Ideell"),
        "4010": ("Noten", "Ausgabe", "Zweckbetrieb"),
    }
    # The booked opening balance is one, no movement
    assert club.balances == [
        [2023, "1000", 0, 0],
        [2023, "1200", 1000, 1030],
        [2024, "1000-2", 0, 10],
        [2024, "1200", 1030, 1020],
    ]
    fair = ["Wirtschaftlicher Geschäftsbetrieb", 7.0, "Sommerfest", "Text 3", ""]
    assert club.entries[2023] == [
        ["2", date(2023, 2, 1), "1200", 100, "3100", "", "", "", "", "Text 2", ""],
        ["3", date(2023, 3, 1), "1200", -20, "4010", "", *fair],
        ["3", date(2023, 3, 1), "1200", -20, "4010", "", *fair],
        ["4", date(2023, 4, 1), "1200", -50, "", "1000", "", "", "", "Text 4", ""],
        ["5", date(2023, 5, 1), "1000", -50, "4010", "", "", "", "", "Text 5", ""],
        ["6", date(2023, 6, 1), "1200", 20, "3100", "", "", "", "", "Text 6", ""],
    ]
    assert club.checks == [
        [
            club.name,
            2023,
            "Konto 500",
            "„Verstärker“ hat einen Bestand, aber keine Buchung, und bleibt weg",
        ]
    ]
    assert other.balances == [[2024, "1200", 7, 12]] and other.checks == []


def test_only_the_later_years_when_asked(script: ModuleType, book_tables: Tables) -> None:
    """The first year that is left starts with its stored balance."""
    clubs = script.Books(book_tables, since=2024).convert()
    assert [list(club.entries) for club in clubs] == [[2024], [2024]]
    assert clubs[0].balances[1] == [2024, "1200", 1030, 1020]


def test_what_is_wrong_in_the_books_is_listed(script: ModuleType) -> None:
    """Nothing is left out without a word."""
    broken = [
        document(1, 1, "2023-02-01", 1200, (3100, "100")),
        document(1, 2, "2023-02-02", 1200),
        document(1, 3, "2023-02-03", 3100, (3100, "5")),
        document(1, 4, "2023-02-04", 1200, (7777, "5")),
        document(1, 5, "2022-02-04", 1200, (3100, "1")),
        document(1, 6, "2023-02-05", 1200, (3100, "1")),
    ]
    broken[-1][0]["Datum"] = "(Invalid Date)"
    chart = [account(1, 1200, 1, "Bank", "10", "1500"), account(1, 3100, 3, "Beiträge")]
    tables = ledger([{"Nummer": 1}, {"Nummer": 2}], chart, broken)
    (club,) = script.Books(tables).convert()
    assert club.name == "Verein"
    assert [(row[2], row[3]) for row in club.checks] == [
        ("Beleg 2", "Der Beleg hat keine Zeile und bleibt weg"),
        ("Beleg 3", "Konto 3100 an 3100: keine Buchung in Tutti, bleibt weg"),
        ("Beleg 4", "Konto 1200 an 7777: keine Buchung in Tutti, bleibt weg"),
        ("Beleg 5", "Das Datum liegt im Jahr 2022"),
        ("Beleg 6", "Das Datum ist nicht lesbar, der Beleg bleibt weg"),
        (
            "Konto 1200",
            "Anfangsbestand und Buchungen ergeben 111,00 €, der Endbestand ist 1.500,00 €",
        ),
    ]


def test_a_long_text_is_shortened_and_listed(script: ModuleType) -> None:
    """Tutti would refuse the whole workbook for one text that is too long."""
    long = document(1, 1, "2023-02-01", 1200, (3100, "100"))
    long[0].update({"interner Vermerk": "Wort " * 60, "Buchungstext": "x" * 600})
    chart = [account(1, 1200, 1, "Bank", "0", "100"), account(1, 3100, 3, "Beiträge")]
    (club,) = script.Books(ledger([{"Nummer": 1}], chart, [long])).convert()
    text, remark = club.entries[2023][0][-2:]
    assert (len(text), len(remark)) == (499, 200)
    assert text.endswith("…") and remark.endswith("…")
    hints = [row[3] for row in club.checks]
    assert hints[0].startswith("Bemerkung auf 200 Zeichen gekürzt, vollständig: Wort")
    assert hints[1] == "Buchungstext auf 499 Zeichen gekürzt, vollständig: " + "x" * 600


def test_every_club_gets_its_workbook(
    script: ModuleType,
    tables: Tables,
    book_tables: Tables,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One club is just ``buchungen.xlsx``, several carry their names."""
    assert run(script, {**tables, **book_tables}, tmp_path) == 0
    names = {path.name for path in (tmp_path / "ziel").glob("buchungen*")}
    assert names == {
        "buchungen-stadtkapelle-beispielstadt.xlsx",
        "buchungen-foerderverein-ae-oe.xlsx",
    }
    assert "Buchungen Stadtkapelle Beispielstadt: 7 Zeilen von 2023 bis 2024" in (
        capsys.readouterr().out
    )
    checks = openpyxl.load_workbook(tmp_path / "ziel" / "pruefen.xlsx")
    assert checks["Buchungen"].max_row == 2
    alone = tmp_path / "allein"
    alone.mkdir()
    only = {**tables, **book_tables, "COMBuMandanten": book_tables["COMBuMandanten"][:2]}
    assert run(script, only, alone, "--buchungen-ab", "2024") == 0
    book = openpyxl.load_workbook(alone / "ziel" / "buchungen.xlsx")
    assert book.sheetnames == ["Geldkonten", "Anfangsbestände", "Buchungen 2024"]


def test_tutti_imports_the_books(
    script: ModuleType, tables: Tables, book_tables: Tables, tmp_path: Path, books: Books
) -> None:
    """The workbook goes through the import, and every balance fits."""
    assert run(script, {**tables, **book_tables}, tmp_path) == 0
    path = tmp_path / "ziel" / "buchungen-stadtkapelle-beispielstadt.xlsx"
    account_id = books.group.account_id
    options = BooksOptions(
        "Commusic", {("money", number): "new" for number in ("1000", "1000-2", "1200")}
    )
    report = analyze(books.db, account_id, read_file(path.name, path.read_bytes()), options)
    assert (report.problems, report.differences, report.ready) == ([], [], True)
    apply_books(books.db, books.settings, books.group, report, make_user(books.db, "Ina Import"))
    books.db.flush()
    assert books.db.scalar(select(func.count()).select_from(AccountingEntry)) == 6
    year = next(year for year in list_years(books.db, account_id) if year.name == "2023")
    result = annual_report(books.db, year)
    assert (result.income.amount, result.expenses.amount) == (120, 90)
