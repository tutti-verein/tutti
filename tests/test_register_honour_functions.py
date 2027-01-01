# SPDX-License-Identifier: AGPL-3.0-or-later
"""Honours for the years in several functions together (#1454).

A club picks which functions of the card index count for a pin, for example conductor and youth
leader. Held one after the other they add up, held at once they count once. All people are invented.
"""

# ruff: noqa: F811
import re
from typing import Any

import pytest
from sqlalchemy import select

from tests.test_refused_fields import named
from tests.test_register_honorary import CHAIR, CONDUCTOR, TREASURER, office
from tests.test_register_honour_series import ACTIVE, SUPPORTING, hold, listed, times
from tests.test_register_honours import CATALOGUE, due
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
    ValueKind,
)
from tutti.modules.mitglieder import honours
from tutti.modules.mitglieder.table_export import register_tables

YOUTH = "Jugendleiter(in)"
PAGE = "/g/beispiel/register/honours"


def function_id(env: Env, name: str) -> str:
    """Finds the id of a function as the API takes it.

    :param env: The test world.
    :param name: Name in the value list.
    :return: The id as text.
    """
    return str(env.value(ValueKind.FUNCTION, name).id)


def pin(env: Env, name: str, years: int, *functions: str, **more: Any) -> RegisterHonour:
    """Adds an honour for years in functions to the catalogue.

    :param env: The test world.
    :param name: Its name.
    :param years: The years.
    :param functions: Names of the functions that count, none for all.
    :param more: Further parts of the rule.
    :return: The honour.
    """
    honour = honours.create_honour(
        env.db,
        env.group.account_id,
        name,
        basis=HonourBasis.FUNCTION_YEARS,
        years=years,
        office_value_ids=[env.value(ValueKind.FUNCTION, each).id for each in functions],
        **more,
    )
    env.db.commit()
    return honour


def member(
    env: Env, name: str, *offices: tuple[str, int | None, int | None], since: int = 1980
) -> RegisterPerson:
    """Stores an active member with functions over whole calendar years.

    :param env: The test world.
    :param name: First name.
    :param offices: Function with its first and last year.
    :param since: Year of joining.
    :return: The person.
    """
    person = times(env, name, (ACTIVE, since, None))
    for each in offices:
        office(env, person, *each)
    return person


# ---- counting ------------------------------------------------------------------------------


def test_chosen_functions_add_up_without_a_gap(env: Env) -> None:
    """Four years in one and six in the other make ten, one of them alone does not."""
    pin(env, "Beide", 10, CONDUCTOR, YOUTH)
    pin(env, "Nur Dirigent", 10, CONDUCTOR)
    member(env, "Anna", (YOUTH, 2010, 2013), (CONDUCTOR, 2014, 2019))

    assert listed(env, 2018) == []
    assert listed(env, 2019) == [("Anna", "Beide")]
    found = due(env, 2019)["due"][0]
    assert (found["years"], found["since"]) == (10, "2010-01-01")
    assert found["function_names"] == [YOUTH, CONDUCTOR]
    assert found["office_years_exact"] is None


@pytest.mark.parametrize(
    ("offices", "reached"),
    [
        # At the same time: six years, not twelve
        ([(CONDUCTOR, 2010, 2015), (YOUTH, 2010, 2015)], False),
        # Overlapping: 2010 to 2019 are ten years
        ([(CONDUCTOR, 2010, 2016), (YOUTH, 2014, 2019)], True),
        # A gap of a year does not count: nine years
        ([(CONDUCTOR, 2010, 2014), (YOUTH, 2016, 2019)], False),
        # A function that is not chosen counts nothing
        ([(CONDUCTOR, 2010, 2014), (TREASURER, 2015, 2019)], False),
    ],
)
def test_overlaps_count_once_and_gaps_not_at_all(
    env: Env, offices: list[tuple[str, int, int]], reached: bool
) -> None:
    """Only time in a chosen function counts, every day of it once."""
    pin(env, "Nadel", 10, CONDUCTOR, YOUTH)
    member(env, "Anna", *offices)

    assert listed(env, 2019) == ([("Anna", "Nadel")] if reached else [])


def test_the_limit_starts_after_the_last_chosen_function(env: Env) -> None:
    """The conductor's time ended long ago, but the youth leader's did not."""
    pin(env, "Nadel", 10, CONDUCTOR, YOUTH, max_years_after_end=2)
    member(env, "Anna", (CONDUCTOR, 2000, 2009), (YOUTH, 2012, 2015), (TREASURER, 2016, None))

    assert listed(env, 2017) == [("Anna", "Nadel")]
    assert listed(env, 2018) == []


def test_an_unknown_start_makes_the_years_a_minimum(env: Env) -> None:
    """Only the period with a start adds years, the entry says that there are more."""
    pin(env, "Nadel", 5, CONDUCTOR, YOUTH)
    person = member(env, "Anna", (CONDUCTOR, None, 2009), (YOUTH, 2012, 2016))

    entry = honours.due_entries(env.db, env.group.account_id, 2016)[0]
    assert entry.person.id == person.id
    assert entry.unknown_start and entry.counted_text == "mind. 5,0 Jahre"
    assert entry.functions == (CONDUCTOR, YOUTH)


