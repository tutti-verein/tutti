# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages and the API of templates, copies and shifts of projects (#448).

Covers the template pages (list, head form, entries of every kind with errors at the field,
export and import of the JSON file, delete), a project from a template with preview and
suggested people, a project saved as template, "Nächstes Mal planen" and shifting a project, and
the rights: templates need ``organisation.vorlagen``, creating a project from one also
``organisation.schreiben``, copy and shift ``organisation.schreiben``; another group answers 404.
The same through the API.
"""

import json
from datetime import date, timedelta
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    PlanningProject,
    PlanningTask,
    PlanningTemplate,
    ProjectStatus,
    Role,
    RolePermission,
)
from tutti.modules.organisation.blueprint import read_template
from tutti.modules.organisation.plan_templates import save_as_template
from tutti.modules.organisation.service import (
    Person,
    ProjectValues,
    TaskValues,
    create_project,
    create_task,
)

ORG = "/g/beispiel/organisation"
DAY = date(2026, 7, 4)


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


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def join_with(db: Session, group: Group, name: str, *permissions: str) -> Membership:
    """Adds a member whose own role holds exactly the given permissions.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param permissions: Keys of the permissions.
    :return: The membership.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    membership = join(db, group, name)
    membership.roles = [*membership.roles, role]
    db.commit()
    return membership


def festival(db: Session, group: Group, lead: Membership) -> PlanningProject:
    """Builds a finished festival with one task of the lead.

    :param db: Database session.
    :param group: The group.
    :param lead: Lead and responsible member.
    :return: The project.
    """
    project = create_project(
        db,
        group,
        ProjectValues(
            name="Sommerfest 2026",
            event_starts_on=DAY,
            event_ends_on=DAY,
            status=ProjectStatus.PLANNING,
            lead=Person(membership_id=lead.id),
        ),
    )
    create_task(
        db,
        group,
        project,
        TaskValues(
            title="Ausschank anmelden",
            assignee=Person(membership_id=lead.id),
            due_on=DAY - timedelta(days=42),
        ),
    )
    db.commit()
    return project


def test_template_pages_build_a_template_entry_by_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Head, package, tasks with a dependency, milestone and checklist; errors at the field."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    empty = client.get(f"{ORG}/templates")
    form = client.get(f"{ORG}/templates/new")
    bad = client.post(f"{ORG}/templates", data={"name": "", "kind": "event", "event_days": "1"})
    created = client.post(
        f"{ORG}/templates",
        data={"name": "Frühjahrskonzert", "kind": "event", "event_days": "1", "starts": "-120"},
        follow_redirects=False,
    )
    template = db_session.scalars(select(PlanningTemplate)).one()
    base = f"{ORG}/templates/{template.id}"
    package = client.post(f"{base}/packages", data={"name": "Werbung", "role": "Schriftführung"})
    package_key = read_template(db_session, template).packages[0].key
    first = client.post(
        f"{base}/tasks",
        data={"name": "Saal reservieren", "due": "-100", "role": "Vorsitz"},
    )
    first_key = read_template(db_session, template).tasks[0].key
    late = client.post(
        f"{base}/tasks",
        data={"name": "Plakate", "package": package_key, "due": "-21", "depends_on": first_key},
    )
    quarter = client.post(f"{base}/tasks", data={"name": "Probe", "due": "-1", "due_time": "19:10"})
    milestone = client.post(f"{base}/milestones", data={"name": "Programm steht", "due": "-60"})
    checklist = client.post(
        f"{base}/checklists",
        data={"name": "Ablauf Konzerttag", "items": "18:00 Saal öffnen | Vorsitz\nKasse zählen"},
    )
    page = client.get(base)

    assert empty.status_code == 200 and "Frühjahrskonzert" not in empty.text
    assert form.status_code == 200
    assert bad.status_code == 400 and "is-invalid" in bad.text
    assert created.status_code == 303 and created.headers["location"] == base
    assert package.status_code == 200 and first.status_code == 200 and late.status_code == 200
    assert quarter.status_code == 400 and "15 Minuten" in quarter.text
    assert milestone.status_code == 200 and checklist.status_code == 200
    plan = read_template(db_session, template)
    assert [each.title for each in plan.tasks] == ["Saal reservieren", "Plakate"]
    assert plan.tasks[1].depends_on == [first_key] and plan.tasks[1].package == package_key
    assert [(each.title, each.role) for each in plan.checklists[0].items] == [
        ("Saal öffnen", "Vorsitz"),
        ("Kasse zählen", None),
    ]
    for text in (
        "Werbung",
        "Saal reservieren",
        "100 Tage vorher",
        "Programm steht",
        "Kasse zählen",
    ):
        assert text in page.text

    task_page = client.get(f"{base}/tasks/{plan.tasks[1].key}")
    changed = client.post(
        f"{base}/tasks/{plan.tasks[1].key}", data={"name": "Plakate drucken", "due": "-28"}
    )
    deleted = client.post(f"{base}/milestones/{plan.milestones[0].key}/delete")
    assert task_page.status_code == 200 and "Plakate" in task_page.text
    assert changed.status_code == 200 and deleted.status_code == 200
    plan = read_template(db_session, template)
    assert plan.tasks[1].title == "Plakate drucken" and plan.tasks[1].due == -28
    assert plan.milestones == []


