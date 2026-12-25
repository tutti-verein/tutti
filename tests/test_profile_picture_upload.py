# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the own profile picture (#611): upload, checks, shrinking, precedence, switch, API."""

import io

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_profile_picture import PICTURE_URL, SVG, log_in_with, serving
from tutti.avatars import (
    MAX_PICTURE_BYTES,
    PICTURE_SOURCE_IDP,
    PICTURE_SOURCE_MANUAL,
    picture_source,
    prepare_upload,
    refresh_picture,
)
from tutti.config import Settings
from tutti.models import Group, Role, User
from tutti.storage import RejectedUploadError


def picture(
    kind: str = "PNG", size: tuple[int, int] = (64, 64), mode: str = "RGB", **save: object
) -> bytes:
    """Draws a picture and encodes it.

    :param kind: Pillow format name: ``PNG``, ``JPEG`` or ``WEBP``.
    :param size: Width and height.
    :param mode: Pillow mode.
    :param save: Extra arguments of ``Image.save``.
    :return: The encoded file.
    """
    buffer = io.BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode != "L" else 90).save(buffer, kind, **save)
    return buffer.getvalue()


def size_of(content: bytes) -> tuple[int, int]:
    """Reads the pixel size of an encoded picture.

    :param content: The encoded file.
    :return: Width and height.
    """
    with Image.open(io.BytesIO(content)) as image:
        return image.size


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def member(client: TestClient, db_session: Session, settings: Settings, group: Group) -> User:
    """Creates a member and logs them in on the web client.

    :param client: Test client.
    :param db_session: Database session of the test.
    :param settings: Settings of the app under test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Ada Beispiel")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)
    return user


def upload(client: TestClient, content: bytes, name: str = "me.png") -> httpx2.Response:
    """Posts a picture to the profile form.

    :param client: Logged-in test client.
    :param content: File content.
    :param name: File name, which the app must not trust.
    :return: The answer, redirects not followed.
    """
    return client.post(
        "/me/avatar",
        files={"picture": (name, content, "application/octet-stream")},
        data={"next": "/g/beispiel/profile"},
        follow_redirects=False,
    )


@pytest.mark.parametrize(
    ("kind", "extra", "expected"),
    [("PNG", {}, "png"), ("JPEG", {}, "jpg"), ("WEBP", {}, "webp")],
)
def test_allowed_types_are_stored_as_own_picture(
    client: TestClient,
    db_session: Session,
    member: User,
    kind: str,
    extra: dict[str, object],
    expected: str,
) -> None:
    """PNG, JPEG and WebP are accepted by their content, whatever the file is called."""
    response = upload(client, picture(kind, **extra), name="whatever.txt")
    db_session.refresh(member)

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/profile"
    assert member.picture_source == PICTURE_SOURCE_MANUAL
    assert member.picture_type == expected
    assert client.get("/me/avatar").status_code == 200


@pytest.mark.parametrize(
    "content",
    [SVG, b"not an image at all", b"\x89PNG\r\n\x1a\n" + b"broken", b""],
    ids=["svg", "text", "damaged-png", "empty"],
)
def test_refused_files_leave_the_picture_alone(
    client: TestClient, db_session: Session, member: User, content: bytes
) -> None:
    """SVG, damaged and empty files are refused with a message, nothing is stored."""
    response = upload(client, content)
    db_session.refresh(member)

    assert response.status_code == 303
    assert member.picture_type is None
    assert member.picture_source is None
    assert client.get("/me/avatar").status_code == 404


def test_too_large_file_is_refused(client: TestClient, db_session: Session, member: User) -> None:
    """More than 1 MB is refused, even when it is a valid picture."""
    big = picture("PNG", (1200, 1200)) + b"\0" * MAX_PICTURE_BYTES

    upload(client, big)
    db_session.refresh(member)

    assert member.picture_type is None


def test_pixel_bomb_is_refused_before_decoding() -> None:
    """A tiny file that claims a huge picture is refused, not decoded."""
    bomb = picture("PNG", (6000, 6000), mode="L", optimize=True)
    assert len(bomb) < MAX_PICTURE_BYTES

    with pytest.raises(RejectedUploadError):
        prepare_upload(bomb)


def test_large_picture_is_shrunk_and_small_one_is_not_enlarged() -> None:
    """The longer edge is at most 256 px, the shape stays, a small picture stays small."""
    large, large_type = prepare_upload(picture("JPEG", (1000, 500)))
    small, _small_type = prepare_upload(picture("PNG", (48, 48)))

    assert large_type == "jpg"
    assert size_of(large) == (256, 128)
    assert size_of(small) == (48, 48)


@pytest.mark.parametrize("fmt", ["JPEG", "WEBP", "PNG"])
def test_metadata_is_dropped_by_the_redrawing(fmt: str) -> None:
    """The re-encoding drops EXIF and XMP data (JPEG, WebP, PNG), they do not reach the store."""
    image = Image.new("RGB", (40, 40), "red")
    exif = Image.Exif()
    exif[0x010F] = "CameraMaker"
    buffer = io.BytesIO()
    xmp = b"<x:xmpmeta>CameraXmp</x:xmpmeta>"
    if fmt == "PNG":
        # PNG carries XMP as an iTXt chunk, ``save`` has no ``xmp`` argument for it
        info = PngImagePlugin.PngInfo()
        info.add_itxt("XML:com.adobe.xmp", xmp.decode())
        image.save(buffer, fmt, exif=exif, pnginfo=info)
    else:
        image.save(buffer, fmt, exif=exif, xmp=xmp)
    assert b"CameraMaker" in buffer.getvalue()
    assert b"CameraXmp" in buffer.getvalue()

    stored, _kind = prepare_upload(buffer.getvalue())

    assert b"CameraMaker" not in stored
    assert b"CameraXmp" not in stored
    with Image.open(io.BytesIO(stored)) as saved:
        assert len(saved.getexif()) == 0
        assert "xmp" not in saved.info
        assert not saved.getxmp()


def test_palette_png_with_transparency_survives() -> None:
    """A palette PNG with a transparent color is converted, not refused."""
    image = Image.new("P", (20, 20), 0)
    image.info["transparency"] = 0
    buffer = io.BytesIO()
    image.save(buffer, "PNG")

    stored, kind = prepare_upload(buffer.getvalue())

    assert kind == "png"
    assert size_of(stored) == (20, 20)


def test_remove_deletes_the_picture_and_its_source(
    client: TestClient, db_session: Session, settings: Settings, member: User
) -> None:
    """Removing deletes file and columns, the avatar route answers 404 again."""
    upload(client, picture())
    response = client.post(
        "/me/avatar/delete", data={"next": "/g/beispiel/profile"}, follow_redirects=False
    )
    db_session.refresh(member)

    assert response.status_code == 303
    assert member.picture_source is None
    assert member.picture_sha256 is None
    assert not (settings.data_dir / "users" / str(member.id)).exists() or not list(
        (settings.data_dir / "users" / str(member.id)).iterdir()
    )
    assert client.get("/me/avatar").status_code == 404


def test_remove_without_own_picture_is_404(
    client: TestClient, db_session: Session, settings: Settings, member: User
) -> None:
    """A picture of the IdP cannot be removed, the next login would bring it back."""
    log_in_with(db_session, settings, serving(picture()), sub=member.oidc_subject)
    db_session.refresh(member)

    response = client.post("/me/avatar/delete", data={"next": "/"}, follow_redirects=False)

    assert response.status_code == 404


def test_own_picture_wins_over_idp_and_gravatar_over_many_logins(
    db_session: Session, settings: Settings
) -> None:
    """No login replaces or deletes an uploaded picture, with or without claim and fallback."""
    user = make_user(db_session, "Ada")
    stored, kind = prepare_upload(picture("PNG", (30, 30)))
    from tutti.avatars import store_picture

    store_picture(settings, user, stored, kind, PICTURE_SOURCE_MANUAL)
    before = user.picture_sha256
    with_gravatar = settings.model_copy(update={"gravatar_fallback": True})

    for claim, config in ((PICTURE_URL, settings), (None, settings), (PICTURE_URL, with_gravatar)):
        idp = serving(picture("JPEG", (50, 50)))
        refresh_picture(user, claim, config, idp.client)

    assert user.picture_source == PICTURE_SOURCE_MANUAL
    assert user.picture_sha256 == before


def test_after_removal_the_next_login_fetches_the_idp_picture(
    client: TestClient, db_session: Session, settings: Settings, member: User
) -> None:
    """Upload, then remove, then login: the IdP picture comes back with source idp."""
    upload(client, picture("PNG", (30, 30)))
    client.post("/me/avatar/delete", data={"next": "/"}, follow_redirects=False)
    db_session.refresh(member)

    refresh_picture(member, PICTURE_URL, settings, serving(picture("JPEG")).client)

    assert member.picture_source == PICTURE_SOURCE_IDP


def test_profile_page_has_controls_and_names_the_source(client: TestClient, member: User) -> None:
    """The page offers the upload, and after one the removal and the source."""
    before = client.get("/g/beispiel/profile").text
    upload(client, picture())
    after = client.get("/g/beispiel/profile").text

    assert 'action="/me/avatar"' in before
    assert "/me/avatar/delete" not in before
    assert "Das Bild kommt von deinem Anmeldedienst" in before
    assert "/me/avatar/delete" in after
    assert "selbst hochgeladen" in after
    assert picture_source(client.app.state.settings, member) == "manual"


def test_switched_off_hides_controls_and_refuses_uploads_but_allows_removal(
    client: TestClient, db_session: Session, settings: Settings, member: User, app: FastAPI
) -> None:
    """With PROFILE_PICTURE_UPLOAD=false uploads answer 404, an existing picture can still go."""
    upload(client, picture())
    app.state.settings = settings.model_copy(update={"profile_picture_upload": False})

    page = client.get("/g/beispiel/profile").text
    refused = upload(client, picture("JPEG"))
    still_there = client.get("/me/avatar")
    removed = client.post("/me/avatar/delete", data={"next": "/"}, follow_redirects=False)

    assert 'action="/me/avatar"' not in page
    assert "/me/avatar/delete" in page
    assert refused.status_code == 404
    assert still_there.status_code == 200
    assert removed.status_code == 303
    assert client.get("/me/avatar").status_code == 404


def test_anonymous_cannot_upload(client: TestClient) -> None:
    """Without a session the upload does not even reach the check."""
    response = client.post(
        "/me/avatar", files={"picture": ("a.png", picture(), "image/png")}, follow_redirects=False
    )

    assert response.status_code in (303, 401, 403)


# --- API ---


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Installs the fake identity provider for bearer tokens.

    :param app: The app under test.
    :param settings: Settings of the app.
    :return: The fake.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def api_put(client: TestClient, headers: dict[str, str], content: bytes) -> httpx2.Response:
    """Uploads a picture over the API.

    :param client: Test client.
    :param headers: Bearer header.
    :param content: File content.
    :return: The answer.
    """
    return client.put(
        "/api/v1/me/avatar",
        headers=headers,
        files={"file": ("x.bin", content, "application/octet-stream")},
    )


def test_api_put_stores_and_delete_removes(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """PUT stores a shrunk picture and returns its path, GET serves it, DELETE removes it."""
    user = make_user(db_session, "Max")
    headers = bearer(idp.token(sub=user.oidc_subject))

    put = api_put(client, headers, picture("PNG", (800, 800)))
    served = client.get(put.json()["avatar_path"], headers=headers)
    deleted = client.delete("/api/v1/me/avatar", headers=headers)
    again = client.delete("/api/v1/me/avatar", headers=headers)

    assert put.status_code == 200
    assert put.json()["avatar_path"].startswith("/api/v1/me/avatar?v=")
    assert size_of(served.content) == (256, 256)
    assert deleted.status_code == 204
    assert again.status_code == 404
    assert client.get("/api/v1/me/avatar", headers=headers).status_code == 404


@pytest.mark.parametrize("content", [SVG, b"nothing", b""], ids=["svg", "text", "empty"])
def test_api_put_refuses_bad_files_with_422(
    client: TestClient, idp: FakeIdp, db_session: Session, content: bytes
) -> None:
    """Rejected files answer 422 like the other upload routes."""
    user = make_user(db_session, "Max")

    response = api_put(client, bearer(idp.token(sub=user.oidc_subject)), content)

    assert response.status_code == 422


def test_api_put_refuses_too_large_file_with_422(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """More than 1 MB answers 422."""
    user = make_user(db_session, "Max")
    big = picture("PNG") + b"\0" * MAX_PICTURE_BYTES

    assert api_put(client, bearer(idp.token(sub=user.oidc_subject)), big).status_code == 422


def test_api_switched_off_answers_404_for_put_but_not_for_delete(
    client: TestClient, idp: FakeIdp, db_session: Session, settings: Settings, app: FastAPI
) -> None:
    """The switch hides the upload route, the removal of an existing picture stays."""
    user = make_user(db_session, "Max")
    headers = bearer(idp.token(sub=user.oidc_subject))
    assert api_put(client, headers, picture()).status_code == 200
    app.state.settings = settings.model_copy(update={"profile_picture_upload": False})

    assert api_put(client, headers, picture()).status_code == 404
    assert client.delete("/api/v1/me/avatar", headers=headers).status_code == 204


def test_api_only_touches_the_own_picture(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """Another user's picture is neither changed nor removed by a token of someone else."""
    owner = make_user(db_session, "Eva")
    other = make_user(db_session, "Max")
    api_put(client, bearer(idp.token(sub=owner.oidc_subject)), picture())
    other_headers = bearer(idp.token(sub=other.oidc_subject))

    assert client.delete("/api/v1/me/avatar", headers=other_headers).status_code == 404
    db_session.refresh(owner)
    assert owner.picture_source == PICTURE_SOURCE_MANUAL


def test_api_needs_a_token(client: TestClient) -> None:
    """PUT and DELETE need a Bearer token."""
    assert client.put("/api/v1/me/avatar", files={"file": ("a", b"x")}).status_code == 401
    assert client.delete("/api/v1/me/avatar").status_code == 401


def test_upload_is_rate_limited(
    client: TestClient, db_session: Session, settings: Settings, app: FastAPI, member: User
) -> None:
    """The upload counts against the ``upload`` limit like other uploads."""
    from tutti.ratelimit import Limit

    app.state.settings = settings.model_copy(update={"rate_limits_enabled": True})
    app.state.rate_limits = {**app.state.rate_limits, "upload": Limit(1, 60)}

    first = upload(client, picture())
    second = upload(client, picture())

    assert first.status_code == 303
    assert second.status_code == 429
