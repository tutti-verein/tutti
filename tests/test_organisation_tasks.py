# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for distributing work packages and tasks in the organisation module (#444).

Covers the services (order, moving between packages, notes, filters, the board and the overview by
person), the pages (project page with filters, forms, quick tick by htmx, "Alle offenen Aufgaben",
"Meine Aufgaben" with tile), the rights (members tick off only their own tasks, set no
"Entfällt", see no other member's task; ``organisation.eigene`` alone is enough for "Meine
Aufgaben") and the same rules through the API, also 404 for a caller without membership.
"""

from datetime import time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import HTMX, log_in
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.models import (
    Group,
    Membership,
    ObjectEvent,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    Role,
    TaskStatus,
)
from tutti.modules.organisation.mine import personal_tiles
from tutti.modules.organisation.service import (
    TASK_KIND,
    PackageValues,
    PlanningError,
    TaskValues,
    add_task_note,
    create_package,
    move_package,
    move_task,
    packages,
    set_task_status,
    update_task,
)
from tutti.modules.organisation.tasks import (
    NOBODY,
    open_tasks_by_person,
    person_key,
    task_board,
    task_filter,
)

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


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
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a running project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt")


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def log_in_as(client: TestClient, settings: Settings, membership: Membership) -> None:
    """Logs the user of a membership in.

    :param client: Test client.
    :param settings: Settings of the app.
    :param membership: The membership.
    """
    log_in(client, membership.user, settings)


def package(db: Session, group: Group, project: PlanningProject, name: str) -> PlanningPackage:
    """Creates a work package and commits.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param name: Name of the package.
    :return: The package.
    """
    created = create_package(db, group, project, PackageValues(name=name))
    db.commit()
    return created


def in_package(db: Session, task: PlanningTask, package_id: object) -> PlanningTask:
    """Puts a task into a package directly, as the form would, and commits.

    :param db: Database session.
    :param task: The task.
    :param package_id: Id of the package.
    :return: The task.
    """
    task.package_id = package_id
    db.commit()
    return task


def events(db: Session, task: PlanningTask, event: str) -> list[ObjectEvent]:
    """Lists the events of one kind in the history of a task.

    :param db: Database session.
    :param task: The task.
    :param event: Name of the event.
    :return: The events, oldest first.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(
                ObjectEvent.kind == TASK_KIND,
                ObjectEvent.object_id == task.id,
                ObjectEvent.event == event,
            )
            .order_by(ObjectEvent.seq)
        )
    )


# --- Service ----------------------------------------------------------------------------------


