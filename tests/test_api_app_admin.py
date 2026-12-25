# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the app administration (#921).

Accounts, creating a group, quota profiles and the shared catalog call the same functions as the
pages below ``/admin``. The tests check the rights (only an app admin, everybody else 403, no
token 401), the rules the shared functions pass on (409, 422 with the German text) and the effect on
the database.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import make_group, make_user
from tests.test_accounts import build_world, exported_archive
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Account,
    AccountState,
    Group,
    Membership,
    Piece,
    QuotaProfile,
    Role,
    ScoreSet,
    ScoreSetStatus,
)
from tutti.stats.daily import snapshot_all

BASE = "/api/v1/admin"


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
def admin(idp: FakeIdp) -> dict[str, str]:
    """Headers of a token that carries the group of the app admins.

    :param idp: The fake IdP.
    :return: Bearer header; the app turns the group into ``User.is_admin`` at the request.
    """
    return bearer(idp.token(groups=["tutti-admins"]))


def new_account(client: TestClient, admin: dict[str, str], db: Session, name: str = "Neu") -> dict:
    """Creates an account through the API with a fresh user as its owner.

    :param client: Test client.
    :param admin: Headers of the app admin.
    :param db: Database session of the test.
    :param name: Name of the account.
    :return: The answer of the API.
    """
    owner = make_user(db, "Besitzer")
    response = client.post(
        f"{BASE}/accounts", headers=admin, json={"name": name, "owner_email": owner.email}
    )
    assert response.status_code == 201
    return response.json()


def test_account_lifecycle(client: TestClient, admin: dict[str, str], db_session: Session) -> None:
    """An admin creates, renames, sets the state of, lists and fills an account."""
    owner = make_user(db_session, "Besitzerin")
    other = make_user(db_session, "Zweiter")
    created = client.post(
        f"{BASE}/accounts",
        headers=admin,
        json={"name": " Musikverein  Neu ", "owner_email": owner.email.upper()},
    )
    account_id = created.json()["id"]
    renamed = client.patch(f"{BASE}/accounts/{account_id}", headers=admin, json={"name": "Anders"})
    stated = client.patch(
        f"{BASE}/accounts/{account_id}", headers=admin, json={"state": "read_only"}
    )
    added = client.post(
        f"{BASE}/accounts/{account_id}/owners", headers=admin, json={"email": other.email}
    )
    listed = client.get(f"{BASE}/accounts", headers=admin)

    assert created.status_code == 201
    assert created.json()["name"] == "Musikverein Neu"
    assert [o["email"] for o in created.json()["owners"]] == [owner.email]
    assert renamed.json()["name"] == "Anders"
    assert stated.json()["state"] == "read_only"
    assert added.status_code == 201 and len(added.json()["owners"]) == 2
    assert account_id in [a["id"] for a in listed.json()]
    db_session.expire_all()
    assert db_session.get(Account, created.json()["id"]).state == AccountState.READ_ONLY


def test_account_errors(client: TestClient, admin: dict[str, str], db_session: Session) -> None:
    """Unknown owners, bad names and bodies without a change are refused."""
    account = new_account(client, admin, db_session)
    unknown = client.post(
        f"{BASE}/accounts", headers=admin, json={"name": "X", "owner_email": "nobody@example.org"}
    )
    blank = client.patch(f"{BASE}/accounts/{account['id']}", headers=admin, json={"name": "   "})
    empty = client.patch(f"{BASE}/accounts/{account['id']}", headers=admin, json={})
    missing = client.patch(
        f"{BASE}/accounts/00000000-0000-0000-0000-000000000000", headers=admin, json={"name": "A"}
    )
    no_owner = client.post(
        f"{BASE}/accounts/{account['id']}/owners", headers=admin, json={"email": "no@example.org"}
    )

    assert unknown.status_code == 422 and "keinen Benutzer" in unknown.json()["detail"]["message"]
    assert blank.status_code == 422
    assert empty.status_code == 422
    assert missing.status_code == 404
    assert no_owner.status_code == 422


