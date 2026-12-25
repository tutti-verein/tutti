# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of qualifications and teacher data below ``/api/v1/g/{slug}/register`` (#718).

Three routers. The **overview** (``/qualifications``) lists the qualifications of the whole club
with a filter by qualification, state and name; with ``state=expiring`` it is the list the start
page (#725) shows. The **qualifications of a person** (``/people/{id}/qualifications``) are listed
with the read right and entered, changed, removed and given a proof with ``mitglieder.bearbeiten``.
The **teacher data** of a person (``/people/{id}/teacher``) are read with the read right and
changed with ``mitglieder.bearbeiten``; the hourly rate is part of the fees and is read and
written only with ``mitglieder.beitraege`` (without it the field is ``null`` and a change is
answered 403). A person, qualification or entry of another club answers 404, an archived
qualification 409, bad input 422.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.answers import UPLOADED, file_answer
from tutti.api.errors import refusal
from tutti.api.models import BlankText, OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import RegisterPerson, RegisterTeacher
from tutti.modules.mitglieder import qualifications as service
from tutti.modules.mitglieder.access import FEES, ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/register/qualifications", tags=["register"])
person_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/qualifications", tags=["register"]
)
teacher_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/teacher", tags=["register"]
)


class QualificationOut(ResponseModel):
    """A qualification of a person."""

    id: uuid.UUID
    kind_value_id: uuid.UUID = Field(description="Entry of the list `qualification` of the club")
    name: str = Field(description="Name of that entry")
    obtained_on: date | None = Field(
        description="Day it was earned, or checked for a certificate; `null` when nobody knows it"
    )
    valid_to: date | None = Field(description="Last day it counts, `null` when it never expires")
    state: service.QualificationState = Field(
        description="`valid`, `expiring` (ends within 60 days), `expired` or `superseded` "
        "(a later entry of the same qualification replaced it)"
    )
    days_left: int | None = Field(
        description="Days until `valid_to`, negative when over, `null` without an end"
    )
    remark: OptionalText
    has_proof: bool
    proof_name: OptionalText = Field(description="Name of the uploaded proof, `null` without")
    created_at: datetime


class QualificationIn(RequestModel):
    """A qualification entered for a person."""

    kind_value_id: uuid.UUID = Field(description="Id of an entry of the list `qualification`")
    obtained_on: date | None = Field(
        description="Not in the future (`422`); required, `null` when nobody knows the day"
    )
    valid_to: date | None = Field(None, description="Not before `obtained_on` (`422`)")
    remark: str | None = Field(None, max_length=service.MAX_REMARK)


class QualificationPatch(RequestModel):
    """Changes of a qualification of a person; fields left out stay."""

    obtained_on: date | None = Field(None, description="`null` when nobody knows the day")
    valid_to: date | None = Field(None, description="`null` removes the end")
    remark: BlankText = Field(None, max_length=service.MAX_REMARK)


class QualificationRowOut(QualificationOut):
    """A qualification of the overview of the club, with its person."""

    person_id: uuid.UUID
    person_name: str
    member_number: str


class QualificationPage(PageOut[QualificationRowOut]):
    """One page of the qualifications of the club."""


class TeacherOut(ResponseModel):
    """The teacher data of a person; every field is empty when nothing is kept."""

    exists: bool = Field(description="`false` when no teacher data is kept for the person")
    instruments: OptionalText = Field(description="Instruments taught, free text")
    students: int | None = Field(description="Number of students, `null` when not stated")
    weekly_hours: Decimal | None = Field(description="Hours per week, `null` when not stated")
    hourly_rate: Decimal | None = Field(
        description="Rate per hour in euros as decimal text; `null` when not stated or when the "
        "member lacks `mitglieder.beitraege`"
    )
    hourly_rate_visible: bool = Field(
        description="Whether the member may see and change the hourly rate"
    )
    remark: OptionalText


class TeacherPatch(RequestModel):
    """Changes of the teacher data; fields left out stay, `null` clears a number."""

    instruments: BlankText = Field(None, max_length=service.MAX_INSTRUMENTS)
    students: int | None = Field(None, ge=0, le=service.MAX_STUDENTS)
    weekly_hours: Decimal | None = Field(
        None, ge=0, le=service.MAX_WEEKLY_HOURS, decimal_places=2, description="At most 168"
    )
    hourly_rate: Decimal | None = Field(
        None,
        ge=0,
        le=service.MAX_HOURLY_RATE,
        decimal_places=2,
        description="Only with `mitglieder.beitraege` (`403` without)",
    )
    remark: BlankText = Field(None, max_length=service.MAX_REMARK)


