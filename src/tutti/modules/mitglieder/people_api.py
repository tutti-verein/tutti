# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the people of the card index below ``/api/v1/g/{slug}/register/people`` (#711).

List with search, filters on a day and sorting, the master sheet, create, change and delete. The
card index belongs to the club (every group of the account with the module on sees the same
people). Reading needs ``mitglieder.lesen`` (checked by the registry for the whole router);
creating, changing and deleting need ``mitglieder.bearbeiten``. The memo is part of the sheet
only for those who may edit: for a reader the field is ``null``. A person of another club
answers 404 like an unknown one, a taken member number or a possible duplicate answers 409
(the duplicate with the hits in ``detail.duplicates``), bad input 422.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.history.service import add_correction, events_page, history_kind_for
from tutti.history.views import (
    CorrectionInput,
    EventOut,
    EventPageOut,
    event_out,
    event_page_out,
    may_see_recipients,
)
from tutti.i18n import _
from tutti.models import ContactKind, ContactScope, RegisterPerson, Sharing, User
from tutti.modules.mitglieder import access_links
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import (
    WRITE,
    ApiRegisterWriteAccess,
    account_group_ids,
    account_scope,
)
from tutti.modules.mitglieder.consent_models import ConsentOut, consents_out
from tutti.modules.mitglieder.consents import consent_rows
from tutti.modules.mitglieder.fields import sheet_values
from tutti.modules.mitglieder.fields_api import FieldValueOut, value_out
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.photos import photo_view
from tutti.modules.mitglieder.photos_api import PhotoOut, photo_out

router = APIRouter(prefix="/api/v1/g/{slug}/register/people", tags=["register"])


class ValueRefOut(BaseModel):
    """A status or area from the value lists."""

    id: uuid.UUID = Field(description="Id of the value, see `/register/values`")
    name: str


class PersonRowOut(BaseModel):
    """One line of the list of people."""

    id: uuid.UUID
    member_number: str
    first_name: str
    last_name: str
    name: str = Field(description="First and last name as the list shows them")
    main_status: ValueRefOut | None = Field(
        description="The first running status in the order of the status list on the day"
    )
    areas: list[ValueRefOut] = Field(description="Areas the person belongs to on the day")
    city: str
    age: int | None = Field(description="Full years on the day, `null` without a birth date")
    birthday: str | None = Field(
        description="Day and month of the birth date as `MM-DD`, only for a person who gave the "
        'consent `birthday` ("Geburtstag in Listen"), else `null` (#715)'
    )
    remark: str = Field(description="Short note shown in lists")
    has_photo: bool = Field(
        description="Whether `GET …/people/{id}/photo` answers with a picture for the caller: the "
        "photo of the card index (with the consent `photo_tutti`, or always for holders of "
        "`mitglieder.bearbeiten`) or else the profile picture of the linked login (#716)"
    )
    minor: bool = Field(description="Under 18 on the day, computed from the birth date (#716)")
    guardian_missing: bool = Field(
        description="A minor without a relation of a guardian kind, see `/register/values` (#716)"
    )


class PersonPageOut(BaseModel):
    """One page of the list of people."""

    people: list[PersonRowOut]
    total: int = Field(description="Number of people matching the filters")
    page: int
    per_page: int
    on: date = Field(description="The day of the filters, the age and the running values")


class ContactIn(BaseModel):
    """A phone number or email address of a person."""

    kind: ContactKind
    scope: ContactScope = ContactScope.PRIVATE
    value: str = Field(max_length=255)
    remark: str = Field("", max_length=255)
    sharing: Sharing = Field(
        Sharing.INTERN, description="Up to which level it may be passed on, see `Sharing`"
    )


class RegisterContactOut(ContactIn):
    """A contact as stored; the list order is its position."""


class PeriodOut(BaseModel):
    """A status, area or function of a person for a time."""

    id: uuid.UUID
    value_id: uuid.UUID
    name: str
    valid_from: date
    valid_to: date | None = Field(description="`null` while it is still running")
    remark: str
    current: bool = Field(description="Holds on the day of the request")
    counts_for_honours: bool | None = Field(
        None, description="Only for statuses: whether the time counts for honours"
    )


class PersonInstrumentOut(BaseModel):
    """An instrument a person plays."""

    id: uuid.UUID
    instrument_id: uuid.UUID
    name: str
    rank: int = Field(description="1 is the main instrument")
    valid_from: date | None
    valid_to: date | None
    remark: str
    current: bool


