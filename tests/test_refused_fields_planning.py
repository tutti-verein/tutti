# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the planning of events name their field (#1271).

Wrong requests go to the API and the path of the field is compared. The services partly use the
names of the web forms, so every test here is about a field the two call differently, or about a
list whose place counts. The forms read the same errors and still have to show the message. That
no refusal of the module is left out is checked by ``test_refused_fields.py`` in the source. All
people, groups and events are invented.
"""

import json
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_setlist, make_user
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_inventar_attachments_routes import jpeg_bytes
from tests.test_refused_fields import named
from tutti.config import Settings
from tutti.models import Group, Membership, Role, User

WEB = "/g/beispiel/organisation"
API = f"/api/v1{WEB}"
GONE = str(uuid.uuid4())


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    created = make_group(db_session, "beispiel", "Musikverein Beispiel")
    created.enabled_modules = ["organisation"]
    db_session.commit()
    return created


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a member with every right.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Nora Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings, editor: User) -> TestClient:
    """Signs the editor in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param editor: The editor.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    log_in(client, editor, settings)
    client.headers.update(bearer(idp.token(sub=editor.oidc_subject, email=editor.email)))
    return client


@pytest.fixture
def member(db_session: Session, editor: User) -> str:
    """Reads the membership of the editor.

    :param db_session: Database session of the test.
    :param editor: The editor.
    :return: Its id.
    """
    return str(db_session.scalar(select(Membership.id).where(Membership.user_id == editor.id)))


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
def project(api: TestClient) -> str:
    """Creates an event.

    :param api: Client of the editor.
    :return: Its id.
    """
    return made(api, "projects", name="Sommerfest", event_starts_on="2027-07-10")["id"]


# --- projects, tasks and notes ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "field"), [("projects?show=weg", "show"), ("projects/{}/tasks?status=weg", "status")]
)
def test_a_wrong_filter_names_its_parameter(
    api: TestClient, project: str, path: str, field: str
) -> None:
    """The parameters of a list are fields as well."""
    assert named(api.get(f"{API}/{path.format(project)}")) == [field]


def test_a_person_of_another_group_is_named_as_the_request_does(
    api: TestClient, project: str
) -> None:
    """The services have one field for a member or a name, the request two."""
    tasks = made(api, f"projects/{project}/checklists", name="Aufbau")
    stranger = {"assignee_membership_id": GONE}
    own = f"projects/{project}"

    assert named(api.post(f"{API}/projects", json={"name": "A", "lead_membership_id": GONE})) == [
        "lead_membership_id"
    ]
    for path, body in (
        (f"{own}/packages", {"name": "Bühne"} | stranger),
        (f"{own}/tasks", {"title": "Strom"} | stranger),
        (f"checklists/{tasks['id']}/items", {"title": "Kabel"} | stranger),
    ):
        assert named(api.post(f"{API}/{path}", json=body)) == ["assignee_membership_id"]


def test_the_form_of_a_project_still_shows_a_wrong_lead(api: TestClient) -> None:
    """The page has one field for the lead, only that one is marked."""
    form = {"name": "Herbstfest", "kind": "event", "status": "draft", "lead_membership_id": GONE}

    page = api.post(f"{WEB}/projects", data=form).text

    assert list(refused_fields(page).values()) == ["Dieses Mitglied gehört nicht zur Gruppe."]


def test_a_status_only_the_organisers_set_names_its_field(
    api: TestClient, project: str, member: str
) -> None:
    """The own tasks take three of the four."""
    task = made(api, f"projects/{project}/tasks", title="Strom", assignee_membership_id=member)

    answer = api.post(f"{API}/mine/{task['id']}/status", json={"status": "dropped"})

    assert named(answer) == ["status"]


