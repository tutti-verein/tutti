# SPDX-License-Identifier: AGPL-3.0-or-later
"""Honours for supporting years and for the whole membership (#1404).

An association hands out three series: for active years, for years as a supporting member, and for
both together when somebody was active long enough. Here are the rules of the two new series, the
limit after the end of the counted time, and that a catalogue without them lists what it always
did. All people are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from sqlalchemy import select

from tests.test_refused_fields import named
from tests.test_register_honours import CATALOGUE, catalogue, due, status
from tests.test_register_honours_pages import CATALOGUE as CATALOGUE_PAGE
from tests.test_register_honours_pages import sign_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import (
    HonourBasis,
    HonourIssuer,
    HonourState,
    RegisterHonour,
    RegisterPerson,
    RegisterPersonHonour,
)
from tutti.modules.mitglieder import honours
from tutti.modules.mitglieder.table_export import register_tables

ACTIVE = "Aktiv"
SUPPORTING = "Passiv/Fördernd"
HONORARY = "Ehrenmitglied"
LEFT = "Ausgetreten"


def times(env: Env, name: str, *periods: tuple[str, int | None, int | None]) -> RegisterPerson:
    """Stores a person with statuses over whole calendar years.

    A supporting period never counts for the honours, like in a club that keeps it apart from the
    active years.

    :param env: The test world.
    :param name: First name.
    :param periods: Status with its first and last year, ``None`` for unknown or still running.
    :return: The person.
    """
    person = env.person(f"M-{name}", name, "Muster")
    for value, first, last in periods:
        status(
            env,
            person,
            value,
            date(first, 1, 1) if first else None,
            date(last, 12, 31) if last else None,
            counts_for_honours=value.startswith(ACTIVE),
        )
    return person


def listed(env: Env, year: int) -> list[tuple[str, str]]:
    """Lists who is due for what in a year.

    :param env: The test world.
    :param year: The year.
    :return: First name and honour, sorted.
    """
    return sorted((d["person_name"].split()[0], d["honour_name"]) for d in due(env, year)["due"])


def test_a_catalogue_without_the_new_rules_lists_what_it_did(env: Env) -> None:
    """Every reached step stays in the list, also for supporting members and long ended times."""
    catalogue(env)
    times(env, "Anna", (ACTIVE, 1990, None))
    times(env, "Bernd", (ACTIVE, 1980, 2001), (SUPPORTING, 2002, None))
    times(env, "Clara", (SUPPORTING, 1984, None))
    times(env, "Dora", (ACTIVE, 1990, 2010))
    times(env, "Emil", (ACTIVE, None, 1999), (ACTIVE, 2005, None))
    bronze, silver, gold = (f"Verbandsehrennadel {n}" for n in ("Bronze", "Silber", "Gold"))
    club, long = "Vereinsehrennadel 25 Jahre", "Vereinsehrennadel 40 Jahre"
    assert listed(env, 2026) == sorted(
        [
            *(("Anna", each) for each in (bronze, silver, gold, club)),
            *(("Bernd", each) for each in (bronze, silver, club, long)),
            *(("Clara", each) for each in (club, long)),
            *(("Emil", each) for each in (bronze, silver)),
        ]
    )
    incomplete = {d["person_name"] for d in due(env, 2026)["due"] if d["incomplete"]}
    assert incomplete == {"Emil Muster"}


def series(
    env: Env, issuer: HonourIssuer = HonourIssuer.ASSOCIATION, limit: int | None = 5
) -> None:
    """Sets up supporting steps and steps of the whole membership like an association has them.

    The honours are called "Fördernd 10" and "Gesamt 40", those of the club start with "Verein".

    :param env: The test world.
    :param issuer: Who hands them out.
    :param limit: The limit after the end of the counted time.
    """
    prefix = "Verein " if issuer == HonourIssuer.CLUB else ""
    rules = [
        *((f"{prefix}Fördernd {n}", HonourBasis.SUPPORTING_YEARS, n, 0) for n in (10, 20, 30)),
        *((f"{prefix}Gesamt {n}", HonourBasis.TOTAL_YEARS, n, 30) for n in (40, 50)),
    ]
    for name, basis, years, least in rules:
        honours.create_honour(
            env.db,
            env.group.account_id,
            name,
            issuer=issuer,
            basis=basis,
            years=years,
            min_active_years=least,
            max_years_after_end=limit,
        )
    env.db.commit()


def hold(env: Env, person: RegisterPerson, name: str, state: HonourState) -> None:
    """Gives a person an honour of the catalogue.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the honour.
    :param state: Awarded in 2020 or planned for 2026.
    """
    honour = env.db.scalars(select(RegisterHonour).where(RegisterHonour.name == name)).one()
    awarded = state == HonourState.AWARDED
    env.db.add(
        RegisterPersonHonour(
            account_id=env.group.account_id,
            person_id=person.id,
            honour_id=honour.id,
            state=state,
            year=2020 if awarded else 2026,
            awarded_on=date(2020, 5, 1) if awarded else None,
        )
    )
    env.db.commit()


@pytest.mark.parametrize("counts", [True, False])
def test_supporting_years_count_whatever_the_honours_flag_says(env: Env, counts: bool) -> None:
    """Twelve years as a supporting member reach the step of ten."""
    series(env)
    person = env.person("1", "Clara", "Muster")
    status(env, person, SUPPORTING, date(2015, 1, 1), None, counts_for_honours=counts)

    assert listed(env, 2026) == [("Clara", "Fördernd 10")]
    assert listed(env, 2023) == []


def test_only_the_highest_step_reached_is_listed(env: Env) -> None:
    """Whoever reached three steps gets the highest one, and none once it was awarded."""
    series(env)
    person = times(env, "Clara", (SUPPORTING, 1990, None))
    assert listed(env, 2026) == [("Clara", "Fördernd 30")]

    hold(env, person, "Fördernd 30", HonourState.AWARDED)
    assert listed(env, 2026) == []


@pytest.mark.parametrize(
    ("last_active_year", "expected"),
    [(2014, "Gesamt 40"), (2013, "Fördernd 10")],
)
def test_the_whole_membership_asks_for_enough_active_years(
    env: Env, last_active_year: int, expected: str
) -> None:
    """Thirty active years open the series of both together, twenty-nine do not."""
    series(env)
    times(env, "Bernd", (ACTIVE, 1985, last_active_year), (SUPPORTING, last_active_year + 1, None))

    assert listed(env, 2026) == [("Bernd", expected)]


def test_few_active_years_leave_the_supporting_series(env: Env) -> None:
    """Fifteen active and ten supporting years make the supporting step of ten."""
    series(env)
    times(env, "Bernd", (ACTIVE, 2002, 2016), (SUPPORTING, 2017, None))

    assert listed(env, 2026) == [("Bernd", "Fördernd 10")]


def test_an_active_supporting_member_counts_no_active_year_twice(env: Env) -> None:
    """A supporting period flagged for the honours is no active year of the minimum."""
    series(env)
    person = times(env, "Bernd", (ACTIVE, 1995, 2014))
    status(env, person, SUPPORTING, date(2015, 1, 1), None, counts_for_honours=True)

    assert listed(env, 2026) == [("Bernd", "Fördernd 10")]


def test_who_is_active_on_the_day_gets_neither_series(env: Env) -> None:
    """Going back to the active members ends both series, also with a supporting status beside."""
    series(env)
    times(env, "Anna", (SUPPORTING, 1980, 2020), (ACTIVE, 2021, None))
    times(env, "Bernd", (SUPPORTING, 1980, None), (ACTIVE, 2021, None))
    times(env, "Clara", (ACTIVE, 1980, None), (HONORARY, 2010, None))

    assert listed(env, 2026) == []
    assert listed(env, 2020) == [("Anna", "Fördernd 30"), ("Bernd", "Fördernd 30")]


def test_who_left_in_the_year_is_judged_by_the_last_day(env: Env) -> None:
    """A supporting member who left in summer is still listed, an active one is not."""
    series(env)
    for name, value in (("Clara", SUPPORTING), ("Dora", ACTIVE)):
        person = times(env, name, (SUPPORTING, 2000, 2015))
        status(env, person, value, date(2016, 1, 1), date(2026, 6, 30))
        status(env, person, LEFT, date(2026, 7, 1), None)

    assert listed(env, 2026) == [("Clara", "Fördernd 20")]
    assert listed(env, 2027) == []


def test_honorary_years_count_as_far_as_the_person_was_not_active(env: Env) -> None:
    """An honorary member who went on playing until 2016 has ten supporting years in 2026."""
    series(env)
    times(env, "Emil", (ACTIVE, 2000, 2016), (HONORARY, 2005, None))

    assert listed(env, 2025) == []
    assert listed(env, 2026) == [("Emil", "Fördernd 10")]


@pytest.mark.parametrize(
    ("ended", "years"),
    [(date(2021, 12, 31), (2025, 2026)), (date(2021, 12, 30), (2025,))],
)
def test_the_limit_after_the_end_is_kept_to_the_day(
    env: Env, ended: date, years: tuple[int, ...]
) -> None:
    """Five years after the active time ended the honour is out, without a limit it stays."""
    for name, limit in (("Mit Frist", 5), ("Ohne Frist", None)):
        honours.create_honour(
            env.db,
            env.group.account_id,
            name,
            basis=HonourBasis.ACTIVE_YEARS,
            years=20,
            max_years_after_end=limit,
        )
    env.db.commit()
    person = env.person("1", "Bernd", "Muster")
    status(env, person, ACTIVE, date(1990, 1, 1), ended)
    status(env, person, SUPPORTING, date(2022, 1, 1), None, counts_for_honours=False)

    found = {year: [honour for _name, honour in listed(env, year)] for year in (2025, 2026, 2027)}
    assert tuple(year for year, names in found.items() if "Mit Frist" in names) == years
    assert all("Ohne Frist" in names for names in found.values())


def test_an_unknown_start_marks_the_entry_and_adds_no_years(env: Env) -> None:
    """A time without a start day is not counted, the entry says that years are missing."""
    series(env)
    times(env, "Emil", (SUPPORTING, None, 2010), (SUPPORTING, 2015, None))
    times(env, "Frida", (SUPPORTING, None, None))

    (entry,) = due(env, 2026)["due"]
    assert (entry["person_name"], entry["honour_name"]) == ("Emil Muster", "Fördernd 10")
    assert entry["incomplete"] is True


@pytest.mark.parametrize("state", [HonourState.AWARDED, HonourState.PLANNED])
def test_the_whole_membership_stands_for_the_supporting_steps(env: Env, state: HonourState) -> None:
    """Once the step of forty is planned or awarded, the supporting step does not come up."""
    series(env)
    person = times(env, "Bernd", (ACTIVE, 1985, 2014), (SUPPORTING, 2015, None))
    hold(env, person, "Gesamt 40", state)

    assert listed(env, 2026) == []


def test_every_issuer_has_a_series_of_its_own(env: Env) -> None:
    """An honour of the association does not take away the one of the club."""
    series(env)
    series(env, HonourIssuer.CLUB)
    person = times(env, "Bernd", (ACTIVE, 1985, 2014), (SUPPORTING, 2015, None))
    assert listed(env, 2026) == [("Bernd", "Gesamt 40"), ("Bernd", "Verein Gesamt 40")]

    hold(env, person, "Gesamt 40", HonourState.AWARDED)
    assert listed(env, 2026) == [("Bernd", "Verein Gesamt 40")]


def test_the_api_stores_the_new_parts_of_a_rule(env: Env) -> None:
    """Both parts are stored, changed and dropped with the basis they belong to."""
    made = env.client.post(
        CATALOGUE,
        json={
            "name": "Gesamt 40",
            "basis": "total_years",
            "years": 40,
            "min_active_years": 30,
            "max_years_after_end": 5,
        },
        headers=env.headers,
    )
    assert made.status_code == 201
    assert (made.json()["min_active_years"], made.json()["max_years_after_end"]) == (30, 5)
    tables = {t.name: t for t in register_tables(env.db, env.group).tables}
    (row,) = tables["register_honours"].rows
    assert (row["min_active_years"], row["max_years_after_end"]) == (30, 5)

    def patch(**changes: object) -> tuple[str, int | None, int, int | None]:
        """Changes the honour and gives its rule.

        :param changes: The fields to change.
        :return: Basis, years, minimum and limit.
        """
        answer = env.client.patch(
            f"{CATALOGUE}/{made.json()['id']}", json=changes, headers=env.headers
        )
        assert answer.status_code == 200
        body = answer.json()
        return (
            body["basis"],
            body["years"],
            body["min_active_years"],
            body["max_years_after_end"],
        )

    assert patch(min_active_years=25) == ("total_years", 40, 25, 5)
    assert patch(basis="supporting_years") == ("supporting_years", 40, 0, 5)
    assert patch(max_years_after_end=None) == ("supporting_years", 40, 0, None)
    assert patch(max_years_after_end=3) == ("supporting_years", 40, 0, 3)
    assert patch(basis="none") == ("none", None, 0, None)


@pytest.mark.parametrize(
    ("rule", "field"),
    [
        ({"basis": "active_years", "years": 10, "min_active_years": 5}, "min_active_years"),
        ({"basis": "total_years", "years": 10, "min_active_years": 101}, "min_active_years"),
        ({"basis": "none", "max_years_after_end": 5}, "max_years_after_end"),
        ({"basis": "active_years", "years": 10, "max_years_after_end": 0}, "max_years_after_end"),
        ({"basis": "supporting_years"}, "years"),
    ],
)
def test_a_part_that_does_not_fit_the_basis_is_refused(env: Env, rule: dict, field: str) -> None:
    """The refusal names the field."""
    answer = env.client.post(CATALOGUE, json={"name": "Nadel", **rule}, headers=env.headers)

    assert answer.status_code == 422
    assert named(answer) == [field]


def test_the_page_stores_and_shows_the_rule(env: Env, settings: Settings) -> None:
    """The dialog sends the parts as text, an empty one means none; the row names them."""
    sign_in(env, settings)
    rule = {"basis": "total_years", "years": "40", "min_active_years": "30"}
    env.client.post(CATALOGUE_PAGE, data={"name": "Gesamt", **rule, "max_years_after_end": "5"})
    honour = env.db.scalars(select(RegisterHonour)).one()
    assert (honour.min_active_years, honour.max_years_after_end) == (30, 5)
    page = " ".join(env.client.get(CATALOGUE_PAGE).text.split())
    assert "40 · davon mindestens 30 aktive Jahre · Frist 5 Jahre" in page

    changed = {"name": "Gesamt", **rule, "min_active_years": "", "max_years_after_end": ""}
    env.client.post(f"{CATALOGUE_PAGE}/{honour.id}", data=changed)
    env.db.refresh(honour)
    assert (honour.min_active_years, honour.max_years_after_end) == (0, None)

    refused = {**changed, "max_years_after_end": "x"}
    page = env.client.post(f"{CATALOGUE_PAGE}/{honour.id}", data=refused).text
    assert 'data-field="max_years_after_end"' in page


def test_the_list_names_supporting_years_as_such(env: Env, settings: Settings) -> None:
    """The time since the first day in the club is another one, so the row says what it counts."""
    series(env)
    times(env, "Bernd", (ACTIVE, 2002, 2016), (SUPPORTING, 2017, None))
    sign_in(env, settings)

    page = env.client.get("/g/beispiel/register/honours", params={"year": 2026}).text
    assert "10,0 fördernde Jahre" in page


def test_who_wants_no_further_honours_is_never_due(env: Env) -> None:
    """Whatever the status and the rule; planned and awarded honours stay, by hand it works."""
    catalogue(env)
    series(env)
    anna = times(env, "Anna", (HONORARY, 1980, None))
    bernd = times(env, "Bernd", (ACTIVE, 1990, None))
    times(env, "Clara", (ACTIVE, 1980, 2015), (HONORARY, 2016, None))
    before = listed(env, 2026)
    assert {name for name, _honour in before} == {"Anna", "Bernd", "Clara"}
    chosen = next(d for d in due(env, 2026)["due"] if d["person_name"] == "Anna Muster")
    items = [{"person_id": str(anna.id), "honour_id": chosen["honour_id"]}]
    path = "/api/v1/g/beispiel/register"

    def send(method: str, where: str, status: int, body: dict) -> dict:
        """Sends a request of the member and checks the status.

        :param method: HTTP method.
        :param where: Path below the card index.
        :param status: The expected status.
        :param body: The body.
        :return: The answer.
        """
        answer = env.client.request(method, f"{path}/{where}", json=body, headers=env.headers)
        assert answer.status_code == status, answer.text
        return answer.json()

    send("POST", "honours/plan", 201, {"year": 2026, "items": items})
    for person in (anna, bernd):
        saved = send("PATCH", f"people/{person.id}", 200, {"no_honours": True})
        assert saved["no_honours"] is True
    assert listed(env, 2026) == [each for each in before if each[0] == "Clara"]
    assert listed(env, 2027) and {name for name, _honour in listed(env, 2027)} == {"Clara"}

    # The planned one stays in the list of the ceremony and can be awarded
    planned = due(env, 2026)["planned"]
    assert [(row["person_name"], row["honour_name"]) for row in planned] == [
        ("Anna Muster", chosen["honour_name"])
    ]
    names = [
        e.person.first_name for e in honours.ceremony_entries(env.db, env.group.account_id, 2026)
    ]
    assert names.count("Anna") == 1 and "Bernd" not in names
    refused = {"person_id": str(bernd.id), "honour_id": honour_id(env, "Verbandsehrennadel Gold")}
    send("POST", "honours/plan", 409, {"year": 2026, "items": [refused]})
    by_hand = {"honour_id": refused["honour_id"], "state": "awarded", "awarded_on": "2026-05-01"}
    send("POST", f"people/{bernd.id}/honours", 201, by_hand)

    # Taking the note back lists them again
    send("PATCH", f"people/{bernd.id}", 200, {"no_honours": False})
    assert "Bernd" in {name for name, _honour in listed(env, 2026)}


def honour_id(env: Env, name: str) -> str:
    """Finds an honour of the catalogue.

    :param env: The test world.
    :param name: Its name.
    :return: Its id.
    """
    return str(env.db.scalars(select(RegisterHonour.id).where(RegisterHonour.name == name)).one())
