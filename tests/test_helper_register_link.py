# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the link between the helper card index and the member register (#721).

Covers the data a linked helper shows (name, phone and email come from the register, phone and
email only when the entry shares them with the club), switching the module off (stored values
show again, the link stays), taking register people over, matches by name, linking and
unlinking, people of another club (rejected), the web pages, the API and the rights. All people
are invented, no test calls ``today()`` at import time.
"""

import uuid
from datetime import date, time, timedelta
from itertools import count

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    ContactKind,
    Group,
    PlanningPerson,
    RegisterContact,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    Sharing,
    ShiftDayKind,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.register import default_meaning
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
    entries_of,
    pledges,
)
from tutti.modules.organisation.helpers import (
    PersonValues,
    add_register_people,
    create_person,
    people,
)
from tutti.modules.organisation.info_sheets import sheet_set
from tutti.modules.organisation.register_link import candidates, link, suggestions
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_shift,
    person_names,
    shift_plan,
)

API = "/api/v1/g/beispiel/organisation"
ORG = "/g/beispiel/organisation"

# Makes names unique. Random text would now and then hold just what a test looks for on a page.
NUMBERS = count(1)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with Organisation and Mitgliederverwaltung on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    switch_modules(db_session, created, {"organisation", "mitglieder"})
    db_session.commit()
    return created


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: The app.
    :param settings: Settings of the test.
    :return: The provider.
    """
    provider = FakeIdp()
    use_fake_idp(app, settings, provider)
    return provider


