# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the comparison with forScore (#391), below ``/api/v1/g/{slug}/forscore-sync``.

Two calls, so the second works with JSON only and the MCP server reaches it through
``call_api``, which transfers no files:

- ``POST …/read`` takes the ``.4sb`` or ``.4ss`` and answers its content as JSON (``source``)
  with a suggested library; PDFs of an export are dropped, nothing is stored.
- ``POST …`` takes that ``source`` with library, setlists and decisions and answers the report;
  ``dry_run`` is on by default, so a client always sees what would change first.

The ``source`` is checked again like a file, a client may change it but cannot get past the
checks. Errors in file, source, library, setlist or decision are 400 with a German ``detail``.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field

from tutti.db import DbSession
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.modules.noten.access import ApiWriteAccess
from tutti.modules.noten.forscore_sync.service import (
    FIELDS,
    Decision,
    Report,
    Selection,
    analyze,
    apply_sync,
    check_selection,
    default_selection,
)
from tutti.modules.noten.forscore_sync.source import (
    MAX_FILES,
    MAX_ITEMS,
    MAX_SETLISTS,
    Source,
    SyncFileError,
    read_source,
)
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, read_upload

router = APIRouter(prefix="/api/v1/g/{slug}/forscore-sync", tags=["noten"])

Text = Annotated[str, Field(max_length=MAX_TEXT_LENGTH)]


class ForscoreFile(BaseModel):
    """What forScore knows about one PDF; checked again when sent back."""

    file_path: Text = Field(description="Name of the PDF in forScore; setlist lines refer to it")
    title: Text = Field(description="Title as in forScore, often with the part")
    composer: Text | None = None
    arranger: Text | None = None
    genre: Text | None = None
    tags: list[Text] = Field(default=[], description="Keywords")
    labels: list[Text] = Field(default=[], description="Labels, usually the instrument")
    libraries: list[Text] = Field(default=[], description="forScore libraries of the PDF")
    difficulty: int | None = Field(default=None, description="1 (easy) to 3 (hard)")
    duration_seconds: int | None = None
    tempo_bpm: int | None = None
    time_signature: str | None = Field(default=None, max_length=5, examples=["6/8"])
    musical_key: str | None = Field(
        default=None, max_length=4, description="Key as code, e.g. `Eb`, `F#m`"
    )


class ForscoreSetlistItem(BaseModel):
    """One line of a forScore setlist."""

    title: Text
    file_path: Text | None = Field(
        default=None, description="PDF of the line, null for a separator"
    )
    heading: bool = Field(default=False, description="`true` for a separator")


class ForscoreSetlist(BaseModel):
    """A forScore setlist."""

    name: Text
    library: Text | None = None
    items: list[ForscoreSetlistItem] = Field(max_length=MAX_ITEMS)


class ForscoreSource(BaseModel):
    """Content of a forScore file, as ``…/read`` answers it."""

    kind: Literal["backup", "setlist"]
    files: list[ForscoreFile] = Field(max_length=MAX_FILES)
    setlists: list[ForscoreSetlist] = Field(max_length=MAX_SETLISTS)


class LibraryOut(BaseModel):
    """A forScore library in the file."""

    name: str
    files: int = Field(description="PDFs in it")


class SourceRead(BaseModel):
    """Answer of ``…/read``."""

    source: ForscoreSource
    libraries: list[LibraryOut]
    library: str | None = Field(
        description="Suggested library: named like the group, else the largest"
    )
    setlists: list[int] = Field(
        description="Suggested setlists: the one of a setlist export, none of a backup"
    )


class WorkDecision(BaseModel):
    """Decision for one work. Leave out ``score_set_id`` to keep the automatic hit."""

    score_set_id: uuid.UUID | None = Field(
        default=None, description="Score set of the group the work is; null for none"
    )
    take: list[str] = Field(
        default=[],
        description=f"Fields whose forScore value replaces a differing one: {list(FIELDS)}",
    )


class SyncRequest(BaseModel):
    """Source from ``…/read`` with what to compare and to write."""

    source: ForscoreSource
    library: str | None = Field(default=None, description="Library whose PDFs count, null for all")
    setlists: list[int] = Field(
        default=[], max_length=MAX_SETLISTS, description="Indexes of the setlists to create"
    )
    decisions: dict[str, WorkDecision] = Field(
        default={}, description="Decisions by work `key` from a previous report"
    )
    prefer_forscore: bool = Field(
        default=False, description="Take forScore's value for every differing field"
    )
    dry_run: bool = Field(default=True, description="`true` (default) only reports")


class CandidateOut(BaseModel):
    """A score set that may be the work."""

    score_set_id: uuid.UUID
    title: str
    composer: str | None
    archive_number: str | None
    similarity: int = Field(description="0 to 100")


class ChangeOut(BaseModel):
    """A field forScore has a value for."""

    field: str
    label: str
    tutti: str = Field(description="Value in Tutti as shown, empty when none")
    forscore: str = Field(description="forScore's value as shown")
    action: str = Field(description="`fill` (empty field), `keep` (Tutti's value) or `take`")


