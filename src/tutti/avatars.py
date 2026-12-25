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

Some providers have no picture the app can fetch (Microsoft Entra ID). With
``GRAVATAR_FALLBACK`` the app then asks Gravatar for the picture of the email address, also on
the server side and with the same checks; an address without Gravatar deletes the stored
picture. A 404 from the IdP keeps the previous picture, the claim may point to a picture that is
only gone for a moment.

A claim on another host than the issuer is never fetched and counts as "no usable picture"
(#610): with ``GRAVATAR_FALLBACK`` Gravatar is asked as if there were no claim, without the
fallback the previous picture stays. Entra ID always names its Microsoft Graph photo
(``https://graph.microsoft.com/v1.0/me/photo/$value``), which only a Graph access token can
fetch; with ``OIDC_PROVIDER=entra`` that address is passed over without a warning in the log.

Since #611 every picture has a source in ``users.picture_source`` and the sources have a fixed
order for all providers: own upload (``manual``, never touched by a login), picture of the
identity provider, Gravatar, none. With ``OIDC_PROVIDER=entra`` and ``OIDC_GRAPH_PHOTO`` the web
login also asks for ``User.Read`` and the photo is fetched from Microsoft Graph with the access
token of that login (only that one address, token neither stored nor logged).

Members can also upload their own picture (#611, ``PROFILE_PICTURE_UPLOAD``): ``prepare_upload``
checks it by its content and shrinks it, ``store_picture`` keeps it with the source ``manual``.
"""

import hashlib
import io
import logging
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from PIL import Image, ImageOps, UnidentifiedImageError

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import Membership, User
from tutti.models.base import utc_now
from tutti.storage import RejectedUploadError

logger = logging.getLogger(__name__)

MAX_PICTURE_BYTES = 1024 * 1024
PICTURE_TIMEOUT_SECONDS = 5.0
PICTURE_MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
# The browser asks again only after a day, a changed picture gets a new address (?v=checksum)
PICTURE_HEADERS = {"Cache-Control": "private, max-age=86400"}

# An uploaded picture (#611) is shrunk to at most this many pixels on its longer edge; the page
# shows it at 72 px, so this is sharp on every screen. Never enlarged, the shape is kept (the
# avatar shows it with ``object-fit: cover``, so nothing needs to be cropped).
UPLOAD_MAX_EDGE = 256
# More pixels than this are refused before they are decoded (decompression bomb, like the logo)
UPLOAD_MAX_PIXELS = 25_000_000
# Quality of a re-encoded JPEG or WebP; the file stays far below the 1 MB limit at 256 px
UPLOAD_QUALITY = 88
UPLOAD_FORMATS = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP"}

# Host of the Microsoft Graph photo that Entra ID names in the picture claim. It needs a Graph
# access token, so it is never fetched and with OIDC_PROVIDER=entra not worth a warning (#610).
ENTRA_GRAPH_HOST = "graph.microsoft.com"

# The one Graph address that is ever fetched with the token of a login (#611): the photo of the
# signed-in member, only with OIDC_PROVIDER=entra and OIDC_GRAPH_PHOTO. Not taken from a claim.
ENTRA_GRAPH_PHOTO_URL = f"https://{ENTRA_GRAPH_HOST}/v1.0/me/photo/$value"

# Values of users.picture_source: uploaded by the member, from the identity provider, Gravatar
PICTURE_SOURCE_MANUAL = "manual"
PICTURE_SOURCE_IDP = "idp"
PICTURE_SOURCE_GRAVATAR = "gravatar"

# Fixed host, the address is built here and never taken from a claim. d=404 answers 404 for an
# address without a picture instead of a generated one.
GRAVATAR_URL = "https://www.gravatar.com/avatar/{digest}?s=256&d=404"


class FetchOutcome(StrEnum):
    """How the fetch of a picture ended: found, no picture at the source (404), or failed."""

    FOUND = "found"
    MISSING = "missing"
    FAILED = "failed"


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


def is_entra_graph_photo(url: str, settings: Settings) -> bool:
    """Tells whether a picture claim is the Microsoft Graph photo that Entra ID always names.

    :param url: Address from the ``picture`` claim.
    :param settings: Settings with ``OIDC_PROVIDER``.
    :return: ``True`` for an HTTPS address on ``graph.microsoft.com`` with ``OIDC_PROVIDER=entra``.
    """
    if settings.oidc_provider != "entra":
        return False
    origin = origin_of(url)
    return origin is not None and origin[:2] == ("https", ENTRA_GRAPH_HOST)


def fetch_picture(
    client: httpx2.Client, url: str, headers: dict[str, str] | None = None
) -> tuple[bytes, str]:
    """Fetches a picture without following redirects and without reading more than the limit.

    :param client: HTTP client, its timeout applies to every step.
    :param url: Address on the origin of the IdP, of Gravatar or the Graph photo, checked by the
        caller.
    :param headers: Extra request headers, e.g. the bearer token for the Graph photo.
    :return: Content and detected type.
    :raises MissingPictureError: For status 404.
    :raises RejectedPictureError: For another status than 200, a too large file or content that
        is no PNG, JPEG or WebP.
    :raises httpx2.HTTPError: When the source cannot be reached or answers too slowly.
    """
    with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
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


def picture_source(settings: Settings, user: User | None = None) -> str | None:
    """Names where the profile picture comes from, for the profile page.

    :param settings: Settings with ``OIDC_FETCH_PICTURE`` and ``GRAVATAR_FALLBACK``.
    :param user: The user of the page; with an own upload (#611) the answer is ``manual``, even
        when uploads were switched off since.
    :return: ``manual``, ``idp``, ``idp_gravatar``, ``gravatar`` or ``None`` when pictures are
        off.
    """
    if user is not None and user.picture_source == PICTURE_SOURCE_MANUAL:
        return PICTURE_SOURCE_MANUAL
    if settings.oidc_fetch_picture:
        return "idp_gravatar" if settings.gravatar_fallback else "idp"
    return "gravatar" if settings.gravatar_fallback else None


def prepare_upload(content: bytes, max_bytes: int = MAX_PICTURE_BYTES) -> tuple[bytes, str]:
    """Checks an uploaded picture by its content and shrinks it for storage (#611).

    The type comes from the first bytes, never from the name (PNG, JPEG or WebP, no SVG). The
    picture is decoded and written again, which drops metadata such as the location of a photo,
    applies the orientation of the camera and caps the longer edge at ``UPLOAD_MAX_EDGE``. A
    smaller picture keeps its size.

    :param content: The uploaded bytes.
    :param max_bytes: Largest accepted size; the stored picture is far smaller in any case.
    :return: The re-encoded picture and its type (``png``, ``jpg`` or ``webp``).
    :raises RejectedUploadError: When the file is too large, no supported image, damaged or has
        too many pixels; the message is meant for the user.
    """
    if len(content) > max_bytes:
        if max_bytes == MAX_PICTURE_BYTES:
            raise RejectedUploadError(_("Das Bild ist zu groß, erlaubt ist 1 MB."))
        allowed = max_bytes // (1024 * 1024)
        raise RejectedUploadError(
            _("Das Bild ist zu groß, erlaubt sind {max} MB.").format(max=allowed)
        )
    picture_type = detect_picture_type(content)
    if picture_type is None:
        raise RejectedUploadError(_("Bitte eine PNG-, JPEG- oder WebP-Datei hochladen."))
    try:
        with Image.open(io.BytesIO(content), formats=[UPLOAD_FORMATS[picture_type]]) as opened:
            if opened.width * opened.height > UPLOAD_MAX_PIXELS:
                raise RejectedUploadError(_("Das Bild hat zu viele Pixel."))
            image = ImageOps.exif_transpose(opened)
            image.thumbnail((UPLOAD_MAX_EDGE, UPLOAD_MAX_EDGE))
            if picture_type == "jpg":
                image = image.convert("RGB")
            elif image.mode not in ("RGB", "RGBA", "L", "LA"):
                image = image.convert("RGBA")
            buffer = io.BytesIO()
            image.save(buffer, format=UPLOAD_FORMATS[picture_type], quality=UPLOAD_QUALITY)
    except (OSError, SyntaxError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise RejectedUploadError(_("Das Bild lässt sich nicht lesen.")) from None
    return buffer.getvalue(), picture_type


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
    user.picture_source = None


def store_picture(
    settings: Settings, user: User, content: bytes, picture_type: str, source: str
) -> None:
    """Writes a picture and replaces the previous one, even when its type differs.

    The store writes the file atomically, so a reader never sees half a file.

    :param settings: Settings with the data directory.
    :param user: User the picture belongs to, not committed here.
    :param content: Checked content of the picture.
    :param picture_type: Type detected from the content.
    :param source: ``manual``, ``idp`` or ``gravatar``; an upload (#611) passes ``manual``.
    """
    store = file_store(settings)
    store.write_bytes(picture_key(user, picture_type), content)
    for other_type in PICTURE_MEDIA_TYPES.keys() - {picture_type}:
        store.delete(picture_key(user, other_type))
    user.picture_sha256 = hashlib.sha256(content).hexdigest()
    user.picture_type = picture_type
    user.picture_fetched_at = utc_now()
    user.picture_source = source


def save_fetched_picture(
    settings: Settings, user: User, content: bytes, picture_type: str, source: str
) -> None:
    """Stores a fetched picture, or only moves the check time on when it is the same as before.

    :param settings: Settings with the data directory.
    :param user: User the picture belongs to, not committed here.
    :param content: Checked content of the picture.
    :param picture_type: Type detected from the content.
    :param source: ``idp`` or ``gravatar``, recorded in ``users.picture_source``.
    """
    user.picture_source = source
    if hashlib.sha256(content).hexdigest() == user.picture_sha256 and stored_picture_key(
        settings, user
    ):
        # Same picture as before: the file stays, only the time of the check moves on
        user.picture_fetched_at = utc_now()
        return
    store_picture(settings, user, content, picture_type, source)


def try_fetch(
    http: httpx2.Client, address: str, headers: dict[str, str] | None = None
) -> tuple[FetchOutcome, tuple[bytes, str] | None]:
    """Fetches a picture and turns every failure into an outcome, so nothing stops the login.

    :param http: HTTP client with the timeout.
    :param address: Address to fetch, checked by the caller.
    :param headers: Extra request headers (the Graph token); never logged.
    :return: ``FOUND`` with content and type, ``MISSING`` when the source answered 404, ``FAILED``
        for anything else (status, size, content, timeout, network).
    """
    try:
        return FetchOutcome.FOUND, fetch_picture(http, address, headers)
    except MissingPictureError:
        return FetchOutcome.MISSING, None
    except (httpx2.HTTPError, RejectedPictureError) as error:
        # The login goes on; the message names the failure, never the headers
        logger.warning("Profile picture not fetched: %r", error)
        return FetchOutcome.FAILED, None


def refresh_picture(
    user: User,
    claim: object,
    settings: Settings,
    client: httpx2.Client | None = None,
    access_token: str | None = None,
) -> None:
    """Brings the stored picture in line with this login (#237, #610, #611).

    Order of the sources, the same for every provider: the picture the member uploaded
    (``picture_source == "manual"``, never touched, neither replaced nor deleted), the picture of
    the identity provider, Gravatar (``GRAVATAR_FALLBACK``), none. The source is recorded in
    ``user.picture_source``.

    The picture of the identity provider is, with ``OIDC_PROVIDER=entra``, ``OIDC_GRAPH_PHOTO``
    and an ``access_token``, the Graph photo; the token is used for this one call and not kept.
    Otherwise it is the ``picture`` claim. A claim on another host than the issuer is not fetched
    and counts as no usable picture (without ``GRAVATAR_FALLBACK`` the previous picture stays);
    the Graph photo that Entra names in the claim is passed over without a warning.

    What a failure means:

    - Graph 404: the member has no photo. The next source applies (Gravatar, else the stored
      picture is deleted like after a removed claim).
    - Any other failure at the IdP (Graph 401 or 403 because the consent is missing or the tenant
      restricts it, timeout, wrong content, a 404 of a claim address): the login goes on and a
      stored picture stays, because the failure may be passing. Only when there is no picture yet
      the next source is tried, so a member without any picture still gets Gravatar.
    - Gravatar 404 deletes the stored picture, any other Gravatar failure keeps it.

    Pictures are not scaled, so a small one is never enlarged.

    :param user: User who just logged in, changes are committed by the caller.
    :param claim: Value of the ``picture`` claim, anything but a non-empty string counts as none.
    :param settings: Settings with the issuer, the provider, the data directory,
        ``OIDC_FETCH_PICTURE``, ``OIDC_GRAPH_PHOTO`` and ``GRAVATAR_FALLBACK``.
    :param client: HTTP client for the fetch; tests pass one with a fake transport.
    :param access_token: Access token of the login for Microsoft Graph, ``None`` without one.
    """
    if user.picture_source == PICTURE_SOURCE_MANUAL:
        return
    own_client = client is None
    http = client or httpx2.Client(timeout=PICTURE_TIMEOUT_SECONDS)
    try:
        refresh_from_sources(http, user, claim, settings, access_token)
    finally:
        if own_client:
            http.close()


def refresh_from_sources(
    http: httpx2.Client,
    user: User,
    claim: object,
    settings: Settings,
    access_token: str | None,
) -> None:
    """Walks the sources after the manual one; see ``refresh_picture`` for the rules.

    :param http: HTTP client with the timeout.
    :param user: User who just logged in, not committed here.
    :param claim: Value of the ``picture`` claim.
    :param settings: Settings of the installation.
    :param access_token: Access token of the login for Microsoft Graph, ``None`` without one.
    """
    address = claim.strip() if isinstance(claim, str) else ""
    foreign_claim = False
    if settings.oidc_fetch_picture:
        outcome = None
        found = None
        if settings.graph_photo_enabled and access_token:
            # Exactly this address, with the token of the login and nowhere else
            outcome, found = try_fetch(
                http, ENTRA_GRAPH_PHOTO_URL, {"Authorization": f"Bearer {access_token}"}
            )
        elif address and is_allowed_picture_url(address, settings.oidc_issuer):
            outcome, found = try_fetch(http, address)
            if outcome is FetchOutcome.MISSING:
                # A claim may point to a picture that is only gone for a moment
                logger.warning("Profile picture not fetched: status 404")
                outcome = FetchOutcome.FAILED
        elif address:
            foreign_claim = True
            if is_entra_graph_photo(address, settings):
                # Entra always names its Graph photo, which needs a Graph token: expected
                logger.debug("Picture claim of Entra ID skipped, Graph photo: %s", address[:200])
            else:
                logger.warning(
                    "Picture claim ignored, not on the host of the issuer: %s", address[:200]
                )
        if outcome is FetchOutcome.FOUND and found is not None:
            save_fetched_picture(settings, user, *found, PICTURE_SOURCE_IDP)
            return
        if outcome is FetchOutcome.FAILED and user.picture_type is not None:
            return

    if settings.gravatar_fallback and user.email:
        outcome, found = try_fetch(http, gravatar_url(user.email))
        if outcome is FetchOutcome.FOUND and found is not None:
            save_fetched_picture(settings, user, *found, PICTURE_SOURCE_GRAVATAR)
            return
        if outcome is FetchOutcome.FAILED:
            return
        # Gravatar answers 404 (d=404) when the address has no picture (any more): it goes
    elif foreign_claim and not settings.gravatar_fallback:
        # Nothing replaces the foreign claim, the previous picture stays
        return
    if user.picture_type is not None:
        # No picture from any source (any more): nothing of it may stay
        delete_picture(settings, user)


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
