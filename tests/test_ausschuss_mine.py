# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for "Für mich" of the committee and the handover of tasks to a project (#597).

Own tasks over the API and the page without the read permission, a task with two people, the
own confidential task without the text of the item, the statuses a member may set, rights (200,
403, 404, module off) and the handover to a project of the organisation (person, reference,
status, refusals). Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_project,
    make_user,
)
from tests.test_ausschuss_meeting_pages import sign_in
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    _limited,
    idp,
    maintainer,
)
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CommitteeSeat,
    CommitteeTask,
    CommitteeTaskStatus,
    Group,
    Membership,
    PlanningTask,
    Role,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.handover import hand_over
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task

API = "/api/v1/g/beispiel/committee"
PAGE = "/g/beispiel/committee/mine"
OWN = "ausschuss.eigene"
ITEM_TEXT = "Streit um die Kasse"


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


def a_task(
    db: Session,
    group: Group,
    *people: Membership | str | CommitteeSeat,
    confidential: bool = False,
    title: str = "Angebot einholen",
    due_on: date | None = None,
    meeting_day: date | None = None,
) -> CommitteeTask:
    """Creates a task at an item of a meeting.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param people: Members, free-text names or seats responsible.
    :param confidential: Whether the item the task hangs at is confidential.
    :param title: Title of the task.
    :param due_on: Due day.
    :param meeting_day: Day of the meeting.
    :return: The task.
    """
    meeting = make_committee_meeting(db, group, meeting_day or date(2030, 5, 12))
    section = make_committee_section(db, group, meeting)
    item = make_committee_item(db, group, section, ITEM_TEXT, confidential=confidential)
    assignees = []
    for person in people:
        if isinstance(person, Membership):
            assignees.append(AssigneeValues(Person(membership_id=person.id)))
        elif isinstance(person, CommitteeSeat):
            assignees.append(AssigneeValues(Person(), seat_id=person.id))
        else:
            assignees.append(AssigneeValues(Person(name=person)))
    task = create_task(
        db,
        group,
        meeting,
        TaskValues(title=title, due_on=due_on, item_id=item.id, assignees=tuple(assignees)),
    )
    db.commit()
    return task


# --- API: own tasks ----------------------------------------------------------------------------


