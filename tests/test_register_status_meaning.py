# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules of the card index follow the meaning of a status, never its name (#1066).

The clubs here gave "Aktiv" and "Ausgetreten" each other's meaning. Whoever still looked at the
name would be wrong everywhere: in the honours, birthdays, proofs, helpers and the proposals of
the forms. All people are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group
from tests.test_register_birthdays import member, turn_day
from tests.test_register_honours import catalogue, due_names
from tests.test_register_honours import status as give_status
from tests.test_register_honours_pages import sign_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tests.test_register_qualifications import OVERVIEW, enter
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, RegisterStatusPeriod, RegisterValue, StatusMeaning, ValueKind
from tutti.modules import switch_modules
from tutti.modules.ausschuss.register_birthdays import register_birthdays
from tutti.modules.mitglieder.membership_sync import ensure_adoption_status
from tutti.modules.mitglieder.register import ensure_default_values, ensure_non_member_statuses
from tutti.modules.mitglieder.relations import ensure_external_status
from tutti.modules.organisation.register_link import candidates


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates a group with the modules that read the card index and the default statuses.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadtkapelle")
    switch_modules(db_session, created, {"ausschuss", "mitglieder", "organisation"})
    ensure_default_values(db_session, created.account)
    db_session.commit()
    return created


def statuses(db: Session, group: Group) -> dict[str, RegisterValue]:
    """Reads the status list of a club.

    :param db: Database session.
    :param group: A group of the club.
    :return: The values by name.
    """
    rows = db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id, RegisterValue.kind == ValueKind.STATUS
        )
    )
    return {row.name: row for row in rows}


def swap(db: Session, group: Group) -> None:
    """Lets "Aktiv" mean that a person left and "Ausgetreten" that they are active.

    :param db: Database session.
    :param group: A group of the club.
    """
    found = statuses(db, group)
    found["Aktiv"].meaning = StatusMeaning.LEFT
    found["Ausgetreten"].meaning = StatusMeaning.ACTIVE
    db.commit()


def test_a_status_called_extern_that_means_something_else_is_not_taken(
    db_session: Session, group: Group
) -> None:
    """A parent never becomes a member because of a name; the new status gets a free one."""
    extern = statuses(db_session, group)["Extern"]
    assert ensure_external_status(db_session, group.account_id).id == extern.id
    extern.name = "Angehörige"
    db_session.flush()
    assert ensure_external_status(db_session, group.account_id).id == extern.id

    extern.name, extern.meaning = "EXTERN", None
    db_session.flush()
    made = ensure_external_status(db_session, group.account_id)

    assert (made.name, made.meaning) == ("Extern (2)", StatusMeaning.EXTERNAL)
    assert made.position == max(row.position for row in statuses(db_session, group).values())
    assert ensure_external_status(db_session, group.account_id).id == made.id


def test_the_status_of_taken_in_members_goes_by_the_meaning(
    db_session: Session, group: Group
) -> None:
    """The active one under any name, else a membership, never a leaving or a non-member."""
    swap(db_session, group)
    found = ensure_adoption_status(db_session, group.account_id)
    assert found is not None and found.name == "Ausgetreten"

    found.archived = True
    db_session.flush()
    other = ensure_adoption_status(db_session, group.account_id)
    assert other is not None and other.meaning == StatusMeaning.SUPPORTING


def test_renamed_non_member_statuses_are_not_added_again(db_session: Session, group: Group) -> None:
    """A club that renamed "Gast" gets no second one; one that lost the meaning keeps its name."""
    found = statuses(db_session, group)
    found["Gast"].name = "Besuch"
    found["Aushilfe"].name = "Verstärkung"
    before = len(found)
    db_session.flush()

    ensure_non_member_statuses(db_session, group.account)

    assert len(statuses(db_session, group)) == before


def test_the_dialog_for_a_new_person_proposes_the_active_status(
    env: Env, settings: Settings
) -> None:
    swap(env.db, env.group)
    active = statuses(env.db, env.group)["Ausgetreten"]
    sign_in(env, settings)

    page = env.client.get("/g/beispiel/register/people").text

    assert f'<option value="{active.id}" selected>Ausgetreten</option>' in page


def test_honours_count_the_years_of_members_by_the_meaning(env: Env) -> None:
    swap(env.db, env.group)
    bronze = catalogue(env)["Verbandsehrennadel Bronze"].name
    give_status(
        env,
        env.person("1", "Anna", "Treu"),
        "Ausgetreten",
        date(2000, 1, 1),
        None,
        counts_for_honours=True,
    )
    give_status(
        env,
        env.person("2", "Ben", "Fort"),
        "Aktiv",
        date(2000, 1, 1),
        None,
        counts_for_honours=True,
    )

    assert due_names(env, 2030, bronze) == ["Anna Treu"]


def test_proofs_of_people_who_left_are_skipped_by_the_meaning(env: Env) -> None:
    swap(env.db, env.group)
    for number, name, status in (("1", "Treu", "Ausgetreten"), ("2", "Fort", "Aktiv")):
        person = env.person(number, "Anna", name)
        give_status(env, person, status, date(2000, 1, 1), None)
        enter(env, person, "Erste Hilfe", date(2020, 1, 1), today() + timedelta(days=5))

    answer = env.client.get(OVERVIEW, params={"state": "expiring"}, headers=env.headers)

    assert [row["person_name"] for row in answer.json()["items"]] == ["Anna Treu"]


def test_birthdays_and_helpers_leave_out_who_left_by_the_meaning(
    db_session: Session, group: Group
) -> None:
    """The committee congratulates members, Organisation offers people of today."""
    swap(db_session, group)
    stays = member(db_session, group, "Treu", 50, status="Ausgetreten")
    member(db_session, group, "Fort", 60, status="Aktiv")
    guest = member(db_session, group, "Gast", 70, status="Gast")
    db_session.commit()

    listed = register_birthdays(db_session, group, turn_day(), turn_day())

    assert [entry.name for entry in listed] == ["Erika Treu"]
    assert {key for key, _name in candidates(db_session, group)} == {stays.id, guest.id}


def test_a_new_name_changes_nothing_for_those_who_have_the_status(
    db_session: Session, group: Group
) -> None:
    """A club that calls the leaving "Ehemalig" does not get its former members back."""
    gone = member(db_session, group, "Fort", 50, status="Ausgetreten")
    statuses(db_session, group)["Ausgetreten"].name = "Ehemalig"
    db_session.commit()

    assert db_session.scalar(
        select(RegisterStatusPeriod.id).where(RegisterStatusPeriod.person_id == gone.id)
    )
    assert register_birthdays(db_session, group, turn_day(), turn_day()) == []
    assert candidates(db_session, group) == []
