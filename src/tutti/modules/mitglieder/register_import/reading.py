# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the rows of the uploaded lists as facts about people (#722).

Every column gets a role, by its header or chosen on the page. Lists come in two shapes: one row
per person with a value in a cell ("Funktion", "Instrument"), or a value in the header and the day
it began in the cell ("Aktiv seit", one column per area). Both end up in the same ``Row``.

Nothing is guessed: a header is known only when it stands in a fixed list or is the name of a value
of the club, a cell counts only when it is a day, a yes or a no. Everything else stays out and is
named, and the user decides. Nothing here asks the database.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Self

from tutti.clock import today
from tutti.date_limits import day_problem
from tutti.i18n import N_, _, format_day
from tutti.models import StatusMeaning
from tutti.modules.mitglieder.history import PERSON_FIELDS
from tutti.table_import import ImportFileError, Sheet, normalize_header

IGNORE = ""
# Columns that go straight into the record of the person
FIELD_ROLES = (
    "salutation",
    "birth_name",
    "birth_date",
    "birth_place",
    "street",
    "postal_code",
    "city",
    "district",
    "country",
    "occupation",
    "remark",
)
CONTACT_ROLES = ("phone", "mobile", "fax", "email")
# Columns whose cell names a value; "since", "until" and "association_name" belong to one of them
VALUE_ROLES = ("status", "area", "function", "qualification")
# Columns whose header names a value and whose cell holds the day it began
SINCE_ROLES = {"status_since": "status", "area_since": "area", "function_since": "function"}

# Names of the roles on the page, in the order of the select
ROLE_LABELS: dict[str, object] = {
    "number": PERSON_FIELDS["member_number"],
    "last_name": PERSON_FIELDS["last_name"],
    "first_name": PERSON_FIELDS["first_name"],
    **{name: PERSON_FIELDS[name] for name in FIELD_ROLES},
    "phone": N_("Telefon"),
    "mobile": N_("Mobil"),
    "fax": N_("Fax"),
    "email": N_("E-Mail"),
    "status": N_("Status"),
    "status_since": N_("Status seit (Spaltenname ist der Status)"),
    "area": N_("Bereich"),
    "area_since": N_("Bereich seit (Spaltenname ist der Bereich)"),
    "function": N_("Funktion"),
    "function_since": N_("Funktion seit (Spaltenname ist die Funktion)"),
    "association_name": N_("Verbandsbezeichnung der Funktion"),
    "instrument": N_("Instrument"),
    "qualification": N_("Qualifikation"),
    "since": N_("Seit (gehört zur Spalte davor)"),
    "until": N_("Bis (gehört zur Spalte davor)"),
}

