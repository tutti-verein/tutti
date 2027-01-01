# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the offices of the committee below ``/api/v1/g/{slug}/committee`` (#753).

``GET|POST …/offices``, ``PATCH|DELETE …/offices/{office_id}``, ``PUT …/offices/order`` (sort),
``POST …/offices/defaults`` (add the usual offices that are missing), ``GET …/offices/history``
(the chronicle), ``GET …/offices/hints``, ``GET …/elections-due`` and
``GET|PUT …/office-settings``. Reading needs the read permission of the module (checked by the
registry), everything that changes needs ``ausschuss.vorlagen``. An office of another group
answers 404, a value that breaks a rule 422 with a German message. Offices grant no rights.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.clock import today
from tutti.db import DbSession
from tutti.history.api import add_event_routes
from tutti.models import CommitteeOffice, OfficeAppointment, SeatKind
from tutti.modules.ausschuss.access import TEMPLATES, ApiCommitteeTemplatesAccess
from tutti.modules.ausschuss.api import unprocessable
from tutti.modules.ausschuss.common import MAX_NAME, CommitteeError, person_label
from tutti.modules.ausschuss.history import OFFICE_KIND
from tutti.modules.ausschuss.loading import office_in_group
from tutti.modules.ausschuss.offices import (
    MAX_BYLAW_REF,
    MAX_PLACES,
    MAX_TERM_YEARS,
    ChronicleEntry,
    CutoffSource,
    DueSeat,
    ElectionsDue,
    OfficeHint,
    OfficeSettings,
    OfficeValues,
    Vacancy,
    create_default_offices,
    create_office,
    delete_office,
    elections_due,
    holders_of,
    office_hints,
    office_history,
    office_settings,
    offices_of,
    order_offices,
    store_office_settings,
    update_office,
)
from tutti.modules.ausschuss.seats import holds_on
from tutti.modules.ausschuss.setup_api import CommitteeOrderInput

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


class OfficeOut(ResponseModel):
    """An office of the committee."""

    id: uuid.UUID
    name: str
    seats_min: int = Field(description="Fewest people who hold the office")
    seats_max: int = Field(description="Most people who hold the office")
    in_committee: bool = Field(description="`false` for offices outside the committee, e.g. audit")
    appointment: OfficeAppointment = Field(
        description="`elected` by the general meeting or `appointed` by the committee"
    )
    term_years: int
    is_chair: bool
    position: int = Field(description="Place in the order, counted from 0")
    bylaw_ref: str | None = Field(description="Place in the regulations as typed, `§ 8 Abs. 2`")
    held: int = Field(description="People who hold it now (seats that have not ended)")
    created_at: datetime
    updated_at: datetime


class OfficeInput(RequestModel):
    """A new office."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    seats_min: int = Field(1, ge=0, le=MAX_PLACES)
    seats_max: int = Field(1, ge=0, le=MAX_PLACES, description="Not below `seats_min`")
    in_committee: bool = True
    appointment: OfficeAppointment = OfficeAppointment.ELECTED
    term_years: int = Field(2, ge=1, le=MAX_TERM_YEARS)
    is_chair: bool = False
    bylaw_ref: str | None = Field(None, max_length=MAX_BYLAW_REF)


class OfficePatch(RequestModel):
    """Changes to an office; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    seats_min: Omittable[int] = Field(None, ge=0, le=MAX_PLACES)
    seats_max: Omittable[int] = Field(None, ge=0, le=MAX_PLACES)
    in_committee: Omittable[bool] = None
    appointment: Omittable[OfficeAppointment] = None
    term_years: Omittable[int] = Field(None, ge=1, le=MAX_TERM_YEARS)
    is_chair: Omittable[bool] = None
    bylaw_ref: str | None = Field(None, max_length=MAX_BYLAW_REF)


class DueSeatOut(ResponseModel):
    """A seat that is up for election."""

    seat_id: uuid.UUID
    office_id: uuid.UUID | None
    office_name: str | None
    membership_id: uuid.UUID | None
    person: str | None
    kind: SeatKind
    elected_on: date | None
    elected_until: date | None
    reason: str = Field(
        description="`term_ends`, or `by_election` / `acting` (due at every general meeting)"
    )
    overdue: bool = Field(description="The term has ended and the person still holds the seat")
    appointed: bool = Field(
        description="`true` when the committee itself appoints the office, `false` when the "
        "general meeting elects it (also for a seat without an office)"
    )


class VacancyOut(ResponseModel):
    """An office below its minimum."""

    office_id: uuid.UUID
    office_name: str
    held: int
    missing: int
    appointed: bool = Field(
        description="`true` when the committee itself appoints the office, `false` when the "
        "general meeting elects it"
    )


