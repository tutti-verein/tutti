# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the relations, minors and guardians of the member records (#716, part B).

Covers the service ``relations.py``, the API ``/register/people/{id}/relations``, the section on
the sheet, the filter for minors without a guardian, the status "Extern" and, above all, the
access of a guardian: ``access.maintainable_people`` and the routes below
``/register/me/people/{person_id}``. A guardian keeps a minor child without a login up to date and
nobody else; the access ends at 18 and when the child gets a login. All people are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

from sqlalchemy import select

from tests.helpers import log_in
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    ObjectEvent,
    RegisterPerson,
    RegisterRelation,
    RegisterStatusPeriod,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import access, register
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.relations import search_people

ME = "/api/v1/g/beispiel/register/me"
PAGE = "/g/beispiel/register"


def day() -> date:
    """Returns today, read when a test runs (``today()`` must not run at import time).

    :return: The current day of the app clock.
    """
    return today()


def years_ago(years: int, extra_days: int = 0) -> date:
    """Names a birth date a number of full years back, shifted by some days.

    :param years: Full years.
    :param extra_days: Days to add (positive: younger).
    :return: The date.
    """
    base = day()
    return base.replace(year=base.year - years, day=min(base.day, 28)) + timedelta(days=extra_days)


def relate(env: Env, a: RegisterPerson, kind: str, b: RegisterPerson) -> RegisterRelation:
    """Stores "A is <kind> of B".

    :param env: The test world.
    :param a: Person A.
    :param kind: Name of the relation kind.
    :param b: Person B.
    :return: The relation.
    """
    relation = RegisterRelation(
        account_id=env.group.account_id,
        person_a_id=a.id,
        kind_value_id=env.value(ValueKind.RELATION, kind).id,
        person_b_id=b.id,
    )
    env.db.add(relation)
    env.db.commit()
    return relation


def web(env: Env, settings: Settings) -> None:
    """Logs the member of the token in for the pages (session cookie).

    :param env: The test world.
    :param settings: Settings of the app.
    """
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)


def family(env: Env, child_age: int = 10) -> tuple[RegisterPerson, RegisterPerson]:
    """Makes a mother linked to the login of the token and her child without a login.

    :param env: The test world.
    :param child_age: Age of the child in years.
    :return: The mother and the child, related as "Erziehungsberechtigte(r)".
    """
    env.give("member")
    mother = env.person("1", "Maria", "Beispiel", user_id=env.membership.user_id)
    child = env.person("2", "Lena", "Beispiel", birth_date=years_ago(child_age, 40))
    relate(env, mother, "Erziehungsberechtigte(r)", child)
    return mother, child


