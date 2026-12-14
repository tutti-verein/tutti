# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the core of Tutti: accounts, members and roles, the overview, own
tasks, the calendar link, the order of the modules and the usage (#865).

All tools go through the API (``call`` for routes of a group, ``call_user`` for the routes of the
member outside any group), so the rights of the member apply and the history names the member.

Decision of 14.12.2026: roles and rights of users are read only through MCP. The tools list the
roles, the members with their roles, the permissions and the log of changes. Creating, changing and
deleting roles and setting the roles of a member are refused by the API for every call through this
server (``refuse_assistant``), so a person does that in Tutti. The secret calendar link is not
handed to an assistant either: it stays a credential of the member (``POST /me/calendar``).

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.modules import MODULES

# Sends one request to a route of the member outside any group (``ctx, method, path, body``)
CallUser = Callable[..., Awaitable[Any]]

AccountArg = Annotated[
    str,
    Field(description="UUID of the account, or its name as list_accounts shows it (ignoring case)"),
]


def find_account(accounts: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Finds an account by id or by name.

    :param accounts: The accounts of the member (``AccountOut`` of the API).
    :param wanted: UUID or name, as the assistant passes it.
    :return: The account.
    :raises ToolError: When none matches; the message names the accounts there are.
    """
    text = wanted.strip()
    for item in accounts:
        if item["id"] == text:
            return item
    for item in accounts:
        if fold(item["name"]) == fold(text):
            return item
    names = ", ".join(item["name"] for item in accounts) or "keines"
    raise ToolError(f"Tutti antwortet 404: Das Konto „{wanted}“ gibt es nicht. Vorhanden: {names}.")


def check_module_keys(keys: list[str]) -> None:
    """Checks a module order like the API does, so the dry run reports 422 too.

    :param keys: Module keys, first to last.
    :raises ToolError: For an unknown or repeated key.
    """
    known = {module.key for module in MODULES}
    unknown = [key for key in keys if key not in known]
    if unknown:
        raise ToolError(
            f"Tutti antwortet 422: Unbekanntes Modul in der Reihenfolge: {', '.join(unknown)}."
        )
    if len(set(keys)) != len(keys):
        raise ToolError("Tutti antwortet 422: Ein Modul steht mehrfach in der Reihenfolge.")


def compact_member(member: dict[str, Any], roles: dict[str, str]) -> dict[str, Any]:
    """Shortens a member of the API and names their roles.

    :param member: A member (``MemberOut``).
    :param roles: Role names by role id.
    :return: Membership id, name, e-mail and the roles as ids and names.
    """
    return {
        "membership_id": member["id"],
        "name": member["display_name"],
        "email": member["email"],
        "role_ids": member["role_ids"],
        "roles": [roles.get(role_id, role_id) for role_id in member["role_ids"]],
    }


def register_core_tools(server: MCPServer, call: CallApi, call_user: CallUser) -> None:
    """Registers the tools of the core areas on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param call_user: Sends one request to a route of the member outside any group.
    """

    async def account_of(ctx: Context, account: str) -> dict[str, Any]:
        """Loads the account a tool names from the accounts of the member.

        :param ctx: Context of the tool call.
        :param account: UUID or name.
        :return: The account.
        :raises ToolError: 404 like the API for an account the member does not own.
        """
        return find_account(await call_user(ctx, "GET", "/accounts"), account)

    # --- Accounts ---------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounts(ctx: Context) -> dict[str, Any]:
        """List the accounts the signed-in member owns, each with its groups and the counters
        against its limits (storage, members, groups, import pages). Only owners see an
        account; a member without one gets an empty list."""
        accounts = await call_user(ctx, "GET", "/accounts")
        return {"count": len(accounts), "accounts": accounts}

    @server.tool(annotations=READ)
    async def get_account_stats(ctx: Context, account: AccountArg) -> Any:
        """Get the statistics of all groups of an account and the history of its counters
        against the limits over the last 90 days (owners only)."""
        found = await account_of(ctx, account)
        return await call_user(ctx, "GET", f"/accounts/{found['id']}/stats")

    @server.tool(annotations=READ)
    async def list_account_exports(ctx: Context, account: AccountArg) -> dict[str, Any]:
        """List the exports of an account, newest first, with state (queued, running, done,
        failed), size and until when the file can be downloaded. The file itself is not
        transferred through this server; the owner downloads it in Tutti."""
        found = await account_of(ctx, account)
        exports = await call_user(ctx, "GET", f"/accounts/{found['id']}/exports")
        return {"account": found["name"], "count": len(exports), "exports": exports}

    @server.tool(annotations=WRITE)
    async def start_account_export(
        ctx: Context, account: AccountArg, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Start the export of all data of an account in the background (owners only). It runs
        for a while: poll list_account_exports. The ZIP file cannot be downloaded through this
        server, the owner does that in Tutti. Refused with 409 while an export is running."""
        found = await account_of(ctx, account)
        base = f"/accounts/{found['id']}/exports"
        if dry_run:
            exports = await call_user(ctx, "GET", base)
            running = [item for item in exports if item["state"] in ("queued", "running")]
            if running:
                raise ToolError(
                    "Tutti antwortet 409: Für dieses Konto läuft schon ein Export "
                    f"({running[0]['state']})."
                )
            return {"dry_run": True, "written": False, "would_start_export_of": found["name"]}
        export = await call_user(ctx, "POST", base)
        return {"dry_run": False, "written": True, "export": export}

    # --- Own calendar link and avatar -------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_my_calendar(ctx: Context) -> Any:
        """Tell whether the member has a calendar subscription link (never the link itself) and
        which kinds of entries the calendar shows, with the kinds one can choose. 404 while
        calendar links are switched off on this installation."""
        return await call_user(ctx, "GET", "/me/calendar")

    @server.tool(annotations=WRITE)
    async def set_calendar_kinds(
        ctx: Context,
        kinds: Annotated[
            list[str],
            Field(
                description="Keys of the kinds the calendar shows (see get_my_calendar), "
                "empty for none"
            ),
        ],
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Choose what the calendar link of the member shows; the link stays the same. Needs an
        existing link (404 otherwise; the member makes it in Tutti, the secret link is never
        handed to an assistant). Refused with 422 for a kind that is not offered."""
        if dry_run:
            state = await call_user(ctx, "GET", "/me/calendar")
            if not state["exists"]:
                raise ToolError("Tutti antwortet 404: Es gibt noch keinen Kalender-Link.")
            offered = {kind["key"] for kind in state["kinds"]}
            unknown = [key for key in kinds if key not in offered]
            if unknown:
                raise ToolError(
                    f"Tutti antwortet 422: Diese Auswahl gibt es nicht: {', '.join(unknown)}."
                )
            return {
                "dry_run": True,
                "written": False,
                "would_show": kinds,
                "now_shown": [kind["key"] for kind in state["kinds"] if kind["selected"]],
            }
        state = await call_user(ctx, "PUT", "/me/calendar/kinds", {"kinds": kinds})
        return {"dry_run": False, "written": True, "calendar": state}

    @server.tool(annotations=WRITE)
    async def delete_my_calendar(ctx: Context, dry_run: DryRunArg = True) -> dict[str, Any]:
        """Delete the calendar subscription link of the member and the choice of kinds. Calendars
        that use the link stop updating; a new link is made in Tutti."""
        if dry_run:
            state = await call_user(ctx, "GET", "/me/calendar")
            return {"dry_run": True, "written": False, "would_delete_link": state["exists"]}
        await call_user(ctx, "DELETE", "/me/calendar")
        return {"dry_run": False, "written": True, "deleted": True}

    @server.tool(annotations=WRITE)
    async def delete_my_avatar(ctx: Context, dry_run: DryRunArg = True) -> dict[str, Any]:
        """Remove the own uploaded profile picture of the member (404 when there is none). A new
        picture is uploaded in Tutti, not through this server."""
        if dry_run:
            # The picture answers 404 like the real call does when there is none
            await call_user(ctx, "GET", "/me/avatar")
            return {"dry_run": True, "written": False, "would_delete": "the avatar of the member"}
        await call_user(ctx, "DELETE", "/me/avatar")
        return {"dry_run": False, "written": True, "deleted": True}

    # --- Members and roles, read only -------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_members(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the members of a group by name, each with the roles they hold (names and ids)
        and the membership id. Needs the right to manage roles (owners). Read only: roles and
        rights are changed by a person in Tutti, never through this server."""
        members = await call(ctx, group, "GET", "/members")
        roles = {item["id"]: item["name"] for item in await call(ctx, group, "GET", "/roles")}
        return {
            "count": len(members),
            "members": [compact_member(member, roles) for member in members],
        }

    @server.tool(annotations=READ)
    async def list_roles(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the roles of a group, standard roles first, with their permissions and the
        number of members holding each (owners). Read only: creating, changing and deleting
        roles is refused for an assistant, a person does that in Tutti."""
        roles = await call(ctx, group, "GET", "/roles")
        return {"count": len(roles), "roles": roles}

    @server.tool(annotations=READ)
    async def list_permissions(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the permissions a role of a group can grant (core and the switched-on modules),
        each with its key (e.g. noten.schreiben), a short description and its module (owners)."""
        permissions = await call(ctx, group, "GET", "/permissions")
        return {"count": len(permissions), "permissions": permissions}

    @server.tool(annotations=READ)
    async def list_role_log(
        ctx: Context,
        group: GroupArg = None,
        limit: Annotated[int, Field(ge=1, le=500, description="Number of entries")] = 100,
    ) -> dict[str, Any]:
        """List the latest changes of roles and role assignments of a group, newest first: who
        changed what and when (owners)."""
        entries = await call(ctx, group, "GET", "/roles/log", {"limit": limit})
        return {"count": len(entries), "entries": entries}

    # --- Overview and own tasks -------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_overview(
        ctx: Context,
        group: GroupArg = None,
        include_hidden: Annotated[
            bool, Field(description="Also list the tiles the member hid, marked hidden: true")
        ] = False,
    ) -> dict[str, Any]:
        """Get the start page of a group as the member sees it: areas with the tiles the member
        may open (only modules the group has on), in the member's own order."""
        areas = await call(ctx, group, "GET", "/overview", {"include_hidden": include_hidden})
        return {"count": len(areas), "areas": areas}

    @server.tool(annotations=WRITE)
    async def set_overview_preferences(
        ctx: Context,
        tiles: Annotated[
            dict[str, list[str]],
            Field(
                description="Tile keys in the wanted order by area key (see get_overview); "
                "tiles not named follow behind their default predecessor"
            ),
        ],
        hidden: Annotated[
            list[str], Field(description="Keys of the tiles to hide; empty shows everything")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the member's own layout of the start page of a group as a whole: order and
        hidden tiles. It replaces the stored layout of this member in this group and changes no
        rights; reset_overview_preferences returns to the default."""
        if dry_run:
            areas = await call(ctx, group, "GET", "/overview", {"include_hidden": True})
            known = {tile["key"] for area in areas for tile in area["tiles"]}
            unknown = sorted({key for keys in tiles.values() for key in keys} - known)
            return {
                "dry_run": True,
                "written": False,
                "would_set": {"tiles": tiles, "hidden": hidden},
                "keys_unknown_now_but_kept": unknown,
            }
        areas = await call(
            ctx, group, "PUT", "/overview/preferences", body={"tiles": tiles, "hidden": hidden}
        )
        return {"dry_run": False, "written": True, "areas": areas}

    @server.tool(annotations=WRITE)
    async def reset_overview_preferences(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Return the member's start page of a group to the default: standard order, nothing
        hidden. Deletes the stored layout of this member in this group."""
        if dry_run:
            # Same access as the real call: a read of the overview answers 404 without membership
            await call(ctx, group, "GET", "/overview")
            return {"dry_run": True, "written": False, "would_reset": "overview layout"}
        areas = await call(ctx, group, "DELETE", "/overview/preferences")
        return {"dry_run": False, "written": True, "areas": areas}

    @server.tool(annotations=READ)
    async def list_my_tasks(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the open tasks of the signed-in member across all modules of a group (projects
        of the organisation, tasks from committee meetings), sorted by due day, with module,
        title, due day, status and whether it is overdue. 404 when no module gives the member
        tasks."""
        answer = await call(ctx, group, "GET", "/mine/tasks")
        tasks = answer["tasks"]
        return {"count": len(tasks), "tasks": tasks}

    # --- Modules and usage ------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def set_module_order(
        ctx: Context,
        modules: Annotated[
            list[str],
            Field(
                max_length=50,
                description="Module keys, first to last (see list_groups for the keys); "
                "modules left out follow in the default order",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the order of the modules of a group in the menu and on the start page (needs
        gruppe.verwalten). Refused with 422 for an unknown or repeated key.
        reset_module_order returns to the default."""
        if dry_run:
            await call(ctx, group, "GET", "/usage")  # same right as the change: 403 without it
            check_module_keys(modules)
            return {"dry_run": True, "written": False, "would_set_order": modules}
        answer = await call(ctx, group, "PUT", "/modules/order", body={"modules": modules})
        return {"dry_run": False, "written": True, "modules": answer["modules"]}

    @server.tool(annotations=WRITE)
    async def reset_module_order(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Return the order of the modules of a group to the default (needs gruppe.verwalten)."""
        if dry_run:
            await call(ctx, group, "GET", "/usage")  # same right as the change: 403 without it
            return {"dry_run": True, "written": False, "would_reset": "module order"}
        answer = await call(ctx, group, "DELETE", "/modules/order")
        return {"dry_run": False, "written": True, "modules": answer["modules"]}

    @server.tool(annotations=READ)
    async def get_usage(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """Get the counters of the account of a group against its limits: storage, members,
        groups, import pages, each with used, limit, percent and level (needs
        gruppe.verwalten). The whole account counts, not only this group."""
        usage = await call(ctx, group, "GET", "/usage")
        return {"count": len(usage), "usage": usage}
