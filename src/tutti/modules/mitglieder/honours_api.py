# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the honours of the card index below ``/api/v1/g/{slug}/register`` (#717).

Four routers. The **catalogue** (``/honour-catalog``) is the list of honours the club hands out:
reading needs the read right (the registry checks it), changing it needs
``mitglieder.einrichten``. The **honours of a person** (``/people/{id}/honours``) are listed with
the read right and entered, changed, removed and given a certificate with ``mitglieder.bearbeiten``.
The **honours falling due** (``/honours/due?year=``) list who reaches an honour on 31 December of
the year; ``plan``, ``award`` and ``unplan`` act on a selection of ``(person, honour)`` pairs in
one step (``mitglieder.bearbeiten``), ``topic`` hands the honours of the year to the committee
(#960) and ``due.csv`` is the order list as a download. The **settings** (``/honour-settings``) are
the rules of the club above the single honour (#1440, #1442), read like the catalogue and changed
with ``mitglieder.einrichten``. A person,
honour or entry of another club answers 404, a name already used or an honour already held 409,
bad input 422.
"""

import uuid
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.answers import UPLOADED, file_answer
from tutti.api.errors import refusal
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel, Shown
from tutti.clock import today
from tutti.date_limits import FIRST_HISTORIC_DAY, HistoricDay
from tutti.db import DbSession
from tutti.models import HonourBasis, HonourIssuer, HonourState, RegisterPerson
from tutti.modules.mitglieder import honours as service
from tutti.modules.mitglieder.access import (
    ApiRegisterSetupAccess,
    ApiRegisterWriteAccess,
    account_scope,
)
from tutti.modules.mitglieder.honour_settings import honour_settings, set_honour_settings
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.topic_requests.kinds import TopicTargetError
from tutti.topic_requests.service import topic_target

router = APIRouter(prefix="/api/v1/g/{slug}/register/honour-catalog", tags=["register"])
person_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/honours", tags=["register"]
)
due_router = APIRouter(prefix="/api/v1/g/{slug}/register/honours", tags=["register"])
# More functions than a value list has
MAX_OFFICES = 200
settings_router = APIRouter(prefix="/api/v1/g/{slug}/register/honour-settings", tags=["register"])


class HonourConditionOut(ResponseModel):
    """One condition of an honour, one of them is enough."""

    member_years: int = Field(description="Full years of membership it asks for")
    office_years: int = Field(
        description="Full years in the functions of `offices` it asks for as well, 0 for none"
    )


class HonourOfficeOut(ResponseModel):
    """A function whose years count for an honour."""

    id: uuid.UUID
    name: str


class HonourConditionIn(RequestModel):
    """One condition of an honour, one of them is enough."""

    member_years: int = Field(ge=1, le=service.MAX_YEARS)
    office_years: int = Field(
        0,
        ge=0,
        le=service.MAX_YEARS,
        description="Years in the functions of `office_value_ids`, 0 when none are needed",
    )


class HonourOut(ResponseModel):
    """An honour of the catalogue."""

    id: uuid.UUID
    name: str = Field(description="Name, unique in the club (ignoring case)")
    issuer: HonourIssuer = Field(description="`verband`, `verein` or `kreis`")
    basis: HonourBasis = Field(
        description="What the years count: `active_years`, `member_years`, `function_years`, "
        "`supporting_years`, `total_years`, `conditions` (one of several conditions is enough) or "
        "`none` (no rule, the honour never falls due)"
    )
    years: int | None = Field(
        description="Full years to reach, `null` without a rule and with `conditions`"
    )
    function_value_id: uuid.UUID | None = Field(
        description="The function of a `function_years` rule that counts exactly one, `null` for "
        "any function and for several ones (`offices`, #1454)"
    )
    function_name: OptionalText = Field(description="Name of that function, `null` without one")
    min_active_years: int = Field(
        description="Active years a `total_years` rule asks for, 0 without a minimum"
    )
    max_years_after_end: int | None = Field(
        description="How many years before the day of reckoning the counted time may have ended, "
        "`null` without a limit"
    )
    own_club_only: bool = Field(
        description="Statuses with `other_club` do not count, neither for `years` nor for "
        "`min_active_years` (#1440)"
    )
    conditions: list[HonourConditionOut] = Field(
        description="Only with the basis `conditions`, otherwise empty (#1441)"
    )
    offices: list[HonourOfficeOut] = Field(
        description="The functions whose years count, overlaps once: all of a `function_years` "
        "rule (empty for any function, #1454) or those for `office_years` (#1441)"
    )
    grants_honorary: bool = Field(
        description="The honour is the honorary membership: honorary members are not suggested "
        "for it (#1441)"
    )
    position: int = Field(description="Place in the catalogue, the first is 0")
    archived: bool = Field(description="An archived honour is no longer offered or computed")
    usage: int = Field(description="Number of people who hold it, planned or awarded")


class HonourIn(RequestModel):
    """A new honour at the end of the catalogue."""

    name: str = Field(max_length=service.MAX_NAME)
    issuer: HonourIssuer = HonourIssuer.CLUB
    basis: HonourBasis = HonourBasis.NONE
    years: int | None = Field(None, ge=1, le=service.MAX_YEARS, description="Required with a rule")
    function_value_id: uuid.UUID | None = Field(
        None,
        description="Only with `function_years`: id of the only function that counts, from "
        "`/register/values`; several ones go into `office_value_ids`",
    )
    min_active_years: int = Field(
        0,
        ge=0,
        le=service.MAX_YEARS,
        description="Only with `total_years`: active years a person needs, 0 without a minimum",
    )
    max_years_after_end: int | None = Field(
        None,
        ge=1,
        le=service.MAX_YEARS,
        description="Only with a rule: how many years the end of the counted time may lie back, "
        "`null` without a limit",
    )
    own_club_only: bool = Field(
        False,
        description="Leave out the time in another club; only with `active_years`, "
        "`member_years`, `supporting_years`, `total_years` or `conditions`",
    )
    conditions: list[HonourConditionIn] = Field(
        [],
        max_length=service.MAX_CONDITIONS,
        description="Required with `conditions` and only there, `years` stays empty then",
    )
    office_value_ids: list[uuid.UUID] = Field(
        [],
        max_length=MAX_OFFICES,
        description="Only with `function_years` (their years count together, empty for any "
        "function, #1454) or `conditions` (for `office_years`): functions from `/register/values`",
    )
    grants_honorary: bool = Field(False, description="The honour is the honorary membership")


class HonourPatch(RequestModel):
    """Changes of an honour; fields left out stay. People who hold it keep it."""

    name: Omittable[str] = Field(None, max_length=service.MAX_NAME)
    issuer: Omittable[HonourIssuer] = None
    basis: Omittable[HonourBasis] = None
    years: int | None = Field(None, ge=1, le=service.MAX_YEARS)
    function_value_id: uuid.UUID | None = Field(
        None,
        description="Replaces all functions of a `function_years` rule by this one; `null` takes "
        "away a single one and leaves several ones (#1454)",
    )
    min_active_years: Omittable[int] = Field(None, ge=0, le=service.MAX_YEARS)
    max_years_after_end: int | None = Field(None, ge=1, le=service.MAX_YEARS)
    own_club_only: Omittable[bool] = None
    conditions: Omittable[
        Annotated[list[HonourConditionIn], Field(max_length=service.MAX_CONDITIONS)]
    ] = Field(None, description="Replaces all conditions")
    office_value_ids: Omittable[Annotated[list[uuid.UUID], Field(max_length=MAX_OFFICES)]] = Field(
        None, description="Replaces all functions, also the one of `function_value_id`"
    )
    grants_honorary: Omittable[bool] = None
    archived: Omittable[bool] = None


class HonourOrder(RequestModel):
    """The new order of the catalogue."""

    ids: list[uuid.UUID] = Field(
        max_length=service.MAX_HONOURS,
        description="Honour ids in the new order; honours not named follow in their old order",
    )


class PersonHonourOut(ResponseModel):
    """An honour of a person."""

    id: uuid.UUID
    honour_id: uuid.UUID
    honour_name: str
    issuer: HonourIssuer
    state: HonourState = Field(description="`planned` (vorgesehen) or `awarded` (verliehen)")
    year: int | None = Field(description="Year of the ceremony of a planned honour")
    awarded_on: date | None = Field(description="Day of the award, only when awarded")
    occasion: OptionalText = Field(description="Where it was or will be handed over")
    remark: OptionalText
    has_certificate: bool
    certificate_name: OptionalText = Field(
        description="Name of the uploaded certificate, `null` without"
    )
    created_at: datetime


# Year of a ceremony, checked by the service. The smallest one is that of the earliest award: the
# year of its day is fine, however long ago it is
CeremonyYear = Annotated[int, Shown(minimum=FIRST_HISTORIC_DAY.year, maximum=service.LAST_YEAR)]
YEAR_RULE = (
    f"{service.FIRST_YEAR} to {service.LAST_YEAR}; with `awarded` also the year of `awarded_on`"
)


class PersonHonourIn(RequestModel):
    """An honour entered for a person."""

    honour_id: uuid.UUID
    state: HonourState
    year: CeremonyYear | None = Field(None, description=f"Required when planned. {YEAR_RULE}")
    awarded_on: HistoricDay | None = Field(
        None, description="Required when awarded; not in the future (`422`)"
    )
    occasion: str | None = Field(None, max_length=service.MAX_OCCASION)
    remark: str | None = Field(None, max_length=service.MAX_REMARK)


class PersonHonourPatch(RequestModel):
    """Changes of an honour of a person; fields left out stay."""

    state: Omittable[HonourState] = Field(
        None, description="`planned` to `awarded` and back; the day is dropped when planned again"
    )
    year: CeremonyYear | None = Field(None, description=YEAR_RULE)
    awarded_on: HistoricDay | None = None
    occasion: BlankText = Field(None, max_length=service.MAX_OCCASION)
    remark: BlankText = Field(None, max_length=service.MAX_REMARK)


class HonourDueOut(ResponseModel):
    """A person who reaches an honour in the year."""

    person_id: uuid.UUID
    person_name: str
    member_number: str
    honour_id: uuid.UUID
    honour_name: str
    issuer: HonourIssuer
    years: int = Field(description="Full years the basis counts on 31 December of the year")
    years_exact: Decimal = Field(
        description="The same with one decimal: full years plus the tenths of the next one, cut"
    )
    since: date | None = Field(description="First day the basis counts")
    joined: date | None = Field(
        description="First day of any membership status (Eintritt), `null` when it is not known"
    )
    incomplete: bool = Field(
        description="A period that counts has no start day, so the real time is longer"
    )
    condition: HonourConditionOut | None = Field(
        description="The first condition the person meets, `null` for another basis (#1441)"
    )
    office_years_exact: Decimal | None = Field(
        description="Years in the functions of the honour with one decimal, `null` when it counts "
        "none (#1441)"
    )
    function_names: list[str] = Field(
        description="Functions the years of a `function_years` rule come from, the one held first "
        "in front, otherwise empty (#1454)"
    )


class HonourPlannedOut(ResponseModel):
    """An honour planned for the year."""

    id: uuid.UUID = Field(description="Id of the entry (for `unplan`)")
    person_id: uuid.UUID
    person_name: str
    member_number: str
    honour_id: uuid.UUID
    honour_name: str
    issuer: HonourIssuer
    year: int
    occasion: OptionalText
    honorary_member: bool = Field(
        description="The person is an honorary member by now and gets no further honours of the "
        "club (`honorary_ends_club_honours` of the settings); the plan stays until somebody "
        "removes it (#1442)"
    )


class HonourDueListOut(ResponseModel):
    """What falls due in a year and what is planned for it."""

    year: int
    cutoff: date = Field(description="The day of reckoning, 31 December of the year")
    due: list[HonourDueOut] = Field(
        description="People who reach an honour they neither hold nor have planned"
    )
    planned: list[HonourPlannedOut] = Field(description="Honours planned for the year")


class HonourSettingsOut(ResponseModel):
    """The rules of the club that stand above the single honour."""

    active_covers_supporting: bool = Field(
        description="An awarded honour with `active_years` stands for the steps with "
        "`supporting_years` and `total_years` of the same issuer up to the same number of years "
        "(#1440)"
    )
    honorary_ends_club_honours: bool = Field(
        description="Honorary members get no further honours of the issuer `verein`, as soon as "
        "the status is entered; those of `verband` and `kreis` still fall due (#1442)"
    )


class HonourSettingsPatch(RequestModel):
    """Changes of the settings; fields left out stay."""

    active_covers_supporting: Omittable[bool] = None
    honorary_ends_club_honours: Omittable[bool] = None


class HonourPairIn(RequestModel):
    """One selected person and honour."""

    person_id: uuid.UUID
    honour_id: uuid.UUID


class HonourPlanIn(RequestModel):
    """A selection to plan for a year."""

    year: int = Field(ge=1900, le=2200)
    items: list[HonourPairIn] = Field(min_length=1, max_length=service.MAX_SELECTION)


class HonourAwardIn(RequestModel):
    """A selection to enter as awarded."""

    year: int = Field(ge=1900, le=2200, description="The year the list was made for")
    items: list[HonourPairIn] = Field(min_length=1, max_length=service.MAX_SELECTION)
    awarded_on: HistoricDay = Field(description="Day of the award, not in the future (`422`)")
    occasion: str | None = Field(None, max_length=service.MAX_OCCASION)


class HonourUnplanIn(RequestModel):
    """Planned entries to remove."""

    entry_ids: list[uuid.UUID] = Field(min_length=1, max_length=service.MAX_SELECTION)


class HonourTopicIn(RequestModel):
    """The year whose honours become a topic of the committee."""

    year: int | None = Field(None, ge=1900, le=2200, description="Default: this year")


class HonourTopicOut(ResponseModel):
    """The topic the committee got."""

    topic_id: uuid.UUID = Field(description="Id of the topic in `/committee/topics`")
    title: str = Field(description="`Ehrungen <year>`, in the language of the request")
    confidential: bool = Field(
        description="`true` when the caller holds the right for confidential items of the "
        "committee; only then the text names the day of joining"
    )


def refuse(error: service.RegisterHonourError | RegisterPersonError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of a service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def condition_out(condition: service.Condition) -> HonourConditionOut:
    """Builds the answer for a condition.

    :param condition: The condition of the honour.
    :return: The API model.
    """
    return HonourConditionOut(
        member_years=condition.member_years, office_years=condition.office_years
    )


def conditions_in(given: list[HonourConditionIn]) -> list[service.Condition]:
    """Reads the conditions of a body.

    :param given: The conditions as sent.
    :return: The conditions as the service takes them.
    """
    return [service.Condition(each.member_years, each.office_years) for each in given]


def honour_out(row: service.HonourRow) -> HonourOut:
    """Builds the answer for a catalogue entry.

    :param row: The honour with its usage.
    :return: The API model.
    """
    honour = row.honour
    return HonourOut(
        id=honour.id,
        name=honour.name,
        issuer=honour.issuer,
        basis=honour.basis,
        years=honour.years,
        function_value_id=honour.function_value_id,
        function_name=row.function_name,
        min_active_years=honour.min_active_years,
        max_years_after_end=honour.max_years_after_end,
        own_club_only=honour.own_club_only,
        conditions=[condition_out(each) for each in service.conditions_of(honour)],
        offices=[HonourOfficeOut(id=value_id, name=name) for value_id, name in row.offices],
        grants_honorary=honour.grants_honorary,
        position=honour.position,
        archived=honour.archived,
        usage=row.usage,
    )


def one_honour(db: Session, account_id: uuid.UUID, honour_id: uuid.UUID) -> HonourOut:
    """Builds the answer for one stored catalogue entry with its current usage.

    :param db: Database session.
    :param account_id: The club.
    :param honour_id: Id of the honour.
    :return: The API model.
    """
    row = next(r for r in service.list_honours(db, account_id) if r.honour.id == honour_id)
    return honour_out(row)


def entry_out(found: service.HonourEntry) -> PersonHonourOut:
    """Builds the answer for an honour of a person.

    :param found: The entry with its catalogue entry.
    :return: The API model.
    """
    entry, honour = found.entry, found.honour
    return PersonHonourOut(
        id=entry.id,
        honour_id=honour.id,
        honour_name=honour.name,
        issuer=honour.issuer,
        state=entry.state,
        year=entry.year,
        awarded_on=entry.awarded_on,
        occasion=entry.occasion,
        remark=entry.remark,
        has_certificate=bool(entry.certificate_key),
        certificate_name=entry.certificate_name,
        created_at=entry.created_at,
    )


def due_out(result: service.DueResult, db: Session, account_id: uuid.UUID) -> HonourDueListOut:
    """Builds the answer for the honours of a year.

    :param result: What ``service.due_honours`` returned.
    :param db: Database session.
    :param account_id: The club.
    :return: The API model.
    """
    people = {
        p.id: p
        for p in db.scalars(
            select(RegisterPerson).where(
                RegisterPerson.id.in_([e.entry.person_id for e in result.planned])
            )
        )
    }
    return HonourDueListOut(
        year=result.year,
        cutoff=result.cutoff,
        due=[
            HonourDueOut(
                person_id=e.person.id,
                person_name=service.display_name(e.person),
                member_number=e.person.member_number,
                honour_id=e.honour.id,
                honour_name=e.honour.name,
                issuer=e.honour.issuer,
                years=e.years,
                years_exact=Decimal(str(e.years_display)),
                since=e.since,
                joined=e.joined,
                incomplete=e.unknown_start,
                condition=condition_out(e.condition) if e.condition else None,
                office_years_exact=(
                    None if e.office_display is None else Decimal(str(e.office_display))
                ),
                function_names=list(e.functions),
            )
            for e in result.due
        ],
        planned=[
            HonourPlannedOut(
                id=e.entry.id,
                person_id=e.entry.person_id,
                person_name=service.display_name(people[e.entry.person_id]),
                member_number=people[e.entry.person_id].member_number,
                honour_id=e.honour.id,
                honour_name=e.honour.name,
                issuer=e.honour.issuer,
                year=e.entry.year or result.year,
                occasion=e.entry.occasion,
                honorary_member=e.entry.id in result.settled,
            )
            for e in result.planned
        ],
    )


def get_person(ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID) -> RegisterPerson:
    """Loads a person of the club of the group.

    :param ctx: Group context.
    :param db: Database session.
    :param person_id: Id from the path.
    :return: The person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        return find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise refuse(error) from error


# ---- settings -----------------------------------------------------------------------------


@settings_router.get("", response_model=HonourSettingsOut)
def get_honour_settings(ctx: ApiGroupAccess, db: DbSession) -> HonourSettingsOut:
    """Reads the rules of the club that stand above the single honour.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :return: The settings, both off for a club that never set them.
    """
    return HonourSettingsOut(**asdict(honour_settings(db, account_scope(ctx))))


@settings_router.patch("", response_model=HonourSettingsOut)
def patch_honour_settings(
    ctx: ApiRegisterSetupAccess, db: DbSession, body: HonourSettingsPatch
) -> HonourSettingsOut:
    """Changes the rules of the club; honours that are awarded or planned stay.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The settings to change.
    :return: The stored settings.
    """
    stored = set_honour_settings(db, account_scope(ctx), **body.model_dump())
    db.commit()
    return HonourSettingsOut(**asdict(stored))


# ---- catalogue ----------------------------------------------------------------------------


@router.get("", response_model=list[HonourOut])
def get_catalogue(ctx: ApiGroupAccess, db: DbSession) -> list[HonourOut]:
    """Lists the catalogue of the club in its order, archived honours included.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :return: The honours with the number of people who hold them.
    """
    return [honour_out(row) for row in service.list_honours(db, account_scope(ctx))]


@router.post("", response_model=HonourOut, status_code=status.HTTP_201_CREATED)
def post_honour(ctx: ApiRegisterSetupAccess, db: DbSession, body: HonourIn) -> HonourOut:
    """Adds an honour at the end of the catalogue.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: Name, issuer and rule.
    :return: The new honour.
    :raises HTTPException: 409 for a name already used, 422 for bad input (years without a rule,
        a rule without years, a function that is no function of the club) or a full catalogue.
    """
    try:
        honour = service.create_honour(
            db,
            account_scope(ctx),
            body.name,
            issuer=body.issuer,
            basis=body.basis,
            years=body.years,
            function_value_id=body.function_value_id,
            min_active_years=body.min_active_years,
            max_years_after_end=body.max_years_after_end,
            own_club_only=body.own_club_only,
            conditions=conditions_in(body.conditions),
            office_value_ids=body.office_value_ids,
            grants_honorary=body.grants_honorary,
        )
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one_honour(db, account_scope(ctx), honour.id)


@router.post("/defaults", response_model=list[HonourOut], status_code=status.HTTP_201_CREATED)
def post_defaults(ctx: ApiRegisterSetupAccess, db: DbSession) -> list[HonourOut]:
    """Adds the usual steps of an association and a club (bronze to platinum, club pins).

    Names that exist already are skipped, so a second call creates nothing.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :return: The honours that were created, empty when all were there.
    :raises HTTPException: 422 when the catalogue would exceed its limit.
    """
    try:
        created = service.create_default_honours(db, account_scope(ctx))
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    ids = {h.id for h in created}
    return [
        honour_out(row)
        for row in service.list_honours(db, account_scope(ctx))
        if row.honour.id in ids
    ]


@router.put("/order", response_model=list[HonourOut])
def put_honour_order(
    ctx: ApiRegisterSetupAccess, db: DbSession, body: HonourOrder
) -> list[HonourOut]:
    """Sets the order of the catalogue.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The ids in the new order.
    :return: The whole catalogue in the new order.
    :raises HTTPException: 404 for an id that is no honour of the club, 422 for an id named twice.
    """
    try:
        service.reorder_honours(db, account_scope(ctx), body.ids)
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [honour_out(row) for row in service.list_honours(db, account_scope(ctx))]


@router.patch("/{honour_id}", response_model=HonourOut)
def patch_honour(
    ctx: ApiRegisterSetupAccess, db: DbSession, honour_id: uuid.UUID, body: HonourPatch
) -> HonourOut:
    """Changes an honour of the catalogue; people who hold it keep it.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param honour_id: Id of the honour.
    :param body: The fields to change.
    :return: The honour.
    :raises HTTPException: 404 for an honour of another club, 409 for a name already used, 422
        for bad input.
    """
    try:
        honour = service.find_honour(db, account_scope(ctx), honour_id)
        changes = body.model_dump(exclude_unset=True)
        if body.conditions is not None:
            changes["conditions"] = conditions_in(body.conditions)
        service.update_honour(db, honour, changes)
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one_honour(db, account_scope(ctx), honour.id)


@router.delete("/{honour_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_honour(ctx: ApiRegisterSetupAccess, db: DbSession, honour_id: uuid.UUID) -> Response:
    """Deletes an honour nobody holds.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param honour_id: Id of the honour.
    :return: Empty answer.
    :raises HTTPException: 404 for an honour of another club, 409 while people hold it (archive
        it instead).
    """
    try:
        service.delete_honour(db, service.find_honour(db, account_scope(ctx), honour_id))
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- honours of a person ------------------------------------------------------------------


@person_router.get("", response_model=list[PersonHonourOut])
def get_person_honours(
    ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID
) -> list[PersonHonourOut]:
    """Lists the honours of a person, awarded ones newest first, then the planned ones.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The honours.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    return [entry_out(found) for found in service.person_honours(db, person)]


@person_router.post("", response_model=PersonHonourOut, status_code=status.HTTP_201_CREATED)
def post_person_honour(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: PersonHonourIn
) -> PersonHonourOut:
    """Enters an honour for a person, planned or awarded.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: Honour, state, year or day, occasion and remark.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or honour, 409 when the person holds the
        honour already or it is archived, 422 for a missing year or day.
    """
    person = get_person(ctx, db, person_id)
    try:
        honour = service.find_honour(db, account_scope(ctx), body.honour_id)
        entry = service.add_entry(
            db,
            ctx,
            person,
            honour,
            state=body.state,
            year=body.year,
            awarded_on=body.awarded_on,
            occasion=body.occasion,
            remark=body.remark,
        )
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return entry_out(service.HonourEntry(entry, honour))


@person_router.patch("/{honour_entry_id}", response_model=PersonHonourOut)
def patch_person_honour(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
    body: PersonHonourPatch,
) -> PersonHonourOut:
    """Changes an honour of a person, also from planned to awarded and back.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the entry.
    :param body: The fields to change.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or entry, 422 for a missing year or day.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, honour_entry_id)
        service.update_entry(db, ctx, person, found, body.model_dump(exclude_unset=True))
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return entry_out(found)


@person_router.delete("/{honour_entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person_honour(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
) -> Response:
    """Removes an honour of a person with its certificate.

    :param request: Current request, its app holds the settings.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the entry.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or entry.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, honour_entry_id)
        service.delete_entry(db, request.app.state.settings, ctx, person, found)
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@person_router.get(
    "/{honour_entry_id}/certificate",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_certificate(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
) -> Response:
    """Sends the certificate of an honour as a download.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the entry.
    :return: The file (PDF or picture) with its name.
    :raises HTTPException: 404 for an unknown person or entry and an entry without a certificate.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, honour_entry_id)
        return service.certificate_response(request, request.app.state.settings, found.entry)
    except (service.RegisterHonourError, FileNotFoundError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


@person_router.post(
    "/{honour_entry_id}/certificate",
    response_model=PersonHonourOut,
    status_code=status.HTTP_201_CREATED,
)
def post_certificate(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
) -> PersonHonourOut:
    """Stores the certificate of an honour and replaces the previous one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the entry.
    :param file: A PDF or a picture (JPEG, PNG, WebP, HEIC) up to 10 MB, judged by its content.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or entry, 422 for a file that is too large,
        empty or neither PDF nor picture, 409 (code `quota_exceeded`) when the storage is full,
        429 over the upload limit.
    """
    person = get_person(ctx, db, person_id)
    enforce(request, "upload", str(ctx.user.id))
    try:
        found = service.find_entry(db, person, honour_entry_id)
        service.set_certificate(
            db,
            request.app.state.settings,
            ctx,
            found,
            service.read_certificate_upload(file.file),
            file.filename,
        )
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    db.commit()
    return entry_out(found)


@person_router.delete("/{honour_entry_id}/certificate", status_code=status.HTTP_204_NO_CONTENT)
def delete_certificate(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
) -> Response:
    """Removes the certificate of an honour.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param honour_entry_id: Id of the entry.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or entry and an entry without a certificate.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, honour_entry_id)
    except service.RegisterHonourError as error:
        raise refuse(error) from error
    if not service.drop_certificate_file(
        db, request.app.state.settings, found.entry, group_id=ctx.group.id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- falling due --------------------------------------------------------------------------


YearArg = Annotated[
    int | None,
    Query(
        ge=1900,
        le=2200,
        description="The year; the day of reckoning is 31 December. Default: this year",
    ),
]


@due_router.get("/due", response_model=HonourDueListOut)
def get_due(ctx: ApiGroupAccess, db: DbSession, year: YearArg = None) -> HonourDueListOut:
    """Lists who reaches an honour in a year and what is planned for it.

    A person reaches an honour when the time its basis counts makes the full years of the rule on
    31 December of the year in calendar years (joining on 1 January 2017 makes 10 years at the end
    of 2026). Honours already awarded or planned are not listed again, a lower step is left out
    when a higher one of the same series was awarded, and only people who are in the club on that
    day or left in that year appear, never one with the status "Verstorben" by then.

    `supporting_years` and `total_years` are for people who are supporting or honorary members on
    that day and not active. Of each only the highest step reached is listed, and per issuer only
    `total_years` when a person reaches both. With `max_years_after_end` an honour is left out once
    the counted time ended longer ago.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param year: The year, this year when left out.
    :return: The due honours by catalogue order and name, and the planned ones.
    """
    scope = account_scope(ctx)
    try:
        result = service.due_honours(db, scope, year or today().year)
    except service.RegisterHonourError as error:
        raise refuse(error) from error
    return due_out(result, db, scope)


@due_router.get("/due.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def get_due_csv(ctx: ApiGroupAccess, db: DbSession, year: YearArg = None) -> Response:
    """Sends the order list of the year as CSV (semicolon, UTF-8 with byte order mark).

    The list holds the honours falling due and the ones planned for the year, so it stays complete
    after people were marked as planned. Columns: member number, name, date of birth, honour,
    issuer, years, joined. The date of birth is only filled for people who consented to
    "Geburtstag in Listen".

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param year: The year, this year when left out.
    :return: The CSV file.
    """
    chosen = year or today().year
    entries = service.ceremony_entries(db, account_scope(ctx), chosen)
    return Response(
        service.due_csv(db, entries),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="honours-{chosen}.csv"'},
    )


@due_router.post("/plan", response_model=list[PersonHonourOut], status_code=status.HTTP_201_CREATED)
def post_plan(
    ctx: ApiRegisterWriteAccess, db: DbSession, body: HonourPlanIn
) -> list[PersonHonourOut]:
    """Marks the selected people as planned for the ceremony of a year.

    Every pair must fall due in the year; all are checked first, a refusal changes nothing.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: The year and the selected pairs.
    :return: The new entries.
    :raises HTTPException: 404 for an unknown person or honour, 409 for a pair that does not fall
        due in the year, 422 for a bad selection.
    """
    scope = account_scope(ctx)
    pairs = [service.Pair(item.person_id, item.honour_id) for item in body.items]
    try:
        entries = service.plan_honours(db, ctx, scope, body.year, pairs)
        honours = {r.honour.id: r.honour for r in service.list_honours(db, scope)}
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [entry_out(service.HonourEntry(e, honours[e.honour_id])) for e in entries]


@due_router.post("/award", response_model=list[PersonHonourOut])
def post_award(
    ctx: ApiRegisterWriteAccess, db: DbSession, body: HonourAwardIn
) -> list[PersonHonourOut]:
    """Enters the selected honours as awarded in one step.

    A pair planned before turns into an awarded entry, a pair that falls due in the year is
    created as awarded. All pairs are checked first, a refusal changes nothing.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: The year of the list, the pairs, the day and the occasion.
    :return: The awarded entries.
    :raises HTTPException: 404 for an unknown person or honour, 409 for a pair that is neither
        planned nor due, 422 for a bad selection or a day in the future.
    """
    scope = account_scope(ctx)
    pairs = [service.Pair(item.person_id, item.honour_id) for item in body.items]
    try:
        entries = service.award_honours(
            db, ctx, scope, body.year, pairs, body.awarded_on, body.occasion
        )
        honours = {r.honour.id: r.honour for r in service.list_honours(db, scope)}
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [entry_out(service.HonourEntry(e, honours[e.honour_id])) for e in entries]


@due_router.post("/unplan", status_code=status.HTTP_204_NO_CONTENT)
def post_unplan(ctx: ApiRegisterWriteAccess, db: DbSession, body: HonourUnplanIn) -> Response:
    """Removes planned honours again.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: Ids of the planned entries (`HonourPlannedOut.id`).
    :return: Empty answer.
    :raises HTTPException: 404 for an entry of another club, 409 for an entry already awarded,
        422 for a bad list.
    """
    try:
        service.unplan_honours(db, ctx, account_scope(ctx), body.entry_ids)
    except service.RegisterHonourError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@due_router.post("/topic", response_model=HonourTopicOut, status_code=status.HTTP_201_CREATED)
def post_topic(ctx: ApiGroupAccess, db: DbSession, body: HonourTopicIn) -> HonourTopicOut:
    """Notes the honours of a year as a topic "Ehrungen <Jahr>" for the committee.

    The topic lists the honours falling due and the ones planned for the year. Every call makes a
    new topic.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param body: The year.
    :return: The new topic.
    :raises HTTPException: 404 when the group has no committee module or the caller may not submit
        topics there (``ausschuss.schreiben``), 422 for a value the committee refuses.
    """
    target = topic_target(ctx)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        reference, confidential = service.submit_topic(db, ctx, target, body.year or today().year)
    except TopicTargetError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return HonourTopicOut(topic_id=reference.id, title=reference.title, confidential=confidential)