class ElectionsDueOut(ResponseModel):
    """What the next general meeting has to decide, and what the committee has to appoint."""

    cutoff: date
    source: CutoffSource = Field(
        description="`given` (query), `setting` (next general meeting) or `default`"
    )
    seats: list[DueSeatOut]
    vacancies: list[VacancyOut]


class HintOut(ResponseModel):
    """A hint on the occupation of the offices; it blocks nothing."""

    code: str = Field(
        description=(
            "`many_offices`, `chair_staffing`, `auditor_in_committee`, `overstaffed`, "
            "`no_office` or `no_read`"
        )
    )
    message: str = Field(description="In the language of the request")
    people: list[str]


class ChronicleOut(ResponseModel):
    """One person in one office for one period."""

    seat_id: uuid.UUID
    office_id: uuid.UUID | None
    office_name: str
    membership_id: uuid.UUID | None
    person: str | None
    kind: SeatKind
    starts_on: date | None
    ends_on: date | None
    elected_on: date | None
    elected_until: date | None
    current: bool


class ChroniclePage(PageOut[ChronicleOut]):
    """One page of who held which office."""


class OfficeSettingsBody(RequestModel):
    """The settings of the offices of a group."""

    next_assembly_on: date | None = Field(
        None, description="Day of the next general meeting, by hand; empty means a year from today"
    )
    hint_many_offices: bool = True
    hint_chair_staffing: bool = True
    hint_auditor_in_committee: bool = True


def office_out(office: CommitteeOffice, held: int) -> OfficeOut:
    """Converts an office.

    :param office: The office.
    :param held: People who hold it now.
    :return: The answer.
    """
    return OfficeOut(
        id=office.id,
        name=office.name,
        seats_min=office.seats_min,
        seats_max=office.seats_max,
        in_committee=office.in_committee,
        appointment=office.appointment,
        term_years=office.term_years,
        is_chair=office.is_chair,
        position=office.position,
        bylaw_ref=office.bylaw_ref,
        held=held,
        created_at=office.created_at,
        updated_at=office.updated_at,
    )


