# SPDX-License-Identifier: AGPL-3.0-or-later
"""The honorary membership: an honour with several conditions and the status after it (#1441).

One condition is enough: years of membership, or fewer years together with years in the functions
the club picked. Somebody enters the status after the club has decided; an active status runs on, a
supporting one ends. All people are invented.
"""

# ruff: noqa: F811
import re
from datetime import date
from typing import Any

import pytest
from sqlalchemy import select

from tests.test_refused_fields import named
from tests.test_register_honour_rules import FORMER, former_club
from tests.test_register_honour_series import (
    ACTIVE,
    HONORARY,
    LEFT,
    SUPPORTING,
    hold,
    listed,
    times,
)
from tests.test_register_honours import CATALOGUE, due, status
from tests.test_register_honours_pages import CATALOGUE as CATALOGUE_PAGE
from tests.test_register_honours_pages import sign_in
from tests.test_register_people_api import COMMITTEE_KEY, Env, env  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    HonourBasis,
    HonourState,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder import honours
from tutti.modules.mitglieder.honours import Condition
from tutti.modules.mitglieder.table_export import register_tables
from tutti.modules.mitglieder.values import create_value

NAME = "Ehrenmitgliedschaft"
CHAIR = "1. Vorsitzende(r)"
TREASURER = "Kassier(in)"
CONDUCTOR = "Dirigent(in)"
API = "/api/v1/g/beispiel/register"
PAGE = "/g/beispiel/register/honours"


def office(
    env: Env, person: RegisterPerson, name: str, first: int | None, last: int | None
) -> None:
    """Gives a person a function over whole calendar years.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the function in the value list.
    :param first: First year, ``None`` when nobody knows it.
    :param last: Last year, ``None`` while it runs.
    """
    env.db.add(
        RegisterFunctionPeriod(
            person_id=person.id,
            value_id=env.value(ValueKind.FUNCTION, name).id,
            valid_from=date(first, 1, 1) if first else None,
            valid_to=date(last, 12, 31) if last else None,
        )
    )
    env.db.commit()


def membership(env: Env, *conditions: Condition, **more: Any) -> RegisterHonour:
    """Adds the honorary membership to the catalogue; chair and treasurer count as offices.

    :param env: The test world.
    :param conditions: Its conditions, 50 years or 40 with 10 in office when left out.
    :param more: Further parts of the rule.
    :return: The honour.
    """
    made = honours.create_honour(
        env.db,
        env.group.account_id,
        NAME,
        basis=HonourBasis.CONDITIONS,
        conditions=conditions or (Condition(50), Condition(40, 10)),
        office_value_ids=[env.value(ValueKind.FUNCTION, name).id for name in (CHAIR, TREASURER)],
        grants_honorary=True,
        **more,
    )
    env.db.commit()
    return made


def entered(env: Env, person: RegisterPerson) -> RegisterPersonHonour:
    """Reads the honour of a person.

    :param env: The test world.
    :param person: The person, with one honour.
    :return: The entry.
    """
    return env.db.scalars(
        select(RegisterPersonHonour).where(RegisterPersonHonour.person_id == person.id)
    ).one()


def enter(env: Env, person: RegisterPerson, body: dict[str, Any], **more: Any) -> Any:
    """Makes a person an honorary member through the API.

    :param env: The test world.
    :param person: The person, with one honour.
    :param body: The JSON body.
    :param more: Further arguments of the client.
    :return: The answer.
    """
    path = f"{API}/people/{person.id}/honours/{entered(env, person).id}/honorary-status"
    return env.client.post(path, json=body, headers=env.headers, **more)


