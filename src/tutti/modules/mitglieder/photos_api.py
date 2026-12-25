# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the photo of a person, ``/api/v1/g/{slug}/register/people/{id}/photo`` (#716).

``GET`` sends the picture itself (binary: PNG, JPEG or WebP, with an ETag) as far as the caller may
see it, see ``photos.photo_view``: without the consent "Foto in Tutti" only holders of
``mitglieder.bearbeiten`` get the photo of the card index, everybody else the profile picture of
the linked login or 404. ``POST`` uploads (multipart, field ``file``, PNG, JPEG or WebP up to 1 MB,
it is shrunk to 256 pixels) and ``DELETE`` removes it, both need ``mitglieder.bearbeiten``. The
member's own photo has the routes ``/register/me/photo`` (``own_api.py``). The answers about a
photo in the sheets use ``PhotoOut``; a person of another club answers 404 like an unknown one.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.answers import JPEG, PNG, WEBP, file_answer
from tutti.api.errors import refused_field
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.models import RegisterPerson
from tutti.modules.mitglieder import photos
from tutti.modules.mitglieder.access import WRITE, ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.storage import RejectedUploadError

router = APIRouter(prefix="/api/v1/g/{slug}/register/people/{person_id}/photo", tags=["register"])


class PhotoOut(ResponseModel):
    """The photo a caller gets for a person (#716)."""

    source: Literal["register", "profile"] = Field(
        description="`register` for the photo of the card index, `profile` for the profile picture "
        "of the linked login (shown when the person has no photo of their own)"
    )
    consent: bool = Field(
        description='Whether the person consented to "Foto in Tutti" (`photo_tutti`); `false` is '
        "only ever seen by holders of `mitglieder.bearbeiten` and by the person themselves"
    )
    version: str = Field(description="Changes with every new picture, for cache busting")


def photo_out(view: photos.PhotoView | None) -> PhotoOut | None:
    """Builds the answer for a photo.

    :param view: What ``photos.photo_view`` returned.
    :return: The API model, ``None`` without a photo.
    """
    return None if view is None else PhotoOut(**vars(view))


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
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


def store_upload(
    request: Request,
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    file: UploadFile,
    *,
    by_member: bool,
) -> None:
    """Checks and stores an uploaded photo, shared with the own photo routes.

    :param request: Current request, its app holds the settings.
    :param db: Database session; committed here on success.
    :param ctx: Group context.
    :param person: The person.
    :param file: The upload.
    :param by_member: Whether the person changes their own photo.
    :raises HTTPException: 422 for a file that is no usable picture, 409 (code ``quota_exceeded``)
        when the storage of the account is full, 429 over the upload limit.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        photos.set_photo(
            db,
            request.app.state.settings,
            ctx,
            person,
            photos.read_photo_upload(file.file),
            by_member=by_member,
        )
    except RejectedUploadError as error:
        db.rollback()
        raise refused_field("file", str(error)) from error
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    db.commit()


@router.get(
    "", response_class=Response, responses=file_answer(PNG, JPEG, WEBP, ranges=True, etag=True)
)
def get_photo(
    request: Request, ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Sends the picture of a person as far as the caller may see it.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The picture (PNG, JPEG or WebP), or 304 when the caller has it already.
    :raises HTTPException: 404 for an unknown person, a person without a picture and a photo the
        caller may not see.
    """
    person = get_person(ctx, db, person_id)
    view = photos.photo_view(db, person, sees_all=ctx.can(WRITE))
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return photos.photo_response(request, db, person, view)
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


@router.post("", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def post_photo(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
) -> PhotoOut:
    """Stores the photo of a person and replaces the previous one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param file: The picture, PNG, JPEG or WebP up to 1 MB; it is shrunk to 256 pixels.
    :return: The photo as the caller sees it.
    :raises HTTPException: 404 for an unknown person, 422 for a file that is no usable picture,
        409 (code ``quota_exceeded``) when the storage is full.
    """
    person = get_person(ctx, db, person_id)
    store_upload(request, db, ctx, person, file, by_member=False)
    shown = photo_out(photos.photo_view(db, person, sees_all=True))
    assert shown is not None
    return shown


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_photo(
    request: Request, ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Removes the photo of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or one without a photo of its own.
    """
    person = get_person(ctx, db, person_id)
    if not photos.delete_photo(db, request.app.state.settings, ctx, person, by_member=False):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
