# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the feedback of events below /api/v1/g/{slug}/organisation (#620).

Covers noting entries (201, 200 for a repeated ``client_id``, 409 ``client_id_taken``, a moment in
the future cut to now, the phase), the rights per project (read permission sees only its own, the
lead and ``organisation.feedback`` see all, a member with only ``organisation.eigene`` notes in
the projects they work in, 404 elsewhere), changing (status needs the right to evaluate: 403),
merging, a photo, the change of a template (preview writes nothing, confirming needs
``organisation.vorlagen``, a project made later from the template holds the new task) and that
deleting a project takes the photos of its entries along.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_project, make_task
from tests.test_inventar_attachments_routes import jpeg_bytes
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    FeedbackStatus,
    Group,
    Membership,
    PlanningAttachment,
    PlanningFeedback,
    PlanningProject,
    PlanningTask,
    PlanningTemplate,
    Role,
    User,
)
from tutti.modules.organisation.blueprint import (
    Assignment,
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    PackagePlan,
    TaskPlan,
    read_template,
)
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.plan_templates import create_template, project_from_template
from tutti.modules.organisation.service import delete_project

BASE = "/api/v1/g/stadt/organisation"
# An event in the past, so the moment of noting lies after it
PAST = date(2026, 6, 6)
FEST = date(2027, 7, 3)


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
def planner(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes the user of the default token a member with every standard role.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: The fake IdP.
    :return: Authorization header of the planner.
    """
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates an event of the group that took place on one day in the past.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=PAST)


def headers(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: The fake IdP.
    :param user: The user.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject))


def membership_of(db: Session, group: Group, user: User) -> Membership:
    """Finds the membership of a user in the group.

    :param db: Database session.
    :param group: The group.
    :param user: The user.
    :return: The membership.
    """
    return db.scalars(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    ).one()


def post(
    client: TestClient, auth: dict[str, str], project: PlanningProject, text: str, **extra
) -> dict:
    """Notes an entry through the API and expects 201.

    :param client: Test client.
    :param auth: Token header.
    :param project: The project.
    :param text: The text.
    :param extra: Further fields of the body.
    :return: The JSON answer.
    """
    response = client.post(
        f"{BASE}/projects/{project.id}/feedback", headers=auth, json={"text": text, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- Noting ---------------------------------------------------------------------------------


def test_create_answers_201_then_200_for_the_same_client_id(
    client, db_session, group, project, planner
):
    """A repeated request with the same ``client_id`` returns the first entry with 200."""
    client_id = "5f0d1c43-6f8f-4c0e-9a39-6e3bd0d3c111"
    first = post(client, planner, project, "Strom am Zelt fehlte", client_id=client_id)

    again = client.post(
        f"{BASE}/projects/{project.id}/feedback",
        headers=planner,
        json={"text": "Strom am Zelt fehlte", "client_id": client_id},
    )

    assert again.status_code == 200, again.text
    assert again.json()["id"] == first["id"]
    assert first["own"] is True and first["author_name"] == "Api User"
    assert first["status"] == "new" and first["client_id"] == client_id
    assert db_session.scalar(select(PlanningFeedback.id).where(PlanningFeedback.id == first["id"]))


def test_create_with_client_id_of_another_member_answers_409(
    client, db_session, group, project, planner, idp
):
    """Another member's ``client_id`` answers 409 with the code ``client_id_taken``."""
    client_id = "5f0d1c43-6f8f-4c0e-9a39-6e3bd0d3c222"
    post(client, planner, project, "Erster", client_id=client_id)
    lena = member_with(db_session, group, ["organisation.lesen"], "Lena")

    response = client.post(
        f"{BASE}/projects/{project.id}/feedback",
        headers=headers(idp, lena),
        json={"text": "Zweiter", "client_id": client_id},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "client_id_taken"


def test_create_cuts_a_moment_in_the_future_and_derives_the_phase(
    client, db_session, group, project, planner
):
    """``noted_at`` later than now counts as now; a moment on the event day is ``during``."""
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    later = post(client, planner, project, "Uhr geht vor", noted_at=future)
    during = post(
        client,
        planner,
        project,
        "Kasse ohne Wechselgeld",
        noted_at=datetime(PAST.year, PAST.month, PAST.day, 12, tzinfo=UTC).isoformat(),
    )

    assert datetime.fromisoformat(later["noted_at"]) <= datetime.now(UTC)
    assert later["phase"] == "after"
    assert during["phase"] == "during"


def test_create_refuses_empty_text_and_task_of_another_project(
    client, db_session, group, project, planner
):
    """An empty text and a task of another project answer 422."""
    other = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    task = make_task(db_session, other)

    empty = client.post(
        f"{BASE}/projects/{project.id}/feedback", headers=planner, json={"text": "   "}
    )
    foreign = client.post(
        f"{BASE}/projects/{project.id}/feedback",
        headers=planner,
        json={"text": "Text", "task_id": str(task.id)},
    )

    assert empty.status_code == 422
    assert foreign.status_code == 422


# --- Rights ---------------------------------------------------------------------------------


def test_reader_sees_only_own_entries_and_may_not_evaluate(
    client, db_session, group, project, planner, idp
):
    """With the read permission a member lists their own entries; others' answer 404."""
    other = post(client, planner, project, "Vom Planer")
    lena = member_with(db_session, group, ["organisation.lesen"], "Lena")
    auth = headers(idp, lena)
    own = post(client, auth, project, "Von Lena")

    listed = client.get(f"{BASE}/projects/{project.id}/feedback", headers=auth).json()
    foreign = client.get(f"{BASE}/feedback/{other['id']}", headers=auth)
    status_change = client.patch(
        f"{BASE}/feedback/{own['id']}", headers=auth, json={"status": "adopt"}
    )
    same_status = client.patch(
        f"{BASE}/feedback/{own['id']}", headers=auth, json={"status": "new", "category": "setup"}
    )
    merge = client.post(
        f"{BASE}/projects/{project.id}/feedback/merge",
        headers=auth,
        json={"target_id": own["id"], "ids": [other["id"]]},
    )
    apply = client.post(
        f"{BASE}/feedback/{own['id']}/apply-to-template", headers=auth, json={"kind": "task"}
    )

    assert [entry["id"] for entry in listed] == [own["id"]]
    assert foreign.status_code == 404
    assert status_change.status_code == 403
    assert same_status.status_code == 200 and same_status.json()["category"] == "setup"
    assert merge.status_code == 403
    assert apply.status_code == 403


def test_lead_of_the_project_evaluates_without_the_right(
    client, db_session, group, project, planner, idp
):
    """The lead sees every entry of their project and sets the status."""
    entry = post(client, planner, project, "Vom Planer")
    lead = member_with(db_session, group, ["organisation.lesen"], "Leiterin")
    project.lead_membership_id = membership_of(db_session, group, lead).id
    db_session.commit()
    auth = headers(idp, lead)

    listed = client.get(f"{BASE}/projects/{project.id}/feedback", headers=auth).json()
    changed = client.patch(f"{BASE}/feedback/{entry['id']}", headers=auth, json={"status": "later"})

    assert [each["id"] for each in listed] == [entry["id"]]
    assert listed[0]["own"] is False
    assert changed.status_code == 200 and changed.json()["status"] == "later"


def test_own_tasks_only_note_in_projects_one_works_in(
    client, db_session, group, project, planner, idp
):
    """With ``organisation.eigene`` alone a member assigned in the project notes, elsewhere 404."""
    helper = member_with(db_session, group, ["organisation.eigene"], "Helfer")
    make_task(
        db_session,
        project,
        "Kasse besetzen",
        assignee_membership_id=membership_of(db_session, group, helper).id,
    )
    elsewhere = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    auth = headers(idp, helper)

    created = post(client, auth, project, "Wechselgeld fehlte")
    refused = client.post(
        f"{BASE}/projects/{elsewhere.id}/feedback", headers=auth, json={"text": "Hallo"}
    )
    listed = client.get(f"{BASE}/projects/{elsewhere.id}/feedback", headers=auth)

    assert created["own"] is True
    assert refused.status_code == 404
    assert listed.status_code == 404


def test_member_without_read_or_own_tasks_answers_403(client, db_session, group, project, idp):
    """Without the read permission and the own tasks the entrance refuses."""
    nobody = member_with(db_session, group, ["noten.lesen"], "Niemand")

    response = client.get(f"{BASE}/projects/{project.id}/feedback", headers=headers(idp, nobody))

    assert response.status_code == 403


def test_entry_of_another_project_in_merge_answers_404(client, db_session, group, project, planner):
    """Merging names entries of the project of the path only."""
    target = post(client, planner, project, "Ziel")
    other_project = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    other = post(client, planner, other_project, "Anderes Projekt")

    response = client.post(
        f"{BASE}/projects/{project.id}/feedback/merge",
        headers=planner,
        json={"target_id": target["id"], "ids": [other["id"]]},
    )

    assert response.status_code == 404


# --- Changing, merging, photos --------------------------------------------------------------


def test_merge_hangs_entries_at_the_target(client, db_session, group, project, planner):
    """Merged entries leave the list and come in ``merged`` of the target."""
    target = post(client, planner, project, "Strom fehlte")
    second = post(client, planner, project, "Kein Strom am Grill")

    merged = client.post(
        f"{BASE}/projects/{project.id}/feedback/merge",
        headers=planner,
        json={"target_id": target["id"], "ids": [second["id"]]},
    )
    listed = client.get(f"{BASE}/projects/{project.id}/feedback", headers=planner).json()

    assert merged.status_code == 200, merged.text
    assert [each["id"] for each in merged.json()["merged"]] == [second["id"]]
    assert [each["id"] for each in listed] == [target["id"]]


def test_patch_emptied_text_answers_422_and_delete_answers_204(
    client, db_session, group, project, planner
):
    """An emptied text is refused, deleting removes the entry."""
    entry = post(client, planner, project, "Weg damit")

    emptied = client.patch(f"{BASE}/feedback/{entry['id']}", headers=planner, json={"text": None})
    deleted = client.delete(f"{BASE}/feedback/{entry['id']}", headers=planner)
    gone = client.get(f"{BASE}/feedback/{entry['id']}", headers=planner)

    assert emptied.status_code == 422
    assert deleted.status_code == 204
    assert gone.status_code == 404


def test_photo_is_stored_as_document_naming_the_entry(client, db_session, group, project, planner):
    """A photo comes back in ``photos`` and as document with ``feedback_id``."""
    entry = post(client, planner, project, "Wasserschaden am Zelt")

    response = client.post(
        f"{BASE}/feedback/{entry['id']}/photo",
        headers=planner,
        files={"file": ("zelt.jpg", jpeg_bytes(), "image/jpeg")},
    )
    read = client.get(f"{BASE}/feedback/{entry['id']}", headers=planner).json()

    assert response.status_code == 201, response.text
    assert response.json()["feedback_id"] == entry["id"]
    assert response.json()["kind"] == "photo"
    assert [photo["id"] for photo in read["photos"]] == [response.json()["id"]]


def photo_of_entry(
    client: TestClient, auth: dict[str, str], project: PlanningProject, text: str
) -> tuple[dict, dict]:
    """Notes an entry and adds a photo to it.

    :param client: Test client.
    :param auth: Token header of the author.
    :param project: The project.
    :param text: Text of the entry.
    :return: The entry and its photo as JSON.
    """
    entry = post(client, auth, project, text)
    response = client.post(
        f"{BASE}/feedback/{entry['id']}/photo",
        headers=auth,
        files={"file": ("zelt.jpg", jpeg_bytes(), "image/jpeg")},
    )
    assert response.status_code == 201, response.text
    return entry, response.json()


def test_photo_of_an_entry_is_hidden_from_other_readers_everywhere(
    client, db_session, group, project, planner, idp
):
    """A reader who did not write the entry gets the photo in no list, no sync, no download."""
    lena = member_with(db_session, group, ["organisation.lesen"], "Lena")
    auth = headers(idp, lena)
    entry, photo = photo_of_entry(client, planner, project, "Wasserschaden am Zelt")
    plain = client.post(
        f"{BASE}/projects/{project.id}/documents",
        headers=planner,
        data={"kind": "photo", "title": "Plan"},
        files={"file": ("plan.jpg", jpeg_bytes(), "image/jpeg")},
    ).json()

    listed = client.get(f"{BASE}/projects/{project.id}/documents", headers=auth).json()
    one = client.get(f"{BASE}/documents/{photo['id']}", headers=auth)
    file = client.get(f"{BASE}/documents/{photo['id']}/file", headers=auth)
    preview = client.get(f"{BASE}/documents/{photo['id']}/preview", headers=auth)
    via_entry = client.get(f"{BASE}/feedback/{entry['id']}/photos/{photo['id']}/file", headers=auth)
    full = client.get(f"{BASE}/sync", headers=auth).json()
    patch = client.patch(f"{BASE}/documents/{photo['id']}", headers=auth, json={"title": "x"})

    assert [each["id"] for each in listed] == [plain["id"]]
    assert (one.status_code, file.status_code, preview.status_code) == (404, 404, 404)
    assert via_entry.status_code == 404
    assert [each["id"] for each in full["documents"]] == [plain["id"]]
    assert patch.status_code in (403, 404)
    assert client.get(f"{BASE}/documents/{plain['id']}/file", headers=auth).status_code == 200


def test_evaluators_and_the_lead_see_every_photo_of_their_project(
    client, db_session, group, project, planner, idp
):
    """The right ``organisation.feedback`` and the lead see photos of all authors in all ways."""
    lena = member_with(db_session, group, ["organisation.lesen"], "Lena")
    _entry, photo = photo_of_entry(client, headers(idp, lena), project, "Becher fehlten")
    lead = member_with(db_session, group, ["organisation.lesen"], "Leiterin")
    project.lead_membership_id = membership_of(db_session, group, lead).id
    db_session.commit()

    for auth in (planner, headers(idp, lead)):
        listed = client.get(f"{BASE}/projects/{project.id}/documents", headers=auth).json()
        file = client.get(f"{BASE}/documents/{photo['id']}/file", headers=auth)
        synced = client.get(f"{BASE}/sync", headers=auth).json()["documents"]
        assert [each["id"] for each in listed] == [photo["id"]]
        assert file.status_code == 200
        assert [each["id"] for each in synced] == [photo["id"]]


def test_author_without_read_permission_gets_the_photo_through_the_entry(
    client, db_session, group, project, planner, idp
):
    """With the own tasks alone the author sees the photo at the entry, not as a document."""
    helper = member_with(db_session, group, ["organisation.eigene"], "Helfer")
    make_task(
        db_session,
        project,
        "Kasse besetzen",
        assignee_membership_id=membership_of(db_session, group, helper).id,
    )
    auth = headers(idp, helper)
    entry, photo = photo_of_entry(client, auth, project, "Wechselgeld fehlte")

    read = client.get(f"{BASE}/feedback/{entry['id']}", headers=auth).json()
    file = client.get(read["photos"][0]["file_path"], headers=auth)
    preview = client.get(read["photos"][0]["preview_path"], headers=auth)
    as_document = client.get(f"{BASE}/documents/{photo['id']}/file", headers=auth)
    foreign = client.get(f"{BASE}/feedback/{entry['id']}/photos/{uuid4()}/file", headers=auth)

    assert (
        read["photos"][0]["file_path"] == f"{BASE}/feedback/{entry['id']}/photos/{photo['id']}/file"
    )
    assert (file.status_code, preview.status_code) == (200, 200)
    assert as_document.status_code == 403
    assert foreign.status_code == 404


def test_deleting_an_entry_deletes_its_photos_and_files(
    client, db_session, settings, group, project, planner
):
    """The photos do not turn into documents of the project, quota and files go as well."""
    entry, photo = photo_of_entry(client, planner, project, "Foto vom Zelt")
    key = file_key(db_session.get(PlanningAttachment, photo["id"]))
    store = file_store(settings)
    assert store.size(key)

    deleted = client.delete(f"{BASE}/feedback/{entry['id']}", headers=planner)

    db_session.expire_all()
    assert deleted.status_code == 204
    assert db_session.scalar(select(PlanningAttachment.id)) is None
    assert store.size(key) is None


def test_deleting_the_project_takes_entries_and_their_photos_along(
    client, db_session, settings, group, project, planner
):
    """Deleting a project removes its entries, the photos and their files without errors."""
    entry = post(client, planner, project, "Foto vom Zelt")
    photo = client.post(
        f"{BASE}/feedback/{entry['id']}/photo",
        headers=planner,
        files={"file": ("zelt.jpg", jpeg_bytes(), "image/jpeg")},
    ).json()
    document = db_session.get(PlanningAttachment, photo["id"])
    key = file_key(document)
    store = file_store(settings)
    assert store.size(key)

    delete_project(db_session, project, store)
    db_session.commit()

    assert db_session.scalar(select(PlanningFeedback.id)) is None
    assert db_session.scalar(select(PlanningAttachment.id)) is None
    assert store.size(key) is None


# --- Back into the template -----------------------------------------------------------------


@pytest.fixture
def from_template(db_session: Session, group: Group) -> tuple[PlanningTemplate, PlanningProject]:
    """Creates a template with a task and a checklist and a past project made from it.

    :param db_session: Database session.
    :param group: The group.
    :return: Template and project.
    """
    template = create_template(
        db_session,
        group,
        Blueprint(
            name="Sommerfest-Vorlage",
            tasks=[TaskPlan(key="bühne", title="Bühne aufbauen", starts=-1, due=-1)],
            checklists=[
                ChecklistPlan(
                    key="pack", name="Packliste", items=[ItemPlan(title="Verlängerungskabel")]
                )
            ],
        ),
    )
    made = project_from_template(db_session, group, template, "Sommerfest 2026", PAST, Assignment())
    db_session.commit()
    return template, made


def adopted(client: TestClient, auth: dict[str, str], project: PlanningProject, text: str) -> dict:
    """Notes an entry and marks it ``adopt``.

    :param client: Test client.
    :param auth: Token header of an evaluator.
    :param project: The project.
    :param text: The text.
    :return: The entry as JSON.
    """
    entry = post(client, auth, project, text)
    response = client.patch(
        f"{BASE}/feedback/{entry['id']}", headers=auth, json={"status": "adopt"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_preview_writes_nothing(client, db_session, group, planner, from_template):
    """``confirm: false`` answers what would change, the template and the entry stay."""
    template, made = from_template
    entry = adopted(client, planner, made, "Strom am Zelt prüfen")

    response = client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template",
        headers=planner,
        json={"kind": "task", "starts_offset": -7, "due_offset": -7},
    )
    db_session.expire_all()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is False
    assert body["template_id"] == str(template.id) and body["title"] == "Strom am Zelt prüfen"
    assert body["origin"] == "Sommerfest 2026"
    assert [task.title for task in read_template(db_session, template).tasks] == ["Bühne aufbauen"]
    assert db_session.get(PlanningFeedback, entry["id"]).status == FeedbackStatus.ADOPT


def test_confirm_needs_the_right_to_maintain_templates(
    client, db_session, group, planner, idp, from_template
):
    """An evaluator without ``organisation.vorlagen`` previews but may not confirm."""
    _template, made = from_template
    entry = adopted(client, planner, made, "Strom am Zelt prüfen")
    evaluator = member_with(
        db_session, group, ["organisation.lesen", "organisation.feedback"], "Auswerterin"
    )
    auth = headers(idp, evaluator)
    change = {"kind": "task", "starts_offset": -7, "due_offset": -7}

    preview = client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template", headers=auth, json=change
    )
    confirm = client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template",
        headers=auth,
        json={**change, "confirm": True},
    )

    assert preview.status_code == 200
    assert confirm.status_code == 403


def test_confirm_changes_template_marks_entry_done_and_new_projects_hold_the_task(
    client, db_session, group, planner, from_template
):
    """Confirming adds the task with its origin; a project made later has it seven days early."""
    template, made = from_template
    entry = adopted(client, planner, made, "Strom am Zelt prüfen")

    response = client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template",
        headers=planner,
        json={"kind": "task", "starts_offset": -7, "due_offset": -7, "confirm": True},
    )
    read = client.get(f"{BASE}/feedback/{entry['id']}", headers=planner).json()
    db_session.expire_all()
    tasks = {task.title: task for task in read_template(db_session, template).tasks}
    later = project_from_template(
        db_session, group, template, "Sommerfest 2027", FEST, Assignment()
    )
    db_session.commit()
    task = db_session.scalar(
        select(PlanningTask).where(
            PlanningTask.project_id == later.id, PlanningTask.title == "Strom am Zelt prüfen"
        )
    )

    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True
    assert read["status"] == "done"
    assert read["applied_template_id"] == str(template.id)
    assert "Strom am Zelt prüfen" in read["applied_change_summary"]
    assert tasks["Strom am Zelt prüfen"].origin == "Sommerfest 2026"
    assert task is not None and task.due_on == FEST - timedelta(days=7)


