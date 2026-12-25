# SPDX-License-Identifier: AGPL-3.0-or-later
"""The photo of a person of the card index (#716): upload, delete, who sees it and how it is served.

A photo is a file in the file store below the folder of the account
(``accounts/<account>/register/<person>/photo-<token>.<type>``, so deleting the account or
resetting the instance takes the photos with it). It is kept small like a profile picture:
``avatars.prepare_upload`` checks it by its content (PNG, JPEG or WebP, never SVG), turns it
upright, drops metadata and shrinks it to 256 pixels. Its size counts in the storage of the
account (``photo_size_bytes``, the nightly job adds the column up). A new upload replaces the old
file; the random token in the key changes with every upload, so it doubles as the
version of the address and as the ETag.

Who sees it. A person without a photo of their own shows the profile picture of the linked login,
if there is one. The own photo is shown to others only with the consent "Foto in Tutti" (#715,
``consents.allows``); the keeper (``mitglieder.bearbeiten``) and the person themselves always see
it, marked "keine Einwilligung" while the consent is missing. Every page, the API and the list ask
``photo_view`` / ``photo_views``, so the rule lives here once. A change writes an event to the
history of the person (the fact only) and, when the member made it, a notice for the keeper.
Nothing here commits; the caller owns the transaction.
"""

import secrets
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import BinaryIO, Literal

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.avatars import (
    MAX_PICTURE_BYTES,
    PICTURE_MEDIA_TYPES,
    prepare_upload,
    stored_picture_key,
)
from tutti.config import Settings
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.history.service import record_event
from tutti.models import ChangeGroup, ConsentKind, QuotaMetric, RegisterPerson, User
from tutti.modules.mitglieder.changes import note_change
from tutti.modules.mitglieder.consents import granted_ids
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.quotas.usage import book, ensure_room
from tutti.responses import file_with_etag

# The browser revalidates every time (cheap with the ETag), so a withdrawn consent hides the photo
# at once instead of after a day in the cache
PHOTO_HEADERS = {"Cache-Control": "private, no-cache"}
PhotoSource = Literal["register", "profile"]


@dataclass(frozen=True)
class PhotoView:
    """The photo a viewer gets for a person.

    :param source: ``register`` for the photo of the card index, ``profile`` for the profile
        picture of the linked login.
    :param consent: Whether the person consented to "Foto in Tutti"; always ``True`` for a profile
        picture (the member chose it for the whole of Tutti).
    :param version: Token for the address (``?v=``) and the ETag; changes with every new picture.
    """

    source: PhotoSource
    consent: bool
    version: str


def photo_key_for(
    account_id: uuid.UUID, person_id: uuid.UUID, picture_type: str, token: str | None = None
) -> str:
    """Builds the storage key of the photo of a person.

    :param account_id: The club.
    :param person_id: The person.
    :param picture_type: ``png``, ``jpg`` or ``webp``.
    :param token: Version token; random when left out (the load test seed passes a fixed one).
    :return: Key ``accounts/<account>/register/<person>/photo-<token>.<type>``.
    """
    token = token or secrets.token_hex(6)
    return f"accounts/{account_id}/register/{person_id}/photo-{token}.{picture_type}"


def photo_key(person: RegisterPerson, picture_type: str) -> str:
    """Builds a fresh storage key for the photo of a person.

    :param person: The person.
    :param picture_type: ``png``, ``jpg`` or ``webp``.
    :return: Key ``accounts/<account>/register/<person>/photo-<token>.<type>`` with a random token.
    """
    return photo_key_for(person.account_id, person.id, picture_type)


def _parts(key: str) -> tuple[str, str]:
    """Splits a stored key into its version token and its picture type.

    :param key: Key as ``photo_key`` built it.
    :return: Token and type.
    """
    name = key.rsplit("/", 1)[-1].removeprefix("photo-")
    token, _dot, picture_type = name.rpartition(".")
    return token, picture_type


