# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for what is locked in the books and the audit log (#695).

Whoever may read the books (``buchhaltung.lesen``) sees how far they are locked, what stands in the
way, the audit log, and may start the check that nobody changed them. Locking, closing a fiscal year
and deleting an expired one cannot be undone and stay with a person in Tutti: the API refuses them
for an assistant with 403. Taking an entry back is in ``accounting_entry_tools.py``.

Every tool goes through the API of the group (``call`` of ``tools.py``). As in ``tools.py`` the
docstring of each tool is its description for the assistant and has no ``:param`` lines.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import BASE, BookLookup, YearArg
from tutti.mcp_server.organisation_tools import READ, CallApi, GroupArg


def register_accounting_lock_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of locking and audit log on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    @server.tool(annotations=READ)
    async def get_accounting_locking(ctx: Context, group: GroupArg = None) -> Any:
        """Read up to which day the books are locked (festgeschrieben), the open months with their
        drafts, which fiscal years are closed and how long they have to be kept, and what the last
        check found (needs buchhaltung.lesen). Only a person locks a month or closes a year, on the
        page Festschreiben."""
        return await call(ctx, group, "GET", f"{BASE}/locking")

    @server.tool(annotations=READ)
    async def list_accounting_audit_log(
        ctx: Context,
        object_id: Annotated[
            uuid.UUID | None, Field(description="UUID of an entry, receipt or fiscal year")
        ] = None,
        page: Annotated[int, Field(ge=1, le=100000)] = 1,
        group: GroupArg = None,
    ) -> Any:
        """Read the audit log of the books, the newest row first (needs buchhaltung.lesen): who
        booked, changed, reversed, locked or closed what. Nobody can change it. The history of
        an entry with its notes is in list_history_events."""
        params: dict[str, Any] = {"page": page}
        if object_id:
            params["object_id"] = str(object_id)
        return await call(ctx, group, "GET", f"{BASE}/audit-log", params)

    @server.tool(annotations=READ)
    async def check_accounting_integrity(
        ctx: Context,
        fiscal_year_name: Annotated[
            YearArg | None, Field(description="Also compare the receipt files of this year")
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """Check that nobody changed the audit log and the locked entries (needs
        buchhaltung.lesen); Tutti also does it every night. Changes nothing in the books, at most
        ten checks in ten minutes. ok=false means somebody has to look at it: tell the member."""
        body: dict[str, Any] = {}
        if fiscal_year_name:
            year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
            body["fiscal_year_id"] = year["id"]
        return await call(ctx, group, "POST", f"{BASE}/integrity", body=body)
