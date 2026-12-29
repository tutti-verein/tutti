# SPDX-License-Identifier: AGPL-3.0-or-later
"""Honorary members pay no fee where the legal entity says so (#1409).

One setting per legal entity instead of an exemption per person and kind. The status on the due day
decides, a family fee stays as long as somebody else is in the family, and what an honorary member
pays for others stays as well. Names and amounts are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from tests.fee_run_helpers import TODAY, Club
from tests.test_register_fee_entities import (  # noqa: F401
    BASE,
    NAME,
    WEB,
    add_friends,
    club,
    friends,
    served,
    sign,
    sign_in,
)
from tests.test_register_fee_runs import charges
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.models import (
    RegisterCreditor,
    RegisterFeeKind,
    RegisterPerson,
    RegisterSettings,
    RegisterStatusPeriod,
    StatusMeaning,
)
from tutti.modules.mitglieder import fees, people

LONG_AGO = date(2010, 1, 1)
DUE = date(2027, 2, 1)


def honorary(club: Club, first: str, since: date = LONG_AGO) -> RegisterPerson:
    """Stores an honorary member.

    :param club: The club.
    :param first: First name.
    :param since: First day of the status.
    :return: The person.
    """
    person = club.person(first)
    club.status(person, StatusMeaning.HONORARY, since)
    return person


def switch(club: Club, value: bool = True, books_id: uuid.UUID | None = None) -> None:
    """Turns the setting on or off.

    :param club: The club.
    :param value: The setting.
    :param books_id: The legal entity, the club itself when left out.
    """
    fees.set_honorary_exempt(club.db, club.account_id, value, books_id)


def charged(club: Club, *kinds: RegisterFeeKind) -> dict[str, Decimal]:
    """Works out what a run over some kinds would charge.

    :param club: The club.
    :param kinds: The kinds.
    :return: The sums by first name of the payer.
    """
    found = club.preview(club.draft(*kinds))
    return {each.payer.first_name: each.amount for each in found.positions}


def shown(club: Club, person: RegisterPerson) -> list[tuple[Decimal, bool]]:
    """Reads the fees of the master sheet.

    :param club: The club.
    :param person: The person.
    :return: Amount and whether it is free as an honorary member.
    """
    return [(row.amount, row.honorary) for row in fees.person_fees(club.db, person, TODAY)]


def test_only_the_setting_frees_honorary_members(club: Club) -> None:
    """Without it they pay like anybody, with it only they are free, also beside active."""
    yearly = club.kind()
    anna, bernd = honorary(club, "Anna"), honorary(club, "Bernd")
    club.status(bernd, StatusMeaning.ACTIVE, LONG_AGO)
    clara = club.person("Clara")
    club.status(clara, StatusMeaning.SUPPORTING, LONG_AGO)
    for person in (anna, bernd, clara):
        club.assign(person, yearly)

    assert set(charged(club, yearly)) == {"Anna", "Bernd", "Clara"}
    assert shown(club, anna) == [(Decimal("30.00"), False)]
    switch(club)
    found = club.preview(club.draft(yearly))
    assert [each.payer.first_name for each in found.positions] == ["Clara"]
    # Like an exemption: nothing somebody has to look at
    assert found.skipped == ()
    assert shown(club, anna) == shown(club, bernd) == [(Decimal("0.00"), True)]
    assert shown(club, clara) == [(Decimal("30.00"), False)]
    switch(club, False)
    assert set(charged(club, yearly)) == {"Anna", "Bernd", "Clara"}


@pytest.mark.parametrize(
    ("since", "until", "pays"),
    [
        (DUE, None, False),
        (date(2027, 2, 2), None, True),
        (LONG_AGO, DUE, False),
        (LONG_AGO, date(2027, 1, 31), True),
        (None, None, False),
    ],
)
def test_the_status_on_the_due_day_counts(
    club: Club, since: date | None, until: date | None, pays: bool
) -> None:
    """The first and the last day of the status are free, a day beside them is not."""
    switch(club)
    yearly = club.kind()
    anna = honorary(club, "Anna")
    club.assign(anna, yearly)
    period = club.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == anna.id)
    ).one()
    period.valid_from, period.valid_to = since, until
    club.db.flush()
    assert ("Anna" in charged(club, yearly)) is pays


def test_what_was_charged_stays(club: Club) -> None:
    """Turning the setting on later takes back no charge."""
    yearly = club.kind()
    club.assign(honorary(club, "Anna"), yearly)
    club.closed(yearly)
    switch(club)
    (charge,) = charges(club)
    assert charge.amount == Decimal("30.00")


def test_a_fee_that_is_over_keeps_its_amount(club: Club) -> None:
    """The sheet does not rewrite what somebody paid before they became an honorary member."""
    switch(club)
    yearly = club.kind()
    anna = honorary(club, "Anna", date(2022, 1, 1))
    club.assign(anna, yearly, valid_from=date(2015, 1, 1), valid_to=date(2020, 12, 31))
    club.assign(anna, yearly, valid_from=date(2026, 1, 1))
    assert shown(club, anna) == [(Decimal("0.00"), True), (Decimal("30.00"), False)]


def test_a_family_pays_while_somebody_else_belongs_to_it(club: Club) -> None:
    """The amount of the others counts, and without any others nothing is charged."""
    switch(club)
    family = club.kind("Familienbeitrag", "50.00", family=True)
    anna, bernd = honorary(club, "Anna"), club.person("Bernd")
    club.assign(anna, family, amount=Decimal("99.00"))
    second = club.assign(bernd, family, payer_person_id=anna.id)
    assert charged(club, family) == {"Anna": Decimal("50.00")}
    # Her own entry costs nothing, the fee comes from his
    assert shown(club, anna) == [(Decimal("0.00"), True)]
    assert shown(club, bernd) == [(Decimal("50.00"), False)]

    club.status(bernd, StatusMeaning.HONORARY, LONG_AGO)
    assert charged(club, family) == {}
    assert shown(club, anna) == shown(club, bernd) == [(Decimal("0.00"), True)]

    # A payer who is exempt by hand frees the whole family, as before
    club.db.delete(second)
    clara = club.person("Clara")
    club.assign(clara, family, exempt=True)
    club.assign(club.person("Dora"), family, payer_person_id=clara.id)
    assert charged(club, family) == {}


def test_fees_paid_for_others_stay(club: Club) -> None:
    """An honorary member who pays for somebody else pays only that."""
    switch(club)
    yearly = club.kind()
    anna, kim = honorary(club, "Anna"), club.person("Kim")
    club.assign(anna, yearly)
    club.assign(kim, yearly, payer_person_id=anna.id, amount=Decimal("12.00"))
    assert charged(club, yearly) == {"Anna": Decimal("12.00")}


def test_each_legal_entity_decides_for_itself(club: Club, friends: uuid.UUID) -> None:
    """The setting of the club frees nobody from the fee of the association and vice versa."""
    yearly = club.kind()
    support = club.kind("Förderbeitrag", "24.00", accounting_books_id=friends)
    anna = honorary(club, "Anna")
    club.assign(anna, yearly)
    club.assign(anna, support)
    switch(club)
    assert (charged(club, yearly), charged(club, support)) == ({}, {"Anna": Decimal("24.00")})
    switch(club, False)
    switch(club, True, friends)
    assert (charged(club, yearly), charged(club, support)) == ({"Anna": Decimal("30.00")}, {})
    assert sorted(shown(club, anna)) == [(Decimal("0.00"), True), (Decimal("30.00"), False)]


def test_who_pays_nothing_lacks_no_mandate(club: Club, friends: uuid.UUID) -> None:
    """The filter for missing mandates leaves out whoever is free as an honorary member.

    That also holds for the mandate of the club, which somebody without any fee does need.
    """
    support = club.kind("Förderbeitrag", "24.00", accounting_books_id=friends)
    anna = club.payer("Anna", support)
    club.status(anna, StatusMeaning.HONORARY, LONG_AGO)
    club.payer("Bernd", support)
    unsigned = {"mandate_reference": None, "mandate_date": None}
    clara = club.payer("Clara", support, **unsigned)
    club.status(clara, StatusMeaning.HONORARY, LONG_AGO)
    sign(club, clara, friends)
    dora = club.payer("Dora", club.kind(), **unsigned)
    club.status(dora, StatusMeaning.HONORARY, LONG_AGO)
    club.bank(club.person("Emil"), **unsigned)

    def lacking() -> set[str]:
        """Reads who the filter finds.

        :return: Their first names.
        """
        wanted = people.PeopleFilter(incomplete=people.Incomplete.MANDATE)
        page = people.list_people(club.db, club.account_id, wanted)
        return {row.person.first_name for row in page.rows}

    assert lacking() == {"Anna", "Bernd", "Dora", "Emil"}
    switch(club, True, friends)
    assert lacking() == {"Bernd", "Dora", "Emil"}
    switch(club)
    assert lacking() == {"Bernd", "Emil"}


def test_the_api_reads_and_sets_it(env: Env, served: Club) -> None:
    """Per legal entity, left out it stays, and the fee of a person says why it is free."""
    friends = str(add_friends(env.db, served.settings, served.account_id))
    anna = honorary(served, "Anna")
    served.assign(anna, served.kind())
    env.db.commit()

    def patch(**body: object) -> tuple[bool, list[bool]]:
        """Changes the settings.

        :param body: The fields.
        :return: The setting of the club and of every legal entity.
        """
        answer = env.client.patch(f"{BASE}/fee-settings", json=body, headers=env.headers)
        assert answer.status_code == 200, answer.text
        data = answer.json()
        return data["honorary_exempt"], [row["honorary_exempt"] for row in data["legal_entities"]]

    assert patch() == (False, [False, False])
    assert patch(books_id=friends, honorary_exempt=True) == (False, [False, True])
    assert patch(honorary_exempt=True) == (True, [True, True])
    assert patch(account_holder="Kasse") == (True, [True, True])
    (fee,) = env.client.get(f"{BASE}/people/{anna.id}/fees", headers=env.headers).json()
    assert (fee["amount"], fee["exempt"], fee["honorary_exempt"]) == ("0.00", False, True)
    assert patch(books_id=friends, honorary_exempt=False) == (True, [True, False])


def test_the_page_sets_it_and_the_sheet_says_so(env: Env, served: Club) -> None:
    """A tick per legal entity; without a tick the form turns it off, for a new club as well."""
    friends = add_friends(env.db, served.settings, served.account_id)
    anna = honorary(served, "Anna")
    served.assign(anna, served.kind())
    env.db.commit()
    sign_in(env, served.settings)

    def post(*exempt: object) -> tuple[bool, bool]:
        """Sends the form.

        :param exempt: The ticked legal entities.
        :return: The settings of the club and of the association.
        """
        answer = env.client.post(
            f"{WEB}/fee-kinds/honorary",
            data={"exempt": [str(each) for each in exempt]},
            follow_redirects=False,
        )
        assert answer.status_code == 303 and answer.headers["location"].endswith("#ehrenmitglieder")
        env.db.expire_all()
        return (
            env.db.get_one(RegisterSettings, served.account_id).honorary_exempt,
            env.db.get_one(RegisterCreditor, friends).honorary_exempt,
        )

    assert NAME in env.client.get(f"{WEB}/fee-kinds").text
    # An unknown legal entity changes nothing
    assert post(served.account_id, uuid.uuid4()) == (True, False)
    assert "beitragsfrei als Ehrenmitglied" in env.client.get(f"{WEB}/people/{anna.id}").text
    assert post(friends) == (False, True)
    assert "beitragsfrei als Ehrenmitglied" not in env.client.get(f"{WEB}/people/{anna.id}").text
    assert post() == (False, False)
