# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the shared list "Alle meine Aufgaben" of the core (#597).

The page and the API collect the open tasks of the member from every module that gives some
(organisation and committee), sorted by due day; the sidebar entry appears with two sources only;
rights (200, 403 does not exist here, 404), the module switch and the isolation between members.
Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tests.test_ausschuss_meetings_api import idp  # noqa: F401 - fake IdP
from tests.test_ausschuss_mine import a_task
from tutti.config import Settings
from tutti.models import Group

PAGE = "/g/beispiel/mine/tasks"
API = "/api/v1/g/beispiel/mine/tasks"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


def test_page_lists_the_tasks_of_both_modules_by_due_day(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Organisation and committee tasks of the member, the next due first, nobody else's."""
    anna = sign_in(client, settings, db_session, group, "organisation.eigene", "ausschuss.eigene")
    project = make_project(db_session, group, "Sommerfest")
    make_task(
        db_session, project, "Bühne bauen", assignee_membership_id=anna.id, due_on=date(2031, 6, 1)
    )
    make_task(
        db_session, project, "Fremde Aufgabe", assignee_name="Ben Gast", due_on=date(2031, 1, 1)
    )
    a_task(db_session, group, anna, title="Angebot einholen", due_on=date(2031, 3, 1))
    a_task(db_session, group, "Ben Gast", title="Fremder Punkt")

    response = client.get(PAGE)

    assert response.status_code == 200
    text = response.text
    assert text.index("Angebot einholen") < text.index("Bühne bauen")
    assert "Fremde Aufgabe" not in text and "Fremder Punkt" not in text
    assert "/g/beispiel/committee/mine#task-" in text
    assert "Aufgaben aus Organisation und Ausschuss</p>" in text
    assert "/g/beispiel/organisation/mine#task-" in text


def test_api_lists_the_tasks_with_module_and_context(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """The API gives module, id, title, day, status, context and path."""
    from tests.api_helpers import api_member, bearer
    from tests.test_ausschuss_meetings_api import give

    anna = api_member(db_session, group)
    give(db_session, group, anna, "organisation.eigene", "ausschuss.eigene")
    project = make_project(db_session, group, "Sommerfest")
    make_task(
        db_session, project, "Bühne bauen", assignee_membership_id=anna.id, due_on=date(2031, 6, 1)
    )
    a_task(db_session, group, anna, title="Angebot einholen", due_on=date(2031, 3, 1))
    headers = bearer(idp.token())

    response = client.get(API, headers=headers)

    assert response.status_code == 200
    tasks = response.json()["tasks"]
    assert [(t["module"], t["title"], t["due_on"], t["status"]) for t in tasks] == [
        ("ausschuss", "Angebot einholen", "2031-03-01", "open"),
        ("organisation", "Bühne bauen", "2031-06-01", "open"),
    ]
    assert tasks[0]["context"].startswith("Sitzung vom")
    assert tasks[1]["context"] == "Sommerfest"


def test_a_module_that_is_off_or_without_the_right_gives_no_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only the sources the member may use count; none at all is 404."""
    anna = sign_in(client, settings, db_session, group, "ausschuss.eigene")
    project = make_project(db_session, group, "Sommerfest")
    make_task(db_session, project, "Bühne bauen", assignee_membership_id=anna.id)
    a_task(db_session, group, anna, title="Angebot einholen")

    only_committee = client.get(PAGE).text
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()

    assert "Angebot einholen" in only_committee and "Bühne bauen" not in only_committee
    assert client.get(PAGE).status_code == 404


def test_member_without_any_source_and_app_admin_get_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """No right for any module: 404; an app admin without membership too."""
    sign_in(client, settings, db_session, group, "ausschuss.lesen")
    assert client.get(PAGE).status_code == 404
    admin = make_user(db_session, "Ada", is_admin=True)
    log_in(client, admin, settings)
    assert client.get(PAGE).status_code == 404


def test_sidebar_entry_needs_two_sources(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With one source the module's own page is the list; with two the shared entry appears."""
    sign_in(client, settings, db_session, group, "ausschuss.eigene")
    one = client.get("/g/beispiel").text
    user, _membership = with_permissions(
        db_session, group, "Zweite", "ausschuss.eigene", "organisation.eigene"
    )
    log_in(client, user, settings)
    both = client.get("/g/beispiel").text

    assert PAGE not in one and "/g/beispiel/committee/mine" in one
    assert PAGE in both and "Alle Aufgaben" in both


def test_an_unchanged_personal_list_answers_304(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """No offline sync covers these lists, so an app names the version it has (#1064)."""
    from tests.api_helpers import api_member, bearer
    from tests.test_ausschuss_meetings_api import give

    group.enabled_modules = [*group.enabled_modules, "inventar"]
    anna = api_member(db_session, group)
    give(db_session, group, anna, "organisation.eigene", "ausschuss.eigene", "inventar.eigene")
    task = a_task(db_session, group, anna, title="Angebot einholen", due_on=date(2031, 3, 1))
    headers = bearer(idp.token())
    base = "/api/v1/g/beispiel"
    changed = f"{base}/committee/mine/tasks"
    paths = [
        API,
        changed,
        f"{base}/committee/mine/signatures",
        f"{base}/organisation/mine",
        f"{base}/inventory/mine",
    ]

    tags = {}
    for path in paths:
        first = client.get(path, headers=headers)
        assert first.status_code == 200, path
        assert first.headers["cache-control"] == "private, no-cache", path
        tags[path] = first.headers["etag"]
        again = client.get(path, headers={**headers, "If-None-Match": f'"other", W/{tags[path]}'})
        assert (again.status_code, again.content) == (304, b""), path
        assert again.headers["etag"] == tags[path], path

    done = client.patch(f"{changed}/{task.id}", headers=headers, json={"status": "done"})
    assert done.status_code == 200, done.text
    for path in (API, changed):
        response = client.get(path, headers={**headers, "If-None-Match": tags[path]})
        assert response.status_code == 200, path
        assert response.headers["etag"] != tags[path], path
