# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the committee name their field (#1271).

Wrong requests go to the API and the path of the field is compared. Every test is about a field
the services and the request call differently, or about a list whose place counts. The pages read
the same errors: the toast has to name the input of the form, or none, so the message stands at
the input or on top of the dialog. That no refusal of the module is left out is checked by
``test_refused_fields.py`` in the source. All people and meetings are invented.
"""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.markup import field_names
from tests.test_refused_fields import named
from tutti.config import Settings
from tutti.models import Group, Membership, Role

WEB = "/g/beispiel/committee"
API = f"/api/v1{WEB}"
GONE = str(uuid.uuid4())
LONG = "x" * 201
STRANGER = "Dieses Mitglied gehört nicht zur Gruppe."


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the committee and the planning of events.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    created = make_group(db_session, "beispiel", "Musikverein Beispiel")
    created.enabled_modules = ["ausschuss", "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def api(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> TestClient:
    """Signs a member with every right in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The client.
    """
    user = make_user(db_session, "Nora Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    log_in(client, user, settings)
    client.headers.update(bearer(idp.token(sub=user.oidc_subject, email=user.email)))
    return client


@pytest.fixture
def member(db_session: Session, api: TestClient, group: Group) -> str:
    """Reads the membership of the editor.

    :param db_session: Database session of the test.
    :param api: Client, whose fixture makes the editor.
    :param group: Group of the test.
    :return: Its id.
    """
    return str(db_session.scalar(select(Membership.id).where(Membership.group_id == group.id)))


def made(api: TestClient, path: str, **body: Any) -> dict[str, Any]:
    """Creates something.

    :param api: Client of the editor.
    :param path: Path below the module.
    :param body: What to create.
    :return: The answer.
    """
    answer = api.post(f"{API}/{path}", json=body)
    assert answer.status_code in (200, 201), answer.text
    return answer.json()


@pytest.fixture
def meeting(api: TestClient) -> str:
    """Creates a meeting.

    :param api: Client of the editor.
    :return: Its id.
    """
    return made(api, "meetings", title="Sitzung", day="2027-05-12")["id"]


@pytest.fixture
def item(api: TestClient, meeting: str) -> str:
    """Creates an agenda item of the meeting.

    :param api: Client of the editor.
    :param meeting: Id of the meeting.
    :return: Its id.
    """
    section = made(api, f"meetings/{meeting}/sections", name="Vorstand")["sections"][0]["id"]
    return made(api, f"meetings/{meeting}/items", section_id=section, title="Kasse")["id"]


def refused_at(page: Any) -> str:
    """Reads the input the toast of a refused form belongs to.

    :param page: The page after the redirect.
    :return: Value of ``data-field``, empty when the message stands on top.
    """
    assert "data-nw-refused" in page.text
    toast = page.text.split("data-nw-refused")[0].rpartition("<div")[2]
    return toast.partition('data-field="')[2].partition('"')[0]


# --- people -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("person", "field"),
    [({"membership_id": GONE}, "membership_id"), ({}, "membership_id")],
    ids=["stranger", "nobody"],
)
def test_the_person_of_a_seat_is_named_as_the_request_does(
    api: TestClient, person: dict[str, str], field: str
) -> None:
    """The request has a member or a name, no ``person``."""
    seat = made(api, "seats", name="Paul Gast")["id"]

    assert named(api.post(f"{API}/seats", json=person)) == [field]
    if person:
        assert named(api.patch(f"{API}/seats/{seat}", json=person)) == [field]


def test_the_form_of_a_seat_shows_a_stranger_at_the_member(api: TestClient) -> None:
    """The input is called ``membership`` there."""
    page = api.post(f"{WEB}/seats", data={"membership": GONE})
    broken = api.post(f"{WEB}/seats", data={"membership": "x"})

    assert STRANGER in page.text
    assert refused_at(page) == refused_at(broken) == "membership"
    assert "membership" in field_names(page.text)


@pytest.mark.parametrize("who", ["chair", "minutes_by"])
def test_chair_and_keeper_are_named_as_the_request_does(
    api: TestClient, meeting: str, who: str
) -> None:
    """The same for a new meeting and a changed one."""
    body = {f"{who}_membership_id": GONE}
    new = {"title": "Neu", "day": "2027-06-12"}

    assert named(api.post(f"{API}/meetings", json=new | body)) == [f"{who}_membership_id"]
    assert named(api.patch(f"{API}/meetings/{meeting}", json=body)) == [f"{who}_membership_id"]


@pytest.mark.parametrize("who", ["chair", "minutes_by"])
def test_the_header_of_the_minutes_shows_the_message_at_the_person(
    api: TestClient, meeting: str, who: str
) -> None:
    """A stranger stands at the choice, a name that is too long at the free text."""
    url = f"{WEB}/meetings/{meeting}/minutes/header"

    assert refused_at(api.post(url, data={f"{who}_member": GONE})) == f"{who}_member"
    assert refused_at(api.post(url, data={f"{who}_name": LONG})) == f"{who}_name"


@pytest.mark.parametrize(
    ("entries", "field"),
    [
        ([{"name": "Paul"}, {"membership_id": GONE}], "entries.1.membership_id"),
        ([{"name": "Paul"}, {"name": "Ida"}, {"name": "Paul"}], "entries.2.name"),
        ([{"name": "Paul"}, {"name": " "}], "entries.1.membership_id"),
    ],
    ids=["stranger", "twice", "nobody"],
)
def test_a_wrong_line_of_the_attendance_names_its_place(
    api: TestClient, meeting: str, entries: list[dict[str, str]], field: str
) -> None:
    """The whole list is sent, so the place says who is meant."""
    body = {"entries": [entry | {"status": "present"} for entry in entries]}

    assert named(api.put(f"{API}/meetings/{meeting}/attendances", json=body)) == [field]


def test_the_page_of_the_minutes_shows_a_stranger_at_the_member(
    api: TestClient, meeting: str
) -> None:
    """The dialog for one more person has one member and one name."""
    assert api.post(f"{API}/meetings/{meeting}/status", json={"status": "running"}).is_success
    url = f"{WEB}/meetings/{meeting}/minutes/attendance"

    page = api.post(url, data={"membership": GONE, "status": "present"})

    assert STRANGER in page.text
    assert refused_at(page) == "membership"


@pytest.mark.parametrize(
    ("people", "field"),
    [
        ([{"name": "Paul"}, {"membership_id": GONE}], "assignees.1.membership_id"),
        ([{"name": "Paul"}, {"seat_id": GONE}], "assignees.1.seat_id"),
    ],
)
def test_a_wrong_person_of_a_task_names_its_place(
    api: TestClient, item: str, people: list[dict[str, str]], field: str
) -> None:
    """The same for a new task and a changed one."""
    task = made(api, "tasks", item_id=item, title="Kasse prüfen")["id"]
    new = {"item_id": item, "title": "Neu", "assignees": people}

    assert named(api.post(f"{API}/tasks", json=new)) == [field]
    assert named(api.patch(f"{API}/tasks/{task}", json={"assignees": people})) == [field]


def test_the_responsibles_are_named_as_the_request_does(api: TestClient) -> None:
    """The dialogs tick ``membership_id``, the request has a list of ids."""
    rubric = made(api, "rubrics", name="Vorstand")["id"]
    topic = made(api, "topics", title="Neue Noten")["id"]

    for path in (f"rubrics/{rubric}", f"topics/{topic}"):
        answer = api.patch(f"{API}/{path}", json={"responsible_ids": [GONE]})
        assert named(answer) == ["responsible_ids"]
    page = api.post(f"{WEB}/rubrics/{rubric}/responsibles", data={"membership_id": GONE})
    assert refused_at(page) == "membership_id"


# --- meetings, templates and elections ----------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"rules": {"quorum_numerator": 3, "quorum_denominator": 2}}, "rules.quorum_numerator"),
        (
            {"assembly": {"kind": "general_assembly"}, "rules": {"quorum_mode": "share"}},
            "rules.quorum_mode",
        ),
    ],
)
def test_the_rules_of_a_template_are_named_inside_their_object(
    api: TestClient, changes: dict[str, Any], field: str
) -> None:
    """The service checks the rules by themselves, the request has them in an object."""
    template = made(api, "templates", name="Sitzung")["id"]

    assert named(api.post(f"{API}/templates", json={"name": "Neu"} | changes)) == [field]
    assert named(api.patch(f"{API}/templates/{template}", json=changes)) == [field]


@pytest.mark.parametrize(
    ("entry", "field"),
    [
        ({}, "sections.1.rubric_id"),
        ({"new": True, "blocks": ["weg"]}, "sections.1.blocks"),
        ({"archived": True}, "sections.1.rubric_id"),
    ],
    ids=["twice", "unknown-block", "archived"],
)
def test_a_wrong_rubric_of_a_template_names_its_place(
    api: TestClient, entry: dict[str, Any], field: str
) -> None:
    """The place in the list and what is wrong with it."""
    first = second = made(api, "rubrics", name="Vorstand")["id"]
    if entry:
        second = made(api, "rubrics", name="Finanzen")["id"]
    archived = "archived" in entry
    if archived:
        changed = api.patch(f"{API}/rubrics/{second}", json={"archived": True})
        assert changed.status_code == 200, changed.text
    wrong = {"rubric_id": second, "blocks": entry.get("blocks", [])}
    body = {"name": "Neu", "sections": [{"rubric_id": first}, wrong]}

    assert named(api.post(f"{API}/templates", json=body), 409 if archived else 422) == [field]


def test_the_dialog_of_a_rubric_in_a_template_shows_its_messages(api: TestClient) -> None:
    """It is about one rubric, so its inputs have no place."""
    rubric = made(api, "rubrics", name="Vorstand")["id"]
    template = made(api, "templates", name="Sitzung", sections=[{"rubric_id": rubric}])["id"]
    url = f"{WEB}/templates/{template}/sections"

    twice = api.post(url, data={"rubric": rubric})
    block = api.post(f"{url}/{rubric}", data={"blocks": "weg"})
    preset = api.post(f"{url}/{rubric}", data={"preset": "x" * 50_001})

    assert "Eine Rubrik kommt in der Vorlage nur einmal vor." in twice.text
    assert [refused_at(page) for page in (twice, block, preset)] == ["rubric", "blocks", "preset"]


def test_the_order_of_an_agenda_names_the_list_with_a_double(
    api: TestClient, meeting: str, item: str
) -> None:
    """Sections and items are two fields; their names before #1285 are unknown fields."""
    section = api.get(f"{API}/meetings/{meeting}").json()["sections"][0]["id"]
    url = f"{API}/meetings/{meeting}/order"

    assert named(api.put(url, json={"section_ids": [section, section]})) == ["section_ids"]
    assert named(api.put(url, json={"item_ids": {section: [item, item]}})) == ["item_ids"]
    old_names = api.put(url, json={"sections": [section], "items": {section: [item]}})
    assert old_names.status_code == 422
    refused = {each["field"] for each in old_names.json()["detail"]["errors"]}
    assert refused == {"sections", "items"}


