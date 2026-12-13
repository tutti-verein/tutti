# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route ``GET /api/v1/g/{slug}/committee/search`` of the committee (#600).

Searches the minutes (title, preparation and result of agenda items), decisions, tasks and topics
of the group and the text of its regulations in force (kind ``bylaw``), see ``search.py``.
Reading needs the read permission of the module (checked by the registry). Without
``ausschuss.vertraulich`` confidential items, their decisions and tasks and confidential topics are
neither found nor counted: ``total`` and the pages are the same as if they did not exist. An
excerpt is a list of parts, never HTML: the client marks the parts with ``marked``. Rubric of
another group: nothing found.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, BeforeValidator, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.modules.ausschuss.access import CONFIDENTIAL, can_read_bylaws
from tutti.modules.ausschuss.search import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    MAX_QUERY,
    SearchHit,
    search,
)

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


class CommitteeExcerptPartOut(BaseModel):
    """A piece of the excerpt of a hit."""

    text: str = Field(description="Plain text, no HTML and no Markdown signs")
    marked: bool = Field(description="Whether it is a word the search found")


class CommitteeSearchHitOut(BaseModel):
    """A hit of the search."""

    kind: str = Field(description="`item`, `decision`, `task`, `topic` or `bylaw`")
    id: uuid.UUID = Field(description="Id of the item, decision, task, topic or paragraph")
    title: str = Field(description="Title; the beginning of the text for a decision")
    title_parts: list[CommitteeExcerptPartOut] = Field(
        description="The title in parts, the found words marked; one part if none was found"
    )
    excerpt: list[CommitteeExcerptPartOut] = Field(
        description="Where the words were found; empty without a text"
    )
    year: int = Field(description="Year of the meeting, of the submission for a topic")
    meeting_id: uuid.UUID | None = Field(description="`null` for a topic")
    meeting_title: str | None
    meeting_day: date | None
    meeting_status: str | None = Field(
        description="`planned`, `running`, `review`, `signing` or `final`; `null` for a topic"
    )
    item_id: uuid.UUID | None = Field(description="The agenda item it is or hangs at")
    bylaw_id: uuid.UUID | None = Field(
        description="The regulation of a hit in the text of a regulation in force (`bylaw`); "
        "`null` for the other kinds"
    )
    bylaw_title: str | None = Field(description="Title of that regulation, e.g. `Satzung`")
    rubric_name: str | None = Field(description="Rubric of the section or of the topic")
    path: str = Field(
        description="Page of the hit below `/g/{slug}` of the web app, with the anchor of the item"
    )


class CommitteeSearchOut(BaseModel):
    """One page of hits."""

    query: str = Field(description="The text searched, blanks collapsed")
    total: int = Field(description="Number of hits the caller may see, over all pages")
    limit: int
    offset: int
    hits: list[CommitteeSearchHitOut] = Field(description="The best hits first")


def hit_out(hit: SearchHit) -> CommitteeSearchHitOut:
    """Converts a hit.

    :param hit: The hit.
    :return: The answer.
    """
    return CommitteeSearchHitOut(
        kind=hit.kind,
        id=hit.id,
        title=hit.title,
        title_parts=[
            CommitteeExcerptPartOut(text=part.text, marked=part.marked) for part in hit.title_parts
        ],
        excerpt=[
            CommitteeExcerptPartOut(text=part.text, marked=part.marked) for part in hit.excerpt
        ],
        year=hit.year,
        meeting_id=hit.meeting_id,
        meeting_title=hit.meeting_title,
        meeting_day=hit.meeting_day,
        meeting_status=hit.meeting_status,
        item_id=hit.item_id,
        bylaw_id=hit.bylaw_id,
        bylaw_title=hit.bylaw_title,
        rubric_name=hit.rubric_name,
        path=hit.path,
    )


def _stripped(value: object) -> object:
    """Strips blanks around the text before it is checked, so a text of blanks is empty (422).

    :param value: The raw query parameter.
    :return: The stripped text; anything else unchanged for the validation to refuse.
    """
    return value.strip() if isinstance(value, str) else value


@router.get("/search", response_model=CommitteeSearchOut)
def committee_search(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[
        str,
        BeforeValidator(_stripped),
        Query(
            min_length=1,
            max_length=MAX_QUERY,
            description="Text to find; several words must all occur, `or`, `-wort` and "
            '`"genaue Phrase"` work; a typo still finds the word',
        ),
    ],
    year: Annotated[
        int | None, Query(ge=1900, le=2200, description="Only meetings of this year")
    ] = None,
    rubric_id: Annotated[
        uuid.UUID | None, Query(description="Only this rubric (items, decisions, tasks, topics)")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Hits per page")] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, description="Hits to skip")] = 0,
) -> CommitteeSearchOut:
    """Searches everything the committee discussed.

    :param ctx: Group context of the request; the registry has checked module and permission.
    :param db: Database session of the request.
    :param q: The text to find.
    :param year: Only meetings of this year.
    :param rubric_id: Only this rubric.
    :param limit: Hits per page.
    :param offset: Hits to skip.
    :return: The page. Confidential objects are neither found nor counted without
        ``ausschuss.vertraulich``.
    """
    page = search(
        db,
        ctx.group,
        ctx.can(CONFIDENTIAL),
        q,
        year=year,
        rubric_id=rubric_id,
        limit=limit,
        offset=offset,
        can_read_bylaws=can_read_bylaws(ctx),
    )
    return CommitteeSearchOut(
        query=page.query,
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        hits=[hit_out(hit) for hit in page.hits],
    )