# Normalized headers and their role; Commusic and what spreadsheets usually call them. "Lfd. Nr."
# only counts the lines of a list and "Alter" follows from the birth date
HEADERS: dict[str, str] = {
    name: role
    for role, names in {
        IGNORE: ("lfdnr", "lfdnummer", "laufendenummer", "alter"),
        "number": ("nummer", "mitgliedsnummer", "mitgliedernummer", "mitgliedsnr", "mitgliednr"),
        "last_name": ("name", "nachname", "familienname", "zuname"),
        "first_name": ("vorname", "vornamen"),
        "salutation": ("anrede",),
        "birth_name": ("geburtsname", "maedchenname"),
        "birth_date": ("geburtsdatum", "geburtstag", "geboren", "geborenam", "gebdatum"),
        "birth_place": ("geburtsort",),
        "street": ("strasse", "strassehausnummer", "strasseundhausnummer", "strassenr", "adresse"),
        "postal_code": ("plz", "postleitzahl"),
        "city": ("ort", "wohnort", "stadt"),
        "district": ("ortsteil", "teilort"),
        "country": ("land",),
        "occupation": ("beruf",),
        "remark": ("kurznotiz", "bemerkung", "notiz"),
        "phone": ("telefon", "telefonnummer", "telefonprivat", "tel", "festnetz"),
        "mobile": ("mobil", "handy", "mobiltelefon", "mobilnummer", "handynummer"),
        "fax": ("fax", "telefax", "faxnummer"),
        "email": ("email", "emailadresse", "mail"),
        "status": ("status", "mitgliedsstatus", "mitgliedsart"),
        "area": ("bereich", "abteilung"),
        "function": ("funktion", "amt", "eigenebezeichnung"),
        "association_name": ("offizielleverbandsbezeichnung", "verbandsbezeichnung"),
        "instrument": ("instrument", "instrumente"),
        "qualification": ("qualifikation", "lehrgang", "abzeichen"),
        "since": ("seit", "ab", "von", "beginn"),
        "until": ("bis", "ende"),
    }.items()
    for name in names
}
# Normalized headers of the day somebody left or died
_LEAVING = {
    **dict.fromkeys(
        ("austritt", "austrittam", "austrittsdatum", "ausgetretenam"), StatusMeaning.LEFT
    ),
    **dict.fromkeys(("verstorbenam", "sterbedatum", "todesdatum"), StatusMeaning.DECEASED),
}
# The three lists Commusic writes per status: exactly these columns and one of the status
_COMMUSIC = {"lfdnr", "vorname", "name", "geburtsdatum", "alter", "instrument"}
_COMMUSIC_STATUS = {
    "aktivseit": StatusMeaning.ACTIVE,
    "ehrenmitgliedseit": StatusMeaning.HONORARY,
    "foerderndseit": StatusMeaning.SUPPORTING,
}
# Columns of which a person has one; what a second one says otherwise is lost
_SINGLE_ROLES = frozenset(
    {"number", "last_name", "first_name", "birth_date", "association_name", *FIELD_ROLES}
) - {"remark"}
# The name of a value with the word that makes the cell its first or last day
_NAMED_DAY = re.compile(r"(.*\S)\s+\(?(seit|ab|von|bis)\)?", re.IGNORECASE)
_GERMAN_DAY = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# A cell that only says "yes" or "no"; a workbook has "True" and "False" for its own yes and no
_MARKS = frozenset({"x", "ja", "j", "1", "yes", "y", "true", "wahr", "✓", "✔"})
_NO_MARKS = frozenset({"nein", "n", "0", "no", "false", "falsch", "-", "–", "—"}) | {
    f"kein{ending}" for ending in ("", "e", "er", "s")
}


class RefusedImportError(ImportFileError):
    """Files or choices of an import that are refused, with the field of the request."""

    def __init__(self, message: str, field: str) -> None:
        """Stores the message and what it is about.

        :param message: Text for the user.
        :param field: Field of the API, inside a list or an object the path to it.
        """
        super().__init__(message)
        self.field = field


@dataclass
class Value:
    """A status, area, function or qualification a row names.

    :ivar kind: One of ``VALUE_ROLES``.
    :ivar name: The name in the file.
    :ivar since: The day it began, ``None`` when the file does not say.
    :ivar association_name: What the association calls a function.
    :ivar meaning: What a status means when the header says so ("Austritt", lists of Commusic).
    :ivar column: Index of the column it belongs to.
    """

    kind: str
    name: str
    since: date | None = None
    association_name: str = ""
    meaning: StatusMeaning | None = None
    column: int = -1

    def same(self, other: Self) -> bool:
        """Tells whether two entries are about the same value.

        :param other: Another entry.
        :return: ``True`` for the same kind and name.
        """
        mine, others = normalize_header(self.name), normalize_header(other.name)
        return self.kind == other.kind and mine == others


@dataclass(frozen=True)
class End:
    """A cell that says or may say that a value no longer holds.

    :ivar value: The value; its kind is empty when only a header like "Aktiv bis" names it.
    :ivar cell: The cell.
    :ivar day: The last day, ``None`` when nobody can tell it.
    :ivar denied: Whether the cell is a plain no; for a leaving that means nothing has ended.
    """

    value: Value
    cell: str
    day: date | None = None
    denied: bool = False


@dataclass(frozen=True)
class _Column:
    """A column with what its header says.

    :ivar name: Name of the value in the header, e.g. ``Aktiv`` for "Aktiv seit"; for a last day
        empty when the header is only "Bis".
    :ivar meaning: See ``Value.meaning``.
    :ivar owner: For a first or last day the index of the column of the value before it.
    """

    index: int
    role: str
    header: str
    name: str
    meaning: StatusMeaning | None
    owner: int | None


