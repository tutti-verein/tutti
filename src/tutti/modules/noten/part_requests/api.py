# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the printed parts musicians still need (#1467).

``/api/v1/g/{slug}/part-requests`` is the work list of the Notenwart (``noten.schreiben``), below
``/mine`` a member asks for a part themselves and reads how far it is. Rights and rules are those
of the pages (``routes.py``): a request of another group or, below ``/mine``, of somebody else
answers 404.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiMemberAccess, GroupContext
from tutti.api.answers import PDF, file_answer
from tutti.api.errors import refusal, refused_field
from tutti.api.models import OptionalText, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.i18n import _
from tutti.input_limits import MAX_IDS, MAX_QUERY_LENGTH
from tutti.models import Membership, PartRequest, PartRequestReason, PartRequestStatus
from tutti.modules.noten.access import ApiWriteAccess
from tutti.modules.noten.part_requests import service
from tutti.modules.noten.part_requests.download import print_response
from tutti.modules.noten.part_requests.service import (
    PartRequestError,
    PartRequestFilter,
    PartRequestSort,
    Person,
    Wanted,
)
from tutti.parts import MAX_PART_LENGTH, MAX_TUNING_LENGTH
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download

router = APIRouter(prefix="/api/v1/g/{slug}/part-requests", tags=["noten"])


class PartRequestFileOut(ResponseModel):
    """A PDF of the part in the archive."""

    id: uuid.UUID
    label: str = Field(description="Instrument with tuning and part")
    page_count: int
    download_path: str = Field(description="Path of the PDF, called with the same token")


class PartRequestOut(ResponseModel):
    """A printed part somebody needs."""

    id: uuid.UUID
    membership_id: uuid.UUID | None = Field(description="`null` for somebody without an account")
    person_name: str = Field(description="Who needs it")
    score_set_id: uuid.UUID | None = Field(
        description="`null` for a piece the archive does not know"
    )
    title: str
    instrument_id: uuid.UUID | None
    tuning: str | None
    part: str | None
    part_label: OptionalText = Field(description="Instrument with tuning and part")
    reason: PartRequestReason
    note: str | None
    status: PartRequestStatus
    answer: str | None = Field(description="What the Notenwart says to the status")
    created_by_name: str | None = Field(description="Who entered it")
    created_at: datetime
    status_at: datetime = Field(description="When the status changed last")
    files: list[PartRequestFileOut] = Field(description="The PDFs of the part, empty without any")


class PartRequestPage(PageOut[PartRequestOut]):
    """One page of the requests."""


class PartRequestItemIn(RequestModel):
    """One part of one piece."""

    score_set_id: uuid.UUID | None = Field(None, description="The score set of the archive")
    title: Annotated[str, Shown(max_length=service.MAX_TITLE)] | None = Field(
        None, description="The piece, needed without `score_set_id`"
    )
    instrument_id: uuid.UUID | None = Field(
        None,
        description="Without it a member gets the one of the profile, with its `tuning` and `part` "
        "where these are missing too",
    )
    tuning: Annotated[str, Shown(max_length=MAX_TUNING_LENGTH)] | None = None
    part: Annotated[str, Shown(max_length=MAX_PART_LENGTH)] | None = None


class MyPartRequestsIn(RequestModel):
    """The parts a member asks for."""

    items: Annotated[list[PartRequestItemIn], Shown(max_items=service.MAX_WANTED)]
    reason: PartRequestReason
    note: Annotated[str, Shown(max_length=service.MAX_NOTE)] | None = None


class PartRequestsIn(MyPartRequestsIn):
    """The parts the Notenwart notes for somebody."""

    membership_id: uuid.UUID | None = Field(None, description="The member who needs them")
    person_name: Annotated[str, Shown(max_length=service.MAX_PERSON)] | None = Field(
        None,
        description="Instead of `membership_id`; the name of exactly one member means the member",
    )


class PartRequestStatusIn(RequestModel):
    """A new state for one or several requests."""

    ids: Annotated[list[uuid.UUID], Shown(max_items=MAX_IDS)]
    status: PartRequestStatus
    answer: Annotated[str, Shown(max_length=service.MAX_NOTE)] | None = Field(
        None, description="What the member reads next to it; needed for `declined`"
    )