def statuses(env: Env, person: RegisterPerson) -> list[tuple[str, str | None, str | None, bool]]:
    """Lists the statuses of a person as they are stored.

    :param env: The test world.
    :param person: The person.
    :return: Name, first and last day and whether the time counts for honours, by first day.
    """
    env.db.expire_all()
    rows = env.db.execute(
        select(RegisterStatusPeriod, RegisterValue.name)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(RegisterStatusPeriod.person_id == person.id)
        .order_by(RegisterStatusPeriod.valid_from, RegisterValue.name)
    )
    return [
        (
            name,
            row.valid_from.isoformat() if row.valid_from else None,
            row.valid_to.isoformat() if row.valid_to else None,
            row.counts_for_honours,
        )
        for row, name in rows
    ]


# ---- one of several conditions ---------------------------------------------------------------


def test_forty_years_and_ten_in_two_offices_are_enough(env: Env) -> None:
    """Nine years in office are not, fifty years without any are."""
    membership(env)
    for name, last in (("Anna", 2009), ("Bernd", 2008)):
        person = times(env, name, (ACTIVE, 1987, None))
        office(env, person, CHAIR, 1995, 1999)
        office(env, person, TREASURER, 2005, last)
    times(env, "Clara", (SUPPORTING, 1977, None))
    times(env, "Dora", (ACTIVE, 1978, None))

    assert listed(env, 2026) == [("Anna", NAME), ("Clara", NAME)]
    entries = {d["person_name"].split()[0]: d for d in due(env, 2026)["due"]}
    assert entries["Anna"]["condition"] == {"member_years": 40, "office_years": 10}
    assert (entries["Anna"]["years"], entries["Anna"]["office_years_exact"]) == (40, "10.0")
    assert entries["Clara"]["condition"] == {"member_years": 50, "office_years": 0}


def test_only_chosen_offices_count_and_overlaps_once(env: Env) -> None:
    """Ten years as a conductor count nothing, two offices at once count like one."""
    membership(env)
    anna, bernd = (times(env, name, (ACTIVE, 1980, None)) for name in ("Anna", "Bernd"))
    office(env, anna, CONDUCTOR, 1990, 2020)
    for name in (CHAIR, TREASURER):
        office(env, bernd, name, 2000, 2005)

    assert listed(env, 2026) == []
    office(env, bernd, CHAIR, 2010, 2013)
    assert listed(env, 2026) == [("Bernd", NAME)]


@pytest.mark.parametrize(("first", "last", "years"), [(1997, 2011, 15), (2005, 2014, 10)])
def test_an_office_that_ended_long_ago_keeps_its_years(
    env: Env, first: int, last: int, years: int
) -> None:
    """Its years are its own calendar years, whatever leap days came after it."""
    membership(env, Condition(25, years))
    anna = times(env, "Anna", (ACTIVE, 1995, None))
    office(env, anna, CHAIR, first, last)
    bernd = times(env, "Bernd", (ACTIVE, 1995, None))
    office(env, bernd, CHAIR, first, last - 1)

    for year in (2025, 2026, 2027):
        assert listed(env, year) == [("Anna", NAME)], year
        entries = honours.due_entries(env.db, env.group.account_id, year)
        assert [each.office_display for each in entries] == [years]


def test_it_is_no_step_of_a_series(env: Env) -> None:
    """A pin with more years does not replace it, and it replaces no pin."""
    for name, years, honorary in ((NAME, 50, True), ("Nadel 40", 40, False), ("60", 60, False)):
        honours.create_honour(
            env.db,
            env.group.account_id,
            name,
            basis=HonourBasis.MEMBER_YEARS,
            years=years,
            grants_honorary=honorary,
        )
    env.db.commit()
    hold(env, times(env, "Anna", (ACTIVE, 1960, None)), "60", HonourState.AWARDED)
    hold(env, times(env, "Bernd", (ACTIVE, 1970, None)), NAME, HonourState.AWARDED)

    assert sorted(listed(env, 2026)) == [("Anna", NAME), ("Bernd", "Nadel 40")]


