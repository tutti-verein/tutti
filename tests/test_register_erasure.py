# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the retention periods and the erasure of leavers (#724, part 2).

A person who left is due once the period of the club is over; erasing clears the personal data,
also in the history of the object, and keeps the chronicle when the club wants it. All people are
invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import keeper_context, make_club, make_person
from tests.test_register_leaving import status_value
from tutti.config import Settings
from tutti.history.service import add_correction, record_event
from tutti.models import (
    Account,
    ConsentKind,
    FieldKind,
    Group,
    ObjectEvent,
    RegisterConsent,
    RegisterContact,
    RegisterField,
    RegisterFieldValue,
    RegisterHonour,
    RegisterPerson,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules.mitglieder import erasure, periods
from tutti.modules.mitglieder.history import PERSON_HISTORY_KIND, PERSON_KIND
from tutti.modules.mitglieder.people import (
    RegisterPersonError,
    create_person,
    delete_person,
    update_person,
)

LEFT = date(2024, 1, 1)
LATER = date(2026, 12, 18)


def leave(db: Session, group: Group, person: RegisterPerson, status: str, day: date | None) -> None:
    """Gives a person a leaving status from a day.

    :param db: Database session.
    :param group: The group of the club.
    :param person: The person.
    :param status: Name of the status.
    :param day: First day of the status, ``None`` when nobody knows it.
    """
    value = status_value(db, group.account_id, status)
    periods.add_period(
        db, keeper_context(db, group), person, "status", ref_id=value.id, valid_from=day
    )
    db.commit()


def test_due_follows_the_retention_periods(db_session: Session) -> None:
    """Left people are due after 24 months, the deceased only when a period is set."""
    (group,) = make_club(db_session, "beispiel")
    gone = make_person(db_session, group.account, "1", "Gegangen")
    dead = make_person(db_session, group.account, "2", "Verstorben")
    recent = make_person(db_session, group.account, "3", "Neu")
    leave(db_session, group, gone, "Ausgetreten", LEFT)
    leave(db_session, group, dead, "Verstorben", LEFT)
    leave(db_session, group, recent, "Ausgetreten", date(2026, 6, 1))

    due = erasure.due_people(db_session, group.account_id, LATER)
    assert [entry.person.last_name for entry in due] == ["Gegangen"]
    assert due[0].due_on == date(2026, 1, 1)

    erasure.set_retention(db_session, group.account_id, 24, 12, True)
    names = [e.person.last_name for e in erasure.due_people(db_session, group.account_id, LATER)]
    assert names == ["Verstorben", "Gegangen"]
    assert erasure.due_people(db_session, group.account_id, date(2024, 12, 1)) == []


def test_retention_is_validated(db_session: Session) -> None:
    """Periods outside the allowed range are refused with the field named."""
    (group,) = make_club(db_session, "beispiel")
    with pytest.raises(RegisterPersonError) as error:
        erasure.set_retention(db_session, group.account_id, 0, None, True)
    assert error.value.field == "left_months"
    with pytest.raises(RegisterPersonError) as error:
        erasure.set_retention(db_session, group.account_id, 24, 5000, True)
    assert error.value.field == "deceased_months"


def test_erase_clears_data_and_history(db_session: Session, settings: Settings) -> None:
    """After the erasure the fields are gone, also from the history; the chronicle stays."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    person = make_person(db_session, group.account, "7", "Gegangen")
    person.street = "Hauptstraße 5"
    person.memo = "Allergie gegen Nüsse"
    person.no_honours = True
    person.birth_date = date(1980, 5, 5)
    db_session.add(RegisterContact(person_id=person.id, kind="email", value="x@example.org"))
    db_session.flush()
    record_event(
        db_session,
        group_id=group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={
            "street": ["Alt 1", "Hauptstraße 5"],
            "last_name": ["Mädchen", "Gegangen"],
            "fees": ["", "Vollbeitrag"],
            "consent_photo_web": ["", "erteilt"],
            "statuses": ["", "Aktiv seit 2001"],
            "no_honours": [False, True],
        },
    )
    leave(db_session, group, person, "Ausgetreten", LEFT)

    erasure.erase_person(db_session, ctx, person, settings)
    db_session.commit()

    db_session.refresh(person)
    assert (person.street, person.memo, person.birth_date) == ("", "", None)
    assert person.member_number == "7"
    assert person.last_name == "Gegangen"
    assert person.erased_on is not None
    assert not db_session.scalars(select(RegisterContact)).all()
    dump = str([e.data for e in db_session.scalars(select(ObjectEvent))])
    assert "Hauptstraße" not in dump
    for gone in ("Alt 1", "Mädchen", "Vollbeitrag", "erteilt"):
        assert gone not in dump
    assert "Aktiv seit 2001" in dump, "the chronicle keeps the periods"
    # Else the person would be due again in the lists of earlier years (#1410)
    assert person.no_honours and "'no_honours': [False, True]" in dump
    assert erasure.due_people(db_session, group.account_id, LATER) == []


def test_erasing_a_guardian_renumbers_the_child(db_session: Session, settings: Settings) -> None:
    """The relation goes with the data, so the app learns that a guardian is missing (#1425)."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    guardian = make_person(db_session, group.account, "7", "Gegangen")
    child = make_person(db_session, group.account, "8", "Kind")
    kind = RegisterValue(
        account_id=group.account_id, kind=ValueKind.RELATION, name="Vormund", guardian=True
    )
    db_session.add(kind)
    db_session.flush()
    db_session.add(
        RegisterRelation(
            account_id=group.account_id,
            person_a_id=guardian.id,
            kind_value_id=kind.id,
            person_b_id=child.id,
        )
    )
    leave(db_session, group, guardian, "Ausgetreten", LEFT)
    db_session.refresh(child)
    before = child.change_seq

    erasure.erase_person(db_session, ctx, guardian, settings)
    db_session.commit()
    db_session.refresh(child)

    assert db_session.scalars(select(RegisterRelation)).all() == []
    assert child.change_seq > before


def test_the_rule_for_the_dead_goes_before_the_one_for_leavers(db_session: Session) -> None:
    """Who left and then died stays for the chronicle, whatever the shorter period says (#1067)."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "1", "Beides")
    for name, day in (("Ausgetreten", LEFT), ("Verstorben", date(2025, 1, 1))):
        db_session.add(
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=status_value(db_session, group.account_id, name).id,
                valid_from=day,
            )
        )
    db_session.commit()

    assert erasure.due_people(db_session, group.account_id, LATER) == []
    erasure.set_retention(db_session, group.account_id, 24, 12, True)
    (entry,) = erasure.due_people(db_session, group.account_id, LATER)
    assert (entry.status, entry.due_on) == ("Verstorben", date(2026, 1, 1))


def test_deleting_a_person_leaves_no_value_in_the_history(
    db_session: Session, settings: Settings
) -> None:
    """Only the member number stays, whether deleted by hand or without a chronicle (#1067)."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    erasure.set_retention(db_session, group.account_id, 24, None, False)
    for number, by_hand in ((1, True), (2, False)):
        person = create_person(
            db_session,
            ctx,
            {"first_name": "Erika", "last_name": f"Altname{number}"},
        )
        update_person(
            db_session, ctx, person, {"last_name": f"Neuname{number}", "street": "Altweg 1"}
        )
        add_correction(db_session, ctx, PERSON_HISTORY_KIND, person.id, "Hieß früher Altname")
        if by_hand:
            delete_person(db_session, ctx, person)
        else:
            leave(db_session, group, person, "Ausgetreten", LEFT)
            erasure.erase_person(db_session, ctx, person, settings)
        db_session.commit()

    events = db_session.scalars(select(ObjectEvent).where(ObjectEvent.kind == PERSON_KIND)).all()
    dump = str([(event.data, event.note) for event in events])
    assert not [word for word in ("Altname", "Neuname", "Altweg", "früher") if word in dump], dump
    # Both got the number 1, the first one was free again
    assert [e.data for e in events if e.event == "deleted"] == [{"member_number": "1"}] * 2


@pytest.mark.parametrize(
    "entry", ["street", "contact", "relation", "status", "login", "consent", "field", "photo"]
)
def test_new_data_make_an_erased_person_due_again(
    db_session: Session, settings: Settings, entry: str
) -> None:
    """Whatever is entered after the erasure gets a retention period of its own (#1067)."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    person = make_person(db_session, group.account, "1", user=make_user(db_session, "Erika"))
    leave(db_session, group, person, "Ausgetreten", LEFT)
    erasure.erase_person(db_session, ctx, person, settings)
    db_session.commit()
    assert person.erased_on is not None and person.user_id is None

    honour = RegisterHonour(account_id=group.account_id, name="Nadel")
    past = RegisterStatusPeriod(
        person_id=person.id,
        value_id=status_value(db_session, group.account_id, "Aktiv").id,
        valid_from=date(2000, 1, 1),
        valid_to=date(2023, 12, 31),
    )
    db_session.add_all((honour, past))
    db_session.flush()
    person.member_number = "0001"
    db_session.commit()
    assert person.erased_on is not None, "the chronicle may be corrected"

    if entry == "street":
        update_person(db_session, ctx, person, {"street": "Neuweg 2"})
    elif entry == "contact":
        db_session.add(RegisterContact(person_id=person.id, kind="email", value="x@example.org"))
    elif entry == "relation":
        child = make_person(db_session, group.account, "2", "Kind")
        kind = RegisterValue(account_id=group.account_id, kind=ValueKind.RELATION, name="Kind von")
        db_session.add(kind)
        db_session.flush()
        db_session.add(
            RegisterRelation(
                account_id=group.account_id,
                person_a_id=child.id,
                person_b_id=person.id,
                kind_value_id=kind.id,
            )
        )
    elif entry == "status":
        db_session.add(
            RegisterStatusPeriod(person_id=person.id, value_id=past.value_id, valid_from=LATER)
        )
    elif entry == "consent":
        db_session.add(
            RegisterConsent(person_id=person.id, kind=ConsentKind.PHOTO_WEB, granted=True)
        )
    elif entry == "field":
        field = RegisterField(account_id=group.account_id, name="Größe", kind=FieldKind.TEXT)
        db_session.add(field)
        db_session.flush()
        db_session.add(RegisterFieldValue(person_id=person.id, field_id=field.id, value="M"))
    elif entry == "photo":
        person.photo_key = "register/photo.jpg"
    else:
        person.user_id = make_user(db_session, "Erika Neu").id
    db_session.commit()

    assert person.erased_on is None
    due = erasure.due_people(db_session, group.account_id, LATER)
    assert [found.person.id for found in due] == ([] if entry == "status" else [person.id])


def test_erase_refuses_a_person_not_due(db_session: Session, settings: Settings) -> None:
    """A person still within the period cannot be erased."""
    (group,) = make_club(db_session, "beispiel")
    person = make_person(db_session, group.account, "1")
    with pytest.raises(RegisterPersonError) as error:
        erasure.erase_person(db_session, keeper_context(db_session, group), person, settings)
    assert error.value.status == 409


def test_without_chronicle_the_record_goes(db_session: Session, settings: Settings) -> None:
    """With the chronicle off the whole record is deleted."""
    (group,) = make_club(db_session, "beispiel")
    erasure.set_retention(db_session, group.account_id, 24, None, False)
    person = make_person(db_session, group.account, "1", "Gegangen")
    leave(db_session, group, person, "Ausgetreten", LEFT)
    person_id = person.id
    record_event(
        db_session,
        group_id=group.id,
        kind=PERSON_KIND,
        object_id=person_id,
        event="updated",
        data={"city": ["Alt", "Neustadt"]},
    )
    erasure.erase_person(db_session, keeper_context(db_session, group), person, settings)
    db_session.commit()
    assert db_session.get(RegisterPerson, person_id) is None
    assert "Neustadt" not in str([e.data for e in db_session.scalars(select(ObjectEvent))])


def _setup_client(db: Session, group: Group, client: TestClient, settings: Settings) -> None:
    """Signs in a keeper with the setup right.

    :param db: Database session.
    :param group: The group.
    :param client: Test client.
    :param settings: Settings of the app.
    """
    user = make_user(db, "Mia Wart")
    add_member(db, group, user, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, user, settings)


def test_privacy_page_lists_and_erases(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The page lists a due person, the start page hints at it, the button erases."""
    (group,) = make_club(db_session, "kapelle")
    person = make_person(db_session, group.account, "9", "Gegangen")
    person.street = "Hauptstraße 5"
    leave(db_session, group, person, "Ausgetreten", LEFT)
    _setup_client(db_session, group, client, settings)

    assert "Datenschutz" in client.get("/g/kapelle/register").text
    page = client.get("/g/kapelle/register/privacy")
    assert page.status_code == 200
    assert "Gegangen" in page.text

    saved = client.post(
        "/g/kapelle/register/privacy/settings",
        data={"left_months": "36", "deceased_months": "", "keep_chronicle": "1"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert erasure.retention(db_session, group.account_id).left_months == 36
    assert erasure.due_people(db_session, group.account_id, LATER) == []
    client.post(
        "/g/kapelle/register/privacy/settings",
        data={"left_months": "24", "deceased_months": "", "keep_chronicle": "1"},
    )

    done = client.post(f"/g/kapelle/register/privacy/{person.id}/erase", follow_redirects=False)
    assert done.status_code == 303
    db_session.expire_all()
    assert db_session.get(RegisterPerson, person.id).street == ""


def test_privacy_needs_the_setup_right_and_the_club(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A reader gets 403, a person of another club 404."""
    (group,) = make_club(db_session, "kapelle")
    foreign = Account(name="Anderer Verein")
    db_session.add(foreign)
    db_session.flush()
    stranger = make_person(db_session, foreign, "1", "Fremd")
    user = make_user(db_session, "Lena Leser")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    log_in(client, user, settings)
    assert client.get("/g/kapelle/register/privacy").status_code == 403
    assert (
        client.post("/g/kapelle/register/privacy/settings", data={"left_months": "6"}).status_code
        == 403
    )

    _setup_client(db_session, group, client, settings)
    assert client.post(f"/g/kapelle/register/privacy/{stranger.id}/erase").status_code == 404
