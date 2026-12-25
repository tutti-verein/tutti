# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tables for the export of a module: XLSX with one sheet per table and CSV files (#728).

Every part of the app that exports its data as tables describes each table once as a
``TableSchema`` (name, German sheet title, typed columns) and fills it with rows through
``ExportTable.from_schema``. The writers turn the tables into a workbook (``write_xlsx``) or a CSV
file per table (``write_csv``) and ``write_module`` puts both into an archive. The schemas carry no
data, so the documentation test can compare every column with ``docs/export.md``.

Rules the writers follow, so a file opens without warnings in Excel and LibreOffice: dates are real
dates (XLSX) or ``YYYY-MM-DD`` (CSV), every date column is followed by ``<key>_de`` with the German
form ``DD.MM.YYYY`` (CSV programs often misread ISO dates), numbers are numbers, ids are text,
booleans read ``ja`` and ``nein``, and text that a spreadsheet would run as a formula is defused.
A text longer than a workbook cell holds (32,767 characters) is cut at ``MAX_CELL`` in the XLSX and
marked with ``CUT_MARK``; the CSV files keep it whole.
This file imports nothing of the modules, so ``ModuleSpec`` can use it.
"""

import csv
import io
import uuid
import zipfile
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from tutti.clock import to_local

# Characters Excel refuses in a sheet title
_FORBIDDEN_TITLE = str.maketrans({char: " " for char in "[]:*?/\\"})
_MAX_TITLE = 31
# Width limits in characters, so one long text does not make a column unreadable
_MIN_WIDTH, _MAX_WIDTH = 8, 60
# Rows looked at to size a column; the rest would only slow the export down
_WIDTH_SAMPLE = 200
DATE_FORMAT = "yyyy-mm-dd"
DATETIME_FORMAT = "yyyy-mm-dd hh:mm:ss"
DATE_DE_SUFFIX = "_de"
# A workbook cell holds at most 32,767 characters; longer text is cut in the XLSX (CSV stays whole)
MAX_CELL = 32000
CUT_MARK = "…[gekürzt]"


class ColumnKind(StrEnum):
    """Type of a column, which decides how a value is written to XLSX and CSV."""

    TEXT = "text"
    INT = "int"
    DECIMAL = "decimal"
    BOOL = "bool"
    DATE = "date"
    DATETIME = "datetime"
    ID = "id"


@dataclass(frozen=True)
class ExportColumn:
    """One column of a table.

    :param key: Stable English name in snake_case, documented in ``docs/export.md``.
    :param heading: German heading in the file.
    :param kind: Type of the values.
    :param requires: Permission a reader needs to get the column in the export of one module
        (``restrict``); empty for a column everybody who may export gets. The account export
        always holds every column.
    """

    key: str
    heading: str
    kind: ColumnKind = ColumnKind.TEXT
    requires: str | None = None


@dataclass(frozen=True)
class TableSchema:
    """Description of a table without data.

    :param name: File name without extension (``pieces``), unique within a module.
    :param title: German label of the sheet, at most 31 characters.
    :param columns: Columns as the module fills them; the writers add the ``_de`` columns.
    :param requires: Permission a reader needs to get the whole table in the export of one module
        (``restrict``), empty for none.
    """

    name: str
    title: str
    columns: tuple[ExportColumn, ...]
    requires: str | None = None


@dataclass(frozen=True)
class ExportTable:
    """A table with its rows.

    :param name: File name without extension.
    :param title: German label of the sheet.
    :param columns: Columns of the schema.
    :param rows: One dict per row, with exactly the keys of ``columns``.
    :param requires: Permission needed for the whole table, copied from the schema.
    """

    name: str
    title: str
    columns: tuple[ExportColumn, ...]
    rows: list[dict[str, Any]] = field(default_factory=list)
    requires: str | None = None

    @classmethod
    def from_schema(cls, schema: TableSchema, rows: list[dict[str, Any]]) -> "ExportTable":
        """Fills a schema with rows and checks that they match it.

        :param schema: The table's schema.
        :param rows: Rows as dicts by column key.
        :return: The table.
        :raises ValueError: when a row lacks a key of the schema or has an extra one.
        """
        keys = {column.key for column in schema.columns}
        for number, row in enumerate(rows, start=1):
            if set(row) != keys:
                wrong = sorted(set(row) ^ keys)
                raise ValueError(
                    f"Row {number} of table {schema.name} does not match its schema: {wrong}"
                )
        return cls(schema.name, schema.title, schema.columns, rows, schema.requires)


@dataclass(frozen=True)
class ExportFile:
    """A stored file that belongs to an export.

    ``path`` is relative: it names the file below the folder of the group (``allgemein/logo.png``).
    The table cell that refers to the file must hold the path as it really is in the archive
    (``files/<group folder>/allgemein/logo.png``, see ``archive_file_path``). A module does not know
    the group folder, so it writes the relative path into the cell and names the cell here
    (``table`` and ``column``); ``resolve_file_paths`` then replaces it in every row.

    :param key: Key in ``file_store(settings)``.
    :param path: Path in the archive below ``files/<group folder>/``.
    :param table: Name of the table with the cell that refers to the file, empty for none.
    :param column: Key of the column with the path.
    :param requires: Permission a reader needs to get the file in the export of one module
        (``restrict``), empty for none.
    """

    key: str
    path: str
    table: str = ""
    column: str = ""
    requires: str | None = None


@dataclass
class ModuleTables:
    """What a module exports: its tables and the files they refer to.

    :param tables: Tables in sheet order.
    :param files: Files to copy into the archive.
    :param hidden_ids: Ids the module's own row filter has to hide although no row says so, such
        as deleted objects that stored text still names; never part of the archive.
    """

    tables: list[ExportTable] = field(default_factory=list)
    files: list[ExportFile] = field(default_factory=list)
    hidden_ids: Set[uuid.UUID] = frozenset()


def restrict(tables: ModuleTables, may: Callable[[str | None], bool]) -> ModuleTables:
    """Drops what a reader may not see: tables, columns and files that declare a permission.

    Used by the export of a single module, which only holds what the person who asks may read; the
    account export never calls it and always holds everything. A cell that names a dropped file is
    emptied. The module's own row filter (``ModuleSpec.export_restrict``) works on the result.

    :param tables: What a module exports; not changed.
    :param may: Tells whether the reader holds a permission; ``None`` (no demand) is always true.
    :return: A copy without the tables, columns and files the reader may not see.
    """
    dropped = {file.path: file for file in tables.files if not may(file.requires)}
    result = ModuleTables(
        files=[file for file in tables.files if may(file.requires)], hidden_ids=tables.hidden_ids
    )
    for table in tables.tables:
        if not may(table.requires):
            continue
        columns = tuple(column for column in table.columns if may(column.requires))
        keys = {column.key for column in columns}
        rows = [{key: value for key, value in row.items() if key in keys} for row in table.rows]
        for file in dropped.values():
            if file.table == table.name and file.column in keys:
                for row in rows:
                    if row.get(file.column) == file.path:
                        row[file.column] = ""
        result.tables.append(ExportTable(table.name, table.title, columns, rows, table.requires))
    return result


def archive_file_path(group_dir: str, path: str) -> str:
    """Builds the path of a file as it is in the archive.

    :param group_dir: Folder of the group, the same name as below ``tables/``.
    :param path: Relative path of an ``ExportFile``.
    :return: ``files/<group_dir>/<path>``.
    """
    return f"files/{group_dir}/{path}"


def resolve_file_paths(tables: ModuleTables, group_dir: str) -> None:
    """Writes the full archive path into every cell that refers to an ``ExportFile``.

    :param tables: What a module exports; its rows are changed in place.
    :param group_dir: Folder of the group in the archive.
    """
    for file in tables.files:
        if not file.table or not file.column:
            continue
        for table in tables.tables:
            if table.name != file.table:
                continue
            for row in table.rows:
                if row.get(file.column) == file.path:
                    row[file.column] = archive_file_path(group_dir, file.path)


def clear_file_paths(tables: ModuleTables, group_dir: str, missing: Sequence[ExportFile]) -> None:
    """Empties the cells that refer to files which could not be written into the archive.

    Run after ``resolve_file_paths``: the cells then hold the full path.

    :param tables: What a module exports; its rows are changed in place.
    :param group_dir: Folder of the group in the archive.
    :param missing: Files that are missing in the store.
    """
    for file in missing:
        if not file.table or not file.column:
            continue
        full = archive_file_path(group_dir, file.path)
        for table in tables.tables:
            if table.name == file.table:
                for row in table.rows:
                    if row.get(file.column) == full:
                        row[file.column] = ""


def safe_cell(value: Any) -> Any:
    """Defuses a cell that a spreadsheet would run as a formula.

    :param value: Cell value.
    :return: The value, with a quote in front when it is text starting with ``= + - @``, a tab or
        a carriage return.
    """
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def file_columns(columns: Sequence[ExportColumn]) -> list[ExportColumn]:
    """Adds the German date column after each date column.

    :param columns: Columns of a schema.
    :return: Columns as they appear in the files.
    """
    result: list[ExportColumn] = []
    for column in columns:
        result.append(column)
        if column.kind == ColumnKind.DATE:
            result.append(
                ExportColumn(
                    f"{column.key}{DATE_DE_SUFFIX}", f"{column.heading} (deutsch)", ColumnKind.TEXT
                )
            )
    return result


def _as_date(value: Any) -> date | None:
    """Reads a date value that may come as ``date``, ``datetime`` or ISO text.

    :param value: Value of a date column.
    :return: The day, ``None`` for an empty value.
    :raises ValueError: for text that is not an ISO date.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        # An aware time counts as the day of the instance, not the UTC day
        return to_local(value).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _as_datetime(value: Any) -> datetime | None:
    """Reads a time value and converts it to the local time of the instance, which a workbook holds.

    A workbook cannot hold a zone, so the files carry the wall-clock time of the instance (``TZ``,
    ``tutti.clock``); ``docs/export.md`` says so.

    :param value: Value of a datetime column; a time without zone counts as UTC (as stored).
    :return: The local time without zone, ``None`` for an empty value.
    :raises ValueError: for text that is not an ISO time.
    """
    if value is None or value == "":
        return None
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return to_local(moment).replace(tzinfo=None, microsecond=0)


