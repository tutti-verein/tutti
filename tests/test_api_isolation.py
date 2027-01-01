# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sweeps every route below /api/v1 with Bearer tokens, like the sweep of the web routes.

A new API route is covered without touching this file. Routes outside of a group must be listed
in ``API_ROUTES_OUTSIDE_GROUPS`` on purpose; a new path parameter needs a sample in
``tests/isolation_samples.py``.

Like the sweep of the web routes it builds the world once per module and rolls every test back
(``module_world``, #564).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.isolation_samples import GLOBAL_PARAMETERS
from tests.test_tenant_isolation import (
    RouteCase,
    World,
    all_routes,
    client,  # noqa: F401 - pytest fixture: the client of the module, see test_tenant_isolation
    module_client,  # noqa: F401 - pytest fixture: one client per module instead of one per test
    module_world,  # noqa: F401 - pytest fixture shared with the sweep of the web routes
    nested_calls,
    world,  # noqa: F401 - pytest fixture shared with the sweep of the web routes
)
from tutti.access import RequirePermission
from tutti.config import Settings
from tutti.models import User

API_PREFIX = "/api/v1"
# The world is built once for the module, every test rolls back its changes (tests/conftest.py)
pytestmark = pytest.mark.module_data
API_GROUP_PREFIX = "/api/v1/g/{slug}"
# Routes that answer 404 for the objects of the sweep because these lack the stored data (no
# uploaded file or receipt, no rendered page)
ROUTES_WITHOUT_DATA = {
    # The sample club has no picture of a signature (#700)
    "/api/v1/g/{slug}/accounting/setup/donations/signature",
    # The sample export of one module has no ZIP in the store (#924)
    "/api/v1/g/{slug}/export/{module}/{module_export_id}/download",
    # The sample synonym is a standard one; a group deletes only synonyms of its own account (#920)
    "/api/v1/g/{slug}/instruments/{instrument_id}/synonyms/{synonym_id}",
    # Signing and verifying (#756) need closed minutes, as on the web; the sample meeting is not
    "/api/v1/g/{slug}/committee/meetings/{meeting_id}/signatures",
    "/api/v1/g/{slug}/committee/meetings/{meeting_id}/verify",
    # The members get the minutes PDF of a general meeting only once they are closed (#971)
    "/api/v1/g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf",
    # The sample person of the card index has no photo (#716)
    "/api/v1/g/{slug}/register/people/{person_id}/photo",
    # The sample honour has no certificate in the store (#717)
    "/api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate",
    # The sample qualification has no proof in the store (#718)
    "/api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof",
    "/api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}",
    "/api/v1/g/{slug}/scores/{score_set_id}/receipt",
    "/api/v1/g/{slug}/imports/{job_id}/pages/{page}/preview.png",
    # The sample attachment has no file in the store (#203)
    "/api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/file",
    "/api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/preview",
    # The sample project document has no file in the store (#449)
    "/api/v1/g/{slug}/organisation/documents/{document_id}/file",
    "/api/v1/g/{slug}/organisation/documents/{document_id}/preview",
    # The sample committee document is a link, which has no file and no preview (#599)
    "/api/v1/g/{slug}/committee/documents/{committee_document_id}/file",
    "/api/v1/g/{slug}/committee/documents/{committee_document_id}/preview",
    # The sample slip template has no picture (#608)
    "/api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image",
    # The sample setlist is a concert setlist, only repertoire folders have a table (#408)
    "/api/v1/g/{slug}/setlists/{setlist_id}/toc",
    # A folder download job belongs to the member who asked, not even an app admin sees it (#408)
    "/api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}",
    "/api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}/file",
}
# Routes of the own membership: they load what is issued to the member, so an app admin without
# membership gets 404 like an outsider, before the body is read (#425); so does the combined slip of
# everything one has (#434)
MEMBERSHIP_ROUTES = (
    "/api/v1/g/{slug}/inventory/mine/{item_id}",
    "/api/v1/g/{slug}/inventory/mine/statement",
    # "Meine Aufgaben" (#444): the tasks assigned to the own membership
    "/api/v1/g/{slug}/organisation/mine",
    # The own tasks from the minutes and the list of all own tasks (#597)
    "/api/v1/g/{slug}/committee/mine",
    "/api/v1/g/{slug}/mine/tasks",
    # "Meine Notenanfragen" (#1467): the own requests for printed parts
    "/api/v1/g/{slug}/part-requests/mine",
    # Own layout of the overview (#672): the layout hangs on the membership
    "/api/v1/g/{slug}/overview/preferences",
    # The start page "Für mich" and its own layout (#1365): own things of the member only
    "/api/v1/g/{slug}/mine/blocks",
    "/api/v1/g/{slug}/mine/blocks/preferences",
    # Own answer to a committee meeting (#594): the entry hangs on the membership
    "/api/v1/g/{slug}/committee/meetings/{meeting_id}/attendance/me",
    # "Meine Daten" (#715): the record linked to the own login; an app admin has none to show
    "/api/v1/g/{slug}/register/me",
    # "Meine Auslagen" (#699): the own expense claims
    "/api/v1/g/{slug}/accounting/my-expenses",
    # Leaving the group (#919): only a real member can leave
    "/api/v1/g/{slug}/leave",
    # Personal settings (#922): start group, own instruments and score columns hang on the user
    # and the own membership, the recording links of the folder on the user
    "/api/v1/g/{slug}/profile",
    "/api/v1/g/{slug}/folder/recordings",
)
API_ROUTES_OUTSIDE_GROUPS = {
    "/api/v1/ping",
    # Public on purpose: the native app reads it before the login, it holds no user data
    "/api/v1/server",
    # Demo only (#256): 404 without DEMO_MODE, the token of a fixed demo user
    "/api/v1/demo/users",
    "/api/v1/demo/token",
    "/api/v1/me",
    # Resolve the group of the code themselves, see links.service.resolve_code
    "/api/v1/links/{code}",
    "/api/v1/links/{code}/qr",
    # Label formats, nothing about groups
    "/api/v1/labels/layouts",
    "/api/v1/me/avatar",
    # Own onboarding state of the user (#534), nothing about groups
    "/api/v1/me/onboarding",
    # The calendar subscription of the user of the token (#604), outside any group
    "/api/v1/me/calendar",
    "/api/v1/me/calendar/kinds",
    "/api/v1/accounts",
    # The shared instrument list for the app admin (#920): 403 for everyone else
    "/api/v1/admin/instruments",
    "/api/v1/admin/instruments/order",
    "/api/v1/admin/instruments/{instrument_id}",
    "/api/v1/admin/instruments/{instrument_id}/move",
    "/api/v1/admin/instruments/{instrument_id}/synonyms",
    "/api/v1/admin/instruments/{instrument_id}/synonyms/{synonym_id}",
    # The app administration (#921): accounts, groups, quotas, catalog; 403 for everyone else
    "/api/v1/admin/accounts",
    "/api/v1/admin/accounts/import",
    "/api/v1/admin/accounts/{account_id}",
    "/api/v1/admin/accounts/{account_id}/groups",
    "/api/v1/admin/accounts/{account_id}/owners",
    "/api/v1/admin/accounts/{account_id}/owners/{user_id}",
    "/api/v1/admin/accounts/{account_id}/quota",
    "/api/v1/admin/groups",
    "/api/v1/admin/stats",
    "/api/v1/admin/general",
    "/api/v1/admin/quota-profiles",
    "/api/v1/admin/quota-profiles/{profile_id}",
    "/api/v1/admin/catalog",
    "/api/v1/admin/catalog/{piece_id}",
    "/api/v1/accounts/{account_id}/stats",
    "/api/v1/accounts/{account_id}/modules/{key}/group",
    "/api/v1/accounts/{account_id}/books",
    "/api/v1/accounts/{account_id}/books/{books_id}",
    "/api/v1/accounts/{account_id}/books/{books_id}/groups",
    "/api/v1/accounts/{account_id}/exports",
    "/api/v1/accounts/{account_id}/exports/{export_id}/download",
}


# API routes that check their right in the body or a dependency, not with ``RequirePermission``
# (the shop list, ``modules.may_manage_shops``); a plain member gets the listed status
_CASH = "/api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}"
API_ROUTES_WITH_CUSTOM_CHECK = {
    ("PUT", "/api/v1/g/{slug}/shops"): 403,
    # The export of a part asks for the setup right of that module (#924), looked up by the key
    # in the path; a plain member holds none
    ("GET", "/api/v1/g/{slug}/export/{module}"): 403,
    ("POST", "/api/v1/g/{slug}/export/{module}"): 403,
    ("GET", "/api/v1/g/{slug}/export/{module}/{module_export_id}/download"): 403,
    # A cash register shows itself to those who work at it (#698), to other members it does not
    # exist
    ("GET", "/api/v1/g/{slug}/organisation/projects/{project_id}/cash-registers"): 404,
    ("GET", _CASH): 404,
    ("GET", f"{_CASH}/events"): 404,
    ("POST", f"{_CASH}/events"): 404,
    ("GET", f"{_CASH}/files/{{cash_file_id}}"): 404,
    ("GET", f"{_CASH}/sheet"): 404,
    ("POST", f"{_CASH}/counts"): 404,
    ("PUT", f"{_CASH}/counts/{{cash_count_id}}"): 404,
    ("DELETE", f"{_CASH}/counts/{{cash_count_id}}"): 404,
    ("POST", f"{_CASH}/expenses"): 404,
    ("PUT", f"{_CASH}/expenses/{{cash_expense_id}}"): 404,
    ("DELETE", f"{_CASH}/expenses/{{cash_expense_id}}"): 404,
    ("PUT", f"{_CASH}/expenses/{{cash_expense_id}}/receipt"): 404,
    ("DELETE", f"{_CASH}/expenses/{{cash_expense_id}}/receipt"): 404,
    ("POST", f"{_CASH}/split"): 404,
    ("POST", f"{_CASH}/confirm"): 404,
}


def api_cases() -> list[RouteCase]:
    """Builds one case per method of every API route below ``/api/v1/g/{slug}``.

    :return: Cases for the parametrized tests, with the permission they demand.
    """
    cases = []
    for route in all_routes():
        if not route.path.startswith(API_GROUP_PREFIX):
            continue
        permissions = [
            c.permission for c in nested_calls(route) if isinstance(c, RequirePermission)
        ]
        cases.extend(
            RouteCase(
                method,
                route.path,
                permissions[0] if permissions else None,
                API_ROUTES_WITH_CUSTOM_CHECK.get((method, route.path)),
            )
            for method in sorted(route.methods)
        )
    return cases


CASES = api_cases()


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


def headers_of(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user; memberships set in the app stay as they are.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    groups = ["tutti-admins"] if user.is_admin else []
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=groups))


