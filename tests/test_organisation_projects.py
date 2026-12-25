# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the projects of the organisation module (#443): pages, JSON API and input suggestions.

Covers the list with its filters, the project page, create, edit, status, delete and history for
editors and plain members, the isolation between groups, and the same rules through the API.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import HTMX, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, ObjectEvent, PlanningProject, ProjectStatus, Role, TaskStatus
from tutti.modules.organisation.service import (
    PROJECT_KIND,
    MilestoneValues,
    create_milestone,
    set_milestone_reached,
    set_task_status,
)

BASE = "/g/beispiel/organisation/projects"
API = "/api/v1/g/beispiel/organisation/projects"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates a second group ``musterhausen`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "musterhausen")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


def as_role(client: TestClient, settings: Settings, db: Session, group: Group, role: Role) -> None:
    """Logs a new member of the group in with the given level.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: Group to join.
    :param role: ``Role.EDITOR`` holds every right, ``Role.MEMBER`` only reads.
    """
    user = make_user(db, "Nora")
    add_member(db, group, user, role)
    log_in(client, user, settings)


@pytest.fixture
def editor(client: TestClient, settings: Settings, db_session: Session, group: Group) -> None:
    """Logs an editor of the group in."""
    as_role(client, settings, db_session, group, Role.EDITOR)


@pytest.fixture
def member(client: TestClient, settings: Settings, db_session: Session, group: Group) -> None:
    """Logs a plain member of the group in."""
    as_role(client, settings, db_session, group, Role.MEMBER)


def stored(db: Session, name: str) -> PlanningProject | None:
    """Reads a project by name from the database, bypassing cached state.

    :param db: Database session.
    :param name: Name of the project.
    :return: The project or ``None``.
    """
    db.expire_all()
    return db.scalar(select(PlanningProject).where(PlanningProject.name == name))


def status_events(db: Session, project: PlanningProject) -> list[ObjectEvent]:
    """Lists the status events in the history of a project.

    :param db: Database session.
    :param project: The project.
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(
                ObjectEvent.kind == PROJECT_KIND,
                ObjectEvent.object_id == project.id,
                ObjectEvent.event == "status",
            )
            .order_by(ObjectEvent.seq)
        )
    )


# --- Web: reading and permissions -------------------------------------------------------------


@pytest.mark.usefixtures("member")
def test_member_reads_list_and_project_page(db_session: Session, group: Group, client: TestClient):
    """A plain member sees the list and the page of a project."""
    project = make_project(db_session, group, "Sommerfest Beispielstadt")

    listing = client.get(BASE)
    page = client.get(f"{BASE}/{project.id}")

    assert listing.status_code == 200
    assert "Sommerfest Beispielstadt" in listing.text
    assert page.status_code == 200
    assert "Sommerfest Beispielstadt" in page.text


@pytest.mark.usefixtures("member")
def test_member_cannot_write_projects(db_session: Session, group: Group, client: TestClient):
    """A plain member gets 403 on form, create, edit, status, delete and history."""
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    one = f"{BASE}/{project.id}"

    assert client.get(f"{BASE}/new").status_code == 403
    assert client.post(BASE, data={"name": "Neu"}).status_code == 403
    assert client.get(f"{one}/edit").status_code == 403
    assert client.post(one, data={"name": "Neu"}).status_code == 403
    assert client.post(f"{one}/status", data={"status": "done"}).status_code == 403
    assert client.post(f"{one}/delete").status_code == 403
    assert client.get(f"{one}/history").status_code == 403

    db_session.expire_all()
    assert stored(db_session, "Neu") is None
    kept = stored(db_session, "Sommerfest Beispielstadt")
    assert kept is not None
    assert kept.status == ProjectStatus.PLANNING


@pytest.mark.usefixtures("editor")
def test_editor_opens_history_part(db_session: Session, group: Group, client: TestClient):
    """The history part of a project answers 200 for an editor."""
    project = make_project(db_session, group)

    assert client.get(f"{BASE}/{project.id}/history", headers=HTMX).status_code == 200


# --- Web: create, edit ------------------------------------------------------------------------


@pytest.mark.usefixtures("editor")
def test_editor_creates_a_project(db_session: Session, client: TestClient):
    """The form creates the project and redirects (303) to its page."""
    response = client.post(
        BASE,
        data={
            "name": "Herbstkonzert",
            "kind": "event",
            "location": "Stadthalle Beispielstadt",
            "event_starts_on": "2027-10-02",
            "status": "planning",
        },
        follow_redirects=False,
    )

    created = stored(db_session, "Herbstkonzert")
    assert created is not None
    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/{created.id}"
    assert created.location == "Stadthalle Beispielstadt"
    assert created.status == ProjectStatus.PLANNING
    assert client.get(response.headers["location"]).status_code == 200


@pytest.mark.usefixtures("editor")
def test_period_ending_before_start_is_rejected_with_message(
    db_session: Session, client: TestClient
):
    """An event that ends before it starts answers 400, shows the message and stores nothing."""
    response = client.post(
        BASE,
        data={
            "name": "Falsch",
            "kind": "event",
            "event_starts_on": "2027-10-02",
            "event_ends_on": "2027-10-01",
        },
    )

    assert response.status_code == 400
    assert "Das Ende der Veranstaltung liegt vor dem Beginn." in response.text
    assert stored(db_session, "Falsch") is None


@pytest.mark.usefixtures("editor")
def test_project_kind_with_event_day_is_rejected(db_session: Session, client: TestClient):
    """A project (not an event) with an event day answers 400 with the message."""
    response = client.post(
        BASE, data={"name": "Falsch", "kind": "project", "event_starts_on": "2027-10-02"}
    )

    assert response.status_code == 400
    assert "Ein Projekt ohne Veranstaltung hat keinen Veranstaltungstag." in response.text
    assert stored(db_session, "Falsch") is None


@pytest.mark.usefixtures("editor")
def test_edit_updates_the_project(db_session: Session, group: Group, client: TestClient):
    """Posting the edit form stores the new values and redirects to the page."""
    project = make_project(db_session, group, "Sommerfest Beispielstadt")

    response = client.post(
        f"{BASE}/{project.id}",
        data={"name": "Sommerfest Musterhausen", "kind": "event", "status": "planning"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/{project.id}"
    assert stored(db_session, "Sommerfest Musterhausen") is not None
    assert stored(db_session, "Sommerfest Beispielstadt") is None


# --- Web: status, delete ----------------------------------------------------------------------


@pytest.mark.usefixtures("editor")
def test_status_done_stores_day_and_records_event(
    db_session: Session, group: Group, client: TestClient
):
    """Finishing with a day stores ``closed_on`` and writes a status event carrying it."""
    project = make_project(db_session, group)
    day = today() - timedelta(days=2)

    response = client.post(
        f"{BASE}/{project.id}/status",
        data={"status": "done", "closed_on": day.isoformat()},
        follow_redirects=False,
    )

    db_session.expire_all()
    assert response.status_code == 303
    assert project.status == ProjectStatus.DONE
    assert project.closed_on == day
    events = status_events(db_session, project)
    assert events
    assert "closed_on" in events[-1].data


@pytest.mark.usefixtures("editor")
def test_status_with_future_day_is_refused(db_session: Session, group: Group, client: TestClient):
    """A closing day in the future leaves the project unchanged and flashes an error."""
    project = make_project(db_session, group)
    future = today() + timedelta(days=3)

    response = client.post(
        f"{BASE}/{project.id}/status",
        data={"status": "done", "closed_on": future.isoformat()},
    )

    db_session.expire_all()
    assert project.status == ProjectStatus.PLANNING
    assert project.closed_on is None
    assert "Das Datum darf nicht in der Zukunft liegen." in response.text


@pytest.mark.usefixtures("editor")
def test_reopening_clears_closed_on(db_session: Session, group: Group, client: TestClient):
    """Moving a finished project back to planning drops the closing day."""
    project = make_project(db_session, group)
    client.post(f"{BASE}/{project.id}/status", data={"status": "done"})
    db_session.expire_all()
    assert project.closed_on == today()

    client.post(f"{BASE}/{project.id}/status", data={"status": "planning"})

    db_session.expire_all()
    assert project.status == ProjectStatus.PLANNING
    assert project.closed_on is None


@pytest.mark.usefixtures("editor")
def test_delete_removes_the_project(db_session: Session, group: Group, client: TestClient):
    """Deleting redirects to the list and the project is gone."""
    project = make_project(db_session, group, "Versehen")

    response = client.post(f"{BASE}/{project.id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == BASE
    assert stored(db_session, "Versehen") is None


# --- Web: other group -------------------------------------------------------------------------


@pytest.mark.usefixtures("editor")
def test_project_of_another_group_answers_404(
    db_session: Session, other_group: Group, client: TestClient
):
    """A project of another group is not found on the page nor on any POST route."""
    foreign = make_project(db_session, other_group, "Fremdfest")
    one = f"{BASE}/{foreign.id}"

    assert client.get(one).status_code == 404
    assert client.get(f"{one}/edit").status_code == 404
    assert client.post(one, data={"name": "Gekapert"}).status_code == 404
    assert client.post(f"{one}/status", data={"status": "done"}).status_code == 404
    assert client.post(f"{one}/delete").status_code == 404
    assert client.get(f"{one}/history").status_code == 404

    kept = stored(db_session, "Fremdfest")
    assert kept is not None
    assert kept.status == ProjectStatus.PLANNING


# --- Web: list filters ------------------------------------------------------------------------


@pytest.mark.usefixtures("member")
def test_list_hides_closed_projects_by_default(
    db_session: Session, group: Group, client: TestClient
):
    """The default list hides finished and cancelled projects, ``show=closed`` shows them."""
    make_project(db_session, group, "Dorffest")
    make_project(db_session, group, "Herbstmarkt", status="done")
    make_project(db_session, group, "Frühlingsfest", status="cancelled")

    default = client.get(BASE).text
    closed = client.get(BASE, params={"show": "closed"}).text

    assert "Dorffest" in default
    assert "Herbstmarkt" not in default
    assert "Frühlingsfest" not in default
    assert "Herbstmarkt" in closed
    assert "Frühlingsfest" in closed
    assert "Dorffest" not in closed


@pytest.mark.usefixtures("member")
@pytest.mark.parametrize("status", ["draft", "planning", "running", "done", "cancelled"])
def test_status_class_on_card_badge_and_page_head(
    db_session: Session, group: Group, client: TestClient, status: str
):
    """Card, badge and page head carry the class ``nw-status-<status>`` (#645)."""
    project = make_project(db_session, group, "Dorffest", status=status)

    listing = client.get(BASE, params={"show": "all"}).text
    page = client.get(f"{BASE}/{project.id}").text

    assert f'<a class="nw-card nw-status-{status}"' in listing
    assert f'<span class="nw-badge nw-status-{status}">' in listing
    assert f'<div class="nw-page-head nw-status-{status}">' in page
    assert f'<span class="nw-badge nw-status-{status}">' in page
    for other in {"draft", "planning", "running", "done", "cancelled"} - {status}:
        assert f"nw-status-{other}" not in page


@pytest.mark.usefixtures("member")
def test_list_search_matches_location_ignoring_case(
    db_session: Session, group: Group, client: TestClient
):
    """The search finds a project by its location, whatever the case."""
    hit = make_project(db_session, group, "Treffer")
    make_project(db_session, group, "Daneben")
    hit.location = "Stadthalle Beispielstadt"
    db_session.commit()

    text = client.get(BASE, params={"q": "STADTHALLE"}).text

    assert "Treffer" in text
    assert "Daneben" not in text


@pytest.mark.usefixtures("member")
def test_list_filters_by_kind(db_session: Session, group: Group, client: TestClient):
    """``kind=project`` lists only projects, ``kind=event`` only events."""
    make_project(db_session, group, "Ein Konzert", kind="event")
    make_project(db_session, group, "Ein Umbau", kind="project")

    projects = client.get(BASE, params={"kind": "project"}).text
    events = client.get(BASE, params={"kind": "event"}).text

    assert "Ein Umbau" in projects
    assert "Ein Konzert" not in projects
    assert "Ein Konzert" in events
    assert "Ein Umbau" not in events


@pytest.mark.usefixtures("member")
def test_project_page_shows_progress(db_session: Session, group: Group, client: TestClient):
    """With one of two tasks done the page reads "1 von 2 Aufgaben erledigt"."""
    project = make_project(db_session, group)
    first = make_task(db_session, project, "Plakate drucken")
    make_task(db_session, project, "Bühne aufbauen")
    set_task_status(db_session, first, TaskStatus.DONE, None)
    db_session.commit()

    page = client.get(f"{BASE}/{project.id}")

    assert "1 von 2 Aufgaben erledigt" in page.text


@pytest.mark.usefixtures("editor")
def test_edit_form_with_open_status_drops_old_closed_on(
    db_session: Session, group: Group, client: TestClient
):
    """Reopening a done project via the edit form drops ``closed_on`` though it is still sent."""
    project = make_project(db_session, group, "Sommerfest Beispielstadt", status="done")
    old_day = today() - timedelta(days=4)
    project.closed_on = old_day
    db_session.commit()

    response = client.post(
        f"{BASE}/{project.id}",
        data={
            "name": "Sommerfest Beispielstadt",
            "kind": "event",
            "status": "planning",
            "closed_on": old_day.isoformat(),
        },
        follow_redirects=False,
    )

    db_session.expire_all()
    assert response.status_code == 303
    assert project.status == ProjectStatus.PLANNING
    assert project.closed_on is None


@pytest.mark.usefixtures("member")
def test_origin_of_another_group_is_not_shown(
    db_session: Session, group: Group, other_group: Group, client: TestClient
):
    """An origin in another group shows neither its name nor a link; one of the own group does."""
    foreign = make_project(db_session, other_group, "Fremdfest")
    own_origin = make_project(db_session, group, "Vorjahresfest")
    copy = make_project(db_session, group, "Sommerfest Beispielstadt")

    copy.origin_project_id = foreign.id
    db_session.commit()
    hidden = client.get(f"{BASE}/{copy.id}")

    copy.origin_project_id = own_origin.id
    db_session.commit()
    shown = client.get(f"{BASE}/{copy.id}")

    assert hidden.status_code == 200
    assert "Fremdfest" not in hidden.text
    assert str(foreign.id) not in hidden.text
    assert "Kopiert aus" not in hidden.text
    assert shown.status_code == 200
    assert "Kopiert aus" in shown.text
    assert f"{BASE}/{own_origin.id}" in shown.text


# --- API --------------------------------------------------------------------------------------


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake provider that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def test_api_list_shows_progress_and_next_milestone(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """The list carries progress and the next milestone of each project."""
    api_member(db_session, group, Role.MEMBER)
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    done = make_task(db_session, project, "Plakate drucken")
    make_task(db_session, project, "Bühne aufbauen")
    set_task_status(db_session, done, TaskStatus.DONE, None)
    due = today() + timedelta(days=10)
    create_milestone(db_session, group, project, MilestoneValues(name="Anmeldeschluss", due_on=due))
    db_session.commit()

    response = client.get(API, headers=bearer(idp.token()))

    assert response.status_code == 200
    (row,) = response.json()["items"]
    assert row["progress"] == {"done": 1, "open": 1, "total": 2, "percent": 50}
    assert row["next_milestone"]["name"] == "Anmeldeschluss"
    assert row["next_milestone"]["due_on"] == due.isoformat()


def test_api_create_returns_201(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """An editor creates a project and gets 201 with the stored values."""
    api_member(db_session, group, Role.EDITOR)

    response = client.post(
        API,
        json={
            "name": "Herbstkonzert",
            "location": "Stadthalle Beispielstadt",
            "status": "planning",
        },
        headers=bearer(idp.token()),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Herbstkonzert"
    assert body["status"] == "planning"
    assert body["progress"]["total"] == 0
    assert body["next_milestone"] is None
    assert stored(db_session, "Herbstkonzert") is not None


def test_api_create_rejects_closed_on_with_draft(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """A closing day with a status that is not over answers 422 and stores nothing."""
    api_member(db_session, group, Role.EDITOR)

    response = client.post(
        API,
        json={"name": "Falsch", "status": "draft", "closed_on": today().isoformat()},
        headers=bearer(idp.token()),
    )

    assert response.status_code == 422
    assert stored(db_session, "Falsch") is None


def test_api_patch_changes_only_sent_fields(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """Sending only the location leaves name and status as they were."""
    api_member(db_session, group, Role.EDITOR)
    project = make_project(db_session, group, "Sommerfest Beispielstadt")

    response = client.patch(
        f"{API}/{project.id}", json={"location": "Marktplatz"}, headers=bearer(idp.token())
    )

    assert response.status_code == 200
    assert response.json()["location"] == "Marktplatz"
    assert response.json()["name"] == "Sommerfest Beispielstadt"
    db_session.expire_all()
    assert project.name == "Sommerfest Beispielstadt"
    assert project.status == ProjectStatus.PLANNING


def test_api_patch_status_done_sets_closed_on_today(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """Finishing through the status takes today as the closing day."""
    api_member(db_session, group, Role.EDITOR)
    project = make_project(db_session, group)

    response = client.patch(
        f"{API}/{project.id}", json={"status": "done"}, headers=bearer(idp.token())
    )

    assert response.status_code == 200
    assert response.json()["closed_on"] == today().isoformat()
    db_session.expire_all()
    assert project.closed_on == today()


def test_api_patch_name_null_is_rejected(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """A required field set to null answers 422 and the name stays."""
    api_member(db_session, group, Role.EDITOR)
    project = make_project(db_session, group, "Sommerfest Beispielstadt")

    response = client.patch(f"{API}/{project.id}", json={"name": None}, headers=bearer(idp.token()))

    assert response.status_code == 422
    db_session.expire_all()
    assert project.name == "Sommerfest Beispielstadt"


def test_api_delete_answers_204(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """Deleting answers 204 and the project is gone."""
    api_member(db_session, group, Role.EDITOR)
    project = make_project(db_session, group, "Versehen")

    response = client.delete(f"{API}/{project.id}", headers=bearer(idp.token()))

    assert response.status_code == 204
    assert stored(db_session, "Versehen") is None


def test_api_member_reads_but_cannot_write(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """A plain member gets 200 on GET and 403 on POST, PATCH and DELETE."""
    api_member(db_session, group, Role.MEMBER)
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    headers = bearer(idp.token())

    assert client.get(API, headers=headers).status_code == 200
    assert client.get(f"{API}/{project.id}", headers=headers).status_code == 200
    assert client.post(API, json={"name": "Neu"}, headers=headers).status_code == 403
    assert (
        client.patch(f"{API}/{project.id}", json={"name": "Neu"}, headers=headers).status_code
        == 403
    )
    assert client.delete(f"{API}/{project.id}", headers=headers).status_code == 403
    assert stored(db_session, "Sommerfest Beispielstadt") is not None
    assert stored(db_session, "Neu") is None


def test_api_project_of_another_group_answers_404(
    db_session: Session, group: Group, other_group: Group, client: TestClient, idp: FakeIdp
):
    """A project of another group is not found for read, change and delete."""
    api_member(db_session, group, Role.EDITOR)
    foreign = make_project(db_session, other_group, "Fremdfest")
    headers = bearer(idp.token())
    one = f"{API}/{foreign.id}"

    assert client.get(one, headers=headers).status_code == 404
    assert client.patch(one, json={"name": "Gekapert"}, headers=headers).status_code == 404
    assert client.delete(one, headers=headers).status_code == 404
    assert client.get(f"{API}/{uuid4()}", headers=headers).status_code == 404
    assert stored(db_session, "Fremdfest") is not None
    assert client.get(API, headers=headers).json()["items"] == []


def test_api_unknown_status_filter_is_rejected(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """``show=bogus`` answers 422."""
    api_member(db_session, group, Role.MEMBER)

    response = client.get(API, params={"show": "bogus"}, headers=bearer(idp.token()))

    assert response.status_code == 422


def test_api_closed_list_orders_newest_closing_day_first(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """``show=closed`` lists the project closed most recently first."""
    api_member(db_session, group, Role.MEMBER)
    for name, days_ago in (("Alt", 30), ("Neu", 2), ("Mitte", 10)):
        make_project(db_session, group, name, status="done").closed_on = today() - timedelta(
            days=days_ago
        )
    db_session.commit()

    response = client.get(API, params={"show": "closed"}, headers=bearer(idp.token()))

    assert response.status_code == 200
    assert [row["name"] for row in response.json()["items"]] == ["Neu", "Mitte", "Alt"]


def test_api_progress_ignores_dropped_tasks(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """With tasks open, done and dropped the progress is 1 of 2: the dropped one does not count."""
    api_member(db_session, group, Role.MEMBER)
    project = make_project(db_session, group)
    make_task(db_session, project, "Offen")
    finished = make_task(db_session, project, "Erledigt")
    dropped = make_task(db_session, project, "Entfallen")
    set_task_status(db_session, finished, TaskStatus.DONE, None)
    set_task_status(db_session, dropped, TaskStatus.DROPPED, None)
    db_session.commit()

    response = client.get(f"{API}/{project.id}", headers=bearer(idp.token()))

    assert response.status_code == 200
    progress = response.json()["progress"]
    assert progress["done"] == 1
    assert progress["total"] == 2


def test_api_next_milestone_skips_reached_ones(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
):
    """The next milestone is the earliest one not reached yet, not an earlier reached one."""
    api_member(db_session, group, Role.MEMBER)
    project = make_project(db_session, group)
    early = create_milestone(
        db_session,
        group,
        project,
        MilestoneValues(name="Anmeldeschluss", due_on=today() + timedelta(days=5)),
    )
    create_milestone(
        db_session,
        group,
        project,
        MilestoneValues(name="Probenstart", due_on=today() + timedelta(days=20)),
    )
    set_milestone_reached(db_session, early, today())
    db_session.commit()

    response = client.get(f"{API}/{project.id}", headers=bearer(idp.token()))

    assert response.status_code == 200
    assert response.json()["next_milestone"]["name"] == "Probenstart"


# --- Suggestions ------------------------------------------------------------------------------


@pytest.mark.usefixtures("editor")
def test_suggest_location_uses_only_own_group(
    db_session: Session, group: Group, other_group: Group, client: TestClient
):
    """Places come from the projects of the own group, not from another one."""
    make_project(db_session, group, "Eigenes").location = "Stadthalle Beispielstadt"
    make_project(db_session, other_group, "Fremdes").location = "Festplatz Musterhausen"
    db_session.commit()

    text = client.get("/g/beispiel/suggest/organisation.location").text

    assert "Stadthalle Beispielstadt" in text
    assert "Festplatz Musterhausen" not in text


@pytest.mark.usefixtures("editor")
def test_suggest_person_uses_leads_and_tasks_of_own_group_only(
    db_session: Session, group: Group, other_group: Group, client: TestClient
):
    """Names without an account come from leads and tasks of the own group only."""
    lead = make_project(db_session, group, "Eigenes")
    lead.lead_name = "Erika Beispiel"
    make_task(db_session, lead, "Kasse", assignee_name="Hans Muster")
    foreign = make_project(db_session, other_group, "Fremdes")
    foreign.lead_name = "Fritz Fremd"
    make_task(db_session, foreign, "Kasse", assignee_name="Gerda Fremd")
    db_session.commit()

    text = client.get("/g/beispiel/suggest/organisation.person").text

    assert "Erika Beispiel" in text
    assert "Hans Muster" in text
    assert "Fritz Fremd" not in text
    assert "Gerda Fremd" not in text


@pytest.mark.usefixtures("member")
def test_suggest_needs_write_permission(db_session: Session, group: Group, client: TestClient):
    """A plain member gets no suggestions for the planning fields."""
    make_project(db_session, group, "Eigenes").location = "Stadthalle Beispielstadt"
    db_session.commit()

    response = client.get("/g/beispiel/suggest/organisation.location")

    assert "Stadthalle Beispielstadt" not in response.text