def test_export_and_import_of_a_template_file(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The exported file imports again as a new template; a broken file shows its error."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    template = save_as_template(
        db_session, group, festival(db_session, group, editor), "Sommerfest", {}
    )
    db_session.commit()
    log_in(client, editor.user, settings)

    exported = client.get(f"{ORG}/templates/{template.id}/export.json")
    data = exported.json()
    data["name"] = "Sommerfest Musterhausen"
    imported = client.post(
        f"{ORG}/templates/import",
        files={"file": ("vorlage.json", json.dumps(data).encode(), "application/json")},
        follow_redirects=False,
    )
    broken = client.post(
        f"{ORG}/templates/import",
        files={"file": ("vorlage.json", b"{kein json", "application/json")},
    )

    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    assert data["format"] == "tutti.organisation.template"
    assert imported.status_code == 303
    names = set(db_session.scalars(select(PlanningTemplate.name)))
    assert names == {"Sommerfest", "Sommerfest Musterhausen"}
    assert broken.status_code == 400 and "keine JSON-Datei" in broken.text


def test_export_of_a_template_named_beyond_latin_1(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A Polish letter in the name ends up in the file name instead of an error (#1103)."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    project = festival(db_session, group, editor)
    template = save_as_template(db_session, group, project, "Święto Łąki", {})
    db_session.commit()
    log_in(client, editor.user, settings)

    exported = client.get(f"{ORG}/templates/{template.id}/export.json")

    assert exported.status_code == 200
    disposition = exported.headers["content-disposition"]
    assert disposition == f"attachment; filename*=utf-8''{quote('vorlage-święto-łąki.json')}"


def test_project_from_template_with_preview_and_suggestions(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The preview computes the days; the person of last time is suggested and assigned."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    last = festival(db_session, group, editor)
    template = save_as_template(
        db_session,
        group,
        last,
        "Sommerfest",
        {f"m:{editor.id}": "Vorsitz"},
        lead_role="Vorsitz",
        write_back=True,
    )
    db_session.commit()
    log_in(client, editor.user, settings)
    base = f"{ORG}/templates/{template.id}"
    anchor = DAY + timedelta(days=364)

    preview = client.get(f"{base}/use", params={"anchor": anchor.isoformat()})
    missing = client.post(f"{base}/projects", data={"name": "Sommerfest 2027"})
    created = client.post(
        f"{base}/projects",
        data={
            "name": "Sommerfest 2027",
            "anchor": anchor.isoformat(),
            "lead_membership_id": str(editor.id),
            "roles": ["Vorsitz"],
            "members": [str(editor.id)],
            "names": [""],
        },
        follow_redirects=False,
    )

    assert preview.status_code == 200
    assert (anchor - timedelta(days=42)).strftime("%d.%m.%Y") in preview.text
    assert str(editor.id) in preview.text  # suggested from last time
    assert missing.status_code == 400 and "Veranstaltungstag" in missing.text
    assert created.status_code == 303
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest 2027")
    ).one()
    assert project.origin_template_id == template.id and project.origin_project_id == last.id
    task = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == project.id)
    ).one()
    assert task.due_on == anchor - timedelta(days=42)
    assert task.assignee_membership_id == editor.id
    page = client.get(created.headers["location"])
    assert "Vorlage" in page.text and "Vorheriges Mal" in page.text