def test_owners_are_removed_but_the_last_one_stays(
    client: TestClient, admin: dict[str, str], db_session: Session
) -> None:
    """An owner goes, the last one is refused, a stranger is 404."""
    account = new_account(client, admin, db_session)
    second = make_user(db_session, "Zweiter")
    client.post(
        f"{BASE}/accounts/{account['id']}/owners", headers=admin, json={"email": second.email}
    )
    first_id = account["owners"][0]["id"]
    stranger = make_user(db_session, "Fremd")

    removed = client.delete(f"{BASE}/accounts/{account['id']}/owners/{first_id}", headers=admin)
    last = client.delete(f"{BASE}/accounts/{account['id']}/owners/{second.id}", headers=admin)
    not_owner = client.delete(
        f"{BASE}/accounts/{account['id']}/owners/{stranger.id}", headers=admin
    )

    assert removed.status_code == 204
    assert (
        last.status_code == 409 and "mindestens einen Besitzer" in last.json()["detail"]["message"]
    )
    assert not_owner.status_code == 404


def test_a_group_moves_to_another_account(
    client: TestClient, admin: dict[str, str], db_session: Session
) -> None:
    """The group changes the account; an unknown group is 404."""
    account = new_account(client, admin, db_session)
    group = make_group(db_session, "wandert")

    moved = client.post(
        f"{BASE}/accounts/{account['id']}/groups", headers=admin, json={"group_id": str(group.id)}
    )
    unknown = client.post(
        f"{BASE}/accounts/{account['id']}/groups",
        headers=admin,
        json={"group_id": "00000000-0000-0000-0000-000000000000"},
    )

    assert moved.status_code == 200
    assert [g["slug"] for g in moved.json()["groups"]] == ["wandert"]
    assert unknown.status_code == 404
    db_session.expire_all()
    assert str(db_session.get(Group, group.id).account_id) == account["id"]


def test_import_of_an_export(
    client: TestClient, admin: dict[str, str], settings: Settings, db_session: Session
) -> None:
    """The ZIP of an export becomes a new account; garbage is 422."""
    source, _, _ = build_world(db_session, settings)
    archive = exported_archive(db_session, settings, source)

    imported = client.post(
        f"{BASE}/accounts/import",
        headers=admin,
        files={"file": ("export.zip", archive.read_bytes(), "application/zip")},
    )
    broken = client.post(
        f"{BASE}/accounts/import",
        headers=admin,
        files={"file": ("x.zip", b"nope", "application/zip")},
    )

    assert imported.status_code == 201
    assert imported.json()["account"]["groups"]
    assert broken.status_code == 422 and "kein ZIP" in broken.json()["detail"]["message"]


def test_group_is_created_for_an_account(
    client: TestClient, admin: dict[str, str], db_session: Session
) -> None:
    """The creating admin becomes editor; a taken slug is 409, an unknown account 422."""
    account = new_account(client, admin, db_session)

    created = client.post(
        f"{BASE}/groups",
        headers=admin,
        json={"name": "Stadtkapelle Süd", "account_id": account["id"]},
    )
    taken = client.post(f"{BASE}/groups", headers=admin, json={"name": "Stadtkapelle Süd"})
    no_account = client.post(
        f"{BASE}/groups",
        headers=admin,
        json={"name": "Andere", "account_id": "00000000-0000-0000-0000-000000000000"},
    )

    assert created.status_code == 201
    assert created.json()["slug"] == "stadtkapelle-sued"
    assert created.json()["account_id"] == account["id"]
    assert taken.status_code == 409 and "Kurzname" in taken.json()["detail"]["message"]
    assert no_account.status_code == 422
    group = db_session.scalar(select(Group).where(Group.slug == "stadtkapelle-sued"))
    membership = db_session.scalar(select(Membership).where(Membership.group_id == group.id))
    assert [role.key for role in membership.roles] == [Role.EDITOR.value]


