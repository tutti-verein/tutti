# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes a table as CSV or Excel file for a download.

Shared by the export of the inventory (#205) and the reports of the bookkeeping (#701). The type
of a value decides how it is written: an amount (``Decimal``) gets two decimals, a day the German
order. Text is always stored as text, a cell starting with ``=`` never becomes a formula. The other
way round, reading such files, is ``table_import.py``.
"""

import csv
import io
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from tutti.groups.table_export import safe_cell

# Formats and their media types
FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

Cell = str | int | Decimal | date | None


def _csv_cell(value: Cell) -> str | int:
    """Writes a value the way a German spreadsheet reads it.

    :param value: Typed value.
    :return: Text (dates ``31.12.2026``, amounts ``-1234,50``) or a whole number. Only text gets
        the quote that keeps a spreadsheet from running it, a negative amount stays a number.
    """
    if value is None:
        return ""
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        return f"{value:.2f}".replace(".", ",")
    return safe_cell(value) if isinstance(value, str) else value


def to_csv(headers: Sequence[str], rows: Sequence[Sequence[Cell]]) -> bytes:
    """Writes a table as CSV (semicolon, UTF-8 with BOM, like the other exports of Tutti).

    :param headers: Names of the columns.
    :param rows: Typed values in the order of the headers.
    :return: File content; cells a spreadsheet would run as a formula start with a quote.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(headers)
    writer.writerows([_csv_cell(value) for value in row] for row in rows)
    return b"\xef\xbb\xbf" + buffer.getvalue().encode()


def to_xlsx(headers: Sequence[str], rows: Sequence[Sequence[Cell]], sheet_name: str) -> bytes:
    """Writes a table as Excel file with one sheet.

    Dates and amounts stay dates and numbers, the header is bold, frozen and has a filter.

    :param headers: Names of the columns.
    :param rows: Typed values in the order of the headers.
    :param sheet_name: Name of the sheet, at most 31 characters are kept.
    :return: File content.
    """
    workbook = Workbook()
    sheet = workbook.active
    # Excel refuses longer names and these characters in sheet names
    sheet.title = "".join(c for c in sheet_name if c not in "[]:*?/\\")[:31] or "Tutti"
    sheet.append(list(headers))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row_index, row in enumerate(rows, start=2):
        for column_index, value in enumerate(row, start=1):
            if isinstance(value, str):
                # Control characters (e.g. pasted from a word processor) are not allowed in XML
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, Decimal):
                cell.number_format = '#,##0.00 "€"'
            elif isinstance(value, date):
                cell.number_format = "DD.MM.YYYY"
    for column_index, header in enumerate(headers, start=1):
        sheet.column_dimensions[get_column_letter(column_index)].width = max(12, len(header) + 2)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render(
    file_format: str, headers: Sequence[str], rows: Sequence[Sequence[Cell]], sheet_name: str
) -> bytes:
    """Writes a table in one of ``FORMATS``.

    :param file_format: ``csv`` or ``xlsx``.
    :param headers: Names of the columns.
    :param rows: Typed values in the order of the headers.
    :param sheet_name: Name of the Excel sheet.
    :return: File content.
    :raises ValueError: For an unknown format.
    """
    if file_format == "csv":
        return to_csv(headers, rows)
    if file_format == "xlsx":
        return to_xlsx(headers, rows, sheet_name)
    raise ValueError(file_format)
