# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the core name their field (#1271).

Groups, roles, members, accounts, quotas, instruments, the own settings and the calendar: wrong
requests go to the API and the path of the field is compared. The forms of the web read the same
errors and show the message at the field. That no refusal of the core is left out is checked by
``test_refused_fields.py`` in the source. All people and groups are invented.
"""

import re
import uuid
from html import unescape
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.markup import field_names, refused_fields
from tests.test_refused_fields import named
from tutti.config import Settings
from tutti.groups.accounts import AccountError, create_account, move_group
from tutti.groups.creation import GroupCreateError, create_group_as_admin
from tutti.groups.roles import standard_role
from tutti.models import (
    Group,
    GroupRole,
    Instrument,
    Membership,
    Piece,
    QuotaMetric,
    QuotaProfile,
    Role,
)
from tutti.modules import MODULES
from tutti.modules.leading import LeadingGroupError, set_leading_group
from tutti.overview_prefs import (
    MAX_AREAS,
    MAX_TILES_PER_AREA,
    InvalidOverviewPrefs,
    normalize_prefs,
)

WEB = "/g/beispiel"
API = f"/api/v1{WEB}"
ADMIN = "/api/v1/admin"
GONE = str(uuid.uuid4())
SETTINGS = {
    "name": "Musikverein Beispiel",
    "print_primary_color": "#112233",
    "print_accent_color": "#445566",
    "print_font": "sans",
}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Musikverein Beispiel")
    created.enabled_modules = ["noten"]
    db_session.commit()
    return created


@pytest.fixture
def owner(db_session: Session, group: Group) -> Membership:
    """Creates the only owner of the group, who is an app admin as well.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The membership.
    """
    user = make_user(db_session, "Nora Beispiel", is_admin=True)
    return add_member(db_session, group, user, Role.EDITOR)


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings, owner: Membership) -> TestClient:
    """Signs the owner in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param owner: The owner.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    user = owner.user
    log_in(client, user, settings)
    token = idp.token(sub=user.oidc_subject, email=user.email, groups=["tutti-admins"])
    client.headers.update(bearer(token))
    return client


# --- the group and its members ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"print_primary_color": "rot"}, "print_primary_color"),
        ({"print_accent_color": "#12"}, "print_accent_color"),
        ({"print_font": "Fraktur"}, "print_font"),
        ({"print_font": "Fraktur", "print_accent_color": ""}, "print_accent_color"),
    ],
)
def test_a_wrong_setting_of_the_group_names_its_field(
    api: TestClient, changes: dict[str, str], field: str
) -> None:
    """The print design has one message for all its fields, only the field says which one it is."""
    answer = api.put(f"{API}/settings", json={**SETTINGS, **changes})

    assert named(answer) == [field]
    assert answer.json()["detail"]["message"] == "Bitte die Eingaben prüfen."


def test_a_group_without_a_name_is_told_so(api: TestClient) -> None:
    """The message says what is missing (#1264)."""
    answer = api.put(f"{API}/settings", json={**SETTINGS, "name": "  "})

    assert named(answer) == ["name"]
    assert answer.json()["detail"]["message"] == "Bitte einen Namen angeben."


def test_the_short_name_of_a_group_names_its_field(api: TestClient, db_session: Session) -> None:
    """An unusable short name and one another group has."""
    make_group(db_session, "vergeben")

    assert named(api.put(f"{API}/settings/slug", json={"slug": "!!"})) == ["slug"]
    taken = api.put(f"{API}/settings/slug", json={"slug": "vergeben"})
    assert named(taken, 409) == ["slug"]
    assert taken.json()["detail"]["code"] == "already_exists"


@pytest.mark.parametrize(
    ("path", "modules", "field"),
    [
        ("settings/modules", ["noten", "kino"], "modules"),
        ("modules/order", ["noten", "kino"], "modules.1"),
        ("modules/order", ["noten", "inventar", "noten"], "modules.2"),
        ("modules/order", ["noten"] * (len(MODULES) + 1), "modules"),
    ],
    ids=["unknown", "unknown-in-order", "twice", "too-many"],
)
def test_a_wrong_module_names_its_field(
    api: TestClient, path: str, modules: list[str], field: str
) -> None:
    """The order names the place of the module, too many are about the whole list."""
    assert named(api.put(f"{API}/{path}", json={"modules": modules})) == [field]