def test_a_document_names_the_file_and_the_task(api: TestClient, project: str) -> None:
    """A file that is none, and a task of another project."""
    url = f"{API}/projects/{project}/documents"
    broken = {"file": ("a.pdf", b"%PDF-kaputt", "application/pdf")}
    # Above ``MAX_UPLOAD_MB`` of the tests, below the limit of the whole request
    large = {"file": ("a.pdf", b"x" * (1024**2 + 1), "application/pdf")}
    photo = {"file": ("a.jpg", jpeg_bytes(), "image/jpeg")}

    assert named(api.post(url, data={"kind": "document"}, files=broken)) == ["file"]
    assert named(api.post(url, data={"kind": "document"}, files=large)) == ["file"]
    kept = api.post(url, data={"kind": "photo"}, files=photo)
    assert kept.status_code == 201, kept.text
    changed = api.patch(f"{API}/documents/{kept.json()['id']}", json={"task_id": GONE})
    assert named(changed) == ["task_id"]


# --- helpers ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "mapping", "field"),
    [
        (b"", "", "file"),
        (b"Name\nPaul\n", "kein json", "mapping"),
        (b"Name\nPaul\n", "[]", "mapping"),
        (b"Name\nPaul\n", json.dumps({"schuhe": 0}), "mapping"),
    ],
)
def test_a_refused_import_names_file_or_mapping(
    api: TestClient, content: bytes, mapping: str, field: str
) -> None:
    """An unreadable table is the file, a wrong choice of columns the mapping."""
    answer = api.post(
        f"{API}/helpers/import",
        data={"mapping": mapping},
        files={"file": ("helfer.csv", content, "text/csv")},
    )

    assert named(answer) == [field]


def test_a_request_names_who_asked_and_the_note(api: TestClient, project: str) -> None:
    """The form says ``requested_by``, the request the longer name."""
    person = made(api, "helpers", last_name="Gast")
    made(api, f"projects/{project}/requests", person_ids=[person["id"]])
    asked = api.get(f"{API}/projects/{project}/requests").json()
    found = asked["items"][0] if isinstance(asked, dict) else asked[0]
    url = f"{API}/helper-requests/{found['id']}"

    wrong = api.patch(url, json={"requested_by_membership_id": GONE})

    assert named(wrong) == ["requested_by_membership_id"]
    assert named(api.post(f"{url}/events", json={"note": "  "})) == ["note"]


# --- cash and drinks ----------------------------------------------------------------------------


def register(api: TestClient, project: str, **more: Any) -> dict[str, Any]:
    """Creates a register with two kinds of income.

    :param api: Client of the editor.
    :param project: Id of the project.
    :param more: Fields to change.
    :return: The register.
    """
    body = {"name": "Theke", "lines": [{"text": "Essen"}, {"text": "Trinken"}]} | more
    return made(api, f"projects/{project}/cash-registers", **body)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"lines": [{"text": "Essen"}, {"text": " "}]}, "lines.1.text"),
        ({"lines": [{"text": "A", "ledger_account_id": GONE}]}, "lines.0.ledger_account_id"),
        (
            {"lines": [{"text": "A"}, {"text": "B", "tax_key": "output_standard"}]},
            "lines.1.tax_key",
        ),
        ({"people": [{"name": "Paul"}, {"membership_id": GONE}]}, "people.1.membership_id"),
        ({"money_account_id": GONE}, "money_account_id"),
        ({"area_id": GONE}, "area_id"),
    ],
)
def test_a_wrong_entry_of_a_register_names_its_place(
    api: TestClient, project: str, changes: dict[str, Any], field: str
) -> None:
    """Lines and people are lists, the path says which one is wrong."""
    body = {"name": "Theke"} | changes

    assert named(api.post(f"{API}/projects/{project}/cash-registers", json=body)) == [field]


