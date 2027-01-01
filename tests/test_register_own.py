# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the own master sheet "Meine Daten", the consents and the changed data (#715).

Covers ``/api/v1/g/{slug}/register/me`` (read, address, contacts, consents), the keeper's
``…/consents`` and ``…/changes`` routes, and the services ``own.py``, ``consents.py`` and
``changes.py``: a login without a linked record gets 404, a member never reaches another record,
name, status and memo cannot be changed, every change opens one notice that holds no values, the
history names fields only, and a birthday shows in the member list only with the consent.
All people are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tests.helpers import count_queries, without_ids
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.clock import today
from tutti.models import (
    ChangeGroup,
    ConsentKind,
    ContactKind,
    ObjectEvent,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
)
from tutti.modules.mitglieder import changes, consents, people
from tutti.modules.mitglieder.history import PERSON_KIND

ME = "/api/v1/g/beispiel/register/me"
CHANGES = "/api/v1/g/beispiel/register/changes"


def day() -> date:
    """Returns today, read when a test runs (``today()`` must not run at import time).

    :return: The current day of the app clock.
    """
    return today()


def link_member(env: Env, **fields):  # noqa: ANN003, ANN201
    """Creates a record for the member of the token and links the login to it.

    :param env: The test world.
    :param fields: More columns of the record.
    :return: The record.
    """
    env.give("member")
    person = env.person("1", "Anna", "Beispiel", user_id=env.membership.user_id, **fields)
    return person


def notices(env: Env) -> list[RegisterChangeNotice]:
    """Reads the notices of the club.

    :param env: The test world.
    :return: All notices, oldest first.
    """
    env.db.expire_all()
    return list(env.db.scalars(select(RegisterChangeNotice).order_by(RegisterChangeNotice.id)))


def test_the_own_sheet_shows_the_record_without_the_memo(env: Env) -> None:
    """A plain member reads their own entry with contact ids and four consents, never the memo."""
    link_member(env, memo="Geheime Notiz", street="Gartenweg 1", city="Beispielstadt")
    other = env.person("2", "Bernd", "Muster", memo="Anderes Geheimnis")
    env.db.add(
        RegisterContact(person_id=other.id, kind=ContactKind.EMAIL, value="b@muster.example")
    )
    env.db.commit()

    response = env.client.get(ME, headers=env.headers)

    assert response.status_code == 200
    body = response.json()
    assert body["first_name"] == "Anna"
    assert body["street"] == "Gartenweg 1"
    assert "memo" not in body
    assert "Geheime Notiz" not in response.text and "Anderes Geheimnis" not in response.text
    assert "b@muster.example" not in response.text
    assert [c["kind"] for c in body["consents"]] == [
        "photo_web",
        "photo_tutti",
        "association",
        "birthday",
    ]
    assert not any(c["granted"] for c in body["consents"])
    assert body["bank"] is None


def test_a_login_without_a_linked_record_gets_404_everywhere(env: Env) -> None:
    """Without a record the page of the API, every write and the contact routes answer 404."""
    env.give("member")
    env.person("1", "Anna", "Beispiel")

    assert env.client.get(ME, headers=env.headers).status_code == 404
    assert env.client.patch(ME, json={"city": "X"}, headers=env.headers).status_code == 404
    contact = {"kind": "email", "value": "a@beispiel.example"}
    assert env.client.post(f"{ME}/contacts", json=contact, headers=env.headers).status_code == 404
    unknown = "00000000-0000-0000-0000-000000000001"
    assert env.client.delete(f"{ME}/contacts/{unknown}", headers=env.headers).status_code == 404
    assert notices(env) == []


def test_a_member_never_reaches_the_contact_of_another_person(env: Env) -> None:
    """Another person's contact id answers 404 for change and delete, and nothing changes."""
    link_member(env)
    other = env.person("2", "Bernd", "Muster")
    foreign = RegisterContact(person_id=other.id, kind=ContactKind.EMAIL, value="b@muster.example")
    env.db.add(foreign)
    env.db.commit()
    path = f"{ME}/contacts/{foreign.id}"

    assert (
        env.client.patch(path, json={"value": "x@y.example"}, headers=env.headers).status_code
        == 404
    )
    assert env.client.delete(path, headers=env.headers).status_code == 404

    env.db.expire_all()
    assert env.db.get(RegisterContact, foreign.id).value == "b@muster.example"
    assert notices(env) == []


