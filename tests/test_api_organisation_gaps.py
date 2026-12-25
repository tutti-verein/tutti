# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API routes that closed the gaps of the organisation module (#926).

Covers taking a merged feedback entry out again, dropping the own info sheet of a project, the
default texts of the printed sheets (read, save, bring back the built-in ones) and the import of a
list of helpers (dry run by default, writing, a second import, errors and the project of another
group). The rights come from the routes of the API: a member without ``organisation.schichten``
or ``organisation.helfer`` answers 403.
"""

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_project
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.models import Group, PlanningPerson, PlanningProject, PlanningRequest, Role
from tutti.modules.organisation.print_templates import INFO_SHEET

BASE = "/api/v1/g/stadt/organisation"
PAST = date(2026, 6, 6)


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


def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who only reads the organisation module.

    :param db_session: Database session.
    :param group: The group.
    :param idp: The fake IdP.
    :return: Authorization header of that member.
    """
    user = member_with(db_session, group, ["organisation.lesen"], "Lena")
    return bearer(idp.token(sub=user.oidc_subject))


def note(client: TestClient, auth: dict[str, str], project: PlanningProject, text: str) -> dict:
    """Notes a feedback entry and expects 201.

    :param client: Test client.
    :param auth: Token header.
    :param project: The project.
    :param text: The text.
    :return: The JSON answer.
    """
    response = client.post(
        f"{BASE}/projects/{project.id}/feedback", headers=auth, json={"text": text}
    )
    assert response.status_code == 201, response.text
    return response.json()


def csv_file(*lines: str) -> dict[str, tuple[str, bytes, str]]:
    """Builds the multipart file of a CSV list.

    :param lines: The lines, the first holds the headers.
    :return: The ``files`` argument of the test client.
    """
    return {"file": ("helfer.csv", "\n".join(lines).encode(), "text/csv")}


def people(db_session: Session, group: Group) -> int:
    """Counts the people of the card index of a group.

    :param db_session: Database session.
    :param group: The group.
    :return: The number.
    """
    return (
        db_session.scalar(
            select(func.count())
            .select_from(PlanningPerson)
            .where(PlanningPerson.group_id == group.id)
        )
        or 0
    )


# --- Unmerging feedback ------------------------------------------------------------------------


def test_unmerge_lists_the_entry_on_its_own_again(client, db_session, group, project, planner):
    """A merged entry comes back in the list and leaves ``merged`` of its target."""
    target = note(client, planner, project, "Strom fehlte")
    second = note(client, planner, project, "Kein Strom am Grill")
    client.post(
        f"{BASE}/projects/{project.id}/feedback/merge",
        headers=planner,
        json={"target_id": target["id"], "ids": [second["id"]]},
    )

    response = client.post(f"{BASE}/feedback/{second['id']}/unmerge", headers=planner)
    listed = client.get(f"{BASE}/projects/{project.id}/feedback", headers=planner).json()
    again = client.get(f"{BASE}/feedback/{target['id']}", headers=planner).json()

    assert response.status_code == 200, response.text
    assert response.json()["id"] == second["id"]
    assert {each["id"] for each in listed} == {target["id"], second["id"]}
    assert again["merged"] == []
    path = f"{BASE}/projects/{project.id}/feedback"
    of_nobody = client.get(path, headers=planner, params={"author_id": str(uuid.uuid4())}).json()
    assert of_nobody == []


def test_unmerge_of_an_entry_that_is_not_merged_changes_nothing(
    client, db_session, group, project, planner
):
    """The route is a no-op for an entry nobody merged."""
    entry = note(client, planner, project, "Alles gut")

    response = client.post(f"{BASE}/feedback/{entry['id']}/unmerge", headers=planner)

    assert response.status_code == 200, response.text
    assert response.json()["id"] == entry["id"]


def test_unmerge_needs_the_right_to_evaluate(client, db_session, group, project, planner, idp):
    """A member who only reads sees their own entry but may not unmerge it."""
    lena = reader(db_session, group, idp)
    entry = note(client, lena, project, "Eintrag von Lena")

    response = client.post(f"{BASE}/feedback/{entry['id']}/unmerge", headers=lena)

    assert response.status_code == 403


# --- Info sheet of a project -------------------------------------------------------------------


