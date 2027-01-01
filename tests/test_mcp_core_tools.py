# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the core MCP tools (#865): accounts, members and roles, overview, own tasks, calendar,
module order and usage.

Dry runs write nothing, a plain member gets 403 where the API wants a right, and roles and rights
can only be read: the API refuses every change for a call through the MCP server.
"""

# ruff: noqa: F811
import asyncio
import uuid

import pytest
from fastapi import FastAPI
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_project, make_task
from tests.test_mcp_committee_tools import api, run
from tests.test_mcp_server import (
    SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.calendar_feed.service import make_feed, offered_kinds
from tutti.config import Settings
from tutti.groups.account_export import create_export
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.mcp_server.gateway import ApiAnswer, ApiGateway, GatewayError, McpUser
from tutti.mcp_server.tools import unpack
from tutti.models import GroupRole, Membership, Role, User

GROUP = {"group": "beispielstadt"}


def owner_setup(db: Session) -> tuple[object, User]:
    """Makes a group in an own account, with the MCP member as editor and owner of the account.

    :param db: Database session.
    :return: The group and the user.
    """
    user = db.scalar(select(User).where(User.oidc_subject == SUBJECT))
    if user is None:
        user = User(oidc_subject=SUBJECT, display_name="Mitglied", email="m@example.org")
        db.add(user)
        db.commit()
    account = create_account(db, "Verein Beispielstadt", [user])
    group = make_group(db, "beispielstadt", account=account)
    member(db, group, Role.EDITOR)
    db.commit()
    return group, user


def test_accounts_are_listed_and_exported(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The owner lists accounts, reads stats and exports; the dry run starts nothing."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        accounts = run(client, idp, "list_accounts", {})
        name = accounts["accounts"][0]["name"]
        stats = run(client, idp, "get_account_stats", {"account": name.lower()})
        dry = run(client, idp, "start_account_export", {"account": name})
        before = run(client, idp, "list_account_exports", {"account": name})
        real = run(client, idp, "start_account_export", {"account": name, "dry_run": False})
        listed = run(client, idp, "list_account_exports", {"account": name})
        unknown = call_tool(client, token(idp), "get_account_stats", {"account": "Nirgends"})
    assert (
        accounts["count"] == 1 and accounts["accounts"][0]["groups"][0]["slug"] == "beispielstadt"
    )
    assert "groups" in stats
    assert dry["written"] is False and before["count"] == 0
    assert real["written"] is True and listed["count"] == 1
    assert listed["exports"][0]["status"] in {"queued", "running", "done", "failed"}
    assert "404" in error_text(unknown) and "Nirgends" in error_text(unknown)


def test_plain_member_sees_no_accounts(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member who owns no account gets an empty list and 404 for any account."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        accounts = run(client, idp, "list_accounts", {})
        stats = call_tool(client, token(idp), "get_account_stats", {"account": "x"})
    assert accounts["count"] == 0
    assert "404" in error_text(stats)


def test_members_roles_permissions_are_readable_for_owners(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Owners read members with role names, roles, permissions and the log."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        members = run(client, idp, "list_members", GROUP)
        roles = run(client, idp, "list_roles", GROUP)
        permissions = run(client, idp, "list_permissions", GROUP)
        log = run(client, idp, "list_role_log", {**GROUP, "per_page": 5})
    assert members["count"] == 1 and members["members"][0]["roles"]
    assert roles["count"] >= 2 and all("permissions" in role for role in roles["roles"])
    assert any(item["key"] == "noten.schreiben" for item in permissions["permissions"])
    assert log["per_page"] == 5 and log["total"] == len(log["items"])


def test_plain_member_cannot_read_roles(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without the right to manage roles every read answers 403."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        results = [
            call_tool(client, token(idp), name, GROUP)
            for name in ("list_members", "list_roles", "list_permissions", "list_role_log")
        ]
    assert all("403" in error_text(result) for result in results)


def test_rights_cannot_be_changed_through_mcp(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Even an owner gets 403 for every write on roles and member roles, also via call_api."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        roles = run(client, idp, "list_roles", GROUP)["roles"]
        own = [role for role in roles if not role["standard"]]
        members = run(client, idp, "list_members", GROUP)["members"]
        body = {"name": "Neu", "permissions": []}
        results = [
            api(client, idp, "POST", "/roles", body=body),
            api(client, idp, "PUT", f"/roles/{roles[0]['id']}", body=body),
            api(client, idp, "DELETE", f"/roles/{roles[0]['id']}"),
            api(
                client,
                idp,
                "PUT",
                f"/members/{members[0]['membership_id']}/roles",
                body={"role_ids": members[0]["role_ids"]},
            ),
        ]
    assert not own
    assert all("403" in error_text(result) for result in results)
    db_session.expire_all()
    assert not db_session.scalars(select(GroupRole).where(GroupRole.name == "Neu")).all()
    assert db_session.scalars(select(Membership)).all()


def test_overview_preferences(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The overview is read, the layout set (dry run first) and reset."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        overview = run(client, idp, "get_overview", GROUP)
        key = overview["areas"][0]["tiles"][0]["key"]
        area = overview["areas"][0]["key"]
        dry = run(
            client,
            idp,
            "set_overview_preferences",
            {**GROUP, "tiles": {area: [key]}, "hidden": [key]},
        )
        hidden_before = run(client, idp, "get_overview", GROUP)
        real = run(
            client,
            idp,
            "set_overview_preferences",
            {**GROUP, "tiles": {area: [key]}, "hidden": [key], "dry_run": False},
        )
        reset_dry = run(client, idp, "reset_overview_preferences", GROUP)
        reset = run(client, idp, "reset_overview_preferences", {**GROUP, "dry_run": False})
    shown = [t["key"] for a in hidden_before["areas"] for t in a["tiles"]]
    assert dry["written"] is False and key in shown
    assert real["written"] is True and reset_dry["written"] is False and reset["written"] is True
    assert any(t["hidden"] for a in real["areas"] for t in a["tiles"])
    assert not any(t["hidden"] for a in reset["areas"] for t in a["tiles"])


def test_module_order_and_usage(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A group admin sets and resets the module order and reads the usage; a member gets 403."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        usage = run(client, idp, "get_usage", GROUP)
        dry = run(client, idp, "set_module_order", {**GROUP, "modules": ["inventar"]})
        real = run(
            client, idp, "set_module_order", {**GROUP, "modules": ["inventar"], "dry_run": False}
        )
        bad = call_tool(
            client, token(idp), "set_module_order", {**GROUP, "modules": ["x"], "dry_run": False}
        )
        reset_dry = run(client, idp, "reset_module_order", GROUP)
        reset = run(client, idp, "reset_module_order", {**GROUP, "dry_run": False})
    assert usage["count"] == len(usage["usage"])
    assert dry["written"] is False and real["written"] is True and real["modules"]
    assert "422" in error_text(bad)
    assert reset_dry["written"] is False and reset["written"] is True


def test_module_order_and_usage_refused_for_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 for the usage and the real change of the module order."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        usage = call_tool(client, token(idp), "get_usage", GROUP)
        order = call_tool(
            client, token(idp), "set_module_order", {**GROUP, "modules": [], "dry_run": False}
        )
        reset = call_tool(client, token(idp), "reset_module_order", {**GROUP, "dry_run": False})
    assert "403" in error_text(usage) and "403" in error_text(order) and "403" in error_text(reset)


def test_calendar_kinds_and_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The link state is read, kinds are chosen (dry run first) and the link deleted."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    user = db_session.scalar(select(User).where(User.oidc_subject == SUBJECT))
    offered = offered_kinds(db_session, user, app.state.shared)
    with mcp_client(app, settings, db_session, idp) as client:
        without = run(client, idp, "get_my_calendar", {})
        no_link = call_tool(client, token(idp), "set_calendar_kinds", {"kinds": []})
        make_feed(db_session, user, offered, None)
        db_session.commit()
        state = run(client, idp, "get_my_calendar", {})
        bad = call_tool(client, token(idp), "set_calendar_kinds", {"kinds": ["nirgends"]})
        dry = run(client, idp, "set_calendar_kinds", {"kinds": []})
        real = run(client, idp, "set_calendar_kinds", {"kinds": [], "dry_run": False})
        gone_dry = run(client, idp, "delete_my_calendar", {})
        gone = run(client, idp, "delete_my_calendar", {"dry_run": False})
        after = run(client, idp, "get_my_calendar", {})
    assert without["exists"] is False and "404" in error_text(no_link)
    assert state["exists"] is True and "url" not in state
    assert "422" in error_text(bad)
    assert dry["written"] is False and real["calendar"]["exists"] is True
    assert gone_dry["would_delete_link"] is True and gone["deleted"] is True
    assert after["exists"] is False


def test_calendar_kinds_of_the_committee_are_offered_and_chosen(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The committee chooses its meetings, a plain member has no such choice (#604, #1223)."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    membership = member(db_session, group)
    make_feed(db_session, membership.user, offered_kinds(db_session, membership.user))
    db_session.commit()
    meetings = {"kinds": ["ausschuss.meetings"]}
    with mcp_client(app, settings, db_session, idp) as client:
        plain = run(client, idp, "get_my_calendar", {})
        refused = call_tool(
            client, token(idp), "set_calendar_kinds", {**meetings, "dry_run": False}
        )
        membership.roles.append(standard_role(db_session, group.id, COMMITTEE_KEY))
        db_session.commit()
        dry = run(client, idp, "set_calendar_kinds", meetings)
        real = run(client, idp, "set_calendar_kinds", {**meetings, "dry_run": False})
    assert [(kind["key"], kind["selected"]) for kind in plain["kinds"]] == [
        ("ausschuss.tasks", True),
        ("ausschuss.assemblies", True),
    ]
    assert "422" in error_text(refused)
    assert dry["now_shown"] == ["ausschuss.tasks", "ausschuss.assemblies"]
    assert [kind["key"] for kind in real["calendar"]["kinds"] if kind["selected"]] == [
        "ausschuss.meetings"
    ]


def test_delete_avatar_without_own_picture_is_404_for_both(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without an own uploaded picture the dry run answers 404 like the real call."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        dry = call_tool(client, token(idp), "delete_my_avatar", {})
        real = call_tool(client, token(idp), "delete_my_avatar", {"dry_run": False})
    assert "404" in error_text(dry) and "404" in error_text(real)


def test_running_export_refuses_a_second_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With an export already queued, the dry run and the real call both answer 409."""
    group, user = owner_setup(db_session)
    create_export(db_session, group.account, user)
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        name = run(client, idp, "list_accounts", {})["accounts"][0]["name"]
        dry = call_tool(client, token(idp), "start_account_export", {"account": name})
        real = call_tool(
            client, token(idp), "start_account_export", {"account": name, "dry_run": False}
        )
    assert "409" in error_text(dry) and "409" in error_text(real)