# ---- series --------------------------------------------------------------------------------


def test_a_higher_step_replaces_lower_ones_of_the_same_choice_only(env: Env) -> None:
    """The order of the functions does not matter, another choice or issuer is another series."""
    pin(env, "Bronze", 5, CONDUCTOR, YOUTH)
    pin(env, "Silber", 10, YOUTH, CONDUCTOR)
    pin(env, "Dirigent", 5, CONDUCTOR)
    pin(env, "Drei", 5, CONDUCTOR, YOUTH, CHAIR)
    pin(env, "Alle", 5)
    pin(env, "Verband", 5, CONDUCTOR, YOUTH, issuer=HonourIssuer.ASSOCIATION)
    anna = member(env, "Anna", (CONDUCTOR, 2005, 2014), (YOUTH, 2005, 2014))
    hold(env, anna, "Silber", HonourState.AWARDED)

    assert [name for _person, name in listed(env, 2014)] == ["Alle", "Dirigent", "Drei", "Verband"]


def test_rules_from_before_count_the_same(env: Env) -> None:
    """A rule stored with the one function, as every version before did, and one without any."""
    for name, chosen in (("Eine", CONDUCTOR), ("Jede", None)):
        env.db.add(
            RegisterHonour(
                account_id=env.group.account_id,
                name=name,
                basis=HonourBasis.FUNCTION_YEARS,
                years=5,
                function_value_id=env.value(ValueKind.FUNCTION, chosen).id if chosen else None,
            )
        )
    env.db.commit()
    pin(env, "Eine neu", 5, CONDUCTOR)
    member(env, "Anna", (CONDUCTOR, 2010, 2014))
    member(env, "Bernd", (TREASURER, 2010, 2012), (YOUTH, 2013, 2014))

    assert listed(env, 2014) == [
        ("Anna", "Eine"),
        ("Anna", "Eine neu"),
        ("Anna", "Jede"),
        ("Bernd", "Jede"),
    ]


# ---- setting it up -------------------------------------------------------------------------


def choice(answer: Any) -> tuple[str | None, str | None, list[str]]:
    """Reads the functions of an honour from an answer.

    :param answer: The response with the honour.
    :return: The single function, its name and the names of all.
    """
    assert answer.status_code in (200, 201), answer.text
    body = answer.json()
    names = [each["name"] for each in body["offices"]]
    return body["function_value_id"], body["function_name"], names


def test_the_api_takes_one_or_several_functions(env: Env) -> None:
    """The field for one function works as ever and stands for a choice of one."""
    conductor, youth, chair = (function_id(env, name) for name in (CONDUCTOR, YOUTH, CHAIR))
    body = {"name": "Nadel", "basis": "function_years", "years": 5}
    made = env.client.post(
        CATALOGUE, json={**body, "office_value_ids": [youth, conductor]}, headers=env.headers
    )
    assert choice(made) == (None, None, [CONDUCTOR, YOUTH])
    path = f"{CATALOGUE}/{made.json()['id']}"

    def change(**fields: Any) -> tuple[str | None, str | None, list[str]]:
        """Changes the honour.

        :param fields: The body.
        :return: The functions afterwards.
        """
        return choice(env.client.patch(path, json=fields, headers=env.headers))

    # A client that knows only the old field sends back what it got and changes nothing
    assert change(years=6, function_value_id=None) == (None, None, [CONDUCTOR, YOUTH])
    assert change(function_value_id=chair) == (chair, CHAIR, [CHAIR])
    assert change(years=7) == (chair, CHAIR, [CHAIR])
    assert change(office_value_ids=[conductor]) == (conductor, CONDUCTOR, [CONDUCTOR])
    both = change(function_value_id=conductor, office_value_ids=[conductor])
    assert both == (conductor, CONDUCTOR, [CONDUCTOR])
    assert change(function_value_id=None) == (None, None, [])
    assert change(office_value_ids=[conductor, chair]) == (None, None, [CHAIR, CONDUCTOR])
    assert change(office_value_ids=[]) == (None, None, [])
    # Another basis starts without functions
    assert change(office_value_ids=[conductor, chair])[2]
    assert change(basis="member_years") == (None, None, [])


def test_another_basis_starts_without_the_functions(env: Env) -> None:
    """Both bases with functions keep them apart: a change takes the choice of the new rule only."""
    chosen = [function_id(env, name) for name in (CONDUCTOR, YOUTH)]
    honour = pin(env, "Nadel", 5, CONDUCTOR, YOUTH)
    path = f"{CATALOGUE}/{honour.id}"
    office_years = {
        "basis": "conditions",
        "conditions": [{"member_years": 20, "office_years": 5}],
    }

    refused = env.client.patch(path, json=office_years, headers=env.headers)
    assert named(refused) == ["office_value_ids"]
    both = {**office_years, "office_value_ids": chosen}
    changed = env.client.patch(path, json=both, headers=env.headers)
    assert choice(changed) == (None, None, [CONDUCTOR, YOUTH])
    back = {"basis": "function_years", "years": 5}
    assert choice(env.client.patch(path, json=back, headers=env.headers)) == (None, None, [])


