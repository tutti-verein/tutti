# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the module "Buchhaltung" (#691).

Whether the module is on in a group, the figures of the start page and the search. The setup is in
``accounting_setup_tools.py``, entries and receipts are in ``accounting_entry_tools.py``, the
locking is in ``accounting_lock_tools.py``. Every tool goes through the API of the group (``call``
of ``tools.py``), so the rights of the member apply: 403 without ``buchhaltung.lesen`` and a clear
message when the module is off. Locking and moving the module to another
group stay with a person in Tutti.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import BASE
from tutti.mcp_server.organisation_tools import READ, CallApi, GroupArg


def register_accounting_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the bookkeeping on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def get_accounting_info(ctx: Context, group: GroupArg = None) -> Any:
        """Check whether a group leads the bookkeeping (Buchhaltung) of the club and the member may
        read it (needs buchhaltung.lesen); answers 404 when the module is off. The books belong to
        the club and exactly one of its groups leads them: list_accounts names that group to an
        owner of the account."""
        return await call(ctx, group, "GET", BASE)

    @server.tool(annotations=READ)
    async def get_accounting_overview(ctx: Context, group: GroupArg = None) -> Any:
        """Read the figures of the start page of the bookkeeping (needs buchhaltung.lesen): balance
        of every money account up to today (upcoming is what is booked for later days already),
        income and expenses of the current fiscal year, what is left of the budget and up to the
        limit of the commercial business, and in tasks what waits, each with its count and the page
        that lists it: questions of the auditors, expense claims, proposals, bank transactions,
        receipts without an entry, drafts, entries without a receipt, months to be locked."""
        return await call(ctx, group, "GET", f"{BASE}/overview")

    @server.tool(annotations=READ)
    async def search_accounting(
        ctx: Context,
        search: Annotated[
            str,
            Field(
                min_length=1,
                max_length=100,
                description="Text, name, number of an entry, invoice or donation receipt, or an "
                "amount; ~50 also finds amounts nearby",
            ),
        ],
        limit: Annotated[int, Field(ge=1, le=50, description="Hits of each kind")] = 10,
        group: GroupArg = None,
    ) -> Any:
        """Search the entries, receipts and donations of all years at once (needs
        buchhaltung.lesen), the newest of each kind first with their total. More of a kind are in
        list_accounting_entries, list_accounting_documents and list_accounting_donations with the
        same search."""
        params = {"q": search, "limit": limit}
        return await call(ctx, group, "GET", f"{BASE}/search", params)