def register_person(
    db: Session, group: Group, first: str, last: str, *contacts: tuple[ContactKind, str, Sharing]
) -> RegisterPerson:
    """Stores a register person of the club with contacts.

    :param db: Database session.
    :param group: A group of the club.
    :param first: First name.
    :param last: Last name.
    :param contacts: Kind, value and sharing of each contact.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id,
        member_number=f"{last}-{next(NUMBERS)}",
        first_name=first,
        last_name=last,
    )
    db.add(found)
    db.flush()
    for position, (kind, value, sharing) in enumerate(contacts):
        db.add(
            RegisterContact(
                person_id=found.id, kind=kind, value=value, sharing=sharing, position=position
            )
        )
    db.commit()
    return found


def test_a_linked_helper_shows_the_register_and_only_shared_contacts(
    db_session: Session, group: Group
) -> None:
    """Name from the register; the private mobile stays out, the shared landline shows."""
    found = register_person(
        db_session,
        group,
        "Anna",
        "Beispiel",
        (ContactKind.MOBILE, "0170 1234567", Sharing.INTERN),
        (ContactKind.PHONE, "07000 123456", Sharing.CLUB),
        (ContactKind.EMAIL, "anna@example.org", Sharing.INTERN),
    )

    created = add_register_people(db_session, group, [found.id, found.id], "Aktiv")
    db_session.commit()
    found.last_name = "Muster"
    db_session.commit()
    row = people(db_session, group)[0]

    assert len(created) == 1 and created[0].register_person_id == found.id
    assert row.name == "Anna Muster" and row.phone == "07000 123456" and row.email is None
    assert candidates(db_session, group) == []


def test_without_the_module_the_stored_values_show_and_the_link_stays(
    db_session: Session, group: Group
) -> None:
    """Switching the module off brings back the stored copy, switching it on the register."""
    found = register_person(
        db_session, group, "Anna", "Beispiel", (ContactKind.PHONE, "07000 1", Sharing.CLUB)
    )
    helper = create_person(
        db_session, group, PersonValues(last_name="Alt", first_name="Anna", phone="07000 9")
    )
    link(db_session, group, helper, found.id)
    db_session.commit()
    assert people(db_session, group)[0].phone == "07000 1"

    switch_modules(db_session, group, {"organisation"})
    db_session.commit()
    row = people(db_session, group)[0]

    assert row.name == "Anna Alt" and row.phone == "07000 9"
    assert helper.register_person_id == found.id
    assert candidates(db_session, group) == []
    with pytest.raises(PlanningError):
        add_register_people(db_session, group, [found.id], None)


def test_matches_by_name_link_and_unlink_and_foreign_people(
    db_session: Session, group: Group
) -> None:
    """A unique name match is suggested; people of another club are refused."""
    anna = register_person(db_session, group, "Anna", "Beispiel")
    register_person(db_session, group, "Bernd", "Doppelt")
    register_person(db_session, group, "Bernd", "Doppelt")
    helper = create_person(db_session, group, PersonValues(last_name="Beispiel", first_name="anna"))
    create_person(db_session, group, PersonValues(last_name="Doppelt", first_name="Bernd"))
    other = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    switch_modules(db_session, other, {"mitglieder"})
    stranger = register_person(db_session, other, "Fremd", "Person")
    db_session.commit()

    assert [(each.id, key) for each, key, _ in suggestions(db_session, group)] == [
        (helper.id, anna.id)
    ]
    with pytest.raises(PlanningError):
        link(db_session, group, helper, stranger.id)
    with pytest.raises(PlanningError):
        add_register_people(db_session, group, [stranger.id], None)
    link(db_session, group, helper, anna.id)
    second = create_person(db_session, group, PersonValues(last_name="Zweit"))
    with pytest.raises(PlanningError):
        link(db_session, group, second, anna.id)
    member_helper = create_person(db_session, group, PersonValues(last_name="Mitglied"))
    member_helper.membership_id = uuid.uuid4()
    with pytest.raises(PlanningError):
        link(db_session, group, member_helper, anna.id)
    member_helper.membership_id = None
    link(db_session, group, helper, None)
    db_session.commit()

    assert helper.register_person_id is None


def test_pages_link_and_take_over(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The page lists matches and people; posting takes over and links; the module off is 404."""
    anna = register_person(db_session, group, "Anna", "Beispiel")
    ben = register_person(db_session, group, "Ben", "Muster")
    helper = create_person(db_session, group, PersonValues(last_name="Beispiel", first_name="Anna"))
    db_session.commit()
    keeper = add_member(db_session, group, make_user(db_session, "Orga"), Role.EDITOR)
    log_in(client, keeper.user, settings)

    page = client.get(f"{ORG}/helpers/register")
    done = client.post(
        f"{ORG}/helpers/register",
        data={"register_id": str(ben.id), "match": f"{helper.id}:{anna.id}", "circle": "Aktiv"},
        follow_redirects=False,
    )
    db_session.expire_all()
    detail = client.get(f"{ORG}/helpers/{helper.id}")
    unlinked = client.post(
        f"{ORG}/helpers/{helper.id}/register",
        data={"register_person_id": ""},
        follow_redirects=False,
    )
    db_session.expire_all()

    assert page.status_code == 200 and "Anna Beispiel" in page.text and "Ben Muster" in page.text
    assert done.status_code == 303 and detail.status_code == 200
    assert "Mitgliederkartei" in detail.text
    assert unlinked.status_code == 303 and helper.register_person_id is None
    assert db_session.query(PlanningPerson).filter_by(register_person_id=ben.id).count() == 1
    switch_modules(db_session, group, {"organisation"})
    db_session.commit()
    assert client.get(f"{ORG}/helpers/register").status_code == 404