class ActiveYearsOut(BaseModel):
    """The time of a person that counts for the honours (#712)."""

    since: date | None = Field(
        description="Start of the first status period that counts, `null` when none does yet"
    )
    total_days: int = Field(
        description="Days of all status periods with `counts_for_honours` up to the day `on`, "
        "overlaps counted once and gaps left out; both end days of a period count"
    )
    total_years: float = Field(description="`total_days` divided by 365.25, rounded to one decimal")


class LinkedUserOut(BaseModel):
    """The login linked to a person (#713)."""

    id: uuid.UUID
    display_name: str


class AccessLinkInfoOut(BaseModel):
    """An open access link of a person; never the token (#713)."""

    expires_at: datetime = Field(description="Until when the link works")


class RegisterPersonOut(BaseModel):
    """The master sheet of a person."""

    id: uuid.UUID
    member_number: str
    salutation: str
    first_name: str
    last_name: str
    birth_name: str
    birth_date: date | None
    birth_place: str
    marital_status: str
    wedding_date: date | None
    occupation: str
    street: str
    postal_code: str
    city: str
    district: str
    country: str
    remark: str
    memo: str | None = Field(
        description="Long note; `null` for everyone without `mitglieder.bearbeiten`"
    )
    gema_free: bool
    user_id: uuid.UUID | None = Field(description="Login of the person, if there is one")
    linked_user: LinkedUserOut | None = Field(
        description="The linked login with its name, `null` without one"
    )
    access_link: AccessLinkInfoOut | None = Field(
        description="The open access link, `null` without one or without the right to edit; the "
        "token is never shown except once when it is created"
    )
    age: int | None = Field(description="Full years on the day `on`")
    minor: bool = Field(description="Under 18 on the day `on`, computed from the birth date (#716)")
    guardian_missing: bool = Field(
        description="A minor without a relation of a guardian kind (#716); the relations are "
        "`GET …/people/{id}/relations`"
    )
    on: date = Field(description="The day `current` and `age` refer to")
    main_status: ValueRefOut | None
    active_years: ActiveYearsOut = Field(
        description="Time that counts for the honours up to the day `on`"
    )
    contacts: list[RegisterContactOut]
    consents: list[ConsentOut] = Field(
        description="The four consents of the person with date and author (#715)"
    )
    photo: PhotoOut | None = Field(
        description="The photo the caller gets, `null` without one (#716); the picture itself is "
        "`GET …/people/{id}/photo`"
    )
    fields: list[FieldValueOut] = Field(
        description="The custom fields the caller may see with the person's values (#716); fields "
        "with the visibility `bearbeiten` only for holders of `mitglieder.bearbeiten`"
    )
    statuses: list[PeriodOut] = Field(description="All statuses, newest start first")
    areas: list[PeriodOut] = Field(description="All areas, newest start first")
    functions: list[PeriodOut] = Field(description="All functions, newest start first")
    instruments: list[PersonInstrumentOut]
    created_at: datetime
    updated_at: datetime


class PersonFields(BaseModel):
    """The master data a person is created or changed with; every text is optional."""

    salutation: str = Field("", max_length=64)
    first_name: str = Field("", max_length=120)
    last_name: str = Field("", max_length=120)
    birth_name: str = Field("", max_length=120)
    birth_date: date | None = None
    birth_place: str = Field("", max_length=120)
    marital_status: str = Field("", max_length=64)
    wedding_date: date | None = None
    occupation: str = Field("", max_length=120)
    street: str = Field("", max_length=200)
    postal_code: str = Field("", max_length=32)
    city: str = Field("", max_length=120)
    district: str = Field("", max_length=120)
    country: str = Field("", max_length=120)
    remark: str = Field("", max_length=255)
    memo: str = Field("", max_length=service.MAX_MEMO)
    gema_free: bool = False


class PersonIn(PersonFields):
    """A new person; a first or last name is required."""

    member_number: str | None = Field(
        None, max_length=32, description="Free choice; the next free number when left out"
    )
    contacts: list[ContactIn] = Field(default_factory=list, max_length=service.MAX_CONTACTS)
    initial_status_id: uuid.UUID | None = Field(
        None, description="Status to start with (a status value); none when left out"
    )
    initial_status_from: date | None = Field(None, description="Its start day, today when left out")
    confirm_duplicate: bool = Field(
        False,
        description="Create although a person with the same name and birth date exists "
        "(otherwise 409 with the hits)",
    )


