# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the reports of a fiscal year (#703).

The report for the general assembly (Kassenbericht) and income and expenses by tax area (EÜR) with
the limit of the taxation. Both only read and need ``buchhaltung.lesen``; the files of them are
downloads of the web app. The budget report is in ``accounting_budget_tools.py``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import REPORTS, BookLookup
from tutti.mcp_server.organisation_tools import READ, CallApi, GroupArg

YearOption = Annotated[
    str | None, Field(description="Name or UUID of the fiscal year, else the current one")
]


def register_accounting_report_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the reports on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    lookup = BookLookup(call)

    async def report(ctx: Context, group: str | None, name: str, year: str | None) -> Any:
        """Reads a report.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param name: Last part of its path.
        :param year: Name or UUID of the fiscal year, ``None`` for the current one.
        :return: The answer of the API.
        :raises ToolError: 404 or 409 of the lookup and the errors of the API.
        """
        params: dict[str, Any] = {}
        if year is not None:
            params["fiscal_year_id"] = (await lookup.fiscal_year(ctx, group, year))["id"]
        return await call(ctx, group, "GET", f"{REPORTS}/{name}", params)

    @server.tool(annotations=READ)
    async def get_accounting_annual_report(
        ctx: Context, fiscal_year_name: YearOption = None, group: GroupArg = None
    ) -> Any:
        """Read the report for the general assembly (Kassenbericht) of a fiscal year (needs
        buchhaltung.lesen): balances of the money accounts at start and end, income and expenses by
        account group beside the year before (previous), and the cost centers. Drafts do not count.
        provisional is true until the year is closed; say so when you quote the figures."""
        return await report(ctx, group, "annual", fiscal_year_name)

    @server.tool(annotations=READ)
    async def get_accounting_sphere_report(
        ctx: Context, fiscal_year_name: YearOption = None, group: GroupArg = None
    ) -> Any:
        """Read income and expenses of a fiscal year by tax area (EÜR nach Bereichen, needs
        buchhaltung.lesen), gross, and for a nonprofit club how close the commercial business is to
        the limit of § 64 Abs. 3 AO (commercial_limit). It is a hint, no tax assessment: leave the
        judgement to the tax adviser."""
        return await report(ctx, group, "spheres", fiscal_year_name)
