# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page "Meine Daten" (#715): the own master sheet of a member, below ``/g/{slug}/register/me``.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the group has the module on, every route needs ``mitglieder.selbst`` and no read permission.
The page shows the own record without the memo and the own bank data masked; the address, the
contacts with their sharing level, the consents and the photo (#716) are kept up to
date by the member in modals (a refused entry opens the modal again, ``modal-retry.js``).
Everything refers to the record ``own.maintained_person`` finds, never to an id from the form,
so a member can reach nobody else's data. A login without a linked record gets a page that says so
and who can link it (#1104), because the menu leads everybody here; every other route stays 404 for
it. A guardian reaches the minor children without a login of their own below
``/me/people/{person_id}``: the same routes, mounted a second time, and the id of the path must be
one ``access.maintainable_people`` lists, else 404. The keeper learns about each change from the
list "Geänderte Daten" (``changes_routes.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import ConsentKind, RegisterContact, RegisterPerson
from tutti.modules.mitglieder import own as service
from tutti.modules.mitglieder import photos
from tutti.modules.mitglieder.access import RegisterOwnAccess, account_scope
from tutti.modules.mitglieder.consents import CONSENT_LABELS
from tutti.modules.mitglieder.fee_routes import MANDATE_LABELS, METHOD_LABELS
from tutti.modules.mitglieder.mounting import mount
from tutti.modules.mitglieder.people import RegisterPersonError, display_name, person_sheet
from tutti.modules.mitglieder.people_routes import (
    CONTACT_LABELS,
    SCOPE_LABELS,
    SHARING_LABELS,
    refuse,
)
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.storage import RejectedUploadError
from tutti.templating import templates

# The routes live on ``inner`` and are mounted twice: for the own record at ``/me`` and, for a child
# the member maintains (#716), below ``/me/people/{person_id}``. ``own_base`` names the mount.
inner = APIRouter()
router = APIRouter(tags=["register"])
BASE = "/g/{slug}/register/me"


def path_person_id(request: Request) -> uuid.UUID | None:
    """Reads the id of the maintained person from the path, if the route was mounted with one.

    :param request: Current request.
    :return: The id, ``None`` on the routes of the own record.
    :raises HTTPException: 404 for an id that is no UUID.
    """
    raw = request.path_params.get("person_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError as error:
        raise not_found() from error


def own_base(request: Request, ctx: RegisterOwnAccess) -> str:
    """Builds the path of "Meine Daten" for the person the request works on.

    :param request: Current request.
    :param ctx: Group context.
    :return: ``/g/<slug>/register/me``, with ``/people/<id>`` for a maintained child.
    """
    base = f"/g/{ctx.group.slug}/register/me"
    person_id = path_person_id(request)
    return base if person_id is None else f"{base}/people/{person_id}"


def get_own_person(request: Request, ctx: RegisterOwnAccess, db: DbSession) -> RegisterPerson:
    """Loads the record the request works on: the own one or a child the user maintains.

    :param request: Current request; the path names the child on the routes below ``/people``.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :return: The record.
    :raises HTTPException: 404 when the login is linked to no record of the club or the path names
        somebody the user does not maintain.
    """
    try:
        return service.maintained_person(db, ctx, path_person_id(request))
    except RegisterPersonError as error:
        raise not_found() from error


def get_own_contact(
    request: Request, own_contact_id: uuid.UUID, ctx: RegisterOwnAccess, db: DbSession
) -> tuple[RegisterPerson, RegisterContact]:
    """Loads a contact of the record the request works on from the path.

    :param request: Current request.
    :param own_contact_id: Id from the path.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :return: The record and the contact.
    :raises HTTPException: 404 for another person's contact, an unknown one or without a record.
    """
    person = get_own_person(request, ctx, db)
    try:
        return person, service.own_contact(db, person, own_contact_id)
    except RegisterPersonError as error:
        raise not_found() from error


@inner.get("", response_class=HTMLResponse)
def own_page(request: Request, ctx: RegisterOwnAccess, db: DbSession) -> HTMLResponse:
    """Shows the own master sheet, or below ``/people/{id}`` the one of a child the user maintains.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :return: Rendered page with a switch between the maintained people; memo and bank data in full
        are never part of it. Without any record to maintain it explains who links one.
    :raises HTTPException: 404 for a person the user does not maintain and for an app admin
        without a membership.
    """
    maintained = service.maintained_people(db, ctx)
    # An app admin without a membership has no own entry anybody could link, that stays 404
    if ctx.is_member and path_person_id(request) is None and not maintained:
        return templates.TemplateResponse(request, "mitglieder/own_missing.html", {"ctx": ctx})
    person = get_own_person(request, ctx, db)
    sheet = person_sheet(db, account_scope(ctx), person.id)
    own = service.own_sheet(db, ctx.user, person)
    return templates.TemplateResponse(
        request,
        "mitglieder/own.html",
        {
            "ctx": ctx,
            "sheet": sheet,
            "own": own,
            "person": person,
            "name": display_name(person),
            "base": own_base(request, ctx),
            "root": f"/g/{ctx.group.slug}/register/me",
            "maintained": maintained,
            "is_child": person.user_id != ctx.user.id,
            "contact_labels": CONTACT_LABELS,
            "sharing_labels": SHARING_LABELS,
            "scope_labels": SCOPE_LABELS,
            "consent_labels": CONSENT_LABELS,
            "method_labels": METHOD_LABELS,
            "mandate_labels": MANDATE_LABELS,
        },
    )


@inner.post("/address", response_model=None)
def save_address(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    street: Annotated[str, Form(max_length=2000)] = "",
    postal_code: Annotated[str, Form(max_length=2000)] = "",
    city: Annotated[str, Form(max_length=2000)] = "",
    district: Annotated[str, Form(max_length=2000)] = "",
    country: Annotated[str, Form(max_length=2000)] = "",
) -> RedirectResponse:
    """Saves the address of the dialog "Anschrift bearbeiten".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param street: Street and number.
    :param postal_code: Postal code.
    :param city: City.
    :param district: District.
    :param country: Country.
    :return: Redirect to the page with a toast; on a refusal the dialog opens again.
    """
    person = get_own_person(request, ctx, db)
    target = own_base(request, ctx)
    try:
        service.update_address(
            db,
            ctx,
            person,
            {
                "street": street,
                "postal_code": postal_code,
                "city": city,
                "district": district,
                "country": country,
            },
        )
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@inner.post("/contacts", response_model=None)
def add_contact_route(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    kind: Annotated[str, Form(max_length=20)] = "",
    scope: Annotated[str, Form(max_length=20)] = "",
    value: Annotated[str, Form(max_length=2000)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    sharing: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Adds a contact of the dialog "Kontakt".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param kind: Kind of the contact.
    :param scope: Private or business.
    :param value: The number or address.
    :param remark: Remark.
    :param sharing: Sharing level.
    :return: Redirect to the contacts with a toast; on a refusal the dialog opens again.
    """
    person = get_own_person(request, ctx, db)
    target = own_base(request, ctx)
    try:
        service.add_contact(
            db,
            ctx,
            person,
            {"kind": kind, "scope": scope, "value": value, "remark": remark, "sharing": sharing},
        )
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Kontakt hinzugefügt."))
    return redirect_to(f"{target}#kontakt")


@inner.post("/contacts/{own_contact_id}/edit", response_model=None)
def edit_contact_route(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    owned: Annotated[tuple[RegisterPerson, RegisterContact], Depends(get_own_contact)],
    kind: Annotated[str, Form(max_length=20)] = "",
    scope: Annotated[str, Form(max_length=20)] = "",
    value: Annotated[str, Form(max_length=2000)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    sharing: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Saves a contact of the dialog "Kontakt".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param owned: Own record and the contact of the path (404 for anybody else's).
    :param kind: Kind of the contact.
    :param scope: Private or business.
    :param value: The number or address.
    :param remark: Remark.
    :param sharing: Sharing level.
    :return: Redirect to the contacts with a toast; on a refusal the dialog opens again.
    """
    person, contact = owned
    target = own_base(request, ctx)
    try:
        service.update_contact(
            db,
            ctx,
            person,
            contact,
            {"kind": kind, "scope": scope, "value": value, "remark": remark, "sharing": sharing},
        )
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#kontakt")


@inner.post("/contacts/{own_contact_id}/delete", response_model=None)
def delete_contact_route(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    owned: Annotated[tuple[RegisterPerson, RegisterContact], Depends(get_own_contact)],
) -> RedirectResponse:
    """Deletes a contact of the own record.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param owned: Own record and the contact of the path (404 for anybody else's).
    :return: Redirect to the contacts with a toast.
    """
    person, contact = owned
    service.delete_contact(db, ctx, person, contact)
    db.commit()
    flash(request, _("Kontakt gelöscht."))
    return redirect_to(f"{own_base(request, ctx)}#kontakt")


@inner.post("/consents", response_model=None)
def save_consents(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    consent: Annotated[list[str] | None, Form()] = None,
) -> RedirectResponse:
    """Saves the consents of the dialog "Einwilligungen": each box checked is given, the rest not.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param consent: Keys of the consents that are checked.
    :return: Redirect to the page with a toast.
    """
    person = get_own_person(request, ctx, db)
    checked = set(consent or [])
    changes = {kind: kind.value in checked for kind in ConsentKind}
    service.update_consents(db, ctx, person, changes)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{own_base(request, ctx)}#einwilligungen")


@inner.get("/photo")
def own_photo(request: Request, ctx: RegisterOwnAccess, db: DbSession) -> Response:
    """Sends the own picture: the photo of the card index, else the profile picture.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :return: The picture, or 304 when the browser has it already.
    :raises HTTPException: 404 without a linked record or a picture.
    """
    person = get_own_person(request, ctx, db)
    view = photos.photo_view(db, person, sees_all=True)
    if view is None:
        raise not_found()
    try:
        return photos.photo_response(request, db, person, view)
    except FileNotFoundError as error:
        raise not_found() from error


@inner.post("/photo", response_model=None)
def upload_own_photo(
    request: Request,
    ctx: RegisterOwnAccess,
    db: DbSession,
    person: Annotated[RegisterPerson, Depends(get_own_person)],
    photo: Annotated[UploadFile, File()],
) -> RedirectResponse:
    """Stores the own photo of the dialog "Foto"; the keeper gets the notice "Foto".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :param person: The own record (404 without one, before the body is read).
    :param photo: The picture; PNG, JPEG or WebP up to 1 MB, it is shrunk to 256 pixels.
    :return: Redirect to the page with a toast; a refused picture opens the dialog again.
    :raises HTTPException: 404 without a linked record, 429 over the upload limit.
    """
    target = own_base(request, ctx)
    enforce(request, "upload", str(ctx.user.id))
    try:
        service.update_photo(
            db,
            request.app.state.settings,
            ctx,
            person,
            photos.read_photo_upload(photo.file),
        )
    except (RejectedUploadError, QuotaExceededError) as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="photo")
        return redirect_to(target)
    db.commit()
    flash(request, _("Foto gespeichert."))
    return redirect_to(target)


@inner.post("/photo/delete", response_model=None)
def delete_own_photo(request: Request, ctx: RegisterOwnAccess, db: DbSession) -> RedirectResponse:
    """Removes the own photo of the card index; the keeper gets the notice "Foto".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session of the request.
    :return: Redirect to the page with a toast.
    """
    person = get_own_person(request, ctx, db)
    if service.remove_photo(db, request.app.state.settings, ctx, person):
        db.commit()
        flash(request, _("Foto entfernt."))
    return redirect_to(own_base(request, ctx))


# Mounted last, when every route is on ``inner``
mount(router, inner, BASE)
mount(router, inner, f"{BASE}/people/{{person_id}}")
