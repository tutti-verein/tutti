# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the CSV export of a bank or of PayPal (#696), built on ``table_import.py``.

Every bank names its columns differently. ``CsvMapping`` says which column means what; it is
stored per money account (``AccountingMoneyAccount.csv_mapping``). Two layouts are known without
asking: "CSV-CAMT" as many German banks export it, and the activity report of PayPal in German.
Columns are found by their name, case, umlauts, blanks and punctuation do not matter.

A date is read as ``2027-01-31``, ``31.01.2027``, ``31.01.27`` or ``31/01/2027``, an amount the
German or the English way.
"""

import csv
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from tutti.i18n import _
from tutti.iban import normalize_iban, valid_iban
from tutti.models import BankFileFormat
from tutti.modules.buchhaltung.bank_files import (
    BOOKING_TEXT_LENGTH,
    COUNTERPARTY_LENGTH,
    CURRENCY,
    PURPOSE_LENGTH,
    REFERENCE_LENGTH,
    BankTransaction,
    Statement,
    check_amount,
    clean_text,
    file_error,
    plausible_day,
    quoted,
)
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.table_import import ImportFileError, Table, checked_table, csv_rows, normalize_header

# The report of PayPal has 41 columns
MAX_COLUMNS = 80
MAX_PURPOSE_COLUMNS = 3
MAX_SKIPS = 5
MAX_NAME = 100
# Banks write name, period and balance above the table
HEADER_SEARCH = 30
_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})$")
_CENTS = re.compile(r"[.,]\d{1,2}$")


@dataclass(frozen=True)
class CsvMapping:
    """Which column of a CSV file means what; every value is a name of a column.

    :param booked_on: Day of the transaction, required.
    :param amount: Amount with its sign; required unless there are two columns.
    :param amount_in: Money in, for a bank with a column per direction.
    :param amount_out: Money out, with or without a minus.
    :param value_date: Value date.
    :param counterparty: Who paid or got the money.
    :param iban: IBAN of the other side.
    :param purpose: Columns that make up the purpose.
    :param booking_text: Kind of the transaction.
    :param reference: Unique reference, finds a transaction again.
    :param fee: Fee that is part of the amount.
    :param balance: Balance after the transaction.
    :param currency: Currency; rows in another one than euros are left out.
    :param own_iban: IBAN of the account itself, to notice a file of another account.
    :param skip: Rows to leave out: column and a text its cell contains, e.g. "reserved".
    """

    booked_on: str = ""
    amount: str = ""
    amount_in: str = ""
    amount_out: str = ""
    value_date: str = ""
    counterparty: str = ""
    iban: str = ""
    purpose: tuple[str, ...] = ()
    booking_text: str = ""
    reference: str = ""
    fee: str = ""
    balance: str = ""
    currency: str = ""
    own_iban: str = ""
    skip: tuple[tuple[str, str], ...] = ()

    def to_json(self) -> dict[str, Any]:
        """Converts the mapping for the database, without what is empty.

        :return: JSON-compatible dict.
        """
        return {name: value for name, value in asdict(self).items() if value}

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> "CsvMapping | None":
        """Restores a mapping from the database.

        :param data: Value of ``to_json``.
        :return: The mapping, ``None`` without one.
        """
        if not data:
            return None
        known = {field.name for field in fields(cls)}
        values = {name: value for name, value in data.items() if name in known}
        values["purpose"] = tuple(values.get("purpose", ()))
        values["skip"] = tuple((column, text) for column, text in values.get("skip", ()))
        return cls(**values)

    @property
    def columns(self) -> set[str]:
        """Collects the columns the mapping needs.

        :return: Names as ``normalize_header`` writes them.
        """
        single = [getattr(self, f.name) for f in fields(self) if f.name not in ("purpose", "skip")]
        names = [*single, *self.purpose, *(column for column, _text in self.skip)]
        return {normalize_header(name) for name in names if name}


# Field to the names its column may have; a name behind ``?`` may be missing
CSV_CAMT: dict[str, tuple[str, ...]] = {
    "own_iban": ("Auftragskonto",),
    "booked_on": ("Buchungstag",),
    "value_date": ("Valutadatum",),
    "booking_text": ("Buchungstext",),
    "purpose": ("Verwendungszweck",),
    "counterparty": ("Beguenstigter/Zahlungspflichtiger",),
    "iban": ("Kontonummer/IBAN",),
    "amount": ("Betrag",),
    "currency": ("Waehrung",),
}
PAYPAL: dict[str, tuple[str, ...]] = {
    "booked_on": ("Datum",),
    "booking_text": ("Beschreibung", "Typ"),
    "currency": ("Währung",),
    "amount": ("Netto",),
    "fee": ("Entgelt", "Gebühr"),
    "balance": ("Guthaben",),
    "reference": ("Transaktionscode",),
    "counterparty": ("Name",),
}
# Columns that not every version of the file has: purpose and rows to leave out
PAYPAL_PURPOSE = ("Betreff", "Artikelbezeichnung", "Rechnungsnummer")
PAYPAL_SKIP = (
    ("Status", "Ausstehend"),
    ("Status", "Abgelehnt"),
    ("Auswirkung auf Guthaben", "Memo"),
)
CSV_CAMT_SKIP = (("Info", "vorgemerkt"),)


def _preset(
    headers: set[str],
    layout: dict[str, tuple[str, ...]],
    purpose: Sequence[str],
    skip: Sequence[tuple[str, str]],
) -> CsvMapping | None:
    """Fits a known layout to the columns of a file.

    :param headers: Columns of the file, normalized.
    :param layout: Names by field.
    :param purpose: Columns for the purpose, any of them may be missing.
    :param skip: Rows to leave out, their columns may be missing.
    :return: The mapping, ``None`` when a column of the layout is missing.
    """
    found: dict[str, Any] = {}
    for field, names in layout.items():
        column = next((name for name in names if normalize_header(name) in headers), None)
        if column is None:
            return None
        found[field] = (column,) if field == "purpose" else column
    extra = tuple(name for name in purpose if normalize_header(name) in headers)
    if extra:
        found["purpose"] = (*found.get("purpose", ()), *extra)
    return CsvMapping(
        **found, skip=tuple(pair for pair in skip if normalize_header(pair[0]) in headers)
    )


def known_mapping(headers: Sequence[str]) -> CsvMapping | None:
    """Recognises a file whose layout Tutti knows.

    :param headers: Header row.
    :return: Its mapping, ``None`` for an unknown one.
    """
    names = {normalize_header(header) for header in headers}
    return _preset(names, CSV_CAMT, (), CSV_CAMT_SKIP) or _preset(
        names, PAYPAL, PAYPAL_PURPOSE, PAYPAL_SKIP
    )


# What a column of an unknown bank is probably called; the first one that fits is offered
_GUESSES: dict[str, str] = {
    "booked_on": r"^(buchung(stag|sdatum)?|tag|datum|date|bookingdate|bookedon)$",
    "value_date": r"valuta|wertstellung|valuedate",
    "counterparty": r"beguenstigt|zahlungs(pflichtig|empfaenger)|auftraggeber|empfaenger"
    r"|^name|payee",
    "iban": r"iban|kontonummer",
    "purpose": r"verwendungszweck|zweck|beschreibung|description|reference$",
    "booking_text": r"buchungstext|umsatzart|vorgang|^typ|^type$",
    "amount_in": r"^(haben|eingang|gutschrift|credit)",
    "amount_out": r"^(soll|ausgang|lastschrift|debit)",
    "amount": r"^(betrag|umsatz|amount)(?!.*art)",
    "balance": r"^(saldo|kontostand|balance)",
    "currency": r"waehrung|currency",
}


def guess_mapping(headers: Sequence[str]) -> CsvMapping:
    """Guesses what the columns of an unknown file mean, as a start for the form.

    :param headers: Header row.
    :return: The mapping with what was recognised; somebody still looks at it.
    """
    found: dict[str, Any] = {}
    for field, pattern in _GUESSES.items():
        for header in headers:
            if header not in found.values() and re.search(pattern, normalize_header(header)):
                found[field] = header
                break
    if found.get("amount"):
        # One column with a sign says everything
        found.pop("amount_in", None)
        found.pop("amount_out", None)
    if "purpose" in found:
        found["purpose"] = (found["purpose"],)
    return CsvMapping(**found)


class UnknownColumnsError(AccountingError):
    """Nobody has said yet what the columns of this file mean.

    :ivar table: The table, for the page that asks.
    """

    def __init__(self, table: Table) -> None:
        """Builds the message with the columns of the file.

        :param table: The table.
        """
        names = ", ".join(quoted(header) for header in table.headers if header)
        super().__init__(
            _(
                "Tutti kennt die Spalten dieser Datei nicht: %(names)s. Ordne sie einmal zu, "
                "danach merkt sich das Geldkonto die Zuordnung."
            )
            % {"names": names[:500]},
            field="file",
        )
        self.table = table


def check_mapping(mapping: CsvMapping) -> CsvMapping:
    """Checks a mapping somebody made.

    :param mapping: The mapping.
    :return: The mapping with trimmed names.
    :raises AccountingError: When day or amount are missing or something is too long.
    """
    single = {
        field.name: getattr(mapping, field.name).strip()
        for field in fields(mapping)
        if field.name not in ("purpose", "skip")
    }
    purpose = tuple(dict.fromkeys(name.strip() for name in mapping.purpose if name.strip()))
    skip = tuple(
        (column.strip(), text.strip())
        for column, text in mapping.skip
        if column.strip() and text.strip()
    )
    clean = replace(mapping, **single, purpose=purpose, skip=skip)
    if not clean.booked_on:
        raise AccountingError(_("Bitte wähle die Spalte mit dem Datum."), field="booked_on")
    if bool(clean.amount) == bool(clean.amount_in or clean.amount_out):
        raise AccountingError(
            _(
                "Bitte wähle entweder eine Spalte mit dem Betrag oder die Spalten für Eingang "
                "und Ausgang."
            ),
            field="amount",
        )
    parts = [part for pair in skip for part in pair]
    too_long = [name for name, text in single.items() if len(text) > MAX_NAME]
    if len(purpose) > MAX_PURPOSE_COLUMNS or any(len(text) > MAX_NAME for text in purpose):
        too_long.append("purpose")
    if len(skip) > MAX_SKIPS or any(len(text) > MAX_NAME for text in parts):
        too_long.append("skip")
    if too_long:
        raise AccountingError(_("Die Zuordnung der Spalten ist zu lang."), field=too_long[0])
    return clean


# ---- cells ---------------------------------------------------------------------------------


def _day(text: str) -> date | None:
    """Reads a date of a cell.

    :param text: The cell.
    :return: The day, ``None`` when it is none or an impossible one.
    """
    text = text.strip()
    try:
        if found := _DATE.match(text):
            day, month, year = (int(part) for part in found.groups())
            return plausible_day(date(year + 2000 if year < 100 else year, month, day))
        return plausible_day(date.fromisoformat(text[:10]))
    except ValueError:
        return None


def _amount(text: str) -> Decimal | None:
    """Reads an amount of a cell, the German or the English way.

    :param text: ``-1.234,56``, ``1,234.56``, ``1234.5``, ``1.234`` or with ``EUR``; a separator
        with one or two digits at the end starts the cents.
    :return: The amount, ``None`` for an empty cell.
    :raises AccountingError: When it is no amount.
    """
    plain = re.sub(r"[\s€']|EUR", "", text).replace("\u2212", "-")
    if not plain:
        return None
    # Some systems write the sign behind the number
    if plain.endswith("-"):
        plain = f"-{plain[:-1]}"
    cents = _CENTS.search(plain)
    whole = plain[: cents.start()] if cents else plain
    digits = re.sub(r"[.,]", "", whole) + (f".{cents[0][1:]}" if cents else "")
    try:
        return check_amount(Decimal(digits))
    except InvalidOperation as error:
        raise file_error(
            _("„%(text)s“ ist kein Betrag. Stimmt die Zuordnung der Spalten?")
            % {"text": quoted(text)}
        ) from error


# ---- file ----------------------------------------------------------------------------------


def read_table(content: bytes, mapping: CsvMapping | None = None) -> Table:
    """Reads the table of a CSV file, also when the bank wrote notes above it.

    :param content: The file.
    :param mapping: Mapping of the money account, finds the header row.
    :return: The table.
    :raises AccountingError: When there is none.
    """
    wanted = mapping.columns if mapping else set()
    try:
        rows = csv_rows(content, HEADER_SEARCH)
        head = 0
        for index, row in enumerate(rows[:HEADER_SEARCH]):
            names = [normalize_header(cell) for cell in row]
            if (wanted and wanted <= set(names)) or known_mapping(row):
                head = index
                break
            # Without a hint the first row that looks like a header: at least three names
            if not head and sum(1 for cell in row if re.search(r"[^\W\d_]", cell)) >= 3:
                head = index
                if not wanted:
                    break
        # A bank with nothing to report still exports its header
        table = checked_table(rows[head], rows[head + 1 :], True, MAX_COLUMNS)
    except ImportFileError as error:
        raise file_error(str(error)) from error
    except csv.Error as error:
        raise file_error(_("Die CSV-Datei lässt sich nicht lesen.")) from error
    # A letter also reads as a table with a single column; a day and an amount are the least
    if sum(1 for header in table.headers if header) < 2:
        raise file_error(_("Das ist kein Kontoauszug im Format CAMT.053 oder CSV."))
    # Without a header the first transaction would become the names of the columns
    if any(_day(header) or valid_iban(normalize_iban(header)) for header in table.headers):
        raise file_error(_("In der CSV-Datei fehlt die Zeile mit den Namen der Spalten."))
    return table


def _balances(rows: Sequence[tuple[BankTransaction, Decimal | None]]) -> tuple[Decimal, ...]:
    """Works out opening and closing balance from the balance behind every row.

    :param rows: Transactions with the balance after each.
    :return: Opening and closing balance; empty when the balances do not follow from each other,
        e.g. because rows in another currency are in between, or when nothing says whether the
        newest row stands above or below.
    """
    if not rows or any(balance is None for _row, balance in rows):
        return ()
    found: list[tuple[Decimal, ...]] = []
    for order in (list(rows), list(reversed(rows))):
        follows = all(
            before[1] + after[0].amount == after[1]
            for before, after in zip(order, order[1:], strict=False)
        )
        if follows:
            found.append((order[0][1] - order[0][0].amount, order[-1][1]))
    if len(set(found)) < 2:
        return found[0] if found else ()
    # A payment and its return fit both ways, then the days decide
    first, last = rows[0][0].booked_on, rows[-1][0].booked_on
    return () if first == last else found[first > last]


def read_csv(content: bytes, mapping: CsvMapping | None = None, own_iban: str = "") -> Statement:
    """Reads the transactions of a CSV file.

    :param content: The file.
    :param mapping: Mapping of the money account; a known layout works without.
    :param own_iban: IBAN of the money account, empty when it is not known.
    :return: The statement.
    :raises UnknownColumnsError: When nothing says what the columns mean.
    :raises AccountingError: When the file cannot be read or belongs to another account.
    """
    table = read_table(content, mapping)
    headers = [normalize_header(header) for header in table.headers]
    if mapping is None or not mapping.columns <= set(headers):
        mapping = known_mapping(table.headers)
    if mapping is None:
        raise UnknownColumnsError(table)
    index = {name: position for position, name in reversed(list(enumerate(headers)))}

    def cell(row: Sequence[str], column: str) -> str:
        """Reads the cell of a mapped column.

        :param row: The row.
        :param column: Name of the column, may be empty.
        :return: The text, empty without the column.
        """
        return row[index[normalize_header(column)]] if column else ""

    found: list[tuple[BankTransaction, Decimal | None]] = []
    ignored = 0
    for row in table.rows:
        own = normalize_iban(cell(row, mapping.own_iban))
        if own_iban and valid_iban(own) and own != own_iban:
            raise file_error(
                _("Dieser Auszug gehört zu einem anderen Konto als das gewählte Geldkonto.")
            )
        currency = cell(row, mapping.currency).upper()
        if (currency and currency != CURRENCY) or any(
            text.casefold() in cell(row, column).casefold() for column, text in mapping.skip
        ):
            ignored += 1
            continue
        booked_on = _day(cell(row, mapping.booked_on))
        amount = _signed(cell(row, mapping.amount), row, mapping, cell)
        no_day = booked_on is None and not re.search(r"\d", cell(row, mapping.booked_on))
        if no_day or not (booked_on or amount):
            # A line with a total or a note below the table
            ignored += 1
            continue
        if booked_on is None:
            raise file_error(
                _("„%(text)s“ ist kein Datum. Stimmt die Zuordnung der Spalten?")
                % {"text": quoted(cell(row, mapping.booked_on))}
            )
        if not amount:
            ignored += 1
            continue
        purpose = " ".join(cell(row, column) for column in mapping.purpose)
        iban = normalize_iban(cell(row, mapping.iban))
        found.append(
            (
                BankTransaction(
                    booked_on=booked_on,
                    amount=amount,
                    value_date=_day(cell(row, mapping.value_date)),
                    counterparty=clean_text(cell(row, mapping.counterparty), COUNTERPARTY_LENGTH),
                    # Older rows name an account number, which finds nobody again
                    iban=iban if valid_iban(iban) else "",
                    purpose=clean_text(purpose, PURPOSE_LENGTH),
                    booking_text=clean_text(cell(row, mapping.booking_text), BOOKING_TEXT_LENGTH),
                    reference=clean_text(cell(row, mapping.reference), REFERENCE_LENGTH),
                    fee=_amount(cell(row, mapping.fee)) or None,
                ),
                _amount(cell(row, mapping.balance)),
            )
        )
    if not found:
        raise file_error(_("In der Datei ist kein gebuchter Umsatz."))
    balances = _balances(found) or (None, None)
    days = [row.booked_on for row, _balance in found]
    return Statement(
        file_format=BankFileFormat.CSV,
        starts_on=min(days),
        ends_on=max(days),
        transactions=[row for row, _balance in found],
        opening=balances[0],
        closing=balances[1],
        ignored=ignored,
    )


def _signed(text: str, row: Sequence[str], mapping: CsvMapping, cell: Any) -> Decimal | None:
    """Reads the amount of a row from one or from two columns.

    :param text: Cell of the single amount column.
    :param row: The row.
    :param mapping: The mapping.
    :param cell: Reads a cell of the row by the name of its column.
    :return: The amount with its sign, ``None`` for an empty one.
    """
    if mapping.amount:
        return _amount(text)
    money_in = _amount(cell(row, mapping.amount_in))
    money_out = _amount(cell(row, mapping.amount_out))
    if money_in is None and money_out is None:
        return None
    return (money_in or Decimal(0)) - abs(money_out or Decimal(0))
