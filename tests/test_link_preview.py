# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the generic Open Graph tags in the head of every page (#589)."""

import asyncio
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.requests import Request

from tests.factories import add_member, make_group, make_user
from tests.helpers import CSRF_TOKEN, log_in, sign_session
from tutti.auth.session import LoginRequiredError, redirect_to_login
from tutti.config import Settings
from tutti.main import SESSION_COOKIE_NAME
from tutti.models import Role


def tags(page: str) -> dict[str, str]:
    """Reads the preview-related meta tags of a page.

    :param page: Rendered HTML.
    :return: Map from property or name to content.
    """
    found = re.findall(
        r'<meta (?:property|name)="((?:og|twitter):[a-z_:]+|description)" content="([^"]*)"', page
    )
    return dict(found)


def test_logged_out_page_carries_the_generic_tags(client: TestClient, app: FastAPI) -> None:
    """The page crawlers can reach without a login has all tags, with absolute https URLs."""
    app.state.settings = app.state.settings.model_copy(
        update={"base_url": "https://tutti.example.org/", "instance_name": "Exampleton"}
    )
    page = client.get("/auth/logged-out?token=secret").text
    found = tags(page)

    assert found["og:title"] == found["og:site_name"] == found["twitter:title"] == "Exampleton"
    assert found["og:type"] == "website"
    assert found["twitter:card"] == "summary"
    assert re.fullmatch(
        r"https://tutti\.example\.org/static/icons/petrol/icon-512\.png\?v=[0-9a-f]{12}",
        found["og:image"],
    )
    assert found["twitter:image"] == found["og:image"]
    assert found["og:url"] == "https://tutti.example.org/auth/logged-out"
    assert found["description"] == found["og:description"] == found["twitter:description"]


def test_signed_in_page_shows_no_page_content(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Group name and page title stay out of the tags, also for signed-in people."""
    group = make_group(db_session, "geheimname")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get("/g/geheimname?x=token").text
    found = tags(page)

    assert found["og:title"] == settings.instance_name
    assert "?" not in found["og:url"]
    assert found["og:url"].endswith("/g/geheimname")
    for value in found.values():
        assert group.name not in value


def test_anonymous_page_call_gets_the_interim_page(client: TestClient, app: FastAPI) -> None:
    """A protected page answers anonymous GETs with tags and a link a script follows to login."""
    app.state.settings = app.state.settings.model_copy(
        update={"base_url": "https://tutti.example.org", "instance_name": "Exampleton"}
    )
    response = client.get("/g/geheimname/scores?q=token&x=1", follow_redirects=False)
    page = response.text
    found = tags(page)
    login = "/auth/login?next=%2Fg%2Fgeheimname%2Fscores%3Fq%3Dtoken%26x%3D1"

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert found["og:title"] == "Exampleton"
    assert found["og:url"] == "https://tutti.example.org/g/geheimname/scores"
    # The "&" of the next parameter is escaped in HTML, the browser reads it back; the script
    # follows this link, there is no meta refresh a crawler could follow to the identity provider
    link = re.search(r'<a href="([^"]*)"[^>]*data-login-redirect', page)
    assert link is not None
    assert link.group(1).replace("&amp;", "&") == login
    assert "http-equiv" not in page
    assert "js/login-redirect.js" in page
    assert "<script>" not in page
    assert "noindex" in page
    # Nothing of the page shows up besides the target the visitor asked for
    assert "geheimname" not in "".join(v for k, v in found.items() if k != "og:url")
    assert "geheimname" not in page.split("<title>")[1].split("</title>")[0]


def test_interim_page_keeps_the_next_check(client: TestClient) -> None:
    """The target of the login is the checked local path, nothing else."""
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200
    assert 'href="/auth/login?next=%2F"' in response.text


def test_unsafe_next_targets_fall_back_to_the_root(app: FastAPI) -> None:
    """Targets that a browser reads as another host never reach the link the script follows."""
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "app": app,
            "session": {},
        }
    )
    for evil in ("//evil.example", "/\\evil.example", "/\t/evil.example"):
        response = asyncio.run(redirect_to_login(request, LoginRequiredError(evil)))
        page = bytes(response.body).decode()

        assert 'href="/auth/login?next=%2F"' in page
        assert "evil" not in page


def test_htmx_and_form_calls_keep_the_redirect(client: TestClient, settings: Settings) -> None:
    """htmx requests still get HX-Redirect, other methods the 303."""
    htmx = client.get("/", headers={"HX-Request": "true"}, follow_redirects=False)
    assert htmx.status_code == 200
    assert htmx.headers["hx-redirect"] == "/auth/login?next=%2F"
    assert "og:title" not in htmx.text

    # A session with a CSRF token but without a user, as a visitor with a stale login has
    client.cookies.set(
        SESSION_COOKIE_NAME,
        sign_session({"csrf_token": CSRF_TOKEN}, settings),
        domain="testserver.local",
    )
    post = client.post("/g/x/scores", data={"csrf_token": CSRF_TOKEN}, follow_redirects=False)
    assert post.status_code == 303
    assert post.headers["location"] == "/auth/login?next=%2F"


def test_api_calls_keep_their_answer(client: TestClient) -> None:
    """The API answers anonymous calls with 401, not with a page."""
    response = client.get("/api/v1/accounts", follow_redirects=False)

    assert response.status_code == 401
    assert "og:title" not in response.text


def test_crawler_gets_the_tags_in_the_first_answer(client: TestClient, app: FastAPI) -> None:
    """Telegram and WhatsApp see status 200, the generic tags and no redirect of any kind (#589).

    The crawlers send no cookie. Whatever they follow (a redirect, a meta refresh) must not lead
    away from the tags, so the answer carries them and nothing else points elsewhere.
    """
    app.state.settings = app.state.settings.model_copy(
        update={"base_url": "https://tutti.example.org", "instance_name": "Exampleton"}
    )
    for agent in ("TelegramBot (like TwitterBot)", "WhatsApp/2.23.20.0 A"):
        response = client.get(
            "/g/geheimname/scores", headers={"user-agent": agent}, follow_redirects=False
        )
        found = tags(response.text)

        assert response.status_code == 200
        assert "location" not in response.headers
        assert "http-equiv" not in response.text
        assert found["og:title"] == "Exampleton"
        assert found["og:image:width"] == found["og:image:height"] == "512"
        assert found["og:image:type"] == "image/png"
        assert found["og:locale"] == "de_DE"


def test_preview_locale_follows_the_language_of_the_request(client: TestClient) -> None:
    """A crawler asking for English gets ``en_US``, everyone else ``de_DE`` (#589)."""
    english = client.get(
        "/g/geheimname/scores", headers={"accept-language": "en"}, follow_redirects=False
    )
    german = client.get(
        "/g/geheimname/scores", headers={"accept-language": "de"}, follow_redirects=False
    )

    assert tags(english.text)["og:locale"] == "en_US"
    assert tags(german.text)["og:locale"] == "de_DE"
