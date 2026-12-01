# SPDX-License-Identifier: AGPL-3.0-or-later
"""Profile pictures from the identity provider (U5), with Gravatar as optional fallback (#237).

At every login the app reads the ``picture`` claim and fetches the image on the server side, so
the browser never talks to the IdP and the IdP learns nothing about who looks at whose picture.
The picture is stored under ``DATA_DIR/users/<user_id>/`` and served by the app itself.

The address in the claim is not trusted: only addresses on the origin of ``OIDC_ISSUER`` are
fetched, redirects are not followed, the answer is limited in time and size and judged by its
content (PNG, JPEG or WebP, never SVG). A failure never stops the login, the previous picture
stays. Without a claim, or with ``OIDC_FETCH_PICTURE`` off, the stored picture is deleted
unless the Gravatar fallback below provides one.

Some providers have no picture at all (Microsoft Entra ID). With ``GRAVATAR_FALLBACK`` the app
then asks Gravatar for the picture of the email address, also on the server side and with the
same checks; an address without Gravatar deletes the stored picture. A 404 from the IdP keeps
the previous picture, the claim may point to a picture that is only gone for a moment.
"""

import hashlib
import logging
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import Membership, User
from tutti.models.base import utc_now

logger = logging.getLogger(__name__)

MAX_PICTURE_BYTES = 1024 * 1024
PICTURE_TIMEOUT_SECONDS = 5.0
PICTURE_MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
# The browser asks again only after a day, a changed picture gets a new address (?v=checksum)
PICTURE_HEADERS = {"Cache-Control": "private, max-age=86400"}


# Fixed host, the address is built here and never taken from a claim. d=404 answers 404 for an
# address without a picture instead of a generated one.
GRAVATAR_URL = "https://www.gravatar.com/avatar/{digest}?s=256&d=404"


class RejectedPictureError(Exception):
    """A picture that must not be stored; the message is meant for the log, not for the user."""


class MissingPictureError(RejectedPictureError):
    """The source answered 404: it has no picture for this user."""


def detect_picture_type(content: bytes) -> str | None:
    """Detects the image type from its first bytes, SVG and everything else is refused.

    :param content: Content of the fetched file.
    :return: ``png``, ``jpg`` or ``webp``; ``None`` for any other content.
    """
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return None