def test_api_reads_the_card_index_once_for_all_taken_over(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """The latest help is read once, not per person; the order sent stays (#1058)."""
    api_member(db_session, group, Role.EDITOR)
    names = ["Zoe", "Anna", "Ben"]
    ids = [str(register_person(db_session, group, name, "Muster").id) for name in names]
    engine = db_session.get_bind()
    seen: list[str] = []

    def before(conn, cursor, statement, *args) -> None:  # noqa: ANN001, ANN002
        """Keeps the statements that read the list to bring, one part of the latest help.

        :param conn: The connection.
        :param cursor: The cursor.
        :param statement: The statement about to be sent.
        :param args: Its parameters and context.
        """
        if "planning_bring_pledges" in statement:
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        taken = client.post(
            f"{API}/helpers/from-register",
            json={"register_person_ids": ids},
            headers=bearer(idp.token()),
        )
    finally:
        event.remove(engine, "before_cursor_execute", before)

    assert [each["name"] for each in taken.json()] == [f"{name} Muster" for name in names]
    assert len(seen) == 1


def test_api_candidates_take_over_and_link(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """The API lists candidates, takes people over, links, unlinks, 404 without module."""
    api_member(db_session, group, Role.EDITOR)
    anna = register_person(
        db_session, group, "Anna", "Beispiel", (ContactKind.EMAIL, "anna@example.org", Sharing.CLUB)
    )
    ben = register_person(db_session, group, "Ben", "Muster")
    headers = bearer(idp.token())

    offered = client.get(f"{API}/helpers/register-candidates", headers=headers)
    taken = client.post(
        f"{API}/helpers/from-register",
        json={"register_person_ids": [str(anna.id)], "circle": "Aktiv"},
        headers=headers,
    )
    helper_id = taken.json()[0]["id"]
    relinked = client.put(
        f"{API}/helpers/{helper_id}/register-person",
        json={"register_person_id": str(ben.id)},
        headers=headers,
    )
    unknown = client.put(
        f"{API}/helpers/{helper_id}/register-person",
        json={"register_person_id": str(uuid.uuid4())},
        headers=headers,
    )
    cleared = client.put(
        f"{API}/helpers/{helper_id}/register-person",
        json={"register_person_id": None},
        headers=headers,
    )

    assert {each["register_person_id"] for each in offered.json()["people"]} == {
        str(anna.id),
        str(ben.id),
    }
    assert taken.status_code == 201 and taken.json()[0]["email"] == "anna@example.org"
    assert relinked.json()["name"] == "Ben Muster" and relinked.json()["email"] is None
    assert unknown.status_code == 422
    assert cleared.json()["register_person_id"] is None
    switch_modules(db_session, group, {"organisation"})
    db_session.commit()
    assert client.get(f"{API}/helpers/register-candidates", headers=headers).status_code == 404


def leave(db: Session, person: RegisterPerson, status: str, first: date) -> None:
    """Gives a person a status that ends the membership.

    :param db: Database session.
    :param person: The person.
    :param status: Name of the status in lower case.
    :param first: First day of the status.
    """
    value = db.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == person.account_id,
            RegisterValue.kind == ValueKind.STATUS,
            func.lower(RegisterValue.name) == status,
        )
    )
    if value is None:
        value = RegisterValue(
            account_id=person.account_id,
            kind=ValueKind.STATUS,
            name=status,
            meaning=default_meaning(ValueKind.STATUS, status),
        )
        db.add(value)
        db.flush()
    db.add(RegisterStatusPeriod(person_id=person.id, value_id=value.id, valid_from=first))
    db.commit()


def test_people_who_left_died_or_were_erased_are_never_offered(
    db_session: Session, group: Group
) -> None:
    """Only people of today are listed, matched and accepted; a planned leaving changes nothing."""
    stays = register_person(db_session, group, "Anna", "Bleibt")
    leaves = register_person(db_session, group, "Ben", "Morgen")
    leave(db_session, leaves, "ausgetreten", today() + timedelta(days=1))
    left = register_person(db_session, group, "Carl", "Gegangen")
    leave(db_session, left, "ausgetreten", today())
    dead = register_person(db_session, group, "Dora", "Verstorben")
    leave(db_session, dead, "verstorben", today() - timedelta(days=400))
    erased = register_person(db_session, group, "Emil", "Leer")
    erased.erased_on = today()
    helper = create_person(db_session, group, PersonValues(last_name="Gegangen", first_name="Carl"))
    db_session.commit()

    offered = {key for key, _name in candidates(db_session, group)}

    assert offered == {stays.id, leaves.id}
    assert suggestions(db_session, group) == []
    for person in (left, dead, erased):
        with pytest.raises(PlanningError, match="ausgetreten"):
            link(db_session, group, helper, person.id)
        with pytest.raises(PlanningError, match="ausgetreten"):
            add_register_people(db_session, group, [person.id], None)


