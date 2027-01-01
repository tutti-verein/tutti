# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sweeps every route of the app, so that a new route is covered without touching this file.

A new path parameter fails these tests until tests/isolation_samples.py knows it.

The world of groups, users and objects is built once per module (``module_world``); every test runs
in a savepoint that is rolled back, so a request that changes data, e.g. a POST of the app admin,
leaves the world unchanged for the next test (#564). In-process caches start empty for every test
(``apply_settings`` builds a new ``app.state.shared``).
"""

import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Connection, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.conftest import SharedApp, build_settings, module_data_session
from tests.factories import add_member, make_group, make_user
from tests.helpers import HTMX, iter_routes, log_in, sent_to_login
from tests.isolation_samples import GLOBAL_PARAMETERS, build_foreign_objects, store_sample_files
from tests.markup import faults_of
from tutti.access import RequirePermission, require_admin
from tutti.config import Settings
from tutti.groups.roles import LEVEL_KEYS, standard_role, standard_roles
from tutti.main import ALL_ROUTERS
from tutti.models import (
    AccountingExpenseClaim,
    CommitteeMeeting,
    ExpenseStatus,
    Group,
    Loan,
    Membership,
    RecipientKind,
    RegisterPerson,
    Role,
    User,
)
from tutti.modules import MODULES, all_permissions
from tutti.modules.ausschuss.meetings import close_meeting, start_meeting, submit_for_review
from tutti.modules.inventar.service import ITEM_LOAN_KIND

GROUP_PREFIX = "/g/{slug}"
# The API has its own sweep with Bearer tokens in tests/test_api_isolation.py
API_PREFIX = "/api/v1"
APP_ADMIN_PREFIX = "/admin"
# The world is built once for the module, every test rolls back its changes (tests/conftest.py)
pytestmark = pytest.mark.module_data
# Routes that check their right in their own dependency or body instead of ``RequirePermission``
# (the shop list belongs to no single module, ``modules.may_manage_shops``); the sweeps would miss
# them. Value: the status a plain member gets. A removed check makes the sweep fail.
_CASH = "/g/{slug}/organisation/cash-registers/{cash_register_id}"
ROUTES_WITH_CUSTOM_CHECK = {
    ("GET", "/g/{slug}/admin/shops"): 403,
    ("POST", "/g/{slug}/admin/shops"): 403,
    # A cash register shows itself to those who work at it (#698), to other members it does not
    # exist
    ("GET", "/g/{slug}/organisation/projects/{project_id}/cash"): 404,
    ("GET", _CASH): 404,
    ("GET", f"{_CASH}/counts/new"): 404,
    ("GET", f"{_CASH}/counts/{{cash_count_id}}/edit"): 404,
    ("GET", f"{_CASH}/files/{{cash_file_id}}"): 404,
    ("GET", f"{_CASH}/sheet.pdf"): 404,
    ("POST", f"{_CASH}/counts"): 404,
    ("POST", f"{_CASH}/counts/{{cash_count_id}}"): 404,
    ("POST", f"{_CASH}/counts/{{cash_count_id}}/delete"): 404,
    ("POST", f"{_CASH}/expenses"): 404,
    ("POST", f"{_CASH}/expenses/{{cash_expense_id}}"): 404,
    ("POST", f"{_CASH}/expenses/{{cash_expense_id}}/delete"): 404,
    ("POST", f"{_CASH}/split"): 404,
    ("POST", f"{_CASH}/confirm"): 404,
}
# Permissions the standard role "Mitglied" holds (``for_members``): a route that needs one of them
# lets plain members through, e.g. "Meine Aufgaben" with ``organisation.eigene`` (#444)
MEMBER_PERMISSIONS = frozenset(
    permission.key for permission in all_permissions() if permission.for_members
)
ROUTES_OUTSIDE_GROUPS = {
    "/",
    # Demo only (#256): 404 without DEMO_MODE, the demo users hold no data of a group
    "/demo",
    "/demo/login",
    "/auth/callback",
    "/auth/logged-out",
    "/auth/login",
    "/auth/logout",
    "/color-mode",
    # Language of the viewer in a cookie (#559), nothing about groups
    "/language",
    "/admin",
    "/admin/back",
    "/admin/general",
    "/admin/general/test-mail",
    "/admin/accounts",
    "/admin/accounts/import",
    "/admin/accounts/{account_id}",
    "/admin/accounts/{account_id}/delete",
    "/admin/accounts/{account_id}/groups",
    "/admin/accounts/{account_id}/owners",
    "/admin/accounts/{account_id}/owners/{user_id}/remove",
    "/admin/accounts/{account_id}/rename",
    "/admin/accounts/{account_id}/retention",
    "/admin/accounts/{account_id}/state",
    "/accounts/{account_id}",
    "/accounts/{account_id}/stats.csv",
    "/accounts/{account_id}/modules/{key}/group",
    # Books of the legal entities of an account, for its owners (#1390, test_buchhaltung_books)
    "/accounts/{account_id}/books",
    "/accounts/{account_id}/books/{books_id}",
    "/accounts/{account_id}/books/{books_id}/groups",
    "/accounts/{account_id}/books/{books_id}/leading-group",
    "/accounts/{account_id}/books/{books_id}/delete",
    "/admin/stats",
    "/admin/reset",
    "/accounts/{account_id}/exports",
    "/accounts/{account_id}/exports/{export_id}/download",
    "/admin/catalog",
    "/admin/catalog/{piece_id}",
    "/admin/catalog/{piece_id}/delete",
    "/admin/accounts/{account_id}/quota",
    "/admin/quotas",
    "/admin/quotas/{profile_id}",
    "/admin/quotas/{profile_id}/delete",
    "/admin/groups",
    "/admin/groups/new",
    "/admin/instruments",
    "/admin/instruments/order",
    "/admin/instruments/{instrument_id}/delete",
    "/admin/instruments/{instrument_id}/edit",
    "/admin/instruments/{instrument_id}/move",
    "/admin/instruments/{instrument_id}/rename",
    "/admin/instruments/{instrument_id}/synonyms",
    "/admin/instruments/{instrument_id}/synonyms/{synonym_id}/delete",
    "/groups/new",
    "/health",
    "/health/live",
    "/health/ready",
    # Placeholders for the MCP server while its container is down (#1380), no data
    "/mcp",
    "/.well-known/oauth-protected-resource{rest:path}",
    "/mcp/token",
    "/.well-known/oauth-authorization-server{rest:path}",
    "/mcp/.well-known/openid-configuration",
    "/metrics",
    # Short links lie outside the group on purpose: printed codes must not depend on the slug.
    # The route checks the membership of the group of the code itself (links.service.resolve_code)
    "/l/{code}",
    "/l/{code}/qr.svg",
    "/l/{code}/qr.png",
    # The secret calendar link (#604): the token is the key, the route checks the memberships and
    # rights of its user on every fetch (calendar_feed.service.feed_entries)
    "/calendar/{token}.ics",
    # Public on purpose: the setup code of the native app only holds BASE_URL (app_setup.py)
    "/app",
    "/app/qr.svg",
    "/me/accent",
    "/manifest/{key}.webmanifest",
    "/me/avatar",
    # Remove the own uploaded picture (#611)
    "/me/avatar/delete",
    # Own onboarding state of the user (#534), nothing about groups
    "/me/onboarding",
    # Claim page of the personal access link of the card index (#713): the token is the key, the
    # route needs a login and answers 404 for any token that does not work (link_routes.py)
    "/register/link/{token}",
    "/s/{token}",
    "/s/{token}/design.css",
    "/s/{token}/heading-font",
    "/s/{token}/logo",
    "/theme/swatches.css",
    "/theme/{key}.css",
}


def all_routes() -> list[APIRoute]:
    """Collects the routes of all routers registered in ``ALL_ROUTERS``.

    :return: Every API route of the app.
    """
    return [route for router in ALL_ROUTERS for route in iter_routes(router)]


@dataclass(frozen=True)
class RouteCase:
    """One method and path below ``/g/{slug}`` with the rights it requires."""

    method: str
    path: str
    permission: str | None
    custom_check_status: int | None = None

    @property
    def is_restricted(self) -> bool:
        """Tells whether a plain member is turned away.

        :return: ``True`` for routes that need a permission members lack.
        """
        above_members = self.permission is not None and self.permission not in MEMBER_PERMISSIONS
        return above_members or self.custom_check_status is not None

    @property
    def denied_status(self) -> int:
        """Gives the status a plain member gets on a restricted route.

        :return: 403, or the status listed in the table of routes with their own check.
        """
        return self.custom_check_status or 403

    def __str__(self) -> str:
        """Names the case in the pytest id.

        :return: Method and path, for example ``POST /g/{slug}/setlists``.
        """
        return f"{self.method} {self.path}"

    @property
    def object_parameters(self) -> set[str]:
        """Lists the path parameters that name an object.

        :return: Parameter names without ``slug``; a converter like ``:path`` is not part of it.
        """
        return set(re.findall(r"{(\w+)(?::\w+)?}", self.path)) - {"slug"}

    def url(self, slug: str, objects: dict[str, str]) -> str:
        """Fills the path with a group slug and object ids.

        :param slug: Slug of the group to address.
        :param objects: Object id per path parameter.
        :return: Concrete URL.
        """
        parameters = {"slug": slug} | {name: objects[name] for name in self.object_parameters}
        return re.sub(r"{(\w+)(?::\w+)?}", lambda match: parameters[match.group(1)], self.path)


def nested_calls(route: APIRoute) -> Iterator[object]:
    """Walks the dependency tree of a route.

    :param route: Route to inspect.
    :return: Iterator over the callables of all nested dependencies.
    """
    pending = list(route.dependant.dependencies)
    while pending:
        dependency = pending.pop()
        yield dependency.call
        pending.extend(dependency.dependencies)


def group_route_cases() -> list[RouteCase]:
    """Builds one case per method of every route below ``/g/{slug}``.

    The required permission comes from the ``RequirePermission`` dependency.

    :return: Cases for the parametrized tests.
    """
    cases = []
    for route in all_routes():
        if not route.path.startswith(GROUP_PREFIX):
            continue
        calls = list(nested_calls(route))
        permissions = [call.permission for call in calls if isinstance(call, RequirePermission)]
        for method in sorted(route.methods):
            cases.append(
                RouteCase(
                    method=method,
                    path=route.path,
                    permission=permissions[0] if permissions else None,
                    custom_check_status=ROUTES_WITH_CUSTOM_CHECK.get((method, route.path)),
                )
            )
    return cases


CASES = group_route_cases()


def personal_routes() -> list[APIRoute]:
    """Collects the routes of the personal routers of all modules (#210).

    :return: Routes that skip the module's read permission and only check its switch.
    """
    return [
        route
        for module in MODULES
        for router in (*module.load_personal_routers(), *module.load_personal_api_routers())
        for route in iter_routes(router)
    ]


@pytest.mark.parametrize("route", personal_routes(), ids=lambda route: route.path)
def test_personal_routes_require_their_own_permission(route: APIRoute) -> None:
    """Every personal route checks a permission of its own, since the registry checks none.

    Without it a personal route would be open to every member of a group with the module on.

    :param route: Route of a personal router.
    """
    assert any(isinstance(call, RequirePermission) for call in nested_calls(route))


@dataclass
class World:
    """Two groups, users with every level of rights in the home group and objects of the other.

    ``editor_of_home`` holds every role of the home group, so every route of it lets them
    through. ``admin_of_home`` is an app admin and editor, ``app_admin_member_of_home`` an app
    admin with a plain membership. App admins hold every right in every group, also without a
    membership (one instance per club, see ``access.load_group_context``).
    """

    home: Group
    foreign: Group
    admin_of_home: User
    app_admin_member_of_home: User
    editor_of_home: User
    member_of_home: User
    objects_of_foreign_group: dict[str, str]


def build_world(db_session: Session) -> World:
    """Creates the home group with admins, editor and member, and a foreign group with objects.

    :param db_session: Database session, committed.
    :return: The created world.
    """
    home = make_group(db_session, "heimat")
    foreign = make_group(db_session, "fremd")
    # The sweep must reach the routes of every module, so the groups switch all of them on
    for group in (home, foreign):
        group.enabled_modules = [module.key for module in MODULES]
    db_session.commit()
    admin_of_home = make_user(db_session, "Admin", is_admin=True)
    app_admin_member_of_home = make_user(db_session, "Ada", is_admin=True)
    editor_of_home = make_user(db_session, "Editor")
    member_of_home = make_user(db_session, "Mitglied")
    add_member(db_session, home, admin_of_home, Role.EDITOR)
    add_member(db_session, home, app_admin_member_of_home, Role.MEMBER)
    add_member(db_session, home, editor_of_home, Role.EDITOR)
    add_member(db_session, home, member_of_home, Role.MEMBER)
    return World(
        home=home,
        foreign=foreign,
        admin_of_home=admin_of_home,
        app_admin_member_of_home=app_admin_member_of_home,
        editor_of_home=editor_of_home,
        member_of_home=member_of_home,
        objects_of_foreign_group=build_foreign_objects(db_session, foreign),
    )


@pytest.fixture(scope="module")
def module_world(module_db_connection: Connection) -> World:
    """Builds the world once per module, in the transaction of the module.

    Building it took about half a second, per test that was half of the run time of the whole
    suite and grew with every route and every object type (#564).

    :param module_db_connection: Connection of the module, its transaction holds the world.
    :return: The world; its objects are detached, tests use ``world``.
    """
    with module_data_session(module_db_connection) as session:
        return build_world(session)


@pytest.fixture
def world(module_world: World, db_session: Session, settings: Settings) -> World:
    """Hands the world of the module to a test, its groups and users loaded in the test session.

    Changes of the test stay in its savepoint and are rolled back afterwards, see ``db_connection``.

    :param module_world: The world built once per module.
    :param db_session: Database session of the test.
    :param settings: Settings of the test, the sample files go into its file store.
    :return: The world with objects of the test session.
    """
    store_sample_files(db_session, settings, module_world.objects_of_foreign_group)
    return World(
        home=db_session.get_one(Group, module_world.home.id),
        foreign=db_session.get_one(Group, module_world.foreign.id),
        admin_of_home=db_session.get_one(User, module_world.admin_of_home.id),
        app_admin_member_of_home=db_session.get_one(User, module_world.app_admin_member_of_home.id),
        editor_of_home=db_session.get_one(User, module_world.editor_of_home.id),
        member_of_home=db_session.get_one(User, module_world.member_of_home.id),
        objects_of_foreign_group=module_world.objects_of_foreign_group,
    )


@contextmanager
def started_client(shared_app: SharedApp, settings: Settings) -> Iterator[TestClient]:
    """Runs the lifespan of the shared app on the state of the build, with neutral settings.

    No per-test ``app`` fixture has run yet when a module-wide client starts, so the app may
    still carry what the last test of the worker left on it (a dead session factory, settings
    that start workers). The state goes back to the build before the lifespan starts and again
    before it shuts down (#781).

    :param shared_app: The app built once per worker.
    :param settings: Neutral settings to apply.
    :return: Iterator yielding the started client; ``initial_headers`` holds its default headers.
    """
    shared_app.restore(settings)
    with TestClient(shared_app.app) as test_client:
        test_client.initial_headers = dict(test_client.headers)  # type: ignore[attr-defined]
        try:
            yield test_client
        finally:
            shared_app.restore(settings)


@pytest.fixture(scope="module")
def module_client(
    shared_app: SharedApp, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[TestClient]:
    """Starts one test client for all tests of the module, with the lifespan run once.

    Starting a client per test costs a thread with an event loop, the lifespan and their shutdown,
    about 0.15 s of the 0.2 s a sweep test took (#781). The sweeps never test the lifespan, and its
    work (standard roles, workers) does not touch the uncommitted world of the module anyway.

    :param shared_app: The app built once per worker.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the neutral settings.
    :return: Iterator yielding the client, closed after the last test of the module.
    """
    settings = build_settings(database_url, tmp_path_factory.mktemp("module-client-data"))
    with started_client(shared_app, settings) as test_client:
        yield test_client


def fresh_client(module_client: TestClient) -> TestClient:
    """Returns the client of the module without cookies and with the default headers.

    :param module_client: Client of the module.
    :return: The same client; a login of an earlier test (cookie, CSRF header) is gone (#781).
    """
    module_client.cookies.clear()
    module_client.headers.clear()
    module_client.headers.update(module_client.initial_headers)  # type: ignore[attr-defined]
    return module_client


@pytest.fixture
def client(app: FastAPI, module_client: TestClient) -> TestClient:  # noqa: F811
    """Hands the client of the module to a test, see ``fresh_client``.

    Replaces the ``client`` of ``tests/conftest.py`` for the route sweeps: the app is reset by
    ``app`` before the test, the client keeps only its running event loop (#781).

    :param app: The app under test, reset for this test.
    :param module_client: Client of the module.
    :return: The client.
    """
    return fresh_client(module_client)


@pytest.fixture
def act_as(client: TestClient, settings: Settings) -> Callable[[User], TestClient]:
    """Provides a function that logs the test client in as a given user.

    :param client: Test client of the app.
    :param settings: Settings of the app under test.
    :return: Function taking a user and returning the logged-in client.
    """

    def login(user: User) -> TestClient:
        """Logs the client in as the user.

        :param user: User to act as.
        :return: The logged-in client.
        """
        log_in(client, user, settings)
        return client

    return login


def test_routes_were_found() -> None:
    """Guards against a sweep that silently covers no routes at all."""
    assert len(CASES) > 10


def test_every_route_outside_groups_is_a_deliberate_choice() -> None:
    """A route outside ``/g/{slug}`` must be listed on purpose, it bypasses the group check."""
    outside = {
        route.path
        for route in all_routes()
        if not route.path.startswith((GROUP_PREFIX, API_PREFIX))
    }

    assert outside == ROUTES_OUTSIDE_GROUPS


@pytest.mark.parametrize("case", CASES, ids=str)
def test_outsider_cannot_tell_that_a_group_exists(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """A user with every right of their own group gets 404, never 403, for another group.

    :param case: Route under test.
    """
    client = act_as(world.editor_of_home)

    url = case.url(world.foreign.slug, world.objects_of_foreign_group)
    response = client.request(case.method, url, follow_redirects=False)

    assert response.status_code == 404


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if case.object_parameters - GLOBAL_PARAMETERS],
    ids=str,
)
def test_object_of_foreign_group_is_not_reachable_from_own_group(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """An id of another group's object in the own group's path answers 404.

    Holds for the app admin as well: their rights reach every group, but an object is still only
    found in the group it belongs to.

    :param case: Route under test with at least one group-bound object parameter.
    """
    for user in (world.editor_of_home, world.admin_of_home):
        client = act_as(user)

        url = case.url(world.home.slug, world.objects_of_foreign_group)
        response = client.request(case.method, url, follow_redirects=False)

        assert response.status_code == 404, user.display_name


@pytest.mark.parametrize("case", [case for case in CASES if case.method == "GET"], ids=str)
def test_anonymous_visitor_is_sent_to_login(
    case: RouteCase, world: World, client: TestClient
) -> None:
    """Every page of a group requires a login.

    :param case: GET route under test.
    """
    url = case.url(world.home.slug, world.objects_of_foreign_group)

    response = client.get(url, follow_redirects=False)

    # The interim page (#589) forwards to the login by script instead of a redirect
    assert response.status_code == 200
    assert sent_to_login(response)


@pytest.mark.parametrize("case", [case for case in CASES if case.is_restricted], ids=str)
def test_member_cannot_use_routes_above_member_level(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """Routes with a role requirement reject plain members with 403.

    :param case: Route that requires the editor role or an app admin.
    """
    client = act_as(world.member_of_home)

    url = case.url(world.home.slug, world.objects_of_foreign_group)
    response = client.request(case.method, url, follow_redirects=False)

    assert response.status_code == case.denied_status


def test_every_route_with_a_custom_check_exists() -> None:
    """The table lists real routes, so a renamed route cannot drop out of the sweep unseen."""
    found = {(case.method, case.path) for case in CASES}

    assert set(ROUTES_WITH_CUSTOM_CHECK) <= found


# Routes that act on the caller's own membership (profile, own instruments, leaving, an item issued
# to oneself, #210, confirming its receipt, #421, and reporting damage or loss of it, #425, which
# the prefix of the item covers, and the combined slip of everything one has, #434); an app admin
# who is no member has none
MEMBERSHIP_ROUTES = (
    "/g/{slug}/profile",
    "/g/{slug}/leave",
    "/g/{slug}/inventory/mine/{item_id}",
    "/g/{slug}/inventory/mine/confirm",
    "/g/{slug}/inventory/mine/statement.pdf",
    # "Meine Aufgaben" (#444): the tasks assigned to the own membership
    "/g/{slug}/organisation/mine",
    # The own tasks from the minutes and the list of all own tasks (#597)
    "/g/{slug}/committee/mine",
    "/g/{slug}/mine/tasks",
    # "Meine Notenanfragen" (#1467): the own requests for printed parts
    "/g/{slug}/part-requests/mine",
    # The calendar subscription (#604): the link of the own user, a page of the profile (#1364), and
    # its former address, which leads there
    "/g/{slug}/profile/calendar",
    "/g/{slug}/calendar",
    # The personal layout of the start page (#672, #1365) lives on the own membership
    "/g/{slug}/overview/edit",
    # "Meine Daten" (#715): the record linked to the own login; an app admin has none to show
    "/g/{slug}/register/me",
    # "Meine Auslagen" (#699): the own expense claims
    "/g/{slug}/accounting/my-expenses",
)

# Routes that answer 404 for the objects of the sweep because these lack the stored data (no
# uploaded file, logo, font, picture or receipt; the synonym is one of the whole installation)
ROUTES_WITHOUT_DATA = {
    # The sample club has no picture of a signature (#700)
    "/g/{slug}/accounting/setup/donations/signature",
    # Signing and verifying (#756) need closed minutes and a line to sign or a reading right; the
    # sample meeting is not closed and an app admin without membership has no line
    "/g/{slug}/committee/meetings/{meeting_id}/sign",
    "/g/{slug}/committee/meetings/{meeting_id}/verify",
    # The sample general meeting is not closed, the minutes PDF for members exists only then (#755)
    "/g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf",
    # The sample person of the card index has no photo (#716)
    "/g/{slug}/register/people/{person_id}/photo",
    # The sample honour of a person has no certificate (#717)
    "/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate",
    # The sample qualification of a person has no proof (#718)
    "/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof",
    "/g/{slug}/logo",
    "/g/{slug}/heading-font",
    "/g/{slug}/members/{membership_id}/avatar",
    "/g/{slug}/scores/{score_set_id}/files/{file_id}",
    "/g/{slug}/scores/{score_set_id}/receipt",
    "/g/{slug}/scores/{score_set_id}/receipt/delete",
    "/g/{slug}/admin/imports/{job_id}/pages/{page}/preview.png",
    # The sample attachment has no file in the store (#203)
    "/g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/file",
    "/g/{slug}/inventory/{type_path}/{item_id}/attachments/{attachment_id}/preview",
    # The sample project document has no file in the store (#449)
    "/g/{slug}/organisation/documents/{document_id}/file",
    "/g/{slug}/organisation/documents/{document_id}/preview",
    # The sample committee document is a link, without file and preview, and the sweep runs without
    # a mail relay, so "An Ausschuss senden" answers 404 (#599)
    "/g/{slug}/committee/documents/{committee_document_id}/file",
    "/g/{slug}/committee/documents/{committee_document_id}/preview",
    "/g/{slug}/committee/meetings/{meeting_id}/send",
    # The dialog "Projekt verknüpfen" (#772) names the item or decision to link in the query; the
    # sweep sends none, and a call without one is 404
    "/g/{slug}/committee/meetings/{meeting_id}/project-search",
    "/g/{slug}/admin/instruments/{instrument_id}/synonyms/{synonym_id}/delete",
    # The sample setlist is a concert setlist, only repertoire folders have a table (#408)
    "/g/{slug}/setlists/{setlist_id}/toc.pdf",
    # A folder download job belongs to the member who asked, not even an app admin sees it (#408)
    "/g/{slug}/folder/{setlist_id}/exports/{export_id}",
    "/g/{slug}/folder/{setlist_id}/exports/{export_id}/file",
} | {
    # The sample export of one module (#728) has no ZIP in the store, and the sample belongs to
    # one module only: the downloads of the others are 404 for it
    route.path
    for route in all_routes()
    if route.path.startswith("/g/{slug}/admin/export/") and route.path.endswith("/download")
}


@pytest.mark.parametrize("case", CASES, ids=str)
def test_app_admin_reaches_every_route_of_a_group_without_membership(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """The app admin holds every right in a group they are no member of.

    Only the routes about the own membership answer 404, there is none to show or end. Every page
    of the sweep is also checked for its title, repeated ids and controls without a name (#1103).

    :param case: Route under test.
    """
    client = act_as(world.admin_of_home)

    url = case.url(world.foreign.slug, world.objects_of_foreign_group)
    response = client.request(case.method, url, follow_redirects=False)

    if case.path.startswith(MEMBERSHIP_ROUTES):
        assert response.status_code == 404
    elif case.path in ROUTES_WITHOUT_DATA:
        assert response.status_code != 403
    else:
        assert response.status_code not in (403, 404)
        assert response.status_code < 500
        kind = response.headers.get("content-type", "")
        if case.method == "GET" and kind.startswith("text/html"):
            start_page = case.path == GROUP_PREFIX
            assert faults_of(response.text, world.foreign.name, start_page=start_page) == []


# Files, not pages; the rest of the routes the sweep above answers with 404 are pages or parts
FILE_ROUTE = re.compile(
    r"(\.pdf|\.png|/files/{file_id}|/(file|preview|download|avatar|logo|heading-font|photo"
    r"|signature|certificate|proof|receipt))$"
)
OWNER_CASES = [
    case
    for case in CASES
    if case.method == "GET"
    and (case.path.startswith(MEMBERSHIP_ROUTES) or case.path in ROUTES_WITHOUT_DATA)
    and not FILE_ROUTE.search(case.path)
    # Only a redirect to the page below the profile, which is checked itself (#1364)
    and case.path != "/g/{slug}/calendar"
]


def give_samples_to_their_member(db: Session, objects: dict[str, str]) -> User:
    """Makes the member of the foreign group the owner of the samples "Für mich" is about.

    The claim, the draft and the download are theirs already. They get every standard role, their
    record of the card index, the loan of the item, the claim back from the payment and the
    minutes, closed and waiting for them.

    :param db: Database session of the test, committed.
    :param objects: Result of ``build_foreign_objects``.
    :return: The member.
    """
    member = db.get_one(Membership, uuid.UUID(objects["membership_id"]))
    for key in standard_roles():
        if key not in LEVEL_KEYS:
            member.roles.append(standard_role(db, member.group_id, key))
    db.get_one(RegisterPerson, uuid.UUID(objects["person_id"])).user_id = member.user_id
    loan = db.scalars(
        select(Loan).where(
            Loan.kind == ITEM_LOAN_KIND, Loan.object_id == uuid.UUID(objects["item_id"])
        )
    ).one()
    loan.recipient_kind = RecipientKind.MEMBER
    loan.recipient_membership_id = member.id
    # Only a claim nobody has decided about can be changed
    claim = db.get_one(AccountingExpenseClaim, uuid.UUID(objects["accounting_expense_claim_id"]))
    claim.status = ExpenseStatus.SUBMITTED
    claim.payment_id = None
    meeting = db.get_one(CommitteeMeeting, uuid.UUID(objects["meeting_id"]))
    meeting.chair_membership_id = member.id
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    close_meeting(db, meeting, make_user(db), require_signatures=True)
    db.commit()
    return db.get_one(User, member.user_id)


@pytest.mark.parametrize("case", OWNER_CASES, ids=str)
def test_own_pages_of_a_member_are_named_as_well(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient], db_session: Session
) -> None:
    """The pages the app admin gets 404 for are checked as the member they are about (#1103).

    :param case: Route of a page about the own membership or one that needs more data.
    """
    objects = world.objects_of_foreign_group
    client = act_as(give_samples_to_their_member(db_session, objects))
    # Only the dialog "Projekt verknüpfen" reads these
    query = {"target": "item", "id": objects["committee_item_id"]}

    response = client.get(
        case.url(world.foreign.slug, objects), params=query, follow_redirects=False
    )

    assert response.status_code == 200
    assert faults_of(response.text, world.foreign.name) == []


HISTORY_CASES = [case for case in CASES if case.method == "GET" and case.path.endswith("/history")]


@pytest.mark.parametrize("case", HISTORY_CASES, ids=str)
def test_history_opened_by_itself_leads_to_the_page_that_shows_it(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """ "Älter" in a new tab ends on a page with layout and not on a bare part (#1103).

    :param case: Route of a history.
    """
    client = act_as(world.admin_of_home)
    url = case.url(world.foreign.slug, world.objects_of_foreign_group)

    part = client.get(url, headers=HTMX)
    assert part.status_code == 200
    assert "<html" not in part.text and 'id="verlauf"' in part.text
    opened = client.get(url, follow_redirects=False)
    assert opened.status_code == 303
    assert opened.headers["location"].endswith("#verlauf")
    page = client.get(opened.headers["location"], follow_redirects=False)
    assert page.status_code == 200
    assert "<html" in page.text and f'hx-get="{url}"' in page.text


@pytest.mark.parametrize("case", [case for case in CASES if case.permission is not None], ids=str)
def test_app_admin_with_plain_membership_holds_every_right(
    case: RouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """A plain membership does not narrow the rights of an app admin.

    :param case: Route that requires a permission above members.
    """
    client = act_as(world.app_admin_member_of_home)

    url = case.url(world.home.slug, world.objects_of_foreign_group)
    response = client.request(case.method, url, follow_redirects=False)

    assert response.status_code != 403


@dataclass(frozen=True)
class AppRouteCase:
    """One method and path below ``/admin``, the area of the app admins outside of every group."""

    method: str
    path: str
    protected_by_admin_check: bool

    def __str__(self) -> str:
        """Names the case in the pytest id.

        :return: Method and path, for example ``POST /admin/groups``.
        """
        return f"{self.method} {self.path}"


def app_admin_route_cases() -> list[AppRouteCase]:
    """Builds one case per method of every route below ``/admin``.

    :return: Cases for the parametrized tests, with the check whether ``require_admin`` guards them.
    """
    return [
        AppRouteCase(method, route.path, require_admin in nested_calls(route))
        for route in all_routes()
        if route.path == APP_ADMIN_PREFIX or route.path.startswith(APP_ADMIN_PREFIX + "/")
        for method in sorted(route.methods)
    ]


APP_CASES = app_admin_route_cases()


def test_app_admin_routes_were_found() -> None:
    """Guards against a sweep that silently covers no app admin routes."""
    assert len(APP_CASES) > 5


@pytest.mark.parametrize("case", APP_CASES, ids=str)
def test_every_app_admin_route_checks_for_an_app_admin(case: AppRouteCase) -> None:
    """A new route below ``/admin`` must carry the admin check, or this test fails.

    :param case: Route under test.
    """
    assert case.protected_by_admin_check


@pytest.mark.parametrize("case", APP_CASES, ids=str)
def test_only_app_admins_use_the_app_administration(
    case: AppRouteCase, world: World, act_as: Callable[[User], TestClient]
) -> None:
    """Editors and members get 403, the editor role of a group gives no app-wide right.

    :param case: Route under test.
    """
    objects = world.objects_of_foreign_group
    url = case.path.format(**{name: objects[name] for name in re.findall(r"{(\w+)}", case.path)})

    for user in (world.editor_of_home, world.member_of_home):
        response = act_as(user).request(case.method, url, follow_redirects=False)

        assert response.status_code == 403


@pytest.mark.parametrize("case", [case for case in APP_CASES if case.method == "GET"], ids=str)
def test_anonymous_visitor_is_sent_to_login_from_the_app_administration(
    case: AppRouteCase, client: TestClient
) -> None:
    """The app administration requires a login like every other page.

    :param case: GET route under test.
    """
    response = client.get(case.path, follow_redirects=False)

    # The interim page (#589) forwards to the login by script instead of a redirect
    assert response.status_code == 200
    assert sent_to_login(response)


def test_module_client_starts_on_the_build_state_of_the_app(
    shared_app: SharedApp, settings: Settings
) -> None:
    """The lifespan of the module client ignores what an earlier test left on the shared app."""

    def dead_session_factory() -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection is dead"))

    shared_app.app.state.session_factory = dead_session_factory
    shared_app.app.state.settings = settings.model_copy(update={"demo_mode": True})
    try:
        with started_client(shared_app, settings) as test_client:
            assert shared_app.app.state.session_factory is shared_app.state["session_factory"]
            assert shared_app.app.state.settings.demo_mode is False
            assert test_client.get("/health/live").status_code < 500
        assert shared_app.app.state.session_factory is shared_app.state["session_factory"]
    finally:
        shared_app.restore(settings)


def test_fresh_client_drops_login_and_headers(
    module_client: TestClient, world: World, settings: Settings
) -> None:
    """``fresh_client`` removes cookies and extra headers of an earlier login (#781)."""
    log_in(module_client, world.member_of_home, settings)
    assert module_client.cookies
    assert "X-CSRF-Token" in module_client.headers
    returned = fresh_client(module_client)
    assert returned is module_client
    assert not returned.cookies
    assert dict(returned.headers) == module_client.initial_headers  # type: ignore[attr-defined]