def origin_of(url: str) -> tuple[str, str, int | None] | None:
    """Reduces an address to scheme, host and port, so two addresses can be compared.

    :param url: Absolute address.
    :return: Scheme, lower-case host and port, ``None`` for an address without host.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    default_port = 443 if parts.scheme == "https" else 80
    return parts.scheme, parts.hostname.lower(), port or default_port


def is_allowed_picture_url(url: str, issuer: str) -> bool:
    """Tells whether the address of a picture lies on the origin of the identity provider.

    Scheme, host and port must match, so a manipulated claim cannot make the server ask internal
    addresses and an HTTPS issuer cannot be downgraded to HTTP.

    :param url: Address from the ``picture`` claim.
    :param issuer: ``OIDC_ISSUER``.
    :return: ``True`` when the origins are equal.
    """
    picture_origin = origin_of(url)
    return picture_origin is not None and picture_origin == origin_of(issuer)


def fetch_picture(client: httpx2.Client, url: str) -> tuple[bytes, str]:
    """Fetches a picture without following redirects and without reading more than the limit.

    :param client: HTTP client, its timeout applies to every step.
    :param url: Address on the origin of the IdP or of Gravatar, checked by the caller.
    :return: Content and detected type.
    :raises MissingPictureError: For status 404.
    :raises RejectedPictureError: For another status than 200, a too large file or content that
        is no PNG, JPEG or WebP.
    :raises httpx2.HTTPError: When the source cannot be reached or answers too slowly.
    """
    with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code == 404:
            raise MissingPictureError("status 404")
        if response.status_code != 200:
            raise RejectedPictureError(f"status {response.status_code}")
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_PICTURE_BYTES:
            raise RejectedPictureError("file too large")
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MAX_PICTURE_BYTES:
                raise RejectedPictureError("file too large")
    picture_type = detect_picture_type(bytes(content))
    if picture_type is None:
        raise RejectedPictureError("not a PNG, JPEG or WebP image")
    return bytes(content), picture_type


def gravatar_url(email: str) -> str:
    """Builds the Gravatar address of an email address.

    :param email: Address of the user.
    :return: The address with the SHA-256 hash of the trimmed, lower-case address.
    """
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return GRAVATAR_URL.format(digest=digest)


def picture_source(settings: Settings) -> str | None:
    """Names where the profile pictures of this installation come from, for the profile page.

    :param settings: Settings with ``OIDC_FETCH_PICTURE`` and ``GRAVATAR_FALLBACK``.
    :return: ``idp``, ``idp_gravatar``, ``gravatar`` or ``None`` when pictures are off.
    """
    if settings.oidc_fetch_picture:
        return "idp_gravatar" if settings.gravatar_fallback else "idp"
    return "gravatar" if settings.gravatar_fallback else None


def picture_directory(settings: Settings, user: User) -> Path:
    """Returns where the local backend keeps the picture of a user.

    :param settings: Settings with the data directory.
    :param user: User whose picture is meant.
    :return: Directory ``DATA_DIR/users/<user_id>``.
    """
    return settings.data_dir / "users" / str(user.id)


def picture_key(user: User, picture_type: str) -> str:
    """Builds the storage key of a picture.

    :param user: User whose picture is meant.
    :param picture_type: ``png``, ``jpg`` or ``webp``.
    :return: Key ``users/<user_id>/avatar.<type>``.
    """
    return f"users/{user.id}/avatar.{picture_type}"


def stored_picture_key(settings: Settings, user: User) -> str | None:
    """Returns the key of the stored picture if the file is really there.

    :param settings: Settings naming the file store.
    :param user: User whose picture is meant.
    :return: The key, ``None`` when the user has no picture or the file is missing.
    """
    if user.picture_type is None:
        return None
    key = picture_key(user, user.picture_type)
    return key if file_store(settings).size(key) is not None else None


def delete_picture(settings: Settings, user: User) -> None:
    """Deletes the stored picture and empties the columns of the user.

    :param settings: Settings with the data directory.
    :param user: User whose picture is deleted, not committed here.
    """
    store = file_store(settings)
    for picture_type in PICTURE_MEDIA_TYPES:
        store.delete(picture_key(user, picture_type))
    user.picture_sha256 = None
    user.picture_type = None
    user.picture_fetched_at = None


def store_picture(settings: Settings, user: User, content: bytes, picture_type: str) -> None:
    """Writes a picture and replaces the previous one, even when its type differs.

    The store writes the file atomically, so a reader never sees half a file.

    :param settings: Settings with the data directory.
    :param user: User the picture belongs to, not committed here.
    :param content: Checked content of the picture.
    :param picture_type: Type detected from the content.
    """
    store = file_store(settings)
    store.write_bytes(picture_key(user, picture_type), content)
    for other_type in PICTURE_MEDIA_TYPES.keys() - {picture_type}:
        store.delete(picture_key(user, other_type))
    user.picture_sha256 = hashlib.sha256(content).hexdigest()
    user.picture_type = picture_type
    user.picture_fetched_at = utc_now()


def refresh_picture(
    user: User, claim: object, settings: Settings, client: httpx2.Client | None = None
) -> None:
    """Brings the stored picture in line with this login: the ``picture`` claim, else Gravatar.

    :param user: User who just logged in, changes are committed by the caller.
    :param claim: Value of the ``picture`` claim, anything but a non-empty string counts as none.
    :param settings: Settings with the issuer, the data directory, ``OIDC_FETCH_PICTURE`` and
        ``GRAVATAR_FALLBACK``.
    :param client: HTTP client for the fetch; tests pass one with a fake transport.
    """
    address = claim.strip() if isinstance(claim, str) else ""
    from_gravatar = False
    if settings.oidc_fetch_picture and address:
        if not is_allowed_picture_url(address, settings.oidc_issuer):
            # On purpose no Gravatar here: the IdP does name a picture, the previous one stays
            logger.warning(
                "Picture claim ignored, not on the host of the issuer: %s", address[:200]
            )
            return
    elif settings.gravatar_fallback and user.email:
        address = gravatar_url(user.email)
        from_gravatar = True
    else:
        # No picture from the IdP (any more) and no fallback: nothing of it may stay
        if user.picture_type is not None:
            delete_picture(settings, user)
        return

    own_client = client is None
    http = client or httpx2.Client(timeout=PICTURE_TIMEOUT_SECONDS)
    try:
        content, picture_type = fetch_picture(http, address)
    except MissingPictureError as error:
        # Gravatar answers 404 (d=404) when the address has no picture (any more), so the stored
        # one goes like a removed claim. A 404 of the IdP may be passing and keeps the picture.
        if not from_gravatar:
            logger.warning("Profile picture not fetched: %r", error)
            return
        if user.picture_type is not None:
            delete_picture(settings, user)
        return
    except (httpx2.HTTPError, RejectedPictureError) as error:
        # The login goes on, the previous picture stays
        logger.warning("Profile picture not fetched: %r", error)
        return
    finally:
        if own_client:
            http.close()

    if hashlib.sha256(content).hexdigest() == user.picture_sha256 and stored_picture_key(
        settings, user
    ):
        # Same picture as before: the file stays, only the time of the check moves on
        user.picture_fetched_at = utc_now()
        return
    store_picture(settings, user, content, picture_type)


def avatar_url(
    user: User, group_slug: str | None = None, membership: Membership | None = None
) -> str | None:
    """Builds the address of a profile picture for a template.

    Pictures of other people go through their membership in the group of the page, the own one
    through its own address. The checksum in the address gives a changed picture a new address,
    so the browser may keep the old one for a day.

    :param user: User whose picture is shown.
    :param group_slug: Slug of the group of the page, for a picture of another member.
    :param membership: Membership of ``user`` in that group.
    :return: The address, ``None`` when the user has no picture and the initials are shown.
    """
    if user.picture_sha256 is None:
        return None
    version = user.picture_sha256[:12]
    if membership is not None and group_slug is not None:
        return f"/g/{group_slug}/members/{membership.id}/avatar?v={version}"
    return f"/me/avatar?v={version}"