def test_choosing_from_the_register_needs_the_right_to_read_it(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp, settings: Settings
) -> None:
    """With ``organisation.helfer`` alone no name of the register shows; unlinking still works."""
    keeper = api_member(db_session, group, Role.MEMBER, extra_roles=("organisation",))
    anna = register_person(db_session, group, "Anna", "Beispiel")
    linked = create_person(db_session, group, PersonValues(last_name="Alt"))
    link(db_session, group, linked, anna.id)
    ben = register_person(db_session, group, "Ben", "Geheimnis")
    free = create_person(db_session, group, PersonValues(last_name="Frei"))
    db_session.commit()
    headers = bearer(idp.token())
    path = f"{API}/helpers/{free.id}/register-person"

    refused = [
        client.get(f"{API}/helpers/register-candidates", headers=headers),
        client.post(
            f"{API}/helpers/from-register",
            json={"register_person_ids": [str(ben.id)]},
            headers=headers,
        ),
        client.put(path, json={"register_person_id": str(ben.id)}, headers=headers),
    ]
    log_in(client, keeper.user, settings)
    base = f"{ORG}/helpers"
    pages = [client.get(each) for each in (base, f"{base}/{free.id}", f"{base}/{linked.id}")]
    hidden = [
        client.get(f"{base}/register"),
        client.post(f"{base}/register", data={"register_id": str(ben.id)}),
        client.post(f"{base}/{free.id}/register", data={"register_person_id": str(ben.id)}),
    ]
    kept = client.post(
        f"{base}/{linked.id}/register",
        data={"register_person_id": str(anna.id)},
        follow_redirects=False,
    )
    same = client.put(
        f"{API}/helpers/{linked.id}/register-person",
        json={"register_person_id": str(anna.id)},
        headers=headers,
    )
    db_session.expire_all()
    still = linked.register_person_id
    cleared = client.put(
        f"{API}/helpers/{linked.id}/register-person",
        json={"register_person_id": None},
        headers=headers,
    )
    db_session.expire_all()

    assert [each.status_code for each in refused] == [403] * 3
    assert [each.status_code for each in pages] == [200] * 3
    assert not any("Geheimnis" in each.text for each in pages)
    assert "helpers/register" not in pages[0].text
    assert "register_person_id" not in pages[1].text and "register_person_id" in pages[2].text
    assert [each.status_code for each in hidden] == [404] * 3
    assert kept.status_code == 303 and same.status_code == 200 and still == anna.id
    assert cleared.status_code == 200 and linked.register_person_id is None
    assert free.register_person_id is None


def test_shift_plan_offline_names_bring_list_and_info_sheet_use_the_register_name(
    db_session: Session, group: Group
) -> None:
    """After a rename in the register every place shows the name of the helper list (#933)."""
    found = register_person(db_session, group, "Anna", "Beispiel")
    helper = create_person(db_session, group, PersonValues(last_name="Alt", first_name="Anna"))
    link(db_session, group, helper, found.id)
    found.first_name, found.last_name = "Anja", "Muster"
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    day = create_day(db_session, group, project, DayValues(date(2027, 7, 3), ShiftDayKind.EVENT))
    area = create_area(db_session, group, project, AreaValues("Kasse"))
    shift = create_shift(
        db_session, group, project, ShiftValues(area.id, day.id, time(10), time(14))
    )
    add_assignment(db_session, group, shift, AssignmentValues(person_id=helper.id))
    cakes = create_category(db_session, group, project, CategoryValues(day.id, "Kuchen", 10))
    add_pledge(db_session, group, cakes, PledgeValues(person_id=helper.id, variety="Käsekuchen"))
    db_session.commit()

    helper_list = people(db_session, group)[0].name
    plan = shift_plan(db_session, group, project)
    sheets = sheet_set(db_session, group, project).people

    assert helper_list == "Anja Muster"
    assert person_names(db_session, group, [helper.id])[helper.id][0] == helper_list
    assert [each.name for each in plan.views[0].entries] == [helper_list]
    assert [each.name for each in sheets] == [helper_list]
    assert sheets[0].first_name == "Anja"
    assert sheets[0].sort_key == ("muster", "anja")
    entries = entries_of(db_session, group, pledges(db_session, [cakes.id]))
    assert [each.name for each in entries] == [helper_list]