def test_refused_functions_name_their_field(env: Env) -> None:
    """A function that is none, a doubled one and one that contradicts the choice are refused."""
    conductor, youth = function_id(env, CONDUCTOR), function_id(env, YOUTH)
    status_id = str(env.value(ValueKind.STATUS, SUPPORTING).id)
    for more, field in (
        ({"office_value_ids": [conductor, status_id]}, "office_value_ids.1"),
        ({"office_value_ids": [conductor, conductor]}, "office_value_ids.1"),
        ({"office_value_ids": [conductor], "function_value_id": youth}, "function_value_id"),
        ({"office_value_ids": [conductor, youth], "function_value_id": youth}, "function_value_id"),
        ({"office_value_ids": [conductor], "basis": "active_years"}, "office_value_ids"),
    ):
        body = {"name": "Nadel", "basis": "function_years", "years": 5, **more}
        answer = env.client.post(CATALOGUE, json=body, headers=env.headers)
        assert named(answer) == [field], more


def test_a_chosen_function_cannot_be_deleted(env: Env) -> None:
    """The value list counts the use once, however many functions the rule has."""
    pin(env, "Nadel", 5, CONDUCTOR, YOUTH)
    path = f"/api/v1/g/beispiel/register/values/{function_id(env, YOUTH)}"

    assert env.client.delete(path, headers=env.headers).status_code == 409


def test_the_dialog_stores_and_shows_the_choice(env: Env, settings: Settings) -> None:
    """The boxes are checked again when the dialog opens, and the list names the functions."""
    sign_in(env, settings)
    form = {
        "name": "Nadel",
        "issuer": "verein",
        "basis": "function_years",
        "years": "5",
        "office_value_ids": [function_id(env, CONDUCTOR), function_id(env, YOUTH)],
    }
    page = env.client.post(CATALOGUE_PAGE, data=form).text
    assert f"5 · {CONDUCTOR}, {YOUTH}" in re.sub(r"\s+", " ", page)
    honour = env.db.scalars(select(RegisterHonour)).one()
    edit = page[page.index(f'id="edit-honour-{honour.id}') :]
    checked = re.findall(r'name="office_value_ids" value="([^"]+)" checked', edit)
    assert sorted(checked) == sorted(form["office_value_ids"])

    one = {**form, "office_value_ids": [function_id(env, YOUTH)]}
    page = env.client.post(f"{CATALOGUE_PAGE}/{honour.id}", data=one).text
    env.db.refresh(honour)
    assert str(honour.function_value_id) == function_id(env, YOUTH) and not honour.offices
    edit = page[page.index(f'id="edit-honour-{honour.id}') :]
    assert re.findall(r'name="office_value_ids" value="([^"]+)" checked', edit) == [
        function_id(env, YOUTH)
    ]


# ---- outputs -------------------------------------------------------------------------------


def test_the_outputs_name_the_functions(env: Env, settings: Settings) -> None:
    """The page and the order list always do, the topic only for confidential readers."""
    pin(env, "Nadel", 10, CONDUCTOR, YOUTH)
    member(env, "Anna", (YOUTH, 2010, 2013), (CONDUCTOR, 2014, 2019), (CHAIR, 2010, 2019))
    sign_in(env, settings)

    page = re.sub(r"\s+", " ", env.client.get(PAGE, params={"year": 2019}).text)
    assert f"10,0 Jahre · als {YOUTH}, {CONDUCTOR} ·" in page
    listing = env.client.get(f"{PAGE}/due.csv", params={"year": 2019}).text
    assert f"Funktionen: {YOUTH}, {CONDUCTOR}" in listing
    assert env.client.get(f"{PAGE}/laudatio.pdf", params={"year": 2019}).status_code == 200

    entries = honours.ceremony_entries(env.db, env.group.account_id, 2019)
    secret = honours.topic_markdown(entries, with_joined=True)
    assert f"(10,0 Jahre; {YOUTH}, {CONDUCTOR}, Eintritt 01.01.1980)" in secret
    assert "- Anna Muster (10,0 Jahre)" in honours.topic_markdown(entries, with_joined=False)


def test_the_export_lists_every_chosen_function(env: Env) -> None:
    """One row per function, also for a rule with a single one."""
    pin(env, "Eine", 5, CONDUCTOR)
    pin(env, "Zwei", 5, CONDUCTOR, YOUTH)
    tables = {table.name: table for table in register_tables(env.db, env.group).tables}

    assert [row["function_name"] for row in tables["register_honours"].rows] == [CONDUCTOR, ""]
    rows = tables["register_honour_offices"].rows
    assert sorted((row["honour_name"], row["function_name"]) for row in rows) == [
        ("Eine", CONDUCTOR),
        ("Zwei", CONDUCTOR),
        ("Zwei", YOUTH),
    ]