def test_one_relation_shows_on_both_sheets_with_the_matching_label(
    env: Env, settings: Settings
) -> None:
    """The parent sheet says "Kind", the child sheet "Elternteil", from one stored row."""
    mother = env.person("1", "Maria", "Beispiel")
    child = env.person("2", "Lena", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Elternteil")

    created = env.client.post(
        f"{PEOPLE}/{child.id}/relations",
        json={"kind_id": str(kind.id), "other_id": str(mother.id)},
        headers=env.headers,
    )

    assert created.status_code == 201
    assert created.json()["label"] == "Elternteil"
    assert env.db.scalars(select(RegisterRelation)).all().__len__() == 1
    at_child = env.client.get(f"{PEOPLE}/{child.id}/relations", headers=env.headers).json()
    at_mother = env.client.get(f"{PEOPLE}/{mother.id}/relations", headers=env.headers).json()
    assert [(r["label"], r["other"]["name"]) for r in at_child] == [
        ("Elternteil", "Maria Beispiel")
    ]
    assert [(r["label"], r["other"]["name"]) for r in at_mother] == [("Kind", "Lena Beispiel")]
    web(env, settings)
    page = env.client.get(f"{PAGE}/people/{mother.id}")
    assert "Lena Beispiel" in page.text and "Beziehungen" in page.text


def test_the_reverse_label_stores_the_row_the_other_way_round(env: Env) -> None:
    """Choosing "Kind" on the mother's sheet stores mother as A of "Elternteil"."""
    mother = env.person("1", "Maria", "Beispiel")
    child = env.person("2", "Lena", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Elternteil")

    env.client.post(
        f"{PEOPLE}/{mother.id}/relations",
        json={"kind_id": str(kind.id), "label": "reverse", "other_id": str(child.id)},
        headers=env.headers,
    )

    row = env.db.scalars(select(RegisterRelation)).one()
    assert (row.person_a_id, row.person_b_id) == (mother.id, child.id)


def test_a_symmetric_kind_cannot_be_added_twice_and_a_relation_to_oneself_is_refused(
    env: Env,
) -> None:
    """Spouses read the same from both sides; the pair counts once; nobody relates to themselves."""
    a = env.person("1", "Maria", "Beispiel")
    b = env.person("2", "Paul", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Ehepartner(in)/Lebenspartner(in)")
    url = f"{PEOPLE}/{a.id}/relations"

    first = env.client.post(
        url, json={"kind_id": str(kind.id), "other_id": str(b.id)}, headers=env.headers
    )
    again = env.client.post(
        f"{PEOPLE}/{b.id}/relations",
        json={"kind_id": str(kind.id), "other_id": str(a.id)},
        headers=env.headers,
    )
    itself = env.client.post(
        url, json={"kind_id": str(kind.id), "other_id": str(a.id)}, headers=env.headers
    )

    assert first.status_code == 201 and again.status_code == 409 and itself.status_code == 422


def test_an_external_person_is_created_with_the_status_extern_and_is_no_member(env: Env) -> None:
    """The new person has the status "Extern", a contact, no honours time, and is not counted."""
    child = env.person("1", "Lena", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Erziehungsberechtigte(r)")
    members_before = register.member_count(env.db, env.group.account_id)
    assert members_before == 1

    response = env.client.post(
        f"{PEOPLE}/{child.id}/relations",
        json={
            "kind_id": str(kind.id),
            "new_person": {
                "first_name": "Heinz",
                "last_name": "Fremd",
                "contact_kind": "email",
                "contact_value": "h@fremd.example",
            },
        },
        headers=env.headers,
    )

    assert response.status_code == 201
    other = response.json()["other"]
    assert other["external"] is True and response.json()["guardian"] is True
    person = env.db.get(RegisterPerson, other["id"])
    period = env.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == person.id)
    ).one()
    assert period.counts_for_honours is False
    assert register.is_external(env.db, person)
    # Only the child counts, the external guardian does not
    assert register.member_count(env.db, env.group.account_id) == members_before
    assert person.user_id is None


def test_removing_a_relation_keeps_the_person_and_records_the_fact_only(env: Env) -> None:
    """Both people stay; the history of both names the field, never the other person."""
    mother = env.person("1", "Maria", "Beispiel")
    child = env.person("2", "Lena", "Beispiel")
    relation = relate(env, mother, "Elternteil", child)

    response = env.client.delete(
        f"{PEOPLE}/{child.id}/relations/{relation.id}", headers=env.headers
    )

    assert response.status_code == 204
    assert env.db.get(RegisterPerson, mother.id) is not None
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.kind == PERSON_KIND)).all()
    assert events and all("Maria" not in str(e.data) and "Lena" not in str(e.data) for e in events)
    # A relation that is not the person's own is 404
    other = relate(env, mother, "Geschwister", env.person("3", "Tim", "Beispiel"))
    assert (
        env.client.delete(
            f"{PEOPLE}/{child.id}/relations/{other.id}", headers=env.headers
        ).status_code
        == 404
    )


def test_relations_cannot_cross_clubs_and_need_the_right_to_edit(env: Env) -> None:
    """A foreign person is 404; a reader without ``bearbeiten`` cannot change relations."""
    mine = env.person("1", "Maria", "Beispiel")
    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="X"
    )
    env.db.add(foreign)
    env.db.commit()
    kind = env.value(ValueKind.RELATION, "Geschwister")
    body = {"kind_id": str(kind.id), "other_id": str(foreign.id)}

    assert (
        env.client.post(f"{PEOPLE}/{mine.id}/relations", json=body, headers=env.headers).status_code
        == 404
    )
    env.give(COMMITTEE_KEY)
    assert env.client.get(f"{PEOPLE}/{mine.id}/relations", headers=env.headers).status_code == 200
    other = env.person("2", "Paul", "Beispiel")
    denied = env.client.post(
        f"{PEOPLE}/{mine.id}/relations",
        json={"kind_id": str(kind.id), "other_id": str(other.id)},
        headers=env.headers,
    )
    assert denied.status_code == 403


