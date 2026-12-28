# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the workbook with the books of another program (#1377).

The format is Tutti's own, because every program names its columns differently: a sheet with the
money accounts, one with the ledger accounts, one with the balances per year and any number of
sheets with entries, whose names begin with "Buchungen" (one per year keeps them below the limit of
a sheet). For Commusic ``scripts/commusic.py`` writes it.

An entry is one row per part. Rows of a year with the same number belong together. The sign tells
where the money goes: what comes in is positive, what goes out negative.

Everything that cannot be read is a problem and stops the import, a sheet or column nobody knows
is only named.
"""

import base64
import json
import re
import unicodedata
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from tutti.amounts import plain_amount
from tutti.date_limits import day_problem
from tutti.i18n import _
from tutti.models import LedgerKind, MoneyAccountKind, Sphere
from tutti.modules.buchhaltung.entries import LINE_TEXT_LIMIT, TEXT_LIMITS
from tutti.modules.buchhaltung.setup import MAX_AMOUNT
from tutti.modules.buchhaltung.tax import CENT
from tutti.table_import import (
    ImportFileError,
    Sheet,
    normalize_header,
    parse_workbook,
    sheets_from_json,
)

# Rows of the whole workbook; thirty years of a busy club
MAX_TOTAL_ROWS = 20_000
# Largest hidden field with the workbook, and what it may unpack to
MAX_PACKED = 1_000_000
MAX_UNPACKED = 10 * 1024 * 1024
# Longest number of an account and longest name the file may have
NUMBER_LENGTH = 20
NAME_LENGTH = 100
_DAY = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_NUMBER_PARTS = re.compile(r"\d+|\D+")

MONEY, LEDGER, BALANCE, ENTRY = "money", "ledger", "balance", "entry"


@dataclass(frozen=True)
class SheetKind:
    """A sheet of the workbook.

    :ivar columns: Normalized headers by column.
    :ivar needed: Columns without which the sheet says nothing.
    """

    columns: dict[str, tuple[str, ...]]
    needed: tuple[str, ...]


SHEETS = {
    MONEY: SheetKind(
        {
            "number": ("konto", "kontonummer", "nummer"),
            "name": ("name", "bezeichnung"),
            "kind": ("art",),
        },
        ("number", "name"),
    ),
    LEDGER: SheetKind(
        {
            "number": ("konto", "kontonummer", "nummer"),
            "name": ("name", "bezeichnung"),
            "kind": ("art",),
            "sphere": ("bereich",),
        },
        ("number", "name", "kind"),
    ),
    BALANCE: SheetKind(
        {
            "year": ("jahr", "geschaeftsjahr"),
            "money": ("geldkonto", "konto"),
            "opening": ("anfangsbestand",),
            "closing": ("endbestand",),
        },
        ("year", "money", "opening"),
    ),
    ENTRY: SheetKind(
        {
            "document": ("beleg", "belegnr", "belegnummer"),
            "day": ("datum", "buchungsdatum"),
            "money": ("geldkonto",),
            "amount": ("betrag",),
            "ledger": ("sachkonto",),
            "transfer": ("umbuchungauf", "gegenkonto"),
            "sphere": ("bereich",),
            "tax_rate": ("steuersatz",),
            "center": ("kostenstelle",),
            "text": ("text", "buchungstext"),
            "counterparty": ("zahlungspartner",),
            "remark": ("bemerkung",),
        },
        ("day", "money", "amount"),
    ),
}
_SHEET_NAMES = {"geldkonten": MONEY, "sachkonten": LEDGER, "anfangsbestaende": BALANCE}
_MONEY_KINDS = {
    "bank": MoneyAccountKind.BANK,
    "bankkonto": MoneyAccountKind.BANK,
    "kasse": MoneyAccountKind.CASH,
    "barkasse": MoneyAccountKind.CASH,
    "paypal": MoneyAccountKind.PAYPAL,
    "sonstiges": MoneyAccountKind.OTHER,
}
_LEDGER_KINDS = {
    "einnahme": LedgerKind.INCOME,
    "einnahmen": LedgerKind.INCOME,
    "ausgabe": LedgerKind.EXPENSE,
    "ausgaben": LedgerKind.EXPENSE,
    "anschaffung": LedgerKind.ASSET,
    "anschaffungen": LedgerKind.ASSET,
    "durchlaufend": LedgerKind.TRANSIT,
    "umsatzsteuer": LedgerKind.TAX,
}
_SPHERES = {
    "ideell": Sphere.IDEAL,
    "ideellerbereich": Sphere.IDEAL,
    "vermoegensverwaltung": Sphere.ASSET_MANAGEMENT,
    "zweckbetrieb": Sphere.PURPOSE_BUSINESS,
    "wirtschaftlichergeschaeftsbetrieb": Sphere.COMMERCIAL,
}


@dataclass(frozen=True)
class MoneySource:
    """A money account of the other program."""

    number: str
    name: str
    kind: MoneyAccountKind


@dataclass(frozen=True)
class LedgerSource:
    """A ledger account of the other program.

    :ivar sphere: Usual sphere, a row may name another one.
    """

    number: str
    name: str
    kind: LedgerKind
    sphere: Sphere | None


@dataclass(frozen=True)
class BalanceSource:
    """What a money account held in a fiscal year.

    :ivar year: Calendar year the fiscal year begins in.
    :ivar closing: What the other program says it held at the end, ``None`` when it does not.
    """

    source: str
    year: int
    money: str
    opening: Decimal
    closing: Decimal | None


@dataclass(frozen=True)
class RowSource:
    """One part of an entry; it names a ledger account or the money account of a transfer.

    :ivar amount: Positive for money that comes in.
    :ivar tax_rate: Percent, ``None`` when the row says nothing.
    """

    source: str
    document: str
    day: date
    money: str
    amount: Decimal
    ledger: str
    transfer: str
    sphere: Sphere | None
    tax_rate: Decimal | None
    center: str
    text: str
    counterparty: str
    remark: str


@dataclass
class Reading:
    """The workbook.

    :ivar kinds: Kind of each sheet, empty for one nobody knows.
    :ivar problems: Row and reason of what cannot be read.
    :ivar notices: Sheets and columns that are left out.
    :ivar empty_rows: How many entries have no amount; they move no money.
    """

    kinds: list[str]
    money: dict[str, MoneySource] = field(default_factory=dict)
    ledgers: dict[str, LedgerSource] = field(default_factory=dict)
    balances: list[BalanceSource] = field(default_factory=list)
    rows: list[RowSource] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    empty_rows: int = 0


class _RowError(ValueError):
    """A row that cannot be read; the message is meant for the user."""


def read_file(name: str, content: bytes) -> tuple[Sheet, ...]:
    """Reads the uploaded workbook.

    :param name: Name of the file.
    :param content: Its content.
    :return: The sheets.
    :raises ImportFileError: For anything but an Excel workbook, or one over the limits.
    """
    if not name.lower().endswith(".xlsx"):
        raise ImportFileError(_("Bitte wähle eine Excel-Datei (.xlsx)."))
    return parse_workbook(name, content, whole=True, max_rows=MAX_TOTAL_ROWS)


def restore(data: object) -> tuple[Sheet, ...]:
    """Restores the workbook the review page carries.

    :param data: The sheets as JSON, possibly tampered with.
    :return: The sheets.
    :raises ImportFileError: When it is broken or over a limit.
    """
    return sheets_from_json(data, max_rows=MAX_TOTAL_ROWS, whole=True)


def pack(sheets: Sequence[Sheet]) -> str:
    """Writes the workbook for the hidden field that carries it to the next step.

    A form field holds at most 1 MiB, percent-encoded. The books of twenty years are larger, so
    the text is compressed.

    :param sheets: The workbook.
    :return: Text for ``unpack``.
    :raises ImportFileError: When it is too large even so.
    """
    plain = json.dumps([sheet.to_json() for sheet in sheets], ensure_ascii=False).encode()
    packed = base64.urlsafe_b64encode(zlib.compress(plain, 9)).decode().rstrip("=")
    if len(packed) > MAX_PACKED or len(plain) > MAX_UNPACKED:
        raise ImportFileError(_("Die Datei ist zu groß. Teile sie nach Jahren auf."))
    return packed


def unpack(text: str) -> tuple[Sheet, ...]:
    """Restores the workbook from the hidden field.

    :param text: Text of ``pack``, possibly tampered with.
    :return: The sheets.
    :raises ImportFileError: When the field is missing, broken or over a limit.
    """
    unpacker = zlib.decompressobj()
    try:
        content = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        # A few bytes can stand for gigabytes, so it stops at the limit
        plain = unpacker.decompress(content, MAX_UNPACKED)
        if not unpacker.eof:
            raise ValueError("incomplete")
        data = json.loads(plain)
    except (ValueError, zlib.error) as error:
        raise ImportFileError(
            _("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")
        ) from error
    return restore(data)


def sheet_kind(name: str) -> str:
    """Finds out what a sheet is about by its name.

    :param name: Name of the sheet.
    :return: Key of ``SHEETS``, empty for an unknown one.
    """
    # Names from a Mac may spell an umlaut as two characters
    wanted = normalize_header(unicodedata.normalize("NFC", name))
    return ENTRY if wanted.startswith("buchungen") else _SHEET_NAMES.get(wanted, "")


def number_order(text: str) -> tuple[tuple[int, int, str], ...]:
    """Sorts numbers with letters the way people count: 9 before 10, 10 before 10a.

    :param text: The number.
    :return: The key.
    """
    return tuple(
        (0, int(part), "") if part.isdecimal() else (1, 0, part)
        for part in _NUMBER_PARTS.findall(text)
    )


# ---- cells -------------------------------------------------------------------------------------


def _day(text: str) -> date:
    """Reads a day.

    :param text: ``2004-03-01`` or ``1.3.2004``.
    :return: The day.
    :raises _RowError: For text that is no day or a year the books refuse.
    """
    try:
        found = _DAY.fullmatch(text)
        day = (
            date(int(found[3]), int(found[2]), int(found[1])) if found else date.fromisoformat(text)
        )
    except ValueError as error:
        raise _RowError(_("„{cell}“ ist kein Datum.").format(cell=text[:40])) from error
    if problem := day_problem(day):
        raise _RowError(problem)
    return day


def _amount(text: str) -> Decimal:
    """Reads an amount in euros.

    :param text: The cell; a calculated cell may carry a rounding error far behind the cents.
    :return: The amount in cents, zero is allowed.
    :raises _RowError: For text that is no amount.
    """
    try:
        amount = Decimal(plain_amount(text))
        if not amount.is_finite() or abs(amount) > MAX_AMOUNT:
            raise InvalidOperation
        exact = amount.quantize(CENT)
        if abs(amount - exact) > Decimal("0.0001"):
            raise InvalidOperation
    except InvalidOperation as error:
        raise _RowError(
            _("„{cell}“ ist kein Betrag in Euro und Cent.").format(cell=text[:40])
        ) from error
    return exact


def _rate(text: str) -> Decimal | None:
    """Reads a tax rate.

    :param text: ``19``, ``19 %`` or ``0``.
    :return: Percent, ``None`` for an empty cell.
    :raises _RowError: For anything that is no rate.
    """
    if not text:
        return None
    try:
        rate = Decimal(plain_amount(text.replace("%", "")))
        if not rate.is_finite() or not 0 <= rate < 100 or rate != rate.quantize(CENT):
            raise InvalidOperation
    except InvalidOperation as error:
        raise _RowError(_("„{cell}“ ist kein Steuersatz.").format(cell=text[:40])) from error
    # An Excel cell formatted as percent arrives as 0.19
    if 0 < rate < 1:
        raise _RowError(
            _("„{cell}“ ist kein Steuersatz. Schreibe 19 für 19 Prozent.").format(cell=text[:40])
        )
    return rate.quantize(CENT)


def _choice[T](text: str, words: dict[str, T]) -> T | None:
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


def _short(text: str, limit: int) -> str:
    """Checks the length of a text.

    :param text: The cell.
    :param limit: Longest text.
    :return: The text with single spaces.
    :raises _RowError: When it is too long.
    """
    text = " ".join(text.split())
    if len(text) > limit:
        raise _RowError(_("„{cell}…“ ist zu lang.").format(cell=text[:40]))
    return text


# ---- rows --------------------------------------------------------------------------------------


def _read_money(reading: Reading, _source: str, cells: dict[str, str]) -> None:
    """Reads a money account.

    :param reading: Gets the account.
    :param _source: Sheet and line.
    :param cells: Text by column.
    :raises _RowError: For a row that cannot be used.
    """
    number = _short(cells["number"], NUMBER_LENGTH)
    if number in reading.money or number in reading.ledgers:
        raise _RowError(_("Das Konto {number} steht zweimal da.").format(number=number))
    kind = _choice(cells["kind"], _MONEY_KINDS) or MoneyAccountKind.OTHER
    reading.money[number] = MoneySource(number, _short(cells["name"], NAME_LENGTH), kind)


def _read_ledger(reading: Reading, _source: str, cells: dict[str, str]) -> None:
    """Reads a ledger account.

    :param reading: Gets the account.
    :param _source: Sheet and line.
    :param cells: Text by column.
    :raises _RowError: For a row that cannot be used.
    """
    number = _short(cells["number"], NUMBER_LENGTH)
    if number in reading.money or number in reading.ledgers:
        raise _RowError(_("Das Konto {number} steht zweimal da.").format(number=number))
    kind = _choice(cells["kind"], _LEDGER_KINDS)
    assert kind is not None
    reading.ledgers[number] = LedgerSource(
        number, _short(cells["name"], NAME_LENGTH), kind, _choice(cells["sphere"], _SPHERES)
    )


def _read_balance(reading: Reading, source: str, cells: dict[str, str]) -> None:
    """Reads what a money account held.

    :param reading: Gets the balance.
    :param source: Sheet and line.
    :param cells: Text by column.
    :raises _RowError: For a row that cannot be used.
    """
    if not re.fullmatch(r"(19|20)\d\d", cells["year"]):
        raise _RowError(_("„{cell}“ ist kein Jahr.").format(cell=cells["year"][:40]))
    year, money = int(cells["year"]), cells["money"]
    if any((row.year, row.money) == (year, money) for row in reading.balances):
        raise _RowError(_("Das Konto {number} steht zweimal da.").format(number=money))
    closing = _amount(cells["closing"]) if cells["closing"] else None
    reading.balances.append(BalanceSource(source, year, money, _amount(cells["opening"]), closing))


def _read_entry(reading: Reading, source: str, cells: dict[str, str]) -> None:
    """Reads a part of an entry.

    :param reading: Gets the row.
    :param source: Sheet and line.
    :param cells: Text by column.
    :raises _RowError: For a row that cannot be used.
    """
    amount = _amount(cells["amount"])
    if amount and bool(cells["ledger"]) == bool(cells["transfer"]):
        raise _RowError(_("Nötig ist ein Sachkonto oder ein Konto unter „Umbuchung auf“."))
    if cells["transfer"] and cells["transfer"] == cells["money"]:
        raise _RowError(_("Eine Umbuchung braucht zwei verschiedene Geldkonten."))
    row = RowSource(
        source=source,
        document=_short(cells["document"], TEXT_LIMITS["document_number"]),
        day=_day(cells["day"]),
        money=cells["money"],
        amount=amount,
        ledger=cells["ledger"],
        transfer=cells["transfer"],
        sphere=_choice(cells["sphere"], _SPHERES),
        tax_rate=_rate(cells["tax_rate"]),
        center=_short(cells["center"], NAME_LENGTH),
        text=_short(cells["text"], TEXT_LIMITS["text"] - 1),
        counterparty=_short(cells["counterparty"], TEXT_LIMITS["counterparty"]),
        remark=_short(cells["remark"], LINE_TEXT_LIMIT),
    )
    if amount:
        reading.rows.append(row)
    else:
        reading.empty_rows += 1


_READERS = {
    MONEY: _read_money,
    LEDGER: _read_ledger,
    BALANCE: _read_balance,
    ENTRY: _read_entry,
}


def _columns(sheet: Sheet, kind: str) -> dict[str, int]:
    """Finds the columns of a sheet by their headers.

    :param sheet: The sheet.
    :param kind: Key of ``SHEETS``.
    :return: Index by column, the first one when a header stands there twice.
    :raises ImportFileError: When a needed column is missing.
    """
    headers = [normalize_header(header) for header in sheet.table.headers]
    found = {
        column: next(index for index, header in enumerate(headers) if header in names)
        for column, names in SHEETS[kind].columns.items()
        if any(header in names for header in headers)
    }
    if any(column not in found for column in SHEETS[kind].needed):
        raise ImportFileError(
            _("Im Blatt „{sheet}“ fehlt eine nötige Spalte.").format(sheet=sheet.name)
        )
    return found


def _read_sheet(reading: Reading, sheet: Sheet, kind: str) -> None:
    """Reads the rows of a sheet.

    :param reading: Gets the rows and the problems.
    :param sheet: The sheet.
    :param kind: Key of ``SHEETS``.
    :raises ImportFileError: When a needed column is missing.
    """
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
            for column in SHEETS[kind].columns
        }
        source = _("{sheet}, Zeile {line}").format(sheet=sheet.name, line=line)
        try:
            if not all(cells[column] for column in SHEETS[kind].needed):
                raise _RowError(_("Eine nötige Angabe fehlt."))
            _READERS[kind](reading, source, cells)
        except _RowError as error:
            reading.problems.append((source, str(error)))


def read_books(sheets: Sequence[Sheet]) -> Reading:
    """Reads the workbook.

    :param sheets: Its sheets.
    :return: Accounts, balances and rows, with everything that does not fit.
    :raises ImportFileError: Without entries or money accounts, or when a needed column is missing.
    """
    reading = Reading([sheet_kind(sheet.name) for sheet in sheets])
    if ENTRY not in reading.kinds or MONEY not in reading.kinds:
        raise ImportFileError(
            _(
                "Nötig sind die Blätter Geldkonten und Buchungen, möglich sind auch Sachkonten "
                "und Anfangsbestände."
            )
        )
    pairs: list[tuple[Any, str]] = list(zip(sheets, reading.kinds, strict=True))
    for sheet, _kind in (pair for pair in pairs if not pair[1]):
        reading.notices.append(
            _("Das Blatt „{sheet}“ ist nicht bekannt und bleibt weg.").format(sheet=sheet.name)
        )
    # The accounts first, whatever the order of the sheets: an account may stand there only once
    for wanted in SHEETS:
        for sheet, kind in pairs:
            if kind == wanted:
                _read_sheet(reading, sheet, kind)
    for row in reading.rows:
        if row.money not in reading.money:
            unknown = row.money
        elif row.transfer and row.transfer not in reading.money:
            unknown = row.transfer
        elif row.ledger and row.ledger not in reading.ledgers:
            unknown = row.ledger
        else:
            continue
        reading.problems.append(
            (
                row.source,
                _("Das Konto {number} fehlt in den Blättern der Konten.").format(
                    number=unknown[:NUMBER_LENGTH]
                ),
            )
        )
    for balance in reading.balances:
        if balance.money not in reading.money:
            reading.problems.append(
                (
                    balance.source,
                    _("Das Konto {number} fehlt in den Blättern der Konten.").format(
                        number=balance.money[:NUMBER_LENGTH]
                    ),
                )
            )
    if reading.empty_rows:
        reading.notices.append(
            _("Zeilen ohne Betrag bleiben weg: {count}").format(count=reading.empty_rows)
        )
    return reading