def test_api_routes_were_found() -> None:
    """Guards against a sweep that silently covers no routes at all."""
    assert len(CASES) >= 1


def test_every_api_route_outside_groups_is_a_deliberate_choice() -> None:
    """A route outside ``/api/v1/g/{slug}`` bypasses the group check and must be listed."""
    outside = {
        route.path
        for route in all_routes()
        if route.path.startswith(API_PREFIX) and not route.path.startswith(API_GROUP_PREFIX)
    }

    assert outside == API_ROUTES_OUTSIDE_GROUPS


@pytest.mark.parametrize("case", CASES, ids=str)
def test_anonymous_call_is_401(case: RouteCase, world: World, client: TestClient) -> None:  # noqa: F811
    url = case.url(world.home.slug, world.objects_of_foreign_group)

    response = client.request(case.method, url)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("case", CASES, ids=str)
def test_outsider_cannot_tell_that_a_group_exists(
    case: RouteCase,
    world: World,  # noqa: F811
    client: TestClient,  # noqa: F811
    idp: FakeIdp,
) -> None:
    url = case.url(world.foreign.slug, world.objects_of_foreign_group)

    response = client.request(case.method, url, headers=headers_of(idp, world.editor_of_home))

    assert response.status_code == 404


@pytest.mark.parametrize(
    "case", [c for c in CASES if c.object_parameters - GLOBAL_PARAMETERS], ids=str
)
def test_object_of_foreign_group_is_not_reachable_from_own_group(
    case: RouteCase,
    world: World,  # noqa: F811
    client: TestClient,  # noqa: F811
    idp: FakeIdp,
) -> None:
    url = case.url(world.home.slug, world.objects_of_foreign_group)

    # The app admin's rights reach every group, an object is still only found in its own
    for user in (world.editor_of_home, world.admin_of_home):
        response = client.request(case.method, url, headers=headers_of(idp, user))

        assert response.status_code == 404, user.display_name


