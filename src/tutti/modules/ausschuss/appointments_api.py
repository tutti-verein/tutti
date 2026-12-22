# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for appointments, invitations and birthdays of the committee (#596).

Below ``/api/v1/g/{slug}/committee``: ``GET|POST /appointments``,
``PATCH|DELETE /appointments/{appointment_id}``, ``GET|POST /birthdays`` and
``PATCH|DELETE /birthdays/{birthday_id}``. Reading needs the read permission of
the module (checked by the registry), writing ``ausschuss.schreiben`` (403 without). An object of
another group answers 404, a value that breaks a rule 422 with a German message. The project of
an appointment is named only to callers who may read the organisation; linking one needs that
right too. Appointments and birthdays have no ``version``: the last change wins.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    Serenade,
)
from tutti.modules.ausschuss.access import ApiCommitteeWriteAccess
from tutti.modules.ausschuss.api import unprocessable
from tutti.modules.ausschuss.appointments import (
    AppointmentValues,
    can_see_projects,
    create_appointment,
    delete_appointment,
    hints_by_appointment,
    list_appointments,
    project_names,
    update_appointment,
    values_from,
)
from tutti.modules.ausschuss.birthdays import (
    BirthdayValues,
    create_birthday,
    delete_birthday,
    list_birthdays,
    update_birthday,
)
from tutti.modules.ausschuss.birthdays import values_from as birthday_values_from
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.loading import appointment_in_group, birthday_in_group
from tutti.modules.ausschuss.register_birthdays import (
    REGISTER_AHEAD_DAYS,
    REGISTER_READ,
    register_birthdays,
    take_register_birthday,
)

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers ---------------------------------------------------------------------------------