def refuse(error: service.RegisterQualificationError | RegisterPersonError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of a service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def entry_out(
    found: service.QualificationEntry, state: service.QualificationState, days_left: int | None
) -> QualificationOut:
    """Builds the answer for a qualification of a person.

    :param found: The entry with its value.
    :param state: Where it stands today.
    :param days_left: Days until its end, ``None`` without one.
    :return: The API model.
    """
    entry = found.entry
    return QualificationOut(
        id=entry.id,
        kind_value_id=found.kind.id,
        name=found.kind.name,
        obtained_on=entry.obtained_on,
        valid_to=entry.valid_to,
        state=state,
        days_left=days_left,
        remark=entry.remark,
        has_proof=bool(entry.proof_key),
        proof_name=entry.proof_name,
        created_at=entry.created_at,
    )


def stored_entry_out(
    db: Session, person: RegisterPerson, found: service.QualificationEntry
) -> QualificationOut:
    """Builds the answer for one stored entry with its current state.

    :param db: Database session.
    :param person: The person.
    :param found: The entry with its value.
    :return: The API model.
    """
    for item, state in service.person_qualifications(db, person):
        if item.entry.id == found.entry.id:
            return entry_out(found, state, service.days_left(item.entry))
    raise HTTPException(status.HTTP_404_NOT_FOUND)


def teacher_out(row: RegisterTeacher | None, *, with_rate: bool) -> TeacherOut:
    """Builds the answer for the teacher data of a person.

    :param row: The stored row, ``None`` when nothing is kept.
    :param with_rate: Whether the member may see the hourly rate.
    :return: The API model.
    """
    return TeacherOut(
        exists=row is not None,
        instruments=row.instruments if row else "",
        students=row.students if row else None,
        weekly_hours=row.weekly_hours if row else None,
        hourly_rate=row.hourly_rate if row and with_rate else None,
        hourly_rate_visible=with_rate,
        remark=row.remark if row else "",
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


# ---- overview of the club -----------------------------------------------------------------


@router.get("")
def get_overview(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    kind_value_id: Annotated[uuid.UUID | None, Query(description="Only this qualification")] = None,
    state: Annotated[
        service.QualificationState | None,
        Query(
            description="Only entries in this state; `expiring` and `expired` leave out people "
            "who left or died"
        ),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Part of the name or member number, ignoring case"),
    ] = None,
) -> QualificationPage:
    """Lists the qualifications of the whole club, the ones ending soonest first.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param paging: Wanted page.
    :param kind_value_id: Only this qualification.
    :param state: Only entries in this state.
    :param q: Part of the name or the member number.
    :return: The entries, those without an end last.
    :raises HTTPException: 404 for a qualification of another club.
    """
    account_id = account_scope(ctx)
    if kind_value_id is not None:
        try:
            service.find_kind(db, account_id, kind_value_id)
        except service.RegisterQualificationError as error:
            raise refuse(error) from error
    rows = service.list_qualifications(db, account_id, kind_id=kind_value_id, state=state, search=q)
    return QualificationPage(
        **paging.cut(
            rows,
            lambda row: QualificationRowOut(
                **entry_out(
                    service.QualificationEntry(row.entry, row.kind), row.state, row.days_left
                ).model_dump(),
                person_id=row.person.id,
                person_name=service.display_name(row.person),
                member_number=row.person.member_number,
            ),
        )
    )


# ---- qualifications of a person -----------------------------------------------------------


@person_router.get("", response_model=list[QualificationOut])
def get_person_qualifications(
    ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID
) -> list[QualificationOut]:
    """Lists the qualifications of a person in the order of the list, newest first.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The qualifications.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    return [
        entry_out(item, state, service.days_left(item.entry))
        for item, state in service.person_qualifications(db, person)
    ]


@person_router.post("", response_model=QualificationOut, status_code=status.HTTP_201_CREATED)
def post_person_qualification(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: QualificationIn
) -> QualificationOut:
    """Enters a qualification for a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: Qualification, day and end.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or qualification, 409 for an archived
        qualification, 422 for a day in the future or an end before the start.
    """
    person = get_person(ctx, db, person_id)
    try:
        kind = service.find_kind(db, account_scope(ctx), body.kind_value_id)
        entry = service.add_entry(
            db,
            ctx,
            person,
            kind,
            obtained_on=body.obtained_on,
            valid_to=body.valid_to,
            remark=body.remark,
        )
    except service.RegisterQualificationError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return stored_entry_out(db, person, service.QualificationEntry(entry, kind))


@person_router.patch("/{qualification_entry_id}", response_model=QualificationOut)
def patch_person_qualification(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
    body: QualificationPatch,
) -> QualificationOut:
    """Changes the days or the remark of a qualification of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param qualification_entry_id: Id of the entry.
    :param body: The fields to change.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or entry, 422 for an odd day.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, qualification_entry_id)
        service.update_entry(db, ctx, person, found, body.model_dump(exclude_unset=True))
    except service.RegisterQualificationError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return stored_entry_out(db, person, found)


@person_router.delete("/{qualification_entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person_qualification(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
) -> Response:
    """Removes a qualification of a person with its proof.

    :param request: Current request, its app holds the settings.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param qualification_entry_id: Id of the entry.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or entry.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, qualification_entry_id)
    except service.RegisterQualificationError as error:
        raise refuse(error) from error
    service.delete_entry(db, request.app.state.settings, ctx, person, found)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@person_router.get(
    "/{qualification_entry_id}/proof",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_proof(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
) -> Response:
    """Sends the proof of a qualification as a download.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :param qualification_entry_id: Id of the entry.
    :return: The file (PDF or picture) with its name.
    :raises HTTPException: 404 for an unknown person or entry and an entry without a proof.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, qualification_entry_id)
        return service.proof_response(request, request.app.state.settings, found.entry)
    except (service.RegisterQualificationError, FileNotFoundError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


@person_router.post(
    "/{qualification_entry_id}/proof",
    response_model=QualificationOut,
    status_code=status.HTTP_201_CREATED,
)
def post_proof(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
) -> QualificationOut:
    """Stores the proof of a qualification and replaces the previous one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param qualification_entry_id: Id of the entry.
    :param file: A PDF or a picture (JPEG, PNG, WebP, HEIC) up to 10 MB, judged by its content.
    :return: The entry.
    :raises HTTPException: 404 for an unknown person or entry, 422 for a file that is too large,
        empty or neither PDF nor picture, 409 (code `quota_exceeded`) when the storage is full,
        429 over the upload limit.
    """
    person = get_person(ctx, db, person_id)
    enforce(request, "upload", str(ctx.user.id))
    try:
        found = service.find_entry(db, person, qualification_entry_id)
        service.set_proof(
            db,
            request.app.state.settings,
            ctx,
            found,
            service.read_proof_upload(file.file),
            file.filename,
        )
    except service.RegisterQualificationError as error:
        db.rollback()
        raise refuse(error) from error
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    db.commit()
    return stored_entry_out(db, person, found)


@person_router.delete("/{qualification_entry_id}/proof", status_code=status.HTTP_204_NO_CONTENT)
def delete_proof(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
) -> Response:
    """Removes the proof of a qualification.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param qualification_entry_id: Id of the entry.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or entry and an entry without a proof.
    """
    person = get_person(ctx, db, person_id)
    try:
        found = service.find_entry(db, person, qualification_entry_id)
    except service.RegisterQualificationError as error:
        raise refuse(error) from error
    if not service.drop_proof_file(
        db, request.app.state.settings, found.entry, group_id=ctx.group.id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- teacher data -------------------------------------------------------------------------


@teacher_router.get("", response_model=TeacherOut)
def get_teacher(ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID) -> TeacherOut:
    """Reads the teacher data of a person; empty fields when nothing is kept.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The data; the hourly rate only for a member with ``mitglieder.beitraege``.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    return teacher_out(service.get_teacher(db, person), with_rate=ctx.can(FEES))


@teacher_router.patch("", response_model=TeacherOut)
def patch_teacher(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: TeacherPatch
) -> TeacherOut:
    """Creates or changes the teacher data of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The fields to change.
    :return: The data.
    :raises HTTPException: 403 for an hourly rate without `mitglieder.beitraege`, 404 for an
        unknown person, 422 for odd numbers.
    """
    person = get_person(ctx, db, person_id)
    may_rate = ctx.can(FEES)
    try:
        row = service.set_teacher(
            db, ctx, person, body.model_dump(exclude_unset=True), may_set_rate=may_rate
        )
    except service.RegisterQualificationError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return teacher_out(row, with_rate=may_rate)


@teacher_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_teacher(ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID) -> Response:
    """Removes the teacher data of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: Empty answer.
    :raises HTTPException: 403 for a row with an hourly rate without ``mitglieder.beitraege``, 404
        for an unknown person and for one without teacher data.
    """
    person = get_person(ctx, db, person_id)
    try:
        deleted = service.delete_teacher(db, ctx, person, may_set_rate=ctx.can(FEES))
    except service.RegisterQualificationError as error:
        db.rollback()
        raise refuse(error) from error
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
