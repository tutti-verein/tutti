# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for the lineup of the card index below ``/api/v1/g/{slug}/register/lineup`` (#928).

Gives what the page "Besetzung" shows: how many people play each instrument on a day. Needs the
read permission of the module, like the page.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.clock import today
from tutti.db import DbSession
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.lineup import lineup

router = APIRouter(prefix="/api/v1/g/{slug}/register/lineup", tags=["register"])


class LineupRowOut(ResponseModel):
    """The people playing one instrument on the day."""

    instrument_id: uuid.UUID
    instrument_name: str
    total: int = Field(description="People with a running entry for the instrument")
    main: int = Field(description="Of those, people for whom it has the lowest rank")
    without_login: int = Field(description="Of those, people without a linked login")


class LineupOut(ResponseModel):
    """The lineup of the club on a day."""

    on: date = Field(description="The day the numbers are for")
    total: int = Field(description="Sum of `total` over all instruments")
    rows: list[LineupRowOut]


@router.get("", response_model=LineupOut)
def get_lineup(
    ctx: ApiGroupAccess,
    db: DbSession,
    on: Annotated[
        date | None, Query(description="Reference day (ISO), today when left out")
    ] = None,
) -> LineupOut:
    """Counts the people playing each instrument on a day.

    :param ctx: Group context with the read permission of the module.
    :param db: Database session.
    :param on: Reference day, today when left out.
    :return: One row per instrument with a running entry.
    """
    day = on or today()
    rows = lineup(db, account_scope(ctx), day)
    return LineupOut(
        on=day,
        total=sum(row.total for row in rows),
        rows=[
            LineupRowOut(
                instrument_id=row.instrument.id,
                instrument_name=row.instrument.name,
                total=row.total,
                main=row.main,
                without_login=row.without_login,
            )
            for row in rows
        ],
    )
