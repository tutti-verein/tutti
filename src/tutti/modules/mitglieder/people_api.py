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
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext, refuse_assistant
from tutti.api.errors import refusal, refused_field
from tutti.api.models import (
    ANSWER_CONFIG,
    BlankText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    Shown,
)
from tutti.api.paging import PageOut, Paging
from tutti.clock import today
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.erasure import removable_keys
from tutti.history.service import add_correction, events_page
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
from tutti.modules.mitglieder import access_links, periods
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import (
    FEES,
    WRITE,
    ApiRegisterErasureAccess,
    ApiRegisterWriteAccess,
    account_group_ids,
    account_scope,
)
from tutti.modules.mitglieder.consent_models import ConsentOut, consents_out
from tutti.modules.mitglieder.consents import consent_rows_of
from tutti.modules.mitglieder.elsewhere import look
from tutti.modules.mitglieder.fields import sheet_values_of
from tutti.modules.mitglieder.fields_api import FieldValueOut, value_out
from tutti.modules.mitglieder.history import person_history_kind
from tutti.modules.mitglieder.photos import photo_views
from tutti.modules.mitglieder.photos_api import PhotoOut, photo_out
from tutti.modules.mitglieder.user_link import UserLinkError

router = APIRouter(prefix="/api/v1/g/{slug}/register/people", tags=["register"])


# Order choices of the list: ``people.SORTS``, each also reversed
SortKey = Literal[
    "number", "-number", "name", "-name", "city", "-city", "age", "-age", "status", "-status"
]


class ValueRefOut(ResponseModel):
    """A status or area from the value lists."""

    id: uuid.UUID = Field(description="Id of the value, see `/register/values`")
    name: str


class PersonRowOut(ResponseModel):
    """One line of the list of people."""

    id: uuid.UUID
    member_number: str
    first_name: OptionalText
    last_name: OptionalText
    name: str = Field(description="First and last name as the list shows them")
    main_status: ValueRefOut | None = Field(
        description="The first running status in the order of the status list on the day"
    )
    areas: list[ValueRefOut] = Field(description="Areas the person belongs to on the day")
    city: OptionalText
    age: int | None = Field(description="Full years on the day, `null` without a birth date")
    birthday: str | None = Field(
        description="Day and month of the birth date as `MM-DD`, only for a person who gave the "
        'consent `birthday` ("Geburtstag in Listen"), else `null` (#715)'
    )
    remark: OptionalText = Field(description="Short note shown in lists")
    has_photo: bool = Field(
        description="Whether `GET …/people/{id}/photo` answers with a picture for the caller: the "
        "photo of the card index (with the consent `photo_tutti`, or always for holders of "
        "`mitglieder.bearbeiten`) or else the profile picture of the linked login (#716)"
    )
    minor: bool = Field(description="Under 18 on the day, computed from the birth date (#716)")
    guardian_missing: bool = Field(
        description="A minor without a relation of a guardian kind, see `/register/values` (#716)"
    )


class PersonPageOut(PageOut[PersonRowOut]):
    """One page of the list of people."""

    on: date = Field(description="The day of the filters, the age and the running values")


class ContactIn(RequestModel):
    """A phone number or email address of a person."""

    kind: ContactKind
    scope: ContactScope = ContactScope.PRIVATE
    value: str = Field(max_length=255)
    remark: OptionalText = Field("", max_length=255)
    sharing: Sharing = Field(
        Sharing.INTERN, description="Up to which level it may be passed on, see `Sharing`"
    )


class RegisterContactOut(ContactIn):
    """A contact as stored; the list order is its position."""

    model_config = ANSWER_CONFIG


class PeriodOut(ResponseModel):
    """A status, area or function of a person for a time."""

    id: uuid.UUID
    value_id: uuid.UUID
    name: str
    valid_from: date | None = Field(description="`null` when nobody knows the day")
    valid_to: date | None = Field(description="`null` while it is still running")
    remark: OptionalText
    current: bool = Field(description="Holds on the day of the request")
    counts_for_honours: bool | None = Field(
        None, description="Only for statuses: whether the time counts for honours"
    )
    ended_fee_count: int | None = Field(
        None,
        description="Only for a status that means a leaving or a death, and only with "
        "`mitglieder.bearbeiten`: number of the fees that ended with it, as far as the days tell. "
        "They stay ended when the period is changed or deleted",
    )