@pytest.mark.parametrize(
    ("candidates", "field"),
    [
        ([{"name": "Paul"}, {"membership_id": GONE}], "candidates.1.membership_id"),
        ([{"name": "Paul"}, {"name": "paul"}], "candidates.1.name"),
        ([{"name": "Paul"}, {}], "candidates.1.membership_id"),
        ([{"name": "Paul", "elected": True}, {"name": "Ida", "elected": True}], "candidates"),
    ],
    ids=["stranger", "twice", "nobody", "two-elected"],
)
def test_a_wrong_candidate_names_its_place(
    api: TestClient, candidates: list[dict[str, Any]], field: str
) -> None:
    """Two elected are about the whole list. The dialog skips empty rows and names its own place."""
    held = made(
        api,
        "meetings",
        title="Hauptversammlung",
        day="2027-05-12",
        assembly={"kind": "general_assembly"},
    )["id"]
    body = {"office_name": "Vorstand", "candidates": candidates}
    answer = api.post(f"{API}/meetings/{held}/elections", json=body)

    assert named(answer) == [field]
    form = {
        "office_name": "Vorstand",
        "cand_member": ["", *(each.get("membership_id", "") for each in candidates)],
        "cand_name": ["", *(each.get("name", "") for each in candidates)],
    }
    if field.startswith("candidates.") and candidates[1]:
        page = api.post(f"{WEB}/meetings/{held}/assembly/elections/new", data=form)
        assert answer.json()["detail"]["message"] in page.text
        assert (
            refused_at(page)
            == {
                "candidates.1.membership_id": "cand_member#2",
                "candidates.1.name": "cand_name#2",
            }[field]
        )


