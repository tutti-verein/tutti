# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which time counts for an honour, and when somebody gets none any more (#1440, #1442).

Years in another club of the association count for its honours and not for those of the club. An
active honour can stand for the supporting steps below it, and the honorary membership can be the
last honour of the club. Everything is off at first. All people are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from sqlalchemy import select

from tests.test_refused_fields import named
from tests.test_register_honour_series import (
    ACTIVE,
    HONORARY,
    SUPPORTING,
    hold,
    listed,
    series,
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
    HonourIssuer,
    HonourState,
    RegisterHonour,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder import honours
from tutti.modules.mitglieder.honour_settings import (
    HonourSettings,
    honour_settings,
    set_honour_settings,
)
from tutti.modules.mitglieder.stats import counts
from tutti.modules.mitglieder.table_export import register_tables
from tutti.modules.mitglieder.values import create_value

FORMER = "Aktiv in einem anderen Verein"
SETTINGS = "/api/v1/g/beispiel/register/honour-settings"
VALUES = "/api/v1/g/beispiel/register/values"


def former_club(env: Env) -> None:
    """Adds a status for active years in another club.

    :param env: The test world.
    """
    create_value(
        env.db,
        env.group.account_id,
        ValueKind.STATUS,
        FORMER,
        meaning=StatusMeaning.ACTIVE,
        other_club=True,
    )
    env.db.commit()


def honour(
    env: Env,
    name: str,
    years: int,
    issuer: HonourIssuer = HonourIssuer.ASSOCIATION,
    basis: HonourBasis = HonourBasis.ACTIVE_YEARS,
    **more: object,
) -> None:
    """Adds an honour to the catalogue.

    :param env: The test world.
    :param name: Its name.
    :param years: The years of the rule.
    :param issuer: Who hands it out.
    :param basis: What the years count.
    :param more: Further parts of the rule.
    """
    honours.create_honour(
        env.db, env.group.account_id, name, issuer=issuer, basis=basis, years=years, **more
    )
    env.db.commit()


def rules(env: Env, **changes: bool) -> None:
    """Turns settings of the club on or off.

    :param env: The test world.
    :param changes: The settings to change.
    """
    set_honour_settings(env.db, env.group.account_id, **changes)
    env.db.commit()


# ---- time in another club (#1440) ---------------------------------------------------------


@pytest.mark.parametrize("own", [False, True])
def test_years_in_another_club_count_for_the_association_only(env: Env, own: bool) -> None:
    """28 years elsewhere and three here make thirty, for the club only without the switch."""
    former_club(env)
    honour(env, "Verband 30", 30)
    for years in (20, 30):
        honour(env, f"Verein {years}", years, HonourIssuer.CLUB, own_club_only=own)
    times(env, "Anna", (FORMER, 1996, 2023), (ACTIVE, 2024, None))

    of_the_club = [] if own else [("Anna", "Verein 20"), ("Anna", "Verein 30")]
    assert listed(env, 2026) == [("Anna", "Verband 30"), *of_the_club]
    # The list says since when somebody is in this club
    assert due(env, 2026)["due"][0]["joined"] == "2024-01-01"


@pytest.mark.parametrize("basis", [HonourBasis.ACTIVE_YEARS, HonourBasis.MEMBER_YEARS])
def test_time_in_both_clubs_at_once_counts_as_own_time(env: Env, basis: HonourBasis) -> None:
    """Twenty years here are twenty years, whatever ran elsewhere beside them."""
    former_club(env)
    honour(env, "Verein 20", 20, HonourIssuer.CLUB, basis, own_club_only=True)
    times(env, "Anna", (FORMER, 1990, 2015), (ACTIVE, 2007, None))

    assert listed(env, 2025) == []
    assert listed(env, 2026) == [("Anna", "Verein 20")]


def test_the_least_active_years_are_those_of_the_own_club_too(env: Env) -> None:
    """A rule for the whole membership leaves the other club out of both numbers."""
    former_club(env)
    total = HonourBasis.TOTAL_YEARS
    honour(env, "Verband 40", 40, basis=total, min_active_years=30)
    honour(env, "Verein 20", 20, HonourIssuer.CLUB, total, min_active_years=10, own_club_only=True)
    # Forty years, 25 of them here, but only 20 active ones and five of these here
    times(env, "Anna", (FORMER, 1987, 2001), (ACTIVE, 2002, 2006), (SUPPORTING, 2007, None))
    times(env, "Bernd", (ACTIVE, 1997, 2006), (SUPPORTING, 2007, None))

    assert listed(env, 2026) == [("Bernd", "Verein 20")]
    times(env, "Clara", (FORMER, 1977, 2001), (ACTIVE, 2002, 2006), (SUPPORTING, 2007, None))
    assert ("Clara", "Verband 40") in listed(env, 2026)


def test_whoever_is_only_in_another_club_is_due_for_nothing(env: Env) -> None:
    """The time there counts for members of this club, not on its own."""
    former_club(env)
    honour(env, "Verband 10", 10)
    times(env, "Anna", (FORMER, 2000, None))
    times(env, "Bernd", (ACTIVE, 2000, 2020), (FORMER, 2021, None))

    assert listed(env, 2026) == []


def test_the_outputs_count_the_own_club_only_too(env: Env) -> None:
    """Order list and laudation sheet name the counted years, also of a planned honour."""
    former_club(env)
    honour(env, "Verein 20", 20, HonourIssuer.CLUB, own_club_only=True)
    planned = times(env, "Anna", (FORMER, 1990, 2006), (ACTIVE, 2007, None))
    times(env, "Bernd", (FORMER, 1990, 2006), (ACTIVE, 2007, None))
    hold(env, planned, "Verein 20", HonourState.PLANNED)

    entries = honours.ceremony_entries(env.db, env.group.account_id, 2026)
    assert [(e.person.first_name, e.years, e.joined) for e in entries] == [
        ("Anna", 20, date(2007, 1, 1)),
        ("Bernd", 20, date(2007, 1, 1)),
    ]


def test_an_unknown_start_elsewhere_matters_where_that_time_counts(env: Env) -> None:
    """The years of the association are "at least", those of the club and the joining are known."""
    former_club(env)
    honour(env, "Verband 20", 20)
    honour(env, "Verein 20", 20, HonourIssuer.CLUB, own_club_only=True)
    times(env, "Anna", (FORMER, None, 2006), (ACTIVE, 2007, None))

    entries = due(env, 2026)["due"]
    assert {e["honour_name"]: e["incomplete"] for e in entries} == {
        "Verband 20": True,
        "Verein 20": False,
    }
    assert {e["joined"] for e in entries} == {"2007-01-01"}


def test_time_in_another_club_is_no_membership_in_the_figures(env: Env) -> None:
    """Whoever joins this year is a join, whatever they did elsewhere before; Bernd is no member."""
    former_club(env)
    year = today().year
    times(env, "Anna", (FORMER, 1990, year - 1), (ACTIVE, year, None))
    times(env, "Bernd", (FORMER, 1990, None))

    figures = counts(env.db, env.group)
    names = ("members", "active", "joined_year")
    assert [figures[f"mitglieder.{name}"] for name in names] == [1, 1, 1]


# ---- an active honour and the supporting steps (#1440) --------------------------------------


@pytest.mark.parametrize("covers", [False, True])
def test_an_active_honour_stands_for_supporting_steps_up_to_its_years(
    env: Env, covers: bool
) -> None:
    """Fifty active years awarded: with the setting no step for the whole membership follows."""
    series(env)
    honour(env, "Aktiv 50", 50)
    person = times(env, "Anna", (ACTIVE, 1970, 2019), (HONORARY, 2020, None))
    hold(env, person, "Aktiv 50", HonourState.AWARDED)
    rules(env, active_covers_supporting=covers)

    assert listed(env, 2026) == ([] if covers else [("Anna", "Gesamt 50")])


def test_a_lower_active_honour_leaves_the_higher_supporting_step(env: Env) -> None:
    """Thirty active years awarded, forty in all: the step of forty is due."""
    series(env, limit=None)
    honour(env, "Aktiv 30", 30)
    person = times(env, "Anna", (ACTIVE, 1987, 2016), (SUPPORTING, 2017, None))
    hold(env, person, "Aktiv 30", HonourState.AWARDED)
    rules(env, active_covers_supporting=True)

    assert listed(env, 2026) == [("Anna", "Gesamt 40")]


def test_an_active_honour_stands_for_the_steps_of_its_issuer_only(env: Env) -> None:
    """The one of the association takes nothing away from the club, and a planned one nothing."""
    series(env)
    series(env, HonourIssuer.CLUB)
    honour(env, "Aktiv 50", 50)
    anna = times(env, "Anna", (ACTIVE, 1977, 2016), (SUPPORTING, 2017, None))
    bernd = times(env, "Bernd", (ACTIVE, 1977, 2016), (SUPPORTING, 2017, None))
    hold(env, anna, "Aktiv 50", HonourState.AWARDED)
    hold(env, bernd, "Aktiv 50", HonourState.PLANNED)
    rules(env, active_covers_supporting=True)

    assert listed(env, 2026) == [
        ("Anna", "Verein Gesamt 50"),
        ("Bernd", "Gesamt 50"),
        ("Bernd", "Verein Gesamt 50"),
    ]


# ---- the honorary membership as the last honour (#1442) --------------------------------------


def both(env: Env, basis: HonourBasis = HonourBasis.ACTIVE_YEARS) -> None:
    """Adds one honour for 40 years of the association, the district and the club each.

    :param env: The test world.
    :param basis: What the years count.
    """
    for name, issuer in (
        ("Verband 40", HonourIssuer.ASSOCIATION),
        ("Kreis 40", HonourIssuer.DISTRICT),
        ("Verein 40", HonourIssuer.CLUB),
    ):
        honour(env, name, 40, issuer, basis)


@pytest.mark.parametrize("ends", [False, True])
@pytest.mark.parametrize("start", [2010, 2026, 2030])
def test_honorary_members_get_no_further_honours_of_the_club(
    env: Env, ends: bool, start: int
) -> None:
    """Active as well: the others still fall due. The status counts before its first day too."""
    both(env)
    person = times(env, "Anna", (ACTIVE, 1987, None))
    rules(env, honorary_ends_club_honours=ends)
    everything = [("Anna", "Kreis 40"), ("Anna", "Verband 40"), ("Anna", "Verein 40")]
    assert listed(env, 2026) == everything

    status(env, person, HONORARY, date(start, 7, 1), None, counts_for_honours=False)
    assert listed(env, 2026) == (everything[:2] if ends else everything)


def test_an_honorary_member_who_stopped_playing_gets_no_club_honour(env: Env) -> None:
    """The series for the whole membership is an honour of the club like any other."""
    series(env)
    series(env, HonourIssuer.CLUB)
    times(env, "Anna", (ACTIVE, 1980, 2016), (HONORARY, 2017, None))
    rules(env, honorary_ends_club_honours=True)

    assert listed(env, 2026) == [("Anna", "Gesamt 40")]


def test_club_honours_fall_due_again_after_the_honorary_membership(env: Env) -> None:
    """Whoever is no honorary member at the end of the year is a member like the others."""
    both(env)
    times(env, "Anna", (ACTIVE, 1987, None), (HONORARY, 2015, 2025))
    rules(env, honorary_ends_club_honours=True)

    assert ("Anna", "Verein 40") in listed(env, 2026)


def test_an_honorary_member_who_leaves_in_the_year_gets_no_club_honour(env: Env) -> None:
    """The last day in the club decides: Anna left as an honorary member, Bernd did not."""
    both(env)
    for name, start in (("Anna", 2015), ("Bernd", 2005)):
        person = times(env, name, (ACTIVE, 1980, None))
        end = date(2026, 6, 30)
        env.db.scalars(
            select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == person.id)
        ).one().valid_to = end
        honorary = end if name == "Anna" else date(2010, 12, 31)
        status(env, person, HONORARY, date(start, 1, 1), honorary, counts_for_honours=False)
        status(env, person, "Ausgetreten", date(2026, 7, 1), None, counts_for_honours=False)
    rules(env, honorary_ends_club_honours=True)

    clubs = [entry for entry in listed(env, 2026) if entry[1] == "Verein 40"]
    assert clubs == [("Bernd", "Verein 40")]