def request_out(ctx: GroupContext, each: PartRequest) -> PartRequestOut:
    """Describes a request for the API.

    :param ctx: Group context of the request.
    :param each: The request.
    :return: The model.
    """
    return PartRequestOut(
        id=each.id,
        membership_id=each.membership_id,
        person_name=each.name,
        score_set_id=each.score_set_id,
        title=each.piece_title,
        instrument_id=each.instrument_id,
        tuning=each.tuning,
        part=each.part,
        part_label=each.part_label,
        reason=each.reason,
        note=each.note,
        status=each.status,
        answer=each.answer,
        created_by_name=each.created_by.display_name if each.created_by else None,
        created_at=each.created_at,
        status_at=each.status_at,
        files=[
            PartRequestFileOut(
                id=file.id,
                label=file.label,
                page_count=file.page_count,
                download_path=f"/api/v1/g/{ctx.group.slug}/scores/{each.score_set_id}/files/{file.id}",
            )
            for file in service.matching_files(each)
        ],
    )


def _wanted(db: Session, ctx: GroupContext, items: Sequence[PartRequestItemIn]) -> list[Wanted]:
    """Reads the parts of a body.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param items: The items.
    :return: The parts for the service.
    :raises HTTPException: 422 for a score set the group does not have.
    """
    wanted = []
    for place, item in enumerate(items):
        score_set = None
        if item.score_set_id is not None:
            score_set = service.score_set_of(db, ctx.group, item.score_set_id)
            if score_set is None:
                raise refused_field(
                    f"items.{place}.score_set_id", _("Den Notensatz gibt es nicht.")
                )
        wanted.append(
            Wanted(score_set, item.title or "", item.instrument_id, item.tuning, item.part)
        )
    return wanted


def _create(
    db: Session, ctx: GroupContext, person: Person, body: MyPartRequestsIn
) -> list[PartRequestOut]:
    """Stores the parts of a body.

    :param db: Database session, committed here.
    :param ctx: Group context of the request.
    :param person: Who needs them.
    :param body: The body.
    :return: The new requests.
    :raises HTTPException: 409 for a part the member waits for already or too many, 422 for bad
        input.
    """
    try:
        stored = service.create(
            db, ctx.group, ctx.user, person, _wanted(db, ctx, body.items), body.reason, body.note
        )
    except PartRequestError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return [request_out(ctx, each) for each in stored]


@router.get("", response_model=PartRequestPage)
def list_part_requests(
    ctx: ApiWriteAccess,
    db: DbSession,
    paging: Paging,
    which: Annotated[
        PartRequestFilter, Query(description="`pending` is `open` and `ready` together")
    ] = PartRequestFilter.PENDING,
    q: Annotated[
        str, Query(max_length=MAX_QUERY_LENGTH, description="Text in the name or the title")
    ] = "",
    membership_id: uuid.UUID | None = None,
    score_set_id: uuid.UUID | None = None,
    sort: Annotated[
        PartRequestSort, Query(description="By person and then piece, or the other way round")
    ] = PartRequestSort.PERSON,
) -> PartRequestPage:
    """Lists the printed parts musicians still need.

    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session.
    :param paging: The page.
    :param which: Filter by status.
    :param q: Only people or pieces with this text.
    :param membership_id: Only the requests of this member.
    :param score_set_id: Only requests for this score set.
    :param sort: The order.
    :return: The page.
    """
    found, total = service.list_requests(
        db,
        ctx.group,
        which=which,
        q=q,
        membership_id=membership_id,
        score_set_id=score_set_id,
        sort=sort,
        limit=paging.per_page,
        offset=paging.offset,
    )
    return PartRequestPage(**paging.of(found, total, lambda each: request_out(ctx, each)))


@router.post("", response_model=list[PartRequestOut], status_code=status.HTTP_201_CREATED)
def create_part_requests(
    ctx: ApiWriteAccess, db: DbSession, body: PartRequestsIn
) -> list[PartRequestOut]:
    """Notes parts somebody needs; all of them or none.

    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session.
    :param body: The person, the parts and the reason.
    :return: The new requests.
    :raises HTTPException: 409 for a part the member waits for already or too many, 422 for bad
        input.
    """
    if body.membership_id is not None:
        membership = db.scalar(
            select(Membership).where(
                Membership.id == body.membership_id, Membership.group_id == ctx.group.id
            )
        )
        if membership is None:
            raise refused_field("membership_id", _("Das Mitglied gibt es nicht."))
        person = service.member_person(membership)
    else:
        try:
            person = service.person_of(db, ctx.group, body.person_name or "")
        except PartRequestError as error:
            raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    return _create(db, ctx, person, body)