def test_a_module_another_group_leads_names_its_field(
    api: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    """The refusal is a conflict, the choice of the modules is still the field to change."""
    leader = make_group(db_session, "leitung", "Leitverein", account=group.account)
    leader.enabled_modules = ["buchhaltung"]
    db_session.commit()
    set_leading_group(db_session, settings, group.account, "buchhaltung", leader)
    db_session.commit()

    answer = api.put(f"{API}/settings/modules", json={"modules": ["noten", "buchhaltung"]})

    assert named(answer, 409) == ["modules"]
    assert answer.json()["detail"]["code"] == "in_use"


@pytest.mark.parametrize("path", [f"{API}/settings/logo", f"{API}/settings/heading-font"])
def test_a_refused_file_of_the_group_names_its_field(api: TestClient, path: str) -> None:
    """The service knows the file only, the route its field."""
    assert named(api.put(path, files={"file": ("x.txt", b"no picture")})) == ["file"]


@pytest.mark.parametrize(
    ("body", "status", "field"),
    [
        ({"name": "  ", "permissions": []}, 422, "name"),
        ({"name": "Notenteam", "permissions": []}, 409, "name"),
        ({"name": "Neu", "permissions": ["noten.lesen", "kino.lesen"]}, 422, "permissions.1"),
    ],
    ids=["no-name", "taken", "unknown-permission"],
)
def test_a_wrong_role_names_its_field(
    api: TestClient,
    db_session: Session,
    group: Group,
    body: dict[str, Any],
    status: int,
    field: str,
) -> None:
    """Creating and changing a role name the same field."""
    other = GroupRole(group_id=group.id, name="Probenteam", permissions=[])
    db_session.add_all([GroupRole(group_id=group.id, name="Notenteam", permissions=[]), other])
    db_session.commit()

    assert named(api.post(f"{API}/roles", json=body), status) == [field]
    assert named(api.put(f"{API}/roles/{other.id}", json=body), status) == [field]


def test_wrong_roles_of_a_member_name_their_field(
    api: TestClient, db_session: Session, group: Group, owner: Membership
) -> None:
    """No role, an unknown one and the last owner are about the roles of the request."""
    path = f"{API}/members/{owner.id}/roles"
    member_role = str(standard_role(db_session, group.id, Role.MEMBER).id)

    assert named(api.put(path, json={"role_ids": []})) == ["role_ids"]
    unknown = api.put(path, json={"role_ids": [member_role, GONE]})
    assert named(unknown, 404) == ["role_ids.1"]
    last_owner = api.put(path, json={"role_ids": [member_role]})
    assert named(last_owner, 409) == ["role_ids"]
    assert last_owner.json()["detail"]["code"] == "last_owner"


def test_a_role_in_the_path_names_no_field(
    api: TestClient, db_session: Session, group: Group
) -> None:
    """Taking the only role away has no body, so there is no field to show the message at."""
    member = add_member(db_session, group, make_user(db_session, "Mara Muster"))
    [role] = member.roles

    answer = api.delete(f"{API}/roles/{role.id}/members/{member.id}")

    assert named(answer) == []
    assert answer.json()["detail"]["message"] == "Ein Mitglied braucht mindestens eine Rolle."
    assert named(api.delete(f"{API}/roles/{role.id}"), 409) == []


def test_a_member_taken_in_twice_names_the_user(api: TestClient, owner: Membership) -> None:
    """The user is a member already."""
    answer = api.post(f"{API}/members", json={"user_id": str(owner.user_id)})

    assert named(answer, 409) == ["user_id"]


# --- the own settings ------------------------------------------------------------------------


@pytest.mark.parametrize("accent", ["neon", None])
def test_a_wrong_accent_names_its_field(api: TestClient, accent: str | None) -> None:
    """An unknown accent and taking it back."""
    assert named(api.patch("/api/v1/me", json={"accent": accent})) == ["accent"]


def test_a_refused_picture_names_its_field(api: TestClient) -> None:
    """The profile picture is the file of the request."""
    answer = api.put("/api/v1/me/avatar", files={"file": ("x.txt", b"no picture")})
    assert named(answer) == ["file"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"tiles": {"music": ["scores", "Böse!"]}}, "tiles.music.1"),
        ({"tiles": {"Böse!": ["scores"]}}, "tiles"),
        ({"hidden": ["scores", "scores", "Böse!"]}, "hidden.2"),
    ],
)
def test_a_wrong_key_of_the_overview_names_its_place(
    api: TestClient, body: dict[str, Any], field: str
) -> None:
    """The place counts the list as sent, with what is in it twice."""
    assert named(api.put(f"{API}/overview/preferences", json=body)) == [field]