@dataclass
class Row:
    """What one line of a file says about a person.

    :ivar key: ``<sheet>-<line>``, names the row in the form.
    :ivar source: File and line for the user.
    :ivar sheet: Index of the sheet.
    :ivar number: Member number, empty when the list has none.
    :ivar fields: Master data by column name; the birth date is kept apart.
    :ivar contacts: Kind and value.
    :ivar several: Whether the list may hold several rows of one person.
    :ivar tells: Whether any cell about a status, an area or a function is filled.
    :ivar ends: What says that a value is over or may be; it counts for all lists of the person.
    :ivar problems: What could not be read.
    """

    key: str
    source: str
    sheet: int
    number: str = ""
    first_name: str = ""
    last_name: str = ""
    birth_date: date | None = None
    fields: dict[str, str] = field(default_factory=dict)
    contacts: list[tuple[str, str]] = field(default_factory=list)
    values: list[Value] = field(default_factory=list)
    instruments: list[str] = field(default_factory=list)
    several: bool = False
    tells: bool = False
    ends: list[End] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        """The name as "Nachname, Vorname".

        :return: The name, empty when the row has none.
        """
        return ", ".join(part for part in (self.last_name, self.first_name) if part)


def parse_day(text: str) -> date | None:
    """Reads a day as Commusic (``TT.MM.JJJJ``) or a workbook (ISO) writes it.

    :param text: The cell.
    :return: The day, ``None`` when the text is none.
    """
    found = _GERMAN_DAY.fullmatch(text.strip())
    try:
        if found:
            return date(int(found[3]), int(found[2]), int(found[1]))
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


def _odd_year(cell: str, kind: str = "") -> str | None:
    """Tells what is wrong with a day that the card index would refuse, with its own rule (#1183).

    :param cell: The cell.
    :param kind: Kind of the value the day belongs to; only a course is no older than 1900.
    :return: Text for the user, ``None`` for a day that is fine and for a cell that is none.
    """
    day = parse_day(cell)
    return day_problem(day, historic=kind != "qualification") if day is not None else None


def _day_of(cell: str, kind: str) -> date | None:
    """Reads the day of a value; one with an impossible year counts as little as none.

    :param cell: The cell.
    :param kind: Kind of the value.
    :return: The day, ``None`` when it is none the card index takes.
    """
    return None if _odd_year(cell, kind) else parse_day(cell)


def _short(text: str) -> str:
    """Cuts a name to the length a value of a list may have.

    :param text: Cell or header.
    :return: The name with single spaces, at most 120 characters.
    """
    return " ".join(text.split())[:120]


def _is(cell: str, words: frozenset[str]) -> bool:
    """Tells whether a cell only says yes or no.

    :param cell: The cell.
    :param words: ``_MARKS`` for a yes, ``_NO_MARKS`` for a no.
    :return: ``True`` for one of the words.
    """
    return cell.strip().casefold() in words


def _split_header(header: str) -> tuple[str, str]:
    """Splits a header into the name of a value and the word for its day.

    :param header: E.g. ``Aktiv seit`` or ``Jugendkapelle``.
    :return: The name and ``seit``, ``ab``, ``von``, ``bis`` or nothing.
    """
    found = _NAMED_DAY.fullmatch(header.strip())
    return (_short(found[1]), found[2].lower()) if found else (_short(header), "")


def _fixed_statuses(headers: Sequence[str]) -> dict[str, StatusMeaning]:
    """Lists the headers that stand for a status whatever the club calls it.

    :param headers: All headers of a sheet; the lists of Commusic are known by all of them.
    :return: Meaning by normalized header.
    """
    keys = {normalize_header(header) for header in headers} - {""}
    for key, meaning in _COMMUSIC_STATUS.items():
        if keys == _COMMUSIC | {key}:
            return {**_LEAVING, key: meaning}
    return _LEAVING


def guess_role(
    header: str,
    fixed: Mapping[str, StatusMeaning],
    remembered: Mapping[str, str],
    names: Mapping[str, frozenset[str]],
) -> str:
    """Finds out what a column holds by its header.

    :param header: The header.
    :param fixed: See ``_fixed_statuses``.
    :param remembered: Roles chosen in an earlier import by normalized header.
    :param names: Normalized names of the values of the club by kind.
    :return: The role, empty for an unknown header and for a name two lists of the club have.
    """
    key = normalize_header(header)
    if key in remembered and (remembered[key] in ROLE_LABELS or remembered[key] == IGNORE):
        return remembered[key]
    if key in fixed:
        return "status_since"
    if key in HEADERS or not key:
        return HEADERS.get(key, IGNORE)
    name, word = _split_header(header)
    wanted = normalize_header(name)
    roles = [role for role, kind in SINCE_ROLES.items() if wanted in names.get(kind, ())]
    if len(roles) != 1:
        return IGNORE
    return "until" if word == "bis" else roles[0]


