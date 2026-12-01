# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route of the stock per part and size below ``/api/v1/g/{slug}/inventory`` (#211).

The same service as the page "Größen" (``sizes.size_overview``): items in use the group sees,
own and shared, per category, part and size. Every reader sees the stock; how many pieces are
free and issued only those who may issue, how many are in repair those who may issue or write.
Free pieces leave out those in repair anyway, and the list of the area shows repairs to every
reader.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.sizes import has_sizes, size_overview

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class SizeRowOut(BaseModel):
    """Stock of one part (items with the same name) in one size."""

    name: str = Field(description="Name of the items, e.g. `Uniformjacke`")
    size: str | None = Field(description="The size, empty for items without one")
    total: int = Field(description="Pieces in use; a stock counts with its quantity")
    free: int | None = Field(
        description="Pieces the group could issue: neither issued nor in repair, not shared "
        "with it only for reading; only with `inventar.ausgeben`"
    )
    issued: int | None = Field(
        description="Pieces with an open loan, whichever group issued them; only with "
        "`inventar.ausgeben`"
    )
    in_repair: int | None = Field(
        description="Pieces with an open repair; only with `inventar.ausgeben` or "
        "`inventar.schreiben`"
    )


class SizeGroupOut(BaseModel):
    """Stock of one category, per part and size."""

    category_id: uuid.UUID | None = Field(description="Empty for items without category")
    category_name: str | None
    size_label: str | None = Field(description="What the sizes of the category measure")
    shared: bool = Field(description="The category belongs to a group that shares its items")
    rows: list[SizeRowOut] = Field(
        description="By name, then sizes in the order of the category, others after them"
    )


class SizesOut(BaseModel):
    """Stock per category, part and size of one area."""

    area: str = Field(description="Key of the area, see `AreaOut.key`")
    groups: list[SizeGroupOut] = Field(description="By category name, without category last")


@router.get("/sizes")
def get_sizes(
    ctx: ApiGroupAccess,
    db: DbSession,
    area: Annotated[str, Query(max_length=32)] = "uniform",
) -> SizesOut:
    """Counts the items in use the group sees per category, part and size.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: An area whose items carry a size, ``uniform`` by default.
    :return: The stock; free and issued pieces only with ``inventar.ausgeben``, pieces in
        repair with that or ``inventar.schreiben``.
    :raises HTTPException: 422 for an area without sizes.
    """
    if not has_sizes(area):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "In diesem Bereich gibt es keine Größen."
        )
    may_issue = ctx.can(ISSUE)
    may_write = ctx.can(WRITE)
    return SizesOut(
        area=area,
        groups=[
            SizeGroupOut(
                category_id=group.category_id,
                category_name=group.name,
                size_label=group.size_label,
                shared=group.shared,
                rows=[
                    SizeRowOut(
                        name=row.name,
                        size=row.size,
                        total=row.total,
                        free=row.free if may_issue else None,
                        issued=row.issued if may_issue else None,
                        in_repair=row.in_repair if may_issue or may_write else None,
                    )
                    for row in group.rows
                ],
            )
            for group in size_overview(db, ctx.group, area)
        ],
    )
