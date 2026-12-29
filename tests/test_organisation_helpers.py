# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the card index of helpers and the requests per project (#542).

Covers the service (people with circles from the value list, members taken over whose name
follows the display name, requests with history, "Vorjahr übernehmen" without the notes of the
requests, anonymising requests when a person is deleted, the deletion hint after the retention
years, the optional copy part), import and export of lists, the pages (card index, request list
with filters and the quick status change, project figures, the shared filter form of #609 with
result line and removable chips), the rights (``organisation.helfer``
for everything, members and planners without it get 403 and see no phone numbers, another
group 404) and the same through the API.
"""

import csv
import html
import io
import uuid
from datetime import UTC, date, datetime, time, timedelta
from time import tzset

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import HTMX, large_csv, log_in
from tests.test_organisation_shifts import delete_first
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    RequestStatus,
    Role,
    RolePermission,
)
from tutti.models.history import ObjectEvent as HistoryEvent
from tutti.modules.organisation import helpers, seen_form
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.helper_export import render
from tutti.modules.organisation.helper_import import analyze, apply_import, suggest_mapping
from tutti.modules.organisation.helpers import (
    DEFAULT_CIRCLES,
    REQUEST_KIND,
    Asker,
    PeopleFilter,
    PersonValues,
    RequestFilter,
    RequestValues,
    add_members,
    add_requests,
    circles,
    copy_parts,
    create_person,
    delete_person,
    delete_request,
    is_stale,
    people,
    people_total,
    project_requests,
    request_figures,
    set_circles,
    set_request_status,
    set_retention_years,
    take_over_previous,
    update_request,
)
from tutti.modules.organisation.list_filter import (
    FilterCheck,
    FilterOption,
    FilterSelect,
    ListFilter,
)
from tutti.modules.organisation.plan_templates import copy_project
from tutti.modules.organisation.service import PlanningError, delete_project
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    RoleValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_role,
    create_shift,
)
from tutti.table_import import parse_table
from tutti.value_lists import MAX_VALUES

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
    """Creates a project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(
        db_session, group, "Sommerfest Beispielstadt", event_starts_on=date(2027, 7, 3)
    )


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


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group, ``Role.EDITOR`` with every standard role.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def planner_without_helpers(db: Session, group: Group, membership: Membership) -> None:
    """Gives a member a role that reads and writes the plans but has no ``organisation.helfer``.

    :param db: Database session.
    :param group: The group.
    :param membership: The member.
    """
    role = GroupRole(group_id=group.id, name="Nur planen")
    role.permissions = [
        RolePermission(permission=key) for key in ("organisation.lesen", "organisation.schreiben")
    ]
    db.add(role)
    membership.roles = [*membership.roles, role]
    db.commit()


def person(
    db: Session, group: Group, last: str, first: str | None = None, **values
) -> PlanningPerson:
    """Adds a person to the card index and commits.

    :param db: Database session.
    :param group: The group.
    :param last: Last name.
    :param first: First name.
    :param values: Further fields of ``PersonValues``.
    :return: The person.
    """
    created = create_person(db, group, PersonValues(last_name=last, first_name=first, **values))
    db.commit()
    return created


def follow_up(db: Session, group: Group, project: PlanningProject) -> PlanningProject:
    """Copies a project as next year's project, so it becomes its previous project.

    :param db: Database session.
    :param group: The group.
    :param project: Last year's project.
    :return: The new project.
    """
    copied = copy_project(db, group, project, "Sommerfest 2028", date(2028, 7, 1), parts=[])
    db.commit()
    return copied


# --- Service --------------------------------------------------------------------------------


def test_circles_come_from_the_value_list(db_session: Session, group: Group) -> None:
    """The preset is Aktiv, Passiv, Extern; a circle outside the list is refused."""
    assert circles(db_session, group) == list(DEFAULT_CIRCLES)
    set_circles(db_session, group, ["Aktiv", "Förderer"])
    db_session.commit()

    created = person(db_session, group, "Muster", "Mia", circle="förderer")

    assert created.circle == "Förderer"
    with pytest.raises(PlanningError):
        create_person(db_session, group, PersonValues(last_name="X", circle="Unbekannt"))
    db_session.rollback()
    set_circles(db_session, group, [])
    assert circles(db_session, group) == list(DEFAULT_CIRCLES)


def test_checks_phone_email_and_names(db_session: Session, group: Group) -> None:
    """A last name is required, phone and email are checked like contacts."""
    for values in (
        PersonValues(last_name=" "),
        PersonValues(last_name="X", phone="abc"),
        PersonValues(last_name="X", email="kein-at"),
    ):
        with pytest.raises(PlanningError):
            create_person(db_session, group, values)
        db_session.rollback()