def guess_roles(
    sheets: Sequence[Sheet],
    remembered: Mapping[str, str],
    names: Mapping[str, frozenset[str]],
) -> list[list[str]]:
    """Finds out the roles of all columns, see ``guess_role``.

    :param sheets: The sheets.
    :param remembered: Roles chosen in an earlier import by normalized header.
    :param names: Normalized names of the values of the club by kind.
    :return: One role per column, by sheet.
    """
    found = []
    for sheet in sheets:
        fixed = _fixed_statuses(sheet.table.headers)
        roles: list[str] = []
        for header in sheet.table.headers:
            role = guess_role(header, fixed, remembered, names)
            # "Nummer" after "Straße" is rather the one of the house, unless the user has said so
            beside = roles[-1:] == ["street"] and normalize_header(header) == "nummer"
            beside = beside and "nummer" not in remembered
            roles.append(IGNORE if beside else role)
        found.append(roles)
    return found


def _columns(sheet: Sheet, roles: Sequence[str]) -> list[_Column]:
    """Reads the headers of a sheet.

    A first or last day belongs to the column of a value directly before it; only its other day and
    the name of the association may stand between them.

    :param sheet: The sheet.
    :param roles: Role per column.
    :return: The columns.
    """
    fixed = _fixed_statuses(sheet.table.headers)
    found = []
    owner: int | None = None
    for index, (raw, role) in enumerate(zip(sheet.table.headers, roles, strict=True)):
        # PostgreSQL takes no NUL character; a list saved as UTF-16 is full of them
        header = raw.replace("\0", "")
        name, word = _split_header(header)
        if role in VALUE_ROLES or role in SINCE_ROLES:
            owner = index
        elif role not in ("since", "until", "association_name"):
            owner = None
        if role == "until" and word != "bis":
            name = ""
        elif role != "until" and word == "bis":
            name = _short(header)
        meaning = fixed.get(normalize_header(header)) if role == "status_since" else None
        found.append(_Column(index, role, header, name, meaning, owner))
    return found


def _named_function(columns: Sequence[_Column], column: _Column) -> int | None:
    """Finds the function a name of the association belongs to.

    :param columns: The columns of a sheet.
    :param column: The column with the names of the association.
    :return: Index of the only column with functions; of several the one before, or the one after
        in a list that starts with the association. ``None`` when there is none.
    """
    functions = [other.index for other in columns if other.role == "function"]
    if len(functions) < 2:
        return next(iter(functions), None)
    if functions[0] < next(c.index for c in columns if c.role == "association_name"):
        return column.owner if column.owner in functions else None
    return next((index for index in functions if index > column.index), None)


def _loses(sheet: Sheet, columns: Sequence[_Column], column: _Column) -> bool:
    """Tells whether an earlier column of the same role wins against a column.

    :param sheet: The sheet.
    :param columns: Its columns.
    :param column: The column.
    :return: ``True`` when a row says something else in the second column.
    """
    before = [other for other in columns[: column.index] if other.role == column.role]
    if column.role == "association_name":
        mine = _named_function(columns, column)
        before = [other for other in before if _named_function(columns, other) == mine]
    for row in sheet.table.rows if before else ():
        first = next((row[other.index] for other in before if row[other.index]), "")
        if first and row[column.index] and first.casefold() != row[column.index].casefold():
            return True
    return False


def unused_columns(sheet: Sheet, roles: Sequence[str]) -> list[str]:
    """Names the columns with content that are left out, so nothing gets lost unnoticed.

    That is a column without a role, a first or last day without a value before it, and a second
    column of a field a person has only once.

    :param sheet: The sheet.
    :param roles: Role per column.
    :return: Their headers; without those that hold nothing of their own (line number, age).
    """
    columns = _columns(sheet, roles)
    return [
        column.header or _("(Spalte %(number)s)") % {"number": column.index + 1}
        for column in columns
        if any(row[column.index] for row in sheet.table.rows)
        and (
            (column.role == IGNORE and HEADERS.get(normalize_header(column.header)) != IGNORE)
            or (column.role == "since" and column.owner is None)
            or (column.role == "until" and column.owner is None and not column.name)
            or (column.role in _SINGLE_ROLES and _loses(sheet, columns, column))
        )
    ]


