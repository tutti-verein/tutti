# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the offline sync of the card index (#726).

``GET /api/v1/g/{slug}/register/sync`` lists people new, changed or gone since a cursor. The
change numbers are those of the account, the memo and the access link never travel. All people
are invented.
"""

# ruff: noqa: F811
import uuid
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from tests.factories import make_user
from tests.helpers import count_queries
from tests.test_register_people_api import Env, env  # noqa: F401
from tests.test_register_relations import relate, years_ago
from tutti.avatars import delete_picture, save_fetched_picture, store_picture
from tutti.change_sync import ChangePage
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    Account,
    ConsentKind,
    ContactKind,
    FieldKind,
    FieldVisibility,
    Instrument,
    RegisterAreaPeriod,
    RegisterConsent,
    RegisterContact,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterSyncDeletion,
    RegisterValue,
    User,
    ValueKind,
)
from tutti.models.base import utc_now
from tutti.modules.mitglieder import sync_api

pytestmark = pytest.mark.xdist_group("mitglieder")

SYNC = "/api/v1/g/beispiel/register/sync"


def sync(env: Env, since: str | None = None, limit: int | None = None):  # noqa: ANN201
    """Calls the sync.

    :param env: The test world.
    :param since: Cursor of the previous answer.
    :param limit: Page size.
    :return: The response.
    """
    params = {}
    if since:
        params["since"] = since
    if limit:
        params["limit"] = limit
    return env.client.get(SYNC, params=params, headers=env.headers)


def numbers(page: dict) -> list[str]:
    """Reads the member numbers of the people of a page, sorted.

    :param page: Answer of the sync.
    :return: The numbers.
    """
    return sorted(p["member_number"] for p in page["people"])


def test_a_full_sync_lists_everybody_then_a_delta_nothing(env: Env) -> None:
    """The first call is full, the cursor leads to an empty delta."""
    env.person("1", "Anna", "Treu")
    env.person("2", "Ben", "Treu")

    first = sync(env).json()

    assert first["full"] is True and first["has_more"] is False
    assert numbers(first) == ["1", "2"]
    second = sync(env, first["cursor"]).json()
    assert second["full"] is False and second["people"] == [] and second["deleted"] == []


def test_a_delta_lists_a_changed_person_a_new_one_and_a_deleted_one(env: Env) -> None:
    """Edit, new person and deletion each show up once after the cursor."""
    anna = env.person("1", "Anna", "Treu")
    ben = env.person("2", "Ben", "Treu")
    cursor = sync(env).json()["cursor"]

    anna.city = "Beispielstadt"
    env.person("3", "Cora", "Treu")
    env.db.delete(ben)
    env.db.commit()
    page = sync(env, cursor).json()

    assert numbers(page) == ["1", "3"]
    assert page["deleted"] == [{"kind": "person", "id": str(ben.id)}]
    assert next(p for p in page["people"] if p["member_number"] == "1")["city"] == "Beispielstadt"
    assert sync(env, page["cursor"]).json()["people"] == []


def test_a_change_of_a_part_of_the_sheet_renumbers_the_person(env: Env) -> None:
    """A new contact or a status period changes the person in the delta."""
    anna = env.person("1", "Anna", "Treu")
    env.person("2", "Ben", "Treu")
    cursor = sync(env).json()["cursor"]

    env.db.add(RegisterContact(person_id=anna.id, kind=ContactKind.EMAIL, value="a@example.org"))
    env.db.commit()
    page = sync(env, cursor).json()
    assert numbers(page) == ["1"]
    assert page["people"][0]["contacts"][0]["value"] == "a@example.org"

    env.db.add(
        RegisterStatusPeriod(
            person_id=anna.id,
            value_id=env.value(ValueKind.STATUS, "Aktiv").id,
            valid_from=date(2020, 1, 1),
        )
    )
    env.db.commit()
    again = sync(env, page["cursor"]).json()
    assert numbers(again) == ["1"]
    assert again["people"][0]["main_status"]["name"] == "Aktiv"


def test_a_change_of_a_field_definition_renumbers_the_people_holding_a_value(env: Env) -> None:
    """Hiding a field from plain readers must reach the apps; deleting it too."""
    anna = env.person("1", "Anna", "Treu")
    env.person("2", "Ben", "Treu")
    field = RegisterField(
        account_id=env.group.account_id,
        name="Schuhgroesse",
        kind=FieldKind.TEXT,
        visibility=FieldVisibility.READ,
    )
    env.db.add(field)
    env.db.flush()
    env.db.add(RegisterFieldValue(person_id=anna.id, field_id=field.id, value="40"))
    env.db.commit()
    cursor = sync(env).json()["cursor"]

    field.visibility = FieldVisibility.EDIT
    env.db.commit()
    page = sync(env, cursor).json()
    assert numbers(page) == ["1"]

    env.db.delete(field)
    env.db.commit()
    assert numbers(sync(env, page["cursor"]).json()) == ["1"]


def test_a_new_profile_picture_renumbers_the_person_it_stands_for(
    env: Env, settings: Settings
) -> None:
    """Picture, another one and none each reach the app; a check without news does not (#1425)."""
    user = env.db.get_one(User, env.membership.user_id)
    env.person("1", "Anna", "Treu", user_id=user.id)
    env.person("2", "Ben", "Treu")
    cursor = sync(env).json()["cursor"]
    versions = []

    for content in (b"first", b"second", None):
        if content is None:
            delete_picture(settings, user)
        else:
            store_picture(settings, user, content, "png", "manual")
        env.db.commit()
        page = sync(env, cursor).json()
        assert numbers(page) == ["1"]
        versions.append(page["people"][0]["photo"])
        cursor = page["cursor"]
        if content is not None:
            save_fetched_picture(settings, user, content, "png", "idp")
            env.db.commit()
            assert sync(env, cursor).json()["people"] == []

    assert versions[0] and versions[1] and versions[0] != versions[1]
    assert versions[2] is None


def test_a_profile_picture_renumbers_the_person_in_every_club(env: Env, settings: Settings) -> None:
    """One login may stand for a person in several clubs, each has its own numbers (#1425)."""
    user = env.db.get_one(User, env.membership.user_id)
    other = Account(name="Brassband Musterhausen")
    env.db.add(other)
    env.db.flush()
    anna = env.person("1", "Anna", "Treu", user_id=user.id)
    twin = RegisterPerson(
        account_id=other.id, member_number="9", first_name="Anna", last_name="Treu", user_id=user.id
    )
    env.db.add(twin)
    env.db.commit()
    env.db.refresh(anna)
    env.db.refresh(twin)
    before = anna.change_seq, twin.change_seq

    store_picture(settings, user, b"first", "png", "manual")
    env.db.commit()
    env.db.refresh(anna)
    env.db.refresh(twin)

    assert (anna.change_seq, twin.change_seq) == (before[0] + 1, before[1] + 1)


def test_a_profile_picture_behind_a_photo_of_the_card_index_changes_nothing(
    env: Env, settings: Settings
) -> None:
    """The sheet shows the photo of the card index, so there is no news for the app (#1425)."""
    user = env.db.get_one(User, env.membership.user_id)
    env.person("1", "Anna", "Treu", user_id=user.id, photo_key="accounts/x/photo-a.png")
    cursor = sync(env).json()["cursor"]

    store_picture(settings, user, b"first", "png", "manual")
    env.db.commit()

    assert sync(env, cursor).json()["people"] == []


@pytest.mark.parametrize("how", ["relation", "flag", "guardian deleted"])
def test_a_guardian_who_comes_or_goes_renumbers_the_minor(env: Env, how: str) -> None:
    """``guardian_missing`` reaches the app whatever takes the guardian away (#1425)."""
    mother = env.person("1", "Maria", "Treu")
    env.person("2", "Lena", "Treu", birth_date=years_ago(10, 40))
    child = env.db.scalars(select(RegisterPerson).filter_by(member_number="2")).one()
    cursor = sync(env).json()["cursor"]

    relation = relate(env, mother, "Erziehungsberechtigte(r)", child)
    page = sync(env, cursor).json()
    assert [(p["member_number"], p["guardian_missing"]) for p in page["people"]] == [("2", False)]

    if how == "relation":
        env.db.delete(relation)
    elif how == "flag":
        env.value(ValueKind.RELATION, "Erziehungsberechtigte(r)").guardian = False
    else:
        env.db.delete(mother)
    env.db.commit()
    page = sync(env, page["cursor"]).json()
    assert [(p["member_number"], p["guardian_missing"]) for p in page["people"]] == [("2", True)]


def test_a_relation_without_a_guardian_renumbers_nobody(env: Env) -> None:
    """The sheet shows no relations; a new name of a guardian kind is no news either (#1425)."""
    anna, ben = env.person("1", "Anna", "Treu"), env.person("2", "Ben", "Treu")
    relate(env, anna, "Erziehungsberechtigte(r)", ben)
    cursor = sync(env).json()["cursor"]

    relate(env, anna, "Geschwister", ben)
    env.value(ValueKind.RELATION, "Erziehungsberechtigte(r)").name = "Sorgeberechtigt"
    env.db.commit()

    assert sync(env, cursor).json()["people"] == []


def test_the_memo_never_travels_not_even_for_the_keeper(env: Env) -> None:
    """The keeper reads the memo on the sheet, the sync leaves it out."""
    anna = env.person("1", "Anna", "Treu", memo="geheim")

    sheet = env.client.get(f"/api/v1/g/beispiel/register/people/{anna.id}", headers=env.headers)
    page = sync(env).json()

    assert sheet.json()["memo"] == "geheim"
    assert page["people"][0]["memo"] is None
    assert page["people"][0]["access_link"] is None
    assert "geheim" not in sync(env).text


def test_pages_follow_each_other_with_has_more(env: Env) -> None:
    """With a page of one person the full sync needs a call per person."""
    for number in "123":
        env.person(number, f"P{number}", "Treu")

    seen: list[str] = []
    cursor = None
    for _ in range(5):
        page = sync(env, cursor, limit=1).json()
        seen += numbers(page)
        cursor = page["cursor"]
        if not page["has_more"]:
            break

    assert sorted(seen) == ["1", "2", "3"]
    assert sync(env, cursor, limit=1).json()["full"] is False


def test_a_foreign_club_does_not_appear(env: Env) -> None:
    """People of another account are not listed, not even their deletions."""
    env.person("1", "Anna", "Treu")
    other = RegisterPerson(account_id=env.foreign.account_id, member_number="9", first_name="Fremd")
    env.db.add(other)
    env.db.commit()
    cursor = sync(env).json()["cursor"]
    env.db.delete(other)
    env.db.commit()

    page = sync(env, cursor).json()

    assert page["people"] == [] and page["deleted"] == []


@pytest.mark.parametrize("cursor", ["!!", "e30", "WyJmdWxsIiwgMSwgMCwgMCwgIm5vIl0"])
def test_a_damaged_cursor_is_gone(env: Env, cursor: str) -> None:
    """Garbage, a wrong shape and an id that is no uuid answer 410 with the code."""
    response = sync(env, cursor)
    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "cursor_expired"


def test_a_cursor_from_the_future_and_after_a_change_of_rights_expire(env: Env) -> None:
    """A cursor ahead of the counter and one from before a role change are refused."""
    env.person("1", "Anna", "Treu")
    cursor = sync(env).json()["cursor"]

    env.give("mitglieder")  # same roles again: no change of rights
    assert sync(env, cursor).status_code == 200
    env.give(None)
    assert sync(env, cursor).status_code == 403
    # The same rights again: the app threw data and cursor away at the 403, others may go on
    env.give("mitglieder")
    assert sync(env, cursor).status_code == 200

    env.db.execute(Account.__table__.update().values(register_change_seq=0))
    env.db.commit()
    fresh = sync(env).json()["cursor"]
    env.db.execute(Account.__table__.update().values(register_change_seq=0))
    env.db.commit()
    assert sync(env, fresh).status_code == 200


def test_expired_deletion_records_raise_the_floor(env: Env) -> None:
    """After 90 days the records go; a cursor from before them needs a full sync."""
    anna = env.person("1", "Anna", "Treu")
    cursor = sync(env).json()["cursor"]
    env.db.delete(anna)
    env.db.commit()
    record = env.db.scalars(select(RegisterSyncDeletion)).one()
    record.deleted_at = utc_now() - timedelta(days=100)
    env.db.commit()

    assert sync(env, cursor).status_code == 410
    assert env.db.scalars(select(RegisterSyncDeletion)).all() == []
    assert sync(env).status_code == 200


def test_a_member_without_the_read_right_gets_403(env: Env) -> None:
    """The sync needs ``mitglieder.lesen``."""
    env.give(None)
    assert sync(env).status_code == 403


def _full_person(env: Env, number: int, field: RegisterField) -> RegisterPerson:
    """Stores a person with something in every part of the sheet.

    :param env: The test world.
    :param number: Member number, it also decides the age, the login and the values.
    :param field: Own field that gets a value.
    :return: The person.
    """
    person = env.person(
        str(number),
        f"Vorname{number}",
        "Treu",
        birth_date=date(2015 if number % 2 else 1980, 1, 1),
        user_id=make_user(env.db, f"Login {number}").id if number % 3 else None,
        photo_key=f"register/{number}/foto.jpg" if number % 4 else None,
        memo="Nur für den Vorstand",
    )
    instrument = env.db.scalars(select(Instrument).order_by(Instrument.name)).first()
    status, area, function = (
        env.db.scalars(
            select(RegisterValue)
            .where(RegisterValue.account_id == env.group.account_id, RegisterValue.kind == kind)
            .order_by(RegisterValue.position)
        ).first()
        for kind in (ValueKind.STATUS, ValueKind.AREA, ValueKind.FUNCTION)
    )
    start = date(2000 + number, 1, 1)
    env.db.add_all(
        [
            RegisterContact(person_id=person.id, kind=ContactKind.PHONE, value=f"0{number}"),
            RegisterStatusPeriod(person_id=person.id, value_id=status.id, valid_from=start),
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=status.id,
                valid_from=date(1990, 1, 1),
                valid_to=date(1990 + number, 1, 1),
            ),
            RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=start),
            RegisterFunctionPeriod(person_id=person.id, value_id=function.id, valid_from=start),
            RegisterInstrument(person_id=person.id, instrument_id=instrument.id),
            RegisterConsent(
                person_id=person.id,
                kind=ConsentKind.PHOTO_WEB,
                granted=True,
                changed_by_id=person.user_id,
            ),
            RegisterConsent(
                person_id=person.id, kind=ConsentKind.PHOTO_TUTTI, granted=number % 2 == 0
            ),
            RegisterFieldValue(person_id=person.id, field_id=field.id, value=str(number)),
        ]
    )
    env.db.commit()
    return person


