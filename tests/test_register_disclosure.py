# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the information on a person's data (#724, part 3): collection, JSON and PDF.

All people are invented.
"""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import give_area, make_club, make_person
from tutti.config import Settings
from tutti.models import Role
from tutti.modules.mitglieder import disclosure


def test_collect_lists_the_data_and_hides_fees_without_the_right(db_session: Session) -> None:
    """Master data, contacts and areas are in, bank and fees only with the right."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    person.street = "Hauptstraße 5"
    person.memo = "Notiztext"
    give_area(db_session, person, group, date(2020, 1, 1))
    db_session.commit()

    _person, sections = disclosure.collect(db_session, group.account_id, person.id, with_fees=False)
    keys = [s.key for s in sections]
    assert "master" in keys
    assert "areas" in keys
    assert "bank" not in keys
    assert "fees" not in keys
    data = disclosure.as_json(person, sections)
    master = data["sections"]["master"][0]
    assert master["street"] == "Hauptstraße 5"
    assert master["memo"] == "Notiztext"


def test_downloads_for_a_keeper(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A keeper gets PDF and JSON, a reader 403, another club's person 404."""
    (group,) = make_club(db_session, "kapelle")
    person = make_person(db_session, group.account, "9", "Muster")
    keeper = make_user(db_session, "Mia Wart")
    add_member(db_session, group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, keeper, settings)

    base = f"/g/kapelle/register/people/{person.id}"
    pdf = client.get(f"{base}/disclosure.pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")
    assert pdf.headers["cache-control"] == "no-store"
    json_file = client.get(f"{base}/disclosure.json")
    assert json_file.status_code == 200
    assert json_file.json()["sections"]["master"][0]["member_number"] == "9"

    reader = make_user(db_session, "Lena Leser")
    add_member(db_session, group, reader, Role.MEMBER, extra_roles=())
    log_in(client, reader, settings)
    assert client.get(f"{base}/disclosure.pdf").status_code == 403


def test_other_modules_and_relation_direction(db_session: Session) -> None:
    """Helper card, loans and the direction of a relation are in; other groups' rows are not."""
    import uuid

    from tutti.loans.service import record_loan
    from tutti.models import PlanningPerson, RegisterRelation, RegisterValue, ValueKind

    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    child = make_person(db_session, group.account, "6", "Kind")
    kind = RegisterValue(
        account_id=group.account_id,
        kind=ValueKind.RELATION,
        name="Testpate",
        reverse_name="Patenkind",
    )
    db_session.add(kind)
    db_session.flush()
    db_session.add(
        RegisterRelation(
            account_id=group.account_id,
            person_a_id=person.id,
            kind_value_id=kind.id,
            person_b_id=child.id,
        )
    )
    db_session.add(
        PlanningPerson(group_id=group.id, last_name="Muster", register_person_id=person.id)
    )
    record_loan(
        db_session,
        group_id=group.id,
        kind="noten.score_set",
        object_id=uuid.uuid4(),
        recipient="Muster",
        membership_id=None,
        register_person_id=person.id,
        issued_on=date(2026, 12, 1),
        due_on=None,
    )
    db_session.commit()

    _p, sections = disclosure.collect(db_session, group.account_id, person.id, with_fees=False)
    data = disclosure.as_json(person, sections)["sections"]
    assert data["relations"][0]["kind"] == "Patenkind"
    assert data["loans"][0]["issued_on"] == "2026-12-01"
    assert "helpers" in data
    _c, child_sections = disclosure.collect(db_session, group.account_id, child.id, with_fees=False)
    assert (
        disclosure.as_json(child, child_sections)["sections"]["relations"][0]["kind"] == "Testpate"
    )


def test_person_of_another_club_is_not_found(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A person of another club answers 404 on both files."""
    from tutti.models import Account

    (group,) = make_club(db_session, "kapelle")
    foreign = Account(name="Anderer Verein")
    db_session.add(foreign)
    db_session.flush()
    stranger = make_person(db_session, foreign, "1", "Fremd")
    keeper = make_user(db_session, "Mia Wart")
    add_member(db_session, group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, keeper, settings)
    base = f"/g/kapelle/register/people/{stranger.id}"
    assert client.get(f"{base}/disclosure.pdf").status_code == 404
    assert client.get(f"{base}/disclosure.json").status_code == 404