def test_planned_honours_stay_with_a_hint_and_can_be_entered(env: Env, settings: Settings) -> None:
    """Nothing is taken off by itself; the honour is still awarded by hand."""
    both(env)
    person = times(env, "Anna", (ACTIVE, 1987, None), (HONORARY, 2026, None))
    other = times(env, "Bernd", (ACTIVE, 1987, None))
    for member in (person, other):
        hold(env, member, "Verein 40", HonourState.PLANNED)
    hold(env, person, "Verband 40", HonourState.PLANNED)
    hint = "Ist inzwischen Ehrenmitglied"
    sign_in(env, settings)
    page = "/g/beispiel/register/honours"
    assert hint not in env.client.get(page, params={"year": 2026}).text

    rules(env, honorary_ends_club_honours=True)

    planned = due(env, 2026)["planned"]
    assert {(p["person_name"].split()[0], p["honour_name"]) for p in planned} == {
        ("Anna", "Verein 40"),
        ("Bernd", "Verein 40"),
        ("Anna", "Verband 40"),
    }
    settled = [p for p in planned if p["honorary_member"]]
    assert [(p["person_name"], p["honour_name"]) for p in settled] == [("Anna Muster", "Verein 40")]
    assert env.client.get(page, params={"year": 2026}).text.count(hint) == 1
    entry = env.db.scalars(select(RegisterHonour).where(RegisterHonour.name == "Verein 40")).one()
    answer = env.client.post(
        "/api/v1/g/beispiel/register/honours/award",
        json={
            "items": [{"person_id": str(person.id), "honour_id": str(entry.id)}],
            "year": 2026,
            "awarded_on": "2026-04-01",
        },
        headers=env.headers,
    )
    assert answer.status_code == 200


