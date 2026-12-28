# SPDX-License-Identifier: AGPL-3.0-or-later
"""The API of the start page "Für mich" (#1365): its blocks and the member's layout of them.

``GET /api/v1/g/{slug}/mine/blocks`` lists what the web shows on the start page of the group, with
``include_hidden=true`` also what the member hid (for the edit mode of an app). Blocks without an
entry are part of the answer, so an app knows which blocks there are; the web leaves them out. The
layout is set as a whole and belongs to the membership, so it is separate for every group. A caller
without membership (app admin, service user) has no own things and gets 404.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiMemberAccess, GroupContext
from tutti.api.answers import UNCHANGED
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.api.schemas import TileKey
from tutti.db import DbSession
from tutti.home_blocks.layout import MAX_BLOCKS
from tutti.home_blocks.service import home_blocks, reset_home_layout, save_home_layout
from tutti.overview_prefs import InvalidOverviewPrefs
from tutti.responses import json_with_etag

router = APIRouter(prefix="/api/v1/g/{slug}/mine/blocks", tags=["mine"])


class HomeEntryOut(ResponseModel):
    """One line of a block of the start page."""

    module: str = Field(
        description="Key of the module it belongs to, e.g. `organisation`; in the block `tasks` "
        "the entries come from several modules"
    )
    id: uuid.UUID = Field(
        description="Id of the object: the task, the shift assignment or duty, the line to sign "
        "(like in `/mine/tasks`), the claim or draft, the item, the setlist"
    )
    label: str = Field(description="Name of the thing, e.g. the title of the task")
    detail: str = Field(
        description="Short text below the name in the language of the request, may be empty"
    )
    on: date | None = Field(
        description="A day that belongs to it: due day, day of the shift or event, day of issue"
    )
    on_label: str = Field(
        description="Word before the day in the language of the request (`fällig`), may be empty"
    )
    overdue: bool = Field(description="The due day lies before today")
    path: str = Field(description="Page of the web app below `/g/{slug}` where it is dealt with")


class HomeBlockOut(ResponseModel):
    """A block of the start page "Für mich" with the member's own things."""

    key: str = Field(
        description="Stable identifier: `tasks`, `shifts`, `signatures`, `expenses`, `receipts` or "
        "`folder`; new blocks may follow, a client shows an unknown one like the others"
    )
    title: str = Field(description="Heading in the language of the request")
    icon: str = Field(description="Name of a Bootstrap Icons icon without prefix")
    position: int = Field(description="Place in the member's order, starting at 0")
    hidden: bool = Field(
        description="The member hid the block; only `true` with `include_hidden=true`"
    )
    counted: bool = Field(
        description="Whether the heading shows `total`: `false` for a block that only offers "
        "things and asks for nothing (`folder`)"
    )
    total: int = Field(description="Number of all entries, also those not listed; 0 when empty")
    more_path: str = Field(description="Page of the web app below `/g/{slug}` with the whole list")
    entries: list[HomeEntryOut] = Field(description="The first entries, at most 5")


class HomeBlocksOut(ResponseModel):
    """The blocks of the start page of a group for the member asking."""

    blocks: list[HomeBlockOut] = Field(
        description="In the member's order; also blocks without an entry"
    )


class HomePreferencesIn(RequestModel):
    """The member's own layout of the start page of one group, set as a whole."""

    blocks: list[TileKey] = Field(
        default_factory=list,
        max_length=MAX_BLOCKS,
        description="Keys of the blocks in the wanted order; blocks not named follow behind their "
        "default predecessor",
    )
    hidden: list[TileKey] = Field(
        default_factory=list,
        max_length=MAX_BLOCKS,
        description="Keys of the blocks to hide; an empty list shows everything",
    )


def blocks_out(db: DbSession, ctx: GroupContext, *, include_hidden: bool) -> HomeBlocksOut:
    """Builds the answer of all three routes.

    :param db: Database session of the request.
    :param ctx: Group context of a member.
    :param include_hidden: Also list the hidden blocks, marked ``hidden``.
    :return: The blocks in the member's order.
    """
    return HomeBlocksOut(
        blocks=[
            HomeBlockOut(
                key=filled.place.key,
                title=filled.place.title,
                icon=filled.place.block.icon,
                position=position,
                hidden=filled.place.hidden,
                counted=filled.place.block.counted,
                total=filled.total,
                more_path=filled.place.block.more_path,
                entries=[
                    HomeEntryOut(
                        module=entry.module,
                        id=entry.id,
                        label=entry.label,
                        detail=entry.detail,
                        on=entry.on,
                        on_label=entry.on_label if entry.on else "",
                        overdue=entry.overdue,
                        path=entry.path,
                    )
                    for entry in filled.entries
                ],
            )
            for position, filled in enumerate(home_blocks(db, ctx, include_hidden=include_hidden))
        ]
    )


@router.get("", response_model=HomeBlocksOut, responses=UNCHANGED)
def list_home_blocks(
    request: Request,
    ctx: ApiMemberAccess,
    db: DbSession,
    include_hidden: Annotated[
        bool, Query(description="Include the blocks the member hid, marked `hidden: true`")
    ] = False,
) -> Response:
    """Lists the blocks of the start page "Für mich" with the member's own open things.

    Preliminary (#1370): may still change within v1.

    :param request: Current request, with ``If-None-Match`` when the app has an answer.
    :param ctx: Group context of the Bearer token's user, who must be a member.
    :param db: Database session of the request.
    :param include_hidden: Also list the hidden blocks.
    :return: The blocks in the member's order.
    """
    return json_with_etag(request, blocks_out(db, ctx, include_hidden=include_hidden))


@router.put("/preferences")
def set_home_preferences(
    body: HomePreferencesIn, ctx: ApiMemberAccess, db: DbSession
) -> HomeBlocksOut:
    """Sets the member's own layout of the start page of this group as a whole.

    Preliminary (#1370): may still change within v1.

    Keys of blocks the member does not have right now (module off, no right) are kept and work
    again when they come back; rights are never touched.

    :param body: Order and hidden blocks, by key.
    :param ctx: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The blocks after the change, the hidden ones included.
    :raises HTTPException: 422 for malformed keys or lists that are too long.
    """
    try:
        save_home_layout(db, ctx, body.blocks, body.hidden)
    except InvalidOverviewPrefs as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return blocks_out(db, ctx, include_hidden=True)


@router.delete("/preferences")
def reset_home_preferences(ctx: ApiMemberAccess, db: DbSession) -> HomeBlocksOut:
    """Resets the member's layout of the start page of this group to the default.

    Preliminary (#1370): may still change within v1.

    :param ctx: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The blocks in the default order, nothing hidden.
    """
    reset_home_layout(db, ctx)
    db.commit()
    return blocks_out(db, ctx, include_hidden=True)