def test_a_count_and_a_split_name_their_places(api: TestClient, project: str, member: str) -> None:
    """Pieces by their value, shares by their place in the request."""
    made_register = register(api, project)
    url = f"{API}/cash-registers/{made_register['id']}"
    people = [{"membership_id": member}]
    final = {"kind": "final", "people": people}
    first, second = (line["id"] for line in made_register["lines"])

    wrong = api.post(f"{url}/counts", json=final | {"pieces": {"5000": 1, "2000": 1_000_000}})
    unknown = api.post(f"{url}/counts", json=final | {"pieces": {"5000": 1, "300": 1}})
    stranger = api.post(
        f"{url}/counts", json=final | {"pieces": {"5000": 1}, "people": [{"membership_id": GONE}]}
    )
    counted = api.post(f"{url}/counts", json=final | {"pieces": {"5000": 1}})
    assert counted.status_code == 201, counted.text
    shares = [{"line_id": second, "amount": "20.00"}, {"line_id": first, "amount": "20.00"}]
    short = api.post(f"{url}/split", json={"shares": shares, "basis": "Bons"})
    form = {"line": [first, second], "share": ["20,00", "20,00"], "basis": "Bons"}
    form["version"] = str(counted.json()["version"])
    page = api.post(f"{WEB}/cash-registers/{made_register['id']}/split", data=form)

    assert named(wrong) == ["pieces.2000"]
    assert named(unknown) == ["pieces.300"]
    assert named(stranger) == ["people.0.membership_id"]
    assert named(short) == ["shares"]
    assert "Aufgeteilt sind" in page.text


def test_the_forms_of_a_register_still_show_their_messages(api: TestClient, project: str) -> None:
    """A path into a list is one row there, a member one of several fields."""
    row = {"line_id": "", "line_ledger": "", "line_sphere": "", "line_tax": ""}
    form = {"name": "Theke", "line_text": ["Essen", "x"]} | {k: [v, v] for k, v in row.items()}

    url = f"{WEB}/projects/{project}/cash"

    long = api.post(url, data=form | {"line_text": ["Essen", "x" * 201]})
    stranger = api.post(url, data=form | {"person": [GONE]})

    assert "Zeichen" in long.text
    assert "gehört nicht zur Gruppe" in stranger.text


ARTICLE = {"name": "Bier", "container": "crate", "portions": "20", "price": "3.00"}


def test_drinks_name_what_they_are_compared_with(api: TestClient, project: str) -> None:
    """The form has one list for registers, their lines and areas, the request three fields."""
    here = register(api, project)["id"]
    url = f"{API}/projects/{project}/drinks/articles"

    assert named(api.post(url, json=ARTICLE | {"area_id": GONE})) == ["area_id"]
    assert named(api.post(url, json=ARTICLE | {"register_id": GONE})) == ["register_id"]
    assert named(api.post(url, json=ARTICLE | {"register_id": here, "line_id": GONE})) == [
        "line_id"
    ]
    form = ARTICLE | {"price": "3,00", "target": f"register:{GONE}"}
    page = api.post(f"{WEB}/projects/{project}/drinks/articles", data=form)
    assert "Diese Kasse gibt es im Projekt nicht." in page.text


def test_quantities_of_drinks_name_their_place(api: TestClient, project: str) -> None:
    """The service knows the article, the request its place in the list."""
    base = f"projects/{project}/drinks"
    made(api, f"{base}/articles", **ARTICLE)
    beer, juice = made(api, f"{base}/articles", **ARTICLE | {"name": "Saft"})["articles"]

    empty = {"delivered_on": "2027-07-09", "items": [{"article_id": beer["id"], "quantity": 0}]}
    assert named(api.post(f"{API}/{base}/deliveries", json=empty)) == ["items"]
    form = {"day": "2027-07-09", "article": [beer["id"]], "quantity": ["0"]}
    page = api.post(f"{WEB}/projects/{project}/drinks/deliveries", data=form)
    assert "Bitte bei mindestens einem Artikel eine Anzahl eintragen." in page.text

    much = [
        {"article_id": beer["id"], "quantity": 1},
        {"article_id": juice["id"], "quantity": 10**7},
    ]
    answer = api.post(f"{API}/{base}/deliveries", json=empty | {"items": much})
    assert named(answer) == ["items.1.quantity"]
    rests = [
        {"article_id": beer["id"], "version": beer["version"]},
        {"article_id": juice["id"], "version": juice["version"], "broken": "9999999"},
    ]
    assert named(api.put(f"{API}/{base}/rest", json={"articles": rests})) == ["articles.1.broken"]


# --- feedback, slips and templates --------------------------------------------------------------


