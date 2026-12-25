# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the qualifications and the teacher data (#718).

``router`` (``/g/{slug}/register/qualifications``) is the page "Qualifikationen" of the daily
work: all qualifications of the club with a filter by qualification, state and name, and the proofs
that end soon marked. Reading needs ``mitglieder.lesen`` (the registry). ``person_router``
(``/g/{slug}/register/people/{id}/qualifications``) adds, changes and deletes the qualifications of
one sheet, with the proof as a file, and ``teacher_router`` (``…/people/{id}/teacher``) saves the
teacher data of the sheet; both need ``mitglieder.bearbeiten``, the hourly rate also
``mitglieder.beitraege``. A refused entry comes back as a red toast and opens its modal again
(``modal-retry.js``). The rules live in ``qualifications.py``; a person, qualification or entry of
another club answers 404.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import read_optional_day
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import ValueKind
from tutti.modules.mitglieder import qualifications as service
from tutti.modules.mitglieder import values
from tutti.modules.mitglieder.access import (
    FEES,
    WRITE,
    RegisterWriteAccess,
    account_scope,
)
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/qualifications", tags=["register"])
person_router = APIRouter(
    prefix="/g/{slug}/register/people/{person_id}/qualifications", tags=["register"]
)
teacher_router = APIRouter(
    prefix="/g/{slug}/register/people/{person_id}/teacher", tags=["register"]
)

STATE_LABELS = {
    service.QualificationState.VALID: _l("gültig"),
    service.QualificationState.EXPIRING: _l("läuft bald ab"),
    service.QualificationState.EXPIRED: _l("abgelaufen"),
    service.QualificationState.SUPERSEDED: _l("erneuert"),
}
# The filter offers every state but "erneuert": that one is only a mark on an old entry
FILTER_STATES = (
    service.QualificationState.EXPIRING,
    service.QualificationState.EXPIRED,
    service.QualificationState.VALID,
)


def refuse(
    request: Request, error: service.RegisterQualificationError, target: str
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path to go back to.
    :return: Redirect with 303.
    :raises HTTPException: 404 for an error without a message (an unknown object).
    """
    if error.status == 404:
        raise not_found() from error
    # The API calls the upload ``file``, the dialog of the sheet has more than one field
    field = "proof" if error.field == "file" else error.field
    flash(request, str(error), "danger", field=field)
    return redirect_to(target)


def parse_day(raw: str, field: str) -> date | None:
    """Reads a day from a date input.

    :param raw: Form value, ``YYYY-MM-DD`` or empty.
    :param field: Form field for the message.
    :return: The day, ``None`` for an empty value.
    :raises RegisterQualificationError: 422 for text that is no day.
    """
    return read_optional_day(
        raw, service.RegisterQualificationError(_("Bitte ein gültiges Datum eingeben."), 422, field)
    )


def sheet_path(ctx: GroupAccess, person_id: uuid.UUID, anchor: str = "qualifikationen") -> str:
    """Builds the path of a section on a sheet.

    :param ctx: Group context.
    :param person_id: The person.
    :param anchor: Id of the section.
    :return: ``/g/<slug>/register/people/<id>#<anchor>``.
    """
    return f"/g/{ctx.group.slug}/register/people/{person_id}#{anchor}"


def store_proof(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    found: service.QualificationEntry,
    upload: UploadFile | None,
) -> None:
    """Stores the file of the form as proof when one was chosen.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param found: The entry.
    :param upload: The file field; empty when nothing was chosen.
    :raises RegisterQualificationError: 422 for a file that is no PDF or picture.
    :raises QuotaExceededError: when the storage of the account is full.
    """
    if upload is None or not upload.filename:
        return
    enforce(request, "upload", str(ctx.user.id))
    service.set_proof(
        db,
        request.app.state.settings,
        ctx,
        found,
        service.read_proof_upload(upload.file),
        upload.filename,
    )


# ---- overview of the club -----------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def overview_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    kind: Annotated[str, Query(max_length=40)] = "",
    state: Annotated[str, Query(max_length=20)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
) -> HTMLResponse:
    """Shows the qualifications of the club with the filter.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session of the request.
    :param kind: Id of a qualification, empty for all.
    :param state: A state of ``FILTER_STATES``, empty for all.
    :param q: Part of a name or member number.
    :return: The page; a filter that is no id or state counts as empty.
    """
    account_id = account_scope(ctx)
    kinds = [row.value for row in values.list_values(db, account_id, ValueKind.QUALIFICATION)]
    try:
        kind_id = uuid.UUID(kind) if kind else None
    except ValueError:
        kind_id = None
    if kind_id not in {value.id for value in kinds}:
        kind_id = None
    try:
        wanted = service.QualificationState(state) if state else None
    except ValueError:
        wanted = None
    if wanted == service.QualificationState.SUPERSEDED:
        wanted = None
    rows = service.list_qualifications(db, account_id, kind_id=kind_id, state=wanted, search=q)
    return templates.TemplateResponse(
        request,
        "mitglieder/qualifications.html",
        {
            "ctx": ctx,
            "rows": rows,
            "kinds": kinds,
            "kind_id": kind_id,
            "state": wanted.value if wanted else "",
            "q": q.strip(),
            "state_labels": STATE_LABELS,
            "filter_states": FILTER_STATES,
            "expiring_days": service.EXPIRING_DAYS,
            "people_path": f"/g/{ctx.group.slug}/register/people",
            "can_write": ctx.can(WRITE),
        },
    )


# ---- qualifications of a sheet ------------------------------------------------------------


@person_router.post("", response_model=None)
def add_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    kind_value_id: Annotated[str, Form(max_length=40)] = "",
    obtained_on: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
    proof: Annotated[UploadFile | None, File()] = None,
) -> RedirectResponse:
    """Enters a qualification for a person, with an optional proof.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param kind_value_id: Id of the qualification of the list.
    :param obtained_on: Day it was earned, empty when nobody knows it.
    :param valid_to: Last day it counts, empty for none.
    :param remark: Free remark.
    :param proof: The proof, a PDF or a picture.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or qualification of another club, 429 over the upload
        limit.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = sheet_path(ctx, person.id)
    try:
        try:
            kind = service.find_kind(db, person.account_id, uuid.UUID(kind_value_id.strip()))
        except ValueError as error:
            raise service.RegisterQualificationError(
                _("Bitte wähle eine Qualifikation."), 422, "kind_value_id"
            ) from error
        entry = service.add_entry(
            db,
            ctx,
            person,
            kind,
            obtained_on=parse_day(obtained_on, "obtained_on"),
            valid_to=parse_day(valid_to, "valid_to"),
            remark=remark,
        )
        store_proof(request, ctx, db, service.QualificationEntry(entry, kind), proof)
    except service.RegisterQualificationError as error:
        db.rollback()
        return refuse(request, error, target)
    except QuotaExceededError as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="proof")
        return redirect_to(target)
    db.commit()
    flash(request, _("Qualifikation eingetragen."))
    return redirect_to(target)


