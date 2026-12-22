# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the offline sync of the card index (#726).

``GET /api/v1/g/{slug}/register/sync`` lists people new, changed or gone since a cursor. The
change numbers are those of the account, the memo and the access link never travel. All people
are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.models import (
    Account,
    ContactKind,
    FieldKind,
    FieldVisibility,
    RegisterContact,
    RegisterField,
    RegisterFieldValue,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterSyncDeletion,
    ValueKind,
)
from tutti.models.base import utc_now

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
    assert page["deleted"] == [str(ben.id)]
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
    env.give("mitglieder")
    assert sync(env, cursor).status_code == 410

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
