# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the information on a person's data (#724, part 3): collection, JSON and PDF.

All people are invented.
"""

import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_project, make_user
from tests.helpers import log_in
from tests.register_link_helpers import give_area, make_club, make_person
from tutti.config import Settings
from tutti.models import (
    AccountingDonation,
    AccountingDonor,
    AccountingExpenseClaim,
    AccountModuleGroup,
    ChangeGroup,
    CommitteeBirthday,
    DonationKind,
    Group,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningPerson,
    PlanningShiftDay,
    PlanningShiftRole,
    RegisterBankAccess,
    RegisterChangeNotice,
    RegisterPerson,
    Role,
    ShiftRoleKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import disclosure


def nothing(_permission: str) -> bool:
    """Stands for a member who may only edit the card index.

    :param _permission: Any other permission.
    :return: Always ``False``.
    """
    return False


def holding(*permissions: str) -> Callable[[str], bool]:
    """Stands for a member with some more permissions.

    :param permissions: The permissions.
    :return: What ``ctx.can`` would be.
    """
    return lambda permission: permission in permissions


def collected(
    db: Session, group: Group, person: RegisterPerson, *permissions: str
) -> tuple[dict[str, Any], dict[str, str]]:
    """Gathers the file of a person as JSON.

    :param db: Database session.
    :param group: The group the member asks from.
    :param person: The person.
    :param permissions: What the member may do besides editing the card index.
    :return: The sections, and what is missing with the reason.
    """
    _person, sections = disclosure.collect(db, group, person.id, holding(*permissions))
    data = disclosure.as_json(person, sections)["sections"]
    return data, {entry["what"]: entry["why"] for entry in data["missing"]}


def test_collect_lists_the_data_and_hides_fees_without_the_right(db_session: Session) -> None:
    """Master data, contacts and areas are in, bank and fees only with the right."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    person.street = "Hauptstraße 5"
    person.memo = "Notiztext"
    give_area(db_session, person, group, date(2020, 1, 1))
    db_session.commit()

    _person, sections = disclosure.collect(db_session, group, person.id, nothing)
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
    from tutti.models import RegisterRelation, RegisterValue, ValueKind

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

    _p, sections = disclosure.collect(db_session, group, person.id, nothing)
    data = disclosure.as_json(person, sections)["sections"]
    assert data["relations"][0]["kind"] == "Patenkind"
    assert data["loans"][0]["issued_on"] == "2026-12-01"
    assert "helpers" in data
    _c, child_sections = disclosure.collect(db_session, group, child.id, nothing)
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


def give_donation(db: Session, group: Group, person: RegisterPerson) -> None:
    """Enters a donor linked to a person with one donation.

    :param db: Database session.
    :param group: A group of the club.
    :param person: The person.
    """
    donor = AccountingDonor(
        account_id=group.account_id, person_id=person.id, name="Erika Muster", city="Musterhausen"
    )
    db.add(donor)
    db.flush()
    db.add(
        AccountingDonation(
            account_id=group.account_id,
            donor_id=donor.id,
            kind=DonationKind.MONEY,
            donated_on=date(2026, 5, 4),
            amount=Decimal("120.50"),
        )
    )
    db.commit()


def test_donations_need_the_right_to_read_the_books(db_session: Session) -> None:
    """With the right the donor and the donation are in, without it only a neutral note is."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    other = make_person(db_session, group.account, "6", "Kind")
    give_donation(db_session, group, person)

    data, missing = collected(db_session, group, person, "buchhaltung.lesen")
    assert data["donor"][0]["city"] == "Musterhausen"
    assert [(d["donated_on"], d["amount"]) for d in data["donations"]] == [("2026-05-04", "120.50")]
    assert not any(what.startswith("Buchhaltung") for what in missing)

    data, missing = collected(db_session, group, person)
    assert "donor" not in data
    assert "donations" not in data
    without_right = {w: why for w, why in missing.items() if w.startswith("Buchhaltung")}
    assert len(without_right) == 1
    # The note is the same for somebody who never gave anything
    _data, missing = collected(db_session, group, other)
    assert {w: why for w, why in missing.items() if w.startswith("Buchhaltung")} == without_right


def test_a_right_of_another_group_does_not_open_the_books(db_session: Session) -> None:
    """The books belong to their leading group: the same permission elsewhere shows nothing."""
    leading, other = make_club(db_session, "beispiel", "jugend")
    person = make_person(db_session, leading.account, "5", "Muster")
    db_session.add(
        AccountModuleGroup(
            account_id=leading.account_id, module_key="buchhaltung", group_id=leading.id
        )
    )
    give_donation(db_session, leading, person)

    data, missing = collected(db_session, other, person, "buchhaltung.lesen")
    assert "donations" not in data
    assert any("anderen Gruppe" in why for why in missing.values())
    data, _missing = collected(db_session, leading, person, "buchhaltung.lesen")
    assert "donations" in data


def test_committee_birthdays_are_found_by_name_and_day_in_one_group(db_session: Session) -> None:
    """A namesake with another birthday and the committee of another group stay out."""
    group, other = make_club(db_session, "beispiel", "jugend")
    person = make_person(db_session, group.account, "5", "Muster")
    person.birth_date = date(1966, 5, 4)
    db_session.add_all(
        [
            CommitteeBirthday(group_id=group.id, name="erika muster", day=date(2026, 5, 4), age=60),
            CommitteeBirthday(group_id=group.id, name="Erika Muster", day=date(2026, 6, 4), age=70),
            CommitteeBirthday(group_id=other.id, name="Erika Muster", day=date(2026, 5, 4), age=61),
        ]
    )
    db_session.commit()

    data, missing = collected(db_session, group, person, "ausschuss.lesen")
    assert [entry["age"] for entry in data["committee_birthdays"]] == ["60"]
    assert "Ausschuss: Protokolle und Themen" in missing
    assert "Ausschuss: Geburtstage der anderen Gruppen" in missing

    data, missing = collected(db_session, group, person)
    assert "committee_birthdays" not in data
    assert "Ausschuss: Geburtstage, Protokolle und Themen" in missing

    person.birth_date = None
    db_session.commit()
    _data, missing = collected(db_session, group, person, "ausschuss.lesen")
    assert "Ausschuss: Geburtstage" in missing


@pytest.fixture
def berlin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Runs a test in the time zone of Berlin, whatever the machine is set to."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("berlin")
def test_who_looked_at_the_bank_data_needs_the_log_right(db_session: Session) -> None:
    """Time and action are in with the right, in local time and without a name."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    looker = make_user(db_session, "Karla Kassier")
    db_session.add(
        RegisterBankAccess(
            account_id=group.account_id,
            person_id=person.id,
            user_id=looker.id,
            action="shown",
            at=datetime(2026, 12, 1, 22, 30, tzinfo=UTC),
        )
    )
    db_session.commit()

    data, missing = collected(db_session, group, person, "mitglieder.protokoll")
    (look,) = data["bank_access"]
    assert look["at"].startswith("2026-12-01T23:30")
    assert "Karla" not in str(data)
    assert "Zugriffe auf die Bankdaten" not in missing

    data, missing = collected(db_session, group, person)
    assert "bank_access" not in data
    assert "Zugriffe auf die Bankdaten" in missing