@pytest.mark.parametrize("own", [False, True])
def test_the_time_in_another_club_can_be_left_out(env: Env, own: bool) -> None:
    """The years of membership follow the switch, like for every other rule."""
    former_club(env)
    membership(env, Condition(50), own_club_only=own)
    times(env, "Anna", (FORMER, 1970, 1999), (ACTIVE, 2000, None))

    assert listed(env, 2026) == ([] if own else [("Anna", NAME)])


def test_who_is_never_suggested(env: Env) -> None:
    """Honorary members, people who left or died, those who want no honours or have this one."""
    membership(env)
    times(env, "Anna", (ACTIVE, 1960, None), (HONORARY, 2020, None))
    times(env, "Bernd", (ACTIVE, 1960, 2020), (LEFT, 2021, None))
    times(env, "Clara", (ACTIVE, 1960, 2020), ("Verstorben", 2021, None))
    times(env, "Dora", (ACTIVE, 1960, None)).no_honours = True
    hold(env, times(env, "Emil", (ACTIVE, 1960, None)), NAME, HonourState.AWARDED)
    times(env, "Fritz", (ACTIVE, 1960, None))
    times(env, "Gerda", (ACTIVE, 1960, None), (HONORARY, 2015, 2020))

    assert listed(env, 2026) == [("Fritz", NAME)]


def test_an_office_without_a_known_start_makes_the_years_a_minimum(env: Env) -> None:
    """What is known has to be enough, and the list says so."""
    membership(env)
    anna, bernd = (times(env, name, (ACTIVE, 1980, None)) for name in ("Anna", "Bernd"))
    office(env, anna, CHAIR, None, 1999)
    office(env, bernd, CHAIR, None, 1999)
    office(env, bernd, TREASURER, 2000, 2010)

    assert listed(env, 2026) == [("Bernd", NAME)]
    assert due(env, 2026)["due"][0]["incomplete"] is True


# ---- setting it up ---------------------------------------------------------------------------


def rule(env: Env, **more: Any) -> dict[str, Any]:
    """Builds the body of the honour for the API.

    :param env: The test world.
    :param more: Fields to change.
    :return: The body.
    """
    return {
        "name": NAME,
        "basis": "conditions",
        "conditions": [{"member_years": 50}, {"member_years": 40, "office_years": 10}],
        "office_value_ids": [str(env.value(ValueKind.FUNCTION, CHAIR).id)],
        "grants_honorary": True,
        **more,
    }


def test_the_api_stores_and_changes_the_conditions(env: Env) -> None:
    """Conditions and offices are replaced as a whole and go with another basis."""
    made = env.client.post(CATALOGUE, json=rule(env), headers=env.headers).json()
    assert made["years"] is None and made["grants_honorary"] is True
    assert made["conditions"] == [
        {"member_years": 50, "office_years": 0},
        {"member_years": 40, "office_years": 10},
    ]
    assert [each["name"] for each in made["offices"]] == [CHAIR]
    chair = env.value(ValueKind.FUNCTION, CHAIR)
    used = env.client.delete(f"{API}/values/{chair.id}", headers=env.headers)
    assert used.status_code == 409

    path = f"{CATALOGUE}/{made['id']}"
    changes = {"conditions": [{"member_years": 25, "office_years": 15}]}
    changed = env.client.patch(path, json=changes, headers=env.headers).json()
    assert changed["conditions"] == [{"member_years": 25, "office_years": 15}]
    assert changed["offices"] == made["offices"]

    changes = {"basis": "member_years", "years": 50}
    changed = env.client.patch(path, json=changes, headers=env.headers).json()
    assert (changed["conditions"], changed["offices"], changed["years"]) == ([], [], 50)
    assert changed["grants_honorary"] is True