def test_apply_refuses_entry_not_marked_adopt(client, db_session, group, planner, from_template):
    """Only entries with status ``adopt`` change a template: 422 with a German message."""
    _template, made = from_template
    entry = post(client, planner, made, "Noch neu")

    response = client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template",
        headers=planner,
        json={"kind": "task"},
    )

    assert response.status_code == 422
    assert "Übernehmen" in response.json()["detail"]["message"]


@pytest.fixture
def rich_template(db_session: Session, group: Group) -> tuple[PlanningTemplate, PlanningProject]:
    """Creates a template with a package, a task in it and a checklist, and a project from it.

    :param db_session: Database session.
    :param group: The group.
    :return: Template and project.
    """
    template = create_template(
        db_session,
        group,
        Blueprint(
            name="Fest-Vorlage",
            packages=[PackagePlan(key="tech", name="Technik")],
            tasks=[
                TaskPlan(key="bühne", title="Bühne aufbauen", package="tech", starts=-1, due=-1)
            ],
            checklists=[
                ChecklistPlan(key="pack", name="Packliste", items=[ItemPlan(title="Kabel")])
            ],
        ),
    )
    made = project_from_template(db_session, group, template, "Fest 2026", PAST, Assignment())
    db_session.commit()
    return template, made


def apply_change(client, auth, project, text, **change):
    """Notes an entry, marks it ``adopt`` and confirms a change of its template.

    :param client: Test client.
    :param auth: Token header.
    :param project: The project.
    :param text: The text of the entry.
    :param change: Fields of the body.
    :return: The response.
    """
    entry = adopted(client, auth, project, text)
    return client.post(
        f"{BASE}/feedback/{entry['id']}/apply-to-template",
        headers=auth,
        json={"confirm": True, **change},
    )