def test_name_status_memo_and_the_rest_cannot_be_changed(env: Env) -> None:
    """Every field outside address and consents is refused with 422 and nothing is stored."""
    person = link_member(env, memo="Alt")
    for field, value in (
        ("first_name", "Zora"),
        ("last_name", "Zufall"),
        ("birth_date", "1990-01-01"),
        ("memo", "Neu"),
        ("member_number", "99"),
        ("statuses", []),
        ("user_id", None),
        ("remark", "x"),
    ):
        response = env.client.patch(ME, json={field: value}, headers=env.headers)
        assert response.status_code == 422, field
    env.db.expire_all()
    assert (person.first_name, person.memo, person.member_number) == ("Anna", "Alt", "1")
    assert notices(env) == []


def test_an_address_change_opens_one_notice_without_values(env: Env) -> None:
    """The address goes through at once; notice and history name the part, never the values."""
    person = link_member(env, street="Alter Weg 1")

    first = env.client.patch(
        ME, json={"street": "Neuer Weg 7", "postal_code": "00000"}, headers=env.headers
    )
    assert first.status_code == 200
    assert first.json()["street"] == "Neuer Weg 7"
    env.client.patch(ME, json={"city": "Musterhausen"}, headers=env.headers)

    rows = notices(env)
    assert len(rows) == 1
    assert (rows[0].part, rows[0].person_id, rows[0].done_at) == (
        ChangeGroup.ADDRESS,
        person.id,
        None,
    )
    assert rows[0].changed_by_id == env.membership.user_id
    events = env.db.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.kind == PERSON_KIND, ObjectEvent.event == "updated")
        .order_by(ObjectEvent.seq)
    ).all()
    assert [e.data for e in events] == [{"address": [None, None]}, {"address": [None, None]}]
    stored = " ".join(str(e.data) for e in events)
    assert "Neuer Weg" not in stored and "Alter Weg" not in stored and "Musterhausen" not in stored

    same = env.client.patch(ME, json={"street": "Neuer Weg 7"}, headers=env.headers)
    assert same.status_code == 200
    assert len(notices(env)) == 1
    again = select(ObjectEvent).where(
        ObjectEvent.kind == PERSON_KIND, ObjectEvent.event == "updated"
    )
    assert len(env.db.scalars(again).all()) == 2


def test_a_text_that_is_too_long_is_refused(env: Env) -> None:
    """The columns' limits hold for the address."""
    link_member(env)

    response = env.client.patch(ME, json={"street": "x" * 201}, headers=env.headers)

    assert response.status_code == 422
    assert notices(env) == []


def test_contacts_are_added_changed_and_deleted_with_notices(env: Env) -> None:
    """Add, change the value, change the sharing and delete: each leaves its notice part."""
    link_member(env)

    added = env.client.post(
        f"{ME}/contacts",
        json={"kind": "mobile", "value": "0555 1234", "sharing": "intern"},
        headers=env.headers,
    )
    assert added.status_code == 201
    contact_id = added.json()["id"]
    assert {n.part for n in notices(env)} == {ChangeGroup.CONTACT}

    shared = env.client.patch(
        f"{ME}/contacts/{contact_id}", json={"sharing": "verband"}, headers=env.headers
    )
    assert shared.status_code == 200 and shared.json()["sharing"] == "verband"
    assert {n.part for n in notices(env)} == {ChangeGroup.CONTACT, ChangeGroup.SHARING}

    changed = env.client.patch(
        f"{ME}/contacts/{contact_id}", json={"value": "0555 9999"}, headers=env.headers
    )
    assert changed.json()["value"] == "0555 9999"
    assert len(notices(env)) == 2

    assert env.client.get(ME, headers=env.headers).json()["contacts"][0]["id"] == contact_id
    assert env.client.delete(f"{ME}/contacts/{contact_id}", headers=env.headers).status_code == 204
    assert env.client.get(ME, headers=env.headers).json()["contacts"] == []
    stored = " ".join(str(e.data) for e in env.db.scalars(select(ObjectEvent)))
    assert "0555" not in without_ids(stored)


def test_an_invalid_contact_is_refused(env: Env) -> None:
    """A bad email address is 422 and leaves nothing behind."""
    link_member(env)

    bad = env.client.post(
        f"{ME}/contacts", json={"kind": "email", "value": "kein-mail"}, headers=env.headers
    )

    assert bad.status_code == 422
    assert env.db.scalars(select(RegisterContact)).all() == []
    assert notices(env) == []