class PersonPatch(BaseModel):
    """Changes of a person; fields left out stay, `null` empties a text or date."""

    member_number: str | None = Field(None, max_length=32)
    salutation: str | None = Field(None, max_length=64)
    first_name: str | None = Field(None, max_length=120)
    last_name: str | None = Field(None, max_length=120)
    birth_name: str | None = Field(None, max_length=120)
    birth_date: date | None = None
    birth_place: str | None = Field(None, max_length=120)
    marital_status: str | None = Field(None, max_length=64)
    wedding_date: date | None = None
    occupation: str | None = Field(None, max_length=120)
    street: str | None = Field(None, max_length=200)
    postal_code: str | None = Field(None, max_length=32)
    city: str | None = Field(None, max_length=120)
    district: str | None = Field(None, max_length=120)
    country: str | None = Field(None, max_length=120)
    remark: str | None = Field(None, max_length=255)
    memo: str | None = Field(None, max_length=service.MAX_MEMO)
    gema_free: bool | None = None
    contacts: list[ContactIn] | None = Field(
        None,
        max_length=service.MAX_CONTACTS,
        description="Replaces all contacts of the person; the order is kept",
    )


def ref_out(ref: service.ValueRef | None) -> ValueRefOut | None:
    """Builds the answer for a value reference.

    :param ref: The reference or ``None``.
    :return: The API model or ``None``.
    """
    return None if ref is None else ValueRefOut(id=ref.id, name=ref.name)