def test_refused_conditions_name_their_field(env: Env) -> None:
    """Each part of the rule that does not fit is named, down to the line."""
    office_id = str(env.value(ValueKind.FUNCTION, CHAIR).id)
    other = str(env.value(ValueKind.STATUS, ACTIVE).id)
    for more, field in (
        ({"conditions": []}, "conditions"),
        ({"office_value_ids": []}, "office_value_ids"),
        ({"office_value_ids": [office_id, office_id]}, "office_value_ids.1"),
        ({"office_value_ids": [office_id, other]}, "office_value_ids.1"),
        ({"years": 50}, "years"),
        ({"basis": "member_years", "years": 5, "office_value_ids": []}, "conditions"),
        ({"basis": "member_years", "years": 5, "conditions": []}, "office_value_ids"),
        ({"conditions": [{"member_years": 5}, {"member_years": 0}]}, "conditions.1.member_years"),
    ):
        answer = env.client.post(CATALOGUE, json=rule(env, **more), headers=env.headers)
        assert named(answer) == [field], more


def test_the_dialog_keeps_the_line_of_a_wrong_number(env: Env, settings: Settings) -> None:
    """Empty lines are none, and a refusal stands at the line it belongs to."""
    sign_in(env, settings)
    form = {
        "name": NAME,
        "issuer": "verein",
        "basis": "conditions",
        "member_years": ["50", "", "40"],
        "office_years": ["", "", "101"],
        "office_value_ids": [str(env.value(ValueKind.FUNCTION, CHAIR).id)],
        "grants_honorary": "1",
    }
    refused = env.client.post(CATALOGUE_PAGE, data=form)
    assert 'data-field="office_years#2"' in refused.text
    empty = env.client.post(CATALOGUE_PAGE, data={**form, "member_years": [], "office_years": []})
    assert 'data-field="member_years#0"' in empty.text

    page = env.client.post(CATALOGUE_PAGE, data={**form, "office_years": ["", "", "10"]}).text
    text = re.sub(r"\s+", " ", page)
    assert f"50 Mitgliedsjahre oder 40 Mitgliedsjahre und 10 Amtsjahre · Ämter: {CHAIR}" in text
    stored = env.db.scalars(select(RegisterHonour)).one()
    assert honours.conditions_of(stored) == (Condition(50), Condition(40, 10))
    assert stored.grants_honorary


# ---- the status after the decision -----------------------------------------------------------


def test_the_list_names_who_lacks_the_status(env: Env) -> None:
    """Planned and awarded, but no honorary member, nobody who left and no other honour."""
    membership(env)
    honours.create_honour(env.db, env.group.account_id, "Nadel")
    for name, more in (("Anna", ()), ("Bernd", ((HONORARY, 2020, None),))):
        hold(env, times(env, name, (ACTIVE, 1980, None), *more), NAME, HonourState.AWARDED)
    hold(env, times(env, "Clara", (SUPPORTING, 1980, None)), NAME, HonourState.PLANNED)
    hold(env, times(env, "Dora", (ACTIVE, 1980, 2020)), NAME, HonourState.AWARDED)
    hold(env, times(env, "Emil", (ACTIVE, 1980, None)), "Nadel", HonourState.AWARDED)
    env.give(COMMITTEE_KEY)

    body = env.client.get(f"{API}/honours/honorary", headers=env.headers).json()

    assert [value["name"] for value in body["values"]] == [HONORARY]
    assert [
        (
            each["person_name"].split()[0],
            each["state"],
            [(running["period"]["name"], running["ends"]) for running in each["statuses"]],
        )
        for each in body["people"]
    ] == [("Anna", "awarded", [(ACTIVE, False)]), ("Clara", "planned", [(SUPPORTING, True)])]
    anna = env.db.scalars(select(RegisterPerson).where(RegisterPerson.first_name == "Anna")).one()
    assert enter(env, anna, {}).status_code == 403