def _as_number(value: Any, kind: ColumnKind) -> int | Decimal | None:
    """Reads a number column value.

    :param value: Value, a number or text with a number.
    :param kind: ``INT`` or ``DECIMAL``.
    :return: The number, ``None`` for an empty value.
    """
    if value is None or value == "":
        return None
    if kind == ColumnKind.INT:
        return int(value)
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _as_text(value: Any) -> str:
    """Turns a value into text; ``None`` becomes empty.

    :param value: Any value.
    :return: Text.
    """
    return "" if value is None else str(value)


def _bool_text(value: Any) -> str:
    """Writes a boolean as ``ja`` or ``nein``, empty for ``None``.

    :param value: Boolean or ``None``.
    :return: ``ja``, ``nein`` or empty.
    """
    if value is None or value == "":
        return ""
    return "ja" if value else "nein"


def _german_date(value: date | None) -> str:
    """Writes a day as ``DD.MM.YYYY``.

    :param value: The day or ``None``.
    :return: German form, empty for ``None``.
    """
    return value.strftime("%d.%m.%Y") if value else ""


def _row_values(columns: Sequence[ExportColumn], row: dict[str, Any]) -> list[Any]:
    """Converts one row into native cell values, in the order of the file columns.

    Dates stay ``date`` objects and numbers stay numbers; the writers format them.

    :param columns: Columns of the schema (without ``_de`` columns).
    :param row: The row.
    :return: One value per file column, ``_de`` columns included.
    """
    values: list[Any] = []
    for column in columns:
        value = row[column.key]
        match column.kind:
            case ColumnKind.DATE:
                day = _as_date(value)
                values.extend([day, _german_date(day)])
            case ColumnKind.DATETIME:
                values.append(_as_datetime(value))
            case ColumnKind.INT | ColumnKind.DECIMAL:
                values.append(_as_number(value, column.kind))
            case ColumnKind.BOOL:
                values.append(_bool_text(value))
            case _:
                # Clean first: a control character before ``=`` would hide a formula
                values.append(safe_cell(_clean(_as_text(value))))
    return values