def test_save_copy_and_shift_from_the_project_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The project page leads to template, copy and shift; each does what it says."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    project = festival(db_session, group, editor)
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}"

    page = client.get(base)
    save_form = client.get(f"{base}/template")
    saved = client.post(
        f"{base}/template",
        data={
            "name": "Sommerfest",
            "lead_role": "Vorsitz",
            "person_keys": [f"m:{editor.id}"],
            "person_roles": ["Vorsitz"],
        },
        follow_redirects=False,
    )
    copy_form = client.get(f"{base}/copy")
    copied = client.post(
        f"{base}/copy",
        data={"name": "Sommerfest 2027", "anchor": "2027-07-03", "keep_people": "true"},
        follow_redirects=False,
    )
    shift_form = client.get(f"{base}/shift")
    shifted = client.post(f"{base}/shift", data={"anchor": "2026-07-11"}, follow_redirects=False)
    no_anchor = client.post(f"{base}/shift", data={"anchor": ""})

    for link in ("/template", "/copy", "/shift"):
        assert f"{base}{link}" in page.text
    assert save_form.status_code == 200 and "Ella" in save_form.text
    assert saved.status_code == 303
    template = db_session.scalars(select(PlanningTemplate)).one()
    assert read_template(db_session, template).tasks[0].role == "Vorsitz"
    assert copy_form.status_code == 200 and copied.status_code == 303
    copy = db_session.scalars(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest 2027")
    ).one()
    assert copy.event_starts_on == date(2027, 7, 3) and copy.origin_project_id == project.id
    assert shift_form.status_code == 200 and shifted.status_code == 303
    db_session.expire_all()
    assert db_session.get(PlanningProject, project.id).event_starts_on == date(2026, 7, 11)
    task = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == project.id)
    ).one()
    assert task.due_on == date(2026, 7, 11) - timedelta(days=42)
    assert no_anchor.status_code == 400