def test_active_runs_on_and_supporting_ends_the_day_before(env: Env) -> None:
    """A dry run shows it and changes nothing; the active years go on counting."""
    membership(env)
    anna = times(env, "Anna", (ACTIVE, 1980, None))
    bernd = times(env, "Bernd", (SUPPORTING, 1980, None))
    for person in (anna, bernd):
        hold(env, person, NAME, HonourState.AWARDED)
    before = statuses(env, bernd)

    shown = enter(env, bernd, {"on": "2026-03-21"}, params={"dry_run": True})
    assert [item["valid_to"] for item in shown.json()["ended"]] == ["2026-03-20"]
    assert statuses(env, bernd) == before
    for person in (anna, bernd):
        assert enter(env, person, {"on": "2026-03-21"}).status_code == 201

    assert statuses(env, anna) == [
        (ACTIVE, "1980-01-01", None, True),
        (HONORARY, "2026-03-21", None, True),
    ]
    assert statuses(env, bernd) == [
        (SUPPORTING, "1980-01-01", "2026-03-20", False),
        (HONORARY, "2026-03-21", None, False),
    ]
    again = enter(env, anna, {"on": "2026-05-01"})
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "already_done")
    assert env.client.get(f"{API}/honours/honorary", headers=env.headers).json()["people"] == []


def test_what_ends_can_be_chosen(env: Env) -> None:
    """An empty list ends nothing, a named active status ends."""
    membership(env)
    for name, value, chosen in (("Anna", ACTIVE, True), ("Bernd", SUPPORTING, False)):
        person = times(env, name, (value, 1980, None))
        hold(env, person, NAME, HonourState.AWARDED)
        period = env.db.scalars(
            select(RegisterStatusPeriod.id).where(RegisterStatusPeriod.person_id == person.id)
        ).one()
        ids = [str(period)] * 2 if chosen else []
        answer = enter(env, person, {"on": "2026-03-21", "end_period_ids": ids})
        assert answer.status_code == 201
        assert statuses(env, person)[0][2] == ("2026-03-20" if chosen else None)
        # Whoever stops playing collects no more active years as an honorary member
        assert statuses(env, person)[1][3] is False


@pytest.mark.parametrize("ending", [LEFT, "Verstorben"])
def test_the_status_ends_with_the_membership(env: Env, ending: str) -> None:
    """A leaving or the death entered for a later day ends it, on that day nobody begins."""
    membership(env)
    person = times(env, "Anna", (ACTIVE, 1980, 2026), (ending, 2027, None))
    hold(env, person, NAME, HonourState.AWARDED)

    assert named(enter(env, person, {"on": "2027-01-01"})) == ["on"]
    assert enter(env, person, {"on": "2026-03-21"}).status_code == 201

    assert (HONORARY, "2026-03-21", "2026-12-31", True) in statuses(env, person)


def test_refusals_of_the_status(env: Env) -> None:
    """A day outside of the membership, a wrong status, a foreign period and another honour."""
    membership(env)
    honours.create_honour(env.db, env.group.account_id, "Nadel")
    anna = times(env, "Anna", (SUPPORTING, 2000, None))
    hold(env, anna, NAME, HonourState.AWARDED)
    old = status(env, anna, ACTIVE, date(1990, 1, 1), date(1999, 12, 31))
    active = str(env.value(ValueKind.STATUS, ACTIVE).id)

    for body, field in (
        ({"on": "1980-01-01"}, "on"),
        ({"on": "2000-01-01"}, "on"),
        ({"on": "2026-03-21", "value_id": active}, "value_id"),
        ({"on": "2026-03-21", "end_period_ids": [str(old.id)]}, "end_period_ids.0"),
    ):
        assert named(enter(env, anna, body)) == [field], body
    bernd = times(env, "Bernd", (ACTIVE, 2000, None))
    hold(env, bernd, "Nadel", HonourState.AWARDED)
    assert enter(env, bernd, {}).status_code == 409
    env.value(ValueKind.STATUS, HONORARY).archived = True
    env.db.commit()
    assert enter(env, anna, {}).status_code == 409


