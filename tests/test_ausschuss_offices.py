# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the offices of the committee (#753): catalogue, terms, elections due, hints, chronicle.

Rights (read with ``ausschuss.lesen``, maintain with ``ausschuss.vorlagen``), the usual offices
(idempotent, in both languages), the end of a term suggested from the term of the office, the
elections due (limits, by-elections, acting seats, vacancies), the three switchable hints, the
chronicle with ended seats and one vote per person in the list of a new meeting. Groups, names and
dates are invented.
"""

from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.i18n import reset_language, set_language
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeOffice,
    CommitteeSeat,
    Group,
    GroupRole,
    Membership,
    OfficeAppointment,
    Role,
    RolePermission,
    SeatKind,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.meetings import MeetingValues, plan_meeting
from tutti.modules.ausschuss.offices import (
    DEFAULT_OFFICES,
    CutoffSource,
    DueReason,
    OfficeSettings,
    OfficeValues,
    _flush_unique,
    create_default_offices,
    create_office,
    delete_office,
    elections_due,
    office_hints,
    office_history,
    store_office_settings,
    update_office,
)
from tutti.modules.ausschuss.seats import (
    SeatValues,
    add_years,
    create_seat,
    end_seat,
    seats_of,
    suggested_until,
)

BASE = "/api/v1/g/beispiel/committee"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes the API user a member with the role Ausschuss (every right of the module).

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token())


@pytest.fixture
def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a second API user a member who may only read the committee.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-reader")
    role = GroupRole(group_id=group.id, name="Nur lesen")
    role.permissions = [RolePermission(permission="ausschuss.lesen")]
    db_session.add(role)
    membership.roles = [role]
    db_session.commit()
    return bearer(idp.token(sub="sub-reader", email="reader@example.org"))


def member(db: Session, group: Group, name: str) -> Membership:
    """Adds a member without a role of the committee.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), Role.MEMBER)


def seat_for(
    db: Session,
    group: Group,
    who: Membership | str,
    office: CommitteeOffice | None,
    **values: object,
) -> CommitteeSeat:
    """Creates a seat of a member or a name at an office.

    :param db: Database session.
    :param group: The group.
    :param who: A member or a free-text name.
    :param office: The office, or none.
    :param values: Further ``SeatValues`` fields.
    :return: The seat.
    """
    person = Person(name=who) if isinstance(who, str) else Person(membership_id=who.id)
    seat = create_seat(
        db,
        group,
        SeatValues(person, office_id=office.id if office else None, **values),  # type: ignore[arg-type]
    )
    db.commit()
    return seat


def office(db: Session, group: Group, name: str, **values: object) -> CommitteeOffice:
    """Creates an office.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the office.
    :param values: Further ``OfficeValues`` fields.
    :return: The office.
    """
    created = create_office(db, group, OfficeValues(name, **values))  # type: ignore[arg-type]
    db.commit()
    return created


# --- Rights ---------------------------------------------------------------------------------


