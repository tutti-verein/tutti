# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the photo of a person (#716), below ``/g/{slug}/register/people/{id}/photo``.

``GET`` sends the picture the viewer gets (``photos.photo_view``): the photo of the card index
when the person consented to "Foto in Tutti" or the viewer may edit the card index, else the
profile picture of the linked login, else 404. Reading needs ``mitglieder.lesen`` (checked by the
registry). Uploading and deleting need ``mitglieder.bearbeiten``; the forms are the modal "Foto"
on the master sheet. A person of another club answers 404 like an unknown one. The member's own
photo has its routes under ``/register/me/photo`` (``own_routes.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.mitglieder import photos
from tutti.modules.mitglieder.access import WRITE, RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.storage import RejectedUploadError

router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/photo", tags=["register"])


@router.get("")
def photo_page(request: Request, ctx: GroupAccess, db: DbSession, person_id: uuid.UUID) -> Response:
    """Sends the picture of a person as far as the viewer may see it.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: The picture, or 304 when the browser has it already.
    :raises HTTPException: 404 for an unknown person or one of another club, and when the viewer
        has no picture to see (none stored, or no consent and not the keeper).
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    view = photos.photo_view(db, person, sees_all=ctx.can(WRITE))
    if view is None:
        raise not_found()
    try:
        return photos.photo_response(request, db, person, view)
    except FileNotFoundError as error:
        raise not_found() from error


@router.post("", response_model=None)
def upload_photo(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    photo: Annotated[UploadFile, File()],
) -> RedirectResponse:
    """Stores the photo of a person from the dialog "Foto".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param photo: The picture; PNG, JPEG or WebP up to 1 MB, it is shrunk to 256 pixels.
    :return: Redirect to the sheet with a toast; a refused picture opens the dialog again.
    :raises HTTPException: 404 for a person of another club, 429 over the upload limit.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    enforce(request, "upload", str(ctx.user.id))
    try:
        photos.set_photo(
            db,
            request.app.state.settings,
            ctx,
            person,
            photos.read_photo_upload(photo.file),
            by_member=False,
        )
    except (RejectedUploadError, QuotaExceededError) as error:
        db.rollback()
        flash(request, getattr(error, "message", str(error)), "danger", field="photo")
        return redirect_to(target)
    db.commit()
    flash(request, _("Foto gespeichert."))
    return redirect_to(target)


@router.post("/delete", response_model=None)
def delete_photo(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> RedirectResponse:
    """Removes the photo of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: Redirect to the sheet with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    if photos.delete_photo(db, request.app.state.settings, ctx, person, by_member=False):
        db.commit()
        flash(request, _("Foto entfernt."))
    return redirect_to(f"/g/{ctx.group.slug}/register/people/{person.id}")
