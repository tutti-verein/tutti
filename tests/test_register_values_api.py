# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes of the value lists of the member records (#710).

Covers ``/api/v1/g/{slug}/register/values``: listing with usage, creating, renaming (also seen on
the periods), sorting, archiving, deleting only unused values, the links of areas and functions
to groups and roles of the account, and the rights: reading needs ``mitglieder.lesen``, changing
``mitglieder.einrichten``, another account's values answer 404. Names are invented.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_user
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    Group,
    Membership,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.values import RegisterValueError, flush_checked

VALUES = "/api/v1/g/beispiel/register/values"


@dataclass
class Env:
    """The test world: client, token header, the group, a group of another club and the member."""

    client: TestClient
    headers: dict[str, str]
    group: Group
    foreign: Group
    membership: Membership
    db: Session

    def give(self, key: str | None) -> None:
        """Gives the member of the token one standard role, or none.

        :param key: Key of the standard role (``mitglieder``, ``committee``), ``None`` for none.
        """
        roles = [standard_role(self.db, self.group.id, key)] if key else []
        self.membership.roles = roles
        self.db.commit()

    def ids(self, kind: str) -> list[str]:
        """Reads the ids of one list in its order through the API.

        :param kind: The list.
        :return: Value ids by position.
        """
        rows = self.client.get(VALUES, params={"kind": kind}, headers=self.headers).json()
        return [row["id"] for row in rows]

    def named(self, kind: str, name: str) -> dict:
        """Reads one value of a list by name.

        :param kind: The list.
        :param name: Its name.
        :return: The row of the API.
        """
        rows = self.client.get(VALUES, params={"kind": kind}, headers=self.headers).json()
        return next(row for row in rows if row["name"] == name)


@pytest.fixture
def env(app: FastAPI, client: TestClient, settings: Settings, db_session: Session) -> Env:
    """Builds the group ``beispiel`` with the module on, a keeper member and a foreign club.

    :param app: The app, to connect the fake identity provider.
    :param client: Test client.
    :param settings: Settings of the test.
    :param db_session: Database session of the test.
    :return: The world.
    """
    group = make_group(db_session, "beispiel")
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    for each in (group, foreign):
        switch_modules(db_session, each, {"mitglieder"})
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER)
    world = Env(client, bearer(idp.token()), group, foreign, membership, db_session)
    world.give("mitglieder")
    return world


def join_as_board(env: Env, group: Group) -> Membership:
    """Makes the member of the token a board member of another group.

    :param env: The world.
    :param group: The group to join.
    :return: The new membership.
    """
    membership = Membership(user_id=env.membership.user_id, group_id=group.id)
    membership.roles = [standard_role(env.db, group.id, "board")]
    env.db.add(membership)
    env.db.commit()
    return membership


def test_lists_the_defaults_with_usage_and_filters_by_kind(env: Env) -> None:
    """The default lists come with usage 0; ``kind`` narrows the answer."""
    rows = env.client.get(VALUES, headers=env.headers).json()
    assert {row["kind"] for row in rows} >= {"status", "area", "function"}
    assert all(row["usage"] == 0 and row["archived"] is False for row in rows)
    only = env.client.get(VALUES, params={"kind": "status"}, headers=env.headers).json()
    assert [row["kind"] for row in only] == ["status"] * len(only)
    assert [row["position"] for row in only] == sorted(row["position"] for row in only)
    assert env.client.get(VALUES, params={"kind": "nope"}, headers=env.headers).status_code == 422


def test_rights_and_module_switch(env: Env) -> None:
    """Reading needs the read right, changing the setup right, a module that is off answers 404."""
    env.give(None)
    assert env.client.get(VALUES, headers=env.headers).status_code == 403
    env.give(COMMITTEE_KEY)
    assert env.client.get(VALUES, headers=env.headers).status_code == 200
    body = {"kind": "status", "name": "Neu"}
    assert env.client.post(VALUES, json=body, headers=env.headers).status_code == 403
    first = env.ids("status")[0]
    assert (
        env.client.patch(f"{VALUES}/{first}", json={"name": "X"}, headers=env.headers).status_code
        == 403
    )
    assert env.client.delete(f"{VALUES}/{first}", headers=env.headers).status_code == 403
    order = {"kind": "status", "ids": [first]}
    assert env.client.put(f"{VALUES}/order", json=order, headers=env.headers).status_code == 403

    env.give("mitglieder")
    assert env.client.post(VALUES, json=body, headers=env.headers).status_code == 201
    env.group.enabled_modules = []
    env.db.commit()
    assert env.client.get(VALUES, headers=env.headers).status_code == 404
    assert env.client.post(VALUES, json=body, headers=env.headers).status_code == 404