def test_a_merge_of_feedback_names_the_entries(api: TestClient, project: str) -> None:
    """One entry alone is nothing to merge."""
    one = made(api, f"projects/{project}/feedback", text="Mehr Bänke")["id"]

    answer = api.post(
        f"{API}/projects/{project}/feedback/merge", json={"target_id": one, "ids": [one]}
    )

    assert named(answer) == ["ids"]


TEMPLATE = {
    "name": "Fest",
    "kind": "event",
    "tasks": [{"key": "t1", "title": "Strom", "due_offset": -3}],
}


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"kind": "task", "title": "Neu", "starts_offset": 2, "due_offset": 1}, "due_offset"),
        ({"kind": "checklist_item", "title": "Neu"}, "checklist_id"),
        ({"kind": "reschedule"}, "task_id"),
        ({"kind": "reschedule", "task_id": "t1"}, "due_offset"),
        ({"kind": "task", "package_id": "p9"}, "package_id"),
    ],
)
def test_a_change_of_a_template_from_feedback_names_its_field(
    api: TestClient, project: str, changes: dict[str, Any], field: str
) -> None:
    """Also what the check of the whole template finds at the new entry."""
    template = made(api, "templates", **TEMPLATE)["id"]
    entry = made(api, f"projects/{project}/feedback", text="Mehr Bänke")["id"]
    adopted = api.patch(f"{API}/feedback/{entry}", json={"status": "adopt"})
    assert adopted.status_code == 200, adopted.text

    answer = api.post(
        f"{API}/feedback/{entry}/apply-to-template", json={"template_id": template} | changes
    )

    assert named(answer) == [field]


def test_the_form_of_that_change_shows_a_refused_day(api: TestClient, project: str) -> None:
    """The message names an entry of the template, the page only has the field."""
    template = made(api, "templates", **TEMPLATE)["id"]
    entry = made(api, f"projects/{project}/feedback", text="Mehr Bänke")["id"]
    assert api.patch(f"{API}/feedback/{entry}", json={"status": "adopt"}).status_code == 200
    form = {"kind": "task", "template_id": template, "title": "Neu", "starts": "2", "due": "1"}

    page = api.post(f"{WEB}/feedback/{entry}/apply", data=form | {"action": "preview"})

    assert "liegt vor dem Beginn" in page.text


LONG = "x" * 201
CHECKLIST = {"key": "c1", "name": "Aufbau", "items": [{"title": "Pult"}]}


@pytest.mark.parametrize(
    ("values", "shown_at"),
    [
        ({"title": LONG, "checklist_name": "Neu"}, "title"),
        ({"title": "Kabel", "role": LONG, "checklist_name": "Neu"}, "role"),
        ({"title": "Kabel", "checklist_name": LONG}, "checklist_name"),
        ({"kind": "task", "title": LONG}, "title"),
        ({"title": "Kabel", "checklist_name": "Voll"}, "kind"),
    ],
)
def test_the_form_of_that_change_loses_no_message(
    api: TestClient,
    project: str,
    monkeypatch: pytest.MonkeyPatch,
    values: dict[str, str],
    shown_at: str,
) -> None:
    """A path into the new item is a field of the page, what the page does not have stands on top.

    :param monkeypatch: Makes a template full by one entry more.
    """
    template = made(api, "templates", **TEMPLATE)["id"]
    entry = made(api, f"projects/{project}/feedback", text="Mehr Bänke")["id"]
    assert api.patch(f"{API}/feedback/{entry}", json={"status": "adopt"}).status_code == 200
    if shown_at == "kind":
        monkeypatch.setattr("tutti.modules.organisation.blueprint.MAX_TOTAL_ENTRIES", 2)
    form = {"kind": "checklist_item", "template_id": template, "action": "preview"} | values

    page = api.post(f"{WEB}/feedback/{entry}/apply", data=form)

    assert page.status_code == 400
    assert f'id="{shown_at}-error"' in page.text


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"starts_offset": 5, "ends_offset": 1}, "ends_offset"),
        (
            {"packages": [{"key": "p1", "name": "Bühne", "starts_offset": 5, "ends_offset": 1}]},
            "packages.0.ends_offset",
        ),
        ({"tasks": [{"key": "t1", "title": "A", "due_time": "10:00"}]}, "tasks.0.due_offset"),
        ({"tasks": [{"key": "t1", "title": "A", "package": "p9"}]}, "tasks.0.package"),
        ({"extras": {"shifts": 3}}, "extras.shifts"),
        (
            {"checklists": [CHECKLIST | {"items": [{"title": "Pult"}, {"title": " "}]}]},
            "checklists.0.items.1.title",
        ),
        (
            {"checklists": [CHECKLIST | {"items": [{"title": "Pult", "at_time": "10:07"}]}]},
            "checklists.0.items.0.at_time",
        ),
    ],
)
def test_a_refused_template_names_the_field_of_its_document(
    api: TestClient, changes: dict[str, Any], field: str
) -> None:
    """Changing a template sends the document inside a field of its own."""
    stored = made(api, "templates", **TEMPLATE)
    body = TEMPLATE | changes

    changed = api.put(
        f"{API}/templates/{stored['id']}", json={"document": body, "version": stored["version"]}
    )

    assert named(api.post(f"{API}/templates", json=body)) == [field]
    assert named(changed) == [f"document.{field}"]


