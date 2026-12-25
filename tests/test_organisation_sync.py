# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the offline sync of the planning, GET /api/v1/g/{slug}/organisation/sync (#451).

Covers the full sync with pages, deltas after new, changed and deleted objects, the change numbers
the mapper events of ``tutti.modules.organisation.events`` give to waiting tasks and to the contents
of a deleted work package, expired and damaged cursors, the purge of old deletion records, the
history entry of a tick and the rights of callers. Feedback entries (#620) reach only their author,
in the full sync and in deltas. Changes go through the services, as the routes make them.
"""

import json
from dataclasses import replace
from datetime import date, time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.test_inventar_attachments_routes import jpeg_bytes
from tests.test_inventar_pages import member_with
from tests.test_organisation_notes import pdf_bytes
from tutti.change_sync import CHANGES_RETENTION, Cursor
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.roles import BOARD_KEY, standard_role
from tutti.models import (
    AttachmentKind,
    Group,
    Membership,
    ObjectEvent,
    PlanningSyncDeletion,
    Role,
    ShiftRoleKind,
)
from tutti.modules.organisation import checklists, helpers, notes, shifts
from tutti.modules.organisation.documents import add_document, delete_document
from tutti.modules.organisation.service import (
    PROJECT_KIND,
    MilestoneValues,
    PackageValues,
    TaskValues,
    add_dependency,
    create_milestone,
    create_package,
    delete_package,
    delete_project,
    delete_task,
    update_task,
)
from tutti.modules.organisation.sync import purge_deleted

URL = "/api/v1/g/stadt/organisation/sync"
DAY = date(2027, 6, 10)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake IdP.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def api(idp: FakeIdp) -> dict[str, str]:
    """Returns the header of the default token.

    :param idp: The fake IdP.
    :return: Authorization header.
    """
    return bearer(idp.token())


@pytest.fixture
def planner(db_session: Session, group: Group, api: dict[str, str]) -> None:
    """Makes the user of the default token a member with every right in ``stadt``.

    :param db_session: Database session of the test.
    :param group: The group.
    :param api: Ensures the fake IdP is in place.
    """
    api_member(db_session, group, Role.EDITOR)


def pull(client: TestClient, headers: dict[str, str], since: str | None = None, **params) -> dict:
    """Calls the changes endpoint and expects 200.

    :param client: Test client.
    :param headers: Token header.
    :param since: Cursor or ``None`` for a full sync.
    :param params: Further query parameters.
    :return: The JSON answer.
    """
    query = {**params, **({"since": since} if since else {})}
    response = client.get(URL, headers=headers, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def settle(client: TestClient, headers: dict[str, str]) -> str:
    """Runs a full sync to its end and returns the cursor for deltas.

    :param client: Test client.
    :param headers: Token header.
    :return: Cursor after the last page.
    """
    body = pull(client, headers)
    while body["has_more"]:
        body = pull(client, headers, body["cursor"])
    return body["cursor"]


def ids(body: dict, key: str) -> set[str]:
    """Collects the ids of one list of an answer.

    :param body: JSON answer.
    :param key: Name of the list, e.g. ``tasks``.
    :return: Ids as text.
    """
    return {entry["id"] for entry in body[key]}


def deleted_of(body: dict) -> set[tuple[str, str]]:
    """Collects the deletions of an answer.

    :param body: JSON answer.
    :return: Pairs of kind and id as text.
    """
    return {(entry["kind"], entry["id"]) for entry in body["deleted"]}


def expect_expired(client: TestClient, headers: dict[str, str], since: str) -> None:
    """Expects 410 with the code that makes the app sync in full.

    :param client: Test client.
    :param headers: Token header.
    :param since: The cursor to send.
    """
    response = client.get(URL, headers=headers, params={"since": since})
    assert response.status_code == 410, response.text
    assert response.json()["detail"]["code"] == "cursor_expired"


def test_full_sync_lists_every_kind_in_pages(client, db_session, group, planner, api):
    """A full sync in pages of two lists project, package, task, milestone, list, item and note."""
    project = make_project(db_session, group, event_starts_on=DAY)
    package = create_package(db_session, group, project, PackageValues(name="Bühne"))
    task = make_task(db_session, project, "Zelt aufbauen")
    milestone = create_milestone(
        db_session, group, project, MilestoneValues(name="Plakate", due_on=DAY)
    )
    add_dependency(db_session, task, predecessor_milestone=milestone)
    checklist = checklists.create_checklist(
        db_session, group, project, checklists.ChecklistValues(name="Packliste")
    )
    item = checklists.create_item(
        db_session, group, checklist, checklists.ItemValues(title="Kabel")
    )
    note = notes.create_note(db_session, group, project, notes.NoteValues(title="Idee"), None)
    db_session.commit()

    seen: dict[str, set[str]] = {}
    body = pull(client, api, limit=2)
    pages = 1
    while True:
        assert body["full"] is True
        for key in ("projects", "packages", "tasks", "milestones", "checklists", "notes"):
            seen.setdefault(key, set()).update(ids(body, key))
        seen.setdefault("checklist_items", set()).update(ids(body, "checklist_items"))
        if not body["has_more"]:
            break
        body = pull(client, api, body["cursor"], limit=2)
        pages += 1

    assert pages == 4
    assert seen["projects"] == {str(project.id)}
    assert seen["packages"] == {str(package.id)}
    assert seen["tasks"] == {str(task.id)}
    assert seen["milestones"] == {str(milestone.id)}
    assert seen["checklists"] == {str(checklist.id)}
    assert seen["checklist_items"] == {str(item.id)}
    assert seen["notes"] == {str(note.id)}
    # The cursor of the last page continues with deltas: nothing changed since
    after = pull(client, api, body["cursor"])
    assert after["full"] is False and after["tasks"] == [] and after["deleted"] == []


def test_task_carries_what_it_waits_for(client, db_session, group, planner, api):
    """``depends_on`` names the milestone a task waits for."""
    project = make_project(db_session, group, event_starts_on=DAY)
    task = make_task(db_session, project)
    milestone = create_milestone(
        db_session, group, project, MilestoneValues(name="Plakate", due_on=DAY)
    )
    add_dependency(db_session, task, predecessor_milestone=milestone)
    db_session.commit()

    body = pull(client, api)

    [entry] = body["tasks"]
    assert entry["depends_on"] == [{"kind": "milestone", "id": str(milestone.id)}]


def test_delta_lists_a_changed_task_and_a_new_note(client, db_session, group, planner, api):
    """After the full sync, a delta brings only the changed task and the new note."""
    project = make_project(db_session, group, event_starts_on=DAY)
    task = make_task(db_session, project)
    other = make_task(db_session, project, "Bänke holen")
    cursor = settle(client, api)
    update_task(db_session, group, task, TaskValues(title="Getränke abholen"))
    note = notes.create_note(db_session, group, project, notes.NoteValues(title="Neu"), None)
    db_session.commit()

    body = pull(client, api, cursor)

    assert body["full"] is False
    assert ids(body, "tasks") == {str(task.id)} and str(other.id) not in ids(body, "tasks")
    assert ids(body, "notes") == {str(note.id)}
    assert body["projects"] == []


def test_delta_reports_deletions(client, db_session, group, planner, api):
    """A deleted task and a deleted checklist come as deletion records."""
    project = make_project(db_session, group, event_starts_on=DAY)
    task = make_task(db_session, project)
    checklist = checklists.create_checklist(
        db_session, group, project, checklists.ChecklistValues(name="Packliste")
    )
    db_session.commit()
    cursor = settle(client, api)
    task_id, checklist_id = task.id, checklist.id
    delete_task(db_session, task)
    checklists.delete_checklist(db_session, checklist)
    db_session.commit()

    body = pull(client, api, cursor)

    assert deleted_of(body) == {("task", str(task_id)), ("checklist", str(checklist_id))}


def test_deleting_a_predecessor_brings_the_waiting_task_again(
    client, db_session, group, planner, api
):
    """A task whose predecessor is deleted comes again, with ``depends_on`` empty."""
    project = make_project(db_session, group, event_starts_on=DAY)
    first = make_task(db_session, project, "Zelt bestellen")
    second = make_task(db_session, project, "Zelt aufbauen")
    add_dependency(db_session, second, predecessor_task=first)
    db_session.commit()
    cursor = settle(client, api)
    delete_task(db_session, first)
    db_session.commit()

    body = pull(client, api, cursor)

    [entry] = body["tasks"]
    assert entry["id"] == str(second.id) and entry["depends_on"] == []


def test_deleting_a_package_brings_its_contents_again(client, db_session, group, planner, api):
    """Tasks, lists and notes of a deleted work package come again without the package."""
    project = make_project(db_session, group, event_starts_on=DAY)
    package = create_package(db_session, group, project, PackageValues(name="Bühne"))
    task = make_task(db_session, project)
    update_task(db_session, group, task, TaskValues(title=task.title, package_id=package.id))
    checklist = checklists.create_checklist(
        db_session,
        group,
        project,
        checklists.ChecklistValues(name="Packliste", package_id=package.id),
    )
    db_session.commit()
    cursor = settle(client, api)
    package_id = package.id
    delete_package(db_session, package)
    db_session.commit()

    body = pull(client, api, cursor)

    assert ("package", str(package_id)) in deleted_of(body)
    assert ids(body, "tasks") == {str(task.id)}
    assert ids(body, "checklists") == {str(checklist.id)}
    assert all(entry["package_id"] is None for entry in body["tasks"] + body["checklists"])


def test_tick_comes_in_the_delta_and_in_the_history(client, db_session, group, planner, api):
    """Ticking an item lists it again and records ``checked`` in the history of the project."""
    project = make_project(db_session, group, event_starts_on=DAY)
    checklist = checklists.create_checklist(
        db_session, group, project, checklists.ChecklistValues(name="Packliste")
    )
    item = checklists.create_item(
        db_session, group, checklist, checklists.ItemValues(title="Kabel")
    )
    db_session.commit()
    cursor = settle(client, api)
    user = make_user(db_session, "Ella")

    checklists.set_item_checked(db_session, item, True, user)
    checklists.set_item_checked(db_session, item, False, user)
    db_session.commit()

    body = pull(client, api, cursor)
    assert ids(body, "checklist_items") == {str(item.id)}
    assert body["checklist_items"][0]["checked"] is False
    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.kind == PROJECT_KIND, ObjectEvent.object_id == project.id)
        .where(ObjectEvent.event.in_(["checked", "unchecked"]))
        .order_by(ObjectEvent.occurred_at, ObjectEvent.id)
    ).all()
    assert sorted(event.event for event in events) == ["checked", "unchecked"]
    assert all(event.data == {"checklist": "Packliste", "item": "Kabel"} for event in events)


@pytest.mark.parametrize("cursor", ["kaputt", "", "W10", "WyJmdWxsIiwxLDAsMCwidGFzayIsIngiXQ"])
def test_damaged_cursor_answers_410(client, db_session, group, planner, api, cursor):
    """A cursor that is no planning cursor answers 410."""
    if cursor == "":
        assert pull(client, api, cursor)["full"] is True
        return
    expect_expired(client, api, cursor)


def test_cursor_from_the_future_answers_410(client, db_session, group, planner, api):
    """A cursor ahead of the counter of the group answers 410."""
    now = Cursor.decode(settle(client, api))
    expect_expired(client, api, replace(now, seq=10**9).encode())


def test_change_of_rights_expires_the_cursor(client, db_session, group, idp):
    """When a member's roles change, an old cursor answers 410."""
    user = member_with(db_session, group, ["organisation.lesen"], "Lena")
    headers = bearer(idp.token(sub=user.oidc_subject))
    make_project(db_session, group)
    cursor = settle(client, headers)
    membership = db_session.scalars(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    ).one()
    membership.roles.append(standard_role(db_session, group.id, BOARD_KEY))
    db_session.commit()

    expect_expired(client, headers, cursor)


def test_purge_removes_old_deletion_records_and_expires_older_cursors(
    client, db_session, group, planner, api
):
    """Deletion records past the retention vanish; a cursor from before them answers 410."""
    project = make_project(db_session, group)
    task = make_task(db_session, project)
    cursor = settle(client, api)
    task_id = task.id
    delete_task(db_session, task)
    db_session.commit()
    db_session.execute(
        update(PlanningSyncDeletion)
        .where(PlanningSyncDeletion.object_id == task_id)
        .values(deleted_at=PlanningSyncDeletion.deleted_at - CHANGES_RETENTION - timedelta(days=1))
    )
    db_session.commit()

    expect_expired(client, api, cursor)

    assert not db_session.scalars(
        select(PlanningSyncDeletion).where(PlanningSyncDeletion.object_id == task_id)
    ).all()


def test_purge_keeps_recent_deletion_records(db_session, group):
    """A young deletion record stays."""
    project = make_project(db_session, group)
    task = make_task(db_session, project)
    task_id = task.id
    delete_task(db_session, task)
    db_session.commit()

    purge_deleted(db_session, group)
    db_session.commit()

    assert db_session.scalars(
        select(PlanningSyncDeletion).where(PlanningSyncDeletion.object_id == task_id)
    ).all()


def test_cursor_of_another_group_never_shows_foreign_objects(
    client, db_session, group, planner, api
):
    """Objects of another group never appear, whatever cursor is sent."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    foreign = make_project(db_session, other, "Fremdes Fest")
    make_task(db_session, foreign)

    body = pull(client, api)

    assert body["projects"] == [] and body["tasks"] == []


def test_non_member_answers_404(client, db_session, group, api):
    """Someone without membership gets 404."""
    assert client.get(URL, headers=api).status_code == 404


def test_member_without_read_permission_answers_403(client, db_session, group, idp):
    """A member without ``organisation.lesen`` gets 403."""
    user = member_with(db_session, group, [], "Ohne")

    response = client.get(URL, headers=bearer(idp.token(sub=user.oidc_subject)))

    assert response.status_code == 403


def test_request_without_token_answers_401(client, db_session, group):
    """Without a bearer token the endpoint answers 401."""
    assert client.get(URL).status_code == 401


def test_switched_off_module_answers_404(client, db_session, group, planner, api):
    """A group without the module gets 404."""
    group.enabled_modules = [m for m in group.enabled_modules if m != "organisation"]
    db_session.commit()

    assert client.get(URL, headers=api).status_code == 404


def test_limit_out_of_range_answers_422(client, db_session, group, planner, api):
    """A limit of 0 or above the maximum answers 422."""
    assert client.get(URL, headers=api, params={"limit": 0}).status_code == 422
    assert client.get(URL, headers=api, params={"limit": 5000}).status_code == 422


def add_pdf(db: Session, settings: Settings, project, task=None):  # noqa: ANN001, ANN201
    """Stores a small document at a project, optionally at one of its tasks.

    :param db: Database session of the test.
    :param settings: Settings naming the file store.
    :param project: The project.
    :param task: Task of the project, or ``None``.
    :return: The new document.
    """
    return add_document(
        db,
        settings,
        project,
        AttachmentKind.DOCUMENT,
        pdf_bytes(),
        "plan.pdf",
        task_id=task.id if task else None,
    )


def test_deleting_a_project_reports_it_and_its_documents(
    client, db_session, group, planner, api, settings
):
    """A deleted project comes as deleted with its documents; nothing of it comes back changed."""
    project = make_project(db_session, group, event_starts_on=DAY)
    task = make_task(db_session, project)
    document = add_pdf(db_session, settings, project)
    db_session.commit()
    cursor = settle(client, api)
    project_id, document_id = project.id, document.id
    delete_project(db_session, project, file_store(settings))
    db_session.commit()

    body = pull(client, api, cursor)

    assert ("project", str(project_id)) in deleted_of(body)
    assert ("document", str(document_id)) in deleted_of(body)
    for key in ("projects", "packages", "tasks", "milestones", "checklists", "documents"):
        assert body[key] == [], key
    assert str(task.id) not in {entry["id"] for entry in body["deleted"] if entry["kind"] != "task"}


def test_deleting_an_item_a_note_and_a_document_reports_each(
    client, db_session, group, planner, api, settings
):
    """A deleted checklist item, note and document each come as a deletion of their kind."""
    project = make_project(db_session, group, event_starts_on=DAY)
    checklist = checklists.create_checklist(
        db_session, group, project, checklists.ChecklistValues(name="Packliste")
    )
    item = checklists.create_item(
        db_session, group, checklist, checklists.ItemValues(title="Kabel")
    )
    note = notes.create_note(db_session, group, project, notes.NoteValues(title="Idee"), None)
    document = add_pdf(db_session, settings, project)
    db_session.commit()
    cursor = settle(client, api)
    ids_before = {"checklist_item": item.id, "note": note.id, "document": document.id}
    checklists.delete_item(db_session, item)
    notes.delete_note(db_session, note)
    delete_document(db_session, settings, document)
    db_session.commit()

    body = pull(client, api, cursor)

    assert deleted_of(body) == {(kind, str(value)) for kind, value in ids_before.items()}
    assert ids(body, "checklists") <= {str(checklist.id)}


def test_deleting_a_task_brings_its_documents_again_without_it(
    client, db_session, group, planner, api, settings
):
    """Documents of a deleted task stay at the project and come again without ``task_id``."""
    project = make_project(db_session, group, event_starts_on=DAY)
    task = make_task(db_session, project)
    document = add_pdf(db_session, settings, project, task)
    db_session.commit()
    cursor = settle(client, api)
    task_id = task.id
    delete_task(db_session, task)
    db_session.commit()
    # The database empties the task of the document; the test session keeps its objects after a
    # commit, a request of the app reads them fresh
    db_session.expire_all()

    body = pull(client, api, cursor)

    assert ("task", str(task_id)) in deleted_of(body)
    [entry] = body["documents"]
    assert entry["id"] == str(document.id) and entry["task_id"] is None


def test_reset_of_a_checklist_is_one_entry_in_the_history(db_session, group):
    """Resetting a list records ``reset`` once with the number of ticks; an empty reset nothing."""
    project = make_project(db_session, group, event_starts_on=DAY)
    checklist = checklists.create_checklist(
        db_session, group, project, checklists.ChecklistValues(name="Kasse")
    )
    user = make_user(db_session, "Ella")
    for title in ("Wechselgeld", "Quittungsblock", "Stift"):
        item = checklists.create_item(
            db_session, group, checklist, checklists.ItemValues(title=title)
        )
        if title != "Stift":
            checklists.set_item_checked(db_session, item, True, user)

    assert checklists.reset_checklist(db_session, checklist) == 2
    assert checklists.reset_checklist(db_session, checklist) == 0
    db_session.commit()

    resets = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == PROJECT_KIND,
            ObjectEvent.object_id == project.id,
            ObjectEvent.event == "reset",
        )
    ).all()
    assert [event.data for event in resets] == [{"checklist": "Kasse", "cleared": 2}]


# --- shift plan (#541, offline since 06.12.2026) ----------------------------------------------

PHONE = "0170 1234567"
MAIL = "erika@example.org"
SECRET = "nur für die Kartei"


def shift_plan_world(db: Session, group: Group) -> dict:
    """Builds a project with a shift plan: day, area, shift, two places and a duty.

    :param db: Database session of the test.
    :param group: The group.
    :return: The rows by name.
    """
    project = make_project(db, group, event_starts_on=DAY)
    person = helpers.create_person(
        db,
        group,
        helpers.PersonValues(
            last_name="Beispiel", first_name="Erika", phone=PHONE, email=MAIL, note=SECRET
        ),
    )
    day = shifts.create_day(db, group, project, shifts.DayValues(day=DAY, title="Festtag"))
    area = shifts.create_area(db, group, project, shifts.AreaValues(name="Kasse"))
    shift = shifts.create_shift(
        db,
        group,
        project,
        shifts.ShiftValues(area_id=area.id, day_id=day.id, starts_at=time(14), ends_at=time(18)),
    )
    place = shifts.add_assignment(
        db,
        group,
        shift,
        shifts.AssignmentValues(person_id=person.id, starts_at=time(15), tentative=True),
    )
    guests = shifts.add_assignment(
        db, group, shift, shifts.AssignmentValues(placeholder="Musikverein Nachbarort", places=2)
    )
    role = shifts.create_role(
        db,
        group,
        project,
        shifts.RoleValues(day_id=day.id, area_id=area.id, person_id=person.id, role="Kassenchefin"),
    )
    db.commit()
    return {
        "project": project,
        "person": person,
        "day": day,
        "area": area,
        "shift": shift,
        "place": place,
        "guests": guests,
        "role": role,
    }


def test_full_sync_brings_the_shift_plan_with_names_only(client, db_session, group, idp):
    """A reader gets days, areas, shifts, places and duties by name, never card index fields."""
    world = shift_plan_world(db_session, group)
    user = member_with(db_session, group, ["organisation.lesen"], "Lena")
    headers = bearer(idp.token(sub=user.oidc_subject))

    body = pull(client, headers)

    assert ids(body, "shift_days") == {str(world["day"].id)}
    assert ids(body, "shift_areas") == {str(world["area"].id)}
    [shift] = body["shifts"]
    assert shift["version"] == world["shift"].version and shift["end_time"] == "18:00"
    places = {entry["id"]: entry for entry in body["shift_assignments"]}
    mine = places[str(world["place"].id)]
    assert (mine["kind"], mine["name"], mine["tentative"], mine["start_time"]) == (
        "person",
        "Erika Beispiel",
        True,
        "15:00",
    )
    guests = places[str(world["guests"].id)]
    assert (guests["kind"], guests["name"], guests["places"]) == (
        "placeholder",
        "Musikverein Nachbarort",
        2,
    )
    [role] = body["shift_roles"]
    assert (role["name"], role["role"], role["kind"]) == ("Erika Beispiel", "Kassenchefin", "lead")
    text = json.dumps(body)
    assert PHONE not in text and MAIL not in text and SECRET not in text


def test_shift_changes_come_in_the_delta(client, db_session, group, planner, api):
    """A new place renumbers the place and the shift (its version rises), nothing else."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)

    added = shifts.add_assignment(
        db_session, group, world["shift"], shifts.AssignmentValues(placeholder="Jugend")
    )
    db_session.commit()

    body = pull(client, api, cursor)
    assert ids(body, "shift_assignments") == {str(added.id)}
    assert ids(body, "shifts") == {str(world["shift"].id)}
    assert body["shift_days"] == [] and body["shift_roles"] == []


def test_renaming_a_person_brings_their_places_and_duties_again(
    client, db_session, group, planner, api
):
    """A new name in the card index renumbers the places and duties that show it."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)

    helpers.update_person(
        db_session,
        group,
        world["person"],
        helpers.PersonValues(last_name="Muster", first_name="Erika", phone=PHONE, email=MAIL),
    )
    db_session.commit()

    body = pull(client, api, cursor)
    assert ids(body, "shift_assignments") == {str(world["place"].id)}
    assert [entry["name"] for entry in body["shift_assignments"]] == ["Erika Muster"]
    assert [entry["name"] for entry in body["shift_roles"]] == ["Erika Muster"]


def test_changing_only_the_phone_number_does_not_touch_the_plan(
    client, db_session, group, planner, api
):
    """Fields of the card index the plan does not show renumber nothing in it."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)

    helpers.update_person(
        db_session,
        group,
        world["person"],
        helpers.PersonValues(last_name="Beispiel", first_name="Erika", phone="0171 7654321"),
    )
    db_session.commit()

    body = pull(client, api, cursor)
    assert body["shift_assignments"] == [] and body["shift_roles"] == []


def test_deleting_a_person_shows_their_place_as_deleted(client, db_session, group, planner, api):
    """A person deleted from the card index leaves the place as „Person gelöscht“."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)

    helpers.delete_person(db_session, world["person"])
    db_session.commit()
    db_session.expire_all()

    body = pull(client, api, cursor)
    [place] = [e for e in body["shift_assignments"] if e["id"] == str(world["place"].id)]
    assert (place["kind"], place["name"], place["person_id"]) == (
        "deleted",
        "Person gelöscht",
        None,
    )
    [role] = body["shift_roles"]
    assert role["person_id"] is None and role["role"] == "Kassenchefin"


def shift_plan_ids(world: dict) -> set[tuple[str, str]]:
    """Lists the rows of the shift plan of a world as deletions would name them.

    :param world: What ``shift_plan_world`` built.
    :return: Pairs of kind and id.
    """
    return {
        ("shift_day", str(world["day"].id)),
        ("shift_area", str(world["area"].id)),
        ("shift", str(world["shift"].id)),
        ("shift_assignment", str(world["place"].id)),
        ("shift_assignment", str(world["guests"].id)),
        ("shift_role", str(world["role"].id)),
    }


def test_deleting_a_day_reports_its_shifts_places_and_duties(
    client, db_session, group, planner, api
):
    """The rows the database removes with a day come as deletions; the area stays."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)
    expected = shift_plan_ids(world) - {("shift_area", str(world["area"].id))}

    shifts.delete_day(db_session, world["day"])
    db_session.commit()

    body = pull(client, api, cursor)
    assert deleted_of(body) == expected


def test_deleting_an_area_reports_its_shifts_places_and_duties(
    client, db_session, group, planner, api
):
    """The rows the database removes with an area come as deletions; the day stays."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)
    expected = shift_plan_ids(world) - {("shift_day", str(world["day"].id))}

    shifts.delete_area(db_session, world["area"])
    db_session.commit()

    body = pull(client, api, cursor)
    assert deleted_of(body) == expected


def test_deleting_a_shift_a_place_and_a_duty_reports_each(client, db_session, group, planner, api):
    """A deleted shift takes its places along; a freed place and a deleted duty come too."""
    world = shift_plan_world(db_session, group)
    other = shifts.create_shift(
        db_session,
        group,
        world["project"],
        shifts.ShiftValues(
            area_id=world["area"].id, day_id=world["day"].id, starts_at=time(18), until_close=True
        ),
    )
    late = shifts.add_assignment(
        db_session, group, other, shifts.AssignmentValues(placeholder="Feuerwehr")
    )
    db_session.commit()
    cursor = settle(client, api)

    shifts.delete_shift(db_session, other)
    shifts.remove_assignment(db_session, world["guests"])
    shifts.delete_role(db_session, world["role"])
    db_session.commit()

    body = pull(client, api, cursor)
    assert {
        ("shift", str(other.id)),
        ("shift_assignment", str(late.id)),
        ("shift_assignment", str(world["guests"].id)),
        ("shift_role", str(world["role"].id)),
    } <= deleted_of(body)


def test_deleting_a_project_reports_its_shift_plan(
    client, db_session, group, planner, api, settings
):
    """Every row of the shift plan of a deleted project comes as a deletion of its own."""
    world = shift_plan_world(db_session, group)
    cursor = settle(client, api)

    delete_project(db_session, world["project"], file_store(settings))
    db_session.commit()

    body = pull(client, api, cursor)
    assert shift_plan_ids(world) | {("project", str(world["project"].id))} <= deleted_of(body)


def test_shift_plan_of_another_group_never_shows(client, db_session, group, planner, api):
    """The shift plan of another group stays out of every answer."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    shift_plan_world(db_session, other)

    body = pull(client, api)

    for key in ("shift_days", "shift_areas", "shifts", "shift_assignments", "shift_roles"):
        assert body[key] == [], key


def test_a_new_display_name_or_a_member_leaving_brings_their_duties_again(
    client, db_session, group, planner, api
):
    """A duty naming a member comes again with a new display name and keeps its function after."""
    world = shift_plan_world(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Tom Muster"), Role.MEMBER)
    duty = shifts.create_role(
        db_session,
        group,
        world["project"],
        shifts.RoleValues(
            day_id=world["day"].id, kind=ShiftRoleKind.FIRST, membership_id=member.id, role="Erster"
        ),
    )
    db_session.commit()
    cursor = settle(client, api)

    member.user.display_name = "Tom Beispiel"
    db_session.commit()
    body = pull(client, api, cursor)
    assert [(e["id"], e["name"]) for e in body["shift_roles"]] == [(str(duty.id), "Tom Beispiel")]

    # A member leaving changes who belongs to the group: the cursor expires, the full sync shows it
    db_session.delete(member)
    db_session.commit()
    db_session.expire_all()
    expect_expired(client, api, body["cursor"])
    names = {e["id"]: e["name"] for e in pull(client, api)["shift_roles"]}
    # Only the function is left, as the plan shows it („Erster (offen)“)
    assert names[str(duty.id)] is None


def test_tick_and_shift_plan_on_one_page_keep_the_name_of_who_ticked(
    client, db_session, group, planner, api
):
    """Names of the shift plan never replace who ticked an item on the same page."""
    world = shift_plan_world(db_session, group)
    checklist = checklists.create_checklist(
        db_session, group, world["project"], checklists.ChecklistValues(name="Packliste")
    )
    item = checklists.create_item(
        db_session, group, checklist, checklists.ItemValues(title="Kabel")
    )
    db_session.commit()
    cursor = settle(client, api)

    checklists.set_item_checked(db_session, item, True, make_user(db_session, "Ella"))
    shifts.add_assignment(
        db_session, group, world["shift"], shifts.AssignmentValues(placeholder="Jugend")
    )
    db_session.commit()

    body = pull(client, api, cursor)
    assert body["shift_assignments"]
    [entry] = body["checklist_items"]
    assert entry["checked_by_name"] == "Ella"


def test_a_duty_without_function_shows_deleted_after_its_person_is_gone(
    client, db_session, group, planner, api
):
    """A duty left with neither person, member nor function shows „Person gelöscht“."""
    world = shift_plan_world(db_session, group)
    bare = shifts.create_role(
        db_session,
        group,
        world["project"],
        shifts.RoleValues(
            day_id=world["day"].id, kind=ShiftRoleKind.LAST, person_id=world["person"].id
        ),
    )
    db_session.commit()
    cursor = settle(client, api)

    helpers.delete_person(db_session, world["person"])
    db_session.commit()
    db_session.expire_all()

    names = {e["id"]: e["name"] for e in pull(client, api, cursor)["shift_roles"]}
    assert names[str(bare.id)] == "Person gelöscht"
    assert names[str(world["role"].id)] is None


def test_a_new_display_name_of_a_linked_member_brings_the_places_again(
    client, db_session, group, planner, api
):
    """A person of the card index linked to a member shows the member's new display name."""
    world = shift_plan_world(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Erika Konto"), Role.MEMBER)
    world["person"].membership_id = member.id
    db_session.commit()
    cursor = settle(client, api)

    member.user.display_name = "Erika Neu"
    db_session.commit()

    body = pull(client, api, cursor)
    assert [(e["id"], e["name"]) for e in body["shift_assignments"]] == [
        (str(world["place"].id), "Erika Neu")
    ]
    assert [e["name"] for e in body["shift_roles"]] == ["Erika Neu"]


def test_feedback_reaches_only_its_author_in_full_sync_and_delta(
    client, db_session, settings, group, idp
):
    """Member A syncs only their own entries and the photo naming one; B's entries never come."""
    from tutti.modules.organisation import feedback

    anna = member_with(db_session, group, ["organisation.lesen"], "Anna")
    bert = member_with(db_session, group, ["organisation.lesen"], "Bert")
    headers = bearer(idp.token(sub=anna.oidc_subject))
    project = make_project(db_session, group, event_starts_on=DAY)
    own, _new = feedback.create_feedback(db_session, group, project, "Strom fehlte", anna)
    feedback.create_feedback(db_session, group, project, "Von Bert", bert)
    photo = feedback.add_feedback_photo(
        db_session, settings, project, own, jpeg_bytes(), "zelt.jpg", anna
    )
    db_session.commit()

    listed = pull(client, headers, limit=500)
    assert not listed["has_more"]
    full = listed["cursor"]
    assert [entry["id"] for entry in listed["feedback"]] == [str(own.id)]
    assert listed["feedback"][0]["text"] == "Strom fehlte"
    documents = {entry["id"]: entry for entry in listed["documents"]}
    assert documents[str(photo.id)]["feedback_id"] == str(own.id)

    later, _new = feedback.create_feedback(db_session, group, project, "Noch was", anna)
    feedback.create_feedback(db_session, group, project, "Bert wieder", bert)
    db_session.commit()

    delta = pull(client, headers, full)
    assert [entry["id"] for entry in delta["feedback"]] == [str(later.id)]