# ---- setting it up ---------------------------------------------------------------------------


def test_the_api_reads_and_changes_the_settings(env: Env) -> None:
    """Both are off at first, and a change leaves the other one alone."""
    off = {"active_covers_supporting": False, "honorary_ends_club_honours": False}
    assert env.client.get(SETTINGS, headers=env.headers).json() == off

    for name in off:
        off[name] = True
        answer = env.client.patch(SETTINGS, json={name: True}, headers=env.headers)
        assert (answer.status_code, answer.json()) == (200, off)
    tables = {t.name: t for t in register_tables(env.db, env.group).tables}
    assert tables["register_honour_settings"].rows == [off]


def test_the_settings_need_the_right_to_set_up(env: Env) -> None:
    """Whoever only reads the card index sees them and changes nothing."""
    env.give(COMMITTEE_KEY)

    assert env.client.get(SETTINGS, headers=env.headers).status_code == 200
    body = {"active_covers_supporting": True}
    assert env.client.patch(SETTINGS, json=body, headers=env.headers).status_code == 403


def test_the_api_stores_both_switches(env: Env) -> None:
    """One belongs to a rule by status, the other to a status; elsewhere they are refused."""
    rule = {"name": "Nadel", "basis": "member_years", "years": 10, "own_club_only": True}
    made = env.client.post(CATALOGUE, json=rule, headers=env.headers)
    assert (made.status_code, made.json()["own_club_only"]) == (201, True)
    path = f"{CATALOGUE}/{made.json()['id']}"
    # It goes with the basis it belongs to
    changed = env.client.patch(path, json={"basis": "function_years"}, headers=env.headers)
    assert changed.json()["own_club_only"] is False
    refused = env.client.patch(path, json={"own_club_only": True}, headers=env.headers)
    assert (refused.status_code, named(refused)) == (422, ["own_club_only"])

    value = {"kind": "status", "name": FORMER, "meaning": "active", "other_club": True}
    made = env.client.post(VALUES, json=value, headers=env.headers)
    assert (made.status_code, made.json()["other_club"]) == (201, True)
    path = f"{VALUES}/{made.json()['id']}"
    changed = env.client.patch(path, json={"other_club": False}, headers=env.headers)
    assert changed.json()["other_club"] is False
    refused = env.client.post(
        VALUES, json={"kind": "area", "name": "Horn", "other_club": True}, headers=env.headers
    )
    assert (refused.status_code, named(refused)) == (422, ["other_club"])