def test_create_appends_and_refuses_a_taken_name(env: Env) -> None:
    """A new value goes to the end; the name is unique per list ignoring case, not across lists."""
    before = env.ids("function")
    created = env.client.post(
        VALUES, json={"kind": "function", "name": "  Beisitzer(in) "}, headers=env.headers
    )
    assert created.status_code == 201
    assert created.json()["name"] == "Beisitzer(in)"
    assert env.ids("function") == [*before, created.json()["id"]]

    clash = env.client.post(
        VALUES, json={"kind": "function", "name": "beisitzer(in)"}, headers=env.headers
    )
    assert clash.status_code == 409
    assert "schon" in clash.json()["detail"]["message"]
    # Another list may use the name
    other = env.client.post(
        VALUES, json={"kind": "relation", "name": "Beisitzer(in)"}, headers=env.headers
    )
    assert other.status_code == 201
    empty = env.client.post(VALUES, json={"kind": "relation", "name": "  "}, headers=env.headers)
    assert empty.status_code == 422


def test_rename_shows_on_the_periods_and_clashes_are_refused(env: Env) -> None:
    """Periods point at the value, so a new name is seen there; a taken name answers 409."""
    status = env.named("status", "Aktiv")
    person = RegisterPerson(account_id=env.group.account_id, member_number="1", last_name="Muster")
    env.db.add(person)
    env.db.flush()
    period = RegisterStatusPeriod(
        person_id=person.id, value_id=uuid.UUID(status["id"]), valid_from=date(2020, 1, 1)
    )
    env.db.add(period)
    env.db.commit()

    renamed = env.client.patch(
        f"{VALUES}/{status['id']}", json={"name": "Aktives Mitglied"}, headers=env.headers
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Aktives Mitglied"
    assert renamed.json()["usage"] == 1
    env.db.expire_all()
    assert env.db.get(RegisterStatusPeriod, period.id).value_id == uuid.UUID(status["id"])
    assert env.db.get(RegisterValue, period.value_id).name == "Aktives Mitglied"

    taken = env.client.patch(
        f"{VALUES}/{status['id']}", json={"name": "ehrenmitglied"}, headers=env.headers
    )
    assert taken.status_code == 409
    # Keeping the own name (here in another case) is no clash
    same = env.client.patch(
        f"{VALUES}/{status['id']}", json={"name": "aktives mitglied"}, headers=env.headers
    )
    assert same.status_code == 200


def test_delete_only_unused_values_and_say_how_often_it_is_used(env: Env) -> None:
    """A used value is refused with the number of uses; an unused one goes."""
    status = env.named("status", "Aktiv")
    person = RegisterPerson(account_id=env.group.account_id, member_number="1", last_name="Muster")
    env.db.add(person)
    env.db.flush()
    for year in (2018, 2021):
        env.db.add(
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=uuid.UUID(status["id"]),
                valid_from=date(year, 1, 1),
                valid_to=date(year, 12, 31),
            )
        )
    env.db.commit()

    refused = env.client.delete(f"{VALUES}/{status['id']}", headers=env.headers)
    assert refused.status_code == 409
    assert "2-mal" in refused.json()["detail"]["message"]
    assert env.named("status", "Aktiv")["usage"] == 2

    spare = env.named("status", "Extern")
    assert env.client.delete(f"{VALUES}/{spare['id']}", headers=env.headers).status_code == 204
    assert all(
        row["name"] != "Extern" for row in env.client.get(VALUES, headers=env.headers).json()
    )
    assert env.client.delete(f"{VALUES}/{spare['id']}", headers=env.headers).status_code == 404


def test_archive_and_restore_keep_the_value(env: Env) -> None:
    """Archiving marks the value and keeps it in the list; restoring brings it back."""
    value = env.named("status", "Passiv/Fördernd")
    url = f"{VALUES}/{value['id']}"
    assert env.client.patch(url, json={"archived": True}, headers=env.headers).json()["archived"]
    assert env.named("status", "Passiv/Fördernd")["archived"] is True
    back = env.client.patch(url, json={"archived": False}, headers=env.headers)
    assert back.json()["archived"] is False
    assert back.json()["name"] == "Passiv/Fördernd"


