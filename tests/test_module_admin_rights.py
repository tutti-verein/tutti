# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for administration pages that follow module rights instead of ``gruppe.verwalten`` (#666).

The instruments follow ``noten.schreiben`` while the score archive is on, the statistics open for
whoever may write in a module (and show only the figures of those modules), the lines to sign on
the loan slip follow the write right of a lending module. Usage and settings stay with the board.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_permissions
from tutti.models import Group, Membership, Role, User
from tutti.modules import (
    MODULES,
    ModuleSpec,
    Permission,
    group_admin_nav,
    may_manage_instruments,
    may_see_stats,
    stats_module_keys,
    write_permissions,
)
from tutti.stats.daily import snapshot_all
from tutti.stats.read import metric_visible


@dataclass
class Club:
    """A group with one member per standard role.

    :param group: The group, all modules on.
    :param users: User by name: ``board``, ``committee``, ``notenwart``, ``inventarwart``,
        ``organisation`` and ``member``.
    """

    group: Group
    users: dict[str, User]


@pytest.fixture
def club(db_session: Session) -> Club:
    """Creates a group with all modules on and one member per standard role.

    :param db_session: Database session of the test.
    :return: The club.
    """
    account = create_account(db_session, "Rechte-Konto", [make_user(db_session, "Besitzer")])
    db_session.commit()
    group = make_group(db_session, "rechte", account=account)
    group.enabled_modules = [module.key for module in MODULES]
    roles = {
        "board": (Role.MEMBER, ("board",)),
        "committee": (Role.MEMBER, (COMMITTEE_KEY,)),
        "notenwart": (Role.EDITOR, ()),
        "inventarwart": (Role.MEMBER, ("inventar",)),
        "organisation": (Role.MEMBER, ("organisation",)),
        "member": (Role.MEMBER, ()),
    }
    users = {}
    for name, (level, extra) in roles.items():
        users[name] = make_user(db_session, name.capitalize())
        add_member(db_session, group, users[name], level, extra_roles=extra)
    db_session.commit()
    return Club(group, users)


# Standard roles each member of the club holds
STANDARD_ROLES = {
    "board": ("member", "board"),
    "committee": ("member", COMMITTEE_KEY),
    "notenwart": ("member", "editor"),
    "inventarwart": ("member", "inventar"),
    "organisation": ("member", "organisation"),
    "member": ("member",),
}


def context_for(db: Session, club: Club, name: str) -> GroupContext:
    """Builds the group context of a member of the club from the permissions of their roles.

    :param db: Database session of the test.
    :param club: The club.
    :param name: Name of the member, a key of ``Club.users``.
    :return: Context whose permissions are the union of the member's standard roles.
    """
    permissions = frozenset().union(*(standard_permissions(key) for key in STANDARD_ROLES[name]))
    user = club.users[name]
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user.id, Membership.group_id == club.group.id
        )
    )
    return GroupContext(club.group, user, membership, permissions)


@pytest.fixture
def acting(client: TestClient, settings: Settings, club: Club) -> Callable[[str], TestClient]:
    """Provides a function that logs the client in as a member of the club.

    :param client: Test client.
    :param settings: Settings of the app under test.
    :param club: The club.
    :return: Function taking the name of a member.
    """

    def act(name: str) -> TestClient:
        """Logs the client in.

        :param name: Name of the member.
        :return: The logged-in client.
        """
        log_in(client, club.users[name], settings)
        return client

    return act