def test_deleting_the_info_sheet_brings_back_the_default_texts(
    client, db_session, group, project, planner
):
    """After ``DELETE`` the project has no texts of its own, ``own`` is false."""
    stored = client.put(
        f"{BASE}/projects/{project.id}/info-sheet",
        headers=planner,
        json={"intro": "Hallo Helfer", "contact_name": "Mia Muster", "contact_phone": "0123 456"},
    )
    assert stored.json()["own"] is True

    response = client.delete(f"{BASE}/projects/{project.id}/info-sheet", headers=planner)
    again = client.delete(f"{BASE}/projects/{project.id}/info-sheet", headers=planner)

    assert response.status_code == 200, response.text
    assert response.json()["own"] is False
    assert response.json()["intro"] != "Hallo Helfer"
    assert response.json()["contact_name"] is None
    assert again.status_code == 200 and again.json()["own"] is False


def test_deleting_the_info_sheet_needs_the_shift_right(
    client, db_session, group, project, planner, idp
):
    """A member without ``organisation.schichten`` answers 403."""
    response = client.delete(
        f"{BASE}/projects/{project.id}/info-sheet", headers=reader(db_session, group, idp)
    )

    assert response.status_code == 403


# --- Default texts of the printed sheets -------------------------------------------------------


def test_print_templates_start_with_the_builtin_texts(client, db_session, group, planner):
    """Without saved texts ``own`` is false and the texts in force are the built-in ones."""
    response = client.get(f"{BASE}/print-templates", headers=planner)

    assert response.status_code == 200, response.text
    kinds = {each["key"]: each for each in response.json()}
    sheet = kinds[INFO_SHEET]
    assert sheet["own"] is False and sheet["max_length"] > 0
    assert {each["key"] for each in sheet["fields"]} == {
        "intro",
        "plan_note",
        "work_note",
        "closing",
    }
    assert all(each["value"] == each["builtin"] for each in sheet["fields"])


def test_print_templates_save_and_reset(client, db_session, group, project, planner):
    """Saving makes the texts the group's own, new projects start with them, ``DELETE`` resets."""
    saved = client.put(
        f"{BASE}/print-templates/{INFO_SHEET}",
        headers=planner,
        json={"texts": {"intro": "Willkommen!", "closing": "Danke\n{verein}"}},
    )
    fields = {each["key"]: each["value"] for each in saved.json()["fields"]}
    sheet = client.get(f"{BASE}/projects/{project.id}/info-sheet", headers=planner).json()

    reset = client.delete(f"{BASE}/print-templates/{INFO_SHEET}", headers=planner)
    after = {each["key"]: each for each in reset.json()["fields"]}

    assert saved.status_code == 200, saved.text
    assert saved.json()["own"] is True
    assert fields == {
        "intro": "Willkommen!",
        "plan_note": None,
        "work_note": None,
        "closing": "Danke\n{verein}",
    }
    assert sheet["own"] is False and sheet["intro"] == "Willkommen!"
    assert reset.status_code == 200 and reset.json()["own"] is False
    assert all(each["value"] == each["builtin"] for each in after.values())


def test_print_templates_refuse_a_long_text_and_an_unknown_kind(client, db_session, group, planner):
    """A text over the limit answers 422 and stores nothing; an unknown kind answers 404."""
    limit = client.get(f"{BASE}/print-templates", headers=planner).json()[0]["max_length"]

    too_long = client.put(
        f"{BASE}/print-templates/{INFO_SHEET}",
        headers=planner,
        json={"texts": {"intro": "x" * (limit + 1)}},
    )
    unknown_put = client.put(
        f"{BASE}/print-templates/etiketten", headers=planner, json={"texts": {}}
    )
    unknown_delete = client.delete(f"{BASE}/print-templates/etiketten", headers=planner)
    own = client.get(f"{BASE}/print-templates", headers=planner).json()[0]["own"]

    assert too_long.status_code == 422
    assert unknown_put.status_code == 404 and unknown_delete.status_code == 404
    assert own is False


def test_print_templates_need_the_shift_right(client, db_session, group, planner, idp):
    """A member who only reads answers 403 for all three routes."""
    lena = reader(db_session, group, idp)

    assert client.get(f"{BASE}/print-templates", headers=lena).status_code == 403
    assert (
        client.put(
            f"{BASE}/print-templates/{INFO_SHEET}", headers=lena, json={"texts": {}}
        ).status_code
        == 403
    )
    assert client.delete(f"{BASE}/print-templates/{INFO_SHEET}", headers=lena).status_code == 403