def test_the_day_of_the_next_meeting_is_named_inside_its_object(
    api: TestClient, meeting: str
) -> None:
    """The dialog has an input of its own for the day."""
    url = f"{API}/meetings/{meeting}/status"
    for step in ("running", "review"):
        assert api.post(url, json={"status": step}).is_success
    early = {"day": "2027-05-01"}

    answer = api.post(url, json={"status": "final", "next_meeting": early})
    page = api.post(
        f"{WEB}/meetings/{meeting}/minutes/status",
        data={"status": "final", "next_meeting": "1", "next_day": early["day"]},
    )

    assert named(answer) == ["next_meeting.day"]
    assert refused_at(page) == "next_day"


# --- documents, bylaws and settings -------------------------------------------------------------


def test_a_document_names_the_item_as_the_request_does(
    api: TestClient, meeting: str, item: str
) -> None:
    """An item of another meeting; a file that is none."""
    other = made(api, "meetings", title="Andere", day="2027-06-12")["id"]
    url = f"{API}/meetings/{other}/documents"
    broken = {"file": ("a.pdf", b"%PDF-kaputt", "application/pdf")}

    link = {"url": "https://example.org/plan", "item_id": item}
    assert named(api.post(url, data=link)) == ["item_id"]
    assert named(api.post(url, data={"kind": "document"}, files=broken)) == ["file"]
    assert named(api.post(url, data={"kind": "document"})) == []


