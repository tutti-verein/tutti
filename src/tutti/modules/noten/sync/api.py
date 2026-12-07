# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync below ``/api/v1/g/{slug}/changes``.

The app keeps score sets (with the checksums of their files) and setlists of a group offline and
asks only for what changed since its cursor. Rights are those of reading the module, as for the
lists it replaces. Files are fetched with the existing download route of the score sets.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.loans.service import open_loans_for
from tutti.models import Loan, ScoreSet, Setlist, SetlistEntry
from tutti.modules.noten.api import (
    ScoreSetSummary,
    SetlistDetail,
    setlist_detail,
    summary_of,
)
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.service import download_filename, is_own_file
from tutti.modules.noten.sync.service import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CursorExpiredError,
    changes_since,
    purge_deletions,
)
from tutti.parts import part_as_number

router = APIRouter(prefix="/api/v1/g/{slug}", tags=["noten"])

# Code in the error body that tells the app to start a full sync
CURSOR_EXPIRED = "cursor_expired"


class SyncFile(BaseModel):
    """A PDF of a score set with what the app needs to store it by content."""

    id: uuid.UUID
    role: str = Field(description="`score`, `part` or `other`")
    instrument_id: uuid.UUID | None
    tuning: str | None = Field(description="Tuning of the part, e.g. `B` (#282)")
    part: str | None = Field(description="Part designation, e.g. `2`, `Solo` or `1+2` (#282)")
    part_number: int | None = Field(
        description="`part` as a number, empty for words and combinations (kept for older apps)"
    )
    label: str = Field(description="Instrument with tuning and part, e.g. `Klarinette in B 2`")
    filename: str = Field(description="Name the download gets")
    page_count: int
    size_bytes: int
    sha256: str = Field(description="SHA-256 of the content, hex; equal checksum, equal file")
    own: bool = Field(description="Whether it is a part of an instrument the member plays")
    download_path: str = Field(description="Path of the PDF, called with the same token")


class SyncScoreSet(ScoreSetSummary):
    """A new or changed score set with all its current files; a file missing here is gone."""

    files: list[SyncFile]


class DeletedOut(BaseModel):
    """A score set or setlist that no longer exists."""

    kind: Literal["score_set", "setlist"]
    id: uuid.UUID


class ChangesOut(BaseModel):
    """One page of changes since a cursor."""

    cursor: str = Field(description="Opaque cursor for the next call, store it after applying")
    has_more: bool = Field(description="Another page follows, call again with `cursor` at once")
    full: bool = Field(description="This answer belongs to a full sync (no `since` given)")
    score_sets: list[SyncScoreSet]
    setlists: list[SetlistDetail]
    deleted: list[DeletedOut]


def sync_score_set(
    score_set: ScoreSet, ctx: ApiGroupAccess, loan: Loan | None = None
) -> SyncScoreSet:
    """Describes a score set for the sync, with its files in score order.

    :param score_set: Score set with piece and files loaded.
    :param ctx: Group context, its membership says which parts are the member's own.
    :param loan: Open loan of the score set; a loan changes the change number, so it travels
        with the score set.
    :return: The model.
    """
    base = f"/api/v1/g/{ctx.group.slug}/scores/{score_set.id}/files"
    files = [
        SyncFile(
            id=f.id,
            role=f.role.value,
            instrument_id=f.instrument_id,
            tuning=f.tuning,
            part=f.part,
            part_number=part_as_number(f.part),
            label=f.label,
            filename=download_filename(score_set, f),
            page_count=f.page_count,
            size_bytes=f.size_bytes,
            sha256=f.sha256,
            own=is_own_file(f, ctx.membership.instruments),
            download_path=f"{base}/{f.id}",
        )
        for f in sorted(score_set.files, key=lambda f: f.sort_key)
    ]
    return SyncScoreSet(**summary_of(score_set, ctx, loan).model_dump(), files=files)


@router.get("/changes")
def list_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Annotated[str | None, Query(description="Cursor of the previous answer")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> ChangesOut:
    """Lists score sets and setlists changed or deleted since the cursor, oldest change first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (score sets, setlists and deletions together).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old or unknown.
    """
    purge_deletions(db, ctx.group)
    db.commit()
    try:
        page = changes_since(db, ctx.group, since, limit)
    except CursorExpiredError as error:
        raise HTTPException(
            status.HTTP_410_GONE,
            {
                "code": CURSOR_EXPIRED,
                "message": _("Der Stand ist zu alt. Bitte alles neu abgleichen."),
            },
        ) from error
    score_sets = {
        s.id: s
        for s in db.scalars(
            select(ScoreSet)
            .where(ScoreSet.id.in_(page.score_set_ids))
            .options(selectinload(ScoreSet.piece), selectinload(ScoreSet.files))
            # Read fresh even if the session knows the rows, the sync must not lag behind
            .execution_options(populate_existing=True)
        )
    }
    setlists = {
        s.id: s
        for s in db.scalars(
            select(Setlist)
            .where(Setlist.id.in_(page.setlist_ids))
            .options(
                selectinload(Setlist.entries)
                .selectinload(SetlistEntry.score_set)
                .selectinload(ScoreSet.piece)
            )
            .execution_options(populate_existing=True)
        )
    }
    loans = open_loans_for(db, ctx.group.id, SCORE_SET_KIND, list(score_sets))
    return ChangesOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        # An object deleted between reading the page and loading it is skipped; its deletion
        # record reaches the app with the next call
        score_sets=[
            sync_score_set(score_sets[i], ctx, loans.get(i))
            for i in page.score_set_ids
            if i in score_sets
        ],
        setlists=[setlist_detail(setlists[i]) for i in page.setlist_ids if i in setlists],
        deleted=[DeletedOut(kind=kind, id=object_id) for kind, object_id in page.deleted],
    )