def _clean(value: Any) -> Any:
    """Removes characters a workbook cannot hold.

    :param value: Cell value.
    :return: Text without control characters; other values unchanged.
    """
    return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value


def _cut_cell(value: Any) -> Any:
    """Cuts a text to what an XLSX cell holds.

    :param value: Cleaned cell value.
    :return: The value; a text longer than ``MAX_CELL`` characters is cut and ends in ``CUT_MARK``.
    """
    if isinstance(value, str) and len(value) > MAX_CELL:
        return value[:MAX_CELL] + CUT_MARK
    return value


def _sheet_title(title: str, used: set[str]) -> str:
    """Builds a valid and unique sheet title.

    :param title: Wanted title.
    :param used: Titles taken so far (lower case); the new one is added.
    :return: Title without forbidden characters, at most 31 characters, unique, not
        ``History``.
    """
    base = " ".join(_clean(title).translate(_FORBIDDEN_TITLE).split())
    # A quote at either end is forbidden, also after cutting the title
    base = base[:_MAX_TITLE].strip("' ") or "Tabelle"
    candidate, number = base, 1
    # "History" is reserved by Excel
    while candidate.lower() in used or candidate.lower() == "history":
        number += 1
        suffix = f" ({number})"
        candidate = base[: _MAX_TITLE - len(suffix)] + suffix
    used.add(candidate.lower())
    return candidate


