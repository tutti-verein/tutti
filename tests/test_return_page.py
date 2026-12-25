# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the page that color mode, language and the hints lead back to (#1318).

A refused form is answered with a page under the address of the form. That address takes only the
submission, so a link back to it would end on an error page.
"""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy.orm import Session

import tutti
from tests.accounting_helpers import Books
from tests.factories import make_project
from tests.helpers import log_in
from tests.test_ausschuss_bylaws_admin import (  # noqa: F401 (fixture)
    READ,
    TEMPLATES,
    group,
    make_draft,
    with_permissions,
)
from tests.test_buchhaltung_audit_pages import AUDITS, PAGES, audit_of, books, user_of  # noqa: F401
from tests.test_buchhaltung_budget_pages import log_in_as
from tests.test_organisation_shifts import FEST, ORG, Plan, join
from tutti.config import Settings
from tutti.models import Group, OnboardingState, Role
from tutti.modules import module_template_dirs
from tutti.return_page import return_page

HOST = "http://testserver"
ID = "3e5d1178-b8ee-457e-af54-ca55ce06a1e5"
ORG_X = "/g/x/organisation"
VERSION = f"/g/x/committee/bylaws/{ID}/versions/{ID}"


def next_of(page: Response, action: str) -> str:
    """Reads where a form of the page leads back to.

    :param page: Answer with the page.
    :param action: Address the form is sent to.
    :return: The value of its field ``next``.
    """
    forms = re.findall(rf'<form[^>]*action="{re.escape(action)}".*?</form>', page.text, re.S)
    assert forms, f"no form for {action}"
    found = {re.search(r'name="next" value="([^"]*)"', form) for form in forms}
    values = {each[1] for each in found if each}
    assert len(values) == 1, values
    return values.pop()


def assert_leads_back(client: TestClient, page: Response, expected: str) -> None:
    """Checks the forms of the user menu on a page and follows both.

    :param client: Test client of the person.
    :param page: Answer with the page.
    :param expected: Path the forms have to lead back to.
    """
    for action, field, value in (
        ("/color-mode", "mode", "dark"),
        ("/language", "language", "de"),
    ):
        target = next_of(page, action)
        assert target == expected, action
        answer = client.post(action, data={field: value, "next": target})
        assert answer.status_code == 200, action
        assert answer.request.method == "GET" and answer.url.path == expected.split("?")[0]


def request_of(app: FastAPI, method: str, target: str, referer: str | None = None) -> Request:
    """Builds a request without sending it.

    :param app: App under test.
    :param method: HTTP method.
    :param target: Path with optional query.
    :param referer: Header ``Referer``, missing when ``None``.
    :return: The request.
    """
    path, _, query = target.partition("?")
    headers = [(b"host", b"testserver")]
    if referer is not None:
        headers.append((b"referer", referer.encode("latin-1")))
    return Request(
        {
            "type": "http",
            "method": method,
            "scheme": "http",
            "server": ("testserver", 80),
            "path": path,
            "query_string": query.encode(),
            "headers": headers,
            "app": app,
        }
    )


# --- Refused forms ------------------------------------------------------------------------------


@pytest.mark.parametrize("sends_referer", [True, False])
def test_a_refused_paragraph_leads_back_to_the_draft(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    sends_referer: bool,
) -> None:
    """With the header the page before counts, without it the page above the address."""
    _bylaw, draft = make_draft(db_session, group)
    user = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    user.onboarding = OnboardingState.WELCOME
    db_session.commit()
    log_in(client, user, settings)
    page = f"/g/beispiel/committee/bylaws/{draft.bylaw_id}/versions/{draft.id}"
    headers = {"Referer": HOST + page} if sends_referer else {}
    form = {"stamp": "old", "number": "9", "heading": "Neu", "text": "Neu"}

    answer = client.post(f"{page}/sections", data=form, headers=headers)

    assert answer.status_code == 409
    assert next_of(answer, "/me/onboarding") == page
    assert_leads_back(client, answer, page)
    # Sent again from the refused page: the header now names the address of the form
    again = client.post(
        f"{page}/sections", data=form, headers={"Referer": f"{HOST}{page}/sections"}
    )
    assert again.status_code == 409
    assert_leads_back(client, again, page)


def test_a_refused_note_of_the_auditors_leads_back_to_the_entry(
    client: TestClient,
    books: Books,  # noqa: F811
) -> None:
    """The query of the page before stays, the page above the address knows none."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    client.post(AUDITS, data={"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)})
    path = f"{AUDITS}/{audit_of(books).id}/entries"
    page = f"{PAGES}/entries/{entry.id}"
    old = {"state": "question", "text": "Mit Beleg?", "version": "7"}

    answer = client.post(
        f"{path}/{entry.id}/mark", data=old, headers={"Referer": f"{HOST}{page}?a=1&b=2"}
    )

    assert answer.status_code == 409
    for action in ("/color-mode", "/language"):
        assert next_of(answer, action) == f"{page}?a=1&amp;b=2"
    # Sent again from the refused page: the entries of the audit are the page above that address
    again = {"Referer": f"{HOST}{path}/{entry.id}/mark"}
    answer = client.post(f"{path}/{entry.id}/mark", data=old, headers=again)
    assert_leads_back(client, answer, path)