@pytest.mark.parametrize("case", [c for c in CASES if c.is_restricted], ids=str)
def test_member_cannot_use_routes_above_member_level(
    case: RouteCase,
    world: World,  # noqa: F811
    client: TestClient,  # noqa: F811
    idp: FakeIdp,
) -> None:
    url = case.url(world.home.slug, world.objects_of_foreign_group)

    # A route that checks its right in the body needs a valid body, or validation answers first
    body = {"values": []} if case.custom_check_status else None
    response = client.request(
        case.method, url, headers=headers_of(idp, world.member_of_home), json=body
    )

    assert response.status_code == case.denied_status


def test_every_api_route_with_a_custom_check_exists() -> None:
    """The table lists real routes, so a renamed route cannot drop out of the sweep unseen."""
    assert set(API_ROUTES_WITH_CUSTOM_CHECK) <= {(case.method, case.path) for case in CASES}


@pytest.mark.parametrize("case", CASES, ids=str)
def test_app_admin_reaches_every_route_of_a_group_without_membership(
    case: RouteCase,
    world: World,  # noqa: F811
    client: TestClient,  # noqa: F811
    idp: FakeIdp,
) -> None:
    url = case.url(world.foreign.slug, world.objects_of_foreign_group)

    response = client.request(case.method, url, headers=headers_of(idp, world.admin_of_home))

    if case.path.startswith(MEMBERSHIP_ROUTES):
        assert response.status_code == 404
    elif case.path in ROUTES_WITHOUT_DATA:
        assert response.status_code != 403
    else:
        assert response.status_code not in (403, 404)
        assert response.status_code < 500


@pytest.mark.parametrize("case", [c for c in CASES if c.is_restricted], ids=str)
def test_app_admin_with_plain_membership_holds_every_right(
    case: RouteCase,
    world: World,  # noqa: F811
    client: TestClient,  # noqa: F811
    idp: FakeIdp,
) -> None:
    url = case.url(world.home.slug, world.objects_of_foreign_group)

    response = client.request(
        case.method, url, headers=headers_of(idp, world.app_admin_member_of_home)
    )

    assert response.status_code != 403
