# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the import of the books of another program (#1377): check a workbook, then write it.

``POST …/accounting/import/analyze`` only reports, ``…/apply`` checks the same way and writes the
result in one transaction, or nothing. Both need ``buchhaltung.einrichten`` and
``buchhaltung.buchen``. The workbook is never stored.
"""

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from pydantic import Field, ValidationError

from tutti.api.errors import ApiError, refused_field
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.buchhaltung.access import ApiBooksImportAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.books_import.planning import (
    PROGRAM_LENGTH,
    BooksOptions,
    BooksReport,
    analyze,
)
from tutti.modules.buchhaltung.books_import.reading import read_file
from tutti.modules.buchhaltung.books_import.writing import apply_books
from tutti.modules.buchhaltung.setup import lock_books
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, read_upload

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/import", tags=["accounting"])

# Longest text of the choices, a few hundred accounts and cost centers
MAX_OPTIONS_LENGTH = 1_000_000
ImportKind = Literal["money", "ledger", "center"]


class BooksTargetInput(RequestModel):
    """What an account or cost center of the workbook stands for."""

    kind: ImportKind
    source: str = Field(description="`source` of the choice in the report")
    target: str = Field(
        description="`new`, the `id` of one of the `options` of the report or, for a cost center, "
        "`skip`"
    )


class AccountingImportOptions(RequestModel):
    """The choices for the import of books, sent as JSON in the field `options`."""

    program: str = Field(
        default="",
        max_length=PROGRAM_LENGTH,
        description="Name of the other program, every entry names it as the reason why it has no "
        "receipt",
    )
    targets: list[BooksTargetInput] = Field(default_factory=list)
    archive: bool | None = Field(
        default=None,
        description="Whether new ledger accounts and cost centers are archived afterwards; `null` "
        "does it when the club has a chart of accounts already",
    )
    accept_differences: bool = Field(
        default=False, description="Whether to import although balances do not fit"
    )
    checked: str = Field(
        default="",
        description="`digest` of the report the user has seen; `apply` answers 409 when it would "
        "write something else",
    )


class BooksOptionOut(ResponseModel):
    """An account or cost center of the club."""

    id: str
    name: str


class BooksChoiceOut(ResponseModel):
    """An account or cost center of the workbook and what it stands for."""

    kind: ImportKind
    source: str = Field(description="Number of the account, name of the cost center in lower case")
    label: str
    target: str = Field(description="`new`, `skip` or an id; empty while nobody has decided")
    number: str = Field(description="Number a new ledger account gets, empty for others")
    rows: int = Field(description="How many rows name it")
    options: list[BooksOptionOut]


class BooksYearOut(ResponseModel):
    """What comes into a fiscal year."""

    label: str = Field(description="Calendar year or years")
    new: bool = Field(description="Whether the year is created")
    entries: int
    income: Decimal
    expenses: Decimal
    transfers: int = Field(description="How many of the entries only move money")


class BooksDifferenceOut(ResponseModel):
    """A balance of the other program that does not fit its entries."""

    year: str
    account: str
    balance: Literal["opening", "closing"]
    expected: Decimal = Field(description="What the workbook says")
    computed: Decimal = Field(description="What follows from the entries")


class BooksProblemOut(ResponseModel):
    """Something that stops the import."""

    source: str = Field(description="Sheet and line, account or fiscal year")
    reason: str


class BooksOutcomeOut(ResponseModel):
    """What was written."""

    entries: int
    fiscal_years: int
    money_accounts: int
    ledger_accounts: int
    cost_centers: int


class AccountingImportResult(ResponseModel):
    """Report of the check and, after `apply`, what was written."""

    choices: list[BooksChoiceOut]
    years: list[BooksYearOut]
    differences: list[BooksDifferenceOut]
    problems: list[BooksProblemOut] = Field(description="With one of them `apply` writes nothing")
    notices: list[str]
    archive: bool = Field(description="Whether new accounts and cost centers are archived")
    ready: bool = Field(description="Whether `apply` would write it with these choices")
    digest: str = Field(description="Identifies what `apply` would write")
    outcome: BooksOutcomeOut | None = Field(description="`null` for `analyze`")


def _result(report: BooksReport) -> AccountingImportResult:
    """Converts a report for the answer.

    :param report: The report of ``analyze``.
    :return: The answer without an outcome.
    """
    return AccountingImportResult(
        choices=[
            BooksChoiceOut(
                kind=choice.kind,
                source=choice.source,
                label=choice.label,
                target=choice.target,
                number=choice.number,
                rows=choice.rows,
                options=[BooksOptionOut(id=key, name=name) for key, name in choice.options],
            )
            for choice in report.choices
        ],
        years=[
            BooksYearOut(
                label=year.label,
                new=year.new,
                entries=year.entries,
                income=year.income,
                expenses=year.expenses,
                transfers=year.transfers,
            )
            for year in report.years
        ],
        differences=[
            BooksDifferenceOut(
                year=row.year,
                account=row.account,
                balance=row.what,
                expected=row.expected,
                computed=row.computed,
            )
            for row in report.differences
        ],
        problems=[BooksProblemOut(source=where, reason=why) for where, why in report.problems],
        notices=report.notices,
        archive=report.archive,
        ready=report.ready,
        digest=report.digest,
        outcome=None,
    )


def _parse_options(raw: str) -> AccountingImportOptions:
    """Reads the choices of a client, JSON in one field of the form.

    :param raw: The JSON text, empty for no choices.
    :return: The choices.
    :raises HTTPException: 422 for text that does not fit the model.
    """
    try:
        return AccountingImportOptions.model_validate_json(raw.strip() or "{}")
    except ValidationError as error:
        first = error.errors()[0]
        place = [str(part) for part in first["loc"]]
        raise refused_field(
            ".".join(("options", *place)),
            _("Die Angaben für den Import stimmen nicht: {where} {reason}")
            .format(where=".".join(place), reason=first["msg"])
            .strip(),
        ) from error


def _check(
    request: Request,
    ctx: ApiBooksImportAccess,
    db: DbSession,
    file: UploadFile,
    chosen: AccountingImportOptions,
    *,
    writes: bool = False,
) -> BooksReport:
    """Reads the workbook and compares it with the books.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The workbook.
    :param chosen: The choices.
    :param writes: Whether the report is written next: nobody else changes the books from the
        comparison to the commit. The file is read before, nobody has to wait for that.
    :return: The report.
    :raises HTTPException: 422 for an unreadable file, 429 over the upload limit.
    """
    enforce(request, "upload", str(ctx.user.id))
    options = BooksOptions(
        program=chosen.program.strip(),
        targets={(row.kind, row.source): row.target for row in chosen.targets},
        archive=chosen.archive,
        accept_differences=chosen.accept_differences,
    )
    try:
        sheets = read_file(file.filename or "", read_upload(request, file))
        if writes:
            lock_books(db, account_scope(ctx))
        return analyze(db, account_scope(ctx), sheets, options)
    except ImportFileError as error:
        raise refused_field("file", str(error)) from error


Options = Annotated[
    str, Form(max_length=MAX_OPTIONS_LENGTH, description="JSON of `AccountingImportOptions`")
]


@router.post("/analyze")
def analyze_books(
    request: Request,
    ctx: ApiBooksImportAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    options: Options = "",
) -> AccountingImportResult:
    """Checks a workbook with the books of another program and changes nothing.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The workbook.
    :param options: Optional choices as JSON.
    :return: The report.
    :raises HTTPException: 422 for an unreadable file or choices, 429 over the upload limit.
    """
    return _result(_check(request, ctx, db, file, _parse_options(options)))


@router.post("/apply")
def apply_books_file(
    request: Request,
    ctx: ApiBooksImportAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    options: Options = "",
) -> AccountingImportResult:
    """Checks a workbook with the books of another program and writes all of it or nothing.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The workbook.
    :param options: Optional choices as JSON.
    :return: The report with what was written.
    :raises HTTPException: 422 for an unreadable file or choices, 429 over the upload limit, 409
        when something is open or the books have changed since the check.
    """
    chosen = _parse_options(options)
    report = _check(request, ctx, db, file, chosen, writes=True)
    if chosen.checked and chosen.checked != report.digest:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "version_conflict",
            _("Inzwischen hat sich in der Buchhaltung etwas geändert. Bitte neu prüfen."),
        )
    if not report.ready:
        reason = _("Es ist noch etwas offen, es wurde nichts übernommen.")
        if report.problems:
            reason += " " + ": ".join(report.problems[0])
        raise ApiError(status.HTTP_409_CONFLICT, "conflict", reason)
    # The report describes the state before, writing gives new accounts their ids
    before = _result(report)
    with api_change(db):
        outcome = apply_books(db, request.app.state.settings, ctx.group, report, ctx.user)
    return before.model_copy(
        update={
            "outcome": BooksOutcomeOut(
                entries=outcome.entries,
                fiscal_years=outcome.years,
                money_accounts=outcome.money_accounts,
                ledger_accounts=outcome.ledger_accounts,
                cost_centers=outcome.cost_centers,
            )
        }
    )
