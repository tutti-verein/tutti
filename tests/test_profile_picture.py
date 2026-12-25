# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the profile picture from the identity provider: fetch, checks, storage, delivery."""

import asyncio
import hashlib
import logging
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in, sent_to_login
from tutti.auth.oidc import PartialClaims, read_claims, sign_in
from tutti.avatars import (
    MAX_PICTURE_BYTES,
    avatar_url,
    gravatar_url,
    picture_directory,
    picture_source,
    refresh_picture,
)
from tutti.config import Settings
from tutti.models import Group, Role, User

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
OTHER_PNG = b"\x89PNG\r\n\x1a\n" + b"\1" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\0" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>'
PICTURE_URL = "http://idp.test/api/users/abc/profile-picture.png"

Handler = Callable[[httpx2.Request], httpx2.Response]


class FakeIdp:
    """A fake identity provider that answers picture requests and counts them."""

    def __init__(self, handler: Handler) -> None:
        """Wraps a handler in an HTTP client with a fake transport.

        :param handler: Function that answers a request, or raises like a broken network.
        """
        self.requests: list[httpx2.Request] = []
        self.client = httpx2.Client(transport=httpx2.MockTransport(self._answer))
        self._handler = handler

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        """Records the request and lets the handler answer it.

        :param request: Request of the app.
        :return: The answer of the handler.
        """
        self.requests.append(request)
        return self._handler(request)


def serving(content: bytes, **headers: str) -> FakeIdp:
    """Creates an identity provider that always answers 200 with the given content.

    :param content: Body of the answer.
    :param headers: Extra headers of the answer.
    :return: The fake.
    """
    return FakeIdp(lambda request: httpx2.Response(200, content=content, headers=headers))


def log_in_with(
    db: Session, settings: Settings, idp: FakeIdp, picture: object = PICTURE_URL, sub: str = "abc"
) -> User:
    """Runs the sign-in of a login with a ``picture`` claim and the fake identity provider.

    :param db: Database session of the test.
    :param settings: Settings of the app under test.
    :param idp: Fake identity provider that serves the picture.
    :param picture: Value of the ``picture`` claim, ``None`` leaves the claim out.
    :param sub: Subject of the user.
    :return: The user of the login.
    """
    claims = {"sub": sub, "email": "ada@example.org", "name": "Ada", "groups": []}
    if picture is not None:
        claims["picture"] = picture
    return sign_in(db, claims, settings, idp.client)


def files_of(settings: Settings, user: User) -> list[str]:
    """Lists the file names stored for the picture of a user.

    :param settings: Settings with the data directory.
    :param user: User whose directory is listed.
    :return: Sorted names, empty when the directory does not exist.
    """
    directory = picture_directory(settings, user)
    return sorted(path.name for path in directory.iterdir()) if directory.exists() else []


def test_picture_is_fetched_checked_and_stored(db_session: Session, settings: Settings) -> None:
    """The first login stores file, checksum, type and time of the fetch."""
    idp = serving(PNG)

    user = log_in_with(db_session, settings, idp)

    assert [str(request.url) for request in idp.requests] == [PICTURE_URL]
    assert user.picture_type == "png"
    assert user.picture_sha256 is not None
    assert user.picture_fetched_at is not None
    assert files_of(settings, user) == ["avatar.png"]
    assert (picture_directory(settings, user) / "avatar.png").read_bytes() == PNG


@pytest.mark.parametrize(("content", "kind"), [(PNG, "png"), (JPEG, "jpg"), (WEBP, "webp")])
def test_type_comes_from_the_content_not_from_the_header(
    content: bytes, kind: str, db_session: Session, settings: Settings
) -> None:
    """A wrong content type of the IdP does not matter, the bytes decide.

    :param content: Synthetic image.
    :param kind: Expected stored type.
    """
    user = log_in_with(db_session, settings, serving(content, **{"content-type": "text/html"}))

    assert user.picture_type == kind


def test_unchanged_picture_is_not_written_again(db_session: Session, settings: Settings) -> None:
    """The checksum recognizes the same picture, the file keeps its timestamp."""
    user = log_in_with(db_session, settings, serving(PNG))
    path = picture_directory(settings, user) / "avatar.png"
    first_write = path.stat().st_mtime_ns
    first_check = user.picture_fetched_at

    again = log_in_with(db_session, settings, serving(PNG))

    assert again.id == user.id
    assert path.stat().st_mtime_ns == first_write
    assert again.picture_fetched_at >= first_check


def test_changed_picture_replaces_the_file_even_when_the_type_differs(
    db_session: Session, settings: Settings
) -> None:
    """A new picture in another format leaves exactly one file."""
    user = log_in_with(db_session, settings, serving(PNG))
    old_checksum = user.picture_sha256

    user = log_in_with(db_session, settings, serving(JPEG))

    assert user.picture_type == "jpg"
    assert user.picture_sha256 != old_checksum
    assert files_of(settings, user) == ["avatar.jpg"]