def test_too_many_tiles_name_their_list() -> None:
    """The limits of the layout are about a list, not about one key."""
    many = [f"tile-{number}" for number in range(MAX_TILES_PER_AREA + 1)]
    with pytest.raises(InvalidOverviewPrefs) as area:
        normalize_prefs({"music": many}, [])
    with pytest.raises(InvalidOverviewPrefs) as areas:
        normalize_prefs({f"area-{number}": [] for number in range(MAX_AREAS + 1)}, [])

    assert (area.value.field, areas.value.field) == ("tiles.music", "tiles")


def test_a_wrong_kind_of_the_calendar_names_its_place(api: TestClient) -> None:
    """Making the link and choosing the kinds name the same place."""
    path = "/api/v1/me/calendar"
    assert named(api.post(path, json={"kinds": ["kino"]})) == ["kinds.0"]
    assert api.post(path).status_code == 201
    offered = [kind["key"] for kind in api.get(path).json()["kinds"]][:1]

    answer = api.put(f"{path}/kinds", json={"kinds": [*offered, "kino"]})

    assert named(answer) == [f"kinds.{len(offered)}"]
    assert answer.json()["detail"]["message"] == "Diese Auswahl gibt es nicht."


# --- instruments -----------------------------------------------------------------------------


@pytest.mark.parametrize("base", [f"{API}/instruments", f"{ADMIN}/instruments"])
def test_a_wrong_instrument_names_its_field(
    api: TestClient, db_session: Session, base: str
) -> None:
    """Name, synonym and order, for the group and the app administration."""
    first, second = db_session.scalars(select(Instrument).limit(2)).all()

    assert named(api.post(base, json={"name": "Klarinette in B"})) == ["name"]
    assert named(api.post(base, json={"name": first.name}), 409) == ["name"]
    synonym = api.post(f"{base}/{first.id}/synonyms", json={"synonym": second.name})
    assert named(synonym, 409) == ["synonym"]
    order = [str(first.id), GONE]
    assert named(api.put(f"{base}/order", json={"ids": order})) == ["ids.1"]
    twice = [str(first.id), str(second.id), str(first.id)]
    assert named(api.put(f"{base}/order", json={"ids": twice})) == ["ids.2"]


def test_a_renamed_instrument_names_its_field(api: TestClient, db_session: Session) -> None:
    """The app admin renames; the name of another instrument is refused by the database."""
    first, second = db_session.scalars(select(Instrument).limit(2)).all()

    answer = api.patch(f"{ADMIN}/instruments/{first.id}", json={"name": second.name})

    assert named(answer, 409) == ["name"]


# --- app administration ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        ("accounts", {"name": "Neu", "owner_email": "niemand@example.org"}, "owner_email"),
        ("accounts", {"name": "x" * 81, "owner_email": None}, "name"),
        ("groups", {"name": "!!"}, "slug"),
        ("groups", {"name": "Neu", "account_id": GONE}, "account_id"),
        ("quota-profiles", {"name": "  "}, "name"),
        ("quota-profiles", {"name": "Klein", "max_members": -1}, "max_members"),
        ("quota-profiles", {"name": "Klein", "max_storage_bytes": -1}, "max_storage_bytes"),
    ],
)
def test_a_wrong_entry_of_the_app_admin_names_its_field(
    api: TestClient, owner: Membership, path: str, body: dict[str, Any], field: str
) -> None:
    """Accounts, groups and quota profiles are refused at the field of the request."""
    if "owner_email" in body and body["owner_email"] is None:
        body = {**body, "owner_email": owner.user.email}
    assert named(api.post(f"{ADMIN}/{path}", json=body)) == [field]


