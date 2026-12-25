# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the export of a single module of a group (#924).

Three tools do what *Administration → Export* does on the web: list the parts of the group the
member may export, list the exports of one part with their status, and start one. The ZIP itself is
a binary download and has no tool; the member fetches it in the app under *Verwaltung → Export*.

The tools go through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: the setup and the read right of the module, 404 for a module the group has switched off.
Starting runs as a dry run unless the assistant passes ``dry_run=false``; the dry run checks the
right and whether an export of that part runs already (409 on the real start).

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import (
    done,
    listed,
    plan,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all

PartArg = Annotated[
    str,
    Field(
        description="Part to export: a module key (noten, inventar, organisation, ausschuss, "
        "import) or allgemein for the core data; list_export_parts names what the member may use"
    ),
]


def register_export_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the module export on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_export_parts(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the parts of the group the member may export on their own (the core data and the
        modules whose setup and read right the member holds). Empty for a plain member."""
        return listed("parts", await call(ctx, group, "GET", "/export"))

    @server.tool(annotations=READ)
    async def list_module_exports(
        ctx: Context, part: PartArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the exports of one part, newest first, with status, size and until when the file
        can be downloaded. The ZIP is fetched in the app (Verwaltung → Export), not by a tool."""
        return listed(
            "exports", await read_all(lambda page: call(ctx, group, "GET", f"/export/{part}", page))
        )

    @server.tool(annotations=WRITE)
    async def start_module_export(
        ctx: Context, part: PartArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Start the export of one part in the background; the status shows in
        list_module_exports. One export per part runs at a time (409 while one does). The archive
        holds only what the member may read."""
        existing = await read_all(lambda page: call(ctx, group, "GET", f"/export/{part}", page))
        running = [item for item in existing if item["status"] in ("queued", "running")]
        if dry_run:
            if running:
                raise ToolError("Tutti antwortet 409: Für dieses Modul läuft schon ein Export.")
            return plan(would_start_export=part)
        return done(export=await call(ctx, group, "POST", f"/export/{part}"))