def test_missing_claim_deletes_the_stored_picture(db_session: Session, settings: Settings) -> None:
    """When the IdP has no picture any more, none stays."""
    user = log_in_with(db_session, settings, serving(PNG))

    user = log_in_with(db_session, settings, serving(PNG), picture=None)

    assert user.picture_sha256 is None
    assert user.picture_type is None
    assert files_of(settings, user) == []


def test_unasked_provider_keeps_the_stored_picture(db_session: Session, settings: Settings) -> None:
    """A login whose claims could not be completed says nothing about the picture (#1043)."""
    idp = serving(PNG)
    user = log_in_with(db_session, settings, idp)
    claims = PartialClaims({"sub": "abc", "email": "ada@example.org", "name": "Ada", "groups": []})

    sign_in(db_session, claims, settings, idp.client)

    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]


def test_foreign_host_is_ignored_and_logged(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """The claim is not trusted: no request leaves for another host, the previous picture stays."""
    user = log_in_with(db_session, settings, serving(PNG))
    idp = serving(OTHER_PNG)

    with caplog.at_level(logging.WARNING):
        user = log_in_with(db_session, settings, idp, picture="http://169.254.169.254/latest/x.png")

    assert idp.requests == []
    assert "not on the host of the issuer" in caplog.text
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]


@pytest.mark.parametrize(
    "url",
    [
        "http://idp.test:8080/pic.png",
        "https://idp.test/pic.png",
        "http://idp.test.evil.example/pic.png",
        "http://user@evil.example/pic.png",
        "ftp://idp.test/pic.png",
        "//idp.test/pic.png",
        "/api/pic.png",
        "not a url",
    ],
)
def test_only_the_origin_of_the_issuer_is_fetched(
    url: str, db_session: Session, settings: Settings
) -> None:
    """Scheme, host and port must all match the issuer.

    :param url: Address from the claim that must not be fetched.
    """
    idp = serving(PNG)

    user = log_in_with(db_session, settings, idp, picture=url)

    assert idp.requests == []
    assert user.picture_type is None


def test_address_on_the_issuer_with_its_default_port_is_fetched(
    db_session: Session, settings: Settings
) -> None:
    """``:80`` is the same origin as ``http://idp.test``."""
    idp = serving(PNG)

    user = log_in_with(db_session, settings, idp, picture="http://IDP.test:80/pic.png")

    assert len(idp.requests) == 1
    assert user.picture_type == "png"


@pytest.mark.parametrize(
    "idp",
    [
        pytest.param(serving(b"x" * (MAX_PICTURE_BYTES + 1)), id="too large"),
        pytest.param(serving(PNG, **{"content-length": str(MAX_PICTURE_BYTES + 1)}), id="declared"),
        pytest.param(serving(SVG, **{"content-type": "image/png"}), id="svg"),
        pytest.param(serving(b"GIF89a" + b"\0" * 64), id="gif"),
        pytest.param(serving(b"<html>Login</html>"), id="html"),
        pytest.param(FakeIdp(lambda request: httpx2.Response(404)), id="status 404"),
        pytest.param(FakeIdp(lambda request: httpx2.Response(500)), id="status 500"),
        pytest.param(
            FakeIdp(
                lambda request: httpx2.Response(302, headers={"location": "http://evil.test/x"})
            ),
            id="redirect",
        ),
    ],
)
def test_bad_answers_keep_the_previous_picture(
    idp: FakeIdp, db_session: Session, settings: Settings
) -> None:
    """Too large, no image, SVG, errors and redirects: the login goes on, the old picture stays.

    :param idp: Fake identity provider with a bad answer.
    """
    user = log_in_with(db_session, settings, serving(PNG))
    checksum = user.picture_sha256

    user = log_in_with(db_session, settings, idp)

    assert user.picture_sha256 == checksum
    assert files_of(settings, user) == ["avatar.png"]
    # A redirect is not followed: exactly one request, to the address of the claim
    assert [str(request.url) for request in idp.requests] == [PICTURE_URL]


def test_bad_first_picture_leaves_the_user_without_one(
    db_session: Session, settings: Settings
) -> None:
    """A rejected picture of a new user stores nothing, the login still creates the user."""
    user = log_in_with(db_session, settings, serving(SVG))

    assert user.id is not None
    assert user.picture_type is None
    assert files_of(settings, user) == []


def raise_timeout(request: httpx2.Request) -> httpx2.Response:
    """Answers like an IdP that does not respond in time.

    :param request: The request that times out.
    :raises httpx2.ReadTimeout: Always.
    """
    raise httpx2.ReadTimeout("too slow", request=request)


def test_timeout_does_not_stop_the_login(db_session: Session, settings: Settings) -> None:
    """An IdP that answers too slowly costs the picture, not the login."""
    user = log_in_with(db_session, settings, serving(PNG))

    user = log_in_with(db_session, settings, FakeIdp(raise_timeout))

    assert user.picture_type == "png"
    assert db_session.scalar(select(User).where(User.id == user.id)) is not None


