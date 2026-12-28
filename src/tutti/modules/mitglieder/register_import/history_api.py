# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the import of the history of members (#1376): check a workbook, then write it.

``POST …/register/import/history/analyze`` only reports, ``…/apply`` checks the same way and
writes the result in one transaction. Both need the rights of the other import; the sheets with
fees and bank data also ``mitglieder.beitraege``, without it they are left out and the answer says
so. The workbook is never stored.
"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from pydantic import Field

from tutti.api.errors import ApiError, refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.mitglieder.access import ApiRegisterImportAccess, account_scope
from tutti.modules.mitglieder.register_import.api import (
    MAX_OPTIONS_LENGTH,
    ImportProblemOut,
    ImportTargetOut,
    parse_options,
    upload_contents,
)
from tutti.modules.mitglieder.register_import.history import (
    HistoryOptions,
    HistoryOutcome,
    HistoryReport,
    analyze,
    apply_history,
    without_hidden,
)
from tutti.modules.mitglieder.register_import.reading import RefusedImportError
from tutti.modules.mitglieder.register_import.service import (
    MAX_FILES,
    MAX_TOTAL_ROWS,
    ImportConflictError,
    lock_import,
    read_files,
)
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/register/import/history", tags=["mitglieder"])

HistoryNameKind = Literal[
    "status", "area", "function", "instrument", "honour", "qualification", "relation", "fee"
]
HistoryEntryKind = Literal[
    "details",
    "status",
    "area",
    "function",
    "instrument",
    "honour",
    "qualification",
    "relation",
    "fee",
    "bank",
]


class HistoryNameInput(RequestModel):
    """What a name in the workbook stands for."""

    kind: HistoryNameKind
    source: str = Field(description="The name in the workbook")
    target: str = Field(
        description="`new`, `skip` or the `id` of one of the `options` of the report; "
        "instruments and relations cannot be `new`"
    )


class RegisterHistoryOptions(RequestModel):
    """The choices for the import of a history, sent as JSON in the field `options`."""

    names: list[HistoryNameInput] = Field(default_factory=list)
    fees_from: date | None = Field(
        default=None,
        description="First day of the fees whose row has none; without it they are left out",
    )
    checked: str = Field(
        default="",
        description="`digest` of the report the user has seen; `apply` answers 409 when it would "
        "write something else",
    )


class HistorySheetOut(ResponseModel):
    """One sheet of the workbook."""

    name: str
    kind: str = Field(
        description="`details`, `period`, `honour`, `qualification`, `relation`, `fee`, `bank`, or "
        "empty for a sheet that is left out"
    )
    rows: int


class HistoryNameOut(ResponseModel):
    """A name in the workbook and what it stands for."""

    kind: HistoryNameKind
    source: str
    target: str = Field(
        description="`new`, `skip` or an id; empty when nobody has decided yet, the rows with the "
        "name stay out"
    )
    rows: int = Field(description="How many rows have the name")
    note: str = Field(description="What to look at")
    options: list[ImportTargetOut]


class HistoryEntryOut(ResponseModel):
    """What becomes of one row."""

    kind: HistoryEntryKind
    source: str = Field(description="Sheet and line")
    text: str
    action: Literal["add", "change", "same", "skip"] = Field(
        description="`change` fills something that is empty in Tutti, `same` is there already"
    )
    reason: str = Field(description="Why it is left out")


class HistoryPersonOut(ResponseModel):
    """What the workbook brings for one person."""

    person_id: str
    label: str
    entries: list[HistoryEntryOut]


class RegisterHistoryOutcomeOut(ResponseModel):
    """What a real run wrote."""

    people: int
    entries: int
    names: int = Field(description="New values, honours and kinds of fees")
    problems: list[ImportProblemOut] = Field(description="What a rule has refused")


class RegisterHistoryResult(ResponseModel):
    """Report of the check and, after `apply`, what was written."""

    sheets: list[HistorySheetOut]
    names: list[HistoryNameOut]
    people: list[HistoryPersonOut]
    dropped: list[ImportProblemOut] = Field(
        description="Rows that cannot be read or belong to nobody"
    )
    notices: list[str] = Field(description="What the user should know about the check as a whole")
    fees_from: date | None = Field(description="The first day used for fees without one")
    importable: int = Field(description="Entries that `apply` writes")
    digest: str = Field(description="Identifies what `apply` would write")
    outcome: RegisterHistoryOutcomeOut | None = Field(description="`null` for `analyze`")