def api_headers(client: TestClient, settings: Settings, user: User) -> dict[str, str]:
    """Builds the token header of a user for the API.

    :param client: Test client whose app uses the fake IdP.
    :param settings: Settings of the app under test.
    :param user: User to act as.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))


# --- the definition of "right to write in a module" ---------------------------------------------


def test_write_permissions_leave_out_reading_and_personal_rights() -> None:
    """Read rights, rights of plain members and "own things" rights are no right to write."""
    held = {key for module in MODULES for key in write_permissions(module)}

    assert {"noten.schreiben", "noten.ausleihen", "inventar.schreiben", "import.verwenden"} <= held
    assert {"organisation.schreiben", "organisation.vorlagen", "inventar.freigeben"} <= held
    assert not held & {"noten.lesen", "inventar.lesen", "organisation.lesen"}
    assert not held & {"inventar.eigene", "organisation.eigene"}
    assert not any(key.startswith("gruppe.") for key in held)


def test_write_permissions_of_a_module_without_any_are_empty() -> None:
    """A module with nothing but reading gives its readers no access."""
    reader_only = ModuleSpec(
        key="nurlesen",
        label="Nur lesen",
        description="Only reading.",
        load_routers=list,
        read_permission="nurlesen.lesen",
        permissions=(Permission("nurlesen.lesen", "Lesen"),),
    )

    assert write_permissions(reader_only) == frozenset()


@pytest.mark.parametrize(
    "key", ["noten.lesen", "inventar.lesen", "organisation.lesen", "inventar.eigene"]
)
def test_readers_and_own_things_do_not_open_the_statistics(
    db_session: Session, club: Club, key: str
) -> None:
    """Only reading, or only the own equipment or tasks, is no right to write."""
    from tests.test_charts import context_with

    ctx = context_with(db_session, club.group, key)

    assert not may_see_stats(ctx)
    assert stats_module_keys(ctx) == frozenset()


def test_a_right_without_reading_does_not_open_the_figures(db_session: Session, club: Club) -> None:
    """Who only sees the budget of projects learns nothing about the bookkeeping (#705)."""
    from tests.test_charts import context_with

    club.group.enabled_modules = [*club.group.enabled_modules, "buchhaltung"]
    ctx = context_with(db_session, club.group, "buchhaltung.budget", "buchhaltung.freigeben")
    assert not may_see_stats(ctx)
    assert stats_module_keys(ctx) == frozenset()

    reader = context_with(db_session, club.group, "buchhaltung.lesen", "buchhaltung.buchen")
    assert stats_module_keys(reader) == {"buchhaltung"}


def test_a_right_in_a_switched_off_module_does_not_count(db_session: Session, club: Club) -> None:
    """The right to write counts only in a module the group has on."""
    from tests.test_charts import context_with

    club.group.enabled_modules = ["noten"]
    ctx = context_with(db_session, club.group, "inventar.schreiben")

    assert not may_see_stats(ctx)


def test_the_statistics_filter_keeps_each_module_to_its_writers(
    db_session: Session, club: Club
) -> None:
    """Notenwart sees the score archive and the import, Inventarwart the inventory."""
    assert stats_module_keys(context_for(db_session, club, "notenwart")) == {"noten", "import"}
    assert stats_module_keys(context_for(db_session, club, "inventarwart")) == {"inventar"}
    assert stats_module_keys(context_for(db_session, club, "board")) is None
    assert stats_module_keys(context_for(db_session, club, "committee")) == {
        module.key
        for module in MODULES
        # committee only reads in the member records and stays out of the bookkeeping
        if module.key not in {"mitglieder", "buchhaltung"}
    }


def test_metric_visible_sorts_figures_by_module() -> None:
    """Members and activity are for everybody, the rest follows its module."""
    only_inventory = frozenset({"inventar"})

    assert metric_visible("members", only_inventory)
    assert metric_visible("inventar.value_purchase", only_inventory)
    assert not metric_visible("noten.purchase_cost_year", only_inventory)
    assert not metric_visible("sets_complete", only_inventory)
    assert not metric_visible("downloads", only_inventory)
    assert not metric_visible("import_jobs", only_inventory)
    assert metric_visible("downloads", frozenset({"noten"}))
    assert metric_visible("noten.loans_open", None)
    assert metric_visible("unknown_figure", None)
    assert not metric_visible("unknown_figure", only_inventory)


# --- statistics, web -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("board", 200),
        ("committee", 200),
        ("notenwart", 200),
        ("inventarwart", 200),
        ("organisation", 200),
        ("member", 403),
    ],
)
def test_statistics_page_and_csv_by_role(
    acting: Callable[[str], TestClient], club: Club, name: str, status: int
) -> None:
    """Whoever writes in a module and the board reach the statistics, plain members do not."""
    client = acting(name)
    base = f"/g/{club.group.slug}/admin"

    assert client.get(f"{base}/stats").status_code == status
    assert client.get(f"{base}/stats.csv").status_code == status


