# SPDX-License-Identifier: AGPL-3.0-or-later
"""CSV export of a setlist for the GEMA music sequence (Musikfolge).

The columns and their order follow the print variant ``gema``, so the sheet and the file say the
same. The file is UTF-8 with a byte order mark and uses semicolons, because that is what Excel in
a German locale opens correctly. Headings and breaks are left out, and so is a total row. A played
setlist exports its frozen snapshot, like the print view.
"""

import csv
import io
import re
from collections.abc import Sequence

from tutti.models import Setlist, SetlistEntryKind
from tutti.modules.noten.catalog.service import format_duration
from tutti.modules.noten.setlists.service import SetlistRow, setlist_rows

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
BYTE_ORDER_MARK = "﻿"
HEADER = ("Titel", "Komponist", "Arrangeur", "Verlag", "GEMA-Werknummer", "Dauer")
# A spreadsheet runs cells that start with one of these as a formula, a tab or CR hides the sign
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
UNSAFE_FILENAME_CHARACTERS = re.compile(r"[^\w\- ]+")


def safe_cell(value: str | None) -> str:
    """Neutralizes a cell that a spreadsheet would run as a formula (CSV injection).

    A single quote in front makes Excel and LibreOffice show the text as it is.

    :param value: Text of the cell, may be ``None``.
    :return: The text, with a leading quote when it starts like a formula.
    """
    text = value or ""
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


def gema_csv(rows: Sequence[SetlistRow]) -> bytes:
    """Builds the CSV of the pieces in a setlist, in the order of the setlist.

    :param rows: Rows of the setlist, live or from the snapshot.
    :return: UTF-8 with byte order mark, semicolon separated, lines end with CRLF.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(HEADER)
    for row in rows:
        if row.kind != SetlistEntryKind.PIECE:
            continue
        writer.writerow(
            [
                safe_cell(row.title),
                safe_cell(row.composer),
                safe_cell(row.arranger),
                safe_cell(row.publisher),
                safe_cell(row.gema_work_number),
                format_duration(row.duration_seconds),
            ]
        )
    return (BYTE_ORDER_MARK + buffer.getvalue()).encode("utf-8")


def gema_csv_for(setlist: Setlist) -> bytes:
    """Builds the CSV of a setlist, from the snapshot once it was played.

    :param setlist: Setlist with entries loaded.
    :return: The file content.
    """
    return gema_csv(setlist_rows(setlist))


def csv_filename(setlist: Setlist) -> str:
    """Builds the download name, made from the name and the date of the setlist.

    :param setlist: The setlist.
    :return: Name like ``GEMA_Frühjahrskonzert_2026-05-01.csv``.
    """
    parts = ["GEMA", UNSAFE_FILENAME_CHARACTERS.sub("-", setlist.name).strip(" -")]
    if setlist.event_date:
        parts.append(setlist.event_date.isoformat())
    return "_".join(part for part in parts if part) + ".csv"