def test_a_full_account_gets_no_further_group(
    client: TestClient, admin: dict[str, str], settings: Settings, db_session: Session
) -> None:
    """With quotas on, a group beyond `max_groups` answers 409 with the quota code."""
    client.app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = new_account(client, admin, db_session)
    profile = client.post(
        f"{BASE}/quota-profiles", headers=admin, json={"name": "Keine", "max_groups": 0}
    ).json()
    client.put(
        f"{BASE}/accounts/{account['id']}/quota", headers=admin, json={"profile_id": profile["id"]}
    )

    refused = client.post(
        f"{BASE}/groups", headers=admin, json={"name": "Zu viel", "account_id": account["id"]}
    )

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "quota_exceeded"
    assert refused.json()["detail"]["metric"] == "groups"


def test_quota_profiles_and_the_quota_of_an_account(
    client: TestClient, admin: dict[str, str], db_session: Session
) -> None:
    """Profiles are created, changed and deleted; an account gets one with its own limits."""
    account = new_account(client, admin, db_session)

    created = client.post(
        f"{BASE}/quota-profiles",
        headers=admin,
        json={"name": "Klein", "max_members": 20, "max_storage_bytes": 1024, "modules": ["noten"]},
    )
    profile_id = created.json()["id"]
    twin = client.post(f"{BASE}/quota-profiles", headers=admin, json={"name": "Klein"})
    negative = client.post(
        f"{BASE}/quota-profiles", headers=admin, json={"name": "Neg", "max_groups": -1}
    )
    saved = client.put(
        f"{BASE}/quota-profiles/{profile_id}",
        headers=admin,
        json={"name": "Mittel", "max_members": 50},
    )
    assigned = client.put(
        f"{BASE}/accounts/{account['id']}/quota",
        headers=admin,
        json={"profile_id": profile_id, "overrides": {"members": 5}},
    )
    bad_override = client.put(
        f"{BASE}/accounts/{account['id']}/quota",
        headers=admin,
        json={"profile_id": profile_id, "overrides": {"members": -3}},
    )
    unknown_profile = client.put(
        f"{BASE}/accounts/{account['id']}/quota",
        headers=admin,
        json={"profile_id": "00000000-0000-0000-0000-000000000000"},
    )
    listed = client.get(f"{BASE}/quota-profiles", headers=admin)
    deleted = client.delete(f"{BASE}/quota-profiles/{profile_id}", headers=admin)

    assert created.status_code == 201 and created.json()["modules"] == ["noten"]
    assert twin.status_code == 409 and "schon ein Profil" in twin.json()["detail"]["message"]
    assert negative.status_code == 422
    assert saved.json()["name"] == "Mittel" and saved.json()["max_storage_bytes"] is None
    assert assigned.json()["quota_profile_id"] == profile_id
    assert assigned.json()["quota_overrides"] == {"members": 5}
    assert bad_override.status_code == 422
    assert unknown_profile.status_code == 404
    assert [p["name"] for p in listed.json()] == ["Mittel"]
    assert deleted.status_code == 204
    db_session.expire_all()
    assert db_session.scalar(select(QuotaProfile)) is None
    assert db_session.get(Account, account["id"]).quota_profile_id is None


def test_catalog_pieces(client: TestClient, admin: dict[str, str], db_session: Session) -> None:
    """Reference pieces are added, found, changed and deleted; a piece in use stays."""
    created = client.post(
        f"{BASE}/catalog",
        headers=admin,
        json={"title": " Böhmischer Traum ", "composer": "Norbert"},
    )
    piece_id = created.json()["id"]
    blank = client.post(f"{BASE}/catalog", headers=admin, json={"title": "  "})
    found = client.get(f"{BASE}/catalog", headers=admin, params={"q": "bohmischer"})
    saved = client.put(
        f"{BASE}/catalog/{piece_id}", headers=admin, json={"title": "Neuer Titel", "genre": "Polka"}
    )

    assert created.status_code == 201 and created.json()["title"] == "Böhmischer Traum"
    assert blank.status_code == 422 and "Titel" in blank.json()["detail"]["message"]
    assert [p["id"] for p in found.json()["items"]] == [piece_id]
    assert saved.json()["composer"] is None and saved.json()["genre"] == "Polka"

    piece = db_session.get(Piece, piece_id)
    group = make_group(db_session, "nutzt")
    score_set = ScoreSet(group_id=group.id, piece_id=piece.id, status=ScoreSetStatus.COMPLETE)
    db_session.add(score_set)
    db_session.commit()
    in_use = client.delete(f"{BASE}/catalog/{piece_id}", headers=admin)
    db_session.delete(score_set)
    db_session.commit()
    deleted = client.delete(f"{BASE}/catalog/{piece_id}", headers=admin)

    assert in_use.status_code == 409 and "in Gebrauch" in in_use.json()["detail"]["message"]
    assert deleted.status_code == 204
    assert client.delete(f"{BASE}/catalog/{piece_id}", headers=admin).status_code == 404