def test_rights_of_templates_copies_and_shifts(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Members see no templates; planners copy but keep out of templates; template keepers
    without writing make no projects."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    project = festival(db_session, group, editor)
    template = save_as_template(db_session, group, project, "Sommerfest", {})
    db_session.commit()
    templates_base = f"{ORG}/templates/{template.id}"
    project_base = f"{ORG}/projects/{project.id}"

    log_in(client, join(db_session, group, "Max").user, settings)
    assert client.get(f"{ORG}/templates").status_code == 403
    assert client.get(templates_base).status_code == 403
    assert client.get(f"{project_base}/copy").status_code == 403
    assert "Als Vorlage speichern" not in client.get(project_base).text

    planner = join_with(db_session, group, "Paula", "organisation.lesen", "organisation.schreiben")
    log_in(client, planner.user, settings)
    assert client.get(f"{ORG}/templates").status_code == 403
    assert client.get(f"{project_base}/template").status_code == 403
    assert client.get(f"{project_base}/copy").status_code == 200
    assert "Aus Vorlage" not in client.get(f"{ORG}/projects").text

    keeper = join_with(db_session, group, "Vera", "organisation.lesen", "organisation.vorlagen")
    log_in(client, keeper.user, settings)
    assert client.get(templates_base).status_code == 200
    assert client.get(f"{project_base}/template").status_code == 200
    assert client.get(f"{templates_base}/use").status_code == 403
    assert (
        client.post(
            f"{templates_base}/projects", data={"name": "X", "anchor": "2027-07-03"}
        ).status_code
        == 403
    )
    assert client.post(f"{project_base}/shift", data={"days": "7"}).status_code == 403
    # Saving as template is allowed, but the project keeps its functions untouched
    saved = client.post(
        f"{project_base}/template",
        data={
            "name": "Sommerfest neu",
            "lead_role": "Vorsitz",
            "person_keys": [f"m:{editor.id}"],
            "person_roles": ["Vorsitz"],
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    assert db_session.get(PlanningProject, project.id).lead_role is None
    assert set(
        db_session.scalars(
            select(PlanningTask.assignee_role).where(PlanningTask.project_id == project.id)
        )
    ) == {None}


def test_another_group_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Templates and projects of another group stay unknown, also to its editors here."""
    other = make_group(db_session, "musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    owner = join(db_session, other, "Otto", Role.EDITOR)
    foreign_project = festival(db_session, other, owner)
    foreign = save_as_template(db_session, other, foreign_project, "Fremd", {})
    db_session.commit()
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/templates/{foreign.id}").status_code == 404
    assert client.get(f"{ORG}/templates/{foreign.id}/export.json").status_code == 404
    assert client.post(f"{ORG}/templates/{foreign.id}/delete").status_code == 404
    assert client.get(f"{ORG}/projects/{foreign_project.id}/copy").status_code == 404
    assert (
        client.post(f"{ORG}/projects/{foreign_project.id}/shift", data={"days": "1"}).status_code
        == 404
    )


# --- API --------------------------------------------------------------------------------------

API = "/api/v1/g/beispiel/organisation"


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Signs tokens the API of the test app accepts.

    :param app: The app under test.
    :param settings: Its settings.
    :return: The fake identity provider.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def with_permissions(db: Session, membership: Membership, *permissions: str) -> None:
    """Gives a membership an own role with exactly the given permissions.

    :param db: Database session.
    :param membership: The membership.
    :param permissions: Keys of the permissions.
    """
    role = GroupRole(group_id=membership.group_id, name="Eigene Rolle")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    membership.roles = [*membership.roles, role]
    db.commit()


def test_api_templates_round_trip(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """Save a project as template, read, preview, make a project, replace, copy, shift, delete."""
    editor = api_member(db_session, group, Role.EDITOR)
    project = festival(db_session, group, editor)
    headers = bearer(idp.token())
    anchor = DAY + timedelta(days=364)

    people = client.get(f"{API}/projects/{project.id}/people", headers=headers)
    saved = client.post(
        f"{API}/projects/{project.id}/template",
        json={
            "name": "Sommerfest",
            "lead_role": "Vorsitz",
            "roles": [{"person_key": f"m:{editor.id}", "role": "Vorsitz"}],
        },
        headers=headers,
    )
    template_id = saved.json()["id"]
    listed = client.get(f"{API}/templates", headers=headers)
    preview = client.get(
        f"{API}/templates/{template_id}/preview",
        params={"anchor": anchor.isoformat()},
        headers=headers,
    )
    created = client.post(
        f"{API}/templates/{template_id}/projects",
        json={"name": "Sommerfest 2027", "anchor": anchor.isoformat()},
        headers=headers,
    )
    no_anchor = client.post(
        f"{API}/templates/{template_id}/projects", json={"name": "X"}, headers=headers
    )
    document = saved.json()["document"]
    document["tasks"][0]["due_offset"] = -50
    replaced = client.put(
        f"{API}/templates/{template_id}",
        json={"document": document, "version": saved.json()["version"]},
        headers=headers,
    )
    document["tasks"][0]["depends_on"] = ["t9"]
    broken = client.put(
        f"{API}/templates/{template_id}",
        json={"document": document, "version": replaced.json()["version"]},
        headers=headers,
    )
    copied = client.post(
        f"{API}/projects/{project.id}/copy",
        json={"name": "Sommerfest Nachholtermin", "anchor": "2026-09-05"},
        headers=headers,
    )
    shifted = client.post(f"{API}/projects/{project.id}/shift", json={"days": 7}, headers=headers)
    both = client.post(
        f"{API}/projects/{project.id}/shift",
        json={"days": 7, "anchor": "2026-07-04"},
        headers=headers,
    )
    imported = client.post(
        f"{API}/templates", json={**document, "name": "Kopie", "tasks": []}, headers=headers
    )
    deleted = client.delete(f"{API}/templates/{template_id}", headers=headers)

    assert people.status_code == 200
    assert people.json() == [{"person_key": f"m:{editor.id}", "name": "Api User", "role": None}]
    assert saved.status_code == 201 and document["lead_role"] == "Vorsitz"
    assert listed.json()[0]["tasks"] == 1
    assert preview.status_code == 200
    assert preview.json()["people"] == [
        {"role": "Vorsitz", "membership_id": str(editor.id), "name": None}
    ]
    assert preview.json()["rows"][0]["due_on"] == (anchor - timedelta(days=42)).isoformat()
    assert created.status_code == 201
    assert created.json()["origin_template_id"] == template_id
    assert created.json()["origin_project_id"] == str(project.id)
    assert created.json()["lead_membership_id"] == str(editor.id)
    assert no_anchor.status_code == 422
    assert replaced.status_code == 200
    assert replaced.json()["document"]["tasks"][0]["due_offset"] == -50
    assert broken.status_code == 422
    assert copied.status_code == 201 and copied.json()["event_starts_on"] == "2026-09-05"
    assert shifted.status_code == 200 and shifted.json()["event_starts_on"] == "2026-07-11"
    assert both.status_code == 422
    assert imported.status_code == 201 and imported.json()["document"]["name"] == "Kopie"
    assert deleted.status_code == 204
    assert client.get(f"{API}/templates/{template_id}", headers=headers).status_code == 404


@pytest.mark.parametrize(
    "part",
    [
        {"days": [{"key": "a", "offset": 0, "title": 5}]},
        {"areas": [{"key": "a", "name": ["Kasse"]}]},
        {"areas": [{"key": "a", "name": "Kasse", "color": ["blau"]}]},
        {"areas": [{"key": "a", "name": "Kasse", "location": {"x": 1}}]},
        {"shifts": [{"area": ["a"], "day": {"d": 1}, "starts": "10:00", "ends": "12:00"}]},
        {"leads": [{"area": ["a"], "day": "d", "role": "Leitung"}]},
    ],
)
def test_api_refuses_wrong_types_in_the_shift_plan(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp, part: dict
) -> None:
    """A file changed by hand answers with the place of the mistake, not with a crash (#1057)."""
    api_member(db_session, group, Role.EDITOR)

    answer = client.post(
        f"{API}/templates",
        json={"name": "Fest", "extras": {"shifts": part}},
        headers=bearer(idp.token()),
    )

    assert answer.status_code == 422, answer.text
    assert "extras.shifts." in answer.text


def test_a_mistyped_year_keeps_the_forms_usable(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Preview, copy and move at the edge of the calendar show the form (#1057)."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    project = festival(db_session, group, editor)
    template = save_as_template(db_session, group, project, "Fest", {}, None)
    db_session.commit()
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}"
    hint = "Bitte zuerst das Jahr prüfen."

    preview = client.get(f"{ORG}/templates/{template.id}/use?anchor=0001-01-10")
    project.ends_on = date(9999, 12, 31)
    db_session.commit()
    moved = client.post(f"{base}/shift", data={"anchor": (DAY + timedelta(days=7)).isoformat()})
    project.event_starts_on = project.event_ends_on = date(9999, 12, 31)
    db_session.commit()
    copy = client.get(f"{base}/copy")

    assert preview.status_code == 400 and "“ liegt vom 10.01." in preview.text
    assert moved.status_code == 400 and hint in moved.text
    assert copy.status_code == 200


def test_moving_a_project_names_the_true_reason(
    client: TestClient, settings: Settings, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Too far away is not "the same day as before", neither on the page nor in the API (#1181)."""
    editor = api_member(db_session, group, Role.EDITOR)
    project = festival(db_session, group, editor)
    db_session.commit()
    log_in(client, editor.user, settings)
    far = {"anchor": (DAY + timedelta(days=3661)).isoformat()}
    same = {"anchor": DAY.isoformat()}

    for body, message in (
        (far, "Höchstens 3660 Tage auf einmal."),
        (same, "Der neue Tag ist derselbe wie bisher."),
    ):
        page = client.post(f"{ORG}/projects/{project.id}/shift", data=body)
        answer = client.post(
            f"{API}/projects/{project.id}/shift", json=body, headers=bearer(idp.token())
        )

        assert page.status_code == 400 and message in page.text
        assert answer.status_code == 422
        assert answer.json()["detail"]["errors"] == [{"field": "anchor", "message": message}]


def test_api_rights_of_templates(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """Members get 403; template keepers without writing make no projects and do not shift;
    another group's template answers 404."""
    owner = join(db_session, group, "Ella", Role.EDITOR)
    project = festival(db_session, group, owner)
    template = save_as_template(db_session, group, project, "Sommerfest", {})
    other = make_group(db_session, "musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    foreign = save_as_template(
        db_session, other, festival(db_session, other, join(db_session, other, "Otto")), "F", {}
    )
    db_session.commit()
    member = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.get(f"{API}/templates", headers=headers).status_code == 403
    assert (
        client.post(
            f"{API}/projects/{project.id}/copy", json={"name": "X"}, headers=headers
        ).status_code
        == 403
    )

    with_permissions(db_session, member, "organisation.lesen", "organisation.vorlagen")
    assert client.get(f"{API}/templates/{template.id}", headers=headers).status_code == 200
    made = client.post(
        f"{API}/templates/{template.id}/projects",
        json={"name": "X", "anchor": "2027-07-03"},
        headers=headers,
    )
    assert made.status_code == 403
    assert (
        client.post(
            f"{API}/projects/{project.id}/shift", json={"days": 1}, headers=headers
        ).status_code
        == 403
    )
    assert client.get(f"{API}/templates/{foreign.id}", headers=headers).status_code == 404
    assert client.delete(f"{API}/templates/{foreign.id}", headers=headers).status_code == 404