def test_the_statistics_show_each_role_only_its_modules(
    acting: Callable[[str], TestClient], club: Club, db_session: Session
) -> None:
    """A Notenwart sees no inventory prices, an Inventarwart no downloads and imports."""
    make_score_set(db_session, club.group, "Beispielmarsch")
    snapshot_all(db_session)
    base = f"/g/{club.group.slug}/admin"

    notenwart = acting("notenwart").get(f"{base}/stats")
    inventarwart = acting("inventarwart").get(f"{base}/stats")
    board = acting("board").get(f"{base}/stats")

    assert "Notensätze" in notenwart.text
    assert "Anschaffungspreise" not in notenwart.text
    assert "Aufträge (30 Tage)" in notenwart.text
    assert "Anschaffungspreise" in inventarwart.text
    assert "Aufträge (30 Tage)" not in inventarwart.text
    assert "Downloads (30 Tage)" not in inventarwart.text
    assert "Notensätze" not in inventarwart.text
    assert "Mitglieder" in inventarwart.text and "Mitglieder" in notenwart.text
    assert "Anschaffungspreise" in board.text and "Aufträge (30 Tage)" in board.text


def test_the_csv_holds_only_the_figures_of_the_modules_one_writes_in(
    acting: Callable[[str], TestClient], club: Club, db_session: Session
) -> None:
    """The export follows the same filter as the page."""
    snapshot_all(db_session)
    path = f"/g/{club.group.slug}/admin/stats.csv"

    notenwart = acting("notenwart").get(path).content.decode("utf-8-sig")
    inventarwart = acting("inventarwart").get(path).content.decode("utf-8-sig")
    board = acting("board").get(path).content.decode("utf-8-sig")

    assert "Anschaffungspreise" not in notenwart and "Anschaffungspreise" in inventarwart
    assert "Mitglieder" in notenwart and "Mitglieder" in inventarwart
    assert "Anschaffungspreise" in board and "Notensätze" not in inventarwart


# --- statistics, API -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("board", 200),
        ("committee", 200),
        ("notenwart", 200),
        ("inventarwart", 200),
        ("organisation", 200),
        ("member", 403),
    ],
)
def test_api_statistics_by_role(
    client: TestClient, settings: Settings, club: Club, name: str, status: int
) -> None:
    """The API follows the page: any right to write opens it, plain members get 403."""
    headers = api_headers(client, settings, club.users[name])

    response = client.get(f"/api/v1/g/{club.group.slug}/stats", headers=headers)

    assert response.status_code == status


def test_api_statistics_hold_only_the_modules_one_writes_in(
    client: TestClient, settings: Settings, club: Club, db_session: Session
) -> None:
    """The response of an Inventarwart has no score archive figures, the board's has all."""
    make_score_set(db_session, club.group, "Beispielmarsch")
    snapshot_all(db_session)
    url = f"/api/v1/g/{club.group.slug}/stats"

    inventory = client.get(url, headers=api_headers(client, settings, club.users["inventarwart"]))
    board = client.get(url, headers=api_headers(client, settings, club.users["board"]))

    body = inventory.json()
    assert [entry["module"] for entry in body["modules"]] == ["inventar"]
    assert "sets_complete" not in body["current"] and "members" in body["current"]
    assert "downloads" not in body["last_30_days"] and body["top_score_sets"] == []
    assert {entry["module"] for entry in board.json()["modules"]} >= {"noten", "inventar"}
    assert (
        board.json()["current"]["sets_complete"] + board.json()["current"]["sets_incomplete"] >= 0
    )


def test_usage_stays_with_the_board(
    acting: Callable[[str], TestClient],
    club: Club,
    client: TestClient,
    settings: Settings,
) -> None:
    """The usage of the account (page and API) needs ``gruppe.verwalten``, not the committee."""
    page = f"/g/{club.group.slug}/admin/usage"
    api = f"/api/v1/g/{club.group.slug}/usage"

    assert acting("board").get(page).status_code == 200
    for name in ("committee", "notenwart", "inventarwart", "member"):
        assert acting(name).get(page).status_code == 403, name
        headers = api_headers(client, settings, club.users[name])
        assert client.get(api, headers=headers).status_code == 403, name
    assert (
        client.get(api, headers=api_headers(client, settings, club.users["board"])).status_code
        == 200
    )


# --- instruments ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("board", 200),
        ("committee", 200),
        ("notenwart", 200),
        ("inventarwart", 403),
        ("organisation", 403),
        ("member", 403),
    ],
)
def test_instruments_follow_the_right_to_write_scores(
    acting: Callable[[str], TestClient], club: Club, name: str, status: int
) -> None:
    """With the score archive on, ``noten.schreiben`` opens the instruments."""
    client = acting(name)

    response = client.get(f"/g/{club.group.slug}/admin/instruments")

    assert response.status_code == status


