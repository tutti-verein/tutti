# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the lists a club makes for itself (#1439).

List them, open one with the people of today, make, change, copy and delete them. A list is named
by its UUID or its name. Opening needs ``mitglieder.lesen``, everything else
``mitglieder.bearbeiten``. Every tool goes through the API of the group (``call`` of ``tools.py``),
so consents, sharing levels and the visibility of custom fields apply, and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. The ready lists (addresses,
birthdays, …) are in ``register_overview_tools.py``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.modules.mitglieder.own_lists_api import OwnListIn, OwnListPatch

OWN_LISTS = "/register/own-lists"
ListArg = Annotated[
    str,
    Field(
        description="UUID of the list, or its name as list_register_own_lists shows it",
    ),
]


def resolve(rows: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Picks a list by UUID or by name.

    The name as it is written comes first, then the one that is the same without case and accents.

    :param rows: The ``OwnListOut`` rows of the club.
    :param wanted: UUID or name from the assistant.
    :return: The row.
    :raises ToolError: 404 when nothing matches, or when several names do.
    """
    text = wanted.strip()
    if is_uuid(text):
        found = [row for row in rows if row["id"] == str(uuid.UUID(text))]
    else:
        found = [row for row in rows if row["name"] == text] or [
            row for row in rows if fold(row["name"]) == fold(text)
        ]
    if not found:
        raise not_found(f"Die Liste „{wanted}“")
    if len(found) > 1:
        names = ", ".join(f"„{row['name']}“" for row in found)
        raise ToolError(f"Mehrere Listen passen zu „{wanted}“: {names}. Nimm den genauen Namen.")
    return found[0]


def register_register_own_list_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the lists of the club on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def find(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Reads the lists and picks one.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name.
        :return: The ``OwnListOut`` row.
        """
        return resolve(await call(ctx, group, "GET", OWN_LISTS), wanted)

    @server.tool(annotations=READ)
    async def list_register_own_lists(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the lists the club made for itself in the member records (needs
        mitglieder.lesen): name, description, columns, filters, order and grouping of each, never
        the people. missing names what a list refers to and the member does not get (deleted or not
        theirs to see); with shows_nobody a filter is concerned and the list stays empty until
        somebody changes it. Open one with get_register_own_list."""
        rows = await call(ctx, group, "GET", OWN_LISTS)
        return {"count": len(rows), "lists": rows}

    @server.tool(annotations=READ)
    async def get_register_own_list(
        ctx: Context, name: ListArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """Open a list the club made for itself with the people of today (needs
        mitglieder.lesen): its settings and the table as text, up to 1000 people. Contacts appear
        only when they are shared with the club or the association, date of birth and age only
        with the consent "Geburtstag in Listen". With a grouping the groups follow each other in
        rows, each as long as its count. CSV and PDF are downloads and not available through the
        assistant."""
        found = await find(ctx, group, name)
        table = await call(ctx, group, "GET", f"{OWN_LISTS}/{found['id']}/table")
        return {"list": found, "table": table}

    @server.tool(annotations=WRITE)
    async def create_register_own_list(
        ctx: Context, data: OwnListIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Make a list of the club (needs mitglieder.bearbeiten): name, columns from left to
        right and the filters; only this choice is stored, never people. A column of the kind
        field needs field_id (list_register_fields), one of the kind blank a label and stays empty
        to be filled in on paper, for example "Unterschrift". Status, area and function are ids
        from list_register_values. Bank data and memos cannot be columns. 409 for a name that
        exists. With dry_run=true (default) it only shows what would be created."""
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            rows = await call(ctx, group, "GET", OWN_LISTS)
            same = [row["name"] for row in rows if fold(row["name"]) == fold(data.name)]
            return plan(would_create=body, same_name_exists=same)
        return done(list=await call(ctx, group, "POST", OWN_LISTS, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_own_list(
        ctx: Context,
        name: ListArg,
        data: OwnListPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a list of the club (needs mitglieder.bearbeiten). What is left out stays, null
        takes a filter away; columns replaces all columns. With dry_run=true (default) it only
        names the list and the change."""
        found = await find(ctx, group, name)
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            return plan(list=found, would_change=body)
        return done(list=await call(ctx, group, "PATCH", f"{OWN_LISTS}/{found['id']}", body=body))

    @server.tool(annotations=WRITE)
    async def copy_register_own_list(
        ctx: Context, name: ListArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Copy a list of the club as "Kopie von …" to change it into another one (needs
        mitglieder.bearbeiten). With dry_run=true (default) it only names the list."""
        found = await find(ctx, group, name)
        if dry_run:
            return plan(would_copy=found)
        return done(list=await call(ctx, group, "POST", f"{OWN_LISTS}/{found['id']}/copy"))

    @server.tool(annotations=DELETE)
    async def delete_register_own_list(
        ctx: Context, name: ListArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a list of the club for good (needs mitglieder.bearbeiten); the people in it
        stay. With dry_run=true (default) it only names the list."""
        found = await find(ctx, group, name)
        shown = {key: found[key] for key in ("id", "name", "description")}
        if dry_run:
            return plan(would_delete=shown)
        await call(ctx, group, "DELETE", f"{OWN_LISTS}/{found['id']}")
        return done(deleted=shown)