def test_own_expenses_and_change_notices_are_named(db_session: Session) -> None:
    """Expense claims of the login are counted, notes about own changes are listed."""
    (group,) = make_club(db_session, "beispiel")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, group.account, "5", "Muster", user)
    db_session.add_all(
        [
            AccountingExpenseClaim(
                account_id=group.account_id,
                number=1,
                user_id=user.id,
                member_name="Erika Muster",
                amount=Decimal("12.00"),
                spent_on=date(2026, 5, 4),
                purpose="Notenpapier",
                storage_key="test/bon.pdf",
                filename="bon.pdf",
                content_type="application/pdf",
                size=1,
            ),
            RegisterChangeNotice(
                account_id=group.account_id, person_id=person.id, part=ChangeGroup.CONTACT
            ),
        ]
    )
    db_session.commit()

    data, missing = collected(db_session, group, person, "buchhaltung.lesen")
    assert "Auslagen: 1" in missing
    assert len(data["change_notices"]) == 1
    _data, missing = collected(db_session, group, person)
    assert not any(what.startswith("Auslagen") for what in missing)


def test_the_route_asks_the_roles_of_the_group(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A keeper of the card index gets no donation, a keeper who also keeps the books does."""
    (group,) = make_club(db_session, "kapelle")
    switch_modules(db_session, group, {"mitglieder", "buchhaltung"})
    person = make_person(db_session, group.account, "9", "Muster")
    give_donation(db_session, group, person)
    url = f"/g/kapelle/register/people/{person.id}/disclosure.json"

    for name, roles, seen in (
        ("Mia Wart", ("mitglieder",), False),
        ("Kai Kassier", ("mitglieder", "kassier"), True),
    ):
        user = make_user(db_session, name)
        add_member(db_session, group, user, Role.MEMBER, extra_roles=roles)
        db_session.commit()
        log_in(client, user, settings)
        sections = client.get(url).json()["sections"]
        assert ("donations" in sections) is seen
        assert any(m["what"].startswith("Buchhaltung") for m in sections["missing"]) is not seen


def test_a_donor_of_another_person_with_the_same_login_stays_out(db_session: Session) -> None:
    """The login moved to another record; the donor still belongs to the first person."""
    (group,) = make_club(db_session, "beispiel")
    user = make_user(db_session, "Erika Muster")
    first = make_person(db_session, group.account, "5", "Muster")
    second = make_person(db_session, group.account, "6", "Kind", user)
    db_session.add_all(
        [
            AccountingDonor(
                account_id=group.account_id, person_id=first.id, user_id=user.id, name="Erste"
            ),
            AccountingDonor(account_id=group.account_id, user_id=user.id, name="Nur Login"),
        ]
    )
    db_session.commit()

    data, _missing = collected(db_session, group, second, "buchhaltung.lesen")
    assert [donor["name"] for donor in data["donor"]] == ["Nur Login"]


def test_duties_and_promised_cakes_of_a_helper_are_in(db_session: Session) -> None:
    """The shift plan and the list to bring point at the helper card of the person."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "5", "Muster")
    helper = PlanningPerson(group_id=group.id, last_name="Muster", register_person_id=person.id)
    project = make_project(db_session, group, "Sommerfest")
    db_session.add(helper)
    db_session.flush()
    day = PlanningShiftDay(group_id=group.id, project_id=project.id, day=date(2026, 7, 4))
    db_session.add(day)
    db_session.flush()
    kuchen = PlanningBringCategory(
        group_id=group.id, project_id=project.id, day_id=day.id, name="Kuchen"
    )
    db_session.add(kuchen)
    db_session.flush()
    db_session.add_all(
        [
            PlanningShiftRole(
                group_id=group.id,
                project_id=project.id,
                day_id=day.id,
                kind=ShiftRoleKind.FIRST,
                person_id=helper.id,
                role="Schlüssel",
            ),
            PlanningBringPledge(
                group_id=group.id, category_id=kuchen.id, person_id=helper.id, variety="Käsekuchen"
            ),
        ]
    )
    db_session.commit()

    data, _missing = collected(db_session, group, person)
    assert data["helper_roles"][0]["role"] == "Schlüssel"
    assert data["bring_pledges"][0]["variety"] == "Käsekuchen"