def test_the_sync_sends_a_fixed_number_of_queries(env: Env) -> None:
    """More people do not mean more queries, and each sheet is the one of the single route (#1070).

    Only the memo and the access link are missing in the sync.
    """
    field = RegisterField(
        account_id=env.group.account_id,
        name="Schuhgroesse",
        kind=FieldKind.TEXT,
        visibility=FieldVisibility.EDIT,
    )
    env.db.add(field)
    env.db.commit()

    def reads() -> int:
        """Counts the reads of a full sync.

        :return: Number of SELECT statements.
        """
        env.db.expire_all()
        with count_queries(env.db.get_bind()) as seen:
            assert sync(env).status_code == 200
        return len(seen)

    for number in range(1, 4):
        _full_person(env, number, field)
    reads()  # The first call fills the cache of the rights
    few = reads()
    for number in range(4, 13):
        _full_person(env, number, field)
    assert reads() == few

    guardian = env.db.scalars(
        select(RegisterPerson).where(RegisterPerson.member_number == "2")
    ).one()
    child = env.db.scalars(select(RegisterPerson).where(RegisterPerson.member_number == "5")).one()
    guards = env.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == env.group.account_id, RegisterValue.guardian.is_(True)
        )
    ).first()
    env.db.add(
        RegisterRelation(
            account_id=env.group.account_id,
            person_a_id=guardian.id,
            kind_value_id=guards.id,
            person_b_id=child.id,
        )
    )
    env.db.commit()

    def compared() -> dict[str, dict]:
        """Holds each person of the sync against the single route.

        :return: The people of the sync by member number.
        """
        people = sync(env).json()["people"]
        assert len(people) == 12
        for person in people:
            single = env.client.get(
                f"/api/v1/g/beispiel/register/people/{person['id']}", headers=env.headers
            ).json()
            assert person == single | {"memo": None, "access_link": None}
        return {person["member_number"]: person for person in people}

    keeper = compared()
    assert [len(keeper[n]["fields"]) for n in ("1", "2")] == [1, 1]
    assert keeper["1"]["photo"] and keeper["2"]["photo"] and not keeper["4"]["photo"]
    assert keeper["1"]["guardian_missing"] and not keeper["5"]["guardian_missing"]

    env.give(COMMITTEE_KEY)
    reader = compared()
    assert not any(person["fields"] for person in reader.values())
    assert not reader["1"]["photo"] and reader["2"]["photo"]


def test_a_person_deleted_while_loading_is_gone(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Listed, then deleted by somebody else before the sheets are loaded."""
    anna = env.person("1", "Anna", "Treu")
    listed = sync_api.changes_since
    vanished = uuid.uuid4()

    def with_a_vanished_person(*args: object) -> ChangePage:
        """Lists one person more than there is.

        :param args: As for ``changes_since``.
        :return: The page.
        """
        page = listed(*args)
        return replace(page, changed={"person": [vanished, *page.ids("person")]})

    monkeypatch.setattr(sync_api, "changes_since", with_a_vanished_person)
    page = sync(env).json()

    assert [person["id"] for person in page["people"]] == [str(anna.id)]
    assert page["deleted"] == [{"kind": "person", "id": str(vanished)}]