def test_move_package_renumbers_the_packages(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Moving the last package to the front shifts the others behind it."""
    first, second, third = (package(db_session, group, project, name) for name in "ABC")

    move_package(db_session, third, 0)
    db_session.commit()

    assert [each.name for each in packages(db_session, project)] == ["C", "A", "B"]
    assert (third.position, first.position, second.position) == (0, 1, 2)


def test_move_task_stays_inside_its_package(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A task moves among the tasks of its package only, a big index puts it last."""
    drinks = package(db_session, group, project, "Getränke")
    one = in_package(db_session, make_task(db_session, project, "Eins"), drinks.id)
    two = in_package(db_session, make_task(db_session, project, "Zwei"), drinks.id)
    loose = make_task(db_session, project, "Ohne Paket")

    move_task(db_session, one, 99)
    db_session.commit()

    board = task_board(db_session, group, project)
    assert [task.title for task in board.groups[0].tasks] == ["Zwei", "Eins"]
    assert [task.title for task in board.groups[1].tasks] == [loose.title]
    assert two.position < one.position


def test_changing_the_package_puts_the_task_last_there(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A task moved into another package goes to its end and records the change."""
    drinks = package(db_session, group, project, "Getränke")
    food = package(db_session, group, project, "Essen")
    in_package(db_session, make_task(db_session, project, "Grill"), food.id)
    moved = in_package(db_session, make_task(db_session, project, "Bier"), drinks.id)

    update_task(db_session, group, moved, TaskValues(title="Bier", package_id=food.id))
    db_session.commit()

    board = task_board(db_session, group, project)
    food_group = next(each for each in board.groups if each.package == food)
    assert [task.title for task in food_group.tasks] == ["Grill", "Bier"]
    assert events(db_session, moved, "updated")[-1].data["package"] == [
        str(drinks.id),
        str(food.id),
    ]


def test_note_is_an_event_of_the_task(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A note lands in the history of the task; an empty one is refused."""
    task = make_task(db_session, project)

    add_task_note(db_session, task, "  Angebot liegt vor  ")
    db_session.commit()

    notes = events(db_session, task, "note")
    assert [entry.note for entry in notes] == ["Angebot liegt vor"]
    with pytest.raises(PlanningError):
        add_task_note(db_session, task, "   ")


def test_board_filters_by_person_status_and_overdue(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Each filter narrows the tasks; packages without a match drop out while filtering."""
    nora = join(db_session, group, "Nora")
    drinks = package(db_session, group, project, "Getränke")
    late = make_task(
        db_session,
        project,
        "Bier bestellen",
        assignee_membership_id=nora.id,
        due_on=today() - timedelta(days=1),
    )
    in_package(db_session, late, drinks.id)
    done = make_task(db_session, project, "Zelt", assignee_name="Erika Beispiel")
    set_task_status(db_session, done, TaskStatus.DONE, None)
    nobody = make_task(db_session, project, "Plakate")
    db_session.commit()

    def titles(**chosen: object) -> list[str]:
        """Filters the board and lists the titles shown."""
        board = task_board(db_session, group, project, task_filter(**chosen))
        return [task.title for each in board.groups for task in each.tasks]

    assert titles(person=person_key(nora.id, None)) == [late.title]
    assert titles(person=NOBODY) == [nobody.title]
    assert titles(status="done") == [done.title]
    assert set(titles(status="open")) == {late.title, nobody.title}
    assert titles(overdue=True) == [late.title]
    assert set(titles(status="unbekannt")) == {late.title, done.title, nobody.title}
    board = task_board(db_session, group, project)
    assert board.groups[0].progress.total == 1
    assert ("n:Erika Beispiel", "Erika Beispiel") in board.people


def test_overview_groups_open_tasks_by_person(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Most tasks first, nobody last; finished tasks and closed projects do not count."""
    nora = join(db_session, group, "Nora")
    for title in ("A", "B"):
        make_task(db_session, project, title, assignee_membership_id=nora.id)
    make_task(db_session, project, "C", assignee_name="Erika Beispiel")
    make_task(db_session, project, "D")
    finished = make_task(db_session, project, "E", assignee_name="Erika Beispiel")
    set_task_status(db_session, finished, TaskStatus.DONE, None)
    old = make_project(db_session, group, "Vorjahr", status="done")
    make_task(db_session, old, "Alt", assignee_membership_id=nora.id)
    db_session.commit()

    people = open_tasks_by_person(db_session, group)

    assert [(person.label, len(person.tasks)) for person in people] == [
        ("Nora", 2),
        ("Erika Beispiel", 1),
        ("Niemand zuständig", 1),
    ]


# --- Web: project page and forms ----------------------------------------------------------------


def test_project_page_shows_packages_tasks_and_filters(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A member sees packages with progress and tasks; the filter narrows them."""
    log_in_as(client, settings, join(db_session, group, "Max"))
    drinks = package(db_session, group, project, "Getränke")
    in_package(db_session, make_task(db_session, project, "Bier bestellen"), drinks.id)
    make_task(db_session, project, "Plakate aufhängen", assignee_name="Jugendgruppe")

    page = client.get(f"{ORG}/projects/{project.id}")
    filtered = client.get(f"{ORG}/projects/{project.id}", params={"person": "n:Jugendgruppe"})

    assert page.status_code == 200
    assert "Getränke" in page.text and "Bier bestellen" in page.text
    assert "Ohne Arbeitspaket" in page.text
    assert "/edit" not in page.text.split('id="aufgaben"')[1].split("</section>")[0]
    assert "Plakate aufhängen" in filtered.text
    assert "Bier bestellen" not in filtered.text


def test_editor_creates_package_and_task(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Forms create a package and a task in it with member, day and time."""
    nora = join(db_session, group, "Nora")
    log_in_as(client, settings, join(db_session, group, "Ella", Role.EDITOR))

    assert client.get(f"{ORG}/projects/{project.id}/packages/new").status_code == 200
    created = client.post(
        f"{ORG}/projects/{project.id}/packages", data={"name": "Getränke"}, follow_redirects=False
    )
    drinks = db_session.scalar(select(PlanningPackage).where(PlanningPackage.name == "Getränke"))
    form = client.get(f"{ORG}/projects/{project.id}/tasks/new", params={"package": str(drinks.id)})
    task_created = client.post(
        f"{ORG}/projects/{project.id}/tasks",
        data={
            "title": "Bier bestellen",
            "package_id": str(drinks.id),
            "assignee_membership_id": str(nora.id),
            "due_on": (today() + timedelta(days=3)).isoformat(),
            "due_time": "18:30",
            "priority": "high",
        },
        follow_redirects=False,
    )

    assert created.status_code == 303
    assert form.status_code == 200 and f'value="{drinks.id}" selected' in form.text
    assert task_created.status_code == 303
    task = db_session.scalar(select(PlanningTask).where(PlanningTask.title == "Bier bestellen"))
    assert task.package_id == drinks.id
    assert task.assignee_name == "Nora"
    assert task.due_time == time(18, 30)


def test_task_form_shows_error_at_the_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A time off the quarter hours comes back as a 400 with the message."""
    log_in_as(client, settings, join(db_session, group, "Ella", Role.EDITOR))

    response = client.post(
        f"{ORG}/projects/{project.id}/tasks",
        data={"title": "Aufbau", "due_on": today().isoformat(), "due_time": "18:10"},
    )

    assert response.status_code == 400
    assert "15 Minuten" in response.text


def test_editor_edits_moves_and_deletes(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Edit page with notes and history, status through the form, order and deleting."""
    log_in_as(client, settings, join(db_session, group, "Ella", Role.EDITOR))
    first = make_task(db_session, project, "Erste")
    second = make_task(db_session, project, "Zweite")
    drinks = package(db_session, group, project, "Getränke")
    other = package(db_session, group, project, "Essen")

    edit = client.get(f"{ORG}/tasks/{first.id}/edit")
    saved = client.post(
        f"{ORG}/tasks/{first.id}",
        data={"title": "Erste", "priority": "normal", "status": "in_progress"},
        follow_redirects=False,
    )
    noted = client.post(f"{ORG}/tasks/{first.id}/note", data={"note": "Läuft"})
    history = client.get(f"{ORG}/tasks/{first.id}/history", headers=HTMX)
    client.post(f"{ORG}/tasks/{second.id}/move", data={"direction": "up"})
    client.post(f"{ORG}/packages/{other.id}/move", data={"direction": "up"})
    client.post(f"{ORG}/tasks/{second.id}/delete")
    client.post(f"{ORG}/packages/{drinks.id}/delete")

    assert edit.status_code == 200 and "Verlauf" in edit.text
    assert saved.status_code == 303
    assert noted.status_code == 200 and "Läuft" in noted.text
    assert history.status_code == 200 and "Notiz" in history.text
    db_session.expire_all()
    assert db_session.get(PlanningTask, first.id).status == TaskStatus.IN_PROGRESS
    assert db_session.get(PlanningTask, second.id) is None
    assert [each.name for each in packages(db_session, project)] == ["Essen"]


def test_quick_tick_answers_htmx_with_the_row(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The organisers tick off any task; htmx gets the row back, without htmx a redirect."""
    log_in_as(client, settings, join(db_session, group, "Ella", Role.EDITOR))
    task = make_task(db_session, project, "Plakate")

    row = client.post(
        f"{ORG}/tasks/{task.id}/status",
        data={"status": "done", "view": "project"},
        headers={"HX-Request": "true"},
    )
    back = client.post(
        f"{ORG}/tasks/{task.id}/status",
        data={"status": "open", "view": "overview"},
        follow_redirects=False,
    )

    assert row.status_code == 200
    assert row.text.lstrip().startswith(f'<li class="nw-task nw-task-closed" id="task-{task.id}"')
    # htmx gives the focus back to the element with the same id in the new row (#1103)
    assert row.text.count(f'<button id="task-check-{task.id}"') == 1
    assert back.status_code == 303
    assert back.headers["location"].endswith(f"/organisation/tasks#task-{task.id}")
    assert [entry.data["status"] for entry in events(db_session, task, "status")] == [
        ["open", "done"],
        ["done", "open"],
    ]


def test_member_cannot_write_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A plain member gets 403 on the forms and actions of the organisers."""
    log_in_as(client, settings, join(db_session, group, "Max"))
    task = make_task(db_session, project)
    drinks = package(db_session, group, project, "Getränke")

    for url in (
        f"{ORG}/projects/{project.id}/tasks/new",
        f"{ORG}/projects/{project.id}/packages/new",
        f"{ORG}/tasks/{task.id}/edit",
        f"{ORG}/tasks/{task.id}/history",
    ):
        assert client.get(url).status_code == 403, url
    for url in (
        f"{ORG}/tasks/{task.id}/status",
        f"{ORG}/tasks/{task.id}/delete",
        f"{ORG}/tasks/{task.id}/note",
        f"{ORG}/packages/{drinks.id}/delete",
    ):
        assert client.post(url, data={"status": "done"}).status_code == 403, url


def test_overview_lists_open_tasks_by_person(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """ "Alle offenen Aufgaben" names people and counts their overdue tasks."""
    nora = join(db_session, group, "Nora")
    log_in_as(client, settings, join(db_session, group, "Max"))
    make_task(
        db_session,
        project,
        "Bier bestellen",
        assignee_membership_id=nora.id,
        due_on=today() - timedelta(days=2),
    )

    page = client.get(f"{ORG}/tasks")

    assert page.status_code == 200
    assert "Nora" in page.text and "1 überfällig" in page.text
    assert "Bier bestellen" in page.text and "Sommerfest Beispielstadt" in page.text


# --- Web: Meine Aufgaben --------------------------------------------------------------------------


def test_member_ticks_off_and_notes_own_task(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The member sees their task, ticks it off by htmx, sets in progress and writes a note."""
    max_ = join(db_session, group, "Max")
    log_in_as(client, settings, max_)
    own = make_task(db_session, project, "Bier bestellen", assignee_membership_id=max_.id)
    make_task(db_session, project, "Fremde Aufgabe", assignee_name="Erika")

    page = client.get(f"{ORG}/mine")
    row = client.post(
        f"{ORG}/mine/{own.id}/status",
        data={"status": "done", "view": "mine"},
        headers={"HX-Request": "true"},
    )
    client.post(f"{ORG}/mine/{own.id}/status", data={"status": "in_progress", "view": "mine"})
    noted = client.post(f"{ORG}/mine/{own.id}/note", data={"note": "Angebot angefragt"})

    assert page.status_code == 200
    assert "Bier bestellen" in page.text and "Fremde Aufgabe" not in page.text
    assert row.status_code == 200 and "check-circle-fill" in row.text
    assert noted.status_code == 200 and "Angebot angefragt" in noted.text
    db_session.expire_all()
    assert db_session.get(PlanningTask, own.id).status == TaskStatus.IN_PROGRESS
    assert events(db_session, own, "note")[0].actor_name == "Max"


def test_member_may_not_drop_or_touch_others_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """ "Entfällt" stays with the organisers; another member's task answers 404."""
    max_ = join(db_session, group, "Max")
    nora = join(db_session, group, "Nora")
    log_in_as(client, settings, max_)
    own = make_task(db_session, project, "Bier", assignee_membership_id=max_.id)
    other = make_task(db_session, project, "Grill", assignee_membership_id=nora.id)

    dropped = client.post(f"{ORG}/mine/{own.id}/status", data={"status": "dropped"})
    foreign = client.post(f"{ORG}/mine/{other.id}/status", data={"status": "done"})
    foreign_note = client.post(f"{ORG}/mine/{other.id}/note", data={"note": "x"})

    assert "setzen die Organisatoren" in dropped.text
    assert foreign.status_code == 404
    assert foreign_note.status_code == 404
    db_session.expire_all()
    assert db_session.get(PlanningTask, own.id).status == TaskStatus.OPEN
    assert db_session.get(PlanningTask, other.id).status == TaskStatus.OPEN


def test_member_cannot_revive_dropped_task_or_change_closed_project(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A dropped task and a task of a finished project stay as the organisers left them."""
    max_ = join(db_session, group, "Max")
    log_in_as(client, settings, max_)
    dropped = make_task(db_session, project, "Feuerwerk", assignee_membership_id=max_.id)
    dropped.status = TaskStatus.DROPPED
    old = make_project(db_session, group, "Vorjahr", status="done")
    closed = make_task(db_session, old, "Abrechnung", assignee_membership_id=max_.id)
    db_session.commit()

    revive = client.post(f"{ORG}/mine/{dropped.id}/status", data={"status": "open"})
    note = client.post(f"{ORG}/mine/{dropped.id}/note", data={"note": "doch"})
    tick = client.post(f"{ORG}/mine/{closed.id}/status", data={"status": "done"})

    assert "entfällt" in revive.text
    assert "entfällt" in note.text
    assert "abgeschlossen" in tick.text
    db_session.expire_all()
    assert db_session.get(PlanningTask, dropped.id).status == TaskStatus.DROPPED
    assert db_session.get(PlanningTask, closed.id).status == TaskStatus.OPEN
    assert events(db_session, dropped, "note") == []


def test_refused_htmx_tick_reloads_the_page_instead_of_the_row(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """htmx gets HX-Redirect for a refused tick, never a whole page inside the row."""
    max_ = join(db_session, group, "Max")
    log_in_as(client, settings, max_)
    old = make_project(db_session, group, "Vorjahr", status="done")
    closed = make_task(db_session, old, "Abrechnung", assignee_membership_id=max_.id)

    answer = client.post(
        f"{ORG}/mine/{closed.id}/status",
        data={"status": "done", "view": "mine"},
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    page = client.get(f"{ORG}/projects/{old.id}")

    assert answer.status_code == 200
    assert answer.headers["HX-Redirect"] == f"{ORG}/mine#task-{closed.id}"
    assert f"/mine/{closed.id}/status" not in page.text


def test_own_permission_alone_opens_my_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Without the read permission the member still sees and ticks off their own tasks."""
    member_role = standard_role(db_session, group.id, Role.MEMBER)
    member_role.permissions = [
        held for held in member_role.permissions if held.permission != "organisation.lesen"
    ]
    db_session.commit()
    max_ = join(db_session, group, "Max")
    log_in_as(client, settings, max_)
    own = make_task(db_session, project, "Bier", assignee_membership_id=max_.id)

    assert client.get(f"{ORG}/projects/{project.id}").status_code == 403
    assert client.get(f"{ORG}/mine").status_code == 200
    tick = client.post(f"{ORG}/mine/{own.id}/status", data={"status": "done", "view": "mine"})
    assert tick.status_code == 200
    db_session.expire_all()
    assert db_session.get(PlanningTask, own.id).status == TaskStatus.DONE


def test_tile_counts_open_tasks_and_hides_without(
    db_session: Session, group: Group, project
) -> None:
    """The overview of the apps offers "Meine Aufgaben (n)" while tasks are open for the member."""
    max_ = join(db_session, group, "Max")
    context = load_group_context(group.slug, max_.user, db_session)

    before = personal_tiles(db_session, context)
    make_task(db_session, project, "Bier", assignee_membership_id=max_.id)
    make_task(db_session, project, "Grill", assignee_membership_id=max_.id)
    after = personal_tiles(db_session, context)

    assert before == []
    assert [tile.label for tile in after] == ["Meine Aufgaben (2)"]


def test_app_admin_without_membership_has_no_own_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """An app admin who is no member gets 404 on "Meine Aufgaben"."""
    admin = make_user(db_session, "Ada", is_admin=True)
    log_in(client, admin, settings)

    assert client.get(f"{ORG}/mine").status_code == 404
    assert client.get(f"{ORG}/tasks").status_code == 200


# --- API ------------------------------------------------------------------------------------------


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


def test_api_packages_and_tasks(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """The organisers create, list, move, change and delete packages and tasks."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    base = f"{API}/projects/{project.id}"

    first = client.post(f"{base}/packages", json={"name": "Getränke"}, headers=headers)
    second = client.post(f"{base}/packages", json={"name": "Essen"}, headers=headers)
    moved = client.patch(
        f"{API}/packages/{second.json()['id']}", json={"position": 0}, headers=headers
    )
    task = client.post(
        f"{base}/tasks",
        json={
            "title": "Bier bestellen",
            "package_id": first.json()["id"],
            "assignee_name": "Erika Beispiel",
            "due_on": (today() - timedelta(days=1)).isoformat(),
            "due_time": "18:00",
        },
        headers=headers,
    )
    task_id = task.json()["id"]
    patched = client.patch(
        f"{API}/tasks/{task_id}", json={"status": "in_progress"}, headers=headers
    )
    listed = client.get(f"{base}/packages", headers=headers)
    overdue = client.get(f"{base}/tasks", params={"overdue": "true"}, headers=headers)
    open_all = client.get(f"{API}/tasks", headers=headers)
    noted = client.post(f"{API}/tasks/{task_id}/notes", json={"note": "Läuft"}, headers=headers)
    done = client.post(f"{API}/tasks/{task_id}/done", headers=headers)
    bad_filter = client.get(f"{base}/tasks", params={"status": "x"}, headers=headers)
    removed = client.delete(f"{API}/packages/{first.json()['id']}", headers=headers)

    assert first.status_code == second.status_code == 201
    assert moved.json()["position"] == 0
    assert task.status_code == 201 and task.json()["due_time"] == "18:00"
    assert task.json()["overdue"] is True
    assert patched.json()["status"] == "in_progress"
    assert [each["name"] for each in listed.json()] == ["Essen", "Getränke"]
    assert listed.json()[1]["progress"]["total"] == 1
    assert [each["id"] for each in overdue.json()] == [task_id]
    assert open_all.json()["items"][0]["project_name"] == "Sommerfest Beispielstadt"
    assert noted.status_code == 201 and noted.json()["notes"][0]["note"] == "Läuft"
    assert done.json()["status"] == "done" and done.json()["completed_at"]
    assert bad_filter.status_code == 422
    assert removed.status_code == 204
    after = client.get(f"{API}/tasks/{task_id}", headers=headers).json()
    assert after["package_id"] is None


def test_api_members_lists_the_group_for_writers_only(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """``GET /organisation/members`` (#455) names the members of the group to writers only."""
    writer = api_member(db_session, group, Role.EDITOR)
    anna = join(db_session, group, "Anna Beispiel")
    reader = api_member(db_session, group, subject="sub-leser")
    other = make_group(db_session, "musterhausen")
    join(db_session, other, "Fremdes Mitglied")

    listed = client.get(f"{API}/members", headers=bearer(idp.token()))
    refused = client.get(f"{API}/members", headers=bearer(idp.token(sub="sub-leser")))

    assert listed.status_code == 200
    assert listed.json()[0] == {"membership_id": str(anna.id), "name": "Anna Beispiel"}
    assert {each["membership_id"] for each in listed.json()} == {
        str(anna.id),
        str(writer.id),
        str(reader.id),
    }
    assert refused.status_code == 403


def test_api_members_is_404_for_outsiders_and_with_the_module_off(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """A non-member gets 404, and so does a writer once the module is switched off."""
    api_member(db_session, group, Role.EDITOR)
    other = make_group(db_session, "musterhausen")
    api_member(db_session, other, Role.EDITOR, subject="sub-fremd")

    outsider = client.get(f"{API}/members", headers=bearer(idp.token(sub="sub-fremd")))
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    switched_off = client.get(f"{API}/members", headers=bearer(idp.token()))

    assert outsider.status_code == 404
    assert switched_off.status_code == 404


def test_api_rejects_bad_task_values(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """A time off the grid and an emptied title answer 422."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    task = make_task(db_session, project)

    off_grid = client.post(
        f"{API}/projects/{project.id}/tasks",
        json={"title": "Aufbau", "due_on": today().isoformat(), "due_time": "18:10"},
        headers=headers,
    )
    no_title = client.patch(f"{API}/tasks/{task.id}", json={"title": None}, headers=headers)

    assert off_grid.status_code == 422
    assert no_title.status_code == 422


def test_api_member_reads_but_does_not_write(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """A plain member lists tasks and gets 403 on writing and ticking off through ``tasks``."""
    api_member(db_session, group)
    headers = bearer(idp.token())
    task = make_task(db_session, project)

    assert client.get(f"{API}/projects/{project.id}/tasks", headers=headers).status_code == 200
    assert client.post(f"{API}/tasks/{task.id}/done", headers=headers).status_code == 403
    assert (
        client.patch(f"{API}/tasks/{task.id}", json={"title": "x"}, headers=headers).status_code
        == 403
    )


def test_api_mine(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """The member lists, ticks off and notes their own task; another's task answers 404."""
    membership = api_member(db_session, group)
    headers = bearer(idp.token())
    own = make_task(db_session, project, "Bier", assignee_membership_id=membership.id)
    other = make_task(db_session, project, "Grill", assignee_name="Erika")

    listed = client.get(f"{API}/mine", headers=headers)
    noted = client.post(f"{API}/mine/{own.id}/notes", json={"note": "Bestellt"}, headers=headers)
    done = client.post(f"{API}/mine/{own.id}/status", json={"status": "done"}, headers=headers)
    dropped = client.post(
        f"{API}/mine/{own.id}/status", json={"status": "dropped"}, headers=headers
    )
    foreign = client.post(f"{API}/mine/{other.id}/status", json={"status": "done"}, headers=headers)
    after = client.get(f"{API}/mine", headers=headers).json()

    assert [each["title"] for each in listed.json()["open"]] == ["Bier"]
    assert listed.json()["open"][0]["project_name"] == "Sommerfest Beispielstadt"
    assert noted.status_code == 201 and noted.json()["notes"][0]["author"] == "Api User"
    assert done.status_code == 200 and done.json()["status"] == "done"
    assert dropped.status_code == 422
    assert foreign.status_code == 404
    assert after["open"] == [] and after["recently_done"][0]["title"] == "Bier"


def test_api_mine_refuses_dropped_and_closed_tasks(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Over the API, too, dropped tasks and tasks of closed projects stay unchanged."""
    membership = api_member(db_session, group)
    headers = bearer(idp.token())
    task = make_task(db_session, project, "Feuerwerk", assignee_membership_id=membership.id)
    task.status = TaskStatus.DROPPED
    old = make_project(db_session, group, "Vorjahr", status="cancelled")
    closed = make_task(db_session, old, "Abrechnung", assignee_membership_id=membership.id)
    db_session.commit()

    revive = client.post(f"{API}/mine/{task.id}/status", json={"status": "open"}, headers=headers)
    note = client.post(f"{API}/mine/{task.id}/notes", json={"note": "doch"}, headers=headers)
    tick = client.post(f"{API}/mine/{closed.id}/status", json={"status": "done"}, headers=headers)

    assert revive.status_code == 409
    assert note.status_code == 409
    assert tick.status_code == 409


def test_api_mine_is_404_without_membership(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """An app admin or a service user without membership has no own tasks."""
    admin = make_user(db_session, "Ada", is_admin=True)
    headers = bearer(idp.token(sub=admin.oidc_subject, email=admin.email, groups=["tutti-admins"]))

    assert client.get(f"{API}/mine", headers=headers).status_code == 404
    assert client.get(f"{API}/tasks", headers=headers).status_code == 200


def test_person_choices_are_keyed_by_membership(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Two members with the same name stay two people in the filter."""
    first = join(db_session, group, "Max")
    second = join(db_session, group, "Max")
    make_task(db_session, project, "A", assignee_membership_id=first.id)
    make_task(db_session, project, "B", assignee_membership_id=second.id)
    make_task(db_session, project, "C", assignee_name="Max")

    board = task_board(db_session, group, project)

    assert len(board.people) == 3


def test_package_menu_and_task_modal_replace_the_folding_forms(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Organisers get a menu per package and one task modal (#764)."""
    drinks = package(db_session, group, project, "Getränke")
    task = in_package(db_session, make_task(db_session, project, "Bier bestellen"), drinks.id)
    log_in_as(client, settings, join(db_session, group, "Ella", Role.EDITOR))

    page = client.get(f"{ORG}/projects/{project.id}").text

    assert 'class="nw-file-edit"' not in page and '<details class="nw-task-more"' not in page
    assert 'aria-label="Weitere Aktionen: Arbeitspaket „Getränke“"' in page
    assert f'data-delete-url="{ORG}/packages/{drinks.id}/delete"' in page
    assert 'id="package-delete-modal"' in page and 'id="task-modal"' in page
    assert f'data-move-url="{ORG}/tasks/{task.id}/move"' in page
    assert "data-status-url" not in page
    # The folding forms are gone; the routes are the same
    assert (
        client.post(
            f"{ORG}/tasks/{task.id}/move", data={"direction": "down"}, follow_redirects=False
        ).status_code
        == 303
    )


def test_member_opens_status_and_note_in_the_modal(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A member's own task offers "Status und Notiz" as a button of the page's modal (#764)."""
    max_ = join(db_session, group, "Max")
    task = make_task(db_session, project, "Plakate aufhängen", assignee_membership_id=max_.id)
    log_in_as(client, settings, max_)

    mine = client.get(f"{ORG}/mine").text

    assert 'id="task-modal"' in mine and "js/organisation-modals.js" in mine
    assert f'data-status-url="{ORG}/mine/{task.id}/status"' in mine
    assert f'data-note-url="{ORG}/mine/{task.id}/note"' in mine
    assert "data-move-url" not in mine and 'class="nw-task-form"' not in mine
    assert client.post(f"{ORG}/mine/{task.id}/note", data={"note": "Läuft"}).status_code in (
        200,
        303,
    )