def hhmm(value: time | str | None) -> str | None:
    """Writes a time of day as ``HH:MM``.

    :param value: A time, the text of one (``HH:MM:SS``), or none.
    :return: The text, ``None`` without a time.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value[:5]
    return value.strftime("%H:%M")


class BlockAppointmentOut(BaseModel):
    """An appointment or invitation as a block of a meeting shows it (also in closed minutes)."""

    id: uuid.UUID
    title: str
    host: str | None
    location: str | None
    starts_on: date
    ends_on: date | None
    starts_at: str | None = Field(description="Time of day `HH:MM`")
    ends_at: str | None = Field(description="Time of day `HH:MM`")
    meeting_point: str | None
    meeting_at: str | None = Field(description="Time of day `HH:MM`")
    origin: str = Field(description="`own` or `invitation`")
    status: str = Field(description="`open`, `polling`, `accepted`, `declined` or `cancelled`")
    reply_sent: bool | None
    terms: str | None


class BlockBirthdayOut(BaseModel):
    """A birthday as a block of a meeting shows it (also in closed minutes)."""

    id: uuid.UUID
    name: str
    day: date
    age: int | None
    member_kind: str | None = Field(description="`active`, `supporting` or `honorary`")
    gift_amount: str | None = Field(description="Euros, e.g. `30.00`")
    serenade: str | None = Field(description="`wanted`, `unwanted` or `unknown`")
    visitors: str | None
    done: bool | None


def block_appointment_out(entry: dict[str, Any]) -> BlockAppointmentOut:
    """Converts an entry of a block (snapshot layout) into the answer.

    :param entry: Entry as ``snapshot.appointment_entry`` writes it.
    :return: The answer, with times as ``HH:MM``.
    """
    data = dict(entry)
    for key in ("starts_at", "ends_at", "meeting_at"):
        data[key] = hhmm(data.get(key))
    return BlockAppointmentOut.model_validate(data)


def block_birthday_out(entry: dict[str, Any]) -> BlockBirthdayOut:
    """Converts an entry of a block (snapshot layout) into the answer.

    :param entry: Entry as ``snapshot.birthday_entry`` writes it.
    :return: The answer.
    """
    return BlockBirthdayOut.model_validate(entry)


class CommitteeProjectOut(BaseModel):
    """The project of the organisation an appointment belongs to."""

    id: uuid.UUID
    name: str


class CommitteeAppointmentHintOut(BaseModel):
    """A note that this date collides with or lies close to another one."""

    kind: str = Field(
        description="`overlap` (same day, times cross or are unknown) or `same_weekend`"
    )
    appointment_id: uuid.UUID = Field(description="The other date")
    title: str = Field(description="Title of the other date")


class CommitteeAppointmentOut(BaseModel):
    """An appointment or invitation."""

    id: uuid.UUID
    title: str
    host: str | None
    location: str | None
    starts_on: date
    ends_on: date | None = Field(description="Last day of a date over several days")
    starts_at: str | None = Field(description="Time of day `HH:MM`")
    ends_at: str | None = Field(description="Time of day `HH:MM`")
    meeting_point: str | None = Field(description="Where the group meets before leaving")
    meeting_at: str | None = Field(description="When the group meets or leaves, `HH:MM`")
    origin: str = Field(description="`own` or `invitation`")
    status: str = Field(description="`open`, `polling`, `accepted`, `declined` or `cancelled`")
    reply_sent: bool = Field(description="Whether the answer to the invitation was sent")
    terms: str | None = Field(description="Conditions: fee, discount, return visit (Markdown)")
    note: str | None = Field(description="Markdown")
    project: CommitteeProjectOut | None = Field(
        description="Project of the organisation; `null` without one, and for callers who may "
        "not read the organisation"
    )
    hints: list[CommitteeAppointmentHintOut] = Field(
        description="Collisions with the other dates of this answer"
    )
    created_at: datetime
    updated_at: datetime


class CommitteeBirthdayOut(BaseModel):
    """A birthday."""

    id: uuid.UUID
    name: str
    day: date
    age: int | None = Field(description="Age that is turned")
    member_kind: str | None = Field(description="`active`, `supporting` or `honorary`")
    gift_amount: str | None = Field(description="Euros, e.g. `30.00`")
    serenade: str = Field(description="`wanted`, `unwanted` or `unknown`")
    visitors: str | None = Field(description="Who goes there")
    done: bool
    created_at: datetime
    updated_at: datetime


class RegisterBirthdayOut(BaseModel):
    """A round birthday of the member records that the committee may take over (#721)."""

    person_id: uuid.UUID = Field(description="Id of the record in the member records")
    name: str
    day: date = Field(description="The birthday in the year it falls on")
    age: int = Field(description="Age that is turned")
    member_kind: str = Field(description="`active`, `supporting` or `honorary`")
    taken: bool = Field(description="Whether the committee has an entry with this name and day")


class RegisterBirthdayTake(BaseModel):
    """The round birthday to take over from the member records."""

    person_id: uuid.UUID = Field(description="Id of the record, from `GET …/birthdays/register`")
    day: date = Field(description="The day of the birthday, as the list shows it")


def appointments_out(
    db: Session, ctx: ApiGroupAccess, appointments: list[CommitteeAppointment]
) -> list[CommitteeAppointmentOut]:
    """Converts appointments, with the names of their projects and the hints among them.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param appointments: The appointments, in the order to answer.
    :return: The answers.
    """
    visible = can_see_projects(ctx)
    names = project_names(db, ctx.group, appointments, visible)
    hints = hints_by_appointment(appointments)
    answers = []
    for appointment in appointments:
        name = names.get(appointment.link_id) if appointment.link_id else None
        answers.append(
            CommitteeAppointmentOut(
                id=appointment.id,
                title=appointment.title,
                host=appointment.host,
                location=appointment.location,
                starts_on=appointment.starts_on,
                ends_on=appointment.ends_on,
                starts_at=hhmm(appointment.starts_at),
                ends_at=hhmm(appointment.ends_at),
                meeting_point=appointment.meeting_point,
                meeting_at=hhmm(appointment.meeting_at),
                origin=appointment.origin,
                status=appointment.status,
                reply_sent=appointment.reply_sent,
                terms=appointment.terms,
                note=appointment.note,
                project=(
                    CommitteeProjectOut(id=appointment.link_id, name=name)
                    if name is not None and appointment.link_id
                    else None
                ),
                hints=[
                    CommitteeAppointmentHintOut(
                        kind=hint.kind,
                        appointment_id=other.id,
                        title=other.title,
                    )
                    for hint in hints.get(appointment.id, [])
                    for other in [hint.second if hint.first.id == appointment.id else hint.first]
                ],
                created_at=appointment.created_at,
                updated_at=appointment.updated_at,
            )
        )
    return answers


def birthday_out(birthday: CommitteeBirthday) -> CommitteeBirthdayOut:
    """Converts a birthday.

    :param birthday: The birthday.
    :return: The answer.
    """
    return CommitteeBirthdayOut(
        id=birthday.id,
        name=birthday.name,
        day=birthday.day,
        age=birthday.age,
        member_kind=birthday.member_kind,
        gift_amount=None if birthday.gift_amount is None else f"{birthday.gift_amount:.2f}",
        serenade=birthday.serenade,
        visitors=birthday.visitors,
        done=birthday.done,
        created_at=birthday.created_at,
        updated_at=birthday.updated_at,
    )


# --- Inputs ----------------------------------------------------------------------------------


class CommitteeAppointmentInput(BaseModel):
    """A new appointment or invitation."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    starts_on: date
    ends_on: date | None = Field(None, description="Last day of a date over several days")
    starts_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    ends_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    host: str | None = Field(None, max_length=MAX_NAME)
    location: str | None = Field(None, max_length=MAX_NAME)
    meeting_point: str | None = Field(None, max_length=MAX_NAME)
    meeting_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    origin: AppointmentOrigin = Field(
        AppointmentOrigin.OWN, description="`own` or `invitation`; cannot change later"
    )
    status: AppointmentStatus | None = Field(
        None,
        description="Default: `accepted` for an own date, `open` for an invitation. An own "
        "date is `accepted` or `cancelled`",
    )
    reply_sent: bool = Field(False, description="Only for an accepted or declined invitation")
    terms: str | None = Field(None, max_length=MAX_TEXT)
    note: str | None = Field(None, max_length=MAX_TEXT)
    project_id: uuid.UUID | None = Field(
        None, description="Project of the organisation; needs `organisation.lesen`"
    )


class CommitteeAppointmentPatch(BaseModel):
    """Changes to an appointment; only the fields sent change."""

    title: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    starts_on: date | None = None
    ends_on: date | None = None
    starts_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    ends_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    host: str | None = Field(None, max_length=MAX_NAME)
    location: str | None = Field(None, max_length=MAX_NAME)
    meeting_point: str | None = Field(None, max_length=MAX_NAME)
    meeting_at: time | None = Field(None, description="`HH:MM`, on a quarter of an hour")
    status: AppointmentStatus | None = Field(
        None, description="A change of the status resets `reply_sent` unless that is sent too"
    )
    reply_sent: bool | None = None
    terms: str | None = Field(None, max_length=MAX_TEXT)
    note: str | None = Field(None, max_length=MAX_TEXT)
    project_id: uuid.UUID | None = Field(
        None, description="`null` removes the project; needs `organisation.lesen` to set one"
    )


class CommitteeBirthdayInput(BaseModel):
    """A new birthday."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    day: date
    age: int | None = Field(None, ge=0, le=150)
    member_kind: str | None = Field(None, description="`active`, `supporting` or `honorary`")
    gift_amount: Decimal | None = Field(None, ge=0, description="Euros")
    serenade: Serenade = Serenade.UNKNOWN
    visitors: str | None = Field(None, max_length=MAX_TEXT)
    done: bool = False


class CommitteeBirthdayPatch(BaseModel):
    """Changes to a birthday; only the fields sent change."""

    name: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    day: date | None = None
    age: int | None = Field(None, ge=0, le=150)
    member_kind: str | None = Field(None, description="`active`, `supporting` or `honorary`")
    gift_amount: Decimal | None = Field(None, ge=0, description="Euros")
    serenade: Serenade | None = None
    visitors: str | None = Field(None, max_length=MAX_TEXT)
    done: bool | None = None


# --- Loading ---------------------------------------------------------------------------------


def get_appointment(
    appointment_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> CommitteeAppointment:
    """Loads the appointment of the path from the group.

    :param appointment_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The appointment.
    :raises HTTPException: 404 for an appointment of another group.
    """
    try:
        return appointment_in_group(db, ctx.group, appointment_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_birthday(birthday_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeBirthday:
    """Loads the birthday of the path from the group.

    :param birthday_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The birthday.
    :raises HTTPException: 404 for a birthday of another group.
    """
    try:
        return birthday_in_group(db, ctx.group, birthday_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


AppointmentByPath = Annotated[CommitteeAppointment, Depends(get_appointment)]
BirthdayByPath = Annotated[CommitteeBirthday, Depends(get_birthday)]


def _no_nulls(sent: dict[str, Any], nullable: frozenset[str]) -> None:
    """Refuses ``null`` for a field that cannot be empty.

    :param sent: The fields sent.
    :param nullable: Fields that may be emptied.
    :raises HTTPException: 422 naming the fields.
    """
    empty = sorted(key for key, value in sent.items() if value is None and key not in nullable)
    if empty:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Diese Felder dürfen nicht leer sein: {fields}.").format(fields=", ".join(empty)),
        )


# --- Appointments ----------------------------------------------------------------------------


@router.get("/appointments")
def list_appointments_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    status_filter: Annotated[
        AppointmentStatus | None, Query(alias="status", description="Only this status")
    ] = None,
    first: Annotated[
        date | None,
        Query(alias="from", description="Only dates that last until this day or later"),
    ] = None,
    last: Annotated[
        date | None, Query(alias="to", description="Only dates that start on this day or earlier")
    ] = None,
) -> list[CommitteeAppointmentOut]:
    """Lists the appointments and invitations by first day.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param status_filter: Only this status (query parameter ``status``).
    :param first: Only dates reaching this day (query parameter ``from``).
    :param last: Only dates starting by this day (query parameter ``to``).
    :return: The appointments in order of their first day and time; ``hints`` compare them with
        each other.
    """
    found = list_appointments(db, ctx.group, status=status_filter, first=first, last=last)
    return appointments_out(db, ctx, found)


@router.post("/appointments", status_code=status.HTTP_201_CREATED)
def create_appointment_api(
    body: CommitteeAppointmentInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeAppointmentOut:
    """Adds an appointment or invitation.

    :param body: The appointment.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new appointment.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. an own date that is `open`,
        or a project of another group or without the right to read the organisation.
    """
    values = AppointmentValues(**body.model_dump())
    try:
        appointment = create_appointment(
            db, ctx.group, values, may_link_project=can_see_projects(ctx)
        )
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return appointments_out(db, ctx, [appointment])[0]


@router.patch("/appointments/{appointment_id}")
def update_appointment_api(
    body: CommitteeAppointmentPatch,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    appointment: AppointmentByPath,
) -> CommitteeAppointmentOut:
    """Changes an appointment; only the fields sent change.

    An invitation that is accepted shows under the dates ahead without further steps.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param appointment: Appointment from the path.
    :return: The changed appointment.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    sent = body.model_dump(exclude_unset=True)
    _no_nulls(
        sent,
        frozenset(
            {
                "ends_on",
                "starts_at",
                "ends_at",
                "host",
                "location",
                "meeting_point",
                "meeting_at",
                "terms",
                "note",
                "project_id",
                "status",
            }
        ),
    )
    if sent.get("status", 1) is None:
        del sent["status"]
    values = replace(values_from(appointment), **{k: v for k, v in sent.items()})
    try:
        update_appointment(
            db,
            ctx.group,
            appointment,
            values,
            may_link_project=can_see_projects(ctx),
            keep_project="project_id" not in sent or not can_see_projects(ctx),
            reply_sent_given="reply_sent" in sent,
        )
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return appointments_out(db, ctx, [appointment])[0]


@router.delete("/appointments/{appointment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_appointment_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, appointment: AppointmentByPath
) -> Response:
    """Deletes an appointment; closed minutes keep it in their snapshot.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param appointment: Appointment from the path.
    :return: Empty answer.
    """
    delete_appointment(db, appointment)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Birthdays -------------------------------------------------------------------------------


@router.get("/birthdays")
def list_birthdays_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    first: Annotated[date | None, Query(alias="from", description="Only this day or later")] = None,
    last: Annotated[date | None, Query(alias="to", description="Only this day or earlier")] = None,
) -> list[CommitteeBirthdayOut]:
    """Lists the birthdays by day.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param first: Only this day or later (query parameter ``from``).
    :param last: Only this day or earlier (query parameter ``to``).
    :return: The birthdays by day and name.
    """
    return [birthday_out(b) for b in list_birthdays(db, ctx.group, first=first, last=last)]


@router.post("/birthdays", status_code=status.HTTP_201_CREATED)
def create_birthday_api(
    body: CommitteeBirthdayInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeBirthdayOut:
    """Adds a birthday.

    :param body: The birthday.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new birthday.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. an unknown kind of membership.
    """
    try:
        birthday = create_birthday(db, ctx.group, BirthdayValues(**body.model_dump()))
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return birthday_out(birthday)


@router.get("/birthdays/register")
def list_register_birthdays_api(
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    first: Annotated[
        date | None, Query(alias="from", description="First day, default today")
    ] = None,
    last: Annotated[
        date | None, Query(alias="to", description="Last day, default a year on")
    ] = None,
) -> list[RegisterBirthdayOut]:
    """Lists the round birthdays of the member records that can be taken over (#721).

    Only people who consented to "Geburtstag" and are members on the day are listed; nothing is
    stored. The year of birth is never part of the answer.

    :param ctx: Group context with ``ausschuss.schreiben`` and ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param first: First day, default today.
    :param last: Last day, default a year on; stretches over three years are cut.
    :return: The birthdays by day and name; empty while the module is off.
    :raises HTTPException: 403 without ``mitglieder.lesen``.
    """
    if not ctx.can(REGISTER_READ):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    start = first or today()
    # A day close to the last date Python knows must not overflow
    ahead = min(REGISTER_AHEAD_DAYS, (date.max - start).days)
    end = last or start + timedelta(days=ahead)
    return [
        RegisterBirthdayOut(
            person_id=item.person_id,
            name=item.name,
            day=item.day,
            age=item.age,
            member_kind=item.member_kind,
            taken=item.taken,
        )
        for item in register_birthdays(db, ctx.group, start, end)
    ]


@router.post("/birthdays/from-register", status_code=status.HTTP_201_CREATED)
def take_register_birthday_api(
    body: RegisterBirthdayTake, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeBirthdayOut:
    """Takes a round birthday of the member records over as a birthday of the committee (#721).

    :param body: The record and the day, as the list shows them.
    :param ctx: Group context with ``ausschuss.schreiben`` and ``mitglieder.lesen``.
    :param db: Database session of the request.
    :return: The new birthday; gift, serenade and visitors are kept there.
    :raises HTTPException: 403 without ``mitglieder.lesen``, 404 when the record has no such
        birthday, 409 when the committee has one with this name and day already, 422 when the
        committee refuses a value, e.g. a name of more than 200 characters.
    """
    if not ctx.can(REGISTER_READ):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    try:
        birthday = take_register_birthday(db, ctx.group, body.person_id, body.day)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    if birthday is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, _("Dieser Geburtstag steht schon in der Liste.")
        )
    db.commit()
    return birthday_out(birthday)


@router.patch("/birthdays/{birthday_id}")
def update_birthday_api(
    body: CommitteeBirthdayPatch,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    birthday: BirthdayByPath,
) -> CommitteeBirthdayOut:
    """Changes a birthday; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param birthday: Birthday from the path.
    :return: The changed birthday.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    sent = body.model_dump(exclude_unset=True)
    _no_nulls(sent, frozenset({"age", "member_kind", "gift_amount", "visitors"}))
    values = replace(birthday_values_from(birthday), **sent)
    try:
        update_birthday(db, birthday, values)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return birthday_out(birthday)


@router.delete("/birthdays/{birthday_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_birthday_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, birthday: BirthdayByPath
) -> Response:
    """Deletes a birthday; closed minutes keep it in their snapshot.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param birthday: Birthday from the path.
    :return: Empty answer.
    """
    delete_birthday(db, birthday)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