def refuse(error: service.RegisterPersonError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text, a duplicate warning lists the hits.
    """
    if error.duplicates:
        detail: Any = {
            "message": str(error),
            "duplicates": [
                {
                    "id": str(person.id),
                    "member_number": person.member_number,
                    "name": service.display_name(person),
                }
                for person in error.duplicates
            ],
        }
        return HTTPException(error.status, detail)
    return HTTPException(error.status, str(error) or None)


def sheet_out(
    db: Session,
    sheet: service.PersonSheet,
    *,
    with_memo: bool,
    with_restricted: bool | None = None,
) -> RegisterPersonOut:
    """Builds the answer for a master sheet.

    :param db: Database session, for the linked login and the access link.
    :param sheet: The loaded sheet.
    :param with_memo: Whether the caller may write (``mitglieder.bearbeiten``): only then the memo
        and the open access link are filled.
    :param with_restricted: Whether the custom fields with the visibility ``bearbeiten`` and the
        photo of people who have not shared it are shown; ``None`` follows ``with_memo``. The
        sync (#726) passes the right to edit here and never the memo.
    :return: The API model; memo and access link are ``null`` without the right.
    """
    person = sheet.person
    user = db.get(User, person.user_id) if person.user_id else None
    # Like the memo, the open link is for the keeper (``mitglieder.bearbeiten``), as on the web page
    link = access_links.open_link(db, person) if with_memo else None
    restricted = with_memo if with_restricted is None else with_restricted
    return RegisterPersonOut(
        id=person.id,
        member_number=person.member_number,
        salutation=person.salutation,
        first_name=person.first_name,
        last_name=person.last_name,
        birth_name=person.birth_name,
        birth_date=person.birth_date,
        birth_place=person.birth_place,
        marital_status=person.marital_status,
        wedding_date=person.wedding_date,
        occupation=person.occupation,
        street=person.street,
        postal_code=person.postal_code,
        city=person.city,
        district=person.district,
        country=person.country,
        remark=person.remark,
        memo=person.memo if with_memo else None,
        gema_free=person.gema_free,
        user_id=person.user_id,
        linked_user=LinkedUserOut(id=user.id, display_name=user.display_name) if user else None,
        access_link=AccessLinkInfoOut(expires_at=link.expires_at) if link else None,
        age=sheet.age,
        minor=sheet.minor,
        guardian_missing=sheet.guardian_missing,
        on=sheet.on,
        main_status=ref_out(sheet.main_status),
        active_years=ActiveYearsOut(
            since=sheet.active_years.since,
            total_days=sheet.active_years.total_days,
            total_years=sheet.active_years.total_years,
        ),
        contacts=[
            RegisterContactOut(
                kind=c.kind, scope=c.scope, value=c.value, remark=c.remark, sharing=c.sharing
            )
            for c in sheet.contacts
        ],
        consents=consents_out(consent_rows(db, person)),
        photo=photo_out(photo_view(db, person, sees_all=restricted, user=user)),
        fields=[value_out(row) for row in sheet_values(db, person, include_restricted=restricted)],
        statuses=[PeriodOut(**vars(row)) for row in sheet.statuses],
        areas=[PeriodOut(**vars(row)) for row in sheet.areas],
        functions=[PeriodOut(**vars(row)) for row in sheet.functions],
        instruments=[PersonInstrumentOut(**vars(row)) for row in sheet.instruments],
        created_at=person.created_at,
        updated_at=person.updated_at,
    )


def sheet_of(ctx: GroupContext, db: DbSession, person: RegisterPerson) -> RegisterPersonOut:
    """Loads and builds the sheet of a stored person for the caller.

    :param ctx: Group context.
    :param db: Database session.
    :param person: The person.
    :return: The API model.
    """
    return sheet_out(
        db, service.person_sheet(db, person.account_id, person.id), with_memo=ctx.can(WRITE)
    )


@router.get("", response_model=PersonPageOut)
def get_people(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[
        str,
        Query(
            max_length=200,
            description="Words that all appear in a name, number, city or contact",
        ),
    ] = "",
    status_id: Annotated[
        uuid.UUID | None, Query(alias="status", description="Only people with this status")
    ] = None,
    area: Annotated[uuid.UUID | None, Query(description="Only people in this area")] = None,
    function: Annotated[
        uuid.UUID | None, Query(description="Only people with this function")
    ] = None,
    instrument: Annotated[
        uuid.UUID | None, Query(description="Only people who play this instrument (catalog id)")
    ] = None,
    field: Annotated[
        uuid.UUID | None,
        Query(
            description="Only people whose custom field (id from `/register/fields`) equals "
            "`field_value`; a field the caller may not see answers 404 (#716)"
        ),
    ] = None,
    field_value: Annotated[
        str,
        Query(
            max_length=500,
            description="The wanted value of `field`: text, a number, `YYYY-MM-DD`, `1`/`0` "
            "(`0` also holds for people without a value) or the name of a choice",
        ),
    ] = "",
    unguarded: Annotated[
        bool,
        Query(description="`true`: only minors without a relation of a guardian kind (#716)"),
    ] = False,
    former: Annotated[
        bool,
        Query(
            description='`true`: also people whose running status is "Ausgetreten" or '
            '"Verstorben" (#724); by default they are left out unless `status_id` is given'
        ),
    ] = False,
    on: Annotated[date | None, Query(description="The day of the filters, default today")] = None,
    sort: Annotated[
        str, Query(description="`number`, `name`, `city`, `age` or `status`, `-` in front reverses")
    ] = "number",
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(description="10, 25, 50 or 100")] = 25,
) -> PersonPageOut:
    """Lists the people of the club.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param q: Search words.
    :param status_id: Status filter.
    :param area: Area filter.
    :param function: Function filter.
    :param instrument: Instrument filter.
    :param field: Custom field filter.
    :param field_value: Wanted value of that field.
    :param unguarded: Only minors without a guardian.
    :param former: Also people who left or died.
    :param on: Day of the filters.
    :param sort: Sort key.
    :param page: Page from 1.
    :param per_page: Page size.
    :return: One page with main status, areas and age on the day.
    :raises HTTPException: 422 for an unknown sort key or page size or a value that does not fit
        the field, 404 for a field the caller may not see.
    """
    flt = service.PeopleFilter(
        query=q,
        status_id=status_id,
        area_id=area,
        function_id=function,
        instrument_id=instrument,
        field_id=field,
        field_value=field_value,
        unguarded=unguarded,
        former=former,
        on=on,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    try:
        result = service.list_people(db, account_scope(ctx), flt, can_edit=ctx.can(WRITE))
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    return PersonPageOut(
        people=[
            PersonRowOut(
                id=row.person.id,
                member_number=row.person.member_number,
                first_name=row.person.first_name,
                last_name=row.person.last_name,
                name=service.display_name(row.person),
                main_status=ref_out(row.main_status),
                areas=[ValueRefOut(id=a.id, name=a.name) for a in row.areas],
                city=row.person.city,
                age=row.age,
                birthday=row.birthday.strftime("%m-%d") if row.birthday else None,
                remark=row.person.remark,
                has_photo=row.photo is not None,
                minor=row.minor,
                guardian_missing=row.guardian_missing,
            )
            for row in result.rows
        ],
        total=result.total,
        page=result.page,
        per_page=result.per_page,
        on=result.on,
    )


@router.post("", response_model=RegisterPersonOut, status_code=status.HTTP_201_CREATED)
def post_person(ctx: ApiRegisterWriteAccess, db: DbSession, body: PersonIn) -> RegisterPersonOut:
    """Creates a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: Master data, contacts and an optional first status.
    :return: The sheet of the new person.
    :raises HTTPException: 409 for a taken number or an unconfirmed duplicate, 422 for bad input
        or a missing name, 404 for a status of another club.
    """
    values = body.model_dump(include=set(PersonFields.model_fields))
    try:
        person = service.create_person(
            db,
            ctx,
            values,
            member_number=body.member_number,
            contacts=[c.model_dump() for c in body.contacts],
            initial_status_id=body.initial_status_id,
            initial_status_from=body.initial_status_from,
            confirm_duplicate=body.confirm_duplicate,
        )
    except service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return sheet_of(ctx, db, person)


@router.get("/{person_id}", response_model=RegisterPersonOut)
def get_person(
    ctx: ApiGroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    on: Annotated[date | None, Query(description="The day of `current` and `age`")] = None,
) -> RegisterPersonOut:
    """Reads the master sheet of a person.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :param on: The day, today when left out.
    :return: The sheet; the memo only with ``mitglieder.bearbeiten``.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        sheet = service.person_sheet(db, account_scope(ctx), person_id, on or today())
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    return sheet_out(db, sheet, with_memo=ctx.can(WRITE))


@router.patch("/{person_id}", response_model=RegisterPersonOut)
def patch_person(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: PersonPatch
) -> RegisterPersonOut:
    """Changes master data, member number or contacts of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The fields to change.
    :return: The sheet.
    :raises HTTPException: 404 for an unknown person, 409 for a taken number, 422 for bad input.
    """
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
        changes = body.model_dump(exclude_unset=True)
        if changes.get("member_number", "x") is None:
            raise service.RegisterPersonError(_("Die Mitgliedsnummer darf nicht leer sein."), 422)
        if "contacts" in changes and changes["contacts"] is None:
            changes["contacts"] = []
        service.update_person(db, ctx, person, changes)
    except service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return sheet_of(ctx, db, person)


@router.delete("/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    request: Request, ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Deletes a person with contacts, periods, instruments, photo and custom field values.

    :param request: Current request, its app holds the settings.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person, 409 while other modules point at it.
    """
    try:
        service.delete_person(
            db,
            ctx,
            service.find_person(db, account_scope(ctx), person_id),
            request.app.state.settings,
        )
    except service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{person_id}/events", response_model=EventPageOut)
def get_person_events(
    ctx: ApiGroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> EventPageOut:
    """Returns the history ("Verlauf") of a person, newest first.

    :param ctx: Group context; needs the permission of the history kind (``mitglieder.bearbeiten``).
    :param db: Database session.
    :param person_id: Id of the person.
    :param event: Only this event.
    :param page: Page from 1; beyond the last the last is returned.
    :return: The page, with the events of every group of the club.
    :raises HTTPException: 404 for a person of another club, 403 without the permission.
    """
    kind = history_kind_for(ctx, PERSON_KIND)
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    page_data = events_page(
        db,
        ctx.group.id,
        kind.key,
        person.id,
        event=event,
        page=page,
        group_ids=account_group_ids(db, account_scope(ctx)),
    )
    return event_page_out(page_data, kind, may_see_recipients(ctx, kind))


@router.post("/{person_id}/events", status_code=status.HTTP_201_CREATED)
def add_person_correction(
    ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID, data: CorrectionInput
) -> EventOut:
    """Adds a correction to the history of a person; earlier events stay unchanged.

    :param ctx: Group context; needs the permission of the history kind (``mitglieder.bearbeiten``).
    :param db: Database session.
    :param person_id: Id of the person.
    :param data: Text of the correction.
    :return: The new event.
    :raises HTTPException: 404 for a person of another club, 403 without the permission, 422 for a
        blank note.
    """
    kind = history_kind_for(ctx, PERSON_KIND, write=True)
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    note = data.note.strip()
    if not note:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _("Bitte eine Notiz angeben."))
    entry = add_correction(db, ctx, kind, person.id, note)
    db.commit()
    return event_out(kind, entry, may_see_recipients(ctx, kind))