def test_a_piece_of_an_account_is_no_reference_piece(
    client: TestClient, admin: dict[str, str], db_session: Session
) -> None:
    """The catalog routes never touch the piece of an account."""
    group = make_group(db_session, "eigen")
    own = Piece(account_id=group.account_id, title="Eigenes")
    db_session.add(own)
    db_session.commit()

    assert (
        client.put(f"{BASE}/catalog/{own.id}", headers=admin, json={"title": "Fremd"}).status_code
        == 404
    )
    assert client.delete(f"{BASE}/catalog/{own.id}", headers=admin).status_code == 404


ADMIN_ROUTES = [
    ("GET", "/accounts", None),
    ("GET", "/accounts/{id}", None),
    ("GET", "/groups", None),
    ("GET", "/stats", None),
    ("GET", "/general", None),
    ("POST", "/accounts", {"name": "A", "owner_email": "a@example.org"}),
    ("POST", "/accounts/import", None),
    ("PATCH", "/accounts/{id}", {"name": "A"}),
    ("POST", "/accounts/{id}/groups", {"group_id": "{id}"}),
    ("POST", "/accounts/{id}/owners", {"email": "a@example.org"}),
    ("DELETE", "/accounts/{id}/owners/{id}", None),
    ("PUT", "/accounts/{id}/quota", {}),
    ("POST", "/groups", {"name": "G"}),
    ("GET", "/quota-profiles", None),
    ("POST", "/quota-profiles", {"name": "P"}),
    ("PUT", "/quota-profiles/{id}", {"name": "P"}),
    ("DELETE", "/quota-profiles/{id}", None),
    ("GET", "/catalog", None),
    ("POST", "/catalog", {"title": "T"}),
    ("PUT", "/catalog/{id}", {"title": "T"}),
    ("DELETE", "/catalog/{id}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ROUTES)
def test_only_an_app_admin_reaches_the_routes(
    client: TestClient,
    idp: FakeIdp,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    """A plain user gets 403, a request without a token 401."""
    zero = "00000000-0000-0000-0000-000000000000"
    url = BASE + path.replace("{id}", zero)
    payload = {k: (zero if v == "{id}" else v) for k, v in body.items()} if body else None
    plain = bearer(idp.token())

    refused = client.request(method, url, headers=plain, json=payload)
    anonymous = client.request(method, url, json=payload)

    assert refused.status_code == 403
    assert anonymous.status_code == 401


def test_the_reading_pages_have_their_routes(
    client: TestClient,
    admin: dict[str, str],
    db_session: Session,
    settings: Settings,
) -> None:
    """Groups, one account, the figures of all accounts and the general data read like the pages."""
    account, group, owner = build_world(db_session, settings)
    snapshot_all(db_session, today())

    groups = client.get(f"{BASE}/groups", headers=admin)
    detail = client.get(f"{BASE}/accounts/{account.id}", headers=admin)
    stats = client.get(f"{BASE}/stats", headers=admin)
    general = client.get(f"{BASE}/general", headers=admin)

    assert groups.status_code == detail.status_code == stats.status_code == 200
    assert {"id": str(group.id), "slug": "orchester", "name": "Orchester"}.items() <= next(
        each for each in groups.json() if each["slug"] == "orchester"
    ).items()
    assert next(each for each in groups.json() if each["slug"] == "orchester")["account_id"] == str(
        account.id
    )
    body = detail.json()
    assert body["name"] == "Musikverein Beispielstadt"
    assert [each["email"] for each in body["owners"]] == [owner.email]
    assert [each["slug"] for each in body["groups"]] == ["orchester"]
    assert {line["metric"] for line in body["usage"]} >= {"storage", "members", "groups"}
    groups_line = next(line for line in body["usage"] if line["metric"] == "groups")
    assert groups_line["used"] == 1
    assert body["quota_history"]["quota_groups"][-1] == {"day": today().isoformat(), "value": 1}
    assert "quota_storage" in body["quota_history"] and body["exports"] == []
    row = next(each for each in stats.json() if each["id"] == str(account.id))
    assert row["name"] == "Musikverein Beispielstadt" and row["groups"] == 1
    assert row["figures"]["sets_complete"] == 1 and "quota_storage" in row["quota"]
    assert "Böhmischer" not in str(row)
    assert general.status_code == 200


def test_an_unknown_account_has_no_detail(client: TestClient, admin: dict[str, str]) -> None:
    """A random id answers 404."""
    unknown = client.get(f"{BASE}/accounts/00000000-0000-0000-0000-000000000000", headers=admin)

    assert unknown.status_code == 404


def test_the_groups_of_an_account_to_be_deleted_stay_out(
    client: TestClient, admin: dict[str, str], db_session: Session, settings: Settings
) -> None:
    """The list reads like the page: nothing of an account marked for deletion."""
    account, _, _ = build_world(db_session, settings)
    account.state = AccountState.DELETION
    db_session.commit()

    slugs = [each["slug"] for each in client.get(f"{BASE}/groups", headers=admin).json()]

    assert "orchester" not in slugs


def test_the_general_data_show_the_relay_without_its_password(
    client: TestClient, admin: dict[str, str], settings: Settings
) -> None:
    """Instance, provider, licence and relay come through, a secret never does."""
    settings.instance_name = "Stadtkapelle Beispielstadt"
    settings.source_url = "https://github.com/tutti-verein/tutti"
    settings.smtp_host = "mail.example.org"
    settings.smtp_from_address = "tutti@example.org"
    settings.smtp_user = "tutti"
    settings.smtp_password = SecretStr("geheim-geheim")
    settings.smtp_security = "ssl"

    response = client.get(f"{BASE}/general", headers=admin)
    body = response.json()

    assert response.status_code == 200
    assert body["instance_name"] == "Stadtkapelle Beispielstadt"
    assert body["oidc_provider"] == settings.oidc_provider
    assert body["license"] == "AGPL-3.0-or-later"
    assert body["source_url"] == "https://github.com/tutti-verein/tutti"
    assert body["license_url"].startswith("https://github.com/tutti-verein/tutti/")
    assert body["license_url"].endswith("/LICENSE")
    assert body["changelog_url"].startswith("https://github.com/tutti-verein/tutti/releases")
    assert body["mail"]["enabled"] is True
    assert (body["mail"]["host"], body["mail"]["security"], body["mail"]["login"]) == (
        "mail.example.org",
        "ssl",
        True,
    )
    assert (
        body["mail"]["sender"].endswith("<tutti@example.org>")
        or "tutti@example.org" in body["mail"]["sender"]
    )
    assert "geheim-geheim" not in response.text
    assert set(body["build"]) == {"version", "revision", "created", "previous_tag", "changes"}


def test_the_general_data_without_relay_or_source(
    client: TestClient, admin: dict[str, str], settings: Settings
) -> None:
    """Without SMTP and SOURCE_URL the relay is off and the links are null."""
    settings.smtp_host = ""
    settings.source_url = ""

    body = client.get(f"{BASE}/general", headers=admin).json()

    assert body["mail"]["enabled"] is False
    assert body["source_url"] is None and body["license_url"] is None
    assert body["changelog_url"] is None
