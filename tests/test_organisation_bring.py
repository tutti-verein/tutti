# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the list to bring of a project (#544).

Covers the service (categories per day of the shift plan, pledges of people of the card index or
names in free text with sort, number, hint and "unsicher", the figures per category and day with
unsure pledges apart, anonymising when a person is deleted, last year's figures, the copy part and
templates that keep categories and need but no pledges), the pages (list, category, pledge form,
print, project page), the rights (``organisation.helfer`` to change, members read names without
phone numbers, another group 404) and the same through the API.
"""

import uuid
from datetime import date, time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    Membership,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningPerson,
    PlanningProject,
    PlanningShiftDay,
    Role,
    ShiftDayKind,
)
from tutti.modules.organisation import bring
from tutti.modules.organisation.blueprint import Assignment
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    bring_list,
    bring_summary,
    category_view,
    create_category,
    delete_category,
    last_year,
    last_year_of,
    update_category,
    update_pledge,
)
from tutti.modules.organisation.helpers import PersonValues, create_person, delete_person
from tutti.modules.organisation.plan_templates import (
    copy_project,
    project_from_template,
    save_as_template,
)
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import DayValues, create_day, delete_day

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"
FEST = date(2027, 7, 3)
# With a space, so no id or time contains it by chance
PHONE = "0123 4567"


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
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=FEST)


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


def person(db: Session, group: Group, last: str, first: str = "Mia") -> PlanningPerson:
    """Adds a person with a phone number to the card index.

    :param db: Database session.
    :param group: The group.
    :param last: Last name.
    :param first: First name.
    :return: The person.
    """
    created = create_person(db, group, PersonValues(last_name=last, first_name=first, phone=PHONE))
    db.commit()
    return created


class Plan:
    """Two days (Saturday, Sunday) with cakes (30) and salads (10) on Saturday.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    """

    def __init__(self, db: Session, group: Group, project: PlanningProject) -> None:
        """Builds the list.

        :param db: Database session.
        :param group: The group.
        :param project: The project.
        """
        self.saturday = create_day(db, group, project, DayValues(FEST, ShiftDayKind.EVENT))
        self.sunday = create_day(
            db, group, project, DayValues(FEST + timedelta(days=1), ShiftDayKind.EVENT)
        )
        self.cakes = create_category(
            db, group, project, CategoryValues(self.saturday.id, "Kuchen", 30)
        )
        self.salads = create_category(
            db, group, project, CategoryValues(self.saturday.id, "Salat", 10)
        )
        db.commit()


@pytest.fixture
def plan(db_session: Session, group: Group, project: PlanningProject) -> Plan:
    """Builds the small list.

    :param db_session: Database session.
    :param group: The group.
    :param project: The project.
    :return: The list.
    """
    return Plan(db_session, group, project)


# --- Service ------------------------------------------------------------------------------------


def test_categories_follow_the_rules(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A category needs a day of the project, a name unique on its day and a need in range."""
    with pytest.raises(PlanningError) as error:
        create_category(db_session, group, project, CategoryValues(plan.saturday.id, "kuchen"))
    assert error.value.field == "name"
    db_session.rollback()
    for values, field in (
        (CategoryValues(None, "Brot"), "day_id"),
        (CategoryValues(plan.saturday.id, "  "), "name"),
        (CategoryValues(plan.saturday.id, "Brot", 1000), "needed"),
        (CategoryValues(plan.saturday.id, "Brot", -1), "needed"),
    ):
        with pytest.raises(PlanningError) as error:
            create_category(db_session, group, project, values)
        assert error.value.field == field
        db_session.rollback()
    other = make_project(db_session, group, "Herbstfest", event_starts_on=FEST)
    foreign_day = create_day(db_session, group, other, DayValues(FEST))
    db_session.commit()
    with pytest.raises(PlanningError):
        create_category(db_session, group, project, CategoryValues(foreign_day.id, "Brot"))
    db_session.rollback()
    # The same name on another day is fine; moving keeps the pledges
    sunday_cakes = create_category(
        db_session, group, project, CategoryValues(plan.sunday.id, "Kuchen", 20)
    )
    assert sunday_cakes.position == 0
    assert plan.salads.position == 1
    update_category(
        db_session, group, project, plan.salads, CategoryValues(plan.sunday.id, "Salat", 12)
    )
    assert plan.salads.day_id == plan.sunday.id and plan.salads.position == 1