def test_a_kind_in_use_cannot_be_deleted(env: Env) -> None:
    """Relation kinds are counted as used, so they are archived instead of deleted."""
    mother = env.person("1", "Maria", "Beispiel")
    child = env.person("2", "Lena", "Beispiel")
    relate(env, mother, "Elternteil", child)
    kind = env.value(ValueKind.RELATION, "Elternteil")

    response = env.client.delete(
        f"/api/v1/g/beispiel/register/values/{kind.id}", headers=env.headers
    )

    assert response.status_code == 409


def test_minors_without_a_guardian_are_flagged_and_filtered(env: Env, settings: Settings) -> None:
    """The list marks and filters a minor without a guardian; a guardian removes the mark."""
    lone = env.person("1", "Lena", "Allein", birth_date=years_ago(9, 40))
    guarded = env.person("2", "Tim", "Betreut", birth_date=years_ago(9, 40))
    adult = env.person("3", "Anna", "Alt", birth_date=years_ago(40))
    parent = env.person("4", "Paul", "Betreut")
    relate(env, parent, "Erziehungsberechtigte(r)", guarded)

    page = env.client.get(PEOPLE, params={"unguarded": "true"}, headers=env.headers).json()
    everyone = env.client.get(PEOPLE, headers=env.headers).json()

    assert [row["member_number"] for row in page["items"]] == ["1"]
    flags = {
        row["member_number"]: (row["minor"], row["guardian_missing"]) for row in everyone["items"]
    }
    assert (
        flags["1"] == (True, True) and flags["2"] == (True, False) and flags["3"] == (False, False)
    )
    sheet = env.client.get(f"{PEOPLE}/{lone.id}", headers=env.headers).json()
    assert sheet["minor"] and sheet["guardian_missing"]
    web(env, settings)
    html = env.client.get(f"{PAGE}/people/{lone.id}").text
    assert "keine erziehungsberechtigte Person" in html
    assert register.is_minor(adult) is False and register.is_minor(lone) is True


def test_is_minor_turns_adult_on_the_eighteenth_birthday(env: Env) -> None:
    """The edge is the birthday itself, computed from the birth date."""
    today_ = day()
    birthday_18 = today_.replace(year=today_.year - 18, day=min(today_.day, 28))
    person = RegisterPerson(birth_date=birthday_18)
    assert (
        register.is_minor(
            person, birthday_18.replace(year=birthday_18.year + 18) - timedelta(days=1)
        )
        is True
    )
    assert register.is_minor(person, birthday_18.replace(year=birthday_18.year + 18)) is False
    assert register.is_minor(RegisterPerson(birth_date=None)) is False


def test_a_guardian_maintains_the_minor_child_and_nobody_else(env: Env) -> None:
    """Mother reads and changes the child's data; a stranger's child and an adult are 404."""
    mother, child = family(env)
    stranger_child = env.person("3", "Max", "Fremd", birth_date=years_ago(8, 40))

    people = env.client.get(f"{ME}/people", headers=env.headers).json()
    assert [(p["id"], p["own"]) for p in people] == [(str(mother.id), True), (str(child.id), False)]
    own = env.client.get(f"{ME}/people/{child.id}", headers=env.headers)
    assert own.status_code == 200 and own.json()["first_name"] == "Lena"
    patched = env.client.patch(
        f"{ME}/people/{child.id}", json={"city": "Beispielstadt"}, headers=env.headers
    )
    assert patched.status_code == 200 and patched.json()["city"] == "Beispielstadt"
    contact = env.client.post(
        f"{ME}/people/{child.id}/contacts",
        json={"kind": "email", "value": "lena@beispiel.example"},
        headers=env.headers,
    )
    assert contact.status_code == 201
    env.db.expire_all()
    assert env.db.get(RegisterPerson, child.id).city == "Beispielstadt"
    # The own entry stays what /me shows
    assert env.client.get(ME, headers=env.headers).json()["first_name"] == "Maria"
    for url in (f"{ME}/people/{stranger_child.id}", f"{ME}/people/{stranger_child.id}/photo"):
        assert env.client.get(url, headers=env.headers).status_code == 404
    assert (
        env.client.patch(
            f"{ME}/people/{stranger_child.id}", json={"city": "X"}, headers=env.headers
        ).status_code
        == 404
    )
    assert (
        env.client.post(
            f"{ME}/people/{stranger_child.id}/contacts",
            json={"kind": "email", "value": "x@y.example"},
            headers=env.headers,
        ).status_code
        == 404
    )