@person_router.post("/{qualification_entry_id}", response_model=None)
def update_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
    obtained_on: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    remark: Annotated[str, Form(max_length=1000)] = "",
    remove_proof: Annotated[str, Form(max_length=10)] = "",
    proof: Annotated[UploadFile | None, File()] = None,
) -> RedirectResponse:
    """Changes a qualification of a sheet, replaces or removes its proof.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param qualification_entry_id: The entry.
    :param obtained_on: Day it was earned, empty when nobody knows it.
    :param valid_to: Last day it counts, empty for none.
    :param remark: Free remark.
    :param remove_proof: Any value removes the stored proof.
    :param proof: A new proof; it wins over ``remove_proof``.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or entry of another club, 429 over the upload limit.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, qualification_entry_id)
    except (RegisterPersonError, service.RegisterQualificationError) as error:
        raise not_found() from error
    target = sheet_path(ctx, person.id)
    try:
        service.update_entry(
            db,
            ctx,
            person,
            found,
            {
                "obtained_on": parse_day(obtained_on, "obtained_on"),
                "valid_to": parse_day(valid_to, "valid_to"),
                "remark": remark,
            },
        )
        if proof is not None and proof.filename:
            store_proof(request, ctx, db, found, proof)
        elif remove_proof:
            service.drop_proof_file(
                db, request.app.state.settings, found.entry, group_id=ctx.group.id
            )
    except service.RegisterQualificationError as error:
        db.rollback()
        return refuse(request, error, target)
    except QuotaExceededError as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="proof")
        return redirect_to(target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@person_router.post("/{qualification_entry_id}/delete", response_model=None)
def delete_entry_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
) -> RedirectResponse:
    """Removes a qualification of a sheet with its proof.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param qualification_entry_id: The entry.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or entry of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, qualification_entry_id)
    except (RegisterPersonError, service.RegisterQualificationError) as error:
        raise not_found() from error
    service.delete_entry(db, request.app.state.settings, ctx, person, found)
    db.commit()
    flash(request, _("Qualifikation entfernt."))
    return redirect_to(sheet_path(ctx, person.id))


@person_router.get("/{qualification_entry_id}/proof", response_model=None)
def proof_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    qualification_entry_id: uuid.UUID,
) -> Response:
    """Sends the proof of a qualification as a download.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param qualification_entry_id: The entry.
    :return: The file with its name.
    :raises HTTPException: 404 for a person or entry of another club or one without a proof.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = service.find_entry(db, person, qualification_entry_id)
        return service.proof_response(request, request.app.state.settings, found.entry)
    except (RegisterPersonError, service.RegisterQualificationError, FileNotFoundError) as error:
        raise not_found() from error


# ---- teacher data of a sheet --------------------------------------------------------------


@teacher_router.post("", response_model=None)
def save_teacher_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    instruments: Annotated[str, Form(max_length=1000)] = "",
    students: Annotated[str, Form(max_length=10)] = "",
    weekly_hours: Annotated[str, Form(max_length=10)] = "",
    hourly_rate: Annotated[str | None, Form(max_length=12)] = None,
    remark: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Saves the teacher data of a sheet.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param instruments: Instruments taught, free text.
    :param students: Number of students, empty for "not stated".
    :param weekly_hours: Hours per week, empty for "not stated".
    :param hourly_rate: Rate per hour; only sent by the form for a member with the fees right, a
        form without the field leaves the stored rate alone.
    :param remark: Free remark.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = sheet_path(ctx, person.id, "ausbilder")
    changes: dict[str, object] = {
        "instruments": instruments,
        "students": students,
        "weekly_hours": weekly_hours,
        "remark": remark,
    }
    if hourly_rate is not None:
        changes["hourly_rate"] = hourly_rate
    try:
        service.set_teacher(db, ctx, person, changes, may_set_rate=ctx.can(FEES))
    except service.RegisterQualificationError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@teacher_router.post("/delete", response_model=None)
def delete_teacher_route(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> RedirectResponse:
    """Removes the teacher data of a sheet.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    try:
        deleted = service.delete_teacher(db, ctx, person, may_set_rate=ctx.can(FEES))
    except service.RegisterQualificationError as error:
        db.rollback()
        return refuse(request, error, sheet_path(ctx, person.id, "ausbilder"))
    if deleted:
        db.commit()
        flash(request, _("Ausbilder-Angaben entfernt."))
    return redirect_to(sheet_path(ctx, person.id, "ausbilder"))
