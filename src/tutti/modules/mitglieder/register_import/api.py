# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the import of members (#722): check lists, then write them; and a ZIP file of photos.

``POST …/register/import/analyze`` only reports, ``POST …/register/import/apply`` checks the same
way and writes the result in one transaction. Without ``options`` only what is certain is taken
over; the answer names each choice, also the open ones, with its key, so a client can show and set
it. The files are never stored. All three routes need ``mitglieder.einrichten`` and
``mitglieder.bearbeiten``.
"""

from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from pydantic import Field, ValidationError

from tutti.api.errors import ApiError, refusal, refused_field
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.mitglieder.access import ApiRegisterImportAccess, account_scope
from tutti.modules.mitglieder.register_import.photos import import_photos
from tutti.modules.mitglieder.register_import.reading import ROLE_LABELS, RefusedImportError
from tutti.modules.mitglieder.register_import.service import (
    MAX_FILES,
    ImportConflictError,
    Options,
    Outcome,
    Report,
    analyze,
    apply_import,
    lock_import,
    read_files,
)
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, Sheet, read_upload

router = APIRouter(prefix="/api/v1/g/{slug}/register/import", tags=["mitglieder"])

# Longest text of the choices; the framework takes at most 1 MiB for a field of a form
MAX_OPTIONS_LENGTH = 1_000_000

ValueChoiceKind = Literal["status", "area", "function", "instrument", "qualification"]


class ValueChoiceInput(RequestModel):
    """What a name in the files stands for."""

    kind: ValueChoiceKind
    source: str = Field(
        description="The name in the files; empty with the kind `status` for all new people whose "
        "status, areas and functions no list tells"
    )
    target: str = Field(description="`new`, `skip` or the id of a value or instrument")


class RegisterImportOptions(RequestModel):
    """The choices for an import, sent as JSON in the field `options`."""

    columns: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description="Role by column index (as text), by the name of the sheet. A sheet that is "
        "named here is read with exactly these columns, the others by their headers. Roles: "
        + ", ".join(f"`{role}`" for role in ROLE_LABELS),
    )
    values: list[ValueChoiceInput] = Field(default_factory=list)
    salutations: dict[str, str] = Field(
        default_factory=dict,
        description="`keep`, `empty`, `Frau` or `Herr` by the salutation in the files",
    )
    people: dict[str, str] = Field(
        default_factory=dict,
        description="`new`, `skip` or the key of a candidate by the key of a question",
    )
    left_out: list[str] = Field(
        default_factory=list, description="Keys of people who are not imported"
    )
    overwrite: bool = Field(
        default=False, description="Whether differing data of the files replace those in Tutti"
    )
    checked: str = Field(
        default="",
        description="`digest` of the report the user has seen; `apply` answers 409 when it would "
        "write something else",
    )


class ImportSheetOut(ResponseModel):
    """One list with the columns that were read."""

    name: str
    headers: list[str]
    columns: dict[str, str] = Field(description="Role by column index (as text)")
    rows: int
    unused: list[str] = Field(description="Headers of the columns with content that are left out")


class ImportTargetOut(ResponseModel):
    """A value or instrument a name can be assigned to."""

    id: str
    name: str


class ImportValueOut(ResponseModel):
    """A name in the files and what it stands for."""

    kind: ValueChoiceKind
    source: str = Field(
        description="Empty for the new people whose status, areas and functions no list tells"
    )
    target: str = Field(
        description="`new`, `skip` or an id; empty when nobody has decided yet, the name stays out"
    )
    rows: int = Field(description="How many rows have the name")
    association_name: str = Field(description="What the association calls the function")
    note: str = Field(description="Why it is left out")
    options: list[ImportTargetOut]


class ImportSalutationOut(ResponseModel):
    """A salutation in the files and what is stored."""

    source: str
    target: str = Field(description="`keep`, `empty`, `Frau` or `Herr`")
    suggestion: str = Field(description="What the word suggests, only applied when chosen")
    rows: int


class ImportCandidateOut(ResponseModel):
    """Somebody a row could belong to."""

    key: str
    label: str


class ImportQuestionOut(ResponseModel):
    """A row that has to be assigned to a person."""

    key: str
    source: str = Field(description="List and line")
    name: str
    reason: str
    candidates: list[ImportCandidateOut]
    decision: str = Field(description="`new`, `skip`, a key or empty; an open row is left out")


class ImportPersonOut(ResponseModel):
    """What happens to one person."""

    key: str
    label: str
    person_id: str | None = Field(description="`null` for a new person")
    action: Literal["create", "update", "unchanged", "skip"]
    sources: list[str] = Field(description="Lists and lines the person was built from")
    changes: dict[str, list[str]] = Field(description="German field name to old and new value")
    contacts: list[str] = Field(description="Contacts that are added")
    entries: list[str] = Field(
        description="Status, areas, functions, instruments and qualifications that are added"
    )
    warnings: list[str]


class ImportProblemOut(ResponseModel):
    """Something that is or was left out."""

    source: str
    reason: str


class RegisterImportOutcomeOut(ResponseModel):
    """What a real run wrote."""

    created: int
    updated: int
    values: int = Field(description="New values in the lists")
    problems: list[ImportProblemOut] = Field(description="What a rule has refused")


class RegisterImportResult(ResponseModel):
    """Report of the check and, after `apply`, what was written."""

    sheets: list[ImportSheetOut]
    values: list[ImportValueOut]
    salutations: list[ImportSalutationOut]
    questions: list[ImportQuestionOut]
    people: list[ImportPersonOut]
    dropped: list[ImportProblemOut] = Field(description="Rows that belong to nobody")
    notices: list[str] = Field(description="What the user should know about the check as a whole")
    importable: int = Field(description="People that `apply` creates or changes")
    digest: str = Field(description="Identifies what `apply` would write")
    outcome: RegisterImportOutcomeOut | None = Field(description="`null` for `analyze`")


class RegisterPhotoImportResult(ResponseModel):
    """What became of the photos."""

    stored: int
    kept: int = Field(description="People who have a photo and keep it")
    problems: list[ImportProblemOut]


def _roles(sheets: tuple[Sheet, ...], guessed: Report, options: RegisterImportOptions) -> list:
    """Puts the columns the client names over the guessed ones.

    :param sheets: The lists.
    :param guessed: Report with the guess.
    :param options: Choices of the client.
    :return: Role per column by sheet.
    :raises RefusedImportError: For an unknown sheet, column or role.
    """
    roles = [list(row) for row in guessed.roles]
    names = [sheet.name for sheet in sheets]
    for name, columns in options.columns.items():
        if name not in names:
            raise RefusedImportError(
                _("Das Blatt „{name}“ gibt es nicht.").format(name=name), f"options.columns.{name}"
            )
        index = names.index(name)
        roles[index] = [""] * len(roles[index])
        for column, role in columns.items():
            if not (column.isdecimal() and int(column) < len(roles[index])):
                raise RefusedImportError(
                    _("Die Spalte „{column}“ gibt es in „{name}“ nicht.").format(
                        column=column, name=name
                    ),
                    f"options.columns.{name}.{column}",
                )
            if role and role not in ROLE_LABELS:
                raise RefusedImportError(
                    _("Ungültiges Feld für die Spalte „{column}“.").format(column=column),
                    f"options.columns.{name}.{column}",
                )
            roles[index][int(column)] = role
    return roles


def upload_contents(request: Request, files: list[UploadFile]) -> Iterator[tuple[str, bytes]]:
    """Reads the uploads one after the other, only when the next one is wanted.

    :param request: Current request.
    :param files: The uploads.
    :return: Name and content of each.
    :raises RefusedImportError: For a file over the upload limit, with its place.
    """
    for place, file in enumerate(files):
        try:
            content = read_upload(request, file)
        except ImportFileError as error:
            raise RefusedImportError(str(error), f"files.{place}") from error
        yield file.filename or "", content


def parse_options[M: RequestModel](model: type[M], raw: str) -> M:
    """Reads the choices of a client, JSON in one field of the form.

    :param model: The model of the choices.
    :param raw: The JSON text, empty for no choices.
    :return: The choices.
    :raises HTTPException: 422 for text that does not fit the model.
    """
    try:
        return model.model_validate_json(raw.strip() or "{}")
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        # The path of the field leads on into the JSON
        raise refused_field(
            ".".join(("options", *(str(part) for part in first["loc"]))),
            _("Die Angaben für den Import stimmen nicht: {where} {reason}")
            .format(where=where, reason=first["msg"])
            .strip(),
        ) from error


def _check(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: list[UploadFile],
    raw: str,
    *,
    writes: bool = False,
) -> tuple[Report, RegisterImportOptions]:
    """Reads the files and compares them with the card index.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: CSV or xlsx files.
    :param raw: JSON text of the choices, empty for the guess.
    :param writes: Whether the report is written next: nobody else changes the card index from the
        comparison to the commit. The files are read before, nobody has to wait for that.
    :return: The report and the choices.
    :raises HTTPException: 422 for unreadable files or choices, 429 over the upload limit.
    """
    enforce(request, "upload", str(ctx.user.id))
    chosen = parse_options(RegisterImportOptions, raw)
    try:
        sheets = read_files(upload_contents(request, files))
        if writes:
            lock_import(db, account_scope(ctx))
        roles = None
        if chosen.columns:
            roles = _roles(sheets, analyze(db, ctx, sheets, Options()), chosen)
    except RefusedImportError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    options = Options(
        roles=roles,
        values={(value.kind, value.source.lower()): value.target for value in chosen.values},
        salutations=chosen.salutations,
        people=chosen.people,
        left_out=frozenset(chosen.left_out),
        overwrite=chosen.overwrite,
    )
    return analyze(db, ctx, sheets, options), chosen


def _result(report: Report, outcome: Outcome | None) -> RegisterImportResult:
    """Converts a report for the answer.

    :param report: The report of ``analyze``.
    :param outcome: What was written, ``None`` for a check.
    :return: The answer.
    """
    return RegisterImportResult(
        sheets=[
            ImportSheetOut(
                name=sheet.name,
                headers=list(sheet.table.headers),
                columns={str(i): role for i, role in enumerate(roles) if role},
                rows=len(sheet.table.rows),
                unused=report.unused(index),
            )
            for index, (sheet, roles) in enumerate(zip(report.sheets, report.roles, strict=True))
        ],
        values=[
            ImportValueOut(
                kind=choice.kind,
                source=choice.source,
                target=choice.target,
                rows=choice.count,
                association_name=choice.association_name,
                note=choice.note,
                options=[ImportTargetOut(id=key, name=name) for key, name in choice.options],
            )
            for choice in report.values
        ],
        salutations=[
            ImportSalutationOut(
                source=choice.source,
                target=choice.target,
                suggestion=choice.suggestion,
                rows=choice.count,
            )
            for choice in report.salutations
        ],
        questions=[
            ImportQuestionOut(
                key=question.row.key,
                source=question.row.source,
                name=question.row.name,
                reason=question.reason,
                candidates=[
                    ImportCandidateOut(key=candidate.key, label=candidate.label)
                    for candidate in question.candidates
                ],
                decision=question.decision,
            )
            for question in report.questions
        ],
        people=[
            ImportPersonOut(
                key=plan.key,
                label=plan.label,
                person_id=str(plan.person.id) if plan.person else None,
                action=plan.action,
                sources=plan.sources,
                changes={label: list(pair) for label, pair in plan.changes.items()},
                contacts=[contact["value"] for contact in plan.contacts],
                entries=[entry.text for entry in plan.entries],
                warnings=plan.warnings,
            )
            for plan in report.people
        ],
        dropped=[ImportProblemOut(source=where, reason=why) for where, why in report.dropped],
        notices=report.notices,
        importable=report.importable,
        digest=report.digest,
        outcome=RegisterImportOutcomeOut(
            created=outcome.created,
            updated=outcome.updated,
            values=outcome.values,
            problems=[ImportProblemOut(source=who, reason=why) for who, why in outcome.problems],
        )
        if outcome
        else None,
    )


@router.post("/analyze")
def analyze_lists(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File(), Shown(max_items=MAX_FILES)],
    options: Annotated[
        str, Form(max_length=MAX_OPTIONS_LENGTH, description="JSON of `RegisterImportOptions`")
    ] = "",
) -> RegisterImportResult:
    """Checks lists of members and reports what ``apply`` would do, without changing anything.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: CSV or xlsx files, all lists of the other program at once.
    :param options: Optional choices as JSON.
    :return: The report.
    :raises HTTPException: 422 for unreadable files or choices, 429 over the upload limit.
    """
    report, _chosen = _check(request, ctx, db, files, options)
    return _result(report, None)


@router.post("/apply")
def apply_lists(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File(), Shown(max_items=MAX_FILES)],
    options: Annotated[
        str, Form(max_length=MAX_OPTIONS_LENGTH, description="JSON of `RegisterImportOptions`")
    ] = "",
) -> RegisterImportResult:
    """Checks lists of members and writes the result in one transaction.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: CSV or xlsx files, all lists of the other program at once.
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
    # The report describes the state before, the ids of new values come in while writing
    before = _result(report, None)
    try:
        outcome = apply_import(db, ctx, report)
    except ImportConflictError as error:
        db.rollback()
        raise conflict from error
    db.commit()
    return before.model_copy(update={"outcome": _result(report, outcome).outcome})


@router.post("/photos")
def import_photo_archive(
    request: Request,
    ctx: ApiRegisterImportAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    replace: Annotated[
        bool, Form(description="Whether people who have a photo get the new one")
    ] = False,
) -> RegisterPhotoImportResult:
    """Stores the photos of a ZIP file whose pictures are named after the member numbers.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The ZIP file.
    :param replace: Whether photos that are there are replaced.
    :return: What was stored and what was left out.
    :raises HTTPException: 422 for a file that is no ZIP or holds too many pictures, 429 over the
        upload limit.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        outcome = import_photos(
            db, request.app.state.settings, ctx, read_upload(request, file), replace=replace
        )
    except ImportFileError as error:
        # Whatever is wrong with the content, the archive is the only file
        raise refused_field("file", str(error)) from error
    db.commit()
    return RegisterPhotoImportResult(
        stored=outcome.stored,
        kept=outcome.kept,
        problems=[ImportProblemOut(source=name, reason=why) for name, why in outcome.problems],
    )