def test_apply_takes_short_keys_of_the_template_document(
    client, db_session, group, planner, rich_template
):
    """The keys of ``GET …/templates/{id}`` place a new task, a new item and move a task."""
    template, made = rich_template
    document = client.get(f"{BASE}/templates/{template.id}", headers=planner).json()["document"]
    assert [each["key"] for each in document["packages"]] == ["p1"]

    task = apply_change(
        client, planner, made, "Strom prüfen", kind="task", package_id="p1", starts_offset=-5
    )
    item = apply_change(
        client, planner, made, "Verlängerung", kind="checklist_item", checklist_id="c1"
    )
    moved = apply_change(
        client, planner, made, "Bühne früher", kind="reschedule", task_id="t1", starts_offset=-8
    )
    db_session.expire_all()
    plan = read_template(db_session, template)
    tasks = {each.title: each for each in plan.tasks}

    assert (task.status_code, item.status_code, moved.status_code) == (200, 200, 200)
    assert task.json()["target"] == "Technik" and item.json()["target"] == "Packliste"
    assert tasks["Strom prüfen"].package == plan.packages[0].key
    assert tasks["Bühne aufbauen"].starts == -8
    assert [each.title for each in plan.checklists[0].items] == ["Kabel", "Verlängerung"]


def test_apply_refuses_unknown_key_and_row_ids(client, db_session, group, planner, rich_template):
    """An unknown key or a row id answers 422 naming the field; nothing is written."""
    template, made = rich_template
    row_id = read_template(db_session, template).packages[0].key

    unknown = apply_change(client, planner, made, "Eins", kind="task", package_id="p9")
    wrong_kind = apply_change(client, planner, made, "Zwei", kind="reschedule", task_id="p1")
    by_row = apply_change(client, planner, made, "Drei", kind="task", package_id=row_id)

    for response, field in (
        (unknown, "package_id"),
        (wrong_kind, "task_id"),
        (by_row, "package_id"),
    ):
        assert response.status_code == 422
        assert field in response.json()["detail"]["message"]
    db_session.expire_all()
    assert [each.title for each in read_template(db_session, template).tasks] == ["Bühne aufbauen"]