class PersonInstrumentOut(ResponseModel):
    """An instrument a person plays."""

    id: uuid.UUID
    instrument_id: uuid.UUID
    name: str
    rank: int = Field(description="1 is the main instrument")
    valid_from: date | None
    valid_to: date | None
    remark: OptionalText
    current: bool


class ActiveYearsOut(ResponseModel):
    """The time of a person that counts for the honours (#712)."""

    since: date | None = Field(
        description="Start of the first status period that counts, `null` when none does yet"
    )
    total_days: int = Field(
        description="Days of all status periods with `counts_for_honours` up to the day `on`, "
        "overlaps counted once and gaps left out; both end days of a period count"
    )
    total_years: Decimal = Field(
        description="`total_days` divided by 365.25, rounded to one decimal"
    )
    incomplete: bool = Field(
        description="A period that counts has no start day, so the real time is longer"
    )


class LinkedUserOut(ResponseModel):
    """The login linked to a person (#713)."""

    id: uuid.UUID
    display_name: str


class AccessLinkInfoOut(ResponseModel):
    """An open access link of a person; never the token (#713)."""

    expires_at: datetime = Field(description="Until when the link works")


class RegisterPersonOut(ResponseModel):
    """The master sheet of a person."""

    id: uuid.UUID
    member_number: str
    salutation: OptionalText
    first_name: OptionalText
    last_name: OptionalText
    birth_name: OptionalText
    birth_date: date | None
    birth_place: OptionalText
    marital_status: OptionalText
    wedding_date: date | None
    occupation: OptionalText
    street: OptionalText
    postal_code: OptionalText
    city: OptionalText
    district: OptionalText
    country: OptionalText
    remark: OptionalText
    memo: str | None = Field(
        description="Long note; `null` for everyone without `mitglieder.bearbeiten`"
    )
    gema_free: bool
    no_honours: bool = Field(
        description="The person wants no further honours and never falls due for one (#1410)"
    )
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


class PersonFields(RequestModel):
    """The master data a person is created or changed with; every text is optional."""

    salutation: str = Field("", max_length=64)
    first_name: str = Field("", max_length=120)
    last_name: str = Field("", max_length=120)
    birth_name: str = Field("", max_length=120)
    birth_date: HistoricDay | None = None
    birth_place: str = Field("", max_length=120)
    marital_status: str = Field("", max_length=64)
    wedding_date: HistoricDay | None = None
    occupation: str = Field("", max_length=120)
    street: str = Field("", max_length=200)
    postal_code: str = Field("", max_length=32)
    city: str = Field("", max_length=120)
    district: str = Field("", max_length=120)
    country: str = Field("", max_length=120)
    remark: str = Field("", max_length=255)
    memo: str = Field("", max_length=service.MAX_MEMO)
    gema_free: bool = False
    no_honours: bool = Field(False, description="No further honours for this person (#1410)")


class PersonIn(PersonFields):
    """A new person; a first or last name is required."""

    member_number: str | None = Field(
        None, max_length=32, description="Free choice; the next free number when left out"
    )
    contacts: list[ContactIn] = Field(default_factory=list, max_length=service.MAX_CONTACTS)
    initial_status_id: uuid.UUID | None = Field(
        None, description="Status to start with (a status value); none when left out"
    )
    initial_status_from: HistoricDay | None = Field(
        None, description="Its start day, today when left out"
    )
    confirm_duplicate: bool = Field(
        False,
        description="Create although a person with the same name and birth date exists "
        "(otherwise 409 with the hits)",
    )