def write_xlsx(tables: Sequence[ExportTable]) -> bytes:
    """Renders tables as a workbook with one sheet each.

    The header row is bold and frozen, dates are real dates formatted ``yyyy-mm-dd``, decimals are
    numbers, ids are text. The workbook is written row by row (``write_only``), so a large history
    does not fill the memory with cell objects.

    :param tables: Tables in sheet order.
    :return: Content of the XLSX file.
    """
    workbook = Workbook(write_only=True)
    used: set[str] = set()
    for table in tables or [ExportTable("tabelle", "Tabelle", ())]:
        sheet = workbook.create_sheet(_sheet_title(table.title, used))
        columns = file_columns(table.columns)
        sample = [_row_values(table.columns, row) for row in table.rows[:_WIDTH_SAMPLE]]
        # Widths and the frozen header must be set before the first row in a write-only sheet
        for position, column in enumerate(columns):
            width = len(column.heading)
            if column.kind in (ColumnKind.DATE, ColumnKind.DATETIME):
                width = max(width, len(DATETIME_FORMAT))
            else:
                width = max([width, *(len(_as_text(values[position])) for values in sample)])
            sheet.column_dimensions[get_column_letter(position + 1)].width = (
                min(max(width, _MIN_WIDTH), _MAX_WIDTH) + 2
            )
        sheet.freeze_panes = "A2"
        header = []
        for column in columns:
            cell = WriteOnlyCell(sheet, value=_clean(column.heading))
            cell.font = Font(bold=True)
            header.append(cell)
        sheet.append(header)
        formats = [_number_format(column) for column in columns]
        for row in table.rows:
            sheet.append(
                [
                    _xlsx_cell(sheet, _cut_cell(_clean(value)), number_format)
                    for value, number_format in zip(
                        _row_values(table.columns, row), formats, strict=True
                    )
                ]
            )
        if columns:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(table.rows) + 1}"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _number_format(column: ExportColumn) -> str | None:
    """Returns the number format of a file column.

    :param column: Column of the file.
    :return: The format for dates and times, ``None`` for everything else.
    """
    if column.kind == ColumnKind.DATE:
        return DATE_FORMAT
    return DATETIME_FORMAT if column.kind == ColumnKind.DATETIME else None


def _xlsx_cell(sheet: Any, value: Any, number_format: str | None) -> Any:
    """Builds a cell for a write-only sheet; only formatted cells need a cell object.

    :param sheet: The write-only sheet.
    :param value: Cleaned value.
    :param number_format: Format of the column or ``None``.
    :return: The value itself, or a ``WriteOnlyCell`` when it has a format and a value.
    """
    if number_format is None or value is None:
        return value
    cell = WriteOnlyCell(sheet, value=value)
    cell.number_format = number_format
    return cell


def _csv_value(column: ExportColumn, value: Any) -> str:
    """Writes one cell for a CSV file.

    :param column: Column of the file.
    :param value: Value as ``_row_values`` returns it.
    :return: Text: ISO dates, decimals with a point, no thousands separators.
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def write_csv(table: ExportTable) -> bytes:
    """Renders one table as a CSV file for spreadsheets (semicolon, UTF-8 with BOM).

    :param table: The table.
    :return: File content.
    """
    columns = file_columns(table.columns)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([column.heading for column in columns])
    for row in table.rows:
        values = _row_values(table.columns, row)
        writer.writerow(
            [_csv_value(column, value) for column, value in zip(columns, values, strict=True)]
        )
    return b"\xef\xbb\xbf" + buffer.getvalue().encode()


def write_module(
    archive: zipfile.ZipFile, prefix: str, module_key: str, tables: ModuleTables
) -> None:
    """Writes the workbook and the CSV files of one module into an archive.

    The files of the module (``tables.files``) are not copied here, the caller knows the store.

    :param archive: Archive being written.
    :param prefix: Folder of the export in the archive, e.g. ``tables/<group>``.
    :param module_key: Key of the module (``allgemein`` for the core); names the workbook
        ``<prefix>/<module_key>.xlsx`` and the folder ``<prefix>/<module_key>/``.
    :param tables: What the module exports.
    """
    archive.writestr(f"{prefix}/{module_key}.xlsx", write_xlsx(tables.tables))
    for table in tables.tables:
        archive.writestr(f"{prefix}/{module_key}/{table.name}.csv", write_csv(table))