def test_switched_off_fetching_deletes_pictures_and_does_not_ask(
    db_session: Session, settings: Settings
) -> None:
    """With OIDC_FETCH_PICTURE off the next login deletes the picture and asks nobody."""
    user = log_in_with(db_session, settings, serving(PNG))
    off = settings.model_copy(update={"oidc_fetch_picture": False})
    idp = serving(PNG)

    user = log_in_with(db_session, off, idp)

    assert idp.requests == []
    assert user.picture_type is None
    assert files_of(settings, user) == []


def test_picture_is_read_from_the_id_token_without_asking_userinfo() -> None:
    """The claim in the ID token is enough."""

    class Idp:
        async def userinfo(self, token: dict) -> dict:
            raise AssertionError("userinfo must not be asked")

    token = {"userinfo": {"sub": "abc", "email": "a@b.c", "groups": [], "picture": PICTURE_URL}}

    claims = asyncio.run(read_claims(Idp(), token, want_picture=True))

    assert claims["picture"] == PICTURE_URL


def test_missing_picture_claim_is_taken_from_userinfo() -> None:
    """Like email and groups, the picture falls back to the userinfo endpoint."""

    class Idp:
        async def userinfo(self, token: dict) -> dict:
            return {"sub": "abc", "picture": PICTURE_URL}

    token = {"userinfo": {"sub": "abc", "email": "a@b.c", "groups": []}}

    claims = asyncio.run(read_claims(Idp(), token, want_picture=True))

    assert claims["picture"] == PICTURE_URL


@pytest.mark.parametrize(
    "error",
    [httpx2.ConnectError("down"), KeyError("userinfo_endpoint"), ValueError("bad json")],
    ids=["unreachable", "no userinfo endpoint", "bad answer"],
)
def test_failing_userinfo_only_costs_the_picture(error: Exception) -> None:
    """With only the picture missing, a broken userinfo endpoint does not stop the login.

    :param error: What the userinfo request raises; Authlib raises a KeyError without endpoint.
    """

    class Idp:
        async def userinfo(self, token: dict) -> dict:
            raise error

    token = {"userinfo": {"sub": "abc", "email": "a@b.c", "groups": []}}

    claims = asyncio.run(read_claims(Idp(), token, want_picture=True))

    assert "picture" not in claims