def test_members_are_taken_over_and_follow_their_display_name(
    db_session: Session, group: Group
) -> None:
    """A member becomes a linked person; a second take-over skips them; the name follows."""
    member = join(db_session, group, "Max Beispiel")
    stranger = join(db_session, make_group(db_session, "musterhausen"), "Fremd")

    created = add_members(db_session, group, [member.id, member.id], "Aktiv")
    again = add_members(db_session, group, [member.id], "Aktiv")
    db_session.commit()
    member.user.display_name = "Maximilian Beispiel"
    db_session.commit()

    assert len(created) == 1 and again == []
    assert created[0].last_name == "Beispiel" and created[0].membership_id == member.id
    assert [row.name for row in people(db_session, group)] == ["Maximilian Beispiel"]
    with pytest.raises(PlanningError):
        add_members(db_session, group, [stranger.id], None)


def test_requests_record_history_and_asker(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """New requests, answers and changes go to the history without names or notes."""
    asker_member = join(db_session, group, "Anna Frager")
    helper = person(db_session, group, "Helfer", "Hans")
    asker = Asker(asker_member.id, "Anna Frager")

    request = add_requests(db_session, group, project, [helper.id, helper.id])[0]
    set_request_status(db_session, request, RequestStatus.YES, asker)
    update_request(
        db_session,
        group,
        request,
        RequestValues(status=RequestStatus.YES, shifts=2, note="Nur nachmittags"),
        asker,
    )
    db_session.commit()

    events = db_session.scalars(
        select(HistoryEvent).where(HistoryEvent.kind == REQUEST_KIND).order_by(HistoryEvent.seq)
    ).all()
    assert len(project_requests(db_session, group, project)) == 1
    assert request.requested_by_name == "Anna Frager" and request.requested_on is not None
    assert {event.event for event in events} >= {"created", "status"}
    assert all("Nur nachmittags" not in str(event.data) for event in events)
    assert all("Hans" not in str(event.data) for event in events)
    assert all("Anna Frager" not in str(event.data) for event in events)
    with pytest.raises(PlanningError):
        update_request(db_session, group, request, RequestValues(shifts=100))


def test_filters_of_the_request_list(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Status, "von mir angefragt", circle and search narrow the list; figures count all."""
    me = join(db_session, group, "Ich Frage")
    first = person(db_session, group, "Alpha", "Ada", circle="Aktiv")
    second = person(db_session, group, "Beta", "Ben", circle="Extern")
    requests = add_requests(db_session, group, project, [first.id, second.id])
    set_request_status(db_session, requests[0], RequestStatus.YES, Asker(me.id, "Ich Frage"))
    requests[1].shifts = None
    set_request_status(db_session, requests[1], RequestStatus.NO, Asker(None, "Admin"))
    db_session.commit()

    def names(chosen: RequestFilter) -> list[str]:
        return [row.name for row in project_requests(db_session, group, project, chosen)]

    assert names(RequestFilter(status="yes")) == ["Ada Alpha"]
    assert names(RequestFilter(asked_by=me.id)) == ["Ada Alpha"]
    assert names(RequestFilter(circle="Extern")) == ["Ben Beta"]
    assert names(RequestFilter(query="ben")) == ["Ben Beta"]
    figures = request_figures(db_session, project)
    assert (figures.yes, figures.no, figures.total) == (1, 1, 2)


def test_previous_year_keeps_person_notes_not_request_notes(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """The next project takes the people of last year, open, without notes and wishes."""
    kept = person(db_session, group, "Treu", "Tina", note="Kann gut grillen")
    archived = person(db_session, group, "Alt", "Otto", archived=True)
    old = add_requests(db_session, group, project, [kept.id, archived.id])
    old[0].note = "Wollte nur Aufbau"
    old[0].wishes = "Kein Spüldienst"
    old[0].status = RequestStatus.YES
    db_session.commit()
    nxt = follow_up(db_session, group, project)

    added = take_over_previous(db_session, group, nxt)
    again = take_over_previous(db_session, group, nxt)
    db_session.commit()
    rows = project_requests(db_session, group, nxt)

    assert (added, again) == (1, 0)
    assert [row.name for row in rows] == ["Tina Treu"]
    assert rows[0].request.status == RequestStatus.OPEN
    assert rows[0].request.note is None and rows[0].request.wishes is None
    assert rows[0].previous is not None and rows[0].previous.status == RequestStatus.YES
    assert rows[0].person is not None and rows[0].person.person.note == "Kann gut grillen"
    with pytest.raises(PlanningError):
        take_over_previous(db_session, group, project)


def test_copy_takes_requests_only_when_asked(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """The copy part "requests" is optional and brings the people open."""
    helper = person(db_session, group, "Kopie", "Karl")
    add_requests(db_session, group, project, [helper.id], RequestStatus.YES)
    db_session.commit()

    without = copy_project(
        db_session, group, project, "Ohne", date(2028, 7, 1), parts=copy_parts(False)
    )
    with_requests = copy_project(
        db_session, group, project, "Mit", date(2028, 7, 1), parts=copy_parts(True)
    )
    db_session.commit()

    assert project_requests(db_session, group, without) == []
    copied = project_requests(db_session, group, with_requests)
    assert [row.request.status for row in copied] == [RequestStatus.OPEN]


def test_deleting_a_person_anonymises_requests(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Status and shifts stay for the figures, person, note and wishes go."""
    helper = person(db_session, group, "Weg", "Wanda", phone="0123 4567")
    request = add_requests(db_session, group, project, [helper.id], RequestStatus.YES)[0]
    request.note = "Privat"
    request.wishes = "Kasse"
    request.shifts = 2
    db_session.commit()

    assert delete_person(db_session, helper) == 1
    db_session.commit()
    db_session.refresh(request)

    assert request.person_id is None and request.note is None and request.wishes is None
    assert request.status == RequestStatus.YES and request.shifts == 2
    assert project_requests(db_session, group, project)[0].name == "Person gelöscht"
    events = db_session.scalars(
        select(HistoryEvent).where(HistoryEvent.object_id == request.id).order_by(HistoryEvent.seq)
    ).all()
    assert "anonymised" in {event.event for event in events}
    assert all("Wanda" not in str(event.data) for event in events)


def test_templates_never_store_people(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Saving a project with requests as template leaves the requests out."""
    from tutti.modules.organisation.plan_templates import save_as_template

    helper = person(db_session, group, "Vorlage", "Vera")
    add_requests(db_session, group, project, [helper.id], RequestStatus.YES)
    db_session.commit()

    template = save_as_template(db_session, group, project, "Sommerfest", {})
    db_session.commit()

    assert not (template.extras or {}).get("requests")
    assert str(helper.id) not in str(template.extras)


def test_stale_people_are_suggested_after_the_retention_years(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A person not asked for longer than the years of the group shows up in the filter."""
    old = person(db_session, group, "Lange", "Lea")
    old.created_at = old.created_at - timedelta(days=5 * 365)
    fresh = person(db_session, group, "Neu", "Nina")
    asked = person(db_session, group, "Gefragt", "Gabi")
    asked.created_at = asked.created_at - timedelta(days=5 * 365)
    add_requests(db_session, group, project, [asked.id], RequestStatus.ASKED, Asker(None, "A"))
    db_session.commit()

    stale = [row.name for row in people(db_session, group, PeopleFilter(stale=True))]
    set_retention_years(db_session, group, 10)
    db_session.commit()
    later = people(db_session, group, PeopleFilter(stale=True))

    assert stale == ["Lea Lange"] and fresh.id and later == []
    with pytest.raises(PlanningError):
        set_retention_years(db_session, group, 0)


def test_who_helps_without_a_request_is_not_suggested(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Shifts, duties and pledges of the last years count, older ones do not (#1058)."""
    names = ("Schicht", "Dienst", "Mitglied", "Kuchen", "Früher", "Nie")
    found = {name: person(db_session, group, name) for name in names}
    for each in found.values():
        each.created_at = each.created_at - timedelta(days=9 * 365)
    member = join(db_session, group, "Max Mitglied")
    found["Mitglied"].membership_id = member.id
    long_ago = today() - timedelta(days=8 * 365)
    # Asked long ago and helping since: the later day counts
    asked = add_requests(db_session, group, project, [found["Schicht"].id])[0]
    asked.requested_on = long_ago
    area = create_area(db_session, group, project, AreaValues("Kasse"))
    for day, helper in ((today() - timedelta(days=365), "Schicht"), (long_ago, "Früher")):
        planned = create_day(db_session, group, project, DayValues(day))
        shift = create_shift(
            db_session, group, project, ShiftValues(area.id, planned.id, time(10), time(12))
        )
        add_assignment(db_session, group, shift, AssignmentValues(person_id=found[helper].id))
    recent = create_day(db_session, group, project, DayValues(today()))
    for values in (
        RoleValues(recent.id, area_id=area.id, person_id=found["Dienst"].id),
        RoleValues(recent.id, area_id=area.id, membership_id=member.id),
    ):
        create_role(db_session, group, project, values)
    cakes = create_category(db_session, group, project, CategoryValues(recent.id, "Kuchen", 5))
    add_pledge(db_session, group, cakes, PledgeValues(person_id=found["Kuchen"].id))
    db_session.commit()

    stale = people(db_session, group, PeopleFilter(stale=True))

    assert {row.person.last_name for row in stale} == {"Früher", "Nie"}


def test_the_day_of_an_entry_is_the_local_one(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An entry or request made after midnight counts for the new day, not the one in UTC."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    tzset()
    try:
        moment = datetime(2020, 6, 30, 22, 30, tzinfo=UTC)
        new = person(db_session, group, "Neu")
        listed = person(db_session, group, "Gelistet")
        request = add_requests(db_session, group, project, [listed.id])[0]
        new.created_at = request.created_at = moment
        db_session.commit()
        rows = {row.person.last_name: row for row in people(db_session, group)}

        assert rows["Gelistet"].last_asked == date(2020, 7, 1)
        assert not is_stale(rows["Neu"], date(2020, 7, 1))
        assert is_stale(rows["Neu"], date(2020, 7, 2))
    finally:
        monkeypatch.undo()
        tzset()


def test_import_detects_duplicates_and_new_circles(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Names already in the card index or repeated in the file are not added twice."""
    person(db_session, group, "Muster", "Mia")
    content = (
        "Vorname;Nachname;Telefon;Status;Kommentar;Antwort\n"
        "Mia;muster;;Aktiv;;Ja\n"
        "Tom;Test;0123 456;Förderer;Grillt;Nein\n"
        "Tom;Test;;;;\n"
        ";;;;;\n"
    ).encode()
    table = parse_table("helfer.csv", content)
    mapping = suggest_mapping(table.headers)

    report = analyze(db_session, group, table, mapping, project)
    outcome = apply_import(db_session, group, report)
    db_session.commit()

    assert set(mapping) >= {"first_name", "last_name", "phone", "circle", "note", "answer"}
    assert [row.action for row in report.rows] == ["existing", "create", "skip"]
    assert report.new_circles == ["Förderer"] and "Förderer" in circles(db_session, group)
    assert (outcome.created, outcome.requests) == (1, 2)
    statuses = {
        row.name: row.request.status for row in project_requests(db_session, group, project)
    }
    assert statuses == {"Mia Muster": RequestStatus.YES, "Tom Test": RequestStatus.NO}


def test_import_keeps_what_the_form_would_refuse_in_the_note(
    db_session: Session, group: Group
) -> None:
    """A phone number with a remark costs neither the valid email nor the number (#1053)."""
    content = (
        b"Vorname;Nachname;Telefon;E-Mail;Kommentar\n"
        b"Tom;Test;0171 123 (abends);tom@example.org;Grillt\n"
        b"Uta;Test;0123 456;uta(at)example.org;\n"
    )
    table = parse_table("helfer.csv", content)

    report = analyze(db_session, group, table, suggest_mapping(table.headers), None)
    outcome = apply_import(db_session, group, report)

    people = {
        each.first_name: (each.phone, each.email, each.note)
        for each in db_session.scalars(select(PlanningPerson))
    }
    assert people == {
        "Tom": (None, "tom@example.org", "Grillt\nTelefon: 0171 123 (abends)"),
        "Uta": ("0123 456", None, "E-Mail: uta(at)example.org"),
    }
    assert all("Notiz" in row.messages[0] for row in report.rows)
    assert (outcome.created, outcome.skipped) == (2, 2)


def test_import_with_a_full_list_of_circles(db_session: Session, group: Group) -> None:
    """The person is taken without the circle that finds no place, the dry run says so."""
    known = circles(db_session, group)
    set_circles(db_session, group, known + [f"Kreis {n}" for n in range(MAX_VALUES - len(known))])
    table = parse_table("helfer.csv", b"Nachname;Status\nTest;Neuer\nMuster;Kreis 1\n")

    report = analyze(db_session, group, table, suggest_mapping(table.headers), None)
    apply_import(db_session, group, report)

    assert report.new_circles == [] and "voll" in report.rows[0].messages[0]
    people = {each.last_name: each.circle for each in db_session.scalars(select(PlanningPerson))}
    assert people == {"Test": None, "Muster": "Kreis 1"}


def test_deleting_a_project_takes_the_history_of_its_requests(
    db_session: Session, settings: Settings, group: Group, project: PlanningProject
) -> None:
    """Also of a request that was taken off the list before; other projects keep theirs (#1056)."""
    helper = person(db_session, group, "Muster", "Mia")
    other = make_project(db_session, group, "Herbstfest")
    for each in (project, other):
        add_requests(db_session, group, each, [helper.id])
    gone = person(db_session, group, "Weg", "Willi")
    delete_request(db_session, add_requests(db_session, group, project, [gone.id])[0])

    delete_project(db_session, project, file_store(settings))

    left = db_session.scalars(select(HistoryEvent).where(HistoryEvent.kind == REQUEST_KIND)).all()
    assert [event.data["project"] for event in left] == [str(other.id)]


def test_export_as_csv_and_excel(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Both files hold name, phone, answer and the note of the request; formulas stay text."""
    helper = person(db_session, group, "Export", "Erik", phone="0123 456")
    request = add_requests(db_session, group, project, [helper.id], RequestStatus.YES)[0]
    request.note = "=SUMME(A1)"
    db_session.commit()
    rows = project_requests(db_session, group, project)

    text = render(rows, "csv", project).decode("utf-8-sig")
    sheet = load_workbook(io.BytesIO(render(rows, "xlsx", project))).active

    parsed = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert parsed[0][:3] == ["Vorname", "Nachname", "Telefon"]
    assert parsed[1][:3] == ["Erik", "Export", "0123 456"] and "Zusage" in parsed[1]
    assert sheet["B2"].value == "Export" and sheet["L2"].data_type == "s"


# --- Pages ----------------------------------------------------------------------------------


@pytest.mark.parametrize("api", [False, True], ids=["web", "api"])
def test_a_note_about_a_person_deleted_meanwhile_is_refused(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
    api: bool,
) -> None:
    """The person goes between loading the request and saving it: nothing about them stays."""
    helper = create_person(db_session, group, PersonValues("Probe", "Paul"))
    request = add_requests(db_session, group, project, [helper.id])[0]
    db_session.commit()
    if api:
        api_member(db_session, group, Role.EDITOR)
    else:
        log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    delete_first(monkeypatch, PlanningPerson, helper.id, helpers, seen_form)

    path, note = f"helper-requests/{request.id}", "Erst nach der Operation"
    if api:
        answer = client.patch(f"{API}/{path}", json={"note": note}, headers=bearer(idp.token()))
        assert answer.status_code == 422
    else:
        answer = client.post(f"{ORG}/{path}", data={"status": "open", "note": note, "seen": "x"})
        assert "Diese Person gibt es in der Kartei nicht." in answer.text

    db_session.rollback()
    db_session.refresh(request)
    assert request.note is None


def test_pages_of_the_card_index_and_requests(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """An editor maintains people, asks them and changes the answer through htmx."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)

    created = client.post(
        f"{ORG}/helpers",
        data={"first_name": "Paul", "last_name": "Probe", "phone": "0123 456", "circle": "Aktiv"},
        follow_redirects=False,
    )
    bad = client.post(f"{ORG}/helpers", data={"last_name": " "})
    helper = db_session.scalars(select(PlanningPerson)).one()
    listed = client.get(f"{ORG}/helpers", params={"q": "probe"})
    added = client.post(
        f"{ORG}/projects/{project.id}/requests",
        data={"person_id": str(helper.id), "status": "asked"},
        follow_redirects=False,
    )
    request = db_session.scalars(select(PlanningRequest)).one()
    quick = client.post(
        f"{ORG}/helper-requests/{request.id}/status",
        data={"status": "yes"},
        headers={"HX-Request": "true"},
    )
    page = client.get(f"{ORG}/projects/{project.id}/requests", params={"mine": "true"})
    project_page = client.get(f"{ORG}/projects/{project.id}")
    detail = client.get(f"{ORG}/helpers/{helper.id}")
    request_page = client.get(f"{ORG}/helper-requests/{request.id}")
    history = client.get(f"{ORG}/helper-requests/{request.id}/history", headers=HTMX)
    export = client.get(f"{ORG}/projects/{project.id}/requests/export", params={"format": "csv"})
    settings_page = client.get(f"{ORG}/helpers/settings")
    members_page = client.get(f"{ORG}/helpers/members")

    assert created.status_code == 303 and bad.status_code == 400
    assert listed.status_code == 200 and "0123 456" in listed.text
    assert added.status_code == 303 and quick.status_code == 200 and "Zusage" in quick.text
    assert page.status_code == 200 and "Paul Probe" in page.text
    assert (
        project_page.status_code == 200
        and f"{ORG}/projects/{project.id}/requests" in project_page.text
    )
    assert detail.status_code == 200 and "Sommerfest Beispielstadt" in detail.text
    assert request_page.status_code == 200 and history.status_code == 200
    assert export.status_code == 200 and "Paul" in export.content.decode("utf-8-sig")
    assert settings_page.status_code == 200 and members_page.status_code == 200
    db_session.refresh(request)
    assert request.status == RequestStatus.YES and request.requested_by_membership_id == editor.id


def test_import_through_the_pages(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Upload, review with preview and confirm put people into the card index."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)
    workbook = Workbook()
    workbook.active.append(["Vorname", "Nachname", "Status"])
    workbook.active.append(["Ida", "Import", "Extern"])
    buffer = io.BytesIO()
    workbook.save(buffer)

    review = client.post(
        f"{ORG}/helpers/import",
        files={"file": ("helfer.xlsx", buffer.getvalue(), "application/octet-stream")},
    )
    assert review.status_code == 200 and "Ida" in review.text
    table = review.text.split('name="table" value="', 1)[1].split('"', 1)[0]

    confirmed = client.post(
        f"{ORG}/helpers/import/confirm",
        data={
            "table": html.unescape(table),
            "map_first_name": "0",
            "map_last_name": "1",
            "map_circle": "2",
            "project_id": str(project.id),
        },
        follow_redirects=False,
    )

    assert confirmed.status_code == 303
    assert [row.name for row in people(db_session, group)] == ["Ida Import"]
    assert len(project_requests(db_session, group, project)) == 1


def test_a_large_list_reaches_the_next_step(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Its text is longer than a form field may be, packed it fits (#1384)."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    content = large_csv(["Vorname", "Nachname"], ["Ida", "Import {n}"]).encode("cp1252")
    review = client.post(f"{ORG}/helpers/import", files={"file": ("helfer.csv", content)})
    table = review.text.split('name="table" value="', 1)[1].split('"', 1)[0]

    page = client.post(
        f"{ORG}/helpers/import/check",
        data={"table": html.unescape(table), "map_first_name": "0", "map_last_name": "1"},
    )

    assert page.status_code == 200 and "Import 1" in page.text


def test_members_and_planners_without_the_right_see_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Every page answers 403 without ``organisation.helfer``; the project page shows no figures."""
    helper = person(db_session, group, "Geheim", "Gerd", phone="0999 111")
    request = add_requests(db_session, group, project, [helper.id])[0]
    db_session.commit()
    member = join(db_session, group, "Max Mitglied")
    planner = join(db_session, group, "Paula Plan")
    planner_without_helpers(db_session, group, planner)

    for membership in (member, planner):
        log_in(client, membership.user, settings)
        for url in (
            f"{ORG}/helpers",
            f"{ORG}/helpers/{helper.id}",
            f"{ORG}/helpers/settings",
            f"{ORG}/helpers/import",
            f"{ORG}/projects/{project.id}/requests",
            f"{ORG}/projects/{project.id}/requests/export",
            f"{ORG}/helper-requests/{request.id}",
        ):
            assert client.get(url).status_code == 403, url
        for url in (
            f"{ORG}/helpers",
            f"{ORG}/helpers/{helper.id}/delete",
            f"{ORG}/projects/{project.id}/requests/previous",
            f"{ORG}/helper-requests/{request.id}/status",
        ):
            assert client.post(url, data={"last_name": "X", "status": "yes"}).status_code == 403
        page = client.get(f"{ORG}/projects/{project.id}")
        assert page.status_code == 200 and "Gerd" not in page.text and "0999 111" not in page.text
        assert "/requests" not in page.text


def test_copy_form_offers_requests_only_with_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The checkbox appears for editors and brings the requests along."""
    helper = person(db_session, group, "Mit", "Mona")
    add_requests(db_session, group, project, [helper.id])
    db_session.commit()
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)

    form = client.get(f"{ORG}/projects/{project.id}/copy")
    client.post(
        f"{ORG}/projects/{project.id}/copy",
        data={"name": "Sommerfest 2028", "anchor": "2028-07-01", "take_requests": "true"},
    )
    copied = db_session.scalars(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest 2028")
    ).one()

    assert "take_requests" in form.text
    assert len(project_requests(db_session, group, copied)) == 1


def test_foreign_group_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A person or request of another group is not found from this group."""
    other = make_group(db_session, "musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    foreign = person(db_session, other, "Fremd", "Fritz")
    foreign_project = make_project(db_session, other, "Fremdes Fest")
    foreign_request = add_requests(db_session, other, foreign_project, [foreign.id])[0]
    db_session.commit()
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/helpers/{foreign.id}").status_code == 404
    assert client.get(f"{ORG}/helper-requests/{foreign_request.id}").status_code == 404
    added = client.post(
        f"{ORG}/projects/{project.id}/requests",
        data={"person_id": str(foreign.id)},
        follow_redirects=False,
    )
    assert added.status_code == 303 and added.headers["location"].endswith("/requests/add")
    assert project_requests(db_session, group, project) == []


# --- API ------------------------------------------------------------------------------------


def test_api_card_index_and_requests(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Create, filter, change and delete people and requests; history and export."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    created = client.post(
        f"{API}/helpers",
        json={"last_name": "Api", "first_name": "Anke", "phone": "0123", "circle": "Passiv"},
        headers=headers,
    )
    helper_id = created.json()["id"]
    bad = client.post(f"{API}/helpers", json={"last_name": "X", "circle": "Nein"}, headers=headers)
    listed = client.get(f"{API}/helpers", params={"circle": "Passiv"}, headers=headers)
    changed = client.patch(f"{API}/helpers/{helper_id}", json={"note": "Kuchen"}, headers=headers)
    emptied = client.patch(f"{API}/helpers/{helper_id}", json={"last_name": None}, headers=headers)
    settings_read = client.get(f"{API}/helpers/settings", headers=headers)
    settings_changed = client.patch(
        f"{API}/helpers/settings", json={"retention_years": 5}, headers=headers
    )
    asked = client.post(
        f"{API}/projects/{project.id}/requests",
        json={"person_ids": [helper_id], "status": "asked"},
        headers=headers,
    )
    request_id = asked.json()[0]["id"]
    answered = client.patch(
        f"{API}/helper-requests/{request_id}", json={"status": "yes", "shifts": 2}, headers=headers
    )
    mine = client.get(
        f"{API}/projects/{project.id}/requests", params={"mine": "true"}, headers=headers
    )
    projects = client.get(f"{API}/helpers/{helper_id}/requests", headers=headers)
    events = client.get(f"{API}/helper-requests/{request_id}/events", headers=headers)
    corrected = client.post(
        f"{API}/helper-requests/{request_id}/events", json={"note": "Nachgetragen"}, headers=headers
    )
    export = client.get(
        f"{API}/projects/{project.id}/requests/export", params={"format": "xlsx"}, headers=headers
    )
    previous = client.post(f"{API}/projects/{project.id}/requests/previous", headers=headers)
    deleted = client.delete(f"{API}/helpers/{helper_id}", headers=headers)
    after = client.get(f"{API}/helper-requests/{request_id}", headers=headers)
    removed = client.delete(f"{API}/helper-requests/{request_id}", headers=headers)

    assert created.status_code == 201 and created.json()["phone"] == "0123"
    assert bad.status_code == 422 and emptied.status_code == 422
    assert [each["name"] for each in listed.json()["items"]] == ["Anke Api"]
    assert changed.json()["note"] == "Kuchen" and changed.json()["phone"] == "0123"
    assert settings_read.json() == {"circles": list(DEFAULT_CIRCLES), "retention_years": 3}
    assert settings_changed.json()["retention_years"] == 5
    assert asked.status_code == 201 and asked.json()[0]["requested_by_name"] == "Api User"
    assert answered.json()["status"] == "yes" and answered.json()["shifts"] == 2
    assert [each["id"] for each in mine.json()] == [request_id]
    assert projects.json()["items"][0]["project_name"] == "Sommerfest Beispielstadt"
    assert events.status_code == 200 and events.json()["total"] >= 2
    assert corrected.status_code == 201
    assert export.status_code == 200 and export.content[:2] == b"PK"
    assert previous.status_code == 422
    assert deleted.status_code == 204
    assert after.json()["person_id"] is None and after.json()["name"] == "Person gelöscht"
    assert removed.status_code == 204


def test_api_from_members_and_copy_with_requests(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Members are taken over; a copy brings the requests only when asked."""
    api_member(db_session, group, Role.EDITOR)
    member = join(db_session, group, "Max Beispiel")
    headers = bearer(idp.token())

    taken = client.post(
        f"{API}/helpers/from-members",
        json={"membership_ids": [str(member.id)], "circle": "Aktiv"},
        headers=headers,
    )
    client.post(
        f"{API}/projects/{project.id}/requests",
        json={"person_ids": [taken.json()[0]["id"]]},
        headers=headers,
    )
    copied = client.post(
        f"{API}/projects/{project.id}/copy",
        json={"name": "Sommerfest 2028", "anchor": "2028-07-01", "requests": True},
        headers=headers,
    )
    new_id = copied.json()["id"]
    listed = client.get(f"{API}/projects/{new_id}/requests", headers=headers)
    previous = client.post(f"{API}/projects/{new_id}/requests/previous", headers=headers)

    assert taken.status_code == 201 and taken.json()[0]["membership_id"] == str(member.id)
    assert copied.status_code == 201
    assert [each["name"] for each in listed.json()] == ["Max Beispiel"]
    assert listed.json()[0]["previous_status"] == "open"
    assert previous.json() == {"added": 0}


def test_api_without_the_right(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Members and planners without ``organisation.helfer`` get 403, also for copied requests."""
    membership = api_member(db_session, group)
    planner_without_helpers(db_session, group, membership)
    helper = person(db_session, group, "Geheim", "Gerd")
    headers = bearer(idp.token())

    for url in (
        f"{API}/helpers",
        f"{API}/helpers/{helper.id}",
        f"{API}/helpers/settings",
        f"{API}/projects/{project.id}/requests",
    ):
        assert client.get(url, headers=headers).status_code == 403, url
    copied = client.post(
        f"{API}/projects/{project.id}/copy",
        json={"name": "Kopie", "anchor": "2028-07-01", "requests": True},
        headers=headers,
    )
    assert copied.status_code == 403
    assert uuid.UUID(str(helper.id))


def test_filter_chips_remove_one_filter_and_keep_the_mode() -> None:
    """Each applied filter becomes a chip linking to the page without it, at the results (#609)."""
    chosen = ListFilter(
        key="helper",
        action="/g/beispiel/organisation/helpers",
        search_label="Nach Name suchen",
        search_chip="Name",
        query=" Muster ",
        selects=(
            FilterSelect("status", "Antwort", (FilterOption("yes", "Zusage"),), "yes"),
            FilterSelect("circle", "Kreis", (FilterOption("Aktiv", "Aktiv"),), "Weg"),
        ),
        checks=(FilterCheck("mine", "Von mir angefragt", True), FilterCheck("x", "X", False)),
        keep={"stale": "1"},
    )
    empty = ListFilter(key="request", action="/r", search_label="s", search_chip="Name")

    chips = chosen.chips

    assert [chip.label for chip in chips] == [
        "Name: Muster",
        "Antwort: Zusage",
        "Kreis: Weg",
        "Von mir angefragt",
    ]
    assert chips[0].url == (
        "/g/beispiel/organisation/helpers?status=yes&circle=Weg&mine=true&stale=1#treffer"
    )
    assert chips[3].url.endswith("?q=Muster&status=yes&circle=Weg&stale=1#treffer")
    assert chosen.active and not empty.active and empty.chips == []
    assert empty.results_url == "/r#treffer" and empty.reset_url == "/r"
    assert chosen.reset_url == "/g/beispiel/organisation/helpers?stale=1"


def test_people_total_counts_active_archived_or_all(db_session: Session, group: Group) -> None:
    """The line "3 von 244 Personen" counts the scope without search and filters (#609)."""
    person(db_session, group, "Alpha")
    person(db_session, group, "Beta", circle="Extern")
    gone = person(db_session, group, "Gamma")
    gone.archived = True
    db_session.commit()

    assert people_total(db_session, group) == 2
    assert people_total(db_session, group, True) == 1
    assert people_total(db_session, group, None) == 3


def test_filter_form_of_the_request_list_and_card_index(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Both pages share the filter form: search, count of hits, chips and reset (#609)."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    first = person(db_session, group, "Muster", "Mia", circle="Aktiv")
    second = person(db_session, group, "Probe", "Paul", circle="Extern")
    add_requests(db_session, group, project, [first.id, second.id])
    db_session.commit()
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}/requests"

    plain = client.get(base)
    filtered = client.get(base, params={"q": "muster", "circle": "Aktiv"})
    helpers = client.get(f"{ORG}/helpers", params={"q": "probe"})
    stale = client.get(f"{ORG}/helpers", params={"stale": "1", "circle": "Extern"})

    assert plain.status_code == 200 and filtered.status_code == 200
    assert 'enterkeyhint="search"' in plain.text and "js/list-filter.js" in plain.text
    assert f'action="{base}#treffer"' in plain.text and 'id="treffer"' in plain.text
    assert "2 Personen" in plain.text and "Zurücksetzen" not in plain.text
    assert "Nach Name suchen" in plain.text and "nw-facts-compact" in plain.text
    text = html.unescape(filtered.text)
    assert "Mia Muster" in text and "Paul Probe" not in text
    assert "1 von 2 Personen" in text and "Name: muster" in text and "Kreis: Aktiv" in text
    assert f'href="{base}?circle=Aktiv#treffer"' in text
    assert f'href="{base}?q=muster#treffer"' in text and f'href="{base}">' in text
    assert helpers.status_code == 200 and "1 von 2 Personen" in helpers.text
    assert "Nach Name, Zuordnung oder Telefon suchen" in helpers.text
    stale_text = html.unescape(stale.text)
    assert stale.status_code == 200 and 'name="stale" value="1"' in stale.text
    assert f'href="{ORG}/helpers?stale=1#treffer"' in stale_text
    # "Zurücksetzen" keeps the deletion suggestions, which count against all suggestions
    assert f'href="{ORG}/helpers?stale=1">' in stale_text and "0 von 0 Personen" in stale_text