# --- Import of a list of helpers ---------------------------------------------------------------

LIST = (
    "Vorname;Nachname;Telefon;Status;Antwort",
    "Mia;Muster;0123 456;Aktiv;Ja",
    "Tom;Test;;Förderer;Nein",
    "Tom;Test;;;",
)


def test_import_is_a_dry_run_by_default(client, db_session, group, planner):
    """Without ``dry_run=false`` the report comes back and nothing is written."""
    response = client.post(f"{BASE}/helpers/import", headers=planner, files=csv_file(*LIST))

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["action"] for row in body["rows"]] == ["create", "create", "skip"]
    assert body["importable"] == 2 and body["errors"] == 0
    assert body["created"] == 0 and body["requests"] == 0
    assert body["mapping"]["last_name"] == 1
    assert "Förderer" in body["new_circles"]
    assert people(db_session, group) == 0


def test_import_writes_people_and_the_requests_of_a_project(
    client, db_session, group, project, planner
):
    """A real run adds the people, the circle and a request per row for the chosen project."""
    response = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*LIST),
        data={"dry_run": "false", "project_id": str(project.id)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["created"], body["requests"]) == (2, 2)
    assert body["project_id"] == str(project.id)
    assert people(db_session, group) == 2
    answers = {
        row.status.value
        for row in db_session.scalars(
            select(PlanningRequest).where(PlanningRequest.project_id == project.id)
        )
    }
    assert answers == {"yes", "no"}


def test_a_second_import_finds_everybody_and_writes_nothing(client, db_session, group, planner):
    """People already in the card index are ``existing``; a real run then answers 422."""
    client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*LIST),
        data={"dry_run": "false"},
    )

    dry = client.post(f"{BASE}/helpers/import", headers=planner, files=csv_file(*LIST))
    real = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*LIST),
        data={"dry_run": "false"},
    )

    assert [row["action"] for row in dry.json()["rows"]] == ["existing", "existing", "skip"]
    assert real.status_code == 422
    assert people(db_session, group) == 2


def test_import_takes_a_mapping_by_header_name(client, db_session, group, planner):
    """``mapping`` names columns by index or header; an unknown column answers 422."""
    lines = ("Familienname,Rufname", "Muster,Mia")
    named = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*lines),
        data={"mapping": '{"last_name": "Familienname", "first_name": 1}'},
    )
    broken = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*lines),
        data={"mapping": '{"last_name": "Gibt es nicht"}'},
    )
    not_json = client.post(
        f"{BASE}/helpers/import", headers=planner, files=csv_file(*lines), data={"mapping": "{"}
    )

    assert named.status_code == 200, named.text
    assert named.json()["mapping"] == {"last_name": 0, "first_name": 1}
    assert named.json()["rows"][0]["name"] == "Mia Muster"
    assert broken.status_code == 422 and not_json.status_code == 422


def test_import_without_a_name_column_answers_422(client, db_session, group, planner):
    """A list whose columns are no name cannot be checked."""
    response = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file("Telefon;Kommentar", "0123;Hallo"),
        data={"mapping": '{"phone": 0}'},
    )

    assert response.status_code == 422


def test_import_of_a_foreign_project_and_a_wrong_file(client, db_session, group, planner):
    """A project of another group answers 404, a file that is no table 422."""
    other = make_group(db_session, "anderswo", "Brassband Musterhausen")
    foreign = make_project(db_session, other, "Fremdes Fest", event_starts_on=PAST)

    refused = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files=csv_file(*LIST),
        data={"project_id": str(foreign.id)},
    )
    unreadable = client.post(
        f"{BASE}/helpers/import",
        headers=planner,
        files={"file": ("helfer.pdf", b"%PDF-1.4", "application/pdf")},
    )

    assert refused.status_code == 404
    assert unreadable.status_code == 422


def test_import_needs_the_helper_right(client, db_session, group, idp):
    """Without ``organisation.helfer`` the import answers 403, also as dry run."""
    response = client.post(
        f"{BASE}/helpers/import",
        headers=reader(db_session, group, idp),
        files=csv_file("Nachname", "Muster"),
    )

    assert response.status_code == 403