def get_office(office_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeOffice:
    """Loads the office of the path from the group.

    :param office_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The office.
    :raises HTTPException: 404 for an office of another group.
    """
    try:
        return office_in_group(db, ctx.group, office_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


OfficeByPath = Annotated[CommitteeOffice, Depends(get_office)]


@router.get("/offices")
def list_offices(ctx: ApiGroupAccess, db: DbSession) -> list[OfficeOut]:
    """Lists the offices in their order.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The offices.
    """
    held = holders_of(db, ctx.group)
    return [office_out(office, held.get(office.id, 0)) for office in offices_of(db, ctx.group)]


@router.post("/offices", status_code=status.HTTP_201_CREATED)
def create_office_api(
    body: OfficeInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> OfficeOut:
    """Adds an office at the end of the order.

    :param body: The office.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The new office.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. a taken name.
    """
    try:
        office = create_office(db, ctx.group, OfficeValues(**body.model_dump()))
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return office_out(office, 0)


@router.put("/offices/order")
def order_offices_api(
    body: CommitteeOrderInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> list[OfficeOut]:
    """Sorts the offices: the listed ids come first, the rest follows in its old order.

    :param body: Office ids in the wanted order.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: All offices in the new order.
    :raises HTTPException: 404 for an office of another group, 422 for an id listed twice.
    """
    try:
        order_offices(db, ctx.group, body.ids)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    held = holders_of(db, ctx.group)
    return [office_out(office, held.get(office.id, 0)) for office in offices_of(db, ctx.group)]


@router.post("/offices/defaults", status_code=status.HTTP_201_CREATED)
def create_default_offices_api(ctx: ApiCommitteeTemplatesAccess, db: DbSession) -> list[OfficeOut]:
    """Adds the usual offices of a club that the group does not have yet.

    The names follow the language of the request (`Accept-Language`).

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The offices that were added, empty when all exist.
    """
    created = create_default_offices(db, ctx.group)
    db.commit()
    return [office_out(office, 0) for office in created]


@router.get("/offices/history")
def office_history_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    office_id: Annotated[uuid.UUID | None, Query(description="Only this office")] = None,
    membership_id: Annotated[uuid.UUID | None, Query(description="Only this member")] = None,
) -> ChroniclePage:
    """Tells who held which office when, ended seats included.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param office_id: Only this office.
    :param membership_id: Only the seats of this member.
    :return: The chronicle by start.
    """
    entries = office_history(db, ctx.group, office_id=office_id, membership_id=membership_id)
    return ChroniclePage(**paging.cut(entries, _chronicle_out))


@router.get("/offices/hints")
def office_hints_api(request: Request, ctx: ApiGroupAccess, db: DbSession) -> list[HintOut]:
    """Lists the hints on the occupation of the offices (they block nothing).

    The hint about missing roles (`no_read`) is only given to callers with `ausschuss.vorlagen`.

    :param request: Current request, for the cache of permissions.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The hints, empty when everything is in order.
    """
    shared = getattr(request.app.state, "shared", None)
    hints = office_hints(db, ctx.group, shared, with_roles=ctx.can(TEMPLATES))
    return [_hint_out(hint) for hint in hints]


@router.patch("/offices/{office_id}")
def update_office_api(
    body: OfficePatch, ctx: ApiCommitteeTemplatesAccess, db: DbSession, office: OfficeByPath
) -> OfficeOut:
    """Changes an office; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :return: The changed office.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    sent = body.model_fields_set
    values = OfficeValues(
        **{
            name: getattr(body if name in sent else office, name)
            for name in OfficeValues.__dataclass_fields__
        }
    )
    try:
        update_office(db, ctx.group, office, values)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return office_out(office, holders_of(db, ctx.group).get(office.id, 0))


@router.delete("/offices/{office_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_office_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession, office: OfficeByPath
) -> Response:
    """Deletes an office; its seats stay and keep its name as their function.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param office: Office from the path.
    :return: Empty answer.
    """
    delete_office(db, office)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/elections-due")
def elections_due_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    cutoff: Annotated[
        date | None,
        Query(description="Day of the general meeting; empty takes the setting, else a year on"),
    ] = None,
) -> ElectionsDueOut:
    """Lists seats and places up for election by a cut-off day.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param cutoff: Day of the general meeting.
    :return: Seats whose term ends by then, by-elections and acting seats, places below minimum.
    """
    due = elections_due(db, ctx.group, cutoff)
    return _due_out(db, due)


@router.get("/office-settings")
def get_office_settings(ctx: ApiGroupAccess, db: DbSession) -> OfficeSettingsBody:
    """Reads the settings of the offices.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The settings; defaults while nothing was set.
    """
    return OfficeSettingsBody(**vars(office_settings(db, ctx.group)))


@router.put("/office-settings")
def put_office_settings(
    body: OfficeSettingsBody, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> OfficeSettingsBody:
    """Replaces the settings of the offices.

    :param body: The settings.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The settings as stored.
    :raises HTTPException: 422 for a day of a year that cannot be meant.
    """
    try:
        store_office_settings(db, ctx.group, OfficeSettings(**body.model_dump()))
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return body


def _hint_out(hint: OfficeHint) -> HintOut:
    """Converts a hint.

    :param hint: The hint.
    :return: The answer.
    """
    return HintOut(code=hint.code, message=hint.message, people=hint.people)


def _chronicle_out(entry: ChronicleEntry) -> ChronicleOut:
    """Converts an entry of the chronicle.

    :param entry: The entry.
    :return: The answer.
    """
    seat = entry.seat
    return ChronicleOut(
        seat_id=seat.id,
        office_id=seat.office_id,
        office_name=entry.office_name,
        membership_id=seat.membership_id,
        person=entry.person,
        kind=seat.kind,
        starts_on=entry.starts_on,
        ends_on=entry.ends_on,
        elected_on=seat.elected_on,
        elected_until=seat.elected_until,
        current=holds_on(seat, today()),
    )


def _vacancy_out(vacancy: Vacancy) -> VacancyOut:
    """Converts a vacancy.

    :param vacancy: The vacancy.
    :return: The answer.
    """
    return VacancyOut(
        office_id=vacancy.office.id,
        office_name=vacancy.office.name,
        held=vacancy.held,
        missing=vacancy.missing,
        appointed=vacancy.appointed,
    )


def _due_out(db: DbSession, due: ElectionsDue) -> ElectionsDueOut:
    """Converts the elections that are due.

    :param db: Database session, for the names.
    :param due: The result of ``elections_due``.
    :return: The answer.
    """

    def seat_out(each: DueSeat) -> DueSeatOut:
        """Converts one due seat."""
        seat = each.seat
        return DueSeatOut(
            seat_id=seat.id,
            office_id=seat.office_id,
            office_name=each.office.name if each.office else seat.function,
            membership_id=seat.membership_id,
            person=person_label(db, seat.membership_id, seat.name),
            kind=seat.kind,
            elected_on=seat.elected_on,
            elected_until=seat.elected_until,
            reason=each.reason.value,
            overdue=each.overdue,
            appointed=each.appointed,
        )

    return ElectionsDueOut(
        cutoff=due.cutoff,
        source=due.source.value,
        seats=[seat_out(each) for each in due.seats],
        vacancies=[_vacancy_out(each) for each in due.vacancies],
    )


# --- History of offices (#923) ---------------------------------------------------------------

add_event_routes(
    router,
    path="/offices/{office_id}",
    kind_key=OFFICE_KIND,
    loader=OfficeByPath,
    name="office",
    label="an office",
)