def test_userinfo_is_not_asked_for_the_picture_when_fetching_is_off() -> None:
    """Without the feature no extra request goes to the IdP."""

    class Idp:
        async def userinfo(self, token: dict) -> dict:
            raise AssertionError("userinfo must not be asked")

    token = {"userinfo": {"sub": "abc", "email": "a@b.c", "groups": []}}

    claims = asyncio.run(read_claims(Idp(), token, want_picture=False))

    assert "picture" not in claims


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def test_own_picture_is_served_with_etag_and_cache_headers(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """The own picture comes from the app, a repeated request answers 304."""
    user = log_in_with(db_session, settings, serving(PNG))
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    response = client.get("/me/avatar")
    again = client.get("/me/avatar", headers={"If-None-Match": response.headers["etag"]})

    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["etag"] == f'"{user.picture_sha256}"'
    assert "max-age" in response.headers["cache-control"]
    assert "private" in response.headers["cache-control"]
    assert again.status_code == 304


def test_user_without_picture_gets_404(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """No picture, no file: the initials are shown instead."""
    log_in(client, make_user(db_session), settings)

    assert client.get("/me/avatar").status_code == 404


def test_anonymous_visitor_is_sent_to_login(client: TestClient) -> None:
    """The picture is no public file."""
    response = client.get("/me/avatar", follow_redirects=False)

    assert sent_to_login(response)


def test_member_sees_the_picture_of_another_member_of_the_group(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """Pictures of others go through the membership in the same group."""
    other = log_in_with(db_session, settings, serving(JPEG), sub="other")
    membership = add_member(db_session, group, other, Role.MEMBER)
    viewer = make_user(db_session, "Max")
    add_member(db_session, group, viewer, Role.MEMBER)
    log_in(client, viewer, settings)

    response = client.get(f"/g/beispiel/members/{membership.id}/avatar")

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"


def test_membership_of_another_group_gives_404(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """A picture is reachable only through the own group, not with a foreign membership id."""
    foreign_group = make_group(db_session, "fremd")
    stranger = log_in_with(db_session, settings, serving(PNG), sub="stranger")
    foreign_membership = add_member(db_session, foreign_group, stranger, Role.MEMBER)
    viewer = make_user(db_session, "Max")
    add_member(db_session, group, viewer, Role.MEMBER)
    log_in(client, viewer, settings)

    assert client.get(f"/g/beispiel/members/{foreign_membership.id}/avatar").status_code == 404
    assert client.get(f"/g/fremd/members/{foreign_membership.id}/avatar").status_code == 404


def test_member_without_picture_gives_404(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """Members without a picture show their initials."""
    other = make_user(db_session, "Eva")
    membership = add_member(db_session, group, other, Role.MEMBER)
    viewer = make_user(db_session, "Max")
    add_member(db_session, group, viewer, Role.MEMBER)
    log_in(client, viewer, settings)

    assert client.get(f"/g/beispiel/members/{membership.id}/avatar").status_code == 404


def test_avatar_url_names_the_right_route_and_changes_with_the_picture(
    db_session: Session, settings: Settings, group: Group
) -> None:
    """The checksum in the address makes a new picture a new address."""
    user = log_in_with(db_session, settings, serving(PNG))
    membership = add_member(db_session, group, user, Role.MEMBER)
    before = avatar_url(user)

    changed = log_in_with(db_session, settings, serving(OTHER_PNG))

    assert before is not None and before.startswith("/me/avatar?v=")
    assert avatar_url(changed) != before
    assert avatar_url(user, "beispiel", membership) == (
        f"/g/beispiel/members/{membership.id}/avatar?v={user.picture_sha256[:12]}"
    )
    assert avatar_url(make_user(db_session)) is None


def test_menu_and_profile_show_the_picture_or_the_initials(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """With a picture the pages load it from the app, without one they show the initials."""
    with_picture = log_in_with(db_session, settings, serving(PNG))
    add_member(db_session, group, with_picture, Role.MEMBER)
    log_in(client, with_picture, settings)
    page = client.get("/g/beispiel/profile").text
    without = make_user(db_session, "Max Mustermann")
    add_member(db_session, group, without, Role.MEMBER)
    log_in(client, without, settings)
    plain = client.get("/g/beispiel/profile").text

    assert f'src="/me/avatar?v={with_picture.picture_sha256[:12]}"' in page
    assert "Das Bild kommt von deinem Anmeldedienst" in page
    assert "Pocket ID" not in page
    assert "<img" not in plain.split("nw-profile-head", 1)[1].split("</section>", 1)[0]
    assert "MM" in plain


def test_profile_page_says_when_pictures_are_switched_off(
    client: TestClient, db_session: Session, settings: Settings, group: Group, app
) -> None:
    """The note on the profile page follows OIDC_FETCH_PICTURE."""
    app.state.settings = settings.model_copy(
        update={"oidc_fetch_picture": False, "profile_picture_upload": False}
    )
    user = make_user(db_session)
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get("/g/beispiel/profile").text

    assert "abgeschaltet" in page
    assert "Pocket ID" not in page


def test_members_page_shows_pictures_of_members(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """The member list of the administration uses the picture route of the group."""
    editor = make_user(db_session, "Ada")
    add_member(db_session, group, editor, Role.EDITOR)
    other = log_in_with(db_session, settings, serving(PNG), sub="other")
    membership = add_member(db_session, group, other, Role.MEMBER)
    log_in(client, editor, settings)

    page = client.get("/g/beispiel/admin/members").text

    assert f'src="/g/beispiel/members/{membership.id}/avatar?v=' in page


def test_picture_files_stay_inside_the_user_directory(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """The path is built from the user id only, never from the claim."""
    user = log_in_with(db_session, settings, serving(PNG), picture=f"{PICTURE_URL}/../../x.png")

    assert picture_directory(settings, user) == settings.data_dir / "users" / str(user.id)
    assert files_of(settings, user) == ["avatar.png"]


GRAVATAR_HOST = "www.gravatar.com"


def with_gravatar(settings: Settings, fetch_picture: bool = True) -> Settings:
    """Copies the settings with the Gravatar fallback on.

    :param settings: Settings of the app under test.
    :param fetch_picture: Value of ``OIDC_FETCH_PICTURE``.
    :return: The changed copy.
    """
    return settings.model_copy(
        update={"gravatar_fallback": True, "oidc_fetch_picture": fetch_picture}
    )


def test_gravatar_url_hashes_the_trimmed_lowercase_address() -> None:
    """Case and surrounding blanks do not change the address, the hash is SHA-256."""
    digest = hashlib.sha256(b"ada@example.org").hexdigest()

    assert gravatar_url("  Ada@Example.ORG \n") == (
        f"https://www.gravatar.com/avatar/{digest}?s=256&d=404"
    )
    assert gravatar_url("ada@example.org") == gravatar_url("ADA@example.org")
    assert gravatar_url("eva@example.org") != gravatar_url("ada@example.org")


@pytest.mark.parametrize(
    ("fetch", "fallback", "expected"),
    [
        (True, False, "idp"),
        (True, True, "idp_gravatar"),
        (False, True, "gravatar"),
        (False, False, None),
    ],
)
def test_picture_source_follows_the_two_switches(
    fetch: bool, fallback: bool, expected: str | None, settings: Settings
) -> None:
    """The source is named by OIDC_FETCH_PICTURE and GRAVATAR_FALLBACK.

    :param fetch: Value of ``OIDC_FETCH_PICTURE``.
    :param fallback: Value of ``GRAVATAR_FALLBACK``.
    :param expected: Expected source name.
    """
    changed = settings.model_copy(
        update={"oidc_fetch_picture": fetch, "gravatar_fallback": fallback}
    )

    assert picture_source(changed) == expected


def test_gravatar_is_used_when_there_is_no_claim_and_the_fallback_is_on(
    db_session: Session, settings: Settings
) -> None:
    """Without a picture claim the picture of the email address comes from Gravatar."""
    idp = serving(PNG)

    user = log_in_with(db_session, with_gravatar(settings), idp, picture=None)

    assert [str(request.url) for request in idp.requests] == [gravatar_url("ada@example.org")]
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]


def test_no_claim_and_no_fallback_deletes_the_picture_and_asks_nobody(
    db_session: Session, settings: Settings
) -> None:
    """With the fallback off a missing claim leaves no picture, Gravatar is never asked."""
    user = log_in_with(db_session, settings, serving(PNG))
    idp = serving(OTHER_PNG)

    user = log_in_with(db_session, settings, idp, picture=None)

    assert idp.requests == []
    assert user.picture_type is None
    assert files_of(settings, user) == []


def test_gravatar_404_deletes_a_previously_stored_picture(
    db_session: Session, settings: Settings
) -> None:
    """An address without a Gravatar loses the picture stored earlier."""
    user = log_in_with(db_session, settings, serving(PNG))
    idp = FakeIdp(lambda request: httpx2.Response(404))

    user = log_in_with(db_session, with_gravatar(settings), idp, picture=None)

    assert [request.url.host for request in idp.requests] == [GRAVATAR_HOST]
    assert user.picture_sha256 is None
    assert user.picture_type is None
    assert files_of(settings, user) == []


def test_idp_claim_wins_over_gravatar(db_session: Session, settings: Settings) -> None:
    """With a valid claim the IdP is asked and Gravatar is not."""
    idp = serving(PNG)

    user = log_in_with(db_session, with_gravatar(settings), idp)

    assert [str(request.url) for request in idp.requests] == [PICTURE_URL]
    assert user.picture_type == "png"


def test_gravatar_alone_ignores_the_claim_of_the_idp(
    db_session: Session, settings: Settings
) -> None:
    """With OIDC_FETCH_PICTURE off only Gravatar is asked, never the address of the claim."""
    idp = serving(PNG)

    user = log_in_with(db_session, with_gravatar(settings, fetch_picture=False), idp)

    assert [request.url.host for request in idp.requests] == [GRAVATAR_HOST]
    assert user.picture_type == "png"


def test_idp_404_keeps_the_picture_and_does_not_ask_gravatar(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """A 404 of the IdP may be passing: picture stays, no Gravatar request, warning logged."""
    user = log_in_with(db_session, settings, serving(PNG))
    checksum = user.picture_sha256
    idp = FakeIdp(lambda request: httpx2.Response(404))

    with caplog.at_level(logging.WARNING, logger="tutti.avatars"):
        user = log_in_with(db_session, with_gravatar(settings), idp)

    assert [request.url.host for request in idp.requests] == ["idp.test"]
    assert user.picture_sha256 == checksum
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]
    warnings = [r for r in caplog.records if r.name == "tutti.avatars" and r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "Profile picture not fetched" in warnings[0].getMessage()


@pytest.mark.parametrize(
    "handler",
    [lambda request: httpx2.Response(500), raise_timeout],
    ids=["status 500", "timeout"],
)
def test_gravatar_failure_keeps_the_picture(
    handler: Handler, db_session: Session, settings: Settings
) -> None:
    """Only a 404 of Gravatar deletes the picture, an error or a timeout keeps it.

    :param handler: Answer of Gravatar, an error status or a timeout.
    """
    user = log_in_with(db_session, settings, serving(PNG))
    checksum = user.picture_sha256
    idp = FakeIdp(handler)

    user = log_in_with(db_session, with_gravatar(settings), idp, picture=None)

    assert [request.url.host for request in idp.requests] == [GRAVATAR_HOST]
    assert user.picture_sha256 == checksum
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]


@pytest.mark.parametrize("email", [None, ""], ids=["no email", "empty email"])
def test_no_claim_and_no_email_asks_nobody_and_deletes_the_picture(
    email: str | None, db_session: Session, settings: Settings
) -> None:
    """Without claim and email address there is nothing to ask: no request, the picture goes.

    :param email: Email address of the user, missing or empty.
    """
    user = log_in_with(db_session, settings, serving(PNG))
    assert files_of(settings, user) == ["avatar.png"]
    user.email = email
    idp = serving(OTHER_PNG)

    refresh_picture(user, None, with_gravatar(settings), idp.client)

    assert idp.requests == []
    assert user.picture_sha256 is None
    assert user.picture_type is None
    assert files_of(settings, user) == []


@pytest.mark.parametrize(
    ("fetch", "fallback", "text"),
    [
        (True, False, "Das Bild kommt von deinem Anmeldedienst. "),
        (True, True, "Hat er keins, nimmt Tutti das Gravatar"),
        (False, True, "Das Bild kommt von Gravatar zu deiner E-Mail-Adresse"),
        (False, False, "abgeschaltet"),
    ],
)
def test_profile_page_names_the_source_of_the_picture(
    fetch: bool,
    fallback: bool,
    text: str,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    app,
) -> None:
    """The note on the profile page fits the source and never names a product.

    :param fetch: Value of ``OIDC_FETCH_PICTURE``.
    :param fallback: Value of ``GRAVATAR_FALLBACK``.
    :param text: Part of the note that must appear.
    """
    app.state.settings = settings.model_copy(
        update={
            "oidc_fetch_picture": fetch,
            "gravatar_fallback": fallback,
            "profile_picture_upload": False,
        }
    )
    user = make_user(db_session)
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get("/g/beispiel/profile").text

    assert text in page
    assert "Pocket ID" not in page


ENTRA_GRAPH_PHOTO = "https://graph.microsoft.com/v1.0/me/photo/$value"


def avatar_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Collects the warnings of the picture code.

    :param caplog: Log capture of the test.
    :return: Messages of the warnings logged by ``tutti.avatars``.
    """
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "tutti.avatars" and record.levelno == logging.WARNING
    ]


def as_entra(settings: Settings) -> Settings:
    """Copies the settings with ``OIDC_PROVIDER=entra``.

    :param settings: Settings of the app under test.
    :return: The changed copy, issuer and everything else unchanged.
    """
    return settings.model_copy(update={"oidc_provider": "entra"})


def test_foreign_host_with_fallback_asks_gravatar(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """A claim on another host counts as no usable picture: Gravatar is asked, never the host."""
    idp = serving(PNG)

    with caplog.at_level(logging.WARNING, logger="tutti.avatars"):
        user = log_in_with(
            db_session, with_gravatar(settings), idp, picture="http://elsewhere.test/pic.png"
        )

    assert [str(request.url) for request in idp.requests] == [gravatar_url("ada@example.org")]
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]
    assert any("not on the host of the issuer" in text for text in avatar_warnings(caplog))


def test_foreign_host_with_fallback_and_no_email_deletes_the_picture(
    db_session: Session, settings: Settings
) -> None:
    """Like a missing claim: without an address for Gravatar no picture stays."""
    user = log_in_with(db_session, settings, serving(PNG))
    user.email = None
    idp = serving(OTHER_PNG)

    refresh_picture(user, "http://elsewhere.test/pic.png", with_gravatar(settings), idp.client)

    assert idp.requests == []
    assert user.picture_type is None
    assert files_of(settings, user) == []


def test_entra_graph_photo_falls_back_to_gravatar_without_warning(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Entra always names its Graph photo: no request to Graph, Gravatar instead, quiet log."""
    user = log_in_with(db_session, settings, serving(PNG), picture=None)
    idp = serving(PNG)

    with caplog.at_level(logging.WARNING, logger="tutti.avatars"):
        refresh_picture(user, ENTRA_GRAPH_PHOTO, with_gravatar(as_entra(settings)), idp.client)

    assert [request.url.host for request in idp.requests] == [GRAVATAR_HOST]
    assert user.picture_type == "png"
    assert avatar_warnings(caplog) == []


def test_entra_graph_photo_without_fallback_keeps_the_picture_quietly(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Without the fallback the previous picture stays as before, only the warning is gone."""
    user = log_in_with(db_session, settings, serving(PNG))
    checksum = user.picture_sha256
    idp = serving(OTHER_PNG)

    with caplog.at_level(logging.WARNING, logger="tutti.avatars"):
        refresh_picture(user, ENTRA_GRAPH_PHOTO, as_entra(settings), idp.client)

    assert idp.requests == []
    assert user.picture_sha256 == checksum
    assert files_of(settings, user) == ["avatar.png"]
    assert avatar_warnings(caplog) == []


def test_graph_photo_with_another_provider_is_still_logged(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Only with OIDC_PROVIDER=entra is the Graph address expected and passed over quietly."""
    idp = serving(PNG)

    with caplog.at_level(logging.WARNING, logger="tutti.avatars"):
        log_in_with(db_session, settings, idp, picture=ENTRA_GRAPH_PHOTO)

    assert idp.requests == []
    assert any("not on the host of the issuer" in text for text in avatar_warnings(caplog))


GRAPH_HOST = "graph.microsoft.com"
GRAPH_TOKEN = "graph-token-value"
TENANT_ISSUER = "https://login.microsoftonline.com/12345678-1234-1234-1234-123456789abc/v2.0"


def graph_login(
    db: Session,
    settings: Settings,
    idp: FakeIdp,
    token: str | None = GRAPH_TOKEN,
    picture: object = ENTRA_GRAPH_PHOTO,
) -> User:
    """Runs the sign-in of an Entra login that carries a Graph access token.

    :param db: Database session of the test.
    :param settings: Settings with ``OIDC_PROVIDER=entra``.
    :param idp: Fake that answers Graph and Gravatar.
    :param token: Access token of the login, ``None`` for a login without one.
    :param picture: Value of the ``picture`` claim.
    :return: The user of the login.
    """
    claims = {"sub": "abc", "oid": "abc", "email": "ada@example.org", "picture": picture}
    return sign_in(db, claims, settings, idp.client, token)


def by_host(host: str) -> Callable[[Callable[[httpx2.Request], httpx2.Response]], Handler]:
    """Builds a handler that answers Graph and Gravatar differently.

    :param host: Host the wrapped answer is for; every other host answers 404.
    :return: Decorator that turns an answer function into a handler.
    """

    def wrap(answer: Callable[[httpx2.Request], httpx2.Response]) -> Handler:
        """Wraps the answer for one host.

        :param answer: Function that answers a request to the host.
        :return: Handler that sends the other hosts to 404.
        """
        return lambda request: answer(request) if request.url.host == host else httpx2.Response(404)

    return wrap


def test_graph_photo_is_fetched_with_the_token_and_marked_idp(
    db_session: Session, settings: Settings
) -> None:
    """One request to exactly the Graph photo, the token in the header, source idp."""
    idp = serving(PNG)

    user = graph_login(db_session, as_entra(settings), idp)

    assert [str(request.url) for request in idp.requests] == [ENTRA_GRAPH_PHOTO]
    assert idp.requests[0].headers["authorization"] == f"Bearer {GRAPH_TOKEN}"
    assert user.picture_source == "idp"
    assert user.picture_type == "png"
    assert files_of(settings, user) == ["avatar.png"]


def test_graph_token_is_neither_stored_nor_logged(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Not in the log, not in any column of the user, also when the call fails."""
    idp = FakeIdp(lambda request: httpx2.Response(401))

    with caplog.at_level(logging.DEBUG):
        user = graph_login(db_session, as_entra(settings), idp)

    assert GRAPH_TOKEN not in caplog.text
    assert GRAPH_TOKEN not in repr(vars(user))


def test_graph_photo_needs_the_token(db_session: Session, settings: Settings) -> None:
    """A login without access token never calls Graph, the claim is passed over quietly."""
    idp = serving(PNG)

    user = graph_login(db_session, as_entra(settings), idp, token=None)

    assert idp.requests == []
    assert user.picture_type is None


@pytest.mark.parametrize("provider", ["pocketid", "authentik"])
def test_graph_is_only_asked_with_entra(
    provider: str, db_session: Session, settings: Settings
) -> None:
    """The token of another provider is never sent anywhere.

    :param provider: Provider other than Entra.
    """
    idp = serving(PNG)

    graph_login(db_session, settings.model_copy(update={"oidc_provider": provider}), idp)

    assert idp.requests == []


def test_graph_photo_switched_off_keeps_the_quiet_transition(
    db_session: Session, settings: Settings
) -> None:
    """With OIDC_GRAPH_PHOTO off Graph is not asked, the claim counts as before (#610)."""
    idp = serving(PNG)
    off = as_entra(settings).model_copy(update={"oidc_graph_photo": False})

    user = graph_login(db_session, with_gravatar(off), idp)

    assert [request.url.host for request in idp.requests] == [GRAVATAR_HOST]
    assert user.picture_source == "gravatar"


def test_graph_404_falls_back_to_gravatar(db_session: Session, settings: Settings) -> None:
    """No photo in Entra: the next source applies and is marked as such."""
    idp = FakeIdp(by_host(GRAVATAR_HOST)(lambda request: httpx2.Response(200, content=PNG)))

    user = graph_login(db_session, with_gravatar(as_entra(settings)), idp)

    assert [request.url.host for request in idp.requests] == [GRAPH_HOST, GRAVATAR_HOST]
    assert user.picture_source == "gravatar"
    assert user.picture_type == "png"


def test_graph_404_without_fallback_leaves_the_initials(
    db_session: Session, settings: Settings
) -> None:
    """No photo and no Gravatar: no picture, and a stored one of before goes."""
    user = log_in_with(db_session, settings, serving(PNG))
    idp = FakeIdp(lambda request: httpx2.Response(404))

    refresh_picture(user, None, as_entra(settings), idp.client, GRAPH_TOKEN)

    assert [request.url.host for request in idp.requests] == [GRAPH_HOST]
    assert user.picture_type is None
    assert user.picture_source is None
    assert files_of(settings, user) == []


def timeout(request: httpx2.Request) -> httpx2.Response:
    """Answers like an IdP that is too slow.

    :param request: Request of the app.
    :raises httpx2.ReadTimeout: Always.
    """
    raise httpx2.ReadTimeout("slow", request=request)


@pytest.mark.parametrize("failure", [401, 403, 500, "timeout", "svg"])
def test_graph_failure_keeps_the_picture_and_the_login(
    failure: int | str, db_session: Session, settings: Settings
) -> None:
    """401, 403, a timeout or a bad answer: the login runs through, the stored picture stays.

    Gravatar is not asked, because there still is a picture.

    :param failure: Status code, ``timeout`` or ``svg`` for a refused content.
    """
    user = log_in_with(db_session, settings, serving(PNG))
    checksum = user.picture_sha256
    if failure == "timeout":
        idp = FakeIdp(timeout)
    elif failure == "svg":
        idp = serving(SVG)
    else:
        idp = FakeIdp(lambda request: httpx2.Response(int(failure)))

    user = graph_login(db_session, with_gravatar(as_entra(settings)), idp)

    assert [request.url.host for request in idp.requests] == [GRAPH_HOST]
    assert user.picture_sha256 == checksum
    assert files_of(settings, user) == ["avatar.png"]


def test_graph_failure_without_picture_tries_gravatar(
    db_session: Session, settings: Settings
) -> None:
    """Missing consent and no picture yet: Gravatar still gives the member a picture."""
    idp = FakeIdp(
        lambda request: (
            httpx2.Response(200, content=PNG)
            if request.url.host == GRAVATAR_HOST
            else httpx2.Response(403)
        )
    )

    user = graph_login(db_session, with_gravatar(as_entra(settings)), idp)

    assert [request.url.host for request in idp.requests] == [GRAPH_HOST, GRAVATAR_HOST]
    assert user.picture_source == "gravatar"


def test_graph_photo_is_not_replaced_by_gravatar_on_the_next_login(
    db_session: Session, settings: Settings
) -> None:
    """The IdP picture comes before Gravatar: a found photo ends the search."""
    idp = serving(PNG)
    gravatar = with_gravatar(as_entra(settings))

    graph_login(db_session, gravatar, idp)
    user = graph_login(db_session, gravatar, idp)

    assert [request.url.host for request in idp.requests] == [GRAPH_HOST, GRAPH_HOST]
    assert user.picture_source == "idp"


def test_manual_picture_is_never_touched(db_session: Session, settings: Settings) -> None:
    """Several logins by any provider or fallback neither replace nor delete the own picture."""
    user = log_in_with(db_session, settings, serving(PNG))
    user.picture_source = "manual"
    checksum = user.picture_sha256
    idp = serving(OTHER_PNG)

    for provider_settings in (
        settings,
        as_entra(settings),
        with_gravatar(as_entra(settings)),
        with_gravatar(settings, fetch_picture=False),
        settings.model_copy(update={"oidc_fetch_picture": False}),
    ):
        user = graph_login(db_session, provider_settings, idp)
        refresh_picture(user, None, provider_settings, idp.client)
        refresh_picture(user, "http://elsewhere.test/x.png", provider_settings, idp.client)

    assert idp.requests == []
    assert user.picture_source == "manual"
    assert user.picture_sha256 == checksum
    assert files_of(settings, user) == ["avatar.png"]


def test_source_follows_the_order_idp_then_gravatar(
    db_session: Session, settings: Settings
) -> None:
    """The claim is marked idp; without a claim Gravatar takes over and is marked as such."""
    idp = serving(PNG)

    user = log_in_with(db_session, with_gravatar(settings), idp)
    assert user.picture_source == "idp"

    refresh_picture(user, None, with_gravatar(settings), idp.client)

    assert user.picture_source == "gravatar"


def settings_for(settings: Settings, provider: str, **extra: object) -> Settings:
    """Builds validated settings for a provider, as the start of the app does.

    :param settings: Settings of the app under test, supply database and data directory.
    :param provider: Value of ``OIDC_PROVIDER``.
    :param extra: Further settings, e.g. ``oidc_graph_photo`` or ``oidc_scopes``.
    :return: Settings with the provider defaults applied.
    """
    issuer = {
        "entra": TENANT_ISSUER,
        "authentik": "http://idp.test/application/o/tutti/",
    }.get(provider, "http://idp.test")
    return Settings(
        _env_file=None,
        base_url="http://testserver",
        database_url=settings.database_url,
        secret_key="test-secret-key",
        data_dir=settings.data_dir,
        oidc_issuer=issuer,
        oidc_client_id="tutti",
        oidc_client_secret="test-client-secret",
        oidc_provider=provider,
        source_url="https://example.org/tutti",
        **extra,
    )


def test_login_scope_user_read_only_with_entra_and_the_setting(settings: Settings) -> None:
    """User.Read is asked with Entra by default, not when switched off, not elsewhere."""
    assert settings_for(settings, "entra").oidc_scopes == [
        "openid",
        "profile",
        "email",
        "User.Read",
    ]
    assert settings_for(settings, "entra", oidc_graph_photo=False).oidc_scopes == [
        "openid",
        "profile",
        "email",
    ]
    assert settings_for(settings, "entra", oidc_fetch_picture=False).oidc_scopes == [
        "openid",
        "profile",
        "email",
    ]
    for provider in ("pocketid", "authentik", "authelia", "generic"):
        assert "User.Read" not in settings_for(settings, provider).oidc_scopes


def test_operator_scopes_win_over_the_graph_scope(settings: Settings) -> None:
    """OIDC_SCOPES set by the operator is used as given, User.Read is not added."""
    entra = settings_for(settings, "entra", oidc_scopes="openid profile")

    assert entra.oidc_scopes == ["openid", "profile"]


def test_login_requests_the_scope_and_api_scopes_stay_clean(settings: Settings) -> None:
    """The web login sends User.Read to the IdP; the scopes of the native app do not get it."""
    from tutti.auth.oidc import build_oauth

    entra = settings_for(settings, "entra")

    assert "User.Read" in build_oauth(entra).idp.client_kwargs["scope"].split()
    assert "User.Read" not in entra.oidc_api_scopes
