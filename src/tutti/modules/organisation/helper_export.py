# SPDX-License-Identifier: AGPL-3.0-or-later
"""Download of the request list of a project as Excel or CSV file (#542).

For the people who ask: who is on the list, how to reach them, the answer, who asked, the shifts
promised, wishes, notes and last year's answer. The file holds phone, email and notes and is
therefore only offered with ``organisation.helfer``; it is a working list, not a notice for
members (those only ever see names, #541). The columns carry names the import of the card index
recognises (``helper_import.HEADER_SYNONYMS``), so the list of one year goes into the card index
of another group unchanged. Excel files are written with openpyxl like the inventory export,
CSV with the separator and byte order mark of the other exports (``csv_bytes``).
"""

import io
from datetime import date

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from tutti.groups.account_export import csv_bytes
from tutti.groups.service import slugify
from tutti.models import PlanningProject, RequestStatus
from tutti.modules.organisation.helpers import RequestRow, split_name

# Formats and their media types
FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
HEADERS = [
    "Vorname",
    "Nachname",
    "Telefon",
    "E-Mail",
    "Kreis",
    "Zuordnung",
    "Antwort",
    "Angefragt von",
    "Angefragt am",
    "Zugesagte Schichten",
    "Wünsche",
    "Notiz zur Anfrage",
    "Vorjahr",
]

Cell = str | int | date | None

# Answers as the file words them: always German like the headers, so an exported list can be
# imported again (``helper_import.ANSWERS``) whatever language the page is in
STATUS_WORDS = {
    RequestStatus.OPEN: "Offen",
    RequestStatus.ASKED: "Angefragt",
    RequestStatus.YES: "Zusage",
    RequestStatus.NO: "Absage",
}


def rows_of(requests: list[RequestRow]) -> list[list[Cell]]:
    """Turns the requests of a project into rows of the file.

    :param requests: Rows of ``helpers.project_requests``.
    :return: One row per request, in the order of ``HEADERS``.
    """
    found: list[list[Cell]] = []
    for row in requests:
        request = row.request
        person = row.person.person if row.person is not None else None
        first, last = None, row.name
        if row.person is not None and row.person.register:
            first, last = row.person.register.first_name, row.person.register.last_name
        elif person is not None and row.person is not None and not row.person.member_name:
            first, last = person.first_name, person.last_name
        elif row.person is not None and row.person.member_name:
            first, last = split_name(row.person.member_name)
        previous = ""
        if row.previous is not None:
            previous = STATUS_WORDS[row.previous.status]
            if row.previous.shifts:
                previous += f" ({row.previous.shifts} Schichten)"
        found.append(
            [
                first,
                last,
                row.person.phone if row.person else None,
                row.person.email if row.person else None,
                person.circle if person else None,
                person.affiliation if person else None,
                STATUS_WORDS[request.status],
                request.requested_by_name,
                request.requested_on,
                request.shifts,
                request.wishes,
                request.note,
                previous or None,
            ]
        )
    return found


def to_xlsx(rows: list[list[Cell]], sheet_name: str) -> bytes:
    """Writes rows as Excel file with one sheet, header bold and frozen with a filter.

    Text is always stored as text, so a cell starting with ``=`` never becomes a formula.

    :param rows: Data rows in the order of ``HEADERS``.
    :param sheet_name: Name of the sheet, at most 31 characters are kept.
    :return: File content.
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "".join(c for c in sheet_name if c not in "[]:*?/\\")[:31] or "Anfragen"
    sheet.append(HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row_index, row in enumerate(rows, start=2):
        for column_index, value in enumerate(row, start=1):
            if isinstance(value, str):
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, date):
                cell.number_format = "DD.MM.YYYY"
    for column_index, header in enumerate(HEADERS, start=1):
        sheet.column_dimensions[get_column_letter(column_index)].width = max(12, len(header) + 2)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render(requests: list[RequestRow], file_format: str, project: PlanningProject) -> bytes:
    """Writes the request list in one of ``FORMATS``.

    :param requests: Rows of ``helpers.project_requests``.
    :param file_format: ``csv`` or ``xlsx``.
    :param project: The project, names the sheet.
    :return: File content.
    :raises ValueError: for an unknown format.
    """
    rows = rows_of(requests)
    if file_format == "csv":
        days = [
            [value.strftime("%d.%m.%Y") if isinstance(value, date) else value for value in row]
            for row in rows
        ]
        return csv_bytes(days, HEADERS)
    if file_format == "xlsx":
        return to_xlsx(rows, project.name)
    raise ValueError(file_format)


def file_name(slug: str, project: PlanningProject, extension: str, day: date) -> str:
    """Names the downloaded file.

    :param slug: Short name of the group.
    :param project: The project.
    :param extension: ``csv`` or ``xlsx``.
    :param day: Day of the export.
    :return: Name like ``helfer-beispielstadt-sommerfest-2027-2026-12-06.xlsx``.
    """
    return f"helfer-{slug}-{slugify(project.name) or 'projekt'}-{day.isoformat()}.{extension}"