def read_photo_upload(content_stream: BinaryIO, limit: int = MAX_PICTURE_BYTES) -> bytes:
    """Reads an uploaded picture into memory, one byte more than the limit allows.

    :param content_stream: The ``file`` of an ``UploadFile``.
    :param limit: Largest accepted size.
    :return: The bytes; ``avatars.prepare_upload`` refuses them when they are too many.
    """
    return content_stream.read(limit + 1)


def store_photo(
    db: Session,
    settings: Settings,
    person: RegisterPerson,
    content: bytes,
    *,
    group_id: uuid.UUID | None = None,
    max_bytes: int = MAX_PICTURE_BYTES,
) -> None:
    """Checks a picture and stores it as the photo of a person, without history and notice.

    Also used by the demo and load test seeds, which write no events of their own.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quotas.
    :param person: The person.
    :param content: The uploaded bytes.
    :param group_id: Group the storage booking belongs to, for the statistics.
    :param max_bytes: Largest accepted size of the upload.
    :raises RejectedUploadError: When the file is no usable picture (message for the user).
    :raises QuotaExceededError: When the storage of the account is full.
    """
    prepared, picture_type = prepare_upload(content, max_bytes)
    # Replacing a photo by a smaller one needs no room, so a full storage never blocks that
    if not person.photo_key or len(prepared) > person.photo_size_bytes:
        ensure_room(db, settings, person.account_id, QuotaMetric.STORAGE)
    store = file_store(settings)
    key = photo_key(person, picture_type)
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, prepared)
    old_key, old_size = person.photo_key, person.photo_size_bytes
    person.photo_key = key
    person.photo_size_bytes = len(prepared)
    book(
        db,
        person.account_id,
        QuotaMetric.STORAGE,
        len(prepared) - old_size,
        group_id=group_id,
        ref=f"register-photo:{person.id}",
    )
    if old_key:
        delete_after_commit(db, store, [old_key])


def set_photo(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    content: bytes,
    *,
    by_member: bool,
    max_bytes: int = MAX_PICTURE_BYTES,
) -> None:
    """Stores a photo for a person and replaces the previous one; the change is recorded.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store and the quotas.
    :param ctx: Group context of the request (its user is recorded, its group owns the event).
    :param person: The person.
    :param content: The uploaded bytes.
    :param by_member: ``True`` when the person changes their own photo: the keeper gets a notice.
    :param max_bytes: Largest accepted size of the upload.
    :raises RejectedUploadError: When the file is no usable picture (message for the user).
    :raises QuotaExceededError: When the storage of the account is full.
    """
    store_photo(db, settings, person, content, group_id=ctx.group.id, max_bytes=max_bytes)
    _record(db, ctx, person, by_member)


def delete_photo(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    *,
    by_member: bool,
) -> bool:
    """Removes the photo of a person.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param person: The person.
    :param by_member: ``True`` when the person removes their own photo.
    :return: ``True`` when there was a photo.
    """
    if not person.photo_key:
        return False
    drop_photo_file(db, settings, person, group_id=ctx.group.id)
    _record(db, ctx, person, by_member)
    return True


def drop_photo_file(
    db: Session, settings: Settings, person: RegisterPerson, *, group_id: uuid.UUID | None = None
) -> None:
    """Empties the photo columns, gives the bytes back to the storage counter and drops the file.

    Also used when a person is deleted. The file goes after the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param person: The person.
    :param group_id: Group the booking belongs to, for the statistics.
    """
    key, size = person.photo_key, person.photo_size_bytes
    if not key:
        return
    person.photo_key = None
    person.photo_size_bytes = 0
    book(
        db,
        person.account_id,
        QuotaMetric.STORAGE,
        -size,
        group_id=group_id,
        ref=f"register-photo:{person.id}",
    )
    delete_after_commit(db, file_store(settings), [key])


def _record(db: Session, ctx: GroupContext, person: RegisterPerson, by_member: bool) -> None:
    """Writes the history event of a photo change (the fact only) and the notice for the keeper.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param by_member: Whether the person made the change themselves.
    """
    db.flush()
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={"photo": [None, None]},
    )
    if by_member:
        note_change(db, person, ChangeGroup.PHOTO, ctx.user.id)
    db.flush()


