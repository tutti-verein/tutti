# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the shared instrument list and its synonyms (#920).

The group routes (``/api/v1/g/{slug}/instruments``) and the app admin routes
(``/api/v1/admin/instruments``) call the same functions as the web pages. The tests check the
rights, the rules of the shared functions that the API passes on (409, 422 with the German text) and
that a group never sees or deletes the synonyms of another account.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    Group,
    Instrument,
    InstrumentSection,
    InstrumentSynonym,
    Role,
    User,
)

BASE = "/api/v1/g/beispielstadt/instruments"
ADMIN = "/api/v1/admin/instruments"


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the token user as editor (writes in the score archive).

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispielstadt")
    api_member(db_session, created, Role.EDITOR)
    return created


def admin_headers(idp: FakeIdp) -> dict[str, str]:
    """Headers of a token that carries the group of the app admins.

    :param idp: The fake IdP.
    :return: Bearer header; the app turns the group into ``User.is_admin`` at the request.
    """
    return bearer(idp.token(groups=["tutti-admins"]))


def names(db: Session) -> list[str]:
    """Lists the instrument names in list order.

    :param db: Database session of the test.
    :return: Names ordered by ``sort_order``.
    """
    db.expire_all()
    return list(db.scalars(select(Instrument.name).order_by(Instrument.sort_order)))


def instrument(db: Session, name: str) -> Instrument:
    """Loads an instrument of the base list.

    :param db: Database session of the test.
    :param name: Instrument name.
    :return: The instrument.
    """
    return db.scalars(select(Instrument).where(Instrument.name == name)).one()