# --- Evaluating flag and the choice of links (#620) ------------------------------------------


def test_can_evaluate_is_true_for_the_lead_and_the_right_never_by_name(
    client, db_session, group, project, planner, idp
):
    """``can_evaluate`` comes from the rights; a member who only bears the lead's name has none."""
    lead = member_with(db_session, group, ["organisation.lesen"], "Leiterin")
    twin = member_with(db_session, group, ["organisation.lesen"], "Zwilling")
    twin.display_name = lead.display_name
    project.lead_membership_id = membership_of(db_session, group, lead).id
    project.lead_name = twin.display_name
    db_session.commit()
    post(client, headers(idp, lead), project, "Von der Leiterin")
    post(client, headers(idp, twin), project, "Vom Namensvetter")

    as_planner = client.get(f"{BASE}/projects/{project.id}/feedback", headers=planner).json()
    as_lead = client.get(f"{BASE}/projects/{project.id}/feedback", headers=headers(idp, lead))
    as_twin = client.get(f"{BASE}/projects/{project.id}/feedback", headers=headers(idp, twin))

    assert {entry["can_evaluate"] for entry in as_planner} == {True}
    assert {entry["can_evaluate"] for entry in as_lead.json()} == {True}
    assert [entry["can_evaluate"] for entry in as_twin.json()] == [False]


