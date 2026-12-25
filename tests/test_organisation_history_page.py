# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of how the history of the planning words a change (#1258), on the page and in the API.

The changes are made through the services, so the events look as they are stored; events with odd
details are written directly, as an import could leave them. Covers projects, tasks and requests of
helpers in German and English, the outcome of an agenda item, and that no name of somebody who is
gone shows up again. All people are invented.
"""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, time
from html import unescape

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_project,
    make_task,
    make_user,
)
from tests.helpers import HTMX, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.history.service import record_event
from tutti.i18n import reset_language, set_language
from tutti.models import (
    Group,
    ItemOutcome,
    Membership,
    ObjectEvent,
    ProjectKind,
    ProjectStatus,
    RequestStatus,
    Role,
    TaskPriority,
    TaskStatus,
)
from tutti.modules.ausschuss.history import ITEM_HISTORY_KIND, ITEM_KIND
from tutti.modules.ausschuss.items import set_item_outcome
from tutti.modules.organisation.checklists import ChecklistValues, ItemValues, create_checklist
from tutti.modules.organisation.helpers import (
    REQUEST_KIND,
    PersonValues,
    RequestValues,
    add_requests,
    create_person,
    delete_person,
    set_request_status,
    update_request,
)
from tutti.modules.organisation.service import (
    PROJECT_KIND,
    TASK_KIND,
    PackageValues,
    Person,
    ProjectValues,
    TaskValues,
    create_package,
    delete_package,
    set_project_status,
    set_task_status,
    update_project,
    update_task,
)

ORG = "/g/beispiel/organisation"
FORMER = "nicht mehr eingetragene Person"
ODD = [
    ["<b>fett</b>", 10**400],
    [{"a": [1]}, ["x", {"y": None}]],
    ["2026-99-99", "x" * 5000],
    [True, 1.5],
    [None, None],
    "kaputt",
    {"alt": 1},
    [1],
    None,
    7,
]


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
def erika(client: TestClient, settings: Settings, db_session: Session, group: Group) -> Membership:
    """Logs in Erika, who holds every right of the group.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session.
    :param group: The group.
    :return: Her membership.
    """
    user = make_user(db_session, "Erika Muster")
    log_in(client, user, settings)
    return add_member(db_session, group, user, Role.EDITOR)


@pytest.fixture
def lines(client: TestClient, erika: Membership) -> Callable[..., list[str]]:
    """Gives a reader of the changes a history page lists.

    :param client: Test client.
    :param erika: Signed in, so the pages open.
    :return: Called with the path below the module and the language; one text per changed field,
        newest event first.
    """

    def read(path: str, language: str = "de") -> list[str]:
        """Reads one history.

        :param path: Path of the object.
        :param language: Language of the page.
        :return: The lines.
        """
        answer = client.get(
            f"{ORG}/{path}/history",
            params={"per_page": "100"},
            headers={**HTMX, "Accept-Language": language},
        )
        assert answer.status_code == 200
        lists = re.findall(r'<ul class="nw-history-changes">(.*?)</ul>', answer.text, re.DOTALL)
        return [unescape(each) for part in lists for each in re.findall(r"<li>(.*?)</li>", part)]

    return read


def project_values(**changes: object) -> ProjectValues:
    """Builds the values of the project of these tests.

    :param changes: Fields that differ.
    :return: The values.
    """
    return replace(ProjectValues(name="Sommerfest", status=ProjectStatus.PLANNING), **changes)


def test_a_changed_project_names_every_field(
    db_session: Session, group: Group, erika: Membership, lines: Callable[..., list[str]]
) -> None:
    """Old and new value per field: choices by name, days as usual, a text only as changed."""
    project = make_project(db_session, group)
    values = project_values(
        name="Herbstfest",
        kind=ProjectKind.PROJECT,
        description="Wir feiern <b>drinnen</b>.",
        location="Festhalle",
        starts_on=date(2027, 8, 1),
        lead=Person(membership_id=erika.id),
    )
    update_project(db_session, group, project, values)
    set_project_status(db_session, project, ProjectStatus.DONE, date(2026, 12, 1))
    db_session.commit()

    assert lines(f"projects/{project.id}") == [
        "Status: In Planung → Abgeschlossen",
        "Abgeschlossen oder abgesagt am: – → 01.12.2026",
        "Name: Sommerfest → Herbstfest",
        "Art: Veranstaltung → Projekt",
        "Beschreibung: geändert",
        "Ort: – → Festhalle",
        "Beginn der Planung: – → 01.08.2027",
        "Projektleitung: – → Erika Muster",
    ]
    assert lines(f"projects/{project.id}", "en")[:4] == [
        "Status: In planning → Finished",
        "Finished or cancelled on: – → Dec 1, 2026",
        "Name: Sommerfest → Herbstfest",
        "Kind: Event → Project",
    ]


def test_a_changed_task_names_every_field(
    db_session: Session, group: Group, erika: Membership, lines: Callable[..., list[str]]
) -> None:
    """Status, person, dates, times, priority and the work package read as on the page."""
    project = make_project(db_session, group)
    package = create_package(db_session, group, project, PackageValues(name="Aufbau"))
    task = make_task(db_session, project, due_on=date(2027, 7, 1), due_time=time(18, 0))
    values = TaskValues(
        title="Getränke abholen",
        description="Lange Beschreibung",
        package_id=package.id,
        assignee=Person(membership_id=erika.id),
        due_on=date(2027, 7, 2),
        due_time=time(9, 30),
        priority=TaskPriority.HIGH,
    )
    update_task(db_session, group, task, values)
    set_task_status(db_session, task, TaskStatus.IN_PROGRESS, None)
    db_session.commit()

    changes = [
        "Status: Offen → In Arbeit",
        "Titel: Getränke bestellen → Getränke abholen",
        "Beschreibung: geändert",
        "Arbeitspaket: – → Aufbau",
        "Priorität: Normal → Hoch",
        "Fällig am: 01.07.2027 → 02.07.2027",
        "Fällig (Uhrzeit): 18:00 → 09:30",
        "Zuständig: – → Erika Muster",
    ]
    assert lines(f"tasks/{task.id}") == changes

    delete_package(db_session, package)
    db_session.commit()
    changes[3] = "Arbeitspaket: – → früheres Arbeitspaket"
    assert lines(f"tasks/{task.id}") == ["Arbeitspaket: früheres Arbeitspaket → –", *changes]
    assert lines(f"tasks/{task.id}", "en")[0] == "Work package: former work package → –"


def test_a_changed_request_names_answer_day_and_shifts(
    db_session: Session, group: Group, lines: Callable[..., list[str]]
) -> None:
    """The answer of a helper reads by its name; what a deleted person leaves holds no name."""
    project = make_project(db_session, group)
    helper = create_person(db_session, group, PersonValues("Probe", first_name="Paul"))
    request = add_requests(db_session, group, project, [helper.id])[0]
    asked = RequestValues(
        RequestStatus.ASKED, note="Geheime Notiz", shifts=2, requested_on=date(2026, 12, 1)
    )
    update_request(db_session, group, request, asked)
    set_request_status(db_session, request, RequestStatus.YES)
    delete_person(db_session, helper)
    db_session.commit()

    assert lines(f"helper-requests/{request.id}") == [
        "Antwort: Angefragt → Zusage",
        "Angefragt am: – → 01.12.2026",
        "Zugesagte Schichten: – → 2",
        "Antwort: Offen → Angefragt",
    ]
    assert lines(f"helper-requests/{request.id}", "en")[0] == "Answer: Asked → Accepted"


def test_names_of_people_who_are_gone_do_not_come_back(
    db_session: Session, group: Group, erika: Membership, lines: Callable[..., list[str]]
) -> None:
    """A former name shows only while the person is a member or still named in the project."""
    fritz = add_member(db_session, group, make_user(db_session, "Fritz Fort"))
    project = make_project(db_session, group)
    task = make_task(db_session, project)
    other = make_task(db_session, project, "Bühne aufbauen", assignee_name="Gerda Gast")
    for person in (Person(fritz.id), Person(name="Gerda Gast"), Person(erika.id)):
        update_project(db_session, group, project, project_values(lead=person))
        update_task(db_session, group, task, TaskValues(title=task.title, assignee=person))
    db_session.commit()
    assert lines(f"tasks/{task.id}") == [
        "Zuständig: Gerda Gast → Erika Muster",
        "Zuständig: Fritz Fort → Gerda Gast",
        "Zuständig: – → Fritz Fort",
    ]

    db_session.delete(fritz)
    update_task(db_session, group, other, TaskValues(title=other.title))
    db_session.commit()
    for path, label in (
        (f"tasks/{task.id}", "Zuständig"),
        (f"projects/{project.id}", "Projektleitung"),
    ):
        assert lines(path) == [
            f"{label}: {FORMER} → Erika Muster",
            f"{label}: geändert",
            f"{label}: – → {FORMER}",
        ]


def test_a_person_of_a_checklist_is_still_entered_in_the_project(
    db_session: Session, group: Group, lines: Callable[..., list[str]]
) -> None:
    """Whoever only remains in a checklist keeps the name, in a checklist elsewhere not."""
    project, other = make_project(db_session, group), make_project(db_session, group, "Anderes")
    task = make_task(db_session, project, assignee_name="Gerda Gast")
    second = make_task(db_session, project, assignee_name="Hans Helfer")
    for place, name in ((project, "Gerda Gast"), (other, "Hans Helfer")):
        entry = ItemValues("Kabel", assignee=Person(name=name))
        create_checklist(db_session, group, place, ChecklistValues("Packliste"), [entry])
    for each in (task, second):
        update_task(db_session, group, each, TaskValues(title=each.title))
    db_session.commit()
    assert lines(f"tasks/{task.id}") == ["Zuständig: Gerda Gast → –"]
    assert lines(f"tasks/{second.id}") == [f"Zuständig: {FORMER} → –"]


def test_the_package_of_another_project_is_not_named(
    db_session: Session, group: Group, lines: Callable[..., list[str]]
) -> None:
    """An id that is no package of the project of the task stays without a name."""
    project, other = make_project(db_session, group), make_project(db_session, group, "Anderes")
    package = create_package(db_session, group, other, PackageValues(name="Fremdes Paket"))
    task = make_task(db_session, project)
    store(db_session, group, TASK_KIND, task.id, "updated", {"package": [str(package.id), "x"]})
    assert lines(f"tasks/{task.id}") == ["Arbeitspaket: geändert"]


def store(db: Session, group: Group, kind: str, object_id, event: str, data: dict) -> None:  # noqa: ANN001
    """Stores an event as an import or an earlier version left it.

    :param db: Database session.
    :param group: Group of the object.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param event: What happened.
    :param data: The details.
    """
    record_event(db, group_id=group.id, kind=kind, object_id=object_id, event=event, data=data)
    db.commit()


@pytest.mark.parametrize("odd", ODD, ids=[str(number) for number in range(len(ODD))])
def test_odd_details_never_break_the_page(
    db_session: Session, group: Group, client: TestClient, erika: Membership, odd: object
) -> None:
    """Huge numbers, lists, dicts and texts that are no day give a short, escaped page."""
    project = make_project(db_session, group)
    task = make_task(db_session, project)
    helper = create_person(db_session, group, PersonValues("Probe"))
    request = add_requests(db_session, group, project, [helper.id])[0]
    db_session.commit()
    for path, kind, item, fields in (
        (
            "projects",
            PROJECT_KIND,
            project,
            ("kind", "location", "starts_on", "status", "lead_name"),
        ),
        ("tasks", TASK_KIND, task, ("title", "package", "due_on", "due_time", "assignee_name")),
        ("helper-requests", REQUEST_KIND, request, ("status", "requested_on", "shifts")),
    ):
        for event in ("status", "updated"):
            store(db_session, group, kind, item.id, event, dict.fromkeys(fields, odd))
        answer = client.get(f"{ORG}/{path}/{item.id}/history", headers=HTMX)
        assert answer.status_code == 200
        assert answer.text.count("<li>") == 2 * len(fields)
        assert "<b>fett" not in answer.text and "x" * 300 not in answer.text
        assert "0" * 100 not in answer.text


def test_stored_events_and_the_api_keep_their_format(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """Only the page words the changes: the API answers the details as they are stored."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    project = make_project(db_session, group)
    package = create_package(db_session, group, project, PackageValues(name="Aufbau"))
    task = make_task(db_session, project)
    update_project(db_session, group, project, project_values(lead=Person(name="Gerda Gast")))
    set_project_status(db_session, project, ProjectStatus.CANCELLED)
    update_task(db_session, group, task, TaskValues(title=task.title, package_id=package.id))
    db_session.commit()

    def told(path: str) -> list[dict]:
        """Reads the details of the events of an object, newest first, without its creation.

        :param path: Path below the module.
        :return: ``data`` per event.
        """
        answer = client.get(f"/api/v1{ORG}/{path}/events", headers=bearer(idp.token()))
        assert answer.status_code == 200
        return [each["data"] for each in answer.json()["items"]][:-1]

    assert told(f"projects/{project.id}") == [
        {"status": ["planning", "cancelled"], "closed_on": [None, today().isoformat()]},
        {"lead_name": [None, "Gerda Gast"]},
    ]
    assert told(f"tasks/{task.id}") == [{"package": [None, str(package.id)]}]


def test_the_outcome_of_an_agenda_item_is_worded(db_session: Session, group: Group) -> None:
    """The kind of the agenda items names the outcome, also of a postponed item."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section)
    set_item_outcome(db_session, item, ItemOutcome.DONE, None)
    set_item_outcome(db_session, item, ItemOutcome.DEFERRED, None)
    db_session.commit()
    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.kind == ITEM_KIND, ObjectEvent.event != "created")
        .order_by(ObjectEvent.seq)
    ).all()

    def worded(language: str) -> list[list[tuple[str, str]]]:
        """Words the events.

        :param language: Language of the reader.
        :return: Label and change per event.
        """
        token = set_language(language)
        try:
            return [ITEM_HISTORY_KIND.worded_changes(each.event, each.data) for each in events]
        finally:
            reset_language(token)

    assert worded("de") == [
        [("Stand", "Offen → Erledigt")],
        [("Stand", "Erledigt → Zurückgestellt")],
    ]
    assert worded("en")[0][0][1] == "Open → Done"
    for odd in ODD:
        assert ITEM_HISTORY_KIND.worded_changes("updated", {"outcome": odd})
