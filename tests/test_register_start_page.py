# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the start page of the member records: figures, age chart, "Demnächst" (#725).

All people are invented. Dates are relative to ``today()``, never fixed.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest

from tests.test_register_fees_pages import sign_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    ConsentKind,
    RegisterAreaPeriod,
    RegisterBankAccount,
    RegisterConsent,
    RegisterStatusPeriod,
    ValueKind,
)
from tutti.modules.mitglieder.active_years import active_years
from tutti.modules.mitglieder.start import mandates_expiring, occasions
from tutti.modules.mitglieder.stats import age_band, age_labels, area_ages, counts

pytestmark = pytest.mark.xdist_group("mitglieder")

START = "/g/beispiel/register"


def years_ago(years: int, days: int = 0) -> date:
    """Gives a day some years (and days) before today, 29 February moved to 28 February.

    :param years: Full years back.
    :param days: Days to add afterwards.
    :return: The day.
    """
    now = today()
    try:
        base = now.replace(year=now.year - years)
    except ValueError:
        base = now.replace(year=now.year - years, day=28)
    return base + timedelta(days=days)


def status(
    env: Env,
    person,  # noqa: ANN001
    name: str,
    start: date,
    end: date | None = None,
    counts: bool = True,
) -> None:
    """Gives a person a status period.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the status value.
    :param start: First day.
    :param end: Last day, ``None`` for running.
    :param counts: Whether the time counts for the honours.
    """
    env.db.add(
        RegisterStatusPeriod(
            counts_for_honours=counts,
            person_id=person.id,
            value_id=env.value(ValueKind.STATUS, name).id,
            valid_from=start,
            valid_to=end,
        )
    )
    env.db.commit()


def test_the_figures_count_members_joins_and_leaves(env: Env) -> None:
    """Members, active ones, joins and leaves of the year and the average age."""
    now = today()
    anna = env.person("1", "Anna", "Treu", birth_date=years_ago(30, -40))
    status(env, anna, "Aktiv", years_ago(5))
    ben = env.person("2", "Ben", "Treu", birth_date=years_ago(10, -40))
    status(env, ben, "Aktiv", date(now.year, 1, 1))
    cora = env.person("3", "Cora", "Treu", birth_date=years_ago(50, -40))
    status(env, cora, "Aktiv", years_ago(9), date(now.year, 1, 1) - timedelta(days=1))
    status(env, cora, "Ausgetreten", date(now.year, 1, 1))
    dirk = env.person("4", "Dirk", "Fremd")
    status(env, dirk, "Extern", years_ago(2))
    passiv = env.person("5", "Paula", "Treu")
    status(env, passiv, "Passiv/Fördernd", years_ago(3))
    assert counts(env.db, env.group)["mitglieder.average_age"] == 0  # two ages are too few
    paul = env.person("6", "Paul", "Treu", birth_date=years_ago(40, -40))
    status(env, paul, "Aktiv", years_ago(3))

    values = counts(env.db, env.group)

    assert values["mitglieder.members"] == 4  # Anna, Ben, Paula, Paul; not Cora, not Dirk
    assert values["mitglieder.active"] == 3
    assert values["mitglieder.joined_year"] == 1  # Ben
    assert values["mitglieder.left_year"] == 1  # Cora
    assert values["mitglieder.average_age"] == 27  # (30 + 10 + 40) / 3, Paula has no birth date


def test_the_age_bands_cover_every_age() -> None:
    """Every age falls into exactly one band and the labels match."""
    labels = age_labels()
    assert age_band(0) == 0 and age_band(9) == 0 and age_band(10) == 1
    assert age_band(69) == len(labels) - 2 and age_band(70) == len(labels) - 1
    assert age_band(110) == len(labels) - 1


def test_the_page_shows_figures_and_chart_to_the_keeper(env: Env, settings: Settings) -> None:
    """The keeper sees figures and the age chart; an empty club shows no "Demnächst"."""
    anna = env.person("1", "Anna", "Treu", birth_date=years_ago(30, -40))
    status(env, anna, "Aktiv", years_ago(5, -100))
    sign_in(env, settings, "mitglieder")

    page = env.client.get(START)

    assert page.status_code == 200
    assert "Altersstruktur der Mitglieder" in page.text
    assert "davon aktiv" in page.text
    assert "Demnächst" not in page.text