def test_reorder_sets_the_order_and_validates_the_ids(env: Env) -> None:
    """The named values come first in the given order, the rest follow; bad ids are refused."""
    ids = env.ids("status")
    wanted = [ids[2], ids[0]]
    response = env.client.put(
        f"{VALUES}/order", json={"kind": "status", "ids": wanted}, headers=env.headers
    )
    assert response.status_code == 200
    expected = [ids[2], ids[0], *[i for i in ids if i not in wanted]]
    assert [row["id"] for row in response.json()] == expected
    assert env.ids("status") == expected
    assert [row["position"] for row in response.json()] == list(range(len(expected)))

    twice = {"kind": "status", "ids": [ids[0], ids[0]]}
    assert env.client.put(f"{VALUES}/order", json=twice, headers=env.headers).status_code == 422
    # A value of another list is not part of this one
    wrong = {"kind": "area", "ids": [ids[0]]}
    assert env.client.put(f"{VALUES}/order", json=wrong, headers=env.headers).status_code == 404
    unknown = {"kind": "status", "ids": [str(uuid.uuid4())]}
    assert env.client.put(f"{VALUES}/order", json=unknown, headers=env.headers).status_code == 404


def test_area_group_and_function_role_must_belong_to_the_account(env: Env) -> None:
    """Links to a group or role of another club answer 404, links on other kinds 422."""
    second = make_group(env.db, "zweite", account=env.group.account)
    own_role = standard_role(env.db, second.id, "board")
    foreign_role = standard_role(env.db, env.foreign.id, "board")
    # The keeper also runs the second group: only then may they link its roles
    join_as_board(env, second)

    area = env.client.post(
        VALUES,
        json={"kind": "area", "name": "Kinderchor", "group_id": str(second.id)},
        headers=env.headers,
    )
    assert area.status_code == 201
    assert area.json()["group_id"] == str(second.id)
    function = env.client.post(
        VALUES,
        json={"kind": "function", "name": "Obmann", "role_id": str(own_role.id)},
        headers=env.headers,
    )
    assert function.status_code == 201
    assert function.json()["role_id"] == str(own_role.id)

    for body in (
        {"kind": "area", "name": "Fremdbereich", "group_id": str(env.foreign.id)},
        {"kind": "function", "name": "Fremdamt", "role_id": str(foreign_role.id)},
        {"kind": "area", "name": "Unbekannt", "group_id": str(uuid.uuid4())},
    ):
        assert env.client.post(VALUES, json=body, headers=env.headers).status_code == 404
    wrong_kind = [
        {"kind": "status", "name": "S", "group_id": str(second.id)},
        {"kind": "area", "name": "A", "role_id": str(own_role.id)},
        {"kind": "function", "name": "F", "group_id": str(second.id)},
    ]
    for body in wrong_kind:
        assert env.client.post(VALUES, json=body, headers=env.headers).status_code == 422

    url = f"{VALUES}/{area.json()['id']}"
    patch = env.client.patch(url, json={"group_id": str(env.foreign.id)}, headers=env.headers)
    assert patch.status_code == 404
    cleared = env.client.patch(url, json={"group_id": None}, headers=env.headers)
    assert cleared.json()["group_id"] is None


def test_values_of_another_club_are_not_found(env: Env) -> None:
    """A value of another account answers 404 on every route; reading shows only the own lists."""
    foreign = env.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == env.foreign.account_id,
            RegisterValue.kind == ValueKind.STATUS,
        )
    ).first()
    url = f"{VALUES}/{foreign.id}"
    assert env.client.patch(url, json={"name": "X"}, headers=env.headers).status_code == 404
    assert env.client.delete(url, headers=env.headers).status_code == 404
    order = {"kind": "status", "ids": [str(foreign.id)]}
    assert env.client.put(f"{VALUES}/order", json=order, headers=env.headers).status_code == 404
    listed = env.client.get(VALUES, headers=env.headers).json()
    assert str(foreign.id) not in {row["id"] for row in listed}


def test_two_groups_of_the_club_share_the_lists(env: Env) -> None:
    """The lists belong to the account: a change in one group shows in the other."""
    second = make_group(env.db, "zweite", account=env.group.account)
    switch_modules(env.db, second, {"mitglieder"})
    api_member(env.db, second, Role.MEMBER)
    env.db.commit()
    created = env.client.post(
        VALUES, json={"kind": "relation", "name": "Ehepartner"}, headers=env.headers
    )
    assert created.status_code == 201
    membership = env.db.scalars(select(Membership).where(Membership.group_id == second.id)).one()
    membership.roles = [standard_role(env.db, second.id, "mitglieder")]
    env.db.commit()
    rows = env.client.get(
        "/api/v1/g/zweite/register/values", params={"kind": "relation"}, headers=env.headers
    ).json()
    assert "Ehepartner" in [row["name"] for row in rows]