class PersonPatch(RequestModel):
    """Changes of a person; fields left out stay, `null` empties a text or date."""

    member_number: Omittable[str] = Field(None, max_length=32)
    salutation: BlankText = Field(None, max_length=64)
    first_name: BlankText = Field(None, max_length=120)
    last_name: BlankText = Field(None, max_length=120)
    birth_name: BlankText = Field(None, max_length=120)
    birth_date: HistoricDay | None = None
    birth_place: BlankText = Field(None, max_length=120)
    marital_status: BlankText = Field(None, max_length=64)
    wedding_date: HistoricDay | None = None
    occupation: BlankText = Field(None, max_length=120)
    street: BlankText = Field(None, max_length=200)
    postal_code: BlankText = Field(None, max_length=32)
    city: BlankText = Field(None, max_length=120)
    district: BlankText = Field(None, max_length=120)
    country: BlankText = Field(None, max_length=120)
    remark: BlankText = Field(None, max_length=255)
    memo: str | None = Field(None, max_length=service.MAX_MEMO)
    gema_free: Omittable[bool] = None
    no_honours: Omittable[bool] = None
    contacts: Omittable[list[ContactIn]] = Field(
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


def refuse(error: service.RegisterPersonError | UserLinkError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service, or of a link to a login that was part of the change.
    :return: The exception to raise; a 404 carries no text, a duplicate warning lists the hits.
    """
    if isinstance(error, service.RegisterPersonError) and error.duplicates:
        found = [
            {
                "id": str(person.id),
                "member_number": person.member_number,
                "name": service.display_name(person),
            }
            for person in error.duplicates
        ]
        return refusal(error.status, error, duplicates=found)
    return refusal(error.status, error)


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
    return sheets_out(db, [sheet], with_memo=with_memo, with_restricted=with_restricted)[0]


def sheets_out(
    db: Session,
    sheets: Sequence[service.PersonSheet],
    *,
    with_memo: bool,
    with_restricted: bool | None = None,
) -> list[RegisterPersonOut]:
    """Builds the answers for several sheets of one club, with as many queries as for one (#1070).

    :param db: Database session.
    :param sheets: The loaded sheets.
    :param with_memo: As in ``sheet_out``; the access links are read one by one then.
    :param with_restricted: As in ``sheet_out``.
    :return: The API models in the same order.
    """
    if not sheets:
        return []
    restricted = with_memo if with_restricted is None else with_restricted
    people = [sheet.person for sheet in sheets]
    ids = [person.id for person in people]
    user_ids = {person.user_id for person in people if person.user_id is not None}
    names = (
        dict(db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids))).all())
        if user_ids
        else {}
    )
    consents = consent_rows_of(db, ids)
    photos = photo_views(db, people, sees_all=restricted)
    fields = sheet_values_of(db, people[0].account_id, ids, include_restricted=restricted)

    ended_fees = periods.ended_fee_counts(db, ids) if with_memo else {}

    def built(sheet: service.PersonSheet) -> RegisterPersonOut:
        """Builds one answer from what is loaded.

        :param sheet: The sheet.
        :return: The API model.
        """
        person = sheet.person
        # Like the memo, the open link is for the keeper (``mitglieder.bearbeiten``), as on the
        # web page
        link = access_links.open_link(db, person) if with_memo else None
        user = (
            LinkedUserOut(id=person.user_id, display_name=names[person.user_id])
            if person.user_id in names
            else None
        )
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
            no_honours=person.no_honours,
            user_id=person.user_id,
            linked_user=user,
            access_link=AccessLinkInfoOut(expires_at=link.expires_at) if link else None,
            age=sheet.age,
            minor=sheet.minor,
            guardian_missing=sheet.guardian_missing,
            on=sheet.on,
            main_status=ref_out(sheet.main_status),
            active_years=ActiveYearsOut(
                since=sheet.active_years.since,
                total_days=sheet.active_years.total_days,
                total_years=Decimal(str(sheet.active_years.total_years)),
                incomplete=sheet.active_years.incomplete,
            ),
            contacts=[
                RegisterContactOut(
                    kind=c.kind, scope=c.scope, value=c.value, remark=c.remark, sharing=c.sharing
                )
                for c in sheet.contacts
            ],
            consents=consents_out(consents[person.id]),
            photo=photo_out(photos.get(person.id)),
            fields=[value_out(row) for row in fields[person.id]],
            statuses=[
                PeriodOut(**vars(row), ended_fee_count=ended_fees.get(row.id))
                for row in sheet.statuses
            ],
            areas=[PeriodOut(**vars(row)) for row in sheet.areas],
            functions=[PeriodOut(**vars(row)) for row in sheet.functions],
            instruments=[PersonInstrumentOut(**vars(row)) for row in sheet.instruments],
            created_at=person.created_at,
            updated_at=person.updated_at,
        )

    return [built(sheet) for sheet in sheets]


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
    paging: Paging,
    q: Annotated[
        str,
        Query(
            max_length=200,
            description="Words that all appear in a name, number, city or contact",
        ),
    ] = "",
    status_id: Annotated[
        uuid.UUID | None, Query(description="Only people with this status")
    ] = None,
    area_id: Annotated[uuid.UUID | None, Query(description="Only people in this area")] = None,
    function_id: Annotated[
        uuid.UUID | None, Query(description="Only people with this function")
    ] = None,
    instrument_id: Annotated[
        uuid.UUID | None, Query(description="Only people who play this instrument (catalog id)")
    ] = None,
    field_id: Annotated[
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
            description="The wanted value of `field_id`: text, a number, `YYYY-MM-DD`, `1`/`0` "
            "(`0` also holds for people without a value) or the name of a choice",
        ),
    ] = "",
    unguarded: Annotated[
        bool,
        Query(description="`true`: only minors without a relation of a guardian kind (#716)"),
    ] = False,
    incomplete: Annotated[
        service.Incomplete | None,
        Query(
            description="Only people who lack something (#722): `contacts` no contact value, "
            "`mandate` no mandate although they pay by direct debit (needs "
            "`mitglieder.beitraege`), `any` one of both (without that right only the contacts)"
        ),
    ] = None,
    former: Annotated[
        bool,
        Query(
            description="`true`: also people whose running status means that they left or died "
            "(`left`, `deceased`, #724); by default they are left out unless `status_id` is given"
        ),
    ] = False,
    on: Annotated[date | None, Query(description="The day of the filters, default today")] = None,
    sort: Annotated[
        SortKey, Query(description="Order of the list, `-` in front reverses it")
    ] = "number",
) -> PersonPageOut:
    """Lists the people of the club.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param paging: Wanted page.
    :param q: Search words.
    :param status_id: Status filter.
    :param area_id: Area filter.
    :param function_id: Function filter.
    :param instrument_id: Instrument filter.
    :param field_id: Custom field filter.
    :param field_value: Wanted value of that field.
    :param unguarded: Only minors without a guardian.
    :param incomplete: Only people who lack contacts or a mandate.
    :param former: Also people who left or died.
    :param on: Day of the filters.
    :param sort: Sort key.
    :return: One page with main status, areas and age on the day.
    :raises HTTPException: 422 for a value that does not fit the field, 404 for a field the caller
        may not see, 403 for the mandate without the right to the fees.
    """
    try:
        lacking = service.incomplete_filter(incomplete, sees_fees=ctx.can(FEES))
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    flt = service.PeopleFilter(
        query=q,
        status_id=status_id,
        area_id=area_id,
        function_id=function_id,
        instrument_id=instrument_id,
        field_id=field_id,
        field_value=field_value,
        unguarded=unguarded,
        incomplete=lacking,
        former=former,
        on=on,
        sort=sort,
        page=paging.page,
        per_page=paging.per_page,
    )
    try:
        result = service.list_people(db, account_scope(ctx), flt, can_edit=ctx.can(WRITE))
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    return PersonPageOut(
        **paging.of(
            result.rows,
            result.total,
            lambda row: PersonRowOut(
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
            ),
        ),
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
        service.update_person(db, ctx, person, body.model_dump(exclude_unset=True))
    except service.RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return sheet_of(ctx, db, person)


class ErasureFindingOut(ResponseModel):
    """Data of the person another module holds."""

    module: str = Field(description="Key of the module, e.g. `inventar`")
    module_name: str = Field(description="Name of the module")
    key: str = Field(
        description="Kind of the data: `loans_open`, `loans_returned`, `loans_unlinked` (only the "
        "name is the same), `helpers` (cards of the helpers) or `birthdays` (of the committee)"
    )
    label: str = Field(description="Number and kind as text, `2 offene Ausleihen`")
    count: int = Field(description="Number in all groups of the club")
    effect: str = Field(description="What happens to them, or what has to be done first")
    blocks: bool = Field(description="Whether nothing can be deleted as long as they are there")
    stays: bool = Field(
        description="A mere hint: nothing links these to the person, they are not changed"
    )
    removable: bool = Field(
        description="Whether `remove` with this `key` deletes them instead of clearing them"
    )
    details: list[str] = Field(
        description="The entries of the group of the path, at most ten; empty without the right "
        "to see them in their module"
    )


class ErasureCheckOut(ResponseModel):
    """What deleting a person or erasing their data would touch in other modules."""

    blocked: bool = Field(description="Whether something has to be settled first, else a 409")
    findings: list[ErasureFindingOut]


# What to delete altogether in other modules, for both ways the data of a person go
RemoveParam = Annotated[
    list[Annotated[str, Shown(one_of=lambda: sorted(removable_keys()))]],
    Query(
        max_length=20,
        description="Findings of `GET …/people/{person_id}/erasure` to delete instead of "
        "clearing them, by `key` (`helpers`: the whole helper card); may be repeated",
    ),
]


@router.get("/{person_id}/erasure", response_model=ErasureCheckOut)
def get_erasure_check(
    ctx: ApiRegisterErasureAccess, db: DbSession, person_id: uuid.UUID
) -> ErasureCheckOut:
    """Tells what deleting a person or erasing their data would touch in other modules (#1152).

    Changes nothing. Loans, helper cards and birthdays of all groups of the club count; whoever may
    not see them in their module gets the number only.

    :param ctx: Group context with ``mitglieder.bearbeiten`` or ``mitglieder.einrichten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The findings and whether one of them has to be settled first.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    findings = look(db, ctx, person)
    return ErasureCheckOut(
        blocked=any(each.found.blocks for each in findings),
        findings=[
            ErasureFindingOut(
                module=each.module,
                module_name=each.module_name,
                key=each.found.key,
                label=each.label,
                count=each.found.count,
                effect=each.found.effect,
                blocks=each.found.blocks,
                stays=each.found.stays,
                removable=bool(each.found.removal),
                details=list(each.found.details),
            )
            for each in findings
        ],
    )


@router.delete("/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    remove: RemoveParam = [],  # noqa: B006 - FastAPI copies the default
) -> Response:
    """Deletes a person with contacts, periods, instruments, photo and custom field values.

    What other modules hold is cleared with it, see ``GET …/people/{person_id}/erasure`` (#1152).

    :param request: Current request, its app holds the settings.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param remove: What to delete altogether in other modules.
    :return: Empty answer.
    :raises HTTPException: 403 through the MCP server (#1078), 404 for an unknown person, 409
        while the person still has something on loan, 422 for an unknown key in ``remove``.
    """
    refuse_assistant(ctx, _("Das Löschen einer Person"))
    try:
        service.delete_person(
            db,
            ctx,
            service.find_person(db, account_scope(ctx), person_id),
            request.app.state.settings,
            remove,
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
    paging: Paging,
    person_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
) -> EventPageOut:
    """Returns the history ("Verlauf") of a person, newest first.

    :param ctx: Group context; needs the permission of the history kind (``mitglieder.bearbeiten``).
    :param db: Database session.
    :param paging: Wanted page.
    :param person_id: Id of the person.
    :param event: Only this event.
    :return: The page, with the events of every group of the club.
    :raises HTTPException: 404 for a person of another club, 403 without the permission.
    """
    kind = person_history_kind(ctx)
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
        page=paging.page,
        page_size=paging.per_page,
        group_ids=account_group_ids(db, account_scope(ctx)),
    )
    return event_page_out(page_data, paging, kind, may_see_recipients(ctx, kind))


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
    kind = person_history_kind(ctx, write=True)
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise refuse(error) from error
    note = data.note.strip()
    if not note:
        raise refused_field("note", _("Bitte eine Notiz angeben."))
    entry = add_correction(db, ctx, kind, person.id, note)
    db.commit()
    return event_out(kind, entry, may_see_recipients(ctx, kind))
