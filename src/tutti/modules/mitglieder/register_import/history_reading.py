# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the workbook with the history of members (#1376).

Unlike the lists of ``reading``, where every program names its columns differently, this workbook
has a format of its own: one sheet per subject, one row per fact, joined to the people by their
member number. Whoever changes from another program writes it once, so nothing has to be guessed: a
sheet or column nobody knows is named and left out. For Commusic ``scripts/commusic.py`` writes it.

A row may also carry the name of the person. The service compares it with the card index, so a
wrong number does not hand the history of one member to another.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from tutti.date_limits import day_problem
from tutti.i18n import _
from tutti.iban import normalize_iban, valid_iban
from tutti.models import HonourIssuer, PaymentMethod
from tutti.modules.mitglieder.fees import RegisterFeeError, parse_amount
from tutti.modules.mitglieder.register_import.reading import RefusedImportError, parse_day
from tutti.table_import import Sheet, normalize_header

# Longest remark of a period, an honour, a qualification or a fee
MAX_REMARK = 255
# Columns every sheet may have
_PERSON = {
    "number": ("mitgliedsnummer", "nummer", "mitgliedsnr"),
    "last_name": ("nachname", "name"),
    "first_name": ("vorname",),
}
_REMARK = {"remark": ("bemerkung",)}
_SPAN = {"since": ("von", "seit", "beginn"), "until": ("bis", "ende")}


@dataclass(frozen=True)
class SheetKind:
    """A sheet of the workbook.

    :ivar names: Normalized names of the sheet.
    :ivar columns: Normalized headers by column.
    :ivar needed: Columns without which the sheet says nothing.
    """

    names: tuple[str, ...]
    columns: dict[str, tuple[str, ...]]
    needed: tuple[str, ...]


SHEETS: dict[str, SheetKind] = {
    "details": SheetKind(
        ("angaben",),
        {
            "marital_status": ("familienstand",),
            "wedding_date": ("hochzeitstag", "hochzeit"),
            "memo": ("notiz", "notizen"),
        },
        (),
    ),
    "period": SheetKind(
        ("zeitraeume",),
        {
            "kind": ("art",),
            "name": ("wert",),
            **_SPAN,
            "counts": ("zaehltfuerehrungen",),
            **_REMARK,
        },
        ("kind", "name"),
    ),
    "honour": SheetKind(
        ("ehrungen",),
        {
            "name": ("ehrung",),
            "since": ("verliehenam", "datum"),
            "occasion": ("anlass",),
            "issuer": ("verliehenvon",),
            **_REMARK,
        },
        ("name", "since"),
    ),
    "qualification": SheetKind(
        ("qualifikationen",),
        {
            "name": ("qualifikation",),
            "since": ("erworbenam", "datum"),
            "until": ("gueltigbis",),
            **_REMARK,
        },
        ("name",),
    ),
    "relation": SheetKind(
        ("beziehungen",),
        {"name": ("beziehung",), "other": ("anderemitgliedsnummer",)},
        ("name", "other"),
    ),
    "fee": SheetKind(
        ("beitraege",),
        {
            "name": ("beitragsart", "beitrag"),
            "amount": ("betrag",),
            "exempt": ("befreit",),
            **_SPAN,
            **_REMARK,
        },
        ("name",),
    ),
    "bank": SheetKind(
        ("bankdaten",),
        {
            "method": ("zahlungsart",),
            "iban": ("iban",),
            "bic": ("bic",),
            "holder": ("kontoinhaber",),
            "reference": ("mandatsreferenz",),
            "mandate_date": ("mandatvom", "mandatsdatum"),
            "last_used": ("mandatzuletztgenutzt", "letztereinzug"),
            # Who the mandate was given to, empty for the club itself (#1391)
            "legal_entity": ("rechtstraeger",),
        },
        (),
    ),
}
# Only for whoever may see fees and bank data
FEE_KINDS = frozenset({"fee", "bank"})
PERIOD_NAMES = {
    "status": "status",
    "bereich": "area",
    "funktion": "function",
    "instrument": "instrument",
}
_ISSUERS = {issuer.value: issuer for issuer in HonourIssuer}
_METHODS = {
    "lastschrift": PaymentMethod.DIRECT_DEBIT,
    "sepalastschrift": PaymentMethod.DIRECT_DEBIT,
    "ueberweisung": PaymentMethod.TRANSFER,
    "bar": PaymentMethod.CASH,
}
_YES = frozenset({"ja", "j", "x", "1", "true", "wahr"})
_NO = frozenset({"nein", "n", "0", "false", "falsch"})


