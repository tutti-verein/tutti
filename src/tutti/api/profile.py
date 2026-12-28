# SPDX-License-Identifier: AGPL-3.0-or-later
"""Personal settings of a member below ``/api/v1/g/{slug}/profile`` (#922).

The same settings the profile page of a group offers: the start group and the own instruments.
They belong to the user or to the own membership, never to another member, so the routes need
a membership and a token user has nothing to choose beyond that. The functions are those of
``tutti.preferences``, shared with the web pages.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti import preferences
from tutti.access import ApiMemberAccess
from tutti.api.answers import repeated_answer
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import Instrument, MemberInstrument, Membership
from tutti.parts import MAX_PART_LENGTH, MAX_TUNING_LENGTH
from tutti.preferences import UnknownInstrumentError

router = APIRouter(prefix="/api/v1/g/{slug}/profile", tags=["api"])


class StartGroupIn(RequestModel):
    """Choice of the start group."""

    start: bool = Field(
        description="`true` opens this group right after the login, `false` takes that back "
        "(only if this group is the start group)"
    )


class StartGroupOut(ResponseModel):
    """The start group after the change."""

    start: bool = Field(description="Whether this group is the start group now")


class OwnInstrumentIn(RequestModel):
    """An instrument the member plays."""

    instrument_id: uuid.UUID = Field(
        description="Id of an instrument, see `GET /profile/instruments/options`"
    )
    tuning: str | None = Field(
        None,
        max_length=MAX_TUNING_LENGTH,
        description='Tuning such as "B"; empty for every tuning. Ignored for the score',
    )
    part: str | None = Field(
        None,
        max_length=MAX_PART_LENGTH,
        description='Part such as "2" or "Solo"; empty for every part. Ignored for the score',
    )


class OwnInstrumentOut(ResponseModel):
    """An instrument entry of the own profile."""

    id: uuid.UUID
    instrument_id: uuid.UUID
    instrument_name: str
    tuning: str | None
    part: str | None

    @classmethod
    def of(cls, entry: MemberInstrument) -> "OwnInstrumentOut":
        """Builds the model from an entry.

        :param entry: Entry with its instrument loaded.
        :return: The model.
        """
        return cls(
            id=entry.id,
            instrument_id=entry.instrument_id,
            instrument_name=entry.instrument.name,
            tuning=entry.tuning,
            part=entry.part,
        )


class InstrumentOptionOut(ResponseModel):
    """An instrument a member can add to the own profile."""

    id: uuid.UUID
    name: str
    is_score: bool = Field(description="The score (Partitur) takes no tuning and no part")


@router.get("/instruments/options")
def list_instrument_options(context: ApiMemberAccess, db: DbSession) -> list[InstrumentOptionOut]:
    """Lists the instruments a member can choose from, in score order.

    The shared list itself (`GET …/instruments`) needs the right to write in the score archive;
    adding an own instrument does not, so the choice has its own list.

    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: All instruments of the shared list.
    """
    return [
        InstrumentOptionOut(id=i.id, name=i.name, is_score=i.is_score)
        for i in db.scalars(select(Instrument).order_by(Instrument.sort_order))
    ]


@router.put("/start-group")
def set_start_group(body: StartGroupIn, context: ApiMemberAccess, db: DbSession) -> StartGroupOut:
    """Makes this group the start group of the user, or takes that back (#255).

    :param body: The choice.
    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: Whether this group is the start group now.
    """
    is_start = preferences.set_start_group(context.user, context.group, body.start)
    db.commit()
    return StartGroupOut(start=is_start)


@router.get("/instruments")
def list_own_instruments(context: ApiMemberAccess, db: DbSession) -> list[OwnInstrumentOut]:
    """Lists the instruments the member plays in this group.

    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The entries in the order of the instruments.
    """
    membership = db.scalar(
        select(Membership)
        .where(Membership.id == context.membership.id)
        .options(selectinload(Membership.instruments).selectinload(MemberInstrument.instrument))
    )
    assert membership is not None
    entries = sorted(
        membership.instruments,
        key=lambda e: (e.instrument.sort_order, e.tuning or "", e.part or ""),
    )
    return [OwnInstrumentOut.of(entry) for entry in entries]


@router.post(
    "/instruments",
    status_code=status.HTTP_201_CREATED,
    responses=repeated_answer(OwnInstrumentOut, "The member has this entry already, it is kept"),
)
def add_own_instrument(
    body: OwnInstrumentIn, response: Response, context: ApiMemberAccess, db: DbSession
) -> OwnInstrumentOut:
    """Adds an instrument to the own profile in this group.

    An entry the member has already is kept and returned with `200` instead of `201`. Adding the
    instrument can finish the onboarding of the profile (#534).

    :param body: Instrument, tuning and part.
    :param response: To answer `200` for an existing entry.
    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The entry.
    :raises HTTPException: 404 when the instrument does not exist.
    """
    try:
        result = preferences.add_own_instrument(
            db, context.user, context.membership, body.instrument_id, body.tuning, body.part
        )
    except UnknownInstrumentError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return OwnInstrumentOut.of(result.entry)


def get_own_instrument(
    member_instrument_id: uuid.UUID, context: ApiMemberAccess, db: DbSession
) -> MemberInstrument:
    """Loads an instrument entry of the path, restricted to the own membership.

    :param member_instrument_id: Id from the path.
    :param context: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The entry.
    :raises HTTPException: 404 when it does not exist or belongs to another member.
    """
    entry = db.get(MemberInstrument, member_instrument_id)
    if entry is None or entry.membership_id != context.membership.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return entry


@router.delete("/instruments/{member_instrument_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_own_instrument(
    entry: Annotated[MemberInstrument, Depends(get_own_instrument)], db: DbSession
) -> Response:
    """Removes an instrument from the own profile.

    :param entry: The entry from the path, checked to be the member's own.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 when the entry does not exist or is not the member's own.
    """
    preferences.remove_own_instrument(db, entry)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