def test_group_reads_the_list_with_standard_and_own_synonyms_only(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Another account's synonym never shows; the standard ones are marked as such."""
    horn = instrument(db_session, names(db_session)[3])
    other = make_group(
        db_session,
        "fremd",
        account=create_account(
            db_session,
            "Fremd",
            [User(oidc_subject="fremd-owner", display_name="Fremd", email="f@example.org")],
        ),
    )
    db_session.add_all(
        [
            InstrumentSynonym(instrument_id=horn.id, synonym="Standardwort", account_id=None),
            InstrumentSynonym(
                instrument_id=horn.id, synonym="Eigenwort", account_id=group.account_id
            ),
            InstrumentSynonym(
                instrument_id=horn.id, synonym="Fremdwort", account_id=other.account_id
            ),
        ]
    )
    db_session.commit()

    response = client.get(BASE, headers=bearer(idp.token()))

    shown = next(item for item in response.json()["instruments"] if item["id"] == str(horn.id))
    scopes = {item["synonym"]: item["scope"] for item in shown["synonyms"]}
    assert response.status_code == 200
    assert scopes.get("Standardwort") == "standard" and scopes.get("Eigenwort") == "own"
    assert "Fremdwort" not in scopes
    assert [item["position"] for item in response.json()["instruments"]] == sorted(
        item["position"] for item in response.json()["instruments"]
    )


def test_group_adds_orders_moves_and_sorts_instruments(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With a single account a group adds, moves, orders and sorts instruments."""
    headers = bearer(idp.token())

    created = client.post(
        BASE, headers=headers, json={"name": "Alphorn", "section": "blech", "after": "start"}
    )
    new_id = created.json()["id"]
    moved = client.post(f"{BASE}/{new_id}/move", headers=headers, json={"direction": "down"})
    ids = [item["id"] for item in moved.json()["instruments"]]
    reordered = client.put(BASE + "/order", headers=headers, json={"ids": list(reversed(ids))})
    sorted_into = client.patch(f"{BASE}/{new_id}", headers=headers, json={"section": "holz"})

    assert created.status_code == 201 and created.json()["section"] == "blech"
    assert moved.status_code == 200 and moved.json()["can_add"] is True
    assert names(db_session)[1] == "Alphorn" or "Alphorn" in names(db_session)
    assert [item["id"] for item in reordered.json()["instruments"]] == list(reversed(ids))
    assert sorted_into.json()["section"] == InstrumentSection.HOLZ.value


def test_group_cannot_name_a_taken_or_tuned_instrument(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """The rules answer 409 or 422 with the German text, an unknown place 404."""
    headers = bearer(idp.token())
    taken = names(db_session)[0]

    same = client.post(BASE, headers=headers, json={"name": taken})
    tuned = client.post(BASE, headers=headers, json={"name": "Klarinette in B"})
    nowhere = client.post(BASE, headers=headers, json={"name": "Neu", "after": "x"})
    bad_order = client.put(BASE + "/order", headers=headers, json={"ids": [new_uuid()] * 2})

    assert same.status_code == 409 and tuned.status_code == 422 and bad_order.status_code == 422
    assert "Stimmung" in tuned.json()["detail"]["message"]
    assert nowhere.status_code == 404


def new_uuid() -> str:
    """Makes an id no instrument has.

    :return: A random UUID as text.
    """
    import uuid

    return str(uuid.uuid4())


def test_group_synonyms_belong_to_the_account(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A group adds and deletes its own synonym, never a standard one or one of another account."""
    headers = bearer(idp.token())
    horn = instrument(db_session, names(db_session)[3])
    standard = InstrumentSynonym(instrument_id=horn.id, synonym="Standard", account_id=None)
    db_session.add(standard)
    db_session.commit()

    added = client.post(f"{BASE}/{horn.id}/synonyms", headers=headers, json={"synonym": "Wald"})
    again = client.post(f"{BASE}/{horn.id}/synonyms", headers=headers, json={"synonym": "wald"})
    own = next(item for item in added.json()["synonyms"] if item["synonym"] == "Wald")
    refused = client.delete(f"{BASE}/{horn.id}/synonyms/{standard.id}", headers=headers)
    foreign_account = create_account(
        db_session, "Fremd", [User(oidc_subject="f", display_name="F", email="f@example.org")]
    )
    foreign = InstrumentSynonym(
        instrument_id=horn.id, synonym="Fremd", account_id=foreign_account.id
    )
    db_session.add(foreign)
    db_session.commit()
    foreign_id = foreign.id
    foreign_refused = client.delete(f"{BASE}/{horn.id}/synonyms/{foreign_id}", headers=headers)
    removed = client.delete(f"{BASE}/{horn.id}/synonyms/{own['id']}", headers=headers)

    assert added.status_code == 201 and own["scope"] == "own"
    assert again.status_code == 409
    assert refused.status_code == 404
    assert foreign_refused.status_code == 404
    db_session.expire_all()
    assert db_session.get(InstrumentSynonym, foreign_id) is not None
    assert removed.status_code == 204


def test_several_accounts_leave_the_list_to_the_app_admin(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With a second account a group may still add synonyms but not change the list (403)."""
    create_account(
        db_session, "Zweit", [User(oidc_subject="z", display_name="Z", email="z@example.org")]
    )
    db_session.commit()
    headers = bearer(idp.token())
    first = instrument(db_session, names(db_session)[0])

    listed = client.get(BASE, headers=headers)
    added = client.post(BASE, headers=headers, json={"name": "Neu"})
    ordered = client.put(BASE + "/order", headers=headers, json={"ids": []})
    moved = client.post(f"{BASE}/{first.id}/move", headers=headers, json={"direction": "down"})
    sectioned = client.patch(f"{BASE}/{first.id}", headers=headers, json={"section": "holz"})
    synonym = client.post(f"{BASE}/{first.id}/synonyms", headers=headers, json={"synonym": "Zz"})

    assert listed.json()["can_add"] is False
    assert {added.status_code, ordered.status_code, moved.status_code, sectioned.status_code} == {
        403
    }
    assert synonym.status_code == 201


def test_who_writes_in_the_inventory_reads_the_list(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """They choose the instrument of an item from it (#1398), but may not maintain it."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten", "inventar"]
    api_member(db_session, group, Role.MEMBER, extra_roles=("inventar",))
    headers = bearer(idp.token())

    listed = client.get(BASE, headers=headers)
    assert listed.status_code == 200
    assert listed.json()["can_add"] is False
    found = [item["name"] for item in listed.json()["instruments"]]
    assert found == names(db_session)
    first = listed.json()["instruments"][0]["id"]
    assert client.post(BASE, headers=headers, json={"name": "Neu"}).status_code == 403
    assert (
        client.post(
            f"{BASE}/{first}/synonyms", headers=headers, json={"synonym": "Neu"}
        ).status_code
        == 403
    )

    # Without the module the right opens nothing
    group.enabled_modules = ["noten"]
    db_session.commit()
    assert client.get(BASE, headers=headers).status_code == 403


def test_member_without_the_right_gets_403_and_outsider_404(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """A plain member may not maintain the instruments, a foreign group answers 404."""
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    make_group(db_session, "fremd")
    headers = bearer(idp.token())

    assert client.get(BASE, headers=headers).status_code == 403
    assert client.post(BASE, headers=headers, json={"name": "Neu"}).status_code == 403
    assert client.get("/api/v1/g/fremd/instruments", headers=headers).status_code == 404


def test_app_admin_maintains_the_list_with_standard_synonyms(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """The app admin adds, renames, sorts, orders and deletes instruments and standard synonyms."""
    headers = admin_headers(idp)

    created = client.post(ADMIN, headers=headers, json={"name": "Basstuba", "section": "blech"})
    new_id = created.json()["id"]
    renamed = client.patch(f"{ADMIN}/{new_id}", headers=headers, json={"name": "Kontrabass-Tuba"})
    sectioned = client.patch(f"{ADMIN}/{new_id}", headers=headers, json={"section": "sonstiges"})
    moved = client.post(f"{ADMIN}/{new_id}/move", headers=headers, json={"direction": "up"})
    ids = [item["id"] for item in moved.json()["instruments"]]
    ordered = client.put(ADMIN + "/order", headers=headers, json={"ids": list(reversed(ids))})
    synonym = client.post(
        f"{ADMIN}/{new_id}/synonyms", headers=headers, json={"synonym": "Pumpbass"}
    )
    listed = client.get(ADMIN, headers=headers)
    synonym_id = synonym.json()["synonyms"][0]["id"]
    removed_synonym = client.delete(f"{ADMIN}/{new_id}/synonyms/{synonym_id}", headers=headers)
    deleted = client.delete(f"{ADMIN}/{new_id}", headers=headers)

    assert created.status_code == 201 and renamed.json()["name"] == "Kontrabass-Tuba"
    assert sectioned.json()["section"] == "sonstiges"
    assert ordered.status_code == 200 and listed.json()["can_add"] is True
    assert synonym.status_code == 201 and synonym.json()["synonyms"][0]["scope"] == "standard"
    assert removed_synonym.status_code == 204 and deleted.status_code == 204
    assert "Kontrabass-Tuba" not in names(db_session)


def test_app_admin_cannot_delete_an_instrument_in_use_nor_an_account_synonym(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """An account's synonym is 404 for the app admin; an empty change is 422."""
    headers = admin_headers(idp)
    horn = instrument(db_session, names(db_session)[3])
    own = InstrumentSynonym(instrument_id=horn.id, synonym="Eigen", account_id=group.account_id)
    db_session.add(own)
    db_session.commit()

    refused = client.delete(f"{ADMIN}/{horn.id}/synonyms/{own.id}", headers=headers)
    empty = client.patch(f"{ADMIN}/{horn.id}", headers=headers, json={})
    unknown = client.delete(f"{ADMIN}/{new_uuid()}", headers=headers)

    assert refused.status_code == 404
    assert empty.status_code == 422
    assert unknown.status_code == 404


def test_only_an_app_admin_reaches_the_admin_routes(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A member, even an owner of a group, gets 403; without a token 401."""
    headers = bearer(idp.token())

    assert client.get(ADMIN, headers=headers).status_code == 403
    assert client.post(ADMIN, headers=headers, json={"name": "Neu"}).status_code == 403
    assert client.get(ADMIN).status_code == 401


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PUT", "/order", {"ids": []}),
        ("POST", "/{id}/move", {"direction": "down"}),
        ("PATCH", "/{id}", {"name": "Neu"}),
        ("DELETE", "/{id}", None),
        ("POST", "/{id}/synonyms", {"synonym": "Zz"}),
        ("DELETE", "/{id}/synonyms/{id}", None),
    ],
)
def test_every_admin_route_refuses_a_member(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    method: str,
    suffix: str,
    body: dict | None,
) -> None:
    """Each app admin route answers 403 to a group owner who is no app admin."""
    headers = bearer(idp.token())
    first = instrument(db_session, names(db_session)[0])

    response = client.request(
        method, ADMIN + suffix.replace("{id}", str(first.id)), headers=headers, json=body
    )

    assert response.status_code == 403