@router.get("/mine", response_model=PartRequestPage)
def list_my_part_requests(ctx: ApiMemberAccess, db: DbSession, paging: Paging) -> PartRequestPage:
    """Lists the parts the member asked for or that were noted for them.

    :param ctx: Group context of a member.
    :param db: Database session.
    :param paging: The page.
    :return: What is ready first, then what is open, then what is done.
    """
    found, total = service.own_requests(
        db, ctx.membership, limit=paging.per_page, offset=paging.offset
    )
    return PartRequestPage(**paging.of(found, total, lambda each: request_out(ctx, each)))


@router.post("/mine", response_model=list[PartRequestOut], status_code=status.HTTP_201_CREATED)
def create_my_part_requests(
    ctx: ApiMemberAccess, db: DbSession, body: MyPartRequestsIn
) -> list[PartRequestOut]:
    """Asks the Notenwart for printed parts; all of them or none.

    :param ctx: Group context of a member.
    :param db: Database session.
    :param body: The parts and the reason.
    :return: The new requests.
    :raises HTTPException: 409 for a part already asked for or too many, 422 for bad input.
    """
    return _create(db, ctx, service.member_person(ctx.membership), body)


@router.delete("/mine/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
def withdraw_my_part_request(ctx: ApiMemberAccess, db: DbSession, request_id: uuid.UUID) -> None:
    """Takes an own request back while it is open.

    :param ctx: Group context of a member.
    :param db: Database session.
    :param request_id: The request.
    :raises HTTPException: 404 for a request of somebody else, 409 once the Notenwart worked on it.
    """
    try:
        service.withdraw(db, ctx.membership, request_id)
    except LookupError as error:
        raise not_found() from error
    except PartRequestError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()


@router.post("/status", response_model=list[PartRequestOut])
def set_part_requests_status(
    ctx: ApiWriteAccess, db: DbSession, body: PartRequestStatusIn
) -> list[PartRequestOut]:
    """Moves one or several requests to a state; all of them or none.

    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session.
    :param body: The requests, the state and what the members read next to it.
    :return: The changed requests.
    :raises HTTPException: 404 when a request is unknown or of another group, 409 when one comes
        back although the member asked for the same part anew, 422 for bad input.
    """
    try:
        changed = service.set_status(db, ctx.group, body.ids, body.status, body.answer)
    except LookupError as error:
        raise not_found() from error
    except PartRequestError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return [request_out(ctx, each) for each in changed]


@router.get("/print.pdf", response_class=Response, responses=file_answer(PDF, ranges=True))
def print_part_requests(
    request: Request,
    ctx: ApiWriteAccess,
    db: DbSession,
    request_ids: Annotated[
        list[uuid.UUID], Query(max_length=service.MAX_WANTED, description="The requests")
    ],
) -> Response:
    """Sends the PDFs of the requested parts as one file to print, by person and piece.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session, the download is counted.
    :param request_ids: The requests.
    :return: The PDF.
    :raises HTTPException: 404 for a request of another group or a missing file, 409 when none has
        a PDF or all are too large together, 429 above the limit ``slips``.
    """
    enforce(request, "slips", str(ctx.user.id))
    try:
        found = service.load(db, ctx.group, request_ids)
    except LookupError as error:
        raise not_found() from error
    response = print_response(request, ctx.group, found)
    count_download(db, ctx.group, None)
    db.commit()
    return response


@router.delete("/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_part_request(ctx: ApiWriteAccess, db: DbSession, request_id: uuid.UUID) -> None:
    """Deletes a request, whatever its state.

    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session.
    :param request_id: The request.
    :raises HTTPException: 404 for a request of another group.
    """
    try:
        service.delete_request(db, ctx.group, request_id)
    except LookupError as error:
        raise not_found() from error
    db.commit()