def test_the_pages_store_and_show_the_switches(env: Env, settings: Settings) -> None:
    """Unchecked boxes send nothing, so saving without them turns a switch off."""
    sign_in(env, settings)
    rule = {"name": "Nadel", "basis": "active_years", "years": "10"}
    env.client.post(CATALOGUE_PAGE, data={**rule, "own_club_only": "1"})
    row = env.db.scalars(select(RegisterHonour)).one()
    assert row.own_club_only
    assert "nur Zeit im eigenen Verein" in env.client.get(CATALOGUE_PAGE).text
    env.client.post(f"{CATALOGUE_PAGE}/{row.id}", data=rule)
    env.db.refresh(row)
    assert not row.own_club_only

    account = env.group.account_id
    names = ("active_covers_supporting", "honorary_ends_club_honours")
    env.client.post(f"{CATALOGUE_PAGE}/settings", data=dict.fromkeys(names, "1"))
    env.db.expire_all()
    assert honour_settings(env.db, account) == HonourSettings(True, True)
    env.client.post(f"{CATALOGUE_PAGE}/settings", data={})
    env.db.expire_all()
    assert honour_settings(env.db, account) == HonourSettings()

    values = "/g/beispiel/register/values"
    active = env.value(ValueKind.STATUS, ACTIVE)
    page = {"name": ACTIVE, "meaning": "active"}
    env.client.post(f"{values}/{active.id}", data={**page, "other_club": "1"})
    env.db.refresh(active)
    assert active.other_club
    env.client.post(f"{values}/{active.id}", data=page)
    env.db.refresh(active)
    assert not active.other_club


def test_a_new_club_marks_no_status_and_no_period(env: Env) -> None:
    """The default lists know no other club, so nobody's time is taken away."""
    times(env, "Anna", (ACTIVE, 2000, None))
    assert not env.db.scalars(select(RegisterValue).where(RegisterValue.other_club)).all()
    assert env.db.scalars(select(RegisterStatusPeriod)).one().counts_for_honours