def _day(row: Row, header: str, cell: str) -> date | None:
    """Reads a day of a row and notes one that is none or has an impossible year.

    :param row: The row, gets the note.
    :param header: Header of the column.
    :param cell: The cell.
    :return: The day, ``None`` for a cell that is empty or not taken.
    """
    if not cell:
        return None
    if problem := _odd_year(cell):
        text = _("„{cell}“ in „{header}“ wird nicht übernommen.").format(cell=cell, header=header)
        row.problems.append(f"{text} {problem}")
        return None
    day = parse_day(cell)
    if day is None:
        row.problems.append(
            _("„{cell}“ in „{header}“ ist kein Datum (TT.MM.JJJJ).").format(
                cell=cell[:40], header=header
            )
        )
    return day


def _refuse(row: Row, column: _Column, cell: str, value: Value | None) -> None:
    """Notes a cell nobody can be sure about; its value does not come in.

    :param row: The row, gets the note.
    :param column: The column.
    :param cell: The cell.
    :param value: The value it is about, ``None`` when the row has none.
    """
    if value is None:
        text = _("„{cell}“ in „{header}“ gehört zu keinem Eintrag und wird nicht übernommen.")
    else:
        row.ends.append(End(value, cell))
        text = _("„{cell}“ in „{header}“ ist nicht eindeutig, „{name}“ wird nicht übernommen.")
    told = text.format(cell=cell[:40], header=column.header, name=value.name if value else "")
    problem = _odd_year(cell, value.kind if value else "")
    row.problems.append(f"{told} {problem}" if problem else told)


def _read_field(row: Row, role: str, header: str, cell: str) -> None:
    """Takes a cell about the person itself into a row.

    :param row: The row.
    :param role: Role of the column.
    :param header: Header of the column.
    :param cell: The cell, trimmed and not empty.
    """
    text = " ".join(cell.split())
    if role == "number":
        row.number = row.number or cell[:32]
    elif role in ("last_name", "first_name"):
        setattr(row, role, getattr(row, role) or text)
    elif role == "birth_date":
        day = _day(row, header, cell)
        if day is not None and day > today():
            row.problems.append(_("Das Geburtsdatum liegt in der Zukunft."))
        elif day is not None:
            row.birth_date = row.birth_date or day
    elif role == "remark":
        if text not in row.fields.get(role, "").split("; "):
            row.fields[role] = "; ".join(part for part in (row.fields.get(role), text) if part)
    elif role in FIELD_ROLES:
        row.fields.setdefault(role, text)
    elif role in CONTACT_ROLES and _is(cell, _NO_MARKS):
        return
    elif role == "email" and not _EMAIL.fullmatch(cell):
        row.problems.append(_("„{cell}“ ist keine gültige E-Mail-Adresse.").format(cell=cell[:60]))
    elif role in CONTACT_ROLES and re.search(r"\w", cell):
        row.contacts.append((role, text))
    elif role == "instrument" and not _is(cell, _NO_MARKS):
        row.instruments.append(text[:300])


def _read_values(row: Row, columns: Sequence[_Column], cells: Sequence[str]) -> None:
    """Takes the statuses, areas, functions and qualifications of a line into a row.

    :param row: The row.
    :param columns: The columns.
    :param cells: Cell per column, trimmed.
    """
    denied: list[tuple[_Column, Value]] = []
    for column, cell in zip(columns, cells, strict=True):
        kind = SINCE_ROLES.get(column.role, column.role)
        if not cell or kind not in VALUE_ROLES:
            continue
        row.tells = row.tells or kind != "qualification"
        if column.role in VALUE_ROLES:
            if not _is(cell, _NO_MARKS):
                row.values.append(Value(kind, _short(cell), column=column.index))
            continue
        day = _day_of(cell, kind)
        value = Value(kind, column.name, day, meaning=column.meaning, column=column.index)
        if day is not None or _is(cell, _MARKS):
            row.values.append(value)
        elif _is(cell, _NO_MARKS):
            denied.append((column, value))
            row.ends.append(End(value, cell, denied=True))
        else:
            _refuse(row, column, cell, value)
    for column, value in denied:
        if any(value.same(other) for other in row.values):
            _refuse(row, column, cells[column.index], value)