def test_consents_are_dated_helper_follows_and_the_keeper_is_told(env: Env) -> None:
    """Giving and withdrawing is stored with date and author; the helper answers; one notice."""
    person = link_member(env)

    given = env.client.patch(
        ME, json={"consents": {"birthday": True, "photo_web": True}}, headers=env.headers
    )
    assert given.status_code == 200
    by_kind = {c["kind"]: c for c in given.json()["consents"]}
    assert by_kind["birthday"]["granted"] and by_kind["birthday"]["changed_at"]
    assert by_kind["birthday"]["changed_by_id"] == str(env.membership.user_id)
    assert not by_kind["association"]["granted"] and by_kind["association"]["changed_at"] is None
    env.db.expire_all()
    assert consents.allows(env.db, person, ConsentKind.BIRTHDAY)
    assert not consents.allows(env.db, person, ConsentKind.ASSOCIATION)
    assert [n.part for n in notices(env)] == [ChangeGroup.CONSENT]

    env.client.patch(ME, json={"consents": {"birthday": False}}, headers=env.headers)
    env.db.expire_all()
    assert not consents.allows(env.db, person, ConsentKind.BIRTHDAY)
    row = env.db.scalars(
        select(RegisterConsent).where(RegisterConsent.kind == ConsentKind.BIRTHDAY)
    ).one()
    assert row.granted is False and row.changed_at is not None
    updates = env.db.scalars(
        select(ObjectEvent).where(ObjectEvent.event == "updated").order_by(ObjectEvent.occurred_at)
    ).all()
    assert updates[-1].data == {"consent_birthday": [True, False]}


def test_the_keeper_enters_a_paper_consent_in_his_name_without_a_notice(env: Env) -> None:
    """``PUT …/consents`` records the keeper, writes history and opens no notice."""
    env.give("mitglieder")
    person = env.person("2", "Bernd", "Muster")

    response = env.client.put(
        f"{PEOPLE}/{person.id}/consents", json={"association": True}, headers=env.headers
    )

    assert response.status_code == 200
    shown = {c["kind"]: c for c in response.json()}
    assert shown["association"]["granted"]
    assert shown["association"]["changed_by_id"] == str(env.membership.user_id)
    assert notices(env) == []
    env.db.expire_all()
    assert consents.allows(env.db, person, ConsentKind.ASSOCIATION)
    sheet = env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers).json()
    assert {c["kind"]: c["granted"] for c in sheet["consents"]}["association"] is True
    refused = env.client.put(
        f"{PEOPLE}/{person.id}/consents", json={"photo_web": True, "x": 1}, headers=env.headers
    )
    assert refused.status_code == 422


def test_a_member_without_the_write_right_cannot_set_consents_of_others(env: Env) -> None:
    """The keeper route needs ``mitglieder.bearbeiten``; a reader gets 403."""
    env.give("committee")
    person = env.person("2", "Bernd", "Muster")

    response = env.client.put(
        f"{PEOPLE}/{person.id}/consents", json={"photo_web": True}, headers=env.headers
    )

    assert response.status_code == 403
    assert env.db.scalars(select(RegisterConsent)).all() == []


def test_the_birthday_shows_in_the_list_only_with_the_consent(env: Env) -> None:
    """Without the consent the list row has no birthday, with it the day and month."""
    env.give("mitglieder")
    anna = env.person("1", "Anna", "Beispiel", birth_date=date(1990, 3, 14))
    env.person("2", "Bernd", "Muster", birth_date=date(1985, 7, 2))
    flt = people.PeopleFilter()

    page = people.list_people(env.db, env.group.account_id, flt)
    assert [row.birthday for row in page.rows] == [None, None]
    api = env.client.get(PEOPLE, headers=env.headers).json()["items"]
    assert [row["birthday"] for row in api] == [None, None]

    env.client.put(f"{PEOPLE}/{anna.id}/consents", json={"birthday": True}, headers=env.headers)
    env.db.expire_all()

    page = people.list_people(env.db, env.group.account_id, flt)
    assert [row.birthday for row in page.rows] == [date(1990, 3, 14), None]
    api = env.client.get(PEOPLE, headers=env.headers).json()["items"]
    assert [row["birthday"] for row in api] == ["03-14", None]
    assert consents.granted_ids(env.db, [anna.id], ConsentKind.BIRTHDAY) == {anna.id}
    assert consents.granted_ids(env.db, [], ConsentKind.BIRTHDAY) == set()


def test_the_list_needs_the_same_queries_for_many_people_with_consents(env: Env) -> None:
    """The consent lookup is one query for a page, whatever its size."""
    env.give("mitglieder")

    def queries(first: int, count: int) -> int:
        for index in range(first, first + count):
            env.person(f"{1000 + index}", f"P{index}", "Muster", birth_date=date(1990, 1, 1))
        with count_queries(env.db.get_bind()) as seen:
            people.list_people(env.db, env.group.account_id, people.PeopleFilter(per_page=100))
        return len(seen)

    few = queries(0, 3)
    many = queries(3, 30)

    assert many == few