@dataclass
class Fact:
    """What one row says about a person.

    :ivar kind: ``details``, ``status``, ``area``, ``function``, ``instrument``, ``honour``,
        ``qualification``, ``relation``, ``fee`` or ``bank``.
    :ivar source: Sheet and line for the user.
    :ivar name: Name of the value, honour, relation or fee kind; empty for details and bank data.
    :ivar since: First day, or the day of an award.
    :ivar until: Last day.
    :ivar data: What only this kind has, already checked.
    """

    kind: str
    source: str
    number: str
    last_name: str = ""
    first_name: str = ""
    name: str = ""
    since: date | None = None
    until: date | None = None
    remark: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Reading:
    """The workbook as facts.

    :ivar kinds: Kind of each sheet, empty for one nobody knows.
    :ivar problems: Row and reason of what could not be read.
    :ivar notices: Sheets and columns that are left out.
    """

    kinds: list[str]
    facts: list[Fact] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


class _RowError(ValueError):
    """A row that cannot be read; the message is meant for the user."""


def sheet_kind(name: str) -> str:
    """Finds out what a sheet is about by its name.

    :param name: Name of the sheet, with the name of the file before it when there are several.
    :return: Key of ``SHEETS``, empty for an unknown one.
    """
    # File names from a Mac may spell an umlaut as two characters
    wanted = normalize_header(unicodedata.normalize("NFC", name.rsplit("·", 1)[-1]))
    return next((kind for kind, sheet in SHEETS.items() if wanted in sheet.names), "")


def _day(text: str, *, historic: bool = True) -> date | None:
    """Reads a day.

    :param text: The cell.
    :param historic: Whether a day before 1900 is possible.
    :return: The day, ``None`` for an empty cell.
    :raises _RowError: For text that is no day or a year the card index refuses.
    """
    if not text:
        return None
    day = parse_day(text)
    if day is None:
        raise _RowError(_("„{cell}“ ist kein Datum.").format(cell=text[:40]))
    problem = day_problem(day, historic=historic)
    if problem:
        raise _RowError(problem)
    return day


def _flag(text: str) -> bool | None:
    """Reads a yes or a no.

    :param text: The cell.
    :return: The answer, ``None`` for an empty cell.
    :raises _RowError: For anything else.
    """
    word = text.casefold()
    if not word:
        return None
    if word not in _YES | _NO:
        raise _RowError(_("„{cell}“ ist weder Ja noch Nein.").format(cell=text[:40]))
    return word in _YES


def _choice(text: str, words: dict[str, Any]) -> Any:
    """Reads a word of a fixed list.

    :param text: The cell.
    :param words: Meaning by normalized word.
    :return: The meaning, ``None`` for an empty cell.
    :raises _RowError: For a word that is not in the list.
    """
    if not text:
        return None
    try:
        return words[normalize_header(text)]
    except KeyError as error:
        raise _RowError(_("„{cell}“ ist nicht bekannt.").format(cell=text[:40])) from error


def _amount(text: str) -> Decimal | None:
    """Reads an amount.

    :param text: The cell.
    :return: The amount, ``None`` for an empty cell.
    :raises _RowError: For text that is no amount.
    """
    if not text:
        return None
    try:
        return parse_amount(text)
    except RegisterFeeError as error:
        raise _RowError(str(error)) from error


def _bank(cells: dict[str, str]) -> dict[str, Any]:
    """Reads the bank data of a row.

    :param cells: Text by column.
    :return: The fields of ``fees.set_bank`` and ``legal_entity``, the one the mandate is for.
    :raises _RowError: For a wrong IBAN or day, or a mandate without an account.
    """
    iban = normalize_iban(cells["iban"])
    if iban and not valid_iban(iban):
        raise _RowError(_("Die IBAN ist ungültig."))
    data: dict[str, Any] = {
        "payment_method": _choice(cells["method"], _METHODS),
        "iban": iban,
        "bic": cells["bic"],
        "holder_name": cells["holder"],
        "mandate_reference": cells["reference"],
        "mandate_date": _day(cells["mandate_date"], historic=False),
        "mandate_last_used": _day(cells["last_used"], historic=False),
    }
    entity = " ".join(cells["legal_entity"].split())
    # A mandate for a further legal entity may rely on the account another row brings
    if (
        not iban
        and not entity
        and any(data[key] for key in ("mandate_reference", "mandate_date", "mandate_last_used"))
    ):
        raise _RowError(_("Zum Mandat fehlt die IBAN."))
    signed, used = data["mandate_date"], data["mandate_last_used"]
    if used and (signed is None or used < signed):
        raise _RowError(_("Der letzte Einzug liegt vor dem Mandat, oder dessen Tag fehlt."))
    found = {key: value for key, value in data.items() if value}
    if not found:
        raise _RowError(_("Die Zeile enthält keine Angaben."))
    return found | ({"legal_entity": entity} if entity else {})


