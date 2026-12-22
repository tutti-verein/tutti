# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the histories of a person below ``/api/v1/g/{slug}/register/people`` (#712).

Status, areas, functions and instruments are periods with a start and an optional end day. The
routes add, change and delete one period, switch from one value to the next and change a status
or area for many people at once. The history is named in the path (``status``, ``areas``,
``functions`` or ``instruments``). Reading is part of the master sheet (``GET .../{person_id}``);
every route here needs ``mitglieder.bearbeiten``. A person, period or value of another club
answers 404 like an unknown one, bad input or a rule broken (end before start, archived value, ...)
answers 422. Overlapping periods of the same value are saved and reported in ``warnings``.
"""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from tutti.clock import today
from tutti.db import DbSession
from tutti.modules.mitglieder import people as people_service
from tutti.modules.mitglieder import periods as service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people_api import ActiveYearsOut, refuse

router = APIRouter(prefix="/api/v1/g/{slug}/register/people", tags=["register"])

PeriodKind = Literal["status", "areas", "functions", "instruments"]


class PeriodItemOut(BaseModel):
    """A period of one of the four histories."""

    id: uuid.UUID
    kind: PeriodKind
    value_id: uuid.UUID | None = Field(
        description="The status, area or function value; `null` for an instrument"
    )
    instrument_id: uuid.UUID | None = Field(
        description="The instrument of the catalog; `null` for the other histories"
    )
    name: str = Field(description="Name of the value or instrument")
    valid_from: date | None = Field(description="`null` only for an instrument: from the beginning")
    valid_to: date | None = Field(description="`null` while it is still running")
    remark: str
    current: bool = Field(description="Holds today")
    counts_for_honours: bool | None = Field(
        description="Only for a status: whether the time counts for the honours"
    )
    rank: int | None = Field(description="Only for an instrument: 1 is the main instrument")


class PeriodResultOut(BaseModel):
    """The outcome of adding, changing or switching a period."""

    period: PeriodItemOut
    ended: PeriodItemOut | None = Field(
        description="Only for a switch: the period that was ended, `null` when none was running"
    )
    warnings: list[str] = Field(
        description="Overlaps with a period of the same value; the change is saved anyway"
    )
    active_years: ActiveYearsOut = Field(
        description="Time that counts for the honours today, after the change"
    )


class PeriodIn(BaseModel):
    """A new period."""

    value_id: uuid.UUID | None = Field(
        None, description="Status, area or function value (id from `/register/values`)"
    )
    instrument_id: uuid.UUID | None = Field(
        None, description="Only for `instruments`: id of the catalog instrument"
    )
    instrument_name: str | None = Field(
        None,
        max_length=200,
        description="Only for `instruments`: name of the catalog instrument instead of the id",
    )
    valid_from: date | None = Field(
        None,
        description="Start day, today when left out; for an instrument `null` means from the "
        "beginning",
    )
    valid_to: date | None = Field(None, description="End day, `null` for a period that runs on")
    remark: str = Field("", max_length=255)
    counts_for_honours: bool | None = Field(
        None,
        description="Only for a status: whether the time counts for the honours; when left out it "
        "follows the status (off for Aushilfe and Gast)",
    )
    rank: int | None = Field(
        None, ge=1, le=99, description="Only for an instrument, the next free rank by default"
    )


class PeriodPatch(BaseModel):
    """Changes of a period; fields left out stay, `valid_to: null` reopens it."""

    value_id: uuid.UUID | None = None
    instrument_id: uuid.UUID | None = None
    instrument_name: str | None = Field(None, max_length=200)
    valid_from: date | None = None
    valid_to: date | None = None
    remark: str | None = Field(None, max_length=255)
    counts_for_honours: bool | None = None
    rank: int | None = Field(None, ge=1, le=99)


class SwitchIn(BaseModel):
    """A switch to a new value on a cut-off day."""

    value_id: uuid.UUID | None = Field(None, description="The new status, area or function")
    instrument_id: uuid.UUID | None = Field(None, description="Only for `instruments`")
    instrument_name: str | None = Field(None, max_length=200)
    on: date | None = Field(
        None,
        description="Cut-off day: the new period starts on it, the old one ends the day "
        "before; today when left out",
    )
    period_id: uuid.UUID | None = Field(
        None,
        description="The period to end; needed when several run on the cut-off day, else the "
        "running one is taken",
    )
    valid_to: date | None = Field(None, description="End day of the new period, `null` = runs on")
    remark: str = Field("", max_length=255)
    counts_for_honours: bool | None = Field(
        None,
        description="Only for a status; when left out it follows the status (off for Aushilfe "
        "and Gast)",
    )
    rank: int | None = Field(
        None, ge=1, le=99, description="Only for an instrument, the ended one's rank by default"
    )


class BulkPeriodsIn(BaseModel):
    """A status or area for many people at once."""

    action: Literal["assign", "end"] = Field(
        description="`assign` gives the value from `valid_from` on, `end` ends it on `valid_to`"
    )
    kind: Literal["status", "areas"]
    person_ids: list[uuid.UUID] = Field(min_length=1, max_length=service.MAX_BULK)
    value_id: uuid.UUID
    valid_from: date | None = Field(None, description="Only `assign`: start day, default today")
    valid_to: date | None = Field(None, description="Only `end`: last day, default today")
    dry_run: bool = Field(False, description="Report what would happen and change nothing")


class BulkRowOut(BaseModel):
    """The outcome of a bulk action for one person."""

    person_id: uuid.UUID
    name: str | None = Field(description="`null` for an id the club does not know")
    ok: bool
    reason: str | None = Field(description="Why the person was skipped, `null` when `ok`")
    warnings: list[str]


class BulkPeriodsOut(BaseModel):
    """The outcome of a bulk action."""

    dry_run: bool
    done: int = Field(description="People changed (or that would be changed)")
    skipped: int
    results: list[BulkRowOut] = Field(description="One entry per person, in the order asked")


def item_out(item: service.PeriodItem) -> PeriodItemOut:
    """Builds the answer for a period.

    :param item: The period from the service.
    :return: The API model.
    """
    return PeriodItemOut(**vars(item))


def result_out(
    db: DbSession, person_id: uuid.UUID, result: service.PeriodResult
) -> PeriodResultOut:
    """Builds the answer for a changed period with the honours time after the change.

    :param db: Database session.
    :param person_id: The person.
    :param result: Outcome from the service.
    :return: The API model.
    """
    years = service.active_years(db, person_id, today())
    return PeriodResultOut(
        period=item_out(result.period),
        ended=item_out(result.ended) if result.ended else None,
        warnings=result.warnings,
        active_years=ActiveYearsOut(
            since=years.since, total_days=years.total_days, total_years=years.total_years
        ),
    )


def ref_of(
    db: DbSession,
    kind: str,
    value_id: uuid.UUID | None,
    instrument_id: uuid.UUID | None,
    instrument_name: str | None,
) -> uuid.UUID | None:
    """Picks the value a body names for a history.

    :param db: Database session.
    :param kind: The history.
    :param value_id: ``value_id`` of the body.
    :param instrument_id: ``instrument_id`` of the body.
    :param instrument_name: ``instrument_name`` of the body.
    :return: The value id (status, areas, functions) or the catalog id of the instrument, ``None``
        when the body names none.
    :raises RegisterPersonError: 404 for an unknown instrument name.
    """
    if kind != "instruments":
        return value_id
    if instrument_id is None and instrument_name and instrument_name.strip():
        return service.find_instrument_by_name(db, instrument_name).id
    return instrument_id


@router.post(
    "/bulk-periods", response_model=BulkPeriodsOut, summary="Assign or end a status or area in bulk"
)
def post_bulk_periods(
    ctx: ApiRegisterWriteAccess, db: DbSession, body: BulkPeriodsIn
) -> BulkPeriodsOut:
    """Gives many people a status or area, or ends it for them.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: Action, history, people, value and day.
    :return: One result per person; people of other clubs are reported like unknown ones.
    :raises HTTPException: 404 for a value of another club, 422 for an archived value (assign),
        a history other than status or areas, or more than 500 people.
    """
    try:
        if body.action == "assign":
            results = service.bulk_assign(
                db, ctx, body.person_ids, body.kind, body.value_id, body.valid_from
            )
        else:
            results = service.bulk_end(
                db, ctx, body.person_ids, body.kind, body.value_id, body.valid_to
            )
    except people_service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    if body.dry_run:
        db.rollback()
    else:
        db.commit()
    return BulkPeriodsOut(
        dry_run=body.dry_run,
        done=sum(1 for r in results if r.ok),
        skipped=sum(1 for r in results if not r.ok),
        results=[BulkRowOut(**vars(r)) for r in results],
    )


@router.post(
    "/{person_id}/{period_kind}",
    response_model=PeriodResultOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a period to a history of a person",
)
def post_period(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: PeriodKind,
    body: PeriodIn,
) -> PeriodResultOut:
    """Adds a period to the status, areas, functions or instruments of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param period_kind: The history.
    :param body: The period.
    :return: The new period with overlap warnings.
    :raises HTTPException: 404 for an unknown person or a value of another club or kind, 422 for a
        missing or archived value, an end before the start or a bad rank.
    """
    try:
        person = people_service.find_person(db, account_scope(ctx), person_id)
        result = service.add_period(
            db,
            ctx,
            person,
            period_kind,
            ref_id=ref_of(db, period_kind, body.value_id, body.instrument_id, body.instrument_name),
            valid_from=body.valid_from,
            valid_to=body.valid_to,
            remark=body.remark,
            counts_for_honours=body.counts_for_honours,
            rank=body.rank,
        )
    except people_service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return result_out(db, person.id, result)


@router.post(
    "/{person_id}/{period_kind}/switch",
    response_model=PeriodResultOut,
    status_code=status.HTTP_201_CREATED,
    summary="Switch to a new value on a cut-off day",
)
def post_switch(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: PeriodKind,
    body: SwitchIn,
) -> PeriodResultOut:
    """Ends the running period the day before the cut-off day and starts a new one on it.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param period_kind: The history.
    :param body: The new value and the cut-off day.
    :return: The new period, the ended one and the overlap warnings of the new one.
    :raises HTTPException: 404 for an unknown person, period or value, 422 when several periods run
        and none is named, when the old one starts only on the cut-off day or has the value
        already.
    """
    try:
        person = people_service.find_person(db, account_scope(ctx), person_id)
        result = service.switch_period(
            db,
            ctx,
            person,
            period_kind,
            ref_id=ref_of(db, period_kind, body.value_id, body.instrument_id, body.instrument_name),
            on=body.on,
            period_id=body.period_id,
            valid_to=body.valid_to,
            remark=body.remark,
            counts_for_honours=body.counts_for_honours,
            rank=body.rank,
        )
    except people_service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return result_out(db, person.id, result)


@router.patch(
    "/{person_id}/{period_kind}/{period_id}",
    response_model=PeriodResultOut,
    summary="Change a period",
)
def patch_period(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: PeriodKind,
    period_id: uuid.UUID,
    body: PeriodPatch,
) -> PeriodResultOut:
    """Changes the days, value, remark, honours flag or rank of a period.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param period_kind: The history.
    :param period_id: Id of the period.
    :param body: The fields to change.
    :return: The period with overlap warnings.
    :raises HTTPException: 404 for an unknown person or period, 422 for an end before the start,
        a new archived value or a missing start day.
    """
    try:
        person = people_service.find_person(db, account_scope(ctx), person_id)
        row = service.find_period(db, person, period_kind, period_id)
        changes = body.model_dump(exclude_unset=True)
        for key in ("value_id", "instrument_id", "instrument_name"):
            changes.pop(key, None)
        named = ref_of(db, period_kind, body.value_id, body.instrument_id, body.instrument_name)
        if named is not None:
            changes["ref_id"] = named
        result = service.update_period(db, ctx, person, period_kind, row, changes)
    except people_service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return result_out(db, person.id, result)


@router.delete(
    "/{person_id}/{period_kind}/{period_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a period",
)
def delete_period(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: PeriodKind,
    period_id: uuid.UUID,
) -> Response:
    """Deletes a period of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param period_kind: The history.
    :param period_id: Id of the period.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or period.
    """
    try:
        person = people_service.find_person(db, account_scope(ctx), person_id)
        row = service.find_period(db, person, period_kind, period_id)
        service.delete_period(db, ctx, person, period_kind, row)
    except people_service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