def test_linking_a_role_needs_the_right_to_manage_roles_in_its_group(env: Env) -> None:
    """Setting or changing role_id needs gruppe.rollen in the role's group; removing does not."""
    second = make_group(env.db, "zweite", account=env.group.account)
    own_role = standard_role(env.db, env.group.id, "board")
    other_role = standard_role(env.db, second.id, "board")
    body = {"kind": "function", "name": "Obmann", "role_id": str(own_role.id)}

    # A keeper without the right to manage roles may not hand out the board's rights
    denied = env.client.post(VALUES, json=body, headers=env.headers)
    assert denied.status_code == 403
    assert "Rolle" in denied.json()["detail"]["message"]
    plain = env.client.post(VALUES, json={**body, "role_id": None}, headers=env.headers)
    assert plain.status_code == 201
    url = f"{VALUES}/{plain.json()['id']}"
    patch = env.client.patch(url, json={"role_id": str(own_role.id)}, headers=env.headers)
    assert patch.status_code == 403

    # The board of the group may; a role of a group where they hold no such right stays refused
    env.give("board")
    assert env.client.patch(url, json={"role_id": str(own_role.id)}, headers=env.headers).is_success
    other = env.client.patch(url, json={"role_id": str(other_role.id)}, headers=env.headers)
    assert other.status_code == 403
    join_as_board(env, second)
    assert env.client.patch(
        url, json={"role_id": str(other_role.id)}, headers=env.headers
    ).is_success

    # Without the right the link can still be removed, and a foreign link stays when renaming
    env.give("mitglieder")
    renamed = env.client.patch(url, json={"name": "Obmann 2"}, headers=env.headers)
    assert renamed.status_code == 200
    assert renamed.json()["role_id"] == str(other_role.id)
    swapped = env.client.patch(url, json={"role_id": str(own_role.id)}, headers=env.headers)
    assert swapped.status_code == 403
    removed = env.client.patch(url, json={"role_id": None}, headers=env.headers)
    assert removed.status_code == 200
    assert removed.json()["role_id"] is None


def test_names_are_unique_ignoring_case_in_the_database(env: Env) -> None:
    """The unique index has the last word: a clash past the check becomes a 409, not a 500."""
    env.db.add(
        RegisterValue(
            account_id=env.group.account_id, kind=ValueKind.RELATION, name="Partner", position=0
        )
    )
    env.db.commit()
    with pytest.raises(RegisterValueError) as raised:
        env.db.add(
            RegisterValue(
                account_id=env.group.account_id, kind=ValueKind.RELATION, name="PARTNER", position=1
            )
        )
        flush_checked(env.db)
    assert raised.value.status == 409
    clash = env.client.post(
        VALUES, json={"kind": "relation", "name": "pARTNER"}, headers=env.headers
    )
    assert clash.status_code == 409


def test_a_status_has_a_meaning_apart_from_its_name(env: Env) -> None:
    """A known name brings its meaning, a rename keeps it, another list has none (#1066)."""
    gone = env.named("status", "Ausgetreten")
    assert gone["meaning"] == "left"
    url = f"{VALUES}/{gone['id']}"
    renamed = env.client.patch(url, json={"name": "Austritt"}, headers=env.headers).json()
    assert (renamed["name"], renamed["meaning"]) == ("Austritt", "left")

    def create(**body: str | None) -> Any:
        return env.client.post(VALUES, json=body, headers=env.headers)

    none = create(kind="status", name="Ausgetreten", meaning=None).json()
    assert none["meaning"] is None
    env.client.delete(f"{VALUES}/{none['id']}", headers=env.headers)
    assert create(kind="status", name="AUSGETRETEN").json()["meaning"] == "left"
    own = create(kind="status", name="Ruht").json()
    assert own["meaning"] is None
    assert create(kind="status", name="Weggezogen", meaning="left").json()["meaning"] == "left"
    changed = env.client.patch(
        f"{VALUES}/{own['id']}", json={"meaning": "guest"}, headers=env.headers
    )
    assert changed.json()["meaning"] == "guest"
    cleared = env.client.patch(f"{VALUES}/{own['id']}", json={"meaning": None}, headers=env.headers)
    assert cleared.json()["meaning"] is None

    assert create(kind="function", name="Ausgetreten").json()["meaning"] is None
    assert create(kind="function", name="Beirat", meaning="left").status_code == 422
    assert create(kind="status", name="Neu", meaning="unknown").status_code == 422
