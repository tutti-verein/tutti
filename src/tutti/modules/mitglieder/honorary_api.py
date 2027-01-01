# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for entering the honorary membership (#1441), below ``/api/v1/g/{slug}/register``.

``GET /honours/honorary`` lists who has the honour of the honorary membership and not the status
yet, for everybody with the read right. ``POST /people/{id}/honours/{entry}/honorary-status`` starts
the status and ends the ones that go with it (``mitglieder.bearbeiten``), with ``dry_run`` to look
at the outcome first. The rules live in ``honorary.py``. A person or an honour of another club
answers 404.
"""

import uuid
from datetime import date

from fastapi import APIRouter, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import RequestModel, ResponseModel
from tutti.clock import today
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.models import HonourState
from tutti.modules.mitglieder import honorary as service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.honours import RegisterHonourError, display_name, find_entry
from tutti.modules.mitglieder.honours_api import get_person, refuse
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.periods_api import DryRun, PeriodItemOut, item_out

# More statuses than anybody holds on one day
MAX_ENDING = 50

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])


class HonoraryValueOut(ResponseModel):
    """A status that stands for the honorary membership."""

    id: uuid.UUID
    name: str


class HonoraryRunningOut(ResponseModel):
    """A status of somebody who is to become an honorary member."""

    period: PeriodItemOut
    ends: bool = Field(
        description="Ends by default when the honorary membership begins: a supporting status "
        "does, an active one runs on"
    )


class HonoraryPersonOut(ResponseModel):
    """Somebody who has the honour of the honorary membership and not the status."""

    person_id: uuid.UUID
    person_name: str
    member_number: str
    honour_entry_id: uuid.UUID = Field(description="Id of the honour of the person")
    honour_name: str
    state: HonourState = Field(description="`planned` or `awarded`")
    year: int | None = Field(description="Year of the ceremony of a planned honour")
    awarded_on: date | None = Field(description="Day of the award, only when awarded")
    statuses: list[HonoraryRunningOut] = Field(description="The memberships that run today")


class HonoraryListOut(ResponseModel):
    """Who still lacks the honorary status, and which statuses there are for it."""

    values: list[HonoraryValueOut] = Field(
        description="The statuses with the meaning `honorary`, the first one is the default; empty "
        "when the club has none, then nobody can be entered"
    )
    people: list[HonoraryPersonOut]


class HonoraryStatusIn(RequestModel):
    """The first day of the honorary membership and what ends with it."""

    on: HistoricDay | None = Field(
        None, description="First day of the status, may lie ahead; today when left out"
    )
    value_id: uuid.UUID | None = Field(
        None, description="The status, one of `values`; the first one when left out"
    )
    end_period_ids: list[uuid.UUID] | None = Field(
        None,
        max_length=MAX_ENDING,
        description="Status periods that end the day before. Left out the supporting ones end and "
        "an active one runs on; an empty list ends none",
    )


class HonoraryStatusOut(ResponseModel):
    """The outcome of entering the honorary membership."""

    period: PeriodItemOut = Field(description="The new status")
    ended: list[PeriodItemOut] = Field(description="The statuses that end the day before")
    warnings: list[str] = Field(
        description="Overlaps with a period of the same status; the change is saved anyway"
    )


@router.get("/honours/honorary", response_model=HonoraryListOut)
def get_honorary_list(ctx: ApiGroupAccess, db: DbSession) -> HonoraryListOut:
    """Lists the members with the honour of the honorary membership who lack the status.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :return: The people by name with the statuses that run today.
    """
    account_id = account_scope(ctx)
    return HonoraryListOut(
        values=[
            HonoraryValueOut(id=value.id, name=value.name)
            for value in service.honorary_values(db, account_id)
        ],
        people=[
            HonoraryPersonOut(
                person_id=each.person.id,
                person_name=display_name(each.person),
                member_number=each.person.member_number,
                honour_entry_id=each.entry.entry.id,
                honour_name=each.entry.honour.name,
                state=each.entry.entry.state,
                year=each.entry.entry.year,
                awarded_on=each.entry.entry.awarded_on,
                statuses=[
                    HonoraryRunningOut(period=item_out(running.period), ends=running.ends)
                    for running in each.statuses
                ],
            )
            for each in service.open_memberships(db, account_id, today())
        ],
    )


@router.post(
    "/people/{person_id}/honours/{honour_entry_id}/honorary-status",
    response_model=HonoraryStatusOut,
    status_code=status.HTTP_201_CREATED,
)
def post_honorary_status(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
    body: HonoraryStatusIn,
    dry_run: DryRun = False,
) -> HonoraryStatusOut:
    """Starts the honorary membership of a person and ends the statuses that go with it.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the honour of the person.
    :param body: The first day, the status and what ends.
    :param dry_run: Answer what would happen and change nothing.
    :return: The new status and the ones that end.
    :raises HTTPException: 404 for an unknown person or honour, 409 for an honour that is no
        honorary membership, an honorary member or a club without such a status, 422 for a day on
        which the person is no member, a wrong status or a period that does not run on the day.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = find_entry(db, person, honour_entry_id)
        result = service.enter_honorary(
            db,
            ctx,
            person,
            found,
            body.on or today(),
            value_id=body.value_id,
            end_period_ids=body.end_period_ids,
        )
    except (RegisterHonourError, RegisterPersonError) as error:
        db.rollback()
        raise refuse(error) from error
    out = HonoraryStatusOut(
        period=item_out(result.added.period),
        ended=[item_out(item) for item in result.ended],
        warnings=result.added.warnings,
    )
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return out
