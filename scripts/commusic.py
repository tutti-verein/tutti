# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns the database of Commusic into the files Tutti imports (#1378).

Commusic keeps everything in one Access file (``Verein….mdb``, in its backup as ``Datenbank.zip``),
but its own lists only show today. This script reads that file on the computer of the club, without
Access, and writes into a folder:

- ``mitglieder.xlsx``: the people, for the first step of the import (lists)
- ``geschichte.xlsx``: everything that was before, for the second step (history)
- ``fotos.zip``: the photos by member number, for the third step
- ``buchungen.xlsx``: the books of all years, one file for each club that keeps its books there
- ``pruefen.xlsx``: what the script cannot decide, for the club only

Call: ``uv run --only-group commusic python scripts/commusic.py Datenbank.zip --ziel ordner``. The
libraries are a group of their own, neither the app nor its image needs them. How to go on with the
files is described in ``docs/mitglieder-import.md`` and ``docs/buchhaltung-import.md``.

People who have left or died come along with their history and honours, but without address,
contacts, fees and bank data. The files hold personal data: only the user may read them, and the
output of the script names numbers, never people.
"""

import argparse
import contextlib
import logging
import os
import re
import shutil
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

Row = Mapping[str, Any]
Tables = Mapping[str, Sequence[Row]]

PEOPLE = "COMPersonen"
# The tables of the members; a missing one is treated as empty, other versions have fewer
MEMBER_TABLES = (
    PEOPLE,
    "COMBeiträge",
    "COMBereiche",
    "COMBesetzung",
    "COMEhrungen",
    "COMElternKind",
    "COMFamilienstände",
    "COMFunktionen",
    "COMAbschlüsse",
    "COMPBeiträge",
    "COMPBereiche",
    "COMPEhrungen",
    "COMPFunktionen",
    "COMPInstrumente",
    "COMPQualifikationen",
    "COMPStatus",
    "COMPTelefone",
    "COMPZusätze",
    "COMPartner",
    "COMQualifikationen",
    "COMStatus",
)
# The tables of the books
BOOK_TABLES = (
    "COMBuMandanten",
    "COMBuKontenrahmen",
    "COMBuBuchungen",
    "COMBuSplittungen",
    "COMBuVeranstaltungen",
)

# What Commusic calls the usual entries and what Tutti calls them. Every other name stays as it is
# and is assigned on the page of the import
STATUS_NAMES = {
    "Aktives Mitglied": "Aktiv",
    "Förderndes Mitglied": "Passiv/Fördernd",
}
FUNCTION_NAMES = {
    "1. Vorsitzender": "1. Vorsitzende(r)",
    "2. Vorsitzender": "2. Vorsitzende(r)",
    "2. Vorsitzende": "2. Vorsitzende(r)",
    "Kassierer": "Kassier(in)",
    "Notenwart": "Notenwart(in)",
    "Dirigent": "Dirigent(in)",
    "Inventarverwalter": "Inventarwart(in)",
    "Ausschußmitglied": "Ausschussmitglied",
}
SALUTATIONS = {1: "Frau", 2: "Herr"}
CONTACTS = {
    1: "Telefon",
    2: "Fax",
    4: "Telefon",
    5: "Fax",
    7: "Mobil",
    8: "Mobil",
    9: "E-Mail",
    10: "E-Mail",
    11: "E-Mail",
}
PAYMENTS = {1: "Bar", 2: "Überweisung", 3: "Lastschrift", 5: "Lastschrift"}
NO_QUALIFICATION = 999
# Kinds of accounts in Commusic; money accounts are assets there, here they are a kind of their own
ASSET, LIABILITY, INCOME, EXPENSE, OPENING = 1, 2, 3, 4, 5
CASH = 100
LEDGER_KINDS = {
    ASSET: "Anschaffung",
    LIABILITY: "Durchlaufend",
    INCOME: "Einnahme",
    EXPENSE: "Ausgabe",
}
SPHERES = {
    1: "Ideell",
    2: "Vermögensverwaltung",
    3: "Zweckbetrieb",
    4: "Wirtschaftlicher Geschäftsbetrieb",
}
# "Sparkasse" and "Raiffeisenkasse" are banks
MONEY_KINDS = (
    (re.compile(r"paypal", re.I), "PayPal"),
    (
        re.compile(r"\b(?:bar|bargeld|haupt|neben|hand|vereins)?kasse\b|wechselgeld|\bbar\b", re.I),
        "Kasse",
    ),
    (re.compile(r"transfer|ausgleich|verrechnung", re.I), "Sonstiges"),
)
# What Commusic calls a line without an event
NO_EVENT = "Keine"
ZERO = Decimal(0)
LEFT, DECEASED = "Ausgetreten", "Verstorben"
# A status of the club with one of these words says that somebody is no member any more
_GONE = re.compile(r"ausgetreten|austritt|ausgeschlossen|ehemalig|gekündigt|verstorben", re.I)
# What may be contact or bank data in a note: an address, an IBAN, six digits in a row
_PRIVATE = re.compile(r"\S@\S|\b[A-Z]{2}\d{2}(?: ?\w{4}){3}|\d(?:[ /-]?\d){5}")

# Limits of the import: one cell, and the remark of a period, honour, qualification or fee
MAX_CELL = 500
MAX_REMARK = 255
# Of an entry: what ``tutti.modules.buchhaltung`` takes for the note of a line and the text
REMARK_LENGTH = 200
BOOKING_TEXT_LENGTH = 499
# Rows of one sheet, rows of the whole history and photos Tutti takes at once
MAX_ROWS, MAX_HISTORY_ROWS, MAX_PHOTOS = 2000, 5000, 1000
# Rows of a whole workbook with books
MAX_BOOK_ROWS = 20_000
# A year typed into a field for a day becomes the day with that number: 2000 is 1905-06-22
_DAY_ZERO = date(1899, 12, 30)
_YEARS = range(1900, 2101)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

LIST_HEAD = (
    "Mitgliedsnummer",
    "Anrede",
    "Vorname",
    "Nachname",
    "Geburtsname",
    "Geburtsdatum",
    "Geburtsort",
    "Straße",
    "PLZ",
    "Ort",
    "Land",
    "Beruf",
    "Bemerkung",
)
CONTACT_HEAD = ("Mitgliedsnummer", "Vorname", "Nachname", "Telefon", "Mobil", "Fax", "E-Mail")
NAME_HEAD = ("Mitgliedsnummer", "Nachname", "Vorname")
HISTORY_HEADS = {
    "Angaben": ("Familienstand", "Hochzeitstag", "Notiz"),
    "Zeiträume": ("Art", "Wert", "Von", "Bis", "Zählt für Ehrungen", "Bemerkung"),
    "Ehrungen": ("Ehrung", "Verliehen am", "Verliehen von", "Bemerkung"),
    "Qualifikationen": ("Qualifikation", "Erworben am", "Bemerkung"),
    "Beziehungen": ("Beziehung", "Andere Mitgliedsnummer"),
    "Beiträge": ("Beitragsart", "Betrag", "Von", "Bis"),
    "Bankdaten": (
        "Zahlungsart",
        "IBAN",
        "BIC",
        "Kontoinhaber",
        "Mandatsreferenz",
        "Mandat vom",
        "Mandat zuletzt genutzt",
    ),
}
# The sheets of the books, as ``docs/buchhaltung-import.md`` describes them
MONEY_HEAD = ("Konto", "Name", "Art")
LEDGER_HEAD = ("Konto", "Name", "Art", "Bereich")
BALANCE_HEAD = ("Jahr", "Geldkonto", "Anfangsbestand", "Endbestand")
ENTRY_HEAD = (
    "Beleg",
    "Datum",
    "Geldkonto",
    "Betrag",
    "Sachkonto",
    "Umbuchung auf",
    "Bereich",
    "Steuersatz",
    "Kostenstelle",
    "Text",
    "Bemerkung",
)


class CommusicError(Exception):
    """A file or an argument the script cannot work with; the message is for the user."""


# ---- reading the database ----------------------------------------------------------------------


@contextlib.contextmanager
def database_file(path: Path) -> Iterator[Path]:
    """Gives the Access file, from a ZIP file as a copy that is deleted afterwards.

    :param path: The ``.mdb`` file or the ZIP file with it.
    :return: Path of the Access file.
    :raises CommusicError: When there is none or more than one.
    """
    if not path.is_file():
        raise CommusicError(f"Die Datei {path} gibt es nicht.")
    if not zipfile.is_zipfile(path):
        yield path
        return
    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as folder:
        found = [info for info in archive.infolist() if info.filename.lower().endswith(".mdb")]
        if len(found) != 1:
            raise CommusicError(f"In der ZIP-Datei liegen {len(found)} .mdb-Dateien statt einer.")
        target = Path(folder) / "verein.mdb"
        with archive.open(found[0]) as source, target.open("wb") as copy:
            shutil.copyfileobj(source, copy)
        yield target


def read_tables(path: Path, names: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """Reads tables of an Access file.

    :param path: The file.
    :param names: The tables; one the file does not have is empty.
    :return: Rows by table, a row by column.
    :raises CommusicError: Without the library, or when it is no database of Commusic.
    """
    try:
        from access_parser import AccessParser
    except ImportError as error:
        raise CommusicError(
            "Es fehlt access-parser. Rufe das Skript so auf: "
            "uv run --only-group commusic python scripts/commusic.py …"
        ) from error
    # The library logs every column it finds odd, with its content
    logging.disable(logging.CRITICAL)
    try:
        database = AccessParser(str(path))
        known = set(database.catalog)
        if PEOPLE not in known:
            raise CommusicError(
                "Das ist keine Datenbank von Commusic (keine Tabelle mit Personen)."
            )
        tables = {}
        for name in names:
            columns = database.parse_table(name) if name in known else {}
            tables[name] = rows_of(name, columns)
    except CommusicError:
        raise
    except Exception as error:
        # The library raises whatever it stumbles over; its text could quote the content
        raise CommusicError(
            f"Die Datenbank lässt sich nicht lesen ({type(error).__name__})."
        ) from None
    finally:
        logging.disable(logging.NOTSET)
    return tables


def rows_of(table: str, columns: Mapping[str, Sequence[Any]]) -> list[dict[str, Any]]:
    """Puts the columns of a table together to rows.

    The library leaves a value out when a record is damaged. Everything behind it would then move
    to another row, a name to the number of somebody else.

    :param table: Name of the table.
    :param columns: The values by column.
    :return: The rows.
    :raises CommusicError: When the columns are not equally long.
    """
    if len({len(cells) for cells in columns.values()}) > 1:
        raise CommusicError(
            f"Die Tabelle {table} ist beschädigt. Lass die Datenbank zuerst in Commusic oder "
            "Access reparieren."
        )
    return [dict(zip(columns, cells, strict=True)) for cells in zip(*columns.values(), strict=True)]


def text_of(value: Any) -> str:
    """Reads a text field.

    :param value: The value.
    :return: The text without control characters and spaces around it, empty for none.
    """
    if value is None or isinstance(value, bytes):
        return ""
    return _CONTROL.sub("", str(value).replace("\r\n", "\n").replace("\r", "\n")).strip()


def line_of(value: Any) -> str:
    """Reads a text field that has to fit into one line.

    :param value: The value.
    :return: The text with single spaces.
    """
    return " ".join(text_of(value).split())


def number_of(value: Any) -> int:
    """Reads a number, most of them name a row of another table.

    :param value: The value.
    :return: The number, ``0`` for none.
    """
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def day_of(value: Any) -> date | None:
    """Reads a day.

    :param value: A date or the text ``access-parser`` makes of it.
    :return: The day, ``None`` for none and for one that is none.
    """
    try:
        day = date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None
    # Access means "no day" with its day zero
    return None if day == _DAY_ZERO else day


def unreadable(value: Any) -> bool:
    """Tells whether a field holds something that is no real day.

    :param value: The field.
    :return: ``False`` for a day and for an empty field.
    """
    day = day_of(value)
    if day is not None:
        return typed_year(day) is not None or day.year < 1850
    return bool(text_of(value)) and not text_of(value).startswith(_DAY_ZERO.isoformat())


def typed_year(day: date | None) -> int | None:
    """Finds a year that was typed where a day belongs.

    :param day: The day of the database.
    :return: The year; ``None`` for a real day. Nobody in the card index has one of these days for
        another reason, except people born in 1905, who are left to the check list.
    """
    number = (day - _DAY_ZERO).days if day else 0
    return number if number in _YEARS else None


def names_of(tables: Tables, table: str, *columns: str) -> dict[int, str]:
    """Reads a list of names.

    :param tables: The database.
    :param table: The table.
    :param columns: Its columns with the name, the first one that is filled counts.
    :return: Name by number.
    """
    return {
        number_of(row.get("Nummer")): next(
            (name for column in columns if (name := line_of(row.get(column)))), ""
        )
        for row in tables.get(table, ())
    }


def by_person(tables: Tables, table: str) -> dict[int, list[Row]]:
    """Reads the rows of a table by person.

    :param tables: The database.
    :param table: The table.
    :return: The rows.
    """
    found: dict[int, list[Row]] = defaultdict(list)
    for row in tables.get(table, ()):
        found[number_of(row.get("Person (Nr)"))].append(row)
    return found


# ---- members -----------------------------------------------------------------------------------


@dataclass
class Period:
    """A status, area or function of a person.

    :ivar kind: ``Status``, ``Bereich`` or ``Funktion``.
    :ivar counts: ``ja`` or ``nein`` for a status that says whether it counts for the honours.
    """

    kind: str
    name: str
    since: date | None
    until: date | None
    counts: str = ""
    remark: str = ""


@dataclass
class Result:
    """The rows of the files.

    :ivar people: Rows of the list.
    :ivar contacts: Rows of the contacts.
    :ivar history: Rows by sheet of the history.
    :ivar checks: Number, names and hint of what the club has to look at.
    :ivar photos: Photo by member number.
    :ivar counts: What the output tells.
    """

    people: list[list[Any]] = field(default_factory=list)
    contacts: list[list[Any]] = field(default_factory=list)
    history: dict[str, list[list[Any]]] = field(
        default_factory=lambda: {sheet: [] for sheet in HISTORY_HEADS}
    )
    checks: list[list[Any]] = field(default_factory=list)
    photos: dict[int, bytes] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)


class Members:
    """Converts the tables of the members."""

    def __init__(self, tables: Tables, *, today: date, last_collection: date | None = None) -> None:
        """Reads the lists of names.

        :param tables: The database.
        :param today: The day that decides who is a member.
        :param last_collection: Day of the last direct debit, for whom Commusic has none (#1401).
        """
        self.tables, self.today, self.last_collection = tables, today, last_collection
        self.result = Result()
        self.statuses = names_of(tables, "COMStatus", "Status")
        self.areas = names_of(tables, "COMBereiche", "Bereich")
        self.functions = names_of(
            tables, "COMFunktionen", "eigene Bezeichnung", "offizielle Verbandsbezeichnung"
        )
        self.instruments = names_of(tables, "COMBesetzung", "Instrument")
        self.honours = names_of(tables, "COMEhrungen", "Ehrung")
        self.qualifications = names_of(
            tables, "COMQualifikationen", "Eigene Bezeichnung", "Qualifikation"
        )
        self.degrees = names_of(tables, "COMAbschlüsse", "Abschluss", "Abschluß")
        self.marital = names_of(tables, "COMFamilienstände", "Familienstand")
        self.fee_names = names_of(tables, "COMBeiträge", "Bezeichnung")
        self.fee_amounts = {
            number_of(row.get("Nummer")): number_of(row.get("Beitrag"))
            for row in tables.get("COMBeiträge", ())
        }
        self.rows = {
            table: by_person(tables, table)
            for table in MEMBER_TABLES
            if table.startswith("COMP") and table not in (PEOPLE, "COMPartner")
        }

    def convert(self) -> Result:
        """Converts everybody.

        :return: The rows of the files.
        """
        people = sorted(self.tables[PEOPLE], key=lambda row: number_of(row.get("Nummer")))
        known = {number_of(row.get("Nummer")) for row in people} - {0}
        names = {number_of(row.get("Nummer")): row for row in people}
        twins: dict[tuple[Any, ...], int] = {}
        for row in people:
            number, last_name, first_name = _names(row)
            if number == "0":
                continue
            self._person(row)
            same = (last_name.casefold(), first_name.casefold(), text_of(row.get("Geburtsdatum")))
            if same in twins:
                self._check(row, f"Name und Geburtstag wie Nummer {twins[same]}, doppelt erfasst?")
            twins.setdefault(same, int(number))
        self._relations(known, names)
        return self.result

    def _add(self, sheet: str, person: Row, *cells: Any) -> None:
        """Adds a row to the history.

        :param sheet: Name of the sheet.
        :param person: Whose it is.
        :param cells: The cells after number and name.
        """
        self.result.history[sheet].append([*_names(person), *cells])

    def _check(self, person: Row, hint: str) -> None:
        """Adds a row to what the club has to look at.

        :param person: Whom it is about.
        :param hint: What to do.
        """
        self.result.checks.append([*_names(person), hint])

    def _person(self, person: Row) -> None:
        """Converts one person.

        :param person: Row of ``COMPersonen``.
        """
        number = number_of(person.get("Nummer"))
        periods, whole = self._periods(person)
        died = self._day(person, person.get("Verstorben am"), "Todestag")
        dead = died is not None or unreadable(person.get("Verstorben am"))
        current = not dead and any(
            period.kind == "Status" and self._runs(period) and not _GONE.search(period.name)
            for period in periods
        )
        self.result.counts["Mitglieder" if current else "Verstorbene" if dead else "Ehemalige"] += 1
        self._list(person, current)
        if died:
            periods = self._deceased(person, periods, died)
        elif dead:
            periods = self._undated_death(person, periods)
        elif not current:
            self._former(person, periods, whole)
        if current and (notice := day_of(person.get("Kündigung am"))):
            self._check(
                person, f"Kündigung am {notice:%d.%m.%Y} eingetragen, der Status läuft aber noch."
            )
        for period in periods:
            self._add(
                "Zeiträume",
                person,
                period.kind,
                period.name,
                period.since,
                period.until,
                period.counts,
                period.remark[:MAX_REMARK],
            )
        notes = self._notes(person)
        # What does not fit into a remark goes into the note, nothing is cut
        notes += [
            f"{period.name}: {period.remark}"
            for period in periods
            if len(period.remark) > MAX_REMARK
        ]
        notes += self._honours(person) + self._qualifications(person) + self._instruments(person)
        if not current and any(_PRIVATE.search(note) for note in notes):
            self._check(person, "Die Notiz enthält vielleicht Kontakt- oder Bankdaten.")
        self._details(person, notes)
        if current:
            self._fees(person)
            self._bank(person)
        photo = person.get("Bild")
        if isinstance(photo, bytes) and photo.startswith(b"\xff\xd8"):
            self.result.photos[number] = photo
        elif photo:
            self._check(person, "Das Foto ist kein JPEG und fehlt in der ZIP-Datei.")

    def _runs(self, period: Period) -> bool:
        """Tells whether a period has not ended yet.

        :param period: The period.
        :return: ``True`` when it runs today or later.
        """
        return period.until is None or period.until >= self.today

    def _day(self, person: Row, value: Any, label: str) -> date | None:
        """Reads a day and leaves out what cannot be one.

        :param person: Whose it is.
        :param value: The field.
        :param label: Name of the field for the check list.
        :return: The day.
        """
        day = day_of(value)
        year = typed_year(day)
        if year is not None:
            self._check(person, f"{label}: nur das Jahr {year} eingetragen, der Tag fehlt.")
            return None
        if day is None and unreadable(value):
            self._check(person, f"{label}: kein gültiges Datum, der Tag fehlt.")
        elif day is not None and day.year < 1850:
            self._check(person, f"{label}: {day:%d.%m.%Y} ist unmöglich, der Tag fehlt.")
            return None
        return day

    def _list(self, person: Row, current: bool) -> None:
        """Writes the row of the list, address and contacts only for members.

        :param person: The person.
        :param current: Whether a status runs.
        """
        address = [
            line_of(person.get(column)) if current else ""
            for column in ("Straße/Postfach", "PLZ", "Ort", "Land")
        ]
        number, last_name, first_name = _names(person)
        self.result.people.append(
            [
                number,
                SALUTATIONS.get(number_of(person.get("Geschlecht (Nr)")), ""),
                first_name,
                last_name,
                line_of(person.get("Geburtsname")),
                self._day(person, person.get("Geburtsdatum"), "Geburtsdatum"),
                line_of(person.get("Geburtsort")),
                *address,
                line_of(person.get("Beruf")),
                line_of(person.get("Bemerkung")),
            ]
        )
        if not current:
            return
        for row in self.rows["COMPTelefone"][int(number)]:
            kind = CONTACTS.get(number_of(row.get("Anschluss (Nr)")))
            value = line_of(row.get("Telefon"))
            if value and not kind:
                self._check(person, f"Kontakt unbekannter Art, bleibt weg: {value}")
            elif value:
                cells = [value if kind == column else "" for column in CONTACT_HEAD[3:]]
                self.result.contacts.append([number, first_name, last_name, *cells])

    def _periods(self, person: Row) -> tuple[list[Period], bool]:
        """Reads the statuses, areas and functions of a person.

        :param person: The person.
        :return: The periods, and whether every status is among them.
        """
        number = number_of(person.get("Nummer"))
        found, whole = [], True
        for kind, table, column, names, usual in (
            ("Status", "COMPStatus", "Status (Nr)", self.statuses, STATUS_NAMES),
            ("Bereich", "COMPBereiche", "Bereich (Nr)", self.areas, {}),
            ("Funktion", "COMPFunktionen", "Funktion (Nr)", self.functions, FUNCTION_NAMES),
        ):
            for row in self.rows[table][number]:
                name = names.get(number_of(row.get(column)), "")
                if not name:
                    self._check(person, f"{kind} ohne Namen, bleibt weg.")
                    whole = whole and kind != "Status"
                    continue
                since = self._day(person, row.get("Von"), f"{kind} {name}, von")
                until = self._day(person, row.get("Bis"), f"{kind} {name}, bis")
                if unreadable(row.get("Bis")):
                    # Without its end it would seem to run
                    self._check(person, f"{kind} {name}: das Ende fehlt, der Zeitraum bleibt weg.")
                    whole = whole and kind != "Status"
                    continue
                if since and until and until < since:
                    self._check(
                        person, f"{kind} {name}: endet vor dem Beginn, der Zeitraum bleibt weg."
                    )
                    whole = whole and kind != "Status"
                    continue
                counts = ""
                if kind == "Status" and row.get("Ehrungsanspruch (Nr)") is not None:
                    counts = "ja" if number_of(row.get("Ehrungsanspruch (Nr)")) else "nein"
                found.append(
                    Period(
                        kind,
                        usual.get(name, name),
                        since,
                        until,
                        counts,
                        line_of(row.get("Bemerkung")),
                    )
                )
        return found, whole

    def _undated_death(self, person: Row, periods: list[Period]) -> list[Period]:
        """Leaves out what would still run for somebody who died on an unknown day.

        :param person: The person.
        :param periods: The periods.
        :return: Those that have ended.
        """
        running = [period for period in periods if self._runs(period)]
        names = ", ".join(
            f"{period.kind} {period.name}"
            + (f" seit {period.since:%d.%m.%Y}" if period.since else "")
            for period in running
        )
        self._check(
            person,
            "Verstorben an einem unbekannten Tag. In Tutti „Verstorben“ eintragen"
            + (f", nicht übernommen wurden: {names}." if names else "."),
        )
        return [period for period in periods if not self._runs(period)]

    def _deceased(self, person: Row, periods: list[Period], died: date) -> list[Period]:
        """Ends everything of somebody who has died on the day before.

        :param person: The person.
        :param periods: The periods.
        :param died: The day.
        :return: The periods with the status of the death.
        """
        kept = []
        for period in periods:
            if period.since and period.since >= died:
                self._check(
                    person, f"{period.kind} {period.name} beginnt nach dem Tod und bleibt weg."
                )
                continue
            if period.until is None or period.until >= died:
                period.until = died - timedelta(days=1)
            kept.append(period)
        return [*kept, Period("Status", DECEASED, died, None)]

    def _former(self, person: Row, periods: list[Period], whole: bool) -> None:
        """Adds the leaving of somebody without a running status, when its day is known.

        :param person: The person.
        :param periods: The periods, gets the leaving.
        :param whole: Whether every status is among them.
        """
        gone = [period for period in periods if period.kind == "Status" and self._runs(period)]
        if running := [each for each in periods if self._runs(each) and each not in gone]:
            names = ", ".join(sorted({f"{period.kind} {period.name}" for period in running}))
            self._check(
                person,
                f"Kein laufender Status, aber noch offen: {names}. In Tutti beenden und "
                "„Ausgetreten“ eintragen, oder Status und Kontakte nachtragen.",
            )
        elif gone:
            # The club has written the leaving down itself
            return
        elif not whole:
            self._check(
                person, "Ein Status fehlt, der Tag des Austritts ist offen. In Tutti eintragen."
            )
        elif not periods:
            self._check(person, "Weder Status noch Bereich noch Funktion. In Tutti entscheiden.")
        else:
            last = max(period.until for period in periods if period.until)
            periods.append(Period("Status", LEFT, last + timedelta(days=1), None))

    def _notes(self, person: Row) -> list[str]:
        """Collects what only fits into the note.

        :param person: The person.
        :return: The texts.
        """
        notes = [text_of(person.get("Memo"))]
        for column in ("Titel", "Tätigkeit"):
            if value := line_of(person.get(column)):
                notes.append(f"{column}: {value}")
        for row in self.rows["COMPZusätze"][number_of(person.get("Nummer"))]:
            parts = [line_of(row.get(name)) for name in ("Feld", "Wert")]
            parts += [line_of(row.get(f"Bemerkung{place}")) for place in (1, 2, 3)]
            notes.append(" ".join(part for part in parts if part))
        return [note for note in notes if note]

    def _honours(self, person: Row) -> list[str]:
        """Converts the honours.

        :param person: The person.
        :return: Remarks that are too long, for the note.
        """
        left = []
        for row in self.rows["COMPEhrungen"][number_of(person.get("Nummer"))]:
            name = self.honours.get(number_of(row.get("Ehrung (Nr)")), "")
            remark = line_of(row.get("Bemerkung"))
            day = self._day(person, row.get("Datum"), f"Ehrung {name}")
            if not name or day is None:
                self._check(person, f"Ehrung {name or 'ohne Namen'} ohne Tag, bleibt weg.")
                continue
            if day > self.today:
                self._check(person, f"Ehrung {name} liegt in der Zukunft, in Tutti planen.")
                continue
            # The catalogue of Commusic names the honours of the club itself like this
            issuer = "Verein" if name.startswith("Verein") else "Verband"
            self._add("Ehrungen", person, name, day, issuer, remark[:MAX_REMARK])
            if len(remark) > MAX_REMARK:
                left.append(f"{name}: {remark}")
        return left

    def _qualifications(self, person: Row) -> list[str]:
        """Converts the qualifications, the degree goes into the remark.

        :param person: The person.
        :return: Remarks that are too long, for the note.
        """
        left = []
        for row in self.rows["COMPQualifikationen"][number_of(person.get("Nummer"))]:
            kind = number_of(row.get("Qualifikation (Nr)"))
            name = self.qualifications.get(kind, "")
            if kind == NO_QUALIFICATION:
                continue
            if not name:
                self._check(person, "Qualifikation ohne Namen, bleibt weg.")
                continue
            degree = self.degrees.get(number_of(row.get("Abschluss (Nr)")), "")
            remark = ", ".join(part for part in (degree, line_of(row.get("Bemerkung"))) if part)
            day = self._day(person, row.get("Datum"), f"Qualifikation {name}")
            self._add("Qualifikationen", person, name, day, remark[:MAX_REMARK])
            if len(remark) > MAX_REMARK:
                left.append(f"{name}: {remark}")
        return left

    def _instruments(self, person: Row) -> list[str]:
        """Converts the instruments, the main one first.

        :param person: The person.
        :return: Remarks that are too long, for the note.
        """
        left = []
        rows = self.rows["COMPInstrumente"][number_of(person.get("Nummer"))]
        for row in sorted(rows, key=lambda row: number_of(row.get("Rangfolge"))):
            name = self.instruments.get(number_of(row.get("Instrument (Nr)")), "")
            if not name:
                self._check(person, "Instrument ohne Namen, bleibt weg.")
                continue
            remark = line_of(row.get("Bemerkung"))
            self._add("Zeiträume", person, "Instrument", name, None, None, "", remark[:MAX_REMARK])
            if len(remark) > MAX_REMARK:
                left.append(f"{name}: {remark}")
        return left

    def _details(self, person: Row, notes: Sequence[str]) -> None:
        """Writes marital status, wedding day and the note.

        :param person: The person.
        :param notes: The texts of the note.
        """
        marital = self.marital.get(number_of(person.get("Familienstand (Nr)")), "")
        wedding = self._day(person, person.get("Hochzeitsdatum"), "Hochzeitstag")
        chunks = list(pieces("\n".join(notes)))
        if marital or wedding or chunks:
            self._add("Angaben", person, marital, wedding, chunks[0] if chunks else "")
        for chunk in chunks[1:]:
            self._add("Angaben", person, "", None, chunk)

    def _fees(self, person: Row) -> None:
        """Converts the fees that still run; kinds without an amount are none in Tutti.

        :param person: The person.
        """
        for row in self.rows["COMPBeiträge"][number_of(person.get("Nummer"))]:
            kind = number_of(row.get("Beitrag (Nr)"))
            # Access keeps an amount with four decimal places as a whole number
            cents = round(self.fee_amounts.get(kind, 0) / 100)
            name = self.fee_names.get(kind)
            if not cents or not name:
                continue
            until = self._day(person, row.get("endet am"), f"Beitrag {name}, Ende")
            if unreadable(row.get("endet am")):
                # Without its end it would be charged for ever
                self._check(person, f"Beitrag {name}: das Ende fehlt, der Beitrag bleibt weg.")
            elif until is None or until >= self.today:
                amount = f"{cents // 100},{cents % 100:02d}"
                self._add("Beiträge", person, name, amount, None, until)
        if payer := number_of(person.get("Hauptzahler (Nr)")):
            self._check(
                person, f"Nummer {payer} zahlt den Beitrag, in Tutti beim Beitrag eintragen."
            )

    def _bank(self, person: Row) -> None:
        """Converts payment method, account and mandate.

        :param person: The person.
        """
        kind = number_of(person.get("Zahlungsart (Nr)"))
        method = PAYMENTS.get(kind, "")
        if kind and not method:
            self._check(person, "Unbekannte Zahlungsart, bleibt weg.")
        iban = re.sub(r"\s+", "", text_of(person.get("IBAN"))).upper()
        if iban and not valid_iban(iban):
            self._check(person, "Die IBAN ist ungültig, Konto und Mandat fehlen.")
            iban = ""
        elif not iban and any(
            text_of(person.get(column)) for column in ("Mandatsreferenz", "Mandat Datum")
        ):
            self._check(person, "Mandat ohne IBAN, bleibt weg.")
        if not iban:
            if method:
                self._add("Bankdaten", person, method, "", "", "", "", None, None)
            return
        signed = self._day(person, person.get("Mandat Datum"), "Mandat")
        used = self._day(person, person.get("Mandat letzte Benutzung"), "Mandat letzte Benutzung")
        if used and used > self.today:
            self._check(person, "Mandat letzte Benutzung liegt in der Zukunft, bleibt weg.")
            used = None
        used = used or self.last_collection
        # Only who pays by direct debit was collected from, and only after signing
        if method != "Lastschrift" or signed is None or (used and used < signed):
            used = None
        self._add(
            "Bankdaten",
            person,
            method,
            iban,
            line_of(person.get("BIC")),
            line_of(person.get("Kontoinhaber")),
            line_of(person.get("Mandatsreferenz")),
            signed,
            used,
        )

    def _relations(self, known: set[int], names: Mapping[int, Row]) -> None:
        """Converts parents and partners.

        :param known: Numbers of the people.
        :param names: Their rows.
        """
        for table, mine, other, name in (
            ("COMElternKind", "Kind (Nr)", "Elternteil (Nr)", "Elternteil"),
            (
                "COMPartner",
                "Partner1 (Nr)",
                "Partner2 (Nr)",
                "Ehepartner(in)/Lebenspartner(in)",
            ),
        ):
            for row in self.tables.get(table, ()):
                person, relative = number_of(row.get(mine)), number_of(row.get(other))
                if person in known and relative in known and person != relative:
                    self._add("Beziehungen", names[person], name, str(relative))
                elif person in known or relative in known:
                    self._check(
                        names[person if person in known else relative],
                        f"{name}: die andere Person gibt es nicht, die Beziehung bleibt weg.",
                    )


def _names(person: Row) -> list[str]:
    """Reads the cells every sheet begins with.

    :param person: Row of ``COMPersonen``.
    :return: Member number, last and first name.
    """
    return [
        str(number_of(person.get("Nummer"))),
        line_of(person.get("Name")),
        line_of(person.get("Vorname")),
    ]


def pieces(text: str, size: int = MAX_CELL) -> Iterator[str]:
    """Splits a note into cells; the import puts them together with line breaks.

    :param text: The note.
    :param size: Longest cell.
    :return: The parts, cut at a line break, else at a space.
    """
    rest = text.strip()
    while len(rest) > size:
        cut = rest.rfind("\n", 0, size + 1)
        if cut <= 0:
            cut = rest.rfind(" ", 0, size + 1)
        cut = cut if cut > 0 else size
        yield rest[:cut].rstrip()
        rest = rest[cut:].lstrip()
    if rest:
        yield rest


def valid_iban(iban: str) -> bool:
    """Checks the check digits of an IBAN.

    :param iban: The IBAN without spaces, in capitals.
    :return: ``True`` for a valid one.
    """
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    return int("".join(str(int(sign, 36)) for sign in iban[4:] + iban[:4])) % 97 == 1


# ---- the books ---------------------------------------------------------------------------------


@dataclass
class Year:
    """The books of one year; Commusic calls them a client ("Mandant").

    :ivar accounts: Chart of accounts by number.
    :ivar documents: Documents in the order of their numbers, each with its lines.
    """

    number: int
    year: int
    name: str
    following: int
    accounts: dict[int, Row]
    documents: list[tuple[Row, list[Row]]]

    def balances(self, column: str, only: Collection[int] | None = None) -> dict[int, Decimal]:
        """Reads a balance of every account that holds something.

        :param column: ``Eröffnungssaldo`` or ``Saldo``.
        :param only: Numbers of the accounts, by default all.
        :return: The amounts other than 0 by number of the account.
        """
        found = {
            number: euros(row.get(column))
            for number, row in self.accounts.items()
            if number_of(row.get("Art (Nr)")) in (ASSET, LIABILITY)
            and (only is None or number in only)
        }
        return {number: amount for number, amount in found.items() if amount}


@dataclass
class Club:
    """The books of one club over all its years, the rows of its workbook.

    :ivar name: Its latest name.
    :ivar money: Name and kind of the money accounts by key.
    :ivar ledgers: Name, kind and sphere of the ledger accounts by key.
    :ivar entries: Rows by year.
    :ivar checks: Club, year, document or account and hint of what somebody has to look at.
    """

    name: str
    money: dict[str, tuple[str, str]] = field(default_factory=dict)
    ledgers: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    balances: list[list[Any]] = field(default_factory=list)
    entries: dict[int, list[list[Any]]] = field(default_factory=dict)
    checks: list[list[Any]] = field(default_factory=list)


def euros(value: Any) -> Decimal:
    """Reads an amount; Access keeps four decimal places, the library leaves the point out.

    :param value: The field.
    :return: The amount in euros.
    """
    return Decimal(number_of(value)) / 10_000


class Books:
    """Puts the books of all years together, a workbook for each club."""

    def __init__(self, tables: Tables, *, since: int | None = None) -> None:
        """Reads the years.

        :param tables: The database.
        :param since: First year that is converted.
        """
        accounts: dict[int, dict[int, Row]] = defaultdict(dict)
        for row in tables.get("COMBuKontenrahmen", ()):
            accounts[number_of(row.get("Mandant (Nr)"))][number_of(row.get("Nummer"))] = row
        self.events = {
            (number_of(row.get("Mandant (Nr)")), number_of(row.get("Nummer"))): name
            for row in tables.get("COMBuVeranstaltungen", ())
            if (name := line_of(row.get("Veranstaltung"))) and name != NO_EVENT
        }
        lines: dict[tuple[int, int], list[Row]] = defaultdict(list)
        for row in tables.get("COMBuSplittungen", ()):
            lines[number_of(row.get("Mandant (Nr)")), number_of(row.get("Beleg (Nr)"))].append(row)
        documents: dict[int, list[tuple[Row, list[Row]]]] = defaultdict(list)
        for row in sorted(
            tables.get("COMBuBuchungen", ()), key=lambda row: number_of(row.get("Nummer"))
        ):
            client = number_of(row.get("Mandant (Nr)"))
            parts = lines[client, number_of(row.get("Nummer"))]
            parts.sort(key=lambda part: number_of(part.get("Zeile im Beleg")))
            documents[client].append((row, parts))
        # The money accounts are those a document starts from; an account like the inventory is an
        # asset too
        self.cash = {
            number_of(row.get("von Konto (Nr)")) for row in tables.get("COMBuBuchungen", ())
        }
        self.years = []
        for row in tables.get("COMBuMandanten", ()):
            number = number_of(row.get("Nummer"))
            days = Counter(
                day.year for document, _parts in documents[number] if (day := _booked(document))
            )
            if not days:
                continue
            # The year of the client may be wrong, the documents know it
            year = days.most_common(1)[0][0]
            if since is None or year >= since:
                name = line_of(row.get("Mandant")) or "Verein"
                following = number_of(row.get("Folgemandant (Nr)"))
                self.years.append(
                    Year(number, year, name, following, accounts[number], documents[number])
                )
        self.years.sort(key=lambda year: (year.year, year.number))

    def convert(self) -> list[Club]:
        """Converts all years.

        :return: The clubs, the one with the most documents first.
        """
        chains = sorted(
            self._chains(), key=lambda years: -sum(len(year.documents) for year in years)
        )
        return [_ClubBooks(years, self.cash, self.events).convert() for years in chains]

    def _chains(self) -> list[list[Year]]:
        """Finds out which years belong to the same club.

        Commusic keeps the years apart and rarely says which one follows. Clubs change the way
        they write their name, then the balances tell it.

        :return: The years of each club, the first one first.
        """
        chains: list[list[Year]] = []
        for year in self.years:
            earlier = [chain for chain in chains if chain[-1].year < year.year]
            opening = year.balances("Eröffnungssaldo", self.cash)
            same_balances = [
                chain
                for chain in earlier
                if opening
                and chain[-1].year == year.year - 1
                and chain[-1].balances("Saldo", self.cash) == opening
            ]
            named = [chain for chain in earlier if chain[-1].following == year.number]
            named += [c for c in earlier if c[-1].name.casefold() == year.name.casefold()]
            if not named and len(same_balances) == 1:
                named = same_balances
            chain = next(iter(named), None)
            if chain is None:
                chains.append([year])
            else:
                chain.append(year)
        return chains


def _booked(document: Row) -> date | None:
    """Reads the day of a document.

    :param document: The document.
    :return: The day, ``None`` when it is missing or impossible.
    """
    value = document.get("Datum")
    return None if unreadable(value) else day_of(value)


@dataclass
class _Known:
    """An account in the workbook.

    :ivar closing: What it held at the end of the last year it was used in.
    """

    key: str
    kind: str
    name: str
    closing: Decimal


class _ClubBooks:
    """Converts the years of one club."""

    def __init__(
        self, years: Sequence[Year], cash: Collection[int], events: Mapping[tuple[int, int], str]
    ) -> None:
        """Starts with empty sheets.

        :param years: Its years, the first one first.
        :param cash: Numbers of the money accounts.
        :param events: Name of an event by year and number.
        """
        self.years = years
        self.cash = cash
        self.events = events
        self.club = Club(years[-1].name)
        self.known: dict[int, list[_Known]] = defaultdict(list)
        self.told: set[int] = set()

    def convert(self) -> Club:
        """Converts the years.

        :return: The rows.
        """
        for year in self.years:
            self._year(year)
        return self.club

    def _check(self, year: Year, place: str, hint: str) -> None:
        """Notes something the club has to look at.

        :param year: The year.
        :param place: Document or account.
        :param hint: What about it.
        """
        self.club.checks.append([self.club.name, year.year, place, hint])

    def _kind(self, year: Year, number: int) -> int:
        """Finds the kind of an account.

        :param year: The year.
        :param number: Number of the account.
        :return: ``CASH`` for a money account, else its kind in Commusic.
        """
        kind = number_of(year.accounts.get(number, {}).get("Art (Nr)"))
        return CASH if kind in (ASSET, LIABILITY) and number in self.cash else kind

    def _year(self, year: Year) -> None:
        """Converts a year.

        :param year: The year.
        """
        opening, moved, rows = self._documents(year)
        stored, closing = year.balances("Eröffnungssaldo"), year.balances("Saldo")
        used = set(opening) | set(moved)
        for number in sorted(set(stored) | set(closing)):
            if number in self.cash:
                used.add(number)
            elif number not in self.told and number not in {row.ledger for row in rows}:
                self.told.add(number)
                name = line_of(year.accounts[number].get("Bezeichnung"))
                self._check(
                    year,
                    f"Konto {number}",
                    f"„{name}“ hat einen Bestand, aber keine Buchung, und bleibt weg",
                )
        keys = {}
        for number in sorted(used):
            begins = self._opening(
                year,
                number,
                stored.get(number, ZERO),
                opening[number],
                moved[number],
                closing.get(number, ZERO),
            )
            name = line_of(year.accounts[number].get("Bezeichnung")) or f"Konto {number}"
            account = self._account(number, "Geld", name, begins)
            account.closing = closing.get(number, ZERO)
            self.club.money[account.key] = (name, _money_kind(name))
            keys[number] = account.key
            self.club.balances.append([year.year, account.key, begins, account.closing])
        entries = self.club.entries.setdefault(year.year, [])
        for row in rows:
            other = self._ledger(year, row.ledger) if row.ledger else ""
            transfer = keys[row.transfer] if row.transfer else ""
            entries.append(
                [row.document, row.day, keys[row.money], row.amount, other, transfer, *row.rest]
            )

    def _opening(
        self,
        year: Year,
        number: int,
        stored: Decimal,
        booked: Decimal,
        moved: Decimal,
        closing: Decimal,
    ) -> Decimal:
        """Decides what an account held at the beginning.

        Commusic stores it at the account, some clubs have booked it as well or instead.

        :param year: The year.
        :param number: Number of the account.
        :param stored: Balance at the account.
        :param booked: Balance booked against the opening account.
        :param moved: All other movements.
        :param closing: Balance at the end.
        :return: The first of them that leads to the end.
        """
        for amount in (stored, booked, stored + booked):
            if amount + moved == closing:
                return amount
        amount = stored or booked
        self._check(
            year,
            f"Konto {number}",
            f"Anfangsbestand und Buchungen ergeben {_shown(amount + moved)}, der Endbestand ist "
            f"{_shown(closing)}",
        )
        return amount

    def _account(self, number: int, kind: str, name: str, opening: Decimal) -> _Known:
        """Finds the account of the workbook for a number.

        A number may have been given to another account later: its kind changes, or a money account
        that was empty goes on under another name.

        :param number: Number in Commusic.
        :param kind: Kind in the workbook, ``Geld`` for a money account.
        :param name: Its name in this year.
        :param opening: What it holds at the beginning.
        :return: The account with the name of this year.
        """
        given = self.known[number]
        last = next((account for account in reversed(given) if account.kind == kind), None)
        renamed = last is not None and last.name.casefold() != name.casefold()
        if last is None or (kind == "Geld" and renamed and not last.closing and not opening):
            last = _Known(f"{number}-{len(given) + 1}" if given else str(number), kind, name, ZERO)
            given.append(last)
        last.name = name
        return last

    def _ledger(self, year: Year, number: int) -> str:
        """Finds the ledger account of a row and notes it.

        :param year: The year.
        :param number: Number in Commusic.
        :return: Its key.
        """
        row = year.accounts[number]
        kind = LEDGER_KINDS[self._kind(year, number)]
        name = line_of(row.get("Bezeichnung")) or f"Konto {number}"
        key = self._account(number, kind, name, ZERO).key
        sphere = SPHERES.get(number_of(row.get("Bereich (Nr)")), "")
        self.club.ledgers[key] = (name, kind, sphere)
        return key

    def _documents(
        self, year: Year
    ) -> tuple[dict[int, Decimal], dict[int, Decimal], list["_BookRow"]]:
        """Reads the documents of a year.

        :param year: The year.
        :return: Booked opening balances and movements by money account, and the rows.
        """
        opening: dict[int, Decimal] = defaultdict(Decimal)
        moved: dict[int, Decimal] = defaultdict(Decimal)
        rows = []
        for document, parts in year.documents:
            number = number_of(document.get("Nummer"))
            place = f"Beleg {number}"
            day = _booked(document)
            if day is None:
                self._check(year, place, "Das Datum ist nicht lesbar, der Beleg bleibt weg")
                continue
            if day.year != year.year:
                self._check(year, place, f"Das Datum liegt im Jahr {day.year}")
            if not parts:
                self._check(year, place, "Der Beleg hat keine Zeile und bleibt weg")
            for part in parts:
                amount = euros(part.get("Bruttobetrag"))
                money = number_of(document.get("von Konto (Nr)"))
                other = number_of(part.get("an Konto (Nr)"))
                kinds = self._kind(year, money), self._kind(year, other)
                if kinds[0] != CASH and kinds[1] == CASH:
                    # Booked the other way round. The amount counts for the first account, and
                    # income grows when money comes in
                    amount = amount if LEDGER_KINDS.get(kinds[0]) == "Einnahme" else -amount
                    money, other, kinds = other, money, kinds[::-1]
                if kinds[0] != CASH or kinds[1] not in (CASH, OPENING, *LEDGER_KINDS):
                    self._check(
                        year, place, f"Konto {money} an {other}: keine Buchung in Tutti, bleibt weg"
                    )
                    continue
                if kinds[1] == OPENING:
                    opening[money] += amount
                    continue
                moved[money] += amount
                transfer = kinds[1] == CASH
                if transfer:
                    moved[other] -= amount
                rows.append(
                    _BookRow(
                        document=str(number),
                        day=day,
                        money=money,
                        amount=amount,
                        ledger=0 if transfer else other,
                        transfer=other if transfer else 0,
                        rest=self._rest(year, document, part, transfer),
                    )
                )
        return opening, moved, rows

    def _cut(self, year: Year, place: str, name: str, text: str, length: int) -> str:
        """Shortens a text Tutti would refuse and notes the whole one.

        :param year: The year.
        :param place: The document.
        :param name: What the text is.
        :param text: The text.
        :param length: Most characters.
        :return: The text, at most that long.
        """
        if len(text) <= length:
            return text
        self._check(year, place, f"{name} auf {length} Zeichen gekürzt, vollständig: {text}")
        return text[: length - 1].rstrip() + "…"

    def _rest(self, year: Year, document: Row, part: Row, transfer: bool) -> list[Any]:
        """Reads the cells of a row that need no account.

        :param year: The year.
        :param document: The document.
        :param part: Its line.
        :param transfer: Whether money only moves; then sphere and tax mean nothing.
        :return: Sphere, tax rate, cost center, text and remark.
        """
        event = self.events.get((year.number, number_of(part.get("Veranstaltung (Nr)"))), "")
        remark = "; ".join(
            filter(
                None, (line_of(part.get("Bemerkung")), line_of(document.get("interner Vermerk")))
            )
        )
        place = f"Beleg {number_of(document.get('Nummer'))}"
        remark = self._cut(year, place, "Bemerkung", remark, REMARK_LENGTH)
        text = self._cut(
            year, place, "Buchungstext", line_of(document.get("Buchungstext")), BOOKING_TEXT_LENGTH
        )
        if transfer:
            return ["", "", "", text, remark]
        sphere = SPHERES.get(number_of(part.get("Bereich (Nr)")), "")
        return [sphere, part.get("Steuersatz") or "", event, text, remark]


@dataclass(frozen=True)
class _BookRow:
    """A line of a document; the accounts have their numbers of Commusic.

    :ivar amount: Positive for money that comes in.
    :ivar ledger: ``0`` for a transfer.
    :ivar transfer: The other money account, ``0`` when it is no transfer.
    :ivar rest: The cells behind the accounts.
    """

    document: str
    day: date
    money: int
    amount: Decimal
    ledger: int
    transfer: int
    rest: list[Any]


def _money_kind(name: str) -> str:
    """Guesses the kind of a money account by its name.

    :param name: The name.
    :return: The word of the workbook.
    """
    return next((kind for pattern, kind in MONEY_KINDS if pattern.search(name)), "Bank")


def _shown(amount: Decimal) -> str:
    """Writes an amount for people.

    :param amount: The amount.
    :return: ``1.234,50 €``.
    """
    return f"{amount:,.2f} €".translate(str.maketrans(",.", ".,"))


# ---- writing the files -------------------------------------------------------------------------


def private_file(path: Path) -> int:
    """Creates a file only the user may read; an existing one is replaced.

    :param path: The file.
    :return: Its descriptor.
    """
    path.unlink(missing_ok=True)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def write_workbook(path: Path, sheets: Mapping[str, tuple[Sequence[str], list[list[Any]]]]) -> None:
    """Writes a workbook, leaving out the sheets without rows.

    :param path: The file.
    :param sheets: Header and rows by sheet.
    """
    import openpyxl

    book = openpyxl.Workbook()
    book.remove(book.worksheets[0])
    for name, (head, rows) in sheets.items():
        if not rows and len(book.worksheets):
            continue
        sheet = book.create_sheet(name)
        for line, cells in enumerate([list(head), *rows], start=1):
            for column, value in enumerate(cells, start=1):
                if value in (None, ""):
                    continue
                cell = sheet.cell(line, column, value)
                if isinstance(value, str):
                    # A text that begins with "=" is no formula
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
    with os.fdopen(private_file(path), "wb") as target:
        book.save(target)


def write_members(folder: Path, result: Result) -> list[str]:
    """Writes the files of the members.

    :param folder: Where to.
    :param result: The rows.
    :return: Names of the files.
    """
    write_workbook(
        folder / "mitglieder.xlsx",
        {"Personen": (LIST_HEAD, result.people), "Kontakte": (CONTACT_HEAD, result.contacts)},
    )
    write_workbook(
        folder / "geschichte.xlsx",
        {
            sheet: ((*NAME_HEAD, *head), result.history[sheet])
            for sheet, head in HISTORY_HEADS.items()
        },
    )
    written = ["mitglieder.xlsx", "geschichte.xlsx"]
    # Of a run before; it would look like a part of this one
    (folder / "fotos.zip").unlink(missing_ok=True)
    if result.photos:
        with (
            os.fdopen(private_file(folder / "fotos.zip"), "wb") as target,
            zipfile.ZipFile(target, "w") as archive,
        ):
            for number, photo in result.photos.items():
                archive.writestr(f"{number}.jpg", photo)
        written.append("fotos.zip")
    return written


def write_books(folder: Path, clubs: Sequence[Club]) -> list[str]:
    """Writes a workbook with the books of each club.

    :param folder: Where to.
    :param clubs: The clubs.
    :return: Names of the files.
    """
    written: list[str] = []
    for club in clubs:
        name = "buchungen.xlsx"
        if len(clubs) > 1:
            plain = club.name.casefold().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"}))
            name = f"buchungen-{re.sub(r'[^a-z0-9]+', '-', plain).strip('-') or 'verein'}.xlsx"
            if name in written:
                name = name.replace(".xlsx", f"-{len(written) + 1}.xlsx")
        write_workbook(
            folder / name,
            {
                "Geldkonten": (MONEY_HEAD, [[key, *row] for key, row in club.money.items()]),
                "Sachkonten": (
                    LEDGER_HEAD,
                    [[key, *row] for key, row in sorted(club.ledgers.items())],
                ),
                "Anfangsbestände": (BALANCE_HEAD, club.balances),
                **{f"Buchungen {year}": (ENTRY_HEAD, rows) for year, rows in club.entries.items()},
            },
        )
        written.append(name)
    return written


def write_checks(folder: Path, result: Result, clubs: Sequence[Club]) -> list[str]:
    """Writes what the club has to look at.

    :param folder: Where to.
    :param result: The rows of the members.
    :param clubs: The books.
    :return: Name of the file, none without a hint.
    """
    path = folder / "pruefen.xlsx"
    path.unlink(missing_ok=True)
    books = [row for club in clubs for row in club.checks]
    if not result.checks and not books:
        return []
    write_workbook(
        path,
        {
            "Mitglieder": ((*NAME_HEAD, "Hinweis"), result.checks),
            "Buchungen": (("Verein", "Jahr", "Beleg oder Konto", "Hinweis"), books),
        },
    )
    return [path.name]


def summary(result: Result) -> list[str]:
    """Counts what was converted, without naming anybody.

    :param result: The rows.
    :return: Lines for the output.
    """
    lines = [f"{name}: {count}" for name, count in sorted(result.counts.items())]
    lines.append(f"Kontakte: {len(result.contacts)}")
    lines += [f"{sheet}: {len(rows)} Zeilen" for sheet, rows in result.history.items()]
    lines += [f"Fotos: {len(result.photos)}", f"Zu prüfen: {len(result.checks)}"]
    history = [len(rows) for rows in result.history.values()]
    for name, count, most in (
        ("mitglieder.xlsx", len(result.people) + len(result.contacts), MAX_ROWS),
        ("Ein Blatt in geschichte.xlsx", max(history), MAX_ROWS),
        ("geschichte.xlsx", sum(history), MAX_HISTORY_ROWS),
        ("fotos.zip", len(result.photos), MAX_PHOTOS),
    ):
        if count > most:
            lines.append(
                f"Achtung: {name} hat {count} Einträge, Tutti nimmt höchstens {most} auf einmal. "
                "Teile die Datei vor dem Import auf."
            )
    return lines


def summary_of_books(clubs: Sequence[Club]) -> list[str]:
    """Counts the books that were converted.

    :param clubs: The clubs.
    :return: Lines for the output.
    """
    lines = []
    for club in clubs:
        rows = sum(len(entries) for entries in club.entries.values())
        lines.append(
            f"Buchungen {club.name}: {rows} Zeilen von {min(club.entries)} bis "
            f"{max(club.entries)}, {len(club.money)} Geldkonten, {len(club.ledgers)} Sachkonten, "
            f"zu prüfen: {len(club.checks)}"
        )
        total = rows + len(club.money) + len(club.ledgers) + len(club.balances)
        if total > MAX_BOOK_ROWS:
            lines.append(
                f"Achtung: Die Arbeitsmappe hat {total} Zeilen, Tutti nimmt höchstens "
                f"{MAX_BOOK_ROWS} auf einmal. Wandle mit --buchungen-ab nur die neueren Jahre um."
            )
    return lines


# ---- command line ------------------------------------------------------------------------------


def _day_argument(text: str) -> date:
    """Reads a day of the command line.

    :param text: The argument.
    :return: The day.
    :raises argparse.ArgumentTypeError: For anything else.
    """
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Bitte als JJJJ-MM-TT angeben.") from error


def main(
    arguments: Sequence[str] | None = None,
    read: Callable[[Path, Iterable[str]], Tables] = read_tables,
) -> int:
    """Runs the script.

    :param arguments: Arguments, by default those of the command line.
    :param read: Reads the tables; the tests bring their own.
    :return: Exit code.
    """
    parser = argparse.ArgumentParser(
        description="Wandelt die Datenbank von Commusic in Dateien für den Import in Tutti um."
    )
    parser.add_argument("datenbank", type=Path, help="Verein….mdb oder die ZIP-Datei damit")
    parser.add_argument("--ziel", type=Path, required=True, help="Ordner für die Dateien")
    parser.add_argument(
        "--letzter-einzug",
        type=_day_argument,
        metavar="JJJJ-MM-TT",
        help="Tag des letzten Einzugs per Lastschrift, für alle, bei denen Commusic keinen "
        "gespeichert hat. Ohne ihn gelten deren Mandate in Tutti als verfallen, wenn sie älter "
        "als 36 Monate sind",
    )
    parser.add_argument(
        "--buchungen-ab",
        type=int,
        metavar="JJJJ",
        help="Erstes Jahr, dessen Buchungen übernommen werden, ohne Angabe alle",
    )
    options = parser.parse_args(arguments)
    if options.letzter_einzug and options.letzter_einzug > date.today():
        parser.error("Der letzte Einzug liegt in der Zukunft.")
    try:
        with database_file(options.datenbank) as path:
            tables = read(path, (*MEMBER_TABLES, *BOOK_TABLES))
        members = Members(tables, today=date.today(), last_collection=options.letzter_einzug)
        result = members.convert()
        clubs = Books(tables, since=options.buchungen_ab).convert()
        options.ziel.mkdir(mode=0o700, parents=True, exist_ok=True)
        written = write_members(options.ziel, result)
        written += write_books(options.ziel, clubs)
        written += write_checks(options.ziel, result, clubs)
    except (CommusicError, OSError, RuntimeError, zipfile.BadZipFile) as error:
        # ``zipfile`` raises a RuntimeError for a ZIP file with a password
        print(f"Fehler: {error}", file=sys.stderr)
        return 1
    print("\n".join([*summary(result), *summary_of_books(clubs)]))
    print(f"Geschrieben nach {options.ziel}: {', '.join(written)}")
    print("Die Dateien enthalten personenbezogene Daten. Lösche sie nach dem Import.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