def test_instruments_can_be_changed_with_the_right_to_write_scores(
    acting: Callable[[str], TestClient], club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The committee adds an instrument and a synonym, a member of the inventory may not."""
    base = f"/g/{club.group.slug}/admin/instruments"
    # A single-account installation: with several the app admin keeps the shared list
    monkeypatch.setattr("tutti.admin.group_routes.accounts_visible", lambda db: False)
    monkeypatch.setattr("tutti.admin.instruments.accounts_visible", lambda db: False)

    allowed = acting("committee").post(base, data={"name": "Beispielhorn"}, follow_redirects=False)
    denied = acting("inventarwart").post(base, data={"name": "Nein"}, follow_redirects=False)

    assert allowed.status_code == 303
    assert denied.status_code == 403


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("board", 200),
        ("committee", 403),
        ("notenwart", 403),
        ("inventarwart", 403),
        ("member", 403),
    ],
)
def test_without_the_score_archive_only_who_runs_the_group_has_the_instruments(
    acting: Callable[[str], TestClient],
    club: Club,
    db_session: Session,
    name: str,
    status: int,
) -> None:
    """Switched off, the archive leaves the instruments to ``gruppe.verwalten``."""
    club.group.enabled_modules = ["inventar", "organisation"]
    db_session.commit()
    client = acting(name)

    response = client.get(f"/g/{club.group.slug}/admin/instruments")

    assert response.status_code == status


@pytest.mark.parametrize("scores_on", [True, False])
def test_navigation_and_route_protection_of_the_instruments_agree(
    acting: Callable[[str], TestClient],
    club: Club,
    db_session: Session,
    scores_on: bool,
) -> None:
    """The entry is shown exactly to those who reach the page, with the archive on and off."""
    club.group.enabled_modules = (
        ["noten", "inventar"] if scores_on else ["inventar", "organisation"]
    )
    db_session.commit()
    path = f"/g/{club.group.slug}/admin/instruments"

    for name in club.users:
        ctx = context_for(db_session, club, name)
        shown = any(link.url == path for link in group_admin_nav(ctx, "/"))
        reached = acting(name).get(path).status_code == 200

        assert shown == reached == may_manage_instruments(ctx), name


# --- statistics in the navigation ----------------------------------------------------------------


def test_navigation_shows_the_statistics_to_who_reaches_them(
    acting: Callable[[str], TestClient], club: Club, db_session: Session
) -> None:
    """The entry "Statistik" appears exactly for those who may write, usage for the board."""
    stats = f"/g/{club.group.slug}/admin/stats"
    usage = f"/g/{club.group.slug}/admin/usage"
    expected = {
        "board": (True, True),
        "committee": (True, False),
        "notenwart": (True, False),
        "inventarwart": (True, False),
        "organisation": (True, False),
        "member": (False, False),
    }

    for name, (sees_stats, sees_usage) in expected.items():
        links = {link.url for link in group_admin_nav(context_for(db_session, club, name), "/")}
        assert (stats in links) == sees_stats, name
        assert (usage in links) == sees_usage, name
        assert (acting(name).get(stats).status_code == 200) == sees_stats, name


# --- lines to sign on the slip -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("board", 200),
        ("committee", 200),
        ("notenwart", 200),
        ("inventarwart", 200),
        ("organisation", 403),
        ("member", 403),
    ],
)
def test_slip_lines_follow_the_right_of_a_lending_module(
    client: TestClient, settings: Settings, club: Club, name: str, status: int
) -> None:
    """Who writes in a module with loan terms switches the lines to sign, API and page."""
    headers = api_headers(client, settings, club.users[name])
    url = f"/api/v1/g/{club.group.slug}/slip-settings"

    response = client.put(url, headers=headers, json={"signatures": True, "guardian_line": False})

    assert response.status_code == status
    log_in(client, club.users[name], settings)
    page = client.post(
        f"/g/{club.group.slug}/admin/loan-terms/signatures",
        data={"signatures": "on"},
        follow_redirects=False,
    )
    assert (page.status_code == 303) == (status == 200), page.status_code


def test_slip_lines_need_the_module_to_be_on(
    client: TestClient, settings: Settings, club: Club, db_session: Session
) -> None:
    """With the inventory off, its writer has no scope of loan terms and so no slip to edit."""
    club.group.enabled_modules = ["noten", "organisation"]
    db_session.commit()
    headers = api_headers(client, settings, club.users["inventarwart"])

    response = client.put(
        f"/api/v1/g/{club.group.slug}/slip-settings",
        headers=headers,
        json={"signatures": True, "guardian_line": False},
    )

    assert response.status_code == 403