def test_member_without_read_right_ticks_off_own_task_and_sees_nothing_else(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """Only ``ausschuss.eigene``: own tasks and PATCH work, the minutes and the lists are 403."""
    headers, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    task = a_task(db_session, group, anna, due_on=today() - timedelta(days=1))
    foreign = a_task(db_session, group, "Ben Gast", title="Fremde Aufgabe")

    listed = client.get(f"{API}/mine/tasks", headers=headers)
    changed = client.patch(
        f"{API}/mine/tasks/{task.id}", headers=headers, json={"status": "done", "note": "erledigt"}
    )
    later = client.get(f"{API}/mine/tasks", headers=headers).json()

    assert listed.status_code == 200
    assert [(t["title"], t["overdue"]) for t in listed.json()["open"]] == [
        ("Angebot einholen", True)
    ]
    assert "item_id" not in listed.json()["open"][0]
    assert changed.status_code == 200
    assert (changed.json()["status"], changed.json()["note"]) == ("done", "erledigt")
    assert later["open"] == [] and [t["title"] for t in later["recently_done"]] == [
        "Angebot einholen"
    ]
    assert (
        client.patch(
            f"{API}/mine/tasks/{foreign.id}", headers=headers, json={"status": "done"}
        ).status_code
        == 404
    )
    assert client.get(f"{API}/tasks", headers=headers).status_code == 403
    assert client.get(API, headers=headers).status_code == 403


def test_task_with_two_people_shows_for_both(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """A task with two members is in both lists; a third member sees none."""
    headers_a, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    headers_b, ben = _limited(db_session, group, idp, "sub-ben", OWN)
    headers_c, _carla = _limited(db_session, group, idp, "sub-carla", OWN)
    a_task(db_session, group, anna, ben)

    titles = [
        [t["title"] for t in client.get(f"{API}/mine/tasks", headers=h).json()["open"]]
        for h in (headers_a, headers_b, headers_c)
    ]

    assert titles == [["Angebot einholen"], ["Angebot einholen"], []]


def test_own_confidential_task_is_visible_without_the_text_of_the_item(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """The person responsible sees the confidential task, but nothing of its item."""
    headers, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    a_task(db_session, group, anna, confidential=True)

    response = client.get(f"{API}/mine/tasks", headers=headers)

    assert [t["title"] for t in response.json()["open"]] == ["Angebot einholen"]
    assert ITEM_TEXT not in response.text


def test_member_sets_only_the_statuses_a_member_may_set(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """``dropped`` and an empty status are 422, a dropped task stays as it is."""
    headers, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    task = a_task(db_session, group, anna)
    url = f"{API}/mine/tasks/{task.id}"

    in_progress = client.patch(url, headers=headers, json={"status": "in_progress"})
    dropped = client.patch(url, headers=headers, json={"status": "dropped"})
    empty = client.patch(url, headers=headers, json={"status": None})
    task.status = CommitteeTaskStatus.DROPPED
    db_session.commit()
    after_drop = client.patch(url, headers=headers, json={"note": "x"})

    assert in_progress.json()["status"] == "in_progress"
    assert (dropped.status_code, empty.status_code, after_drop.status_code) == (422, 422, 409)


def test_own_task_routes_rights_and_module_switch(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """403 without the right, 404 when the module is off."""
    nobody, _m = _limited(db_session, group, idp, "sub-nobody", "ausschuss.lesen")
    headers, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    task = a_task(db_session, group, anna)

    assert client.get(f"{API}/mine/tasks", headers=nobody).status_code == 403
    assert client.patch(f"{API}/mine/tasks/{task.id}", headers=nobody, json={}).status_code == 403
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{API}/mine/tasks", headers=headers).status_code == 404


# --- Page ----------------------------------------------------------------------------------


def test_page_shows_own_tasks_and_takes_status_and_note(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member without the read right sees title and day only and ticks the task off."""
    anna = sign_in(client, settings, db_session, group, OWN)
    task = a_task(db_session, group, anna)

    page = client.get(PAGE)
    posted = client.post(f"{PAGE}/{task.id}", data={"status": "done", "note": "ist raus"})
    again = client.get(PAGE)

    assert page.status_code == 200
    assert "Angebot einholen" in page.text and ITEM_TEXT not in page.text
    assert posted.status_code == 200
    db_session.refresh(task)
    assert (task.status, task.note) == (CommitteeTaskStatus.DONE, "ist raus")
    assert "Kürzlich erledigt" in again.text and "ist raus" in again.text
    assert client.get("/g/beispiel/committee").status_code == 403


def test_page_refuses_foreign_tasks_without_right_and_for_dropping(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Another person's task is 404, ``dropped`` a refusal, no right is 403."""
    anna = sign_in(client, settings, db_session, group, OWN)
    foreign = a_task(db_session, group, "Ben Gast")
    own = a_task(db_session, group, anna, title="Eigene")

    foreign_post = client.post(f"{PAGE}/{foreign.id}", data={"status": "done"})
    dropped = client.post(f"{PAGE}/{own.id}", data={"status": "dropped"})

    assert foreign_post.status_code == 404
    assert dropped.status_code == 200
    db_session.refresh(own)
    assert own.status == CommitteeTaskStatus.OPEN


def test_page_is_403_without_the_right_and_404_when_the_module_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """No ``ausschuss.eigene``: 403; module off: 404."""
    sign_in(client, settings, db_session, group, "ausschuss.lesen")
    assert client.get(PAGE).status_code == 403
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(PAGE).status_code == 404


# --- Handover ----------------------------------------------------------------------------------


def test_handover_creates_the_task_in_the_project_and_keeps_a_reference(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """The first person, title and due day move; the committee task is done with the reference."""
    _h, anna = _limited(db_session, group, idp, "sub-anna", OWN)
    project = make_project(db_session, group, "Sommerfest")
    task = a_task(db_session, group, anna, "Ben Gast", due_on=date(2031, 1, 5))

    response = client.post(
        f"{API}/tasks/{task.id}/handover", headers=maintainer, json={"project_id": str(project.id)}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "done"
    assert body["handover"]["kind"] == "organisation.task"
    assert body["handover"]["label"] == "Angebot einholen · Sommerfest"
    created = db_session.get(PlanningTask, body["handover"]["id"])
    assert (created.project_id, created.assignee_membership_id, created.due_on) == (
        project.id,
        anna.id,
        date(2031, 1, 5),
    )
    assert "Aus der Ausschusssitzung vom" in created.description
    again = client.post(
        f"{API}/tasks/{task.id}/handover", headers=maintainer, json={"project_id": str(project.id)}
    )
    assert again.status_code == 409
    listed = client.get(f"{API}/tasks", headers=maintainer).json()["items"][0]
    assert listed["handover"]["id"] == body["handover"]["id"]


def test_handover_takes_an_old_slip_in_the_due_day_along(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The day was stored before the rule for days (#1183), nobody enters it here."""
    project = make_project(db_session, group, "Sommerfest")
    task = a_task(db_session, group, "Ben Gast")
    task.due_on = date(26, 5, 10)
    db_session.commit()

    response = client.post(
        f"{API}/tasks/{task.id}/handover", headers=maintainer, json={"project_id": str(project.id)}
    )

    assert response.status_code == 200, response.text
    created = db_session.get(PlanningTask, response.json()["handover"]["id"])
    assert created.due_on == date(26, 5, 10)


def test_a_handed_over_task_is_not_reopened(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """API and page refuse every status but ``done`` once the work lives in the project."""
    project = make_project(db_session, group, "Sommerfest")
    task = a_task(db_session, group, "Ben Gast")
    handed = client.post(
        f"{API}/tasks/{task.id}/handover", headers=maintainer, json={"project_id": str(project.id)}
    )
    assert handed.status_code == 200, handed.text

    reopened = client.patch(f"{API}/tasks/{task.id}", headers=maintainer, json={"status": "open"})
    still_done = client.patch(f"{API}/tasks/{task.id}", headers=maintainer, json={"status": "done"})

    assert reopened.status_code == 409
    assert still_done.status_code == 200
    db_session.expire_all()
    assert db_session.get(CommitteeTask, task.id).status == CommitteeTaskStatus.DONE


def test_a_second_handover_of_the_same_task_is_refused_after_the_lock(
    db_session: Session, group: Group
) -> None:
    """The task row is locked and read again, so a handover another request just made counts."""
    user = make_user(db_session, "Schriftführerin")
    membership = add_member(db_session, group, user, Role.MEMBER)
    ctx = GroupContext(
        group, user, membership, frozenset({"ausschuss.schreiben", "organisation.schreiben"})
    )
    project = make_project(db_session, group, "Sommerfest")
    task = a_task(db_session, group, "Ben Gast")
    assert task.handover_id is None
    # Another request handed it over meanwhile; this session still holds the old state
    db_session.execute(
        update(CommitteeTask)
        .where(CommitteeTask.id == task.id)
        .values(handover_kind="organisation.task", handover_id=project.id)
        .execution_options(synchronize_session=False)
    )

    with pytest.raises(CommitteeError, match="schon übergeben"):
        hand_over(db_session, ctx, task, project.id)

    assert db_session.scalars(select(PlanningTask)).all() == []


def test_handover_takes_a_free_name_or_the_holder_of_a_seat(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A free name is kept as text; a seat means whoever holds it today."""
    project = make_project(db_session, group, "Sommerfest")
    holder = add_member(db_session, group, make_user(db_session, "Carla Beispiel"), Role.MEMBER)
    seat = CommitteeSeat(group_id=group.id, membership_id=holder.id, function="Kassier")
    db_session.add(seat)
    db_session.commit()
    named = a_task(db_session, group, "Ben Gast", title="Mit Namen")
    seated = a_task(db_session, group, seat, title="Mit Platz")

    ids = [
        client.post(
            f"{API}/tasks/{task.id}/handover",
            headers=maintainer,
            json={"project_id": str(project.id)},
        ).json()["handover"]["id"]
        for task in (named, seated)
    ]

    first, second = (db_session.get(PlanningTask, each) for each in ids)
    assert (first.assignee_name, first.assignee_membership_id) == ("Ben Gast", None)
    assert second.assignee_membership_id == holder.id


def test_handover_refusals(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """Confidential, done, finished project and foreign project are refused."""
    project = make_project(db_session, group, "Sommerfest")
    finished = make_project(db_session, group, "Altes Fest", status="done")
    other = make_project(db_session, make_group(db_session, "nachbar"), "Fremd")
    secret = a_task(db_session, group, "Ben", confidential=True, title="Geheim")
    done = a_task(db_session, group, "Ben", title="Fertig")
    done.status = CommitteeTaskStatus.DONE
    open_task = a_task(db_session, group, "Ben", title="Offen")
    db_session.commit()

    def hand(task: CommitteeTask, target: str) -> int:
        return client.post(
            f"{API}/tasks/{task.id}/handover", headers=maintainer, json={"project_id": target}
        ).status_code

    assert hand(secret, str(project.id)) == 409
    assert hand(done, str(project.id)) == 409
    assert hand(open_task, str(finished.id)) == 409
    assert hand(open_task, str(other.id)) == 404
    assert db_session.scalars(select(PlanningTask)).all() == []


def test_handover_needs_the_organisation_right_and_the_module(
    client: TestClient, db_session: Session, group: Group, idp
) -> None:
    """403 without ``organisation.schreiben``, 404 while the organisation is off."""
    project = make_project(db_session, group, "Sommerfest")
    task = a_task(db_session, group, "Ben")
    only_committee, _m = _limited(
        db_session, group, idp, "sub-w", "ausschuss.lesen", "ausschuss.schreiben"
    )
    both, _m = _limited(
        db_session,
        group,
        idp,
        "sub-both",
        "ausschuss.lesen",
        "ausschuss.schreiben",
        "organisation.schreiben",
    )
    body = {"project_id": str(project.id)}
    url = f"{API}/tasks/{task.id}/handover"

    assert client.post(url, headers=only_committee, json=body).status_code == 403
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    assert client.post(url, headers=both, json=body).status_code == 404