def _view(
    person: RegisterPerson,
    consent: bool,
    picture: tuple[str | None, str | None] | None,
    sees_all: bool,
) -> PhotoView | None:
    """Decides which photo a viewer gets, from facts already loaded.

    :param person: The person.
    :param consent: Whether "Foto in Tutti" is granted.
    :param picture: Checksum and type of the profile picture of the linked login, ``None`` without
        a login.
    :param sees_all: The viewer is the keeper or the person themselves.
    :return: The photo to show, ``None`` when there is none for this viewer.
    """
    if person.photo_key and (consent or sees_all):
        return PhotoView("register", consent, _parts(person.photo_key)[0])
    if person.photo_key:
        # A photo without the consent is hidden, also the profile picture does not stand in for it
        return None
    if picture is not None and picture[0] and picture[1]:
        return PhotoView("profile", True, picture[0][:12])
    return None


def photo_view(
    db: Session, person: RegisterPerson, *, sees_all: bool, user: User | None = None
) -> PhotoView | None:
    """Tells which photo of one person the viewer gets.

    :param db: Database session.
    :param person: The person.
    :param sees_all: ``True`` for the keeper and for the person themselves: they see the photo of
        the card index also without the consent.
    :param user: The linked login when the caller has it loaded; loaded here otherwise.
    :return: The photo, ``None`` when there is none to show.
    """
    consent = bool(person.photo_key) and person.id in granted_ids(
        db, [person.id], ConsentKind.PHOTO_TUTTI
    )
    if user is None and person.user_id is not None:
        user = db.get(User, person.user_id)
    picture = (user.picture_sha256, user.picture_type) if user is not None else None
    return _view(person, consent, picture, sees_all)


def photo_views(
    db: Session, people: Collection[RegisterPerson], *, sees_all: bool
) -> dict[uuid.UUID, PhotoView]:
    """Tells which photo each person of a page gets, with two queries however many there are.

    :param db: Database session.
    :param people: The people of the page.
    :param sees_all: ``True`` for the keeper.
    :return: The photo by person id; people without one to show are missing.
    """
    with_photo = [p.id for p in people if p.photo_key]
    consents = granted_ids(db, with_photo, ConsentKind.PHOTO_TUTTI) if with_photo else set()
    user_ids = {p.user_id for p in people if p.user_id is not None}
    pictures = (
        {
            uid: (sha, kind)
            for uid, sha, kind in db.execute(
                select(User.id, User.picture_sha256, User.picture_type).where(User.id.in_(user_ids))
            )
        }
        if user_ids
        else {}
    )
    found: dict[uuid.UUID, PhotoView] = {}
    for person in people:
        view = _view(person, person.id in consents, pictures.get(person.user_id), sees_all)
        if view is not None:
            found[person.id] = view
    return found


def photo_response(
    request: Request, db: Session, person: RegisterPerson, view: PhotoView
) -> Response:
    """Sends the picture a ``PhotoView`` names, with an ETag.

    :param request: Current request, its app holds the settings.
    :param db: Database session.
    :param person: The person.
    :param view: What ``photo_view`` returned.
    :return: The picture, or 304 when the browser has it already.
    :raises FileNotFoundError: When the file is gone from the store.
    """
    settings: Settings = request.app.state.settings
    store = file_store(settings)
    if view.source == "register" and person.photo_key:
        _token, picture_type = _parts(person.photo_key)
        return file_with_etag(
            request,
            store,
            person.photo_key,
            PICTURE_MEDIA_TYPES[picture_type],
            view.version,
            PHOTO_HEADERS,
        )
    user = db.get(User, person.user_id) if person.user_id else None
    key = stored_picture_key(settings, user) if user is not None else None
    if user is None or key is None or user.picture_type is None or user.picture_sha256 is None:
        raise FileNotFoundError(str(person.id))
    return file_with_etag(
        request,
        store,
        key,
        PICTURE_MEDIA_TYPES[user.picture_type],
        user.picture_sha256,
        PHOTO_HEADERS,
    )