def test_a_wrong_change_of_an_account_names_its_field(api: TestClient, group: Group) -> None:
    """Its name, a new owner and a limit of its own."""
    path = f"{ADMIN}/accounts/{group.account_id}"

    assert named(api.patch(path, json={"name": "   "})) == ["name"]
    assert named(api.post(f"{path}/owners", json={"email": "niemand@example.org"})) == ["email"]
    limits = {"overrides": {QuotaMetric.GROUPS.value: 3, QuotaMetric.MEMBERS.value: -1}}
    assert named(api.put(f"{path}/quota", json=limits)) == [
        f"overrides.{QuotaMetric.MEMBERS.value}"
    ]


def test_a_taken_name_names_its_field(api: TestClient, db_session: Session) -> None:
    """The short name of a new group and the name of a quota profile exist already."""
    make_group(db_session, "vergeben")
    assert named(api.post(f"{ADMIN}/groups", json={"name": "Vergeben"}), 409) == ["slug"]

    body = {"name": "Klein"}
    assert api.post(f"{ADMIN}/quota-profiles", json=body).status_code == 201
    assert named(api.post(f"{ADMIN}/quota-profiles", json=body), 409) == ["name"]


def test_an_import_of_an_account_names_its_field(api: TestClient) -> None:
    """The archive and the owner."""
    path = f"{ADMIN}/accounts/import"
    archive = {"file": ("export.zip", b"no archive")}

    assert named(api.post(path, files=archive)) == ["file"]
    data = {"owner_email": "niemand@example.org"}
    assert named(api.post(path, files=archive, data=data)) == ["owner_email"]


def test_what_no_request_reaches_names_its_field(
    db_session: Session, settings: Settings, group: Group, owner: Membership
) -> None:
    """The routes refuse these earlier; a race or another caller still gets the field."""
    other = create_account(db_session, "Anderes Konto", [owner.user])
    leading = make_group(db_session, "fremd", account=other)

    with pytest.raises(LeadingGroupError) as foreign:
        set_leading_group(db_session, settings, group.account, "buchhaltung", leading)
    with pytest.raises(AccountError) as nobody:
        create_account(db_session, "Ohne", [])
    with pytest.raises(GroupCreateError) as unknown:
        create_group_as_admin(db_session, settings, owner.user, "Neu", "", uuid.uuid4())

    assert foreign.value.field == "group"
    assert nobody.value.field == "owner_email"
    assert unknown.value.field == "account_id"


def test_the_last_group_of_the_card_index_names_the_group(
    api: TestClient, db_session: Session, group: Group, owner: Membership
) -> None:
    """The account keeps member records, so its only group stays."""
    source = create_account(db_session, "Kartei", [owner.user])
    move_group(db_session, group, source)
    group.enabled_modules = ["mitglieder"]
    db_session.commit()
    person = api.post(f"{API}/register/people", json={"last_name": "Muster"})
    assert person.status_code == 201, person.text
    target = create_account(db_session, "Ziel", [owner.user])
    db_session.commit()

    answer = api.post(f"{ADMIN}/accounts/{target.id}/groups", json={"group_id": str(group.id)})

    assert named(answer, 409) == ["group_id"]
    assert answer.json()["detail"]["code"] == "in_use"