def test_the_guardian_page_switches_between_the_maintained_people(
    env: Env, settings: Settings
) -> None:
    """The web page of the child shows the switch and posts below the child's path."""
    mother, child = family(env)
    other = env.person("3", "Max", "Fremd", birth_date=years_ago(8, 40))

    web(env, settings)
    page = env.client.get(f"{PAGE}/me/people/{child.id}")

    assert page.status_code == 200
    assert "Daten von Lena Beispiel" in page.text
    assert f"{PAGE}/me/people/{child.id}/address" in page.text
    assert 'href="/g/beispiel/register/me"' in page.text
    assert env.client.get(f"{PAGE}/me/people/{other.id}").status_code == 404
    saved = env.client.post(
        f"{PAGE}/me/people/{child.id}/address",
        data={"street": "Kinderweg 2"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    env.db.expire_all()
    assert env.db.get(RegisterPerson, child.id).street == "Kinderweg 2"
    refused = env.client.post(f"{PAGE}/me/people/{other.id}/address", data={"street": "x"})
    assert refused.status_code == 404


def test_access_ends_at_eighteen_and_with_a_login_of_the_child(env: Env) -> None:
    """Of age or logged in, the child is no longer maintained by the guardian."""
    mother, child = family(env)
    assert child.id in {
        p.id for p in access.maintainable_people(env.db, env.membership.user, mother.account_id)
    }

    child.birth_date = years_ago(18, -1)
    env.db.commit()
    assert [
        p.id for p in access.maintainable_people(env.db, env.membership.user, mother.account_id)
    ] == [mother.id]
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 404

    child.birth_date = years_ago(10)
    env.db.commit()
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 200
    from tests.factories import make_user

    child.user_id = make_user(env.db, "Lena Login").id
    env.db.commit()
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 404


def test_a_kind_without_the_guardian_flag_gives_no_access(env: Env) -> None:
    """A "Geschwister" or "Elternteil" relation or the wrong direction gives no guardian access."""
    env.give("member")
    me = env.person("1", "Maria", "Beispiel", user_id=env.membership.user_id)
    child = env.person("2", "Lena", "Beispiel", birth_date=years_ago(10))
    relate(env, me, "Geschwister", child)
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 404
    # Reverse direction: the child is the parent of the member
    relate(env, child, "Elternteil", me)
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 404
    # "Elternteil" is no guardian kind: the right direction gives no access either
    relate(env, me, "Elternteil", child)
    assert env.client.get(f"{ME}/people/{child.id}", headers=env.headers).status_code == 404


def test_the_web_form_answers_404_for_a_person_of_another_club(
    env: Env, settings: Settings
) -> None:
    """A foreign ``other_id`` is not found (404), not a toast that tells the person exists."""
    env.give("mitglieder")
    anna = env.person("1", "Anna", "Beispiel")
    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign)
    env.db.commit()
    kind = env.value(ValueKind.RELATION, "Geschwister")
    web(env, settings)

    response = env.client.post(
        f"{PAGE}/people/{anna.id}/relations",
        data={"kind": f"{kind.id}:name", "other_id": str(foreign.id)},
        follow_redirects=False,
    )

    assert response.status_code == 404


def test_somebody_whose_data_were_erased_is_not_offered(env: Env) -> None:
    """The name stays as a chronicle; a new relation would make personal data of it (#1152)."""
    anna = env.person("1", "Anna", "Treu")
    env.person("2", "Ben", "Treu").erased_on = date(2026, 1, 1)
    carl = env.person("3", "Carl", "Treu")
    env.db.commit()

    assert search_people(env.db, anna.account_id, "treu", anna.id) == [carl]


def test_the_web_form_marks_the_refused_field_of_a_new_person(env: Env, settings: Settings) -> None:
    """The dialog has its own names for the fields of the new person (#1260)."""
    anna = env.person("1", "Anna", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Geschwister")
    web(env, settings)
    data = {
        "kind": f"{kind.id}:name",
        "new_first_name": "Fritz",
        "new_contact_kind": "brieftaube",
        "new_contact_value": "0555 1234",
    }
    path = f"{PAGE}/people/{anna.id}"

    env.client.post(f"{path}/relations", data=data, follow_redirects=False)

    assert 'data-field="new_contact_kind"' in env.client.get(path).text
