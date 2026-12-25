# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared parts of the bookkeeping tools of the MCP server (#693, #694).

The tools name objects of the books by what a person knows them by: a ledger account by its number,
a cost center by its code, a money account, an account group and a fiscal year by the name, an
entry by its number. ``BookLookup`` turns that into the rows of the API, so all of these tools find
things the same way.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context
from pydantic import Field

from tutti.mcp_server.inventory_common import is_uuid, not_found, refuse
from tutti.mcp_server.organisation_tools import CallApi
from tutti.mcp_server.people import fold

BASE = "/accounting"
ENTRIES = f"{BASE}/entries"
AUDITS = f"{BASE}/audits"
SETUP = f"{BASE}/setup"
LEDGERS = f"{SETUP}/ledger-accounts"
MONEY = f"{SETUP}/money-accounts"
CENTERS = f"{SETUP}/cost-centers"
LEDGER_GROUPS = f"{SETUP}/ledger-groups"
BUDGET_LINES = f"{SETUP}/budget-lines"
REPORTS = f"{BASE}/reports"
YEARS = f"{SETUP}/fiscal-years"

LedgerArg = Annotated[str, Field(description="Number of the ledger account or its UUID")]
LedgerGroupArg = Annotated[str, Field(description="Name of the account group or its UUID")]
MoneyArg = Annotated[str, Field(description="Name of the money account or its UUID")]
CenterArg = Annotated[str, Field(description="Code of the cost center or its UUID")]
EntryArg = Annotated[str, Field(description="Number of the entry (2027-0042) or its UUID")]
YearArg = Annotated[str, Field(description="Name of the fiscal year (2027, 2027-28) or its UUID")]


class BookLookup:
    """Finds rows of the setup of the books for the arguments of a tool."""

    def __init__(self, call: CallApi) -> None:
        """Keeps the way to the API.

        :param call: Sends one request to the API of a group as the member of the tool call.
        """
        self.call = call

    async def find(
        self, ctx: Context, group: str | None, path: str, field: str, wanted: str, what: str
    ) -> dict[str, Any]:
        """Finds one row of a list by UUID or by the field people know it by.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param path: Path of the list below the group.
        :param field: Field compared, e.g. ``number``.
        :param wanted: What the assistant passed.
        :param what: Name of the kind with article, for the refusal.
        :return: The row of the API.
        :raises ToolError: 404 for nothing, 409 when several fit.
        """
        return self.pick(await self.call(ctx, group, "GET", path), "id", field, wanted, what)

    @staticmethod
    def pick(
        rows: list[dict[str, Any]], key: str, field: str, wanted: str, what: str
    ) -> dict[str, Any]:
        """Finds one of the rows an answer holds by UUID or by the field people know it by.

        :param rows: Rows of the API.
        :param key: Field with the UUID.
        :param field: Field compared, e.g. ``number``.
        :param wanted: What the assistant passed.
        :param what: Name of the kind with article, for the refusal.
        :return: The row.
        :raises ToolError: 404 for nothing, 409 when several fit.
        """
        text = wanted.strip()
        if is_uuid(text):
            found = [row for row in rows if row[key] == str(uuid.UUID(text))]
        else:
            found = [row for row in rows if fold(row[field]) == fold(text)]
        if not found:
            raise not_found(f"{what} „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ gibt es mehrmals, gib die UUID an.")
        return found[0]

    async def ledger(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a ledger account by number, see ``find``."""
        return await self.find(ctx, group, LEDGERS, "number", wanted, "Das Sachkonto")

    async def money(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a money account by name, see ``find``."""
        return await self.find(ctx, group, MONEY, "name", wanted, "Das Geldkonto")

    async def center(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a cost center by code, see ``find``."""
        return await self.find(ctx, group, CENTERS, "code", wanted, "Die Kostenstelle")

    async def ledger_group(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds an account group by name, see ``find``."""
        return await self.find(ctx, group, LEDGER_GROUPS, "name", wanted, "Die Kontengruppe")

    async def fiscal_year(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a fiscal year by name, see ``find``."""
        return await self.find(ctx, group, YEARS, "name", wanted, "Das Geschäftsjahr")

    async def entry(self, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds an entry by UUID or number.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: What the assistant passed.
        :return: The entry of the API.
        :raises ToolError: 404 for an entry that does not exist.
        """
        text = wanted.strip()
        if is_uuid(text):
            return await self.call(ctx, group, "GET", f"{ENTRIES}/{uuid.UUID(text)}")
        page = await self.call(ctx, group, "GET", ENTRIES, {"q": text, "per_page": 200})
        found = [row for row in page["items"] if text and row["number"] == text]
        if not found:
            raise not_found(f"Die Buchung „{wanted}“")
        return found[0]