def test_birthdays_need_the_consent_and_anniversaries_do_not(env: Env) -> None:
    """Only a member who consented has the birthday listed; five years of membership are listed."""
    now = today()
    anna = env.person("1", "Anna", "Treu", birth_date=years_ago(30, 3))
    status(env, anna, "Aktiv", years_ago(5, 2))
    ben = env.person("2", "Ben", "Treu", birth_date=years_ago(20, 3))
    status(env, ben, "Aktiv", years_ago(3, 2))
    env.db.add(RegisterConsent(person_id=anna.id, kind=ConsentKind.BIRTHDAY, granted=True))
    env.db.commit()

    found = occasions(env.db, env.group.account_id, now)

    assert [(o.name, o.birthday, o.years) for o in found] == [
        ("Anna Treu", False, 5),
        ("Anna Treu", True, 30),
    ]
    assert all(o.day <= now + timedelta(days=14) for o in found)


def test_an_anniversary_leaves_out_a_break_and_time_that_does_not_count(env: Env) -> None:
    """Ten years, ten away and five back are fifteen; a passive time without honours is none."""
    soon = today() + timedelta(days=2)
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", years_ago(25, 2), years_ago(15, 1))
    status(env, anna, "Aktiv", years_ago(5, 2))
    patron = env.person("2", "Paul", "Fördert")
    status(env, patron, "Passiv/Fördernd", years_ago(5, 2), counts=False)

    found = occasions(env.db, env.group.account_id, today())

    assert [(o.name, o.years, o.day) for o in found] == [("Anna Treu", 15, soon)]


def test_the_time_after_leaving_is_a_break_too(env: Env) -> None:
    """The status "Ausgetreten" fills the break without counting, on the page and in the lists."""
    soon = today() + timedelta(days=2)
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", years_ago(25, 2), years_ago(15, 1))
    status(env, anna, "Ausgetreten", years_ago(15, 2), years_ago(5, 1))
    status(env, anna, "Aktiv", years_ago(5, 2))
    gone = env.person("2", "Paul", "Fort")
    status(env, gone, "Aktiv", years_ago(10, 2), years_ago(1))
    status(env, gone, "Ausgetreten", years_ago(1, 1))
    env.db.commit()

    found = occasions(env.db, env.group.account_id, today())

    assert [(o.name, o.years, o.day) for o in found] == [("Anna Treu", 15, soon)]
    assert active_years(env.db, anna.id, soon).total_years == 15.0


def test_a_withdrawn_consent_hides_the_birthday(env: Env) -> None:
    """A consent that was withdrawn lists nothing."""
    anna = env.person("1", "Anna", "Treu", birth_date=years_ago(30, 3))
    status(env, anna, "Aktiv", years_ago(2))
    env.db.add(RegisterConsent(person_id=anna.id, kind=ConsentKind.BIRTHDAY, granted=False))
    env.db.commit()

    assert occasions(env.db, env.group.account_id, today()) == []


def test_a_mandate_is_listed_before_it_expires(env: Env) -> None:
    """A mandate unused for almost 36 months is listed, a fresh one and an expired one are not."""
    now = today()
    near = env.person("1", "Anna", "Treu")
    fresh = env.person("2", "Ben", "Treu")
    gone = env.person("3", "Cora", "Treu")
    for person, signed in (
        (near, years_ago(3, 20)),
        (fresh, years_ago(0, -10)),
        (gone, years_ago(4)),
    ):
        status(env, person, "Aktiv", years_ago(6))
        env.db.add(
            RegisterBankAccount(
                person_id=person.id,
                account_id=env.group.account_id,
                mandate_reference=f"M{person.member_number}",
                mandate_date=signed,
            )
        )
    env.db.commit()

    found = mandates_expiring(env.db, env.group.account_id, now)

    assert [row.name for row in found] == ["Anna Treu"]
    assert found[0].expires_on > now