def test_reader_reads_but_cannot_change(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Every GET answers 200, every change 403."""
    kassier = office(db_session, group, "Kassier")

    for path in ("offices", "offices/history", "offices/hints", "elections-due", "office-settings"):
        assert client.get(f"{BASE}/{path}", headers=reader).status_code == 200
    changes = [
        ("post", "offices", {"name": "Neu"}),
        ("post", "offices/defaults", None),
        ("patch", f"offices/{kassier.id}", {"name": "Neu"}),
        ("delete", f"offices/{kassier.id}", None),
        ("put", "office-settings", {"hint_many_offices": False}),
    ]
    for method, path, body in changes:
        response = client.request(method, f"{BASE}/{path}", headers=reader, json=body)
        assert response.status_code == 403, (method, path)
    assert len(client.get(f"{BASE}/offices", headers=reader).json()) == 1


def test_office_of_another_group_is_not_found(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Changing or deleting an office of another group answers 404."""
    other = make_group(db_session, "fremd")
    foreign = office(db_session, other, "Fremdes Amt")

    patch = client.patch(f"{BASE}/offices/{foreign.id}", headers=maintainer, json={"name": "X"})
    delete = client.delete(f"{BASE}/offices/{foreign.id}", headers=maintainer)

    assert (patch.status_code, delete.status_code) == (404, 404)
    assert client.get(f"{BASE}/offices", headers=maintainer).json() == []


def test_a_seat_cannot_name_an_office_of_another_group(db_session: Session, group: Group) -> None:
    """A seat refuses an office that belongs to another group."""
    foreign = office(db_session, make_group(db_session, "fremd"), "Fremdes Amt")

    with pytest.raises(CommitteeError):
        seat_for(db_session, group, "Toni", foreign)


# --- Catalogue ------------------------------------------------------------------------------


def test_office_api_life_cycle_and_errors(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Create, change, delete; wrong values and a taken name answer 422."""
    created = client.post(
        f"{BASE}/offices",
        headers=maintainer,
        json={"name": "Beisitzer", "seats_min": 0, "seats_max": 4, "bylaw_ref": "§ 8 Abs. 2"},
    )
    assert created.status_code == 201
    path = f"{BASE}/offices/{created.json()['id']}"
    assert created.json()["appointment"] == "elected"
    assert created.json()["term_years"] == 2

    changed = client.patch(
        path, headers=maintainer, json={"term_years": 3, "appointment": "appointed"}
    )
    assert (changed.json()["term_years"], changed.json()["appointment"]) == (3, "appointed")
    assert changed.json()["seats_max"] == 4
    cleared = client.patch(path, headers=maintainer, json={"bylaw_ref": None})
    assert cleared.json()["bylaw_ref"] is None

    taken = client.post(f"{BASE}/offices", headers=maintainer, json={"name": "BEISITZER"})
    wrong_range = client.patch(path, headers=maintainer, json={"seats_max": 0, "seats_min": 2})
    assert (taken.status_code, wrong_range.status_code) == (409, 422)

    assert client.delete(path, headers=maintainer).status_code == 204
    assert client.get(f"{BASE}/offices", headers=maintainer).json() == []


def test_defaults_are_idempotent_and_add_only_what_is_missing(
    db_session: Session, group: Group
) -> None:
    """The second call adds nothing; an existing office is not doubled."""
    office(db_session, group, "kassier")

    first = create_default_offices(db_session, group)
    second = create_default_offices(db_session, group)

    assert len(first) == len(DEFAULT_OFFICES) - 1
    assert second == []
    by_name = {each.name: each for each in first}
    assert by_name["1. Vorsitz"].is_chair
    assert by_name["Beisitzer"].seats_max == 4
    assert not by_name["Kassenprüfer"].in_committee
    assert by_name["Dirigent"].appointment == OfficeAppointment.APPOINTED


def test_defaults_in_english_do_not_double_the_german_ones(
    db_session: Session, group: Group
) -> None:
    """Pressing the button in the other language finds the offices again."""
    create_default_offices(db_session, group)

    token = set_language("en")
    try:
        again = create_default_offices(db_session, group)
    finally:
        reset_language(token)

    assert again == []


def test_defaults_api(client: TestClient, group: Group, maintainer: dict[str, str]) -> None:
    """The route adds the offices once and then answers an empty list."""
    first = client.post(f"{BASE}/offices/defaults", headers=maintainer)
    second = client.post(f"{BASE}/offices/defaults", headers=maintainer)

    assert len(first.json()) == len(DEFAULT_OFFICES)
    assert second.json() == []


def test_renaming_an_office_renames_the_function_of_its_seats(
    db_session: Session, group: Group
) -> None:
    """A seat that carries the name of its office follows a rename; a typed function stays."""
    kassier = office(db_session, group, "Kassier")
    follows = seat_for(db_session, group, "Anna", kassier)
    typed = seat_for(db_session, group, "Berta", kassier, function="Kassenwart")

    update_office(db_session, group, kassier, OfficeValues("Kassenführung"))

    assert follows.function == "Kassenführung"
    assert typed.function == "Kassenwart"


def test_deleting_an_office_keeps_its_name_in_the_chronicle(
    db_session: Session, group: Group
) -> None:
    """The seats stay without office but with the name as function."""
    kassier = office(db_session, group, "Kassier")
    seat = seat_for(db_session, group, "Anna", kassier, active_from=date(2020, 1, 1))

    delete_office(db_session, kassier)
    db_session.commit()

    assert seat.office_id is None
    assert [entry.office_name for entry in office_history(db_session, group)] == ["Kassier"]


def test_office_names_are_unique_even_when_the_check_is_bypassed(
    db_session: Session, group: Group
) -> None:
    """The index settles a race: a second name that differs only in case becomes a field error."""
    office(db_session, group, "Kassier")
    db_session.add(CommitteeOffice(group_id=group.id, name="KASSIER", position=9))

    with pytest.raises(CommitteeError) as error:
        _flush_unique(db_session)

    assert error.value.field == "name"


def test_changing_the_offices_of_a_group_takes_a_lock_on_that_group(
    db_session: Session, group: Group
) -> None:
    """Creating, changing and adding the usual offices serialize per group (advisory lock)."""
    count = text(
        "SELECT count(*) FROM pg_locks"
        " WHERE locktype = 'advisory' AND granted AND pid = pg_backend_pid()"
    )

    before = db_session.execute(count).scalar_one()
    kassier = office(db_session, group, "Kassier")
    after_create = db_session.execute(count).scalar_one()

    assert after_create > before
    update_office(db_session, group, kassier, OfficeValues("Kassier", seats_max=2))
    create_default_offices(db_session, group)
    assert [row.name for row in db_session.scalars(select(CommitteeOffice))].count("Kassier") == 1


# --- Terms ----------------------------------------------------------------------------------


def test_end_of_term_is_suggested_from_the_term_of_the_office(
    db_session: Session, group: Group
) -> None:
    """Elected and appointed seats get the term; by-elections and typed ends do not."""
    kassier = office(db_session, group, "Kassier", term_years=3)

    elected = seat_for(db_session, group, "Anna", kassier, elected_on=date(2025, 3, 10))
    by_election = seat_for(
        db_session, group, "Berta", kassier, elected_on=date(2025, 3, 10), kind=SeatKind.BY_ELECTION
    )
    typed = seat_for(
        db_session,
        group,
        "Carla",
        kassier,
        elected_on=date(2025, 3, 10),
        elected_until=date(2026, 1, 1),
    )

    assert elected.elected_until == date(2028, 3, 10)
    assert by_election.elected_until is None
    assert typed.elected_until == date(2026, 1, 1)
    assert add_years(date(2024, 2, 29), 1) == date(2025, 2, 28)


def test_a_term_beyond_the_year_9999_is_not_suggested(db_session: Session, group: Group) -> None:
    """An election on the last day of the calendar saves without a suggestion instead of failing.

    A new one is refused since #1183, an import may still bring it along.
    """
    kassier = office(db_session, group, "Kassier", term_years=2)

    with any_day():
        seat = seat_for(db_session, group, "Anna", kassier, elected_on=date(9999, 12, 31))

    assert seat.elected_until is None
    assert suggested_until(date(9999, 1, 1), 1) is None
    assert suggested_until(date(9998, 1, 1), 1) == date(9999, 1, 1)


def test_term_must_not_end_before_the_election(db_session: Session, group: Group) -> None:
    """A term that ends before the election day is refused."""
    with pytest.raises(CommitteeError):
        seat_for(
            db_session,
            group,
            "Anna",
            None,
            elected_on=date(2026, 3, 10),
            elected_until=date(2026, 3, 9),
        )


def test_seat_api_carries_office_and_term(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The seat routes take and return office, kind and term."""
    kassier = office(db_session, group, "Kassier")

    created = client.post(
        f"{BASE}/seats",
        headers=maintainer,
        json={"name": "Anna", "office_id": str(kassier.id), "elected_on": "2025-03-10"},
    ).json()

    assert created["office_id"] == str(kassier.id)
    assert created["function"] == "Kassier"
    assert (created["kind"], created["elected_until"]) == ("elected", "2027-03-10")
    patched = client.patch(
        f"{BASE}/seats/{created['id']}", headers=maintainer, json={"kind": "acting"}
    ).json()
    assert (patched["kind"], patched["elected_until"]) == ("acting", "2027-03-10")


def test_patching_only_the_office_moves_a_function_that_carried_its_name(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The function follows the new office unless it was typed or sent."""
    kassier = office(db_session, group, "Kassier")
    schrift = office(db_session, group, "Schriftführung")
    follows = seat_for(db_session, group, "Anna", kassier)
    typed = seat_for(db_session, group, "Berta", kassier, function="Kassenwart")
    sent = seat_for(db_session, group, "Carla", kassier)

    moved = client.patch(
        f"{BASE}/seats/{follows.id}", headers=maintainer, json={"office_id": str(schrift.id)}
    ).json()
    kept = client.patch(
        f"{BASE}/seats/{typed.id}", headers=maintainer, json={"office_id": str(schrift.id)}
    ).json()
    explicit = client.patch(
        f"{BASE}/seats/{sent.id}",
        headers=maintainer,
        json={"office_id": str(schrift.id), "function": "Protokoll"},
    ).json()

    assert (moved["office_id"], moved["function"]) == (str(schrift.id), "Schriftführung")
    assert kept["function"] == "Kassenwart"
    assert explicit["function"] == "Protokoll"


# --- Elections due --------------------------------------------------------------------------


def test_elections_due_limits(db_session: Session, group: Group) -> None:
    """A term ending on the cut-off is due, a day later is not; ended seats never."""
    kassier = office(db_session, group, "Kassier", seats_max=5)
    on_day = seat_for(db_session, group, "Anna", kassier, elected_until=date(2027, 3, 20))
    seat_for(db_session, group, "Berta", kassier, elected_until=date(2027, 3, 21))
    seat_for(db_session, group, "Carla", kassier)
    gone = seat_for(db_session, group, "Dora", kassier, elected_until=date(2027, 1, 1))
    end_seat(db_session, group, gone, date(2020, 1, 1))
    db_session.commit()

    due = elections_due(db_session, group, date(2027, 3, 20))

    assert [each.seat.id for each in due.seats] == [on_day.id]
    assert due.seats[0].reason == DueReason.TERM_ENDS
    assert (due.cutoff, due.source) == (date(2027, 3, 20), CutoffSource.GIVEN)


def test_by_elections_and_acting_seats_are_always_due(db_session: Session, group: Group) -> None:
    """They hold until the next meeting, whatever date they carry."""
    kassier = office(db_session, group, "Kassier", seats_max=3)
    by_election = seat_for(
        db_session,
        group,
        "Anna",
        kassier,
        kind=SeatKind.BY_ELECTION,
        elected_until=date(2099, 1, 1),
    )
    acting = seat_for(db_session, group, "Berta", kassier, kind=SeatKind.ACTING)

    due = elections_due(db_session, group, date(2027, 1, 1))

    assert {each.seat.id: each.reason for each in due.seats} == {
        by_election.id: DueReason.BY_ELECTION,
        acting.id: DueReason.ACTING,
    }


def test_overdue_terms_are_marked(db_session: Session, group: Group) -> None:
    """A term that ended in the past while the person still sits is overdue."""
    kassier = office(db_session, group, "Kassier", seats_max=2)
    seat_for(db_session, group, "Anna", kassier, elected_until=date(2020, 1, 1))
    seat_for(db_session, group, "Berta", kassier, elected_until=date(2099, 1, 1))

    due = elections_due(db_session, group, date(2100, 1, 1))

    assert sorted(each.overdue for each in due.seats) == [False, True]


def test_vacancies_count_places_below_the_minimum(db_session: Session, group: Group) -> None:
    """An office below its minimum lists the missing places; a full one does not."""
    pruefer = office(db_session, group, "Kassenprüfer", seats_min=2, seats_max=2)
    office(db_session, group, "Kassier")
    schrift = office(db_session, group, "Schriftführung")
    seat_for(db_session, group, "Anna", pruefer)
    seat_for(db_session, group, "Berta", schrift)
    office(db_session, group, "Beisitzer", seats_min=0, seats_max=4)

    due = elections_due(db_session, group, date(2027, 1, 1))

    assert {(each.office.name, each.held, each.missing) for each in due.vacancies} == {
        ("Kassenprüfer", 1, 1),
        ("Kassier", 0, 1),
    }


def test_vacancies_are_those_of_the_day_of_the_meeting(db_session: Session, group: Group) -> None:
    """Who starts before the meeting fills the place; a seat that is due is not free as well."""
    start = today() + timedelta(days=30)
    kassier = office(db_session, group, "Kassier")
    schrift = office(db_session, group, "Schriftführung")
    vorsitz = office(db_session, group, "Vorsitz")
    seat_for(db_session, group, "Anna", kassier, active_from=start)
    seat_for(db_session, group, "Berta", schrift, active_to=start)
    seat_for(db_session, group, "Clara", vorsitz, active_to=start, elected_until=start)

    before = elections_due(db_session, group, today())
    after = elections_due(db_session, group, start + timedelta(days=1))

    assert [each.office.name for each in before.vacancies] == ["Kassier"]
    assert [each.office.name for each in after.vacancies] == ["Schriftführung"]
    assert [each.office.name for each in after.seats if each.office] == ["Vorsitz"]


def test_cutoff_comes_from_the_query_then_the_setting_then_a_year(
    db_session: Session, group: Group
) -> None:
    """The three sources of the cut-off day, in that order."""
    default = elections_due(db_session, group)
    store_office_settings(db_session, group, OfficeSettings(next_assembly_on=date(2027, 3, 20)))
    configured = elections_due(db_session, group)
    given = elections_due(db_session, group, date(2027, 5, 1))

    assert (default.source, default.cutoff) == (CutoffSource.DEFAULT, add_years(today(), 1))
    assert (configured.source, configured.cutoff) == (CutoffSource.SETTING, date(2027, 3, 20))
    assert (given.source, given.cutoff) == (CutoffSource.GIVEN, date(2027, 5, 1))


def test_elections_due_api_and_settings(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The route answers with the stored cut-off and takes ``cutoff`` over it."""
    kassier = office(db_session, group, "Kassier")
    seat_for(db_session, group, "Anna", kassier, elected_until=date(2027, 3, 1))

    put = client.put(
        f"{BASE}/office-settings", headers=maintainer, json={"next_assembly_on": "2027-03-20"}
    )
    assert put.json()["next_assembly_on"] == "2027-03-20"
    assert client.get(f"{BASE}/office-settings", headers=maintainer).json() == put.json()

    stored = client.get(f"{BASE}/elections-due", headers=maintainer).json()
    earlier = client.get(f"{BASE}/elections-due?cutoff=2027-02-01", headers=maintainer).json()

    assert (stored["cutoff"], stored["source"], len(stored["seats"])) == (
        "2027-03-20",
        "setting",
        1,
    )
    assert stored["seats"][0]["office_name"] == "Kassier"
    assert (earlier["source"], earlier["seats"]) == ("given", [])


def test_appointed_offices_are_listed_apart_from_the_elections(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Seats and vacancies of an appointed office carry ``appointed`` and split from the rest."""
    kassier = office(db_session, group, "Kassier")
    dirigent = office(db_session, group, "Dirigent", appointment=OfficeAppointment.APPOINTED)
    office(db_session, group, "Jugendleitung", appointment=OfficeAppointment.APPOINTED)
    seat_for(db_session, group, "Anna", kassier, elected_until=date(2027, 3, 1))
    seat_for(db_session, group, "Berta", dirigent, elected_until=date(2027, 3, 1))
    seat_for(db_session, group, "Carla", None, kind=SeatKind.ACTING)

    due = elections_due(db_session, group, date(2027, 3, 20))
    body = client.get(f"{BASE}/elections-due?cutoff=2027-03-20", headers=maintainer).json()

    assert {each.seat.name for each in due.assembly_seats} == {"Anna", "Carla"}
    assert [each.seat.name for each in due.committee_seats] == ["Berta"]
    assert [each.office.name for each in due.committee_vacancies] == ["Jugendleitung"]
    assert due.assembly_vacancies == []
    assert {each["person"]: each["appointed"] for each in body["seats"]} == {
        "Anna": False,
        "Berta": True,
        "Carla": False,
    }
    assert [(each["office_name"], each["appointed"]) for each in body["vacancies"]] == [
        ("Jugendleitung", True)
    ]


def test_hint_for_an_office_with_more_people_than_places(db_session: Session, group: Group) -> None:
    """Two people at an office of one place give the hint; an ended seat does not count."""
    kassier = office(db_session, group, "Kassier")
    seat_for(db_session, group, "Anna", kassier)
    assert "overstaffed" not in codes(db_session, group)

    seat_for(db_session, group, "Berta", kassier)
    gone = seat_for(db_session, group, "Carla", kassier)
    end_seat(db_session, group, gone, date(2020, 1, 1))
    db_session.commit()

    hint = next(each for each in office_hints(db_session, group) if each.code == "overstaffed")
    assert hint.people == ["Kassier"]


# --- Hints ----------------------------------------------------------------------------------


def codes(db: Session, group: Group) -> set[str]:
    """Lists the codes of the hints.

    :param db: Database session.
    :param group: The group.
    :return: The codes.
    """
    return {hint.code for hint in office_hints(db, group)}


def test_hint_for_more_than_two_offices_and_its_switch(db_session: Session, group: Group) -> None:
    """Three offices in one person give the hint until it is switched off."""
    offices = [office(db_session, group, name) for name in ("A", "B", "C")]
    for each in offices:
        seat_for(db_session, group, "Anna", each)

    hints = office_hints(db_session, group)
    assert [(hint.code, hint.people) for hint in hints if hint.code == "many_offices"] == [
        ("many_offices", ["Anna"])
    ]
    store_office_settings(db_session, group, OfficeSettings(hint_many_offices=False))
    assert "many_offices" not in codes(db_session, group)


def test_two_offices_in_one_person_give_no_hint(db_session: Session, group: Group) -> None:
    """Two offices are fine."""
    for name in ("A", "B"):
        seat_for(db_session, group, "Anna", office(db_session, group, name))

    assert "many_offices" not in codes(db_session, group)


def test_hint_for_chair_offices_with_fewer_than_two_people(
    db_session: Session, group: Group
) -> None:
    """Two chair offices held by one person give the hint; two people do not; no chair, none."""
    assert "chair_staffing" not in codes(db_session, group)
    first = office(db_session, group, "1. Vorsitz", is_chair=True)
    second = office(db_session, group, "2. Vorsitz", is_chair=True)
    seat_for(db_session, group, "Anna", first)
    seat_for(db_session, group, "Anna", second)
    assert "chair_staffing" in codes(db_session, group)

    seat_for(db_session, group, "Berta", second)
    assert "chair_staffing" not in codes(db_session, group)

    store_office_settings(db_session, group, OfficeSettings(hint_chair_staffing=False))
    db_session.query(CommitteeSeat).filter(CommitteeSeat.name == "Berta").delete()
    assert "chair_staffing" not in codes(db_session, group)


def test_hint_for_an_auditor_who_sits_on_the_committee(db_session: Session, group: Group) -> None:
    """Somebody in an office outside the committee and one inside gets the hint; it can be off."""
    pruefer = office(db_session, group, "Kassenprüfer", in_committee=False)
    kassier = office(db_session, group, "Kassier")
    seat_for(db_session, group, "Anna", pruefer)
    seat_for(db_session, group, "Berta", kassier)
    assert "auditor_in_committee" not in codes(db_session, group)

    seat_for(db_session, group, "Berta", pruefer)
    assert "auditor_in_committee" in codes(db_session, group)

    store_office_settings(db_session, group, OfficeSettings(hint_auditor_in_committee=False))
    assert "auditor_in_committee" not in codes(db_session, group)


def test_hint_names_members_without_the_right_to_read(db_session: Session, group: Group) -> None:
    """An office grants no right: a member without the right to read is named, an auditor not."""
    kassier = office(db_session, group, "Kassier")
    pruefer = office(db_session, group, "Kassenprüfer", in_committee=False)
    seat_for(db_session, group, member(db_session, group, "Anna Beispiel"), kassier)
    seat_for(db_session, group, member(db_session, group, "Berta Muster"), pruefer)

    hints = {hint.code: hint for hint in office_hints(db_session, group)}

    assert hints["no_read"].people == ["Anna Beispiel"]
    assert "no_read" not in {
        hint.code for hint in office_hints(db_session, group, with_roles=False)
    }


def test_hint_names_people_whose_seat_has_no_office(db_session: Session, group: Group) -> None:
    """With offices a seat without one does not count for the committee, so it is named (#1453)."""
    anna = member(db_session, group, "Anna Beispiel")
    seat_for(db_session, group, anna, None)
    old = seat_for(db_session, group, "Damals Dabei", None)
    old.active_to = today() - timedelta(days=1)
    later = seat_for(db_session, group, "Bald Dabei", None)
    later.active_from = today() + timedelta(days=30)
    # Without offices every seat counts
    assert "no_office" not in codes(db_session, group)
    assert "no_read" in codes(db_session, group)

    kassier = office(db_session, group, "Kassier")
    both = member(db_session, group, "Berta Muster")
    seat_for(db_session, group, both, kassier)
    seat_for(db_session, group, both, None)
    hints = {hint.code: hint for hint in office_hints(db_session, group)}

    assert hints["no_office"].people == ["Anna Beispiel", "Bald Dabei"]
    # Who does not count for the committee is not missed as a reader either
    assert hints["no_read"].people == ["Berta Muster"]

    # An office from next month on does not help today, and a deleted one leaves its seat behind
    new = seat_for(db_session, group, anna, kassier)
    new.active_from = today() + timedelta(days=30)
    schrift = office(db_session, group, "Schriftführung")
    seat_for(db_session, group, "Clara Beispiel", schrift)
    delete_office(db_session, schrift)
    hints = {hint.code: hint for hint in office_hints(db_session, group)}
    assert hints["no_office"].people == ["Anna Beispiel", "Bald Dabei", "Clara Beispiel"]
    new.active_from = None
    hints = {hint.code: hint for hint in office_hints(db_session, group)}
    assert hints["no_office"].people == ["Bald Dabei", "Clara Beispiel"]


def test_hints_api_hides_the_role_hint_from_readers(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    reader: dict[str, str],
) -> None:
    """Only a caller who maintains the line-up learns who lacks a role."""
    kassier = office(db_session, group, "Kassier")
    seat_for(db_session, group, member(db_session, group, "Anna Beispiel"), kassier)

    seen_by_maintainer = client.get(f"{BASE}/offices/hints", headers=maintainer).json()
    seen_by_reader = client.get(f"{BASE}/offices/hints", headers=reader).json()

    assert [hint["code"] for hint in seen_by_maintainer] == ["no_read"]
    assert seen_by_reader == []


# --- Chronicle ------------------------------------------------------------------------------


def test_chronicle_lists_ended_seats_in_order(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Who held which office when, the predecessor first; filters by office and member."""
    kassier = office(db_session, group, "Kassier")
    schrift = office(db_session, group, "Schriftführung")
    anna = member(db_session, group, "Anna Beispiel")
    old = seat_for(db_session, group, "Berta Muster", kassier, elected_on=date(2020, 3, 1))
    end_seat(db_session, group, old, date(2023, 3, 1))
    seat_for(db_session, group, anna, kassier, elected_on=date(2023, 3, 2))
    seat_for(db_session, group, anna, schrift, elected_on=date(2021, 1, 1))
    db_session.commit()

    entries = office_history(db_session, group, office_id=kassier.id)

    assert [(each.person, each.office_name, each.ends_on) for each in entries] == [
        ("Berta Muster", "Kassier", date(2023, 3, 1)),
        ("Anna Beispiel", "Kassier", None),
    ]
    by_member = client.get(
        f"{BASE}/offices/history?membership_id={anna.id}", headers=maintainer
    ).json()["items"]
    assert [(row["office_name"], row["current"]) for row in by_member] == [
        ("Schriftführung", True),
        ("Kassier", True),
    ]
    everything = client.get(f"{BASE}/offices/history", headers=maintainer).json()["items"]
    assert [row["person"] for row in everything][:1] == ["Berta Muster"]


# --- One vote per person --------------------------------------------------------------------


def test_a_person_with_two_offices_is_listed_once_in_a_new_meeting(
    db_session: Session, group: Group
) -> None:
    """A member and a name, each with two offices, appear once in the attendance of a meeting."""
    kassier = office(db_session, group, "Kassier")
    schrift = office(db_session, group, "Schriftführung")
    anna = member(db_session, group, "Anna Beispiel")
    for who in (anna, "Berta Muster"):
        seat_for(db_session, group, who, kassier)
        seat_for(db_session, group, who, schrift)

    meeting = plan_meeting(db_session, group, MeetingValues(title="Sitzung", day=date(2027, 5, 12)))
    db_session.commit()

    entries = db_session.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    ).all()
    assert len(entries) == 2
    assert {entry.status for entry in entries} == {AttendanceStatus.EXPECTED}


def test_a_seat_that_starts_later_does_not_fill_the_office_yet(
    db_session: Session, group: Group
) -> None:
    """Elected in November for January: until then the office is not doubly held (#1088)."""
    chair = office(db_session, group, "Vorsitz", seats_min=1, seats_max=1)
    new_year = today() + timedelta(days=30)
    old = seat_for(db_session, group, member(db_session, group, "Anna"), chair)
    old.active_to = new_year - timedelta(days=1)
    new = seat_for(db_session, group, member(db_session, group, "Ben"), chair)
    new.active_from = new_year
    db_session.commit()

    assert "overstaffed" not in codes(db_session, group)
    assert [seat.id for seat in seats_of(db_session, group, on=today())] == [old.id]
    assert [seat.id for seat in seats_of(db_session, group, on=new_year)] == [new.id]
    # The setup page still lists both, the new one can be edited before it starts
    assert len(seats_of(db_session, group, current_only=True)) == 2
