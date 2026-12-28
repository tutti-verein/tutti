# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync below ``/api/v1/g/{slug}/sync``.

The app keeps score sets (with the checksums of their files) and setlists of a group offline and
asks only for what changed since its cursor. Rights are those of reading the module, as for the
lists it replaces. Files are fetched with the existing download route of the score sets.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.api.sync import DeletedOut, Since, SyncPageOut, cursor_expired
from tutti.change_sync import DEFAULT_LIMIT, MAX_LIMIT, CursorExpiredError
from tutti.db import DbSession
from tutti.links.service import links_for
from tutti.loans.service import open_loans_for
from tutti.models import Loan, ScoreFileRole, ScoreSet, Setlist, SetlistEntry
from tutti.modules.noten.api import (
    SCORE_SET_VERSION,
    ScoreSetSummary,
    SetlistDetail,
    setlist_detail,
    summary_of,
)
from tutti.modules.noten.catalog.saving import score_set_version
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.service import download_filename, is_own_file
from tutti.modules.noten.sync.events import SCORE_SET, SETLIST
from tutti.modules.noten.sync.service import changes_since, purge_deleted

router = APIRouter(prefix="/api/v1/g/{slug}", tags=["noten"])


class SyncFile(ResponseModel):
    """A PDF of a score set with what the app needs to store it by content."""

    id: uuid.UUID
    role: ScoreFileRole = Field(description="`score`, `part` or `other`")
    instrument_id: uuid.UUID | None
    tuning: str | None = Field(description="Tuning of the part, e.g. `B` (#282)")
    part: str | None = Field(description="Part designation, e.g. `2`, `Solo` or `1+2` (#282)")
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
    version: str = Field(description=SCORE_SET_VERSION)
    short_code: str | None = Field(
        description="Code of the short link in the QR code of a label, to open a scanned label "
        "offline; `null` as long as none exists. A score set that gets its code comes again"
    )


class ScoreSyncOut(SyncPageOut):
    """One page of changes since a cursor."""

    score_sets: list[SyncScoreSet]
    setlists: list[SetlistDetail]


def sync_score_set(
    score_set: ScoreSet, ctx: ApiGroupAccess, loan: Loan | None = None, code: str | None = None
) -> SyncScoreSet:
    """Describes a score set for the sync, with its files in score order.

    :param score_set: Score set with piece and files loaded.
    :param ctx: Group context, its membership says which parts are the member's own.
    :param loan: Open loan of the score set; a loan changes the change number, so it travels
        with the score set.
    :param code: Code of its short link, ``None`` while it has none.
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
    return SyncScoreSet(
        **summary_of(score_set, ctx, loan).model_dump(),
        files=files,
        version=score_set_version(score_set, ctx),
        short_code=code,
    )


@router.get("/sync")
def list_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Since = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> ScoreSyncOut:
    """Lists score sets and setlists changed or deleted since the cursor, oldest change first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (score sets, setlists and deletions together).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old or unknown,
        or when the own rights in the group or the own instruments changed since.
    """
    purge_deleted(db, ctx.group)
    db.commit()
    try:
        page = changes_since(
            db, ctx.group, ctx.permissions, ctx.membership.instruments, since, limit
        )
    except CursorExpiredError as error:
        raise cursor_expired() from error
    score_sets = {
        s.id: s
        for s in db.scalars(
            select(ScoreSet)
            .where(ScoreSet.id.in_(page.ids(SCORE_SET)))
            .options(
                selectinload(ScoreSet.piece),
                selectinload(ScoreSet.files),
                selectinload(ScoreSet.lineup),
            )
            # Read fresh even if the session knows the rows, the sync must not lag behind
            .execution_options(populate_existing=True)
        )
    }
    setlists = {
        s.id: s
        for s in db.scalars(
            select(Setlist)
            .where(Setlist.id.in_(page.ids(SETLIST)))
            .options(
                selectinload(Setlist.entries)
                .selectinload(SetlistEntry.score_set)
                .selectinload(ScoreSet.piece)
            )
            .execution_options(populate_existing=True)
        )
    }
    loans = open_loans_for(db, ctx.group.id, SCORE_SET_KIND, list(score_sets))
    # Only what exists: a sync that stored codes would number the score sets it lists again
    codes = links_for(db, ctx.group.id, SCORE_SET_KIND, list(score_sets), create=False)
    return ScoreSyncOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        # An object deleted between reading the page and loading it is skipped; its deletion
        # record reaches the app with the next call
        score_sets=[
            sync_score_set(score_sets[i], ctx, loans.get(i), codes.get(i))
            for i in page.ids(SCORE_SET)
            if i in score_sets
        ],
        setlists=[setlist_detail(setlists[i]) for i in page.ids(SETLIST) if i in setlists],
        deleted=[DeletedOut(kind=kind, id=object_id) for kind, object_id in page.deleted],
    )