def test_own_tasks_member_links_only_own_tasks(client, db_session, group, project, planner, idp):
    """With ``organisation.eigene`` alone a foreign task of the project cannot be linked."""
    helper = member_with(db_session, group, ["organisation.eigene"], "Helfer")
    mine = make_task(
        db_session,
        project,
        "Kasse besetzen",
        assignee_membership_id=membership_of(db_session, group, helper).id,
    )
    foreign = make_task(db_session, project, "Bühne bauen")
    auth = headers(idp, helper)

    refused = client.post(
        f"{BASE}/projects/{project.id}/feedback",
        headers=auth,
        json={"text": "Strom", "task_id": str(foreign.id)},
    )
    created = post(client, auth, project, "Wechselgeld", task_id=str(mine.id))
    patched = client.patch(
        f"{BASE}/feedback/{created['id']}", headers=auth, json={"task_id": str(foreign.id)}
    )
    unchanged = client.patch(
        f"{BASE}/feedback/{created['id']}", headers=auth, json={"task_id": str(mine.id)}
    )
    by_reader = post(client, planner, project, "Vom Planer", task_id=str(foreign.id))

    assert refused.status_code == 422
    assert patched.status_code == 422
    assert unchanged.status_code == 200
    assert by_reader["task_id"] == str(foreign.id)