@pytest.mark.parametrize(
    ("second", "field"),
    [
        ({"number": "1"}, "sections.1.number"),
        ({"number": " "}, "sections.1.number"),
        (
            {"number": "2", "paragraphs": [{"text": "A"}, {"text": " "}]},
            "sections.1.paragraphs.1.text",
        ),
        (
            {"number": "2", "paragraphs": [{"number": "1", "text": "A"}] * 2},
            "sections.1.paragraphs.1.number",
        ),
    ],
    ids=["double", "empty", "no-text", "double-paragraph"],
)
def test_a_wrong_place_of_an_outline_is_named(
    api: TestClient, second: dict[str, Any], field: str
) -> None:
    """The whole outline is sent, so the path leads into its lists."""
    bylaw = made(api, "bylaws", kind="statute", title="Satzung")["id"]
    draft = made(api, f"bylaws/{bylaw}/versions")
    body = {"sections": [{"number": "1"}, second], "version": draft["version"]}

    answer = api.patch(f"{API}/bylaws/{bylaw}/versions/{draft['id']}", json=body)

    assert named(answer) == [field]


def test_a_version_never_goes_back_to_a_draft(api: TestClient) -> None:
    """The status sent is the wrong one."""
    bylaw = made(api, "bylaws", kind="statute", title="Satzung")["id"]
    draft = made(api, f"bylaws/{bylaw}/versions")["id"]

    answer = api.post(f"{API}/bylaws/{bylaw}/versions/{draft}/status", json={"status": "draft"})

    assert named(answer) == ["status"]


def test_a_closed_project_that_takes_no_task_is_named(api: TestClient, item: str) -> None:
    """The person chose the project, nothing else is sent."""
    task = made(api, "tasks", item_id=item, title="Zelt")["id"]
    answer = api.post(
        "/api/v1/g/beispiel/organisation/projects",
        json={"name": "Fest", "event_starts_on": "2027-07-10", "status": "cancelled"},
    )
    assert answer.status_code == 201, answer.text
    project = answer.json()["id"]

    refused = api.post(f"{API}/tasks/{task}/handover", json={"project_id": project})
    page = api.post(f"{WEB}/tasks/{task}/handover", data={"project": project})

    assert named(refused, 409) == ["project_id"]
    assert refused_at(page) == "project"
