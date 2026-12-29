# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading uploaded tables (CSV, Excel) for the imports of the modules.

The stock import of the scores (``modules/noten/stock_import``) and the list of helpers
(``modules/organisation``) read one table, the imports of the inventory, the member records and the
bookkeeping every sheet of a workbook. All read the upload from memory and never store it; the web
pages carry the parsed table from step to step instead (``pack_field``), so it is checked against
the same limits again whenever it comes back.

Limits keep a bad file from hurting the server: size (``read_upload``), number of sheets, rows and
columns, length of a cell.
"""

import base64
import csv
import datetime
import io
import json
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import Request, UploadFile
from openpyxl import load_workbook

from tutti.amounts import THOUSANDS
from tutti.groups.service import slugify
from tutti.i18n import _

MAX_ROWS = 2000
MAX_COLUMNS = 40
MAX_CELL_LENGTH = 500
# Longest choice of columns as JSON, far more than names for every column of every sheet need
MAX_PLAN_LENGTH = 100_000
MAX_SHEETS = 30
MAX_SHEET_NAME_LENGTH = 100
# Largest hidden field with a table, below the 1 MiB Starlette takes, and what it may unpack to
MAX_PACKED = 1_000_000
MAX_UNPACKED = 10 * 1024 * 1024
CSV_DELIMITERS = ";,\t|"


class ImportFileError(ValueError):
    """The file cannot be read as a table; the message is German and meant for the user."""


@dataclass(frozen=True)
class Table:
    """A parsed table: the header row and the data rows, all cells as text."""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]

    def to_json(self) -> dict[str, Any]:
        """Converts the table for the hidden field that carries it between the web steps.

        :return: JSON-compatible dict.
        """
        return {"headers": list(self.headers), "rows": [list(row) for row in self.rows]}

    @classmethod
    def from_json(cls, data: object, allow_empty: bool = False, whole: bool = False) -> "Table":
        """Restores a table from its JSON form and applies the same limits as a file.

        :param data: Value from ``to_json``, possibly tampered with.
        :param allow_empty: Whether a table without data rows is accepted (sheets of a workbook).
        :param whole: See ``checked_table``.
        :return: The table.
        :raises ImportFileError: When the structure or the limits are wrong.
        """
        try:
            lines = [data["headers"], *data["rows"]]  # type: ignore[index]
            # What ``to_json`` wrote keeps the limits, and the checks below are slow for millions
            if len(lines) > MAX_ROWS + 1 or max(map(len, lines)) > MAX_COLUMNS:
                raise ValueError("over a limit")
            headers, *rows = ([str(cell) for cell in line] for line in lines)
        except (TypeError, KeyError, ValueError) as error:
            raise ImportFileError(
                _("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")
            ) from error
        return checked_table(headers, rows, allow_empty=allow_empty, whole=whole)


@dataclass(frozen=True)
class Sheet:
    """One named sheet of a workbook; a CSV file is a workbook with one sheet."""

    name: str
    table: Table

    def to_json(self) -> dict[str, Any]:
        """Converts the sheet for the hidden field of the web steps.

        :return: JSON-compatible dict.
        """
        return {"name": self.name, **self.table.to_json()}


def sheets_from_json(
    data: object, *, max_rows: int = MAX_ROWS, whole: bool = False
) -> tuple[Sheet, ...]:
    """Restores the sheets of a workbook from their JSON form, with the limits of a file.

    :param data: List of values from ``Sheet.to_json``, possibly tampered with.
    :param max_rows: Most rows of all sheets together, see ``parse_workbook``.
    :param whole: See ``checked_table``.
    :return: The sheets.
    :raises ImportFileError: When the structure or the limits are wrong.
    """
    if not isinstance(data, list) or not data or len(data) > MAX_SHEETS:
        raise ImportFileError(
            _("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")
        )
    sheets = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ImportFileError(
                _("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")
            )
        table = Table.from_json(entry, allow_empty=True, whole=whole)
        sheets.append(Sheet(entry["name"].strip()[:MAX_SHEET_NAME_LENGTH], table))
    _check_total(sheets, max_rows)
    return tuple(sheets)


def pack_field(data: object) -> str:
    """Writes a table for the hidden field that carries it to the next step of a web page.

    A form field holds at most 1 MiB, and a large table is longer than that as JSON (#1384), so
    the text is compressed.

    :param data: JSON-compatible value, from ``Table.to_json`` or ``Sheet.to_json``.
    :return: Text for ``unpack_field``.
    :raises ImportFileError: When it is too large even so.
    """
    plain = json.dumps(data, ensure_ascii=False).encode()
    packed = base64.urlsafe_b64encode(zlib.compress(plain, 9)).decode().rstrip("=")
    if len(packed) > MAX_PACKED or len(plain) > MAX_UNPACKED:
        raise ImportFileError(_("Die Datei ist zu groß. Teile sie in mehrere Dateien auf."))
    return packed


def unpack_field(text: str) -> Any:
    """Reads the hidden field with a table.

    :param text: Text of ``pack_field``, possibly tampered with.
    :return: The value, its content is not checked yet.
    :raises ImportFileError: When the field is missing, broken or over a limit.
    """
    unpacker = zlib.decompressobj()
    try:
        content = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        # A few bytes can stand for gigabytes, so it stops at the limit
        plain = unpacker.decompress(content, MAX_UNPACKED)
        if not unpacker.eof:
            raise ValueError("incomplete")
        return json.loads(plain)
    # Deeply nested lists exhaust the recursion of the parser
    except (ValueError, zlib.error, RecursionError) as error:
        raise ImportFileError(
            _("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")
        ) from error


def normalize_header(header: str) -> str:
    """Reduces a column header to letters and digits, umlauts transliterated.

    :param header: Header as written in the file.
    :return: Lower case text like ``archivnr`` for ``Archiv-Nr.``.
    """
    return slugify(header).replace("-", "")


def checked_table(
    headers: Sequence[str],
    rows: list[list[str]],
    allow_empty: bool = False,
    max_columns: int = MAX_COLUMNS,
    whole: bool = False,
) -> Table:
    """Applies the limits, trims cells and drops empty rows.

    :param headers: Header cells.
    :param rows: Data rows.
    :param allow_empty: Whether a table without data rows is accepted.
    :param max_columns: Most columns, for a file whose many columns are known.
    :param whole: Whether cells right of the header stay as columns without a header, and empty
        rows between others so that the numbers of the lines are right.
    :return: The table with equally long rows.
    :raises ImportFileError: When there are too many columns or rows or nothing at all.
    """
    if whole:
        headers = [*headers, *[""] * (max(map(len, rows), default=0) - len(headers))]
    # Excel often keeps formatted but empty columns at the right; without a header and without a
    # value in any row they are no columns
    width = len(headers)
    while (
        width
        and not headers[width - 1].strip()
        and not any(len(row) >= width and row[width - 1].strip() for row in rows)
    ):
        width -= 1
    headers = list(headers[:width])
    if not width or not any(h.strip() for h in headers):
        raise ImportFileError(_("Die Datei hat keine Kopfzeile."))
    if width > max_columns:
        raise ImportFileError(_("Die Tabelle hat mehr als {max} Spalten.").format(max=max_columns))
    cleaned = []
    for row in rows:
        cells = [cell.strip()[:MAX_CELL_LENGTH] for cell in row[:width]]
        cells += [""] * (width - len(cells))
        if whole or any(cells):
            cleaned.append(tuple(cells))
    while cleaned and not any(cleaned[-1]):
        cleaned.pop()
    if len(cleaned) > MAX_ROWS:
        raise ImportFileError(
            _("Die Tabelle hat mehr als {max} Zeilen. Bitte teile sie auf.").format(max=MAX_ROWS)
        )
    if not cleaned and not allow_empty:
        raise ImportFileError(_("Die Datei enthält keine Zeilen unter der Kopfzeile."))
    return Table(tuple(h.strip()[:MAX_CELL_LENGTH] for h in headers), tuple(cleaned))


def _check_total(sheets: Sequence[Sheet], max_rows: int = MAX_ROWS) -> None:
    """Checks the limits of a whole workbook: rows in all sheets together.

    :param sheets: The sheets.
    :param max_rows: Most rows of all sheets.
    :raises ImportFileError: When all sheets together have too many rows or none at all.
    """
    total = sum(len(sheet.table.rows) for sheet in sheets)
    if total > max_rows:
        raise ImportFileError(
            _("Die Datei hat mehr als {max} Zeilen in allen Blättern. Bitte teile sie auf.").format(
                max=max_rows
            )
        )
    if total == 0:
        raise ImportFileError(_("Die Datei enthält keine Zeilen unter der Kopfzeile."))


def _decode(content: bytes) -> str:
    """Decodes a CSV file, UTF-8 first, Windows-1252 as fallback (older Excel exports).

    :param content: Raw file content.
    :return: Text without byte order mark.
    """
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def csv_rows(content: bytes, sample_lines: int = 1) -> list[list[str]]:
    """Splits a CSV file into rows; the delimiter (semicolon, comma, tab, pipe) is detected.

    :param content: Raw file content.
    :param sample_lines: How many lines decide the delimiter, more than one for a file with notes
        above its header.
    :return: All rows including the header.
    :raises ImportFileError: When the file is empty.
    """
    text = _decode(content)
    sample = "\n".join(text.split("\n", sample_lines)[:sample_lines])
    delimiter = max(CSV_DELIMITERS, key=sample.count) if sample else ";"
    if not sample.count(delimiter):
        delimiter = ";"
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        raise ImportFileError(_("Die Datei ist leer."))
    return rows


def parse_csv(content: bytes) -> Table:
    """Reads a CSV file; the delimiter (semicolon, comma, tab, pipe) is detected.

    :param content: Raw file content.
    :return: The table.
    :raises ImportFileError: When the file is empty or exceeds the limits.
    """
    rows = csv_rows(content)
    return checked_table(rows[0], rows[1:])


def _cell_text(value: object) -> str:
    """Turns an Excel cell into text; times become ``M:SS``, whole numbers lose the ``.0``.

    A number with three decimals gets a fourth ("53.3930"): as "53.393" it would look like the
    typed amount of more than fifty thousand euros (#1013).

    :param value: Cell value as read by openpyxl.
    :return: Text, empty for an empty cell.
    """
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return value.date().isoformat()
    if isinstance(value, datetime.time):
        seconds = value.hour * 3600 + value.minute * 60 + value.second
        return f"{seconds // 60}:{seconds % 60:02d}"
    if isinstance(value, datetime.timedelta):
        seconds = int(value.total_seconds())
        return f"{seconds // 60}:{seconds % 60:02d}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value)
    return f"{text}0" if isinstance(value, float) and THOUSANDS.fullmatch(text) else text


def _xlsx_sheets(content: bytes, first_only: bool) -> list[tuple[str, list[list[str]]]]:
    """Reads the raw rows of the sheets of an Excel file.

    :param content: Raw file content.
    :param first_only: Whether only the first sheet is read.
    :return: Name and rows (header first) per sheet.
    :raises ImportFileError: When the file is no readable xlsx or has too many sheets.
    """
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        worksheets = workbook.worksheets[:1] if first_only else workbook.worksheets
        if len(worksheets) > MAX_SHEETS:
            workbook.close()
            raise ImportFileError(_("Die Datei hat mehr als {max} Blätter.").format(max=MAX_SHEETS))
        sheets = []
        for sheet in worksheets:
            # Stop early: a sheet may claim millions of rows and thousands of columns, read only
            # what the limits allow (one column more, so a too wide sheet is still noticed)
            rows = [
                [_cell_text(cell) for cell in raw]
                for raw in sheet.iter_rows(
                    values_only=True, max_row=MAX_ROWS + 50, max_col=MAX_COLUMNS + 1
                )
            ]
            sheets.append((str(sheet.title), rows))
        workbook.close()
    except ImportFileError:
        raise
    except (zipfile.BadZipFile, KeyError, IndexError, ValueError, OSError, TypeError) as error:
        raise ImportFileError(_("Die Excel-Datei lässt sich nicht lesen.")) from error
    except Exception as error:  # noqa: BLE001 - openpyxl raises its own errors for broken files
        raise ImportFileError(_("Die Excel-Datei lässt sich nicht lesen.")) from error
    return sheets


def parse_xlsx(content: bytes) -> Table:
    """Reads the first sheet of an Excel file.

    :param content: Raw file content.
    :return: The table.
    :raises ImportFileError: When the file is no readable xlsx or exceeds the limits.
    """
    sheets = _xlsx_sheets(content, first_only=True)
    if not sheets or not sheets[0][1]:
        raise ImportFileError(_("Die Datei ist leer."))
    rows = sheets[0][1]
    return checked_table(rows[0], rows[1:])


def parse_table(filename: str, content: bytes) -> Table:
    """Reads an uploaded table, chosen by the file name: ``.xlsx`` (first sheet) or CSV.

    :param filename: Name of the upload, only the ending counts.
    :param content: Raw file content.
    :return: The table.
    :raises ImportFileError: When the file cannot be read.
    """
    if filename.lower().endswith(".xlsx"):
        return parse_xlsx(content)
    if filename.lower().endswith((".xls", ".ods")):
        raise ImportFileError(_("Bitte speichere die Datei als .xlsx oder CSV."))
    return parse_csv(content)


def parse_workbook(
    filename: str,
    content: bytes,
    csv_name: str = "Tabelle",
    whole: bool = False,
    max_rows: int = MAX_ROWS,
) -> tuple[Sheet, ...]:
    """Reads every sheet of an uploaded workbook; a CSV file becomes one sheet.

    Sheets without a header row are left out, sheets with a header but no rows are kept, so the
    caller can tell the user which sheets it saw.

    :param filename: Name of the upload, only the ending counts.
    :param content: Raw file content.
    :param csv_name: Name given to the single sheet of a CSV file.
    :param whole: Whether nothing may get lost without a word: a sheet may start with empty rows,
        and see ``checked_table``.
    :param max_rows: Most rows of all sheets together; one sheet never has more than ``MAX_ROWS``.
    :return: The sheets in the order of the file.
    :raises ImportFileError: When the file cannot be read, exceeds the limits or has no rows.
    """
    lower = filename.lower()
    if lower.endswith((".xls", ".ods")):
        raise ImportFileError(_("Bitte speichere die Datei als .xlsx oder CSV."))
    if lower.endswith(".xlsx"):
        raw = _xlsx_sheets(content, first_only=False)
    else:
        raw = [(csv_name, csv_rows(content))]
    sheets = []
    for name, rows in raw:
        while whole and rows and not any(cell.strip() for cell in rows[0]):
            rows = rows[1:]
        if not rows or not any(cell.strip() for cell in rows[0]):
            continue
        table = checked_table(rows[0], rows[1:], allow_empty=True, whole=whole)
        sheets.append(Sheet(name.strip()[:MAX_SHEET_NAME_LENGTH] or csv_name, table))
    if not sheets:
        raise ImportFileError(_("Die Datei hat keine Kopfzeile."))
    _check_total(sheets, max_rows)
    return tuple(sheets)


def read_upload(request: Request, file: UploadFile) -> bytes:
    """Reads an upload into memory, at most ``MAX_UPLOAD_MB``.

    :param request: Current request, its app holds the settings.
    :param file: Uploaded table.
    :return: The content.
    :raises ImportFileError: When the file is larger than allowed.
    """
    limit = request.app.state.settings.max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)
    if len(content) > limit:
        raise ImportFileError(_("Die Datei ist zu groß."))
    return content