def _read_association(row: Row, columns: Sequence[_Column], cells: Sequence[str]) -> None:
    """Gives the function a cell names the name the association has for it.

    :param row: The row; its values are read already.
    :param columns: The columns.
    :param cells: Cell per column, trimmed.
    """
    for column, cell in zip(columns, cells, strict=True):
        if column.role != "association_name" or not cell or _is(cell, _NO_MARKS):
            continue
        own = _named_function(columns, column)
        function = next((value for value in row.values if value.column == own), None)
        if function is None and own is None and any(c.role == "function" for c in columns):
            _refuse(row, column, cell, None)
            continue
        if function is None:
            # An office the club has no name of its own for
            function = Value("function", _short(cell), column=column.index if own is None else own)
            row.values.append(function)
        function.association_name = function.association_name or _short(cell)


def _read_days(row: Row, columns: Sequence[_Column], cells: Sequence[str]) -> None:
    """Adds first days to the values of a row and takes out what has ended or is not certain.

    :param row: The row; its values are read already.
    :param columns: The columns.
    :param cells: Cell per column, trimmed.
    """
    for column, cell in zip(columns, cells, strict=True):
        if column.role not in ("since", "until") or not cell or _is(cell, _NO_MARKS):
            continue
        # "Aktiv bis" names its value, "Bis" belongs to the column before
        named = normalize_header(column.name) if column.role == "until" else ""
        owner = columns[column.owner] if column.owner is not None else None
        owned = next((v for v in row.values if v.column == column.owner), None)
        value = next((v for v in row.values if normalize_header(v.name) == named), None)
        # Something is said about a status, an area or a function, so nobody asks for one
        row.tells = row.tells or bool(named or (owner and owner.role != "qualification"))
        if value is None and not named:
            value = owned
        if value is None and owned is not None:
            # "Aktiv bis" beside another status
            _refuse(row, column, cell, owned)
        if value is None and named:
            value = Value("", column.name)
        elif value is None and column.role == "until" and owner and owner.role in SINCE_ROLES:
            value = Value(SINCE_ROLES[owner.role], owner.name, meaning=owner.meaning)
        if value is None:
            if owner is not None:
                _refuse(row, column, cell, None)
            continue
        if column.role == "until" and cell.casefold() == "heute":
            continue
        day = _day_of(cell, value.kind)
        if day is None and column.role == "until" and (parse_day(cell) or today()) > today():
            # "31.12.9999" stands for no end; the end is only told, never stored
            day = parse_day(cell)
        if day is None or (column.role == "since" and value.since not in (None, day)):
            _refuse(row, column, cell, value)
        elif column.role == "since":
            value.since = day
        elif day < today():
            row.ends.append(End(value, cell, day))
            row.problems.append(
                _("„{name}“ endete am {day} und wird nicht übernommen.").format(
                    name=value.name, day=format_day(day)
                )
            )
        else:
            row.problems.append(
                _("„{name}“ endet am {day}. Das Ende wird nicht übernommen, trage es nach.").format(
                    name=value.name, day=format_day(day)
                )
            )
    # An end before the first day proves nothing about what began between the two
    row.ends = [
        replace(end, day=None) if end.day and (end.value.since or end.day) > end.day else end
        for end in row.ends
    ]
    over = [end.value for end in row.ends if not end.denied]
    row.values = [value for value in row.values if not any(value.same(other) for other in over)]


def read_rows(sheets: Sequence[Sheet], roles: Sequence[Sequence[str]]) -> list[Row]:
    """Reads all rows of all sheets.

    :param sheets: The sheets.
    :param roles: One role per column, by sheet.
    :return: The rows in the order of the files, also those without a name; no empty lines.
    """
    rows = []
    for index, (sheet, chosen) in enumerate(zip(sheets, roles, strict=True)):
        columns = _columns(sheet, chosen)
        # Offices and courses have a line each, a status or an area is said once per person
        several = any(role in ("function", "qualification") for role in chosen)
        for line, raw in enumerate(sheet.table.rows, start=2):
            if not any(raw):
                continue
            cells = [cell.replace("\0", "").strip() for cell in raw]
            row = Row(
                key=f"{index}-{line}",
                source=_("{sheet}, Zeile {line}").format(sheet=sheet.name, line=line),
                sheet=index,
                several=several,
            )
            for column, cell in zip(columns, cells, strict=True):
                if cell:
                    _read_field(row, column.role, column.header, cell)
            _read_values(row, columns, cells)
            _read_association(row, columns, cells)
            _read_days(row, columns, cells)
            rows.append(row)
    return rows