def _details(cells: dict[str, str]) -> dict[str, Any]:
    """Reads the further master data of a row.

    :param cells: Text by column.
    :return: Value by field, only the ones given.
    :raises _RowError: For a wrong day.
    """
    data = {
        "marital_status": cells["marital_status"],
        "wedding_date": _day(cells["wedding_date"]),
        "memo": cells["memo"],
    }
    return {key: value for key, value in data.items() if value}


def _fact(sheet: str, source: str, cells: dict[str, str]) -> Fact:
    """Reads one row.

    :param sheet: Key of ``SHEETS``.
    :param source: Sheet and line for the user.
    :param cells: Text by column, empty for a column that is missing.
    :return: The fact.
    :raises _RowError: For a row that cannot be used.
    """
    for column in ("number", *SHEETS[sheet].needed):
        if not cells[column]:
            raise _RowError(_("Eine nötige Angabe fehlt."))
    fact = Fact(sheet, source, cells["number"], cells["last_name"], cells["first_name"])
    fact.name = " ".join(cells.get("name", "").split())
    fact.remark = cells.get("remark", "")
    if len(fact.remark) > MAX_REMARK:
        raise _RowError(_("Die Bemerkung ist länger als {max} Zeichen.").format(max=MAX_REMARK))
    # A course is never older than 1900, everything else may be
    historic = sheet != "qualification"
    fact.since = _day(cells.get("since", ""), historic=historic)
    fact.until = _day(cells.get("until", ""), historic=historic)
    if fact.since and fact.until and fact.until < fact.since:
        raise _RowError(_("Das Ende liegt vor dem Beginn."))
    if sheet == "period":
        fact.kind = _choice(cells["kind"], PERIOD_NAMES)
        if fact.kind == "status":
            fact.data["counts_for_honours"] = _flag(cells["counts"])
    elif sheet == "honour":
        fact.data = {
            "occasion": cells["occasion"],
            "issuer": _choice(cells["issuer"], _ISSUERS),
        }
    elif sheet == "relation":
        fact.data["other"] = cells["other"]
    elif sheet == "fee":
        fact.data = {"amount": _amount(cells["amount"]), "exempt": bool(_flag(cells["exempt"]))}
    elif sheet == "bank":
        fact.data = _bank(cells)
    elif sheet == "details":
        fact.data = _details(cells)
    return fact


def _columns(sheet: Sheet, kind: str) -> dict[str, int]:
    """Finds the columns of a sheet by their headers.

    :param sheet: The sheet.
    :param kind: Key of ``SHEETS``.
    :return: Index by column, the first one when a header stands there twice.
    :raises RefusedImportError: When a needed column is missing.
    """
    wanted = {**_PERSON, **SHEETS[kind].columns}
    headers = [normalize_header(header) for header in sheet.table.headers]
    found = {
        column: next(index for index, header in enumerate(headers) if header in names)
        for column, names in wanted.items()
        if any(header in names for header in headers)
    }
    if any(column not in found for column in ("number", *SHEETS[kind].needed)):
        raise RefusedImportError(
            _("Im Blatt „{sheet}“ fehlt eine nötige Spalte.").format(sheet=sheet.name), "files"
        )
    return found


def read_facts(sheets: Sequence[Sheet]) -> Reading:
    """Reads all sheets.

    :param sheets: The sheets of the uploaded files.
    :return: The facts and what was left out.
    :raises RefusedImportError: When no sheet is known or a known one misses a needed column.
    """
    reading = Reading([sheet_kind(sheet.name) for sheet in sheets])
    if not any(reading.kinds):
        raise RefusedImportError(
            _(
                "Kein Blatt hat einen bekannten Namen. Möglich sind Angaben, Zeiträume, Ehrungen, "
                "Qualifikationen, Beziehungen, Beiträge und Bankdaten."
            ),
            "files",
        )
    for sheet, kind in zip(sheets, reading.kinds, strict=True):
        if not kind:
            reading.notices.append(
                _("Das Blatt „{sheet}“ ist nicht bekannt und bleibt weg.").format(sheet=sheet.name)
            )
            continue
        columns = _columns(sheet, kind)
        unused = [
            header
            for index, header in enumerate(sheet.table.headers)
            if header and index not in columns.values()
        ]
        if unused:
            reading.notices.append(
                _("Nicht übernommene Spalten in „{sheet}“: {columns}").format(
                    sheet=sheet.name, columns=", ".join(unused)
                )
            )
        for line, row in enumerate(sheet.table.rows, start=2):
            # PostgreSQL takes no NUL character
            texts = [cell.replace("\0", "").strip() for cell in row]
            if not any(texts):
                continue
            cells = {
                column: texts[columns[column]] if column in columns else ""
                for column in (*_PERSON, *SHEETS[kind].columns)
            }
            source = _("{sheet}, Zeile {line}").format(sheet=sheet.name, line=line)
            try:
                reading.facts.append(_fact(kind, source, cells))
            except _RowError as error:
                reading.problems.append((source, str(error)))
    return reading
