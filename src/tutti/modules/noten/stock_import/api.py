# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the stock import: one call that checks a table and, when asked, creates the score sets.

``dry_run`` is on by default, so a client always sees the report before it changes anything.
Without a ``mapping`` the columns are guessed from the headers; the answer names the headers and
the mapping used, so a client can show and correct it. The file is never stored.
"""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from pydantic import Field

from tutti.api.errors import ApiError, refusal, refused_field
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.noten.access import ApiWriteAccess
from tutti.modules.noten.stock_import.service import (
    FIELDS,
    ColumnMappingError,
    ImportConflictError,
    ImportFileError,
    analyze,
    apply_import,
    parse_table,
    resolve_mapping,
    suggest_mapping,
)
from tutti.ratelimit import enforce
from tutti.table_import import MAX_PLAN_LENGTH, read_upload

router = APIRouter(prefix="/api/v1/g/{slug}/stock-import", tags=["noten"])


class ImportRow(ResponseModel):
    """What happens with one row."""

    row: int = Field(description="Row number as in a spreadsheet, the header is row 1")
    action: Literal["create", "reuse", "skip", "error"] = Field(
        description="`create`, `reuse` (piece exists in the catalog), `skip`, `error`"
    )
    messages: list[str]
    values: dict[str, str]


class ImportResult(ResponseModel):
    """Report of the check and, after a real run, the number of created score sets."""

    headers: list[str]
    mapping: dict[str, int] = Field(description="Field key to column index that was used")
    rows: list[ImportRow]
    importable: int
    errors: int
    created: int = Field(description="Score sets created, 0 for a dry run")


@router.post("")
def run_import(
    request: Request,
    ctx: ApiWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    mapping: Annotated[
        str,
        Form(
            max_length=MAX_PLAN_LENGTH,
            description=f"JSON: field to column index or header name; fields: {list(FIELDS)}",
        ),
    ] = "",
    dry_run: Annotated[bool, Form()] = True,
) -> ImportResult:
    """Checks a CSV or xlsx file and, with ``dry_run=false``, creates the score sets.

    Rows with errors are reported and left out; the other rows are created in one transaction.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param file: CSV or xlsx file.
    :param mapping: Optional column mapping as JSON, guessed from the headers when empty.
    :param dry_run: ``true`` (default) only reports.
    :return: The report.
    :raises HTTPException: 422 for unreadable files or mappings, 409 when an archive number was
        taken meanwhile, 429 when the user used up the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        table = parse_table(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        raise refused_field("file", str(error)) from error
    try:
        if mapping.strip():
            raw = json.loads(mapping)
            if not isinstance(raw, dict):
                raise ColumnMappingError(_("Die Zuordnung muss ein JSON-Objekt sein."))
            columns = resolve_mapping(table.headers, raw)
        else:
            columns = suggest_mapping(table.headers)
        report = analyze(db, ctx.group.id, ctx.group.account_id, table, columns)
    except json.JSONDecodeError as error:
        raise refused_field("mapping", _("Die Zuordnung ist kein JSON.")) from error
    except ColumnMappingError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error

    created = 0
    if not dry_run:
        try:
            created = apply_import(db, ctx.group.id, ctx.group.account_id, report)
        except ImportConflictError as error:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "version_conflict",
                _("Eine Archivnummer wurde inzwischen vergeben."),
            ) from error
    return ImportResult(
        headers=list(table.headers),
        mapping=columns,
        rows=[
            ImportRow(row=r.number, action=r.action, messages=r.messages, values=r.values)
            for r in report.rows
        ],
        importable=report.importable,
        errors=report.count("error"),
        created=created,
    )