def test_the_keeper_lists_and_ticks_off_notices_of_his_club_only(env: Env) -> None:
    """Notices are listed with person and part, ticked off once, and another club's is 404."""
    link_member(env)
    env.client.patch(ME, json={"city": "Musterhausen"}, headers=env.headers)
    env.give("mitglieder")

    listed = env.client.get(CHANGES, headers=env.headers)

    assert listed.status_code == 200
    rows = listed.json()["items"]
    assert [(r["person_name"], r["part"], r["done_at"]) for r in rows] == [
        ("Anna Beispiel", "address", None)
    ]
    assert "Musterhausen" not in listed.text
    done = env.client.post(f"{CHANGES}/{rows[0]['id']}/done", headers=env.headers)
    assert done.status_code == 200 and done.json()["done_at"]
    assert env.client.get(CHANGES, headers=env.headers).json()["items"] == []
    again = env.client.post(f"{CHANGES}/{rows[0]['id']}/done", headers=env.headers)
    assert again.json()["done_at"] == done.json()["done_at"]
    # A later change opens a new notice
    env.give("member")
    env.client.patch(ME, json={"city": "Beispielstadt"}, headers=env.headers)
    env.give("mitglieder")
    assert len(env.client.get(CHANGES, headers=env.headers).json()["items"]) == 1
    unknown = "00000000-0000-0000-0000-000000000001"
    assert env.client.post(f"{CHANGES}/{unknown}/done", headers=env.headers).status_code == 404


def test_a_notice_of_another_club_does_not_exist_here(env: Env) -> None:
    """The service finds notices only in the account it is asked for."""
    other = env.person("5", "Cora", "Probe")
    notice = changes.note_change(env.db, other, ChangeGroup.CONTACT, None)
    env.db.commit()
    env.give("mitglieder")

    assert [r["id"] for r in env.client.get(CHANGES, headers=env.headers).json()["items"]] == [
        str(notice.id)
    ]
    foreign = env.foreign.account_id
    try:
        changes.mark_done(env.db, foreign, notice.id, env.membership.user_id)
    except changes.ChangeNoticeError:
        pass
    else:  # pragma: no cover - the assertion below names the failure
        raise AssertionError("a foreign notice was ticked off")
    assert changes.open_count(env.db, foreign) == 0
    assert changes.open_count(env.db, env.group.account_id) == 1


def test_changes_need_the_write_right(env: Env) -> None:
    """A reader of the card index cannot list or tick off notices."""
    env.give("committee")

    assert env.client.get(CHANGES, headers=env.headers).status_code in (403, 404)


def test_setting_a_consent_to_its_current_state_records_nothing(env: Env) -> None:
    """A consent that was never set and stays "no" makes no row and no event."""
    env.give("mitglieder")
    person = env.person("2", "Bernd", "Muster")

    env.client.put(
        f"{PEOPLE}/{person.id}/consents", json={"photo_tutti": False}, headers=env.headers
    )

    assert env.db.scalars(select(RegisterConsent)).all() == []
    changed = select(ObjectEvent).where(
        ObjectEvent.kind == PERSON_KIND, ObjectEvent.event == "updated"
    )
    assert env.db.scalars(changed).all() == []


def test_the_notice_upsert_keeps_one_open_row_and_survives_a_lost_race(env: Env) -> None:
    """A second call moves the open notice; a notice opened meanwhile by another request is reused.

    The partial unique index rejects a second open row of the same person and part, and
    ``note_change`` answers that with the existing row instead of an error.
    """
    person = link_member(env)
    first = changes.note_change(env.db, person, ChangeGroup.CONTACT, None)
    again = changes.note_change(env.db, person, ChangeGroup.CONTACT, env.membership.user_id)
    assert again.id == first.id
    assert len(notices(env)) == 1

    # A raw second open row is refused by the database, a ticked one does not count
    duplicate = RegisterChangeNotice(
        account_id=person.account_id, person_id=person.id, part=ChangeGroup.CONTACT
    )
    with pytest.raises(IntegrityError), env.db.begin_nested():
        env.db.add(duplicate)
        env.db.flush()
    first.done_at = first.changed_at
    env.db.flush()
    reopened = changes.note_change(env.db, person, ChangeGroup.CONTACT, None)
    assert reopened.id != first.id
    assert [row.done_at is None for row in notices(env)].count(True) == 1