# --- the forms of the web --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "data", "field", "message"),
    [
        (
            f"{WEB}/admin/settings",
            {**SETTINGS, "print_font": "X"},
            "print_font",
            "Bitte die Eingaben prüfen.",
        ),
        (f"{WEB}/admin/settings", {**SETTINGS, "name": " "}, "name", "Bitte einen Namen angeben."),
        (f"{WEB}/admin/roles", {"name": " "}, "name", "Der Name der Rolle fehlt"),
        ("/admin/groups", {"name": "!!", "slug": ""}, "slug", "Dieser Kurzname"),
        ("/admin/accounts", {"name": " ", "owner_email": ""}, "name", "Der Name des Kontos fehlt"),
        ("/admin/quotas", {"name": "Klein", "members": "viele"}, "members", "„viele“ ist keine"),
    ],
)
def test_a_form_shows_the_message_at_its_field(
    api: TestClient, owner: Membership, path: str, data: dict[str, str], field: str, message: str
) -> None:
    """Only the refused field is marked; the message stands on top as well (#1264)."""
    if "owner_email" in data:
        data = {**data, "owner_email": owner.user.email}
    page = api.post(path, data=data)

    assert page.status_code in (400, 422), page.text
    shown = refused_fields(page.text)
    assert list(shown) == [field]
    assert message in shown[field]
    assert f'data-nw-refusal="{field}-error"' in page.text


@pytest.mark.parametrize(
    ("path", "data", "field", "message"),
    [
        ("admin/settings/slug", {"slug": ""}, "slug", "Hier fehlt eine Angabe."),
        (
            "overview/edit/block/move",
            {"block": "x" * 41, "direction": "up"},
            "block",
            "Der Text darf höchstens 40 Zeichen haben.",
        ),
        (
            "admin/instruments/order",
            {"ids": [str(uuid.uuid4()), "keine"]},
            "ids#1",
            "Die Eingabe ist ungültig. Bitte prüfe das Formular.",
        ),
    ],
)
def test_a_value_no_route_takes_names_its_field(
    api: TestClient, path: str, data: dict[str, Any], field: str, message: str
) -> None:
    """The error page tells ``modal-retry.js`` where the message belongs (#1264)."""
    page = api.post(f"{WEB}/{path}", data=data)

    assert page.status_code == 422
    assert f'data-nw-form-error="{message}" data-field="{field}"' in page.text


def filled(page: str, action: str) -> dict[str, list[str]]:
    """Reads what one form of a page has in its fields.

    :param page: HTML of the page.
    :param action: Address the form is sent to.
    :return: Texts, ticked boxes and chosen options by the name of the field.
    """
    form = page.split(f'<form method="post" action="{action}"')[1].split("</form>")[0]
    found: dict[str, list[str]] = {}
    for tag in re.findall(r"<input[^>]*>", form):
        name, value = re.search(r' name="(\w+)"', tag), re.search(r' value="([^"]*)"', tag)
        ticked = not re.search(r'type="(?:checkbox|radio)"', tag) or " checked" in tag
        if name and ticked:
            found.setdefault(name[1], []).append(unescape(value[1]) if value else "")
    for name, options in re.findall(r'<select[^>]* name="(\w+)"[^>]*>(.*?)</select>', form, re.S):
        found[name] = re.findall(r'value="([^"]*)" selected', options)
    return found


