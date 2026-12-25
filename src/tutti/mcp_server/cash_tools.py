# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the cash registers of an event (#698).

Setting up registers needs ``organisation.kasse``; whoever is responsible for a register or counted
it may record counts, expenses and the split. Two people confirm the figures in Tutti itself and a
person opens a closed register again there (#1078), so there is no tool for either, and receipts are
uploaded there.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. A change is sent with the version of
the register that was read for it, so a count somebody entered meanwhile is not overwritten. As in
``tools.py`` the docstring of each tool is its description for the assistant and has no ``:param``
lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from decimal import Decimal
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.edit_common import Require
from tutti.mcp_server.inventory_common import DELETE, done, dump, listed, plan, refuse
from tutti.mcp_server.organisation_tools import BASE, READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.cash_api import CashCountInput, CashLineInput, CashPersonInput
from tutti.parts import short_number

REGISTERS = f"{BASE}/cash-registers"

RegisterArg = Annotated[uuid.UUID, Field(description="UUID from list_cash_registers")]
PeopleArg = Annotated[
    list[CashPersonInput] | None,
    Field(
        max_length=cash.MAX_PEOPLE,
        description="Who is responsible, by membership_id or name; replaces the people there",
    ),
]


def compact(register: dict[str, Any]) -> dict[str, Any]:
    """Shortens a register to what a plan needs to name it.

    :param register: A ``CashRegisterOut``.
    :return: Id, name, project, state and figures.
    """
    keys = ("id", "name", "project_name", "status", "start", "counted", "paid", "income", "missing")
    return {key: register[key] for key in keys}


def register_cash_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of the cash registers on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission.
    """

    async def read(ctx: Context, group: str | None, register: uuid.UUID) -> dict[str, Any]:
        """Reads a register.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param register: Its id.
        :return: The register.
        """
        return await call(ctx, group, "GET", f"{REGISTERS}/{register}")

    async def read_open(ctx: Context, group: str | None, register: uuid.UUID) -> dict[str, Any]:
        """Reads a register that is to be changed.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param register: Its id.
        :return: The register.
        :raises ToolError: 409 for a closed one, like the API.
        """
        found = await read(ctx, group, register)
        if found["status"] != "open":
            raise refuse(409, "Die Kasse ist abgeschlossen, öffnen geht nur in Tutti.")
        return found

    @server.tool(annotations=READ)
    async def list_cash_registers(
        ctx: Context,
        project_id: Annotated[
            uuid.UUID | None,
            Field(description="UUID of the project; without it the open ones the member works at"),
        ] = None,
        group: GroupArg = None,
    ) -> dict[str, Any]:
        """List the cash registers of an event with float, counts, expenses, income and what is
        missing before two people can confirm them. All of a project with organisation.kasse, else
        those the member is responsible for or counted."""
        path = f"{BASE}/projects/{project_id}/cash-registers" if project_id else REGISTERS
        return listed("cash_registers", await call(ctx, group, "GET", path))

    @server.tool(annotations=READ)
    async def get_cash_register(
        ctx: Context, register: RegisterArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """Read a cash register with every count (pieces by value in cents), expense, kind of
        income and confirmation. Two members confirm it in Tutti itself, not through an
        assistant."""
        return await read(ctx, group, register)

    @server.tool(annotations=READ)
    async def get_cash_register_choices(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the ledger accounts, money accounts, tax areas and tax keys the income of a cash
        register may suggest to the bookkeeping (needs organisation.kasse). Empty when the club
        keeps no books in Tutti."""
        return await call(ctx, group, "GET", f"{BASE}/cash-choices")

    @server.tool(annotations=WRITE)
    async def save_cash_register(
        ctx: Context,
        project_id: Annotated[
            uuid.UUID | None, Field(description="UUID of the project, for a new register")
        ] = None,
        register: Annotated[
            uuid.UUID | None, Field(description="UUID of the register to change instead")
        ] = None,
        name: Annotated[str | None, Field(min_length=1, max_length=cash.MAX_NAME)] = None,
        lines: Annotated[
            list[CashLineInput] | None,
            Field(
                max_length=cash.MAX_LINES,
                description="Kinds of income, e.g. food and drinks with different tax keys; "
                "replaces those there (pass the id of a line to keep it). One with the name of "
                "the register when left out",
            ),
        ] = None,
        people: PeopleArg = None,
        area_id: Annotated[
            uuid.UUID | None, Field(description="Area of the shift plan (see get_shift_plan)")
        ] = None,
        money_account_id: Annotated[
            uuid.UUID | None,
            Field(description="Where the money goes (see get_cash_register_choices)"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a cash register to an event or change an open one (needs organisation.kasse).
        Values left out stay as they are. With dry_run=true (default) it only shows what would be
        saved."""
        await require(ctx, group, CASH)
        if (project_id is None) == (register is None):
            raise refuse(422, "Bitte entweder project_id oder register angeben.")
        body: dict[str, Any] = {}
        if register is not None:
            found = await read_open(ctx, group, register)
            body = {key: found[key] for key in ("name", "area_id", "money_account_id", "version")}
            # The share of a line belongs to the split, saving the register takes no such field
            lines_there = [
                {key: value for key, value in line.items() if key != "share"}
                for line in found["lines"]
            ]
            body |= {"people": found["people"], "lines": lines_there}
        given = {
            "name": name,
            "lines": None if lines is None else [dump(line) for line in lines],
            "people": None if people is None else [dump(person) for person in people],
            "area_id": str(area_id) if area_id else None,
            "money_account_id": str(money_account_id) if money_account_id else None,
        }
        body |= {key: value for key, value in given.items() if value is not None}
        if not body.get("name"):
            raise refuse(422, "Bitte einen Namen angeben.")
        if dry_run:
            return plan(would_save=body)
        if register is not None:
            saved = await call(ctx, group, "PUT", f"{REGISTERS}/{register}", body=body)
        else:
            path = f"{BASE}/projects/{project_id}/cash-registers"
            saved = await call(ctx, group, "POST", path, body=body)
        return done(cash_register=saved)

    @server.tool(annotations=DELETE)
    async def delete_cash_register(
        ctx: Context, register: RegisterArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an open cash register with its counts, expenses and receipts (needs
        organisation.kasse). With dry_run=true (default) it only names the register."""
        await require(ctx, group, CASH)
        found = await read_open(ctx, group, register)
        if dry_run:
            return plan(would_delete=compact(found))
        params = {"version": found["version"]}
        await call(ctx, group, "DELETE", f"{REGISTERS}/{register}", params)
        return done(deleted=compact(found))

    @server.tool(annotations=WRITE)
    async def save_cash_count(
        ctx: Context,
        register: RegisterArg,
        count: Annotated[
            CashCountInput,
            Field(
                description="The whole count; the sum follows from the pieces. Only ask for and "
                "pass what somebody really counted"
            ),
        ],
        count_id: Annotated[
            uuid.UUID | None, Field(description="UUID of the count to correct, none for a new one")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Record a count of a cash register, or correct one: the float at the start, money taken
        out in between, or the end. Every change removes the confirmations. With dry_run=true
        (default) it only shows the count with its sum."""
        found = await read_open(ctx, group, register)
        body = dump(count)
        if dry_run:
            # What names no coin or note is left out here, the real call refuses it
            cents = [short_number(key) for key in count.pieces]
            pieces = [
                (coin, each)
                for coin, each in zip(cents, count.pieces.values(), strict=True)
                if coin is not None
            ]
            total = Decimal(sum(coin * each for coin, each in pieces)) / 100
            shown = total if pieces else count.amount
            return plan(cash_register=compact(found), would_save=body, sum=str(shown))
        path = f"{REGISTERS}/{register}/counts"
        if count_id is not None:
            body.pop("client_id", None)  # only a new count carries the id of the app
            body |= {"version": found["version"]}
            return done(
                cash_register=await call(ctx, group, "PUT", f"{path}/{count_id}", body=body)
            )
        return done(cash_register=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=WRITE)
    async def save_cash_expense(
        ctx: Context,
        register: RegisterArg,
        text: Annotated[str, Field(min_length=1, max_length=cash.MAX_TEXT)],
        amount: Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)],
        expense_id: Annotated[
            uuid.UUID | None,
            Field(description="UUID of the expense to correct, none for a new one"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Record something paid out of a cash register, or correct it. The photo of the receipt
        is added in Tutti. With dry_run=true (default) it only shows the expense."""
        found = await read_open(ctx, group, register)
        body: dict[str, Any] = {"text": text, "amount": str(amount)}
        if dry_run:
            return plan(cash_register=compact(found), would_save=body)
        path = f"{REGISTERS}/{register}/expenses"
        if expense_id is not None:
            body |= {"version": found["version"]}
            return done(
                cash_register=await call(ctx, group, "PUT", f"{path}/{expense_id}", body=body)
            )
        return done(cash_register=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_cash_register_part(
        ctx: Context,
        register: RegisterArg,
        part_id: Annotated[uuid.UUID, Field(description="UUID of the count or the expense")],
        receipt_only: Annotated[
            bool, Field(description="Only take the receipt of the expense away")
        ] = False,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a count or an expense of an open cash register, or only the receipt of an
        expense. With dry_run=true (default) it only names it."""
        found = await read_open(ctx, group, register)
        part, path = None, f"{REGISTERS}/{register}"
        for name in ("counts", "expenses"):
            for each in found[name]:
                if each["id"] == str(part_id):
                    part, path = each, f"{path}/{name}/{part_id}"
        if part is None or (receipt_only and not part.get("receipt")):
            raise refuse(404, "Den Eintrag gibt es in dieser Kasse nicht.")
        if dry_run:
            return plan(would_delete=part["receipt"] if receipt_only else part)
        if receipt_only:
            return done(cash_register=await call(ctx, group, "DELETE", f"{path}/receipt"))
        params = {"version": found["version"]}
        return done(cash_register=await call(ctx, group, "DELETE", path, params))

    @server.tool(annotations=WRITE)
    async def split_cash_register(
        ctx: Context,
        register: RegisterArg,
        shares: Annotated[
            dict[uuid.UUID, Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]],
            Field(
                min_length=1,
                max_length=cash.MAX_LINES,
                description="Share in euros by id of the line; together they are the income",
            ),
        ],
        basis: Annotated[
            str,
            Field(
                max_length=cash.MAX_NOTE,
                description="What the split rests on, e.g. a tally sheet; printed on the PDF",
            ),
        ] = "",
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Split the income of a cash register between its kinds of income, needed with more than
        one and after the count at the end. Use what the member tells, never an own estimate. With
        dry_run=true (default) it only shows the split."""
        found = await read_open(ctx, group, register)
        names = {line["id"]: line["text"] for line in found["lines"]}
        if unknown := {str(key) for key in shares} - names.keys():
            raise refuse(404, f"Die Zeile {sorted(unknown)[0]} gibt es in dieser Kasse nicht.")
        if dry_run:
            split = {names[str(key)]: str(value) for key, value in shares.items()}
            return plan(cash_register=compact(found), would_split=split, basis=basis)
        body = {
            "shares": [{"line_id": str(key), "amount": str(each)} for key, each in shares.items()],
            "basis": basis,
            "version": found["version"],
        }
        path = f"{REGISTERS}/{register}/split"
        return done(cash_register=await call(ctx, group, "POST", path, body=body))