def test_entries_waiting_for_each_other_are_no_single_field(api: TestClient) -> None:
    """A circle is about several entries."""
    tasks = [
        {"key": "t1", "title": "A", "depends_on": ["t2"]},
        {"key": "t2", "title": "B", "depends_on": ["t1"]},
    ]
    stored = made(api, "templates", **TEMPLATE)
    body = TEMPLATE | {"tasks": tasks}
    put = {"document": body, "version": stored["version"]}

    assert named(api.post(f"{API}/templates", json=body)) == []
    assert named(api.put(f"{API}/templates/{stored['id']}", json=put)) == []


def test_too_many_entries_of_a_template_name_the_list(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One list may be too long, all together are about no single field. The form has the name.

    :param monkeypatch: Sets lower limits.
    """
    stored = made(api, "templates", **TEMPLATE)["id"]
    form = {"name": "Zelt", "description": "", "due": "-2"}
    limits = "tutti.modules.organisation.blueprint"

    with monkeypatch.context() as patch:
        patch.setattr(f"{limits}.MAX_ENTRIES", 0)
        assert named(api.post(f"{API}/templates", json=TEMPLATE)) == ["tasks"]
    with monkeypatch.context() as patch:
        patch.setattr(f"{limits}.MAX_TOTAL_ENTRIES", 0)
        assert named(api.post(f"{API}/templates", json=TEMPLATE)) == []
    for limit in ("MAX_ENTRIES", "MAX_TOTAL_ENTRIES"):
        with monkeypatch.context() as patch:
            patch.setattr(f"{limits}.{limit}", 1)
            page = api.post(f"{WEB}/templates/{stored}/tasks", data=form)
        assert 'id="name-error"' in page.text


def test_the_form_of_a_checklist_shows_a_refused_item(api: TestClient) -> None:
    """The items are one text there, the message says which one is meant."""
    stored = made(api, "templates", **TEMPLATE)["id"]

    for text in (f"Pult\n{LONG}", "Pult\n10:07 Kabel", f"Pult\nKabel | {LONG}"):
        page = api.post(
            f"{WEB}/templates/{stored}/checklists", data={"name": "Aufbau", "items": text}
        )
        assert 'id="items-error"' in page.text
        assert "Punkt 2" in page.text


def test_the_people_of_a_new_project_name_their_place(api: TestClient) -> None:
    """Lead and functions of a template are members of the group or names."""
    url = f"{API}/templates/{made(api, 'templates', **TEMPLATE)['id']}/projects"
    body = {"name": "Fest 2027", "anchor": "2027-07-10"}
    people = [{"role": "Technik", "name": "Paul"}, {"role": "Bühne", "membership_id": GONE}]

    assert named(api.post(url, json=body | {"lead": {"membership_id": GONE}})) == [
        "lead.membership_id"
    ]
    assert named(api.post(url, json=body | {"people": people})) == ["people.1.membership_id"]


def test_moving_a_project_names_the_day(api: TestClient) -> None:
    """Without a day of its own a project moves by days; neither or both is about no one field."""
    url = f"{API}/projects/{made(api, 'projects', name='Archiv', kind='project')['id']}/shift"

    assert named(api.post(url, json={"anchor": "2027-01-01"})) == ["anchor"]
    assert named(api.post(url, json={"days": 0})) == ["days"]
    assert named(api.post(url, json={})) == []


def test_texts_and_pictures_of_slips_name_their_field(api: TestClient) -> None:
    """The texts of a printed sheet are one object, the upload is called ``file``."""
    from tutti.modules.organisation.print_templates import MAX_TEXT

    long = {"texts": {"intro": "x" * (MAX_TEXT + 1)}}
    slip = made(api, "bring-slip-templates", name="Kuchen")["id"]
    broken = {"file": ("a.png", b"kein Bild", "image/png")}

    kind = api.get(f"{API}/print-templates").json()[0]["key"]
    assert named(api.put(f"{API}/print-templates/{kind}", json=long)) == ["texts.intro"]
    picture = api.put(f"{API}/bring-slip-templates/{slip}/image", files=broken)
    assert named(picture) == ["file"]


def test_an_ingredient_of_a_slip_names_its_place(api: TestClient) -> None:
    """The form has all ingredients in one text and shows the message there."""
    slip = made(api, "bring-slip-templates", name="Kuchen")["id"]
    body = {"ingredients": [{"name": "Mehl"}, {"name": " "}]}

    created = api.post(f"{API}/bring-slip-templates", json={"name": "Salat"} | body)
    changed = api.patch(f"{API}/bring-slip-templates/{slip}", json=body)
    pages = [
        api.post(f"{WEB}/print-templates/slips/{path}", data=form)
        for path in ("new", slip)
        for form in ({"name": "Torte", "ingredients": f"Mehl\n{LONG}"},)
    ]

    assert named(created) == named(changed) == ["ingredients.1.name"]
    for page in pages:
        assert 'id="ingredients-error"' in page.text


def test_a_setlist_that_cannot_be_linked_names_its_field(
    api: TestClient, db_session: Session, group: Group
) -> None:
    """The page picks an object of any module, the request names the setlist."""
    group.enabled_modules = ["organisation", "noten"]
    setlist = make_setlist(db_session, group, "Festprogramm")
    url = f"{API}/projects/{made(api, 'projects', name='Fest', kind='event')['id']}/setlists"

    assert named(api.post(url, json={"setlist_id": GONE})) == ["setlist_id"]
    assert api.post(url, json={"setlist_id": str(setlist.id)}).status_code == 201
    assert named(api.post(url, json={"setlist_id": str(setlist.id)}), 409) == ["setlist_id"]


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ({"title": " "}, "title"),
        ({"title": "Kabel", "at_time": "10:07"}, "at_time"),
        ({"title": "Kabel", "assignee_membership_id": GONE}, "assignee_membership_id"),
    ],
)
def test_a_checklist_with_its_items_names_the_place(
    api: TestClient, project: str, line: dict[str, Any], field: str
) -> None:
    """A list comes with its items at once, a further item alone."""
    checklist = made(api, f"projects/{project}/checklists", name="Aufbau")["id"]
    body = {"name": "Technik", "items": [{"title": "Pult"}, line]}

    assert named(api.post(f"{API}/projects/{project}/checklists", json=body)) == [
        f"items.1.{field}"
    ]
    assert named(api.post(f"{API}/checklists/{checklist}/items", json=line)) == [field]


def test_an_unknown_person_of_the_register_names_the_list(
    api: TestClient, db_session: Session, group: Group
) -> None:
    """The card index checks one person at a time, the request has a list."""
    group.enabled_modules = ["organisation", "mitglieder"]
    db_session.commit()

    answer = api.post(f"{API}/helpers/from-register", json={"register_person_ids": [GONE]})

    assert named(answer) == ["register_person_ids"]