@pytest.mark.parametrize(
    ("path", "typed", "field"),
    [
        (f"{WEB}/admin/settings", {**SETTINGS, "name": " ", "print_font": "serif"}, "name"),
        (
            f"{WEB}/admin/settings",
            {**SETTINGS, "name": "Neu", "print_accent_color": "rot"},
            "print_accent_color",
        ),
        (f"{WEB}/admin/roles", {"name": " ", "permission": ["noten.lesen"]}, "name"),
        (f"{WEB}/admin/roles/{{role}}", {"name": " ", "permission": ["noten.lesen"]}, "name"),
        ("/admin/accounts", {"name": "Neu", "owner_email": "weg@example.org"}, "owner_email"),
        ("/admin/accounts/{account}/rename", {"name": " "}, "name"),
        ("/admin/accounts/{account}/owners", {"email": "weg@example.org"}, "email"),
        ("/admin/quotas", {"name": "Neu", "members": "viele", "modules": ["noten"]}, "members"),
        (
            "/admin/quotas/{profile}",
            {"name": "Neu", "members": "viele", "groups": "3", "modules": ["noten"]},
            "members",
        ),
        ("/admin/quotas/{profile}", {"name": " ", "groups": "3"}, "name"),
        ("/admin/catalog", {"title": " ", "composer": "Muster"}, "title"),
        ("/admin/catalog/{piece}", {"title": " ", "composer": "", "genre": "Polka"}, "title"),
        ("/admin/reset", {"variant": "everything", "confirmation": "falsch"}, "confirmation"),
    ],
)
def test_a_refused_form_of_the_administration_keeps_what_was_typed(
    api: TestClient,
    db_session: Session,
    group: Group,
    path: str,
    typed: dict[str, Any],
    field: str,
) -> None:
    """The mark is about the entry, so the stored value must not stand in the field (#1264)."""
    role = GroupRole(group_id=group.id, name="Notenteam", permissions=[])
    profile = QuotaProfile(name="Klein", max_members=5, modules=["inventar"])
    piece = Piece(account_id=None, title="Marsch", composer="Alt")
    db_session.add_all([role, profile, piece])
    db_session.commit()
    ids = {"role": role.id, "profile": profile.id, "piece": piece.id, "account": group.account_id}
    path = path.format(**ids)

    # The API token of the client would be refused by the reset
    page = api.post(path, data=typed, headers={"authorization": ""})

    assert page.status_code == 400, page.text
    assert list(refused_fields(page.text)) == [field]
    shown = filled(page.text, path)
    # A wrong confirmation is typed anew
    wanted = {name: value for name, value in typed.items() if name != "confirmation"}
    assert {name: shown[name] for name in wanted} == {
        name: value if isinstance(value, list) else [value] for name, value in wanted.items()
    }


def test_a_refused_new_group_keeps_its_account(
    api: TestClient, db_session: Session, owner: Membership
) -> None:
    """Else the corrected form would put the group in the first account of the list."""
    chosen = create_account(db_session, "Zweites Konto", [owner.user])
    db_session.commit()
    typed = {"name": "!!", "slug": "", "account": str(chosen.id)}

    shown = filled(api.post("/admin/groups", data=typed).text, "/admin/groups")

    assert {name: shown[name] for name in typed} == {name: [typed[name]] for name in typed}


def test_a_refused_instrument_leads_back_to_its_form(api: TestClient) -> None:
    """The error page names the field, ``modal-retry.js`` marks it on the page of the form."""
    page = api.post("/admin/instruments", data={"name": "Klarinette in B"})

    assert page.status_code in (400, 422)
    notice = page.text.split('data-nw-form-error="')[1].split(">")[0]
    assert "Die Stimmung gehört zur Stimme" in notice
    assert 'data-field="name"' in notice
    assert "name" in field_names(api.get("/admin/instruments").text)


def test_a_refused_short_name_leads_back_to_its_dialog(api: TestClient) -> None:
    """The page itself has no such field to mark, ``modal-retry.js`` opens the dialog again."""
    page = api.post(f"{WEB}/admin/settings/slug", data={"slug": "!!", "confirm": "1"})

    assert page.status_code in (400, 422)
    assert "Bitte einen Kurznamen" in page.text
    notice = page.text.split('data-nw-form-error="Bitte einen Kurznamen')[1]
    assert notice.partition('"')[2].startswith(' data-field="slug"')
    assert refused_fields(page.text) == {}
    assert "slug" in field_names(page.text)


def test_a_wrong_limit_of_an_account_is_shown(api: TestClient, group: Group) -> None:
    """The page of the account comes back with the message at the field and all limits as typed."""
    field = f"override_{QuotaMetric.MEMBERS.value}"
    other = f"override_{QuotaMetric.GROUPS.value}"
    page = api.post(f"/admin/accounts/{group.account_id}/quota", data={field: "viele", other: "4"})

    assert page.status_code == 400
    assert refused_fields(page.text) == {field: "„viele“ ist keine Zahl."}
    assert 'value="viele"' in page.text and re.search(rf'name="{other}"[^>]* value="4"', page.text)