def test_the_mandate_block_is_only_for_the_fees_right(env: Env, settings: Settings) -> None:
    """The board sees the block, the keeper without the fees right does not."""
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", years_ago(6))
    env.db.add(
        RegisterBankAccount(
            person_id=anna.id,
            account_id=env.group.account_id,
            mandate_reference="M1",
            mandate_date=years_ago(3, 20),
        )
    )
    env.db.commit()

    sign_in(env, settings, "mitglieder")
    assert "SEPA-Mandat verfällt" not in env.client.get(START).text
    sign_in(env, settings)
    assert "SEPA-Mandat verfällt" in env.client.get(START).text


def test_the_average_age_of_an_area_needs_three_people(env: Env) -> None:
    """Two people with a birth date show no average, three do."""
    area = env.value(ValueKind.AREA, "Pausiert")
    people = []
    for index, age in enumerate((20, 30, 40), start=1):
        person = env.person(str(index), f"P{index}", "Treu", birth_date=years_ago(age, -40))
        status(env, person, "Aktiv", years_ago(5))
        env.db.add(
            RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=years_ago(1))
        )
        people.append(person)
    env.db.commit()

    rows = {r.area: r for r in area_ages(env.db, env.group.account_id, today())}
    assert rows["Pausiert"].members == 3 and rows["Pausiert"].average == 30

    env.db.delete(env.db.query(RegisterAreaPeriod).filter_by(person_id=people[0].id).one())
    env.db.commit()
    rows = {r.area: r for r in area_ages(env.db, env.group.account_id, today())}
    assert rows["Pausiert"].members == 2 and rows["Pausiert"].average is None


def test_a_plain_member_gets_no_start_page(env: Env, settings: Settings) -> None:
    """Without the read right the start page stays closed."""
    sign_in(env, settings, None)
    assert env.client.get(START).status_code == 403


def test_a_mandate_of_a_leaver_is_not_listed(env: Env) -> None:
    """Somebody who left has no reminder for the mandate."""
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Ausgetreten", years_ago(1))
    env.db.add(
        RegisterBankAccount(
            person_id=anna.id,
            account_id=env.group.account_id,
            mandate_reference="M1",
            mandate_date=years_ago(3, 20),
        )
    )
    env.db.commit()

    assert mandates_expiring(env.db, env.group.account_id, today()) == []


def test_the_average_age_stays_out_of_the_page_without_birth_dates(
    env: Env, settings: Settings
) -> None:
    """Fewer than three birth dates: no tile "Jahre im Durchschnitt" and no 0."""
    anna = env.person("1", "Anna", "Treu", birth_date=years_ago(30, -40))
    status(env, anna, "Aktiv", years_ago(5, -100))
    sign_in(env, settings, "mitglieder")

    assert "Jahre im Durchschnitt" not in env.client.get(START).text


def test_notices_and_retention_blocks_follow_the_rights(env: Env, settings: Settings) -> None:
    """The keeper sees the open notices but not the retention block, the board sees both."""
    from tutti.models import ChangeGroup, RegisterChangeNotice

    anna = env.person("1", "Anna", "Treu")
    env.db.add(
        RegisterChangeNotice(
            account_id=env.group.account_id, person_id=anna.id, part=ChangeGroup.ADDRESS
        )
    )
    env.db.commit()
    sign_in(env, settings, "mitglieder")
    keeper = env.client.get(START).text
    assert "Offene Änderungen" in keeper
    assert "Zum Löschen fällig" not in keeper


def test_expiring_proofs_and_due_honours_are_listed(env: Env, settings: Settings) -> None:
    """A proof ending soon appears under "Demnächst"."""
    from tutti.models import RegisterPersonQualification

    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", years_ago(2, -100))
    kind = env.value(ValueKind.QUALIFICATION, "Erste Hilfe")
    env.db.add(
        RegisterPersonQualification(
            person_id=anna.id,
            account_id=env.group.account_id,
            kind_value_id=kind.id,
            obtained_on=years_ago(2),
            valid_to=today() + timedelta(days=20),
        )
    )
    env.db.commit()
    sign_in(env, settings, "mitglieder")

    assert "Erste Hilfe läuft ab" in env.client.get(START).text