def test_my_tasks_answer_404_without_a_module_that_gives_tasks(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A group without a module that offers tasks answers 404, like the API."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        tasks = call_tool(client, token(idp), "list_my_tasks", GROUP)
    assert "404" in error_text(tasks)


def test_my_tasks_list_the_own_organisation_task(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """One task of the member in the Organisation module is listed, a task of someone else not."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    own = member(db_session, group)
    project = make_project(db_session, group, "Sommerfest")
    make_task(db_session, project, "Bühne bauen", assignee_membership_id=own.id)
    make_task(db_session, project, "Fremde Aufgabe", assignee_name="Ben Gast")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        tasks = run(client, idp, "list_my_tasks", GROUP)
    assert tasks["count"] == 1
    assert tasks["tasks"][0]["title"] == "Bühne bauen"


def test_my_start_page_is_read_arranged_and_reset(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The blocks of "Für mich" are read, the layout set (dry run first) and reset (#1365)."""
    member(db_session, make_group(db_session, "beispielstadt"))
    layout = {
        **GROUP,
        "blocks": ["folder"],
        "hidden": ["folder", "my-part-requests", "shifts"],
    }
    hidden_too = {**GROUP, "include_hidden": True}
    with mcp_client(app, settings, db_session, idp) as client:
        dry = run(client, idp, "set_start_page_preferences", layout)
        before = run(client, idp, "get_my_start_page", GROUP)
        real = run(client, idp, "set_start_page_preferences", {**layout, "dry_run": False})
        after = run(client, idp, "get_my_start_page", GROUP)
        everything = run(client, idp, "get_my_start_page", hidden_too)
        reset_dry = run(client, idp, "reset_start_page_preferences", GROUP)
        reset = run(client, idp, "reset_start_page_preferences", {**GROUP, "dry_run": False})
    assert dry["written"] is False and dry["keys_unknown_now_but_kept"] == ["shifts"]
    assert [block["key"] for block in before["blocks"]] == ["my-part-requests", "folder"]
    assert real["written"] is True and real["blocks"][0]["hidden"] is True
    assert after["count"] == 0 and everything["count"] == 2
    assert reset_dry["written"] is False and reset["written"] is True
    assert reset["blocks"][0]["hidden"] is False


def test_dry_runs_report_the_errors_of_the_real_call(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403/404/422 from the default dry run, as from the real call."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        order = call_tool(client, token(idp), "set_module_order", {**GROUP, "modules": []})
        reset = call_tool(client, token(idp), "reset_module_order", GROUP)
        avatar = call_tool(client, token(idp), "delete_my_avatar", {})
        overview = run(client, idp, "reset_overview_preferences", GROUP)
    assert "403" in error_text(order) and "403" in error_text(reset)
    assert "404" in error_text(avatar)
    assert overview["written"] is False


def test_dry_run_of_the_module_order_checks_the_keys(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A group admin gets 422 from the dry run for an unknown or repeated module key."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        unknown = call_tool(client, token(idp), "set_module_order", {**GROUP, "modules": ["x"]})
        twice = call_tool(
            client, token(idp), "set_module_order", {**GROUP, "modules": ["inventar", "inventar"]}
        )
        fine = run(client, idp, "set_module_order", {**GROUP, "modules": ["inventar"]})
    assert "422" in error_text(unknown) and "422" in error_text(twice)
    assert fine["written"] is False


def test_assistant_lock_names_the_reason(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The refusal of a role change says that an AI assistant cannot do it."""
    owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        result = api(client, idp, "POST", "/roles", body={"name": "Neu", "permissions": []})
    assert "403" in error_text(result) and "KI-Assistent" in error_text(result)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/members/candidates", None),
        ("POST", "/members", {"user_id": str(uuid.uuid4())}),
        ("DELETE", "/members/{member}", None),
        ("PUT", "/roles/{role}/members/{member}", None),
        ("DELETE", "/roles/{role}/members/{member}", None),
        ("POST", "/leave", None),
    ],
)
def test_assistant_cannot_change_memberships(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    """Taking in, removing, role changes and leaving stay with a person (403, #919)."""
    group, _user = owner_setup(db_session)
    member = db_session.scalars(select(Membership).where(Membership.group_id == group.id)).first()
    role = db_session.scalars(select(GroupRole).where(GroupRole.group_id == group.id)).first()
    path = path.format(member=member.id, role=role.id)
    with mcp_client(app, settings, db_session, idp) as client:
        result = api(client, idp, method, path, body=body)
    assert "403" in error_text(result) and "KI-Assistent" in error_text(result)


USER = McpUser(uuid.uuid4(), "Mitglied")
ACCOUNT = "/api/v1/accounts/0d7e1c3a-6b1f-4c52-9a58-3f2d1e5b7a90"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/me/calendar"),
        ("PUT", "/api/v1/me/calendar"),
        ("GET", "/api/v1/me/calendar?x=1"),
        ("GET", "/api/v1/accounts%2f"),
        ("GET", "/api/v1/accounts/../me"),
        ("GET", f"{ACCOUNT.upper()}/stats"),
        ("GET", "/api/v1/accounts/0D7E1C3A-6B1F-4C52-9A58-3F2D1E5B7A90/stats"),
        ("DELETE", f"{ACCOUNT}/exports"),
        ("POST", f"{ACCOUNT}/stats"),
        ("GET", "/api/v1/me/calendar\n"),
        ("DELETE", "/api/v1/me"),
        ("PUT", "/api/v1/me"),
        ("PATCH", "/api/v1/me/avatar"),
    ],
)
def test_gateway_refuses_user_routes_the_tools_do_not_use(method: str, path: str) -> None:
    """``call_user`` sends only the (method, path) pairs of the tools."""
    gateway = ApiGateway(FastAPI())
    with pytest.raises(GatewayError, match="nicht erlaubt"):
        asyncio.run(gateway.call_user(USER, method, path))


def test_group_settings_tools_merge_plan_and_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The settings tools read, plan by default and write with ``dry_run=false`` (#918)."""
    group, _user = owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        current = run(client, idp, "get_group_settings", GROUP)
        planned = run(client, idp, "update_group_settings", {**GROUP, "name": "Neuer Name"})
        assert db_session.get(type(group), group.id).name == current["name"]
        written = run(
            client,
            idp,
            "update_group_settings",
            {**GROUP, "print_accent_color": "#102030", "dry_run": False},
        )
        bad = call_tool(
            client,
            token(idp),
            "update_group_settings",
            {**GROUP, "print_font": "comic", "dry_run": False},
        )
    # Fields left out keep the stored value in the plan and in the write
    assert planned["written"] is False and planned["would_set"]["name"] == "Neuer Name"
    assert planned["would_set"]["print_primary_color"] == current["print_primary_color"]
    assert written["written"] is True and written["settings"]["name"] == current["name"]
    assert written["settings"]["print_accent_color"] == "#102030"
    assert "422" in error_text(bad)


def test_group_modules_tool_plans_the_difference_and_checks_keys(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run names what gets switched on and off, an unknown key is 422 even then."""
    group, _user = owner_setup(db_session)
    group.enabled_modules = ["noten", "inventar"]
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(
            client, idp, "set_group_modules", {**GROUP, "modules": ["inventar", "organisation"]}
        )
        unknown = call_tool(client, token(idp), "set_group_modules", {**GROUP, "modules": ["x"]})
        written = run(
            client,
            idp,
            "set_group_modules",
            {**GROUP, "modules": ["inventar", "organisation"], "dry_run": False},
        )
    assert planned["would_enable"] == ["organisation"] and planned["would_disable"] == ["noten"]
    assert "422" in error_text(unknown)
    enabled = {m["key"] for m in written["settings"]["modules"] if m["enabled"]}
    assert enabled == {"inventar", "organisation"}


def test_group_slug_and_deletion_tools_plan_first(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Slug, logo and heading font only change with ``dry_run=false``; a member gets 403."""
    group, _user = owner_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        slug_plan = run(client, idp, "set_group_slug", {**GROUP, "slug": "neu"})
        logo_plan = run(client, idp, "delete_group_logo", GROUP)
        font_plan = run(client, idp, "delete_group_heading_font", GROUP)
        assert db_session.get(type(group), group.id).slug == "beispielstadt"
        slug = run(client, idp, "set_group_slug", {**GROUP, "slug": "neu", "dry_run": False})
        logo = run(client, idp, "delete_group_logo", {"group": "neu", "dry_run": False})
        font = run(client, idp, "delete_group_heading_font", {"group": "neu", "dry_run": False})
    assert slug_plan["would_set_slug"] == "neu" and slug_plan["written"] is False
    assert logo_plan["written"] is False and font_plan["written"] is False
    assert slug["settings"]["slug"] == "neu"
    assert logo["written"] is True and font["written"] is True


def test_group_settings_tools_refuse_a_plain_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``gruppe.verwalten`` gets 403 for reading and for every dry run."""
    member(db_session, make_group(db_session, "beispielstadt"))
    with mcp_client(app, settings, db_session, idp) as client:
        results = [
            call_tool(client, token(idp), name, {**GROUP, **extra})
            for name, extra in [
                ("get_group_settings", {}),
                ("update_group_settings", {"name": "X"}),
                ("set_group_slug", {"slug": "x"}),
                ("set_group_modules", {"modules": []}),
                ("delete_group_logo", {}),
                ("delete_group_heading_font", {}),
            ]
        ]
    assert all("403" in error_text(result) for result in results)


@pytest.mark.parametrize(
    ("status", "detail", "wanted"),
    [
        # The code of the status alone is left out, the number says the same
        (404, {"code": "not_found", "message": "Fehlt.", "errors": []}, "Fehlt."),
        (
            409,
            {"code": "quota_exceeded", "message": "Voll.", "errors": [], "limit": 5, "used": 5},
            'Voll. {"code": "quota_exceeded", "limit": 5, "used": 5}',
        ),
        # A single refused field does not repeat the text
        (
            422,
            {
                "code": "invalid",
                "message": "Name fehlt.",
                "errors": [{"field": "name", "message": "Name fehlt."}],
            },
            'Name fehlt. {"errors": ["name"]}',
        ),
        (502, "a proxy in between", "Bad Gateway"),
    ],
)
def test_the_refusal_names_text_and_what_belongs_to_the_code(
    status: int, detail: object, wanted: str
) -> None:
    """The assistant reads the message, the refused fields and the further keys (#1111)."""
    answer = ApiAnswer(status, {"detail": detail}, "application/json", 1)
    with pytest.raises(ToolError) as refused:
        unpack(answer)
    assert str(refused.value) == f"Tutti antwortet {status}: {wanted}"