def test_the_page_enters_the_status(env: Env, settings: Settings) -> None:
    """The dialog has the day of the award and ends what is checked, nothing without a check."""
    membership(env)
    anna = times(env, "Anna", (SUPPORTING, 1980, None))
    hold(env, anna, NAME, HonourState.AWARDED)
    create_value(
        env.db,
        env.group.account_id,
        ValueKind.STATUS,
        "Ehrenvorsitz",
        meaning=StatusMeaning.HONORARY,
    )
    env.db.commit()
    sign_in(env, settings)
    page = env.client.get(PAGE, params={"year": 2026}).text
    assert "Ehrenmitglieder ohne Status" in page and "verliehen am 01.05.2020" in page
    assert re.search(r'name="end_period_ids" value="[^"]+" checked', page)
    path = f"/g/beispiel/register/people/{anna.id}/honours/{entered(env, anna).id}/honorary-status"

    refused = env.client.post(path, data={"on": "", "year": "2026"})
    assert 'data-field="on"' in refused.text
    value = env.value(ValueKind.STATUS, "Ehrenvorsitz")
    data = {"on": "2026-03-21", "value_id": str(value.id), "year": "2026"}
    answer = env.client.post(path, data=data)
    assert answer.url.query == b"year=2026"
    assert "als „Ehrenvorsitz“ eingetragen" in answer.text
    assert "Ehrenmitglieder ohne Status" not in answer.text
    assert [(row[0], row[2]) for row in statuses(env, anna)] == [
        (SUPPORTING, None),
        ("Ehrenvorsitz", None),
    ]


def test_a_reader_sees_the_list_without_the_dialog(env: Env, settings: Settings) -> None:
    """Whoever may only read gets no button and no form."""
    membership(env)
    hold(env, times(env, "Anna", (ACTIVE, 1980, None)), NAME, HonourState.PLANNED)
    sign_in(env, settings)
    assert "/honorary-status" in env.client.get(PAGE).text
    env.give(COMMITTEE_KEY)

    page = env.client.get(PAGE).text

    assert "vorgesehen für 2026" in page and "/honorary-status" not in page


def test_the_page_and_the_outputs_name_the_condition(env: Env, settings: Settings) -> None:
    """The committee sees what is fulfilled, on the page and in the order list."""
    membership(env)
    person = times(env, "Anna", (ACTIVE, 1987, None))
    office(env, person, CHAIR, 2000, 2011)
    sign_in(env, settings)

    page = re.sub(r"\s+", " ", env.client.get(PAGE, params={"year": 2026}).text)

    assert "40,0 Mitgliedsjahre, 12,0 Amtsjahre" in page
    assert "erfüllt: 40 Mitgliedsjahre und 10 Amtsjahre" in page
    listing = env.client.get(f"{PAGE}/due.csv", params={"year": 2026}).text
    assert "40 Mitgliedsjahre und 10 Amtsjahre" in listing
    assert env.client.get(f"{PAGE}/laudatio.pdf", params={"year": 2026}).status_code == 200


def test_the_export_holds_conditions_and_offices(env: Env) -> None:
    """One row per condition and per function, with the name of the honour beside it."""
    membership(env)
    tables = {table.name: table for table in register_tables(env.db, env.group).tables}

    assert tables["register_honours"].rows[0]["grants_honorary"] is True
    assert [
        (row["honour_name"], row["position"], row["member_years"], row["office_years"])
        for row in tables["register_honour_conditions"].rows
    ] == [(NAME, 0, 50, 0), (NAME, 1, 40, 10)]
    assert {row["function_name"] for row in tables["register_honour_offices"].rows} == {
        CHAIR,
        TREASURER,
    }


def test_the_status_may_lie_ahead(env: Env) -> None:
    """Decided in autumn, valid from the assembly on."""
    membership(env)
    person = times(env, "Anna", (SUPPORTING, 1980, None))
    hold(env, person, NAME, HonourState.PLANNED)
    ahead = date(today().year + 1, 3, 1)

    assert enter(env, person, {"on": ahead.isoformat()}).status_code == 201
    assert statuses(env, person)[1][1] == ahead.isoformat()
