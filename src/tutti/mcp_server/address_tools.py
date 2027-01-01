# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the address book of a group (#1435).

The address book belongs to no module: the letters of the committee and the bookkeeping share it.
The tools are registered without a module and so are always offered. Every tool goes through the
API of the group (``call`` of ``tools.py``), so the rights of the member apply: a right of any
module that uses the address book (``ModuleSpec.address_book``). Tools that change data run as a
dry run unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.address_book.api import AddressInput, AddressPatch
from tutti.address_book.service import MAX_NAME
from tutti.mcp_server.committee_setup_tools import named, pick, planned
from tutti.mcp_server.inventory_common import DELETE, done, dump, listed
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all

BASE = "/addresses"

# Refuses a dry run when the member may not write in the address book
RequireAddresses = Callable[[Context, str | None], Awaitable[None]]

AddressIdArg = Annotated[uuid.UUID, Field(description="UUID of the entry (see list_addresses)")]


def register_address_tools(server: MCPServer, call: CallApi, require: RequireAddresses) -> None:
    """Registers the tools of the address book on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member may not write in the address book, so a dry run
        is refused like the real call.
    """

    async def address_of(ctx: Context, group: str | None, address_id: uuid.UUID) -> Any:
        """Finds an entry of the address book.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param address_id: The entry.
        :return: The entry of the API.
        :raises ToolError: 404 when the group has no such entry.
        """
        rows = await read_all(lambda page: call(ctx, group, "GET", BASE, page))
        return pick(rows, address_id, "Den Eintrag im Adressbuch")

    @server.tool(annotations=READ)
    async def list_addresses(
        ctx: Context,
        group: GroupArg = None,
        q: Annotated[
            str, Field(max_length=MAX_NAME, description="Text in name, person, address or email")
        ] = "",
    ) -> dict[str, Any]:
        """List the address book (Adressbuch) of the group: other clubs and companies its letters
        and invoices go to, by name. It is separate from the contacts of the organisation
        (list_contacts). Needs ausschuss.lesen or buchhaltung.buchen."""
        rows = await read_all(
            lambda page: call(ctx, group, "GET", BASE, page), {"q": q} if q else None
        )
        return listed("addresses", rows)

    @server.tool(annotations=WRITE)
    async def create_address(
        ctx: Context, data: AddressInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a club or company to the address book (needs ausschuss.schreiben or
        buchhaltung.buchen). With dry_run=true (default) it only shows the entry."""
        await require(ctx, group)
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(address=await call(ctx, group, "POST", BASE, None, body))

    @server.tool(annotations=WRITE)
    async def update_address(
        ctx: Context,
        address_id: AddressIdArg,
        data: AddressPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an entry of the address book; only the fields sent change (needs
        ausschuss.schreiben or buchhaltung.buchen). Drafts of letters to it follow, sent letters
        stay as they were. With dry_run=true (default) it shows the entry as it is and the
        changes."""
        await require(ctx, group)
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        if dry_run:
            current = await address_of(ctx, group, address_id)
            return planned(address=current, would_change=body)
        return done(address=await call(ctx, group, "PATCH", f"{BASE}/{address_id}", None, body))

    @server.tool(annotations=DELETE)
    async def delete_address(
        ctx: Context, address_id: AddressIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an entry of the address book; letters keep the address they were given (needs
        ausschuss.schreiben or buchhaltung.buchen). With dry_run=true (default) it only names the
        entry."""
        await require(ctx, group)
        current = await address_of(ctx, group, address_id)
        if dry_run:
            return planned(would_delete=named(current))
        await call(ctx, group, "DELETE", f"{BASE}/{address_id}")
        return done(deleted=named(current))