class WorkOut(BaseModel):
    """A piece of the file with all its PDFs."""

    key: str = Field(description="Stable id for `decisions`")
    title: str
    composer: str | None
    parts: list[str]
    files: int
    status: str = Field(description="`matched`, `uncertain` (candidates, none chosen), `missing`")
    sure: bool = Field(description="Whether the best candidate is a clear hit")
    score_set_id: uuid.UUID | None
    candidates: list[CandidateOut]
    changes: list[ChangeOut]
    same_as: str | None = Field(
        description="Title of another work of the file with the same score set; it carries the "
        "changes of both, this one has none"
    )


class PlanLineOut(BaseModel):
    """A line of a draft setlist."""

    kind: str = Field(description="`piece` or `heading`")
    text: str = Field(description="Heading or hint; for a piece the title of the work")
    score_set_id: uuid.UUID | None
    work_key: str | None


class SetlistPlanOut(BaseModel):
    """A setlist of the file as it is created."""

    index: int
    name: str
    lines: list[PlanLineOut]


class SyncResultOut(BaseModel):
    """Report and, after a real run, what was written."""

    library: str | None
    setlists: list[SetlistPlanOut]
    works: list[WorkOut]
    matched: int
    uncertain: int
    missing: int
    fields: int = Field(description="Values that are written (or were, without `dry_run`)")
    pieces_changed: int = Field(description="Pieces that got values, 0 for a dry run")
    created_setlist_ids: list[uuid.UUID] = Field(description="Draft setlists, empty for a dry run")


@router.post("/read")
def read_file(
    request: Request, ctx: ApiWriteAccess, file: Annotated[UploadFile, File()]
) -> SourceRead:
    """Reads a forScore backup (``.4sb``) or setlist (``.4ss``) into JSON for the comparison.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param file: The file; PDFs of an export are dropped, nothing is stored.
    :return: The content with a suggested library and setlists.
    :raises HTTPException: 400 for files that are no forScore file or too large, 429 when the
        user used up the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    limit = request.app.state.settings.max_upload_mb * 1024 * 1024
    try:
        source = read_source(file.filename or "", read_upload(request, file), limit)
    except (ImportFileError, SyncFileError) as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    selection = default_selection(source, ctx.group.name)
    return SourceRead(
        source=ForscoreSource.model_validate(source.to_json()),
        libraries=[LibraryOut(name=n, files=source.library_size(n)) for n in source.libraries],
        library=selection.library,
        setlists=list(selection.setlists),
    )


@router.post("")
def run_sync(
    request: Request, ctx: ApiWriteAccess, db: DbSession, body: SyncRequest
) -> SyncResultOut:
    """Compares a forScore source with the stock and, with ``dry_run=false``, writes it.

    Empty fields of matched pieces are filled, differing values only for fields in ``take``
    (or all with ``prefer_forscore``); the chosen setlists become draft setlists. Works without
    a score set are reported and left alone.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param db: Database session of the request.
    :param body: Source, selection, decisions.
    :return: The report.
    :raises HTTPException: 400 for a broken source, a library or setlist the file lacks or a
        score set of another group, 429 when the user used up the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    decisions = {
        key: Decision(
            chosen="score_set_id" in decision.model_fields_set,
            score_set_id=decision.score_set_id,
            take=frozenset(decision.take),
        )
        for key, decision in body.decisions.items()
    }
    try:
        source = Source.from_json(body.source.model_dump())
        selection = check_selection(source, Selection(body.library, tuple(body.setlists)))
        report = analyze(db, ctx.group, source, selection, decisions, body.prefer_forscore)
    except SyncFileError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    pieces, created = 0, []
    if not body.dry_run:
        result = apply_sync(db, ctx.group, report)
        db.commit()
        pieces, created = result.pieces, [setlist.id for setlist in result.setlists]
    return result_out(report, pieces, created)


def result_out(report: Report, pieces: int, created: list[uuid.UUID]) -> SyncResultOut:
    """Turns a report into the answer of the API.

    :param report: Result of ``analyze``.
    :param pieces: Pieces that got values.
    :param created: Ids of the created setlists.
    :return: The answer.
    """
    return SyncResultOut(
        library=report.selection.library,
        setlists=[
            SetlistPlanOut(
                index=plan.index,
                name=plan.name,
                lines=[
                    PlanLineOut(
                        kind=line.kind.value,
                        text=line.text,
                        score_set_id=line.score_set_id,
                        work_key=line.work_key,
                    )
                    for line in plan.lines
                ],
            )
            for plan in report.setlists
        ],
        works=[
            WorkOut(
                key=work.key,
                title=work.title,
                composer=work.composer,
                parts=work.parts,
                files=work.files,
                status=work.status,
                sure=work.sure,
                score_set_id=work.score_set_id,
                candidates=[
                    CandidateOut(
                        score_set_id=c.score_set_id,
                        title=c.title,
                        composer=c.composer,
                        archive_number=c.archive_number,
                        similarity=c.similarity,
                    )
                    for c in work.candidates
                ],
                changes=[
                    ChangeOut(
                        field=c.field,
                        label=c.label,
                        tutti=c.current,
                        forscore=c.forscore,
                        action=c.action,
                    )
                    for c in work.changes
                ],
                same_as=work.same_as,
            )
            for work in report.works
        ],
        matched=report.count("matched"),
        uncertain=report.count("uncertain"),
        missing=report.count("missing"),
        fields=report.changed_fields,
        pieces_changed=pieces,
        created_setlist_ids=created,
    )