def test_figures_count_unsure_pledges_apart(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Firm pledges meet the need, unsure ones count apart; a day sums its categories."""
    mia = person(db_session, group, "Muster")
    add_pledge(db_session, group, plan.cakes, PledgeValues(mia.id, variety="Käsekuchen"))
    add_pledge(db_session, group, plan.cakes, PledgeValues(mia.id, variety="Apfelkuchen"))
    add_pledge(
        db_session,
        group,
        plan.cakes,
        PledgeValues(name="Oma Beispiel", variety="Torte", quantity=2, tentative=True),
    )
    for _ in range(12):
        add_pledge(db_session, group, plan.salads, PledgeValues(name="Max Muster"))
    db_session.commit()

    current = bring_list(db_session, group, project)
    saturday, sunday = current.days
    cakes, salads = saturday.views
    assert (cakes.figures.firm, cakes.figures.tentative, cakes.figures.missing) == (2, 2, 28)
    assert cakes.figures.difference == -28 and cakes.figures.pledges == 3
    assert (salads.figures.surplus, salads.figures.missing) == (2, 0)
    # A surplus of salads does not cover missing cakes
    assert saturday.figures.missing == 28 and saturday.figures.surplus == 2
    assert saturday.figures.needed == 40 and sunday.views == []
    # Firm before unsure, the names of the card index
    assert [entry.name for entry in cakes.entries] == ["Mia Muster", "Mia Muster", "Oma Beispiel"]
    summary = bring_summary(db_session, group, project)
    assert summary is not None and [each.day.id for each in summary] == [plan.saturday.id]


def test_pledges_need_a_person_or_a_name(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A pledge names a person of this card index or a name; the number stays in range."""
    other = make_group(db_session, "fremd")
    stranger = person(db_session, other, "Fremd")
    for values, field in (
        (PledgeValues(), "person_id"),
        (PledgeValues(stranger.id), "person_id"),
        (PledgeValues(name="Mia", quantity=0), "quantity"),
        (PledgeValues(name="Mia", quantity=100), "quantity"),
    ):
        with pytest.raises(PlanningError) as error:
            add_pledge(db_session, group, plan.cakes, values)
        assert error.value.field == field
        db_session.rollback()
    mia = person(db_session, group, "Muster")
    pledge = add_pledge(db_session, group, plan.cakes, PledgeValues(name="Mia"))
    update_pledge(db_session, group, pledge, PledgeValues(mia.id, name="ignored", hint="vegan"))
    assert pledge.person_id == mia.id and pledge.name is None and pledge.hint == "vegan"


def test_deleting_a_person_anonymises_the_pledges(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """The pledge stays as "Person gelöscht", still unsure; a deleted category takes its pledges."""
    mia = person(db_session, group, "Muster")
    add_pledge(
        db_session, group, plan.cakes, PledgeValues(mia.id, variety="Zupfkuchen", tentative=True)
    )
    db_session.commit()
    delete_person(db_session, mia)
    db_session.commit()
    view = category_view(db_session, group, plan.cakes)
    assert [(e.name, e.kind) for e in view.entries] == [("Person gelöscht", "deleted")]
    assert view.figures.firm == 0 and view.figures.tentative == 1
    assert view.entries[0].pledge.variety == "Zupfkuchen" and view.entries[0].pledge.tentative
    delete_category(db_session, plan.cakes)
    db_session.commit()
    assert db_session.scalars(select(PlanningBringPledge)).all() == []


@pytest.mark.parametrize("way", ["api", "web"])
def test_pledge_of_a_deleted_person_can_still_change(
    db_session: Session,
    group: Group,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    way: str,
) -> None:
    """Number and sort change without naming anybody, a new name takes the pledge over (#1341)."""
    mia = person(db_session, group, "Muster")
    pledge = add_pledge(db_session, group, plan.cakes, PledgeValues(mia.id, quantity=2))
    db_session.commit()
    delete_person(db_session, mia)
    db_session.commit()
    if way == "web":
        log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    else:
        api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    def change(**values: str | int) -> dict[str, object]:
        if way == "api":
            url = f"{API}/bring-pledges/{pledge.id}"
            answer = client.patch(url, json=values, headers=headers)
            assert answer.status_code == 200, answer.text
        else:
            url = f"/g/{group.slug}/organisation/bring-pledges/{pledge.id}"
            answer = client.post(url, data=values, follow_redirects=False)
            assert answer.status_code == 303, answer.text
        db_session.expire_all()
        entry = category_view(db_session, group, plan.cakes).entries[0]
        return {"name": entry.name, "kind": entry.kind, "quantity": entry.pledge.quantity}

    assert change(quantity=3, variety="Nuss") == {
        "name": "Person gelöscht",
        "kind": "deleted",
        "quantity": 3,
    }
    assert pledge.variety == "Nuss"
    named = change(quantity=3, name="Max Muster")
    assert named["name"] == "Max Muster" and named["quantity"] == 3
    # From now on the pledge has somebody again, who cannot be taken away
    with pytest.raises(PlanningError):
        update_pledge(db_session, group, pledge, PledgeValues(quantity=3))


def test_copy_template_and_last_year(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Copies and templates keep categories and need, never pledges; the copy sees last year."""
    mia = person(db_session, group, "Muster")
    add_pledge(db_session, group, plan.cakes, PledgeValues(mia.id, variety="Käsekuchen"))
    db_session.commit()
    anchor = FEST + timedelta(days=364)
    copy = copy_project(db_session, group, project, "Sommerfest 2028", anchor)
    db_session.commit()
    copied = bring_list(db_session, group, copy)
    assert [(v.day.day, v.category.name, v.category.needed) for v in copied.views] == [
        (anchor, "Kuchen", 30),
        (anchor, "Salat", 10),
    ]
    assert copied.figures.pledges == 0
    before = last_year(db_session, group, copied)
    assert before is not None and before.project.id == project.id
    cakes = copied.views[0].category
    assert before.matches[cakes.id].figures.firm == 1

    template = save_as_template(db_session, group, project, "Sommerfest", {})
    db_session.commit()
    assert template.extras["bring"]["categories"][0] == {
        "offset": 0,
        "name": "Kuchen",
        "needed": 30,
    }
    assert str(mia.id) not in str(template.extras)
    created = project_from_template(
        db_session, group, template, "Fest 2029", anchor + timedelta(days=7), Assignment()
    )
    db_session.commit()
    fresh = bring_list(db_session, group, created)
    assert [view.category.name for view in fresh.views] == ["Kuchen", "Salat"]


def test_template_without_shift_days_gets_a_day(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A category whose day is missing in the new project brings an event day of its own."""
    from tutti.modules.organisation.blueprint import Anchor
    from tutti.modules.organisation.bring import BRING_PART

    other = make_project(db_session, group, "Kuchenbasar", event_starts_on=FEST)
    BRING_PART.write_project(
        db_session,
        group,
        other,
        BRING_PART.check({"categories": [{"offset": 2, "name": "Waffeln", "needed": 5}]}),
        Anchor(FEST),
        False,
    )
    db_session.commit()
    days = db_session.scalars(
        select(PlanningShiftDay).where(PlanningShiftDay.project_id == other.id)
    ).all()
    assert [day.day for day in days] == [FEST + timedelta(days=2)]
    with pytest.raises(PlanningError):
        BRING_PART.check({"categories": [{"offset": "x", "name": "Waffeln"}]})
    with pytest.raises(PlanningError):
        BRING_PART.check({"categories": [{"offset": 0, "name": "A"}, {"offset": 0, "name": "a"}]})
    for name in (5, True, ["Kuchen"]):
        with pytest.raises(PlanningError):
            BRING_PART.check({"categories": [{"offset": 0, "name": name}]})


def test_a_day_with_categories_is_not_deleted(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Deleting a day of the shift plan would take the list to bring along, so it is refused."""
    with pytest.raises(PlanningError):
        delete_day(db_session, plan.saturday)
    db_session.rollback()
    delete_day(db_session, plan.sunday)
    db_session.commit()
    assert db_session.get(PlanningShiftDay, plan.saturday.id) is not None
    assert db_session.get(PlanningShiftDay, plan.sunday.id) is None


def test_same_name_taken_meanwhile_is_a_message(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A name another request saved in parallel ends as a message, not as a server error."""

    def saved_first(value: time | None, field: str) -> time | None:
        """Saves the same category as another connection would, once the name was looked for.

        :param value: The time to check.
        :param field: Its field.
        :return: The time.
        """
        db_session.connection().execute(
            insert(PlanningBringCategory).values(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                day_id=plan.sunday.id,
                name="Salate",
                needed=0,
                position=5,
                change_seq=0,
            )
        )
        return value

    monkeypatch.setattr(bring, "check_time", saved_first)

    with pytest.raises(PlanningError, match="schon"):
        create_category(db_session, group, project, CategoryValues(plan.sunday.id, "Salate"))


def test_last_year_without_anchor_keeps_days_apart(db_session: Session, group: Group) -> None:
    """Without an anchor day, categories of the same name on different days do not merge."""
    old = make_project(db_session, group, "Basar alt")
    new = make_project(db_session, group, "Basar neu")
    new.origin_project_id = old.id
    db_session.commit()
    made = {}
    for project, start, label in ((old, date(2026, 11, 1), "old"), (new, date(2027, 11, 6), "new")):
        first = create_day(db_session, group, project, DayValues(start, ShiftDayKind.EVENT))
        second = create_day(
            db_session, group, project, DayValues(start + timedelta(days=1), ShiftDayKind.EVENT)
        )
        made[label, 0] = create_category(
            db_session, group, project, CategoryValues(first.id, "Kuchen", 10)
        )
        made[label, 1] = create_category(
            db_session, group, project, CategoryValues(second.id, "Kuchen", 20)
        )
    db_session.commit()
    before = last_year(db_session, group, bring_list(db_session, group, new))
    assert before is not None
    assert before.matches[made["new", 0].id].category.id == made["old", 0].id
    assert before.matches[made["new", 1].id].category.id == made["old", 1].id
    single = last_year_of(db_session, group, made["new", 1])
    assert single is not None and single.view.category.id == made["old", 1].id
    assert single.project.id == old.id


# --- Pages --------------------------------------------------------------------------------------


def test_pages_of_the_list(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """List, category, pledge form, print and project page; forms add and change."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    mia = person(db_session, group, "Muster")
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}/bring-list"

    created = client.post(
        f"{ORG}/projects/{project.id}/bring-categories",
        data={"day_id": str(plan.sunday.id), "name": "Brot", "needed": "4"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    refused = client.post(
        f"{ORG}/projects/{project.id}/bring-categories",
        data={"day_id": str(plan.saturday.id), "name": "Kuchen", "needed": "4"},
    )
    assert refused.status_code == 422 and "schon" in refused.text
    added = client.post(
        f"{ORG}/bring-categories/{plan.cakes.id}/pledges",
        data={
            "person_id": str(mia.id),
            "variety": "Käsekuchen",
            "quantity": "2",
            "hint": "glutenfrei",
            "tentative": "true",
        },
        follow_redirects=False,
    )
    assert added.status_code == 303
    empty = client.post(f"{ORG}/bring-categories/{plan.cakes.id}/pledges", data={"quantity": "1"})
    assert empty.status_code == 422 and "Helferkartei" in empty.text
    pledge = db_session.scalars(select(PlanningBringPledge)).one()

    category = client.get(f"{ORG}/bring-categories/{plan.cakes.id}")
    assert category.status_code == 200
    assert "Käsekuchen" in category.text and "glutenfrei" in category.text
    # Whoever maintains the list sees the phone number of the card index
    assert PHONE in category.text
    for url in (
        base,
        f"{base}/print",
        f"{base}/print?day={FEST.isoformat()}",
        f"{ORG}/bring-pledges/{pledge.id}/edit",
        f"{ORG}/projects/{project.id}",
    ):
        page = client.get(url)
        assert page.status_code == 200, url
    printed = client.get(f"{base}/print", params={"day": FEST.isoformat()})
    assert "Mia Muster ?" in printed.text and PHONE not in printed.text
    assert "data-print-base" in printed.text
    project_page = client.get(f"{ORG}/projects/{project.id}")
    assert "Mitbringliste" in project_page.text and "fehlt 30" in project_page.text

    changed = client.post(
        f"{ORG}/bring-pledges/{pledge.id}",
        data={"name": "Oma Beispiel", "variety": "Torte", "quantity": "3"},
        follow_redirects=False,
    )
    assert changed.status_code == 303
    db_session.refresh(pledge)
    assert (pledge.person_id, pledge.name, pledge.quantity, pledge.tentative) == (
        None,
        "Oma Beispiel",
        3,
        False,
    )
    moved = client.post(
        f"{ORG}/bring-categories/{plan.cakes.id}",
        data={"day_id": str(plan.saturday.id), "name": "Kuchen", "needed": "40", "position": "2"},
        follow_redirects=False,
    )
    assert moved.status_code == 303
    db_session.refresh(plan.cakes)
    assert plan.cakes.needed == 40
    assert client.post(f"{ORG}/bring-pledges/{pledge.id}/delete").status_code == 200
    assert client.post(f"{ORG}/bring-categories/{plan.salads.id}/delete").status_code == 200
    assert db_session.get(PlanningBringCategory, plan.salads.id) is None


def test_empty_list_points_to_the_shift_plan(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
) -> None:
    """Without days the list leads to the setup of the shift plan."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)
    page = client.get(f"{ORG}/projects/{project.id}/bring-list")
    assert page.status_code == 200 and "shifts/setup" in page.text
    assert "Mitbringliste anlegen" in client.get(f"{ORG}/projects/{project.id}").text


def test_members_read_names_without_phone_numbers(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """A member reads sorts and figures without forms; every change answers 403."""
    mia = person(db_session, group, "Muster")
    pledge = add_pledge(db_session, group, plan.cakes, PledgeValues(mia.id, variety="Käsekuchen"))
    db_session.commit()
    member = join(db_session, group, "Max Mitglied")
    log_in(client, member.user, settings)

    for url in (
        f"{ORG}/projects/{project.id}/bring-list",
        f"{ORG}/bring-categories/{plan.cakes.id}",
        f"{ORG}/projects/{project.id}/bring-list/print",
        f"{ORG}/projects/{project.id}",
    ):
        page = client.get(url)
        assert page.status_code == 200, url
        assert PHONE not in page.text and "Zusage eintragen" not in page.text, url
    assert "Mia Muster" in client.get(f"{ORG}/bring-categories/{plan.cakes.id}").text
    assert client.get(f"{ORG}/bring-pledges/{pledge.id}/edit").status_code == 403
    for url in (
        f"{ORG}/projects/{project.id}/bring-categories",
        f"{ORG}/bring-categories/{plan.cakes.id}",
        f"{ORG}/bring-categories/{plan.cakes.id}/delete",
        f"{ORG}/bring-categories/{plan.cakes.id}/pledges",
        f"{ORG}/bring-pledges/{pledge.id}",
        f"{ORG}/bring-pledges/{pledge.id}/delete",
    ):
        assert client.post(url, data={"name": "X"}).status_code == 403, url

    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    log_in(client, join(db_session, other, "Fremde Orga", Role.EDITOR).user, settings)
    assert client.get(f"/g/fremd/organisation/bring-categories/{plan.cakes.id}").status_code == 404


# --- API ----------------------------------------------------------------------------------------


def test_api_list_and_changes(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """Read the list, add and change categories and pledges, delete them."""
    api_member(db_session, group, Role.EDITOR)
    mia = person(db_session, group, "Muster")
    headers = bearer(idp.token())

    category = client.post(
        f"{API}/projects/{project.id}/bring-categories",
        json={"day_id": str(plan.sunday.id), "name": "Brot", "needed": 4},
        headers=headers,
    )
    assert category.status_code == 201 and category.json()["figures"]["missing"] == 4
    category_id = category.json()["id"]
    pledge = client.post(
        f"{API}/bring-categories/{category_id}/pledges",
        json={"person_id": str(mia.id), "variety": "Bauernbrot", "quantity": 3, "hint": "vegan"},
        headers=headers,
    )
    assert pledge.status_code == 201 and pledge.json()["name"] == "Mia Muster"
    pledge_id = pledge.json()["id"]
    renamed = client.patch(
        f"{API}/bring-pledges/{pledge_id}", json={"name": "Max Muster"}, headers=headers
    )
    assert renamed.status_code == 200
    assert renamed.json()["person_id"] is None and renamed.json()["name"] == "Max Muster"
    refused = client.post(
        f"{API}/bring-categories/{category_id}/pledges", json={"quantity": 1}, headers=headers
    )
    assert refused.status_code == 422
    patched = client.patch(
        f"{API}/bring-categories/{category_id}", json={"needed": 2}, headers=headers
    )
    assert patched.json()["figures"]["surplus"] == 1
    duplicate = client.patch(
        f"{API}/bring-categories/{plan.salads.id}", json={"name": "Kuchen"}, headers=headers
    )
    assert duplicate.status_code == 409

    listing = client.get(f"{API}/projects/{project.id}/bring-list", headers=headers)
    assert listing.status_code == 200
    body = listing.json()
    assert [len(day["categories"]) for day in body["days"]] == [2, 1]
    assert body["figures"]["needed"] == 42 and body["previous_project_id"] is None
    assert PHONE not in listing.text
    single = client.get(f"{API}/bring-categories/{category_id}", headers=headers)
    assert single.json()["pledges"][0]["variety"] == "Bauernbrot"

    assert client.delete(f"{API}/bring-pledges/{pledge_id}", headers=headers).status_code == 204
    assert (
        client.delete(f"{API}/bring-categories/{category_id}", headers=headers).status_code == 204
    )
    assert client.get(f"{API}/bring-categories/{category_id}", headers=headers).status_code == 404


def test_api_rights(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """A member reads the list but changes nothing."""
    api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())
    pledge = add_pledge(db_session, group, plan.cakes, PledgeValues(name="Oma Beispiel"))
    db_session.commit()

    assert client.get(f"{API}/projects/{project.id}/bring-list", headers=headers).status_code == 200
    assert client.get(f"{API}/bring-categories/{plan.cakes.id}", headers=headers).status_code == 200
    for method, url, body in (
        ("post", f"{API}/projects/{project.id}/bring-categories", {"name": "X"}),
        ("patch", f"{API}/bring-categories/{plan.cakes.id}", {"needed": 1}),
        ("delete", f"{API}/bring-categories/{plan.cakes.id}", None),
        ("post", f"{API}/bring-categories/{plan.cakes.id}/pledges", {"name": "X"}),
        ("patch", f"{API}/bring-pledges/{pledge.id}", {"quantity": 2}),
        ("delete", f"{API}/bring-pledges/{pledge.id}", None),
    ):
        kwargs = {"json": body} if body is not None else {}
        response = client.request(method.upper(), url, headers=headers, **kwargs)
        assert response.status_code == 403, url


def test_api_patch_refuses_null_for_required_fields(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """``null`` empties optional fields and is refused with 422 for the others, never a 500."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    pledge = add_pledge(
        db_session, group, plan.cakes, PledgeValues(name="Oma Beispiel", variety="Zupfkuchen")
    )
    db_session.commit()
    for field, status_code in (
        ("day_id", 422),
        ("name", 422),
        ("needed", 422),
        ("position", 422),
    ):
        response = client.patch(
            f"{API}/bring-categories/{plan.cakes.id}", json={field: None}, headers=headers
        )
        assert response.status_code == status_code, field
    for field, status_code in (
        ("person_id", 200),
        ("name", 422),
        ("variety", 200),
        ("quantity", 422),
        ("hint", 200),
        ("tentative", 422),
    ):
        response = client.patch(
            f"{API}/bring-pledges/{pledge.id}", json={field: None}, headers=headers
        )
        assert response.status_code == status_code, field


def test_api_moving_a_category_puts_it_last(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """On a new day a category goes last unless a position is sent; on its day it keeps it."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    create_category(db_session, group, project, CategoryValues(plan.sunday.id, "Brot", 2))
    create_category(db_session, group, project, CategoryValues(plan.sunday.id, "Obst", 2))
    db_session.commit()
    moved = client.patch(
        f"{API}/bring-categories/{plan.salads.id}",
        json={"day_id": str(plan.sunday.id)},
        headers=headers,
    )
    assert moved.status_code == 200 and moved.json()["position"] == 2
    renamed = client.patch(
        f"{API}/bring-categories/{plan.salads.id}", json={"needed": 3}, headers=headers
    )
    assert renamed.json()["position"] == 2
    placed = client.patch(
        f"{API}/bring-categories/{plan.cakes.id}",
        json={"day_id": str(plan.sunday.id), "position": 0},
        headers=headers,
    )
    assert placed.json()["position"] == 0


def test_deleting_a_day_with_a_list_is_refused(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
) -> None:
    """API and page refuse to delete a day that has categories of the list to bring."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    refused = client.delete(f"{API}/shift-days/{plan.saturday.id}", headers=headers)
    assert refused.status_code == 409 and "Mitbringliste" in refused.json()["detail"]["message"]

    admin = join(db_session, group, "Ada Orga", Role.EDITOR)
    log_in(client, admin.user, settings)
    page = client.post(f"{ORG}/shift-days/{plan.saturday.id}/delete")
    assert page.status_code == 200 and "Mitbringliste" in page.text
    assert db_session.get(PlanningShiftDay, plan.saturday.id) is not None