def _result(report: HistoryReport) -> RegisterHistoryResult:
    """Converts a report for the answer.

    :param report: The report of ``analyze``.
    :return: The answer without an outcome.
    """
    return RegisterHistoryResult(
        sheets=[
            HistorySheetOut(name=sheet.name, kind=kind, rows=len(sheet.table.rows))
            for sheet, kind in zip(report.sheets, report.kinds, strict=True)
        ],
        names=[
            HistoryNameOut(
                kind=choice.kind,
                source=choice.source,
                target=choice.target,
                rows=choice.count,
                note=choice.note,
                options=[ImportTargetOut(id=key, name=name) for key, name in choice.options],
            )
            for choice in report.names
        ],
        people=[
            HistoryPersonOut(
                person_id=str(plan.person.id),
                label=plan.label,
                entries=[
                    HistoryEntryOut(
                        kind=entry.kind,
                        source=entry.source,
                        text=entry.text,
                        action=entry.action,
                        reason=entry.reason,
                    )
                    for entry in plan.entries
                ],
            )
            for plan in report.people
        ],
        dropped=[ImportProblemOut(source=where, reason=why) for where, why in report.dropped],
        notices=report.notices,
        fees_from=report.options.fees_from,
        importable=report.importable,
        digest=report.digest,
        outcome=None,
    )


def _outcome(outcome: HistoryOutcome) -> RegisterHistoryOutcomeOut:
    """Converts what was written.

    :param outcome: What was written.
    :return: The API model.
    """
    return RegisterHistoryOutcomeOut(
        people=outcome.people,
        entries=outcome.entries,
        names=outcome.created,
        problems=[ImportProblemOut(source=who, reason=why) for who, why in outcome.problems],
    )


def _check(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: list[UploadFile],
    raw: str,
    *,
    writes: bool = False,
) -> tuple[HistoryReport, RegisterHistoryOptions]:
    """Reads the workbook and compares it with the card index.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: The workbook, or its sheets as CSV files.
    :param raw: JSON text of the choices.
    :param writes: Whether the report is written next: nobody else changes the card index from the
        comparison to the commit. The files are read before, nobody has to wait for that.
    :return: The report and the choices.
    :raises HTTPException: 422 for unreadable files or choices, 429 over the upload limit.
    """
    enforce(request, "upload", str(ctx.user.id))
    chosen = parse_options(RegisterHistoryOptions, raw)
    options = HistoryOptions(
        {(name.kind, name.source.lower()): name.target for name in chosen.names},
        chosen.fees_from,
    )
    try:
        contents = upload_contents(request, files)
        sheets = without_hidden(ctx, read_files(contents, MAX_TOTAL_ROWS, sheet_names=True))
        if writes:
            lock_import(db, account_scope(ctx))
        return analyze(db, request.app.state.settings, ctx, sheets, options), chosen
    except RefusedImportError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error


@router.post("/analyze")
def analyze_history(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File(), Shown(max_items=MAX_FILES)],
    options: Annotated[
        str, Form(max_length=MAX_OPTIONS_LENGTH, description="JSON of `RegisterHistoryOptions`")
    ] = "",
) -> RegisterHistoryResult:
    """Checks a workbook with the history of members and changes nothing.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: The workbook, or its sheets as CSV files named like the sheets.
    :param options: Optional choices as JSON.
    :return: The report.
    :raises HTTPException: 422 for unreadable files or choices, 429 over the upload limit.
    """
    report, _chosen = _check(request, ctx, db, files, options)
    return _result(report)


@router.post("/apply")
def apply_history_files(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File(), Shown(max_items=MAX_FILES)],
    options: Annotated[
        str, Form(max_length=MAX_OPTIONS_LENGTH, description="JSON of `RegisterHistoryOptions`")
    ] = "",
) -> RegisterHistoryResult:
    """Checks a workbook with the history of members and writes the result in one transaction.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: The workbook, or its sheets as CSV files named like the sheets.
    :param options: Optional choices as JSON.
    :return: The report with what was written.
    :raises HTTPException: 422 for unreadable files or choices, 429 over the upload limit, 409
        when the card index has changed since the check; nothing is written then.
    """
    conflict = ApiError(
        status.HTTP_409_CONFLICT,
        "version_conflict",
        _("Inzwischen hat sich in der Kartei etwas geändert. Bitte neu prüfen."),
    )
    report, chosen = _check(request, ctx, db, files, options, writes=True)
    if chosen.checked and chosen.checked != report.digest:
        raise conflict
    # The report describes the state before, the ids of new names come in while writing
    before = _result(report)
    try:
        outcome = apply_history(db, request.app.state.settings, ctx, report)
    except ImportConflictError as error:
        db.rollback()
        raise conflict from error
    db.commit()
    return before.model_copy(update={"outcome": _outcome(outcome)})