def test_a_refused_shift_leads_back_to_its_form(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
) -> None:
    """The form is sent to the page above its own, the way back leads to the form."""
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    project = make_project(db_session, group, "Sommerfest", event_starts_on=FEST)
    plan = Plan(db_session, group, project)
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    url = f"{ORG}/shifts/{plan.morning.id}"
    form = {"area_id": str(plan.kasse.id), "day_id": str(plan.morning.day_id)}
    form |= {"starts_at": "10:00", "ends_at": "12:00", "needed": "2", "version": "99"}

    answer = client.post(url, data=form, headers={"Referer": f"{HOST}{url}/edit"})

    assert "Deine Eingaben stehen noch da" in answer.text
    assert_leads_back(client, answer, f"{url}/edit")


# --- The page itself ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "target", "referer", "expected"),
    [
        # A page that was opened is the page itself, whatever came before
        ("GET", "/g/x/scores?q=a&page=2", f"{HOST}/g/x/loans", "/g/x/scores?q=a&page=2"),
        # The page before keeps its query
        ("POST", "/g/x/scores", f"{HOST}/g/x/loans?open=1", "/g/x/loans?open=1"),
        ("POST", "/g/x/scores", f"{HOST}/g/x/loans#top", "/g/x/loans"),
        # Foreign, broken or missing: the page above the address of the form
        ("POST", "/g/x/scores", "https://evil.example/g/x/loans", "/g/x/scores"),
        ("POST", f"{VERSION}/sections?a=1", None, VERSION),
        ("POST", "/g/x/scores", "http://[broken", "/g/x/scores"),
        ("POST", "/g/x/scores", "/g/x/loans", "/g/x/scores"),
        ("POST", "/g/x/scores", "http://testserver.evil.example/g/x/loans", "/g/x/scores"),
        ("POST", "/g/x/scores", "http://testserver@evil.example/g/x/loans", "/g/x/scores"),
        # Never a way to another host, also not on an address that exists nowhere
        ("POST", "/g/x/scores", f"{HOST}//evil.example/g", "/"),
        ("POST", "//evil.example/g", None, "/"),
        ("POST", "/nowhere/at/all", None, "/"),
        ("POST", "/g/x/scores", HOST, "/"),
        # An address for submissions only that looks like the id of a page
        ("POST", "/g/x/committee/topics/take", None, "/g/x/committee/topics"),
        ("POST", f"/g/x/inventory/shares/{ID}/delete", None, "/g/x/inventory/shares"),
        # Page and form share the address
        ("POST", f"/g/x/loans/{ID}/handover", None, f"/g/x/loans/{ID}/handover"),
        ("POST", f"{ORG_X}/projects/{ID}/drinks/rest", None, f"{ORG_X}/projects/{ID}/drinks/rest"),
    ],
)  # fmt: skip
def test_the_way_back(
    app: FastAPI, method: str, target: str, referer: str | None, expected: str
) -> None:
    """Only a page of this app counts that can be opened."""
    assert return_page(request_of(app, method, target, referer)) == expected


def test_every_form_has_a_page_to_go_back_to(app: FastAPI) -> None:
    """Without a usable header each address for submissions finds a page above it.

    The parts of the address that are fixed words stay fixed words: ``topics/take`` must not be
    read as the topic "take".
    """
    routes = list(iter_route_contexts(app.routes))
    pages = {
        each.path
        for each in routes
        if "GET" in (each.methods or ()) and not each.path.startswith("/api/")
    }
    shapes = {re.sub(r"\{[^}]*\}", "{}", path) for path in pages}
    wrong = []
    for route in routes:
        if "POST" not in (route.methods or ()) or route.path.startswith("/api/"):
            continue
        shape = re.sub(r"\{[^}]*\}", "{}", route.path)
        found = return_page(request_of(app, "POST", shape.replace("{}", ID)))
        above = found.replace(ID, "{}")
        # Only what belongs to no group ends on the start page, nothing else falls that far
        if above == "/" and not shape.startswith("/g/"):
            continue
        if (
            above == "/"
            or above not in shapes
            or not (shape + "/").startswith(above.rstrip("/") + "/")
        ):
            wrong.append((route.path, found))
    assert not wrong


# --- Templates ----------------------------------------------------------------------------------


def test_no_template_leads_back_to_the_bare_address() -> None:
    """Every field ``next`` comes from ``return_page``, only the login of the demo has its own."""
    folders = [Path(tutti.__file__).parent / "templates", *module_template_dirs()]
    found: dict[str, set[str]] = {}
    for folder in folders:
        for template in folder.rglob("*.html"):
            for field in re.findall(r"<input[^>]*>", template.read_text("utf-8")):
                if 'name="next"' in field:
                    value = re.search(r'value="([^"]*)"', field)
                    name = str(template.relative_to(folder))
                    found.setdefault(name, set()).add(value[1] if value else "")
    assert found.pop("demo/index.html") == {"{{ next_path }}"}
    assert found and set().union(*found.values()) == {"{{ return_page(request) }}"}
