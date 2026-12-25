# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for issuing inventory items and the loans of the group (#862).

``tools.py`` has the tools that work for every kind of loan (``lend``, ``extend_loan``,
``return_loan``, ``list_loans``). Here are those that go through the routes of the inventory
(issue an item with its parts or units of a stock, take back, extend, write off, batch, list) and
the rest of ``/loans``: one loan, the people with open loans, writing off lost units and issuing
several objects of one kind at once.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. The
dry run loads the loan or the items and names them with what would be written; an issue also
checks the rules that are cheap to check (retired, free units). The API decides on the real write
and answers all or nothing as documented per route.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.loans.api import ExtendInput, WriteOffInput
from tutti.loans.batch_api import LoanManyInput
from tutti.mcp_server.inventory_common import (
    DELETE,
    ItemArg,
    compact_item,
    done,
    dump,
    find_item,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.modules.inventar.batch_api import LoanBatchInput
from tutti.modules.inventar.loans_api import IssueInput, ItemReturnInput

BASE = "/inventory"
LoanIdArg = Annotated[uuid.UUID, Field(description="UUID of the loan (see list_loans)")]
PerPage = Annotated[int, Field(ge=1, le=200)]


def register_inventory_loan_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the loan tools of the inventory on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def loan_of(ctx: Context, group: str | None, loan_id: uuid.UUID) -> dict[str, Any]:
        """Loads a loan of the group, whatever its kind.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param loan_id: Id of the loan.
        :return: The loan (``LoanOut``).
        """
        return await call(ctx, group, "GET", f"/loans/{loan_id}")

    @server.tool(annotations=READ)
    async def get_loan(ctx: Context, loan_id: LoanIdArg, group: GroupArg = None) -> Any:
        """Get one loan of the group (score set or inventory item) with recipient, dates,
        condition at issue and return, and whether the recipient confirmed it."""
        return await loan_of(ctx, group, loan_id)

    @server.tool(annotations=READ)
    async def list_inventory_loans(
        ctx: Context,
        group: GroupArg = None,
        recipient: Annotated[str | None, Field(description="Part of the recipient name")] = None,
        overdue: Annotated[bool, Field(description="Only overdue loans")] = False,
        returned: Annotated[bool, Field(description="Returned loans instead of open")] = False,
        page: Annotated[int, Field(ge=1)] = 1,
        per_page: PerPage = 50,
    ) -> Any:
        """List the inventory items the group has issued (needs inventar.ausgeben), by return
        date, or the returned ones newest first. Each loan has an id for return_inventory_loan,
        extend_inventory_loan and write_off_inventory_loan."""
        params = {
            "recipient": recipient,
            "overdue": overdue,
            "returned": returned,
            "page": page,
            "per_page": per_page,
        }
        return await call(ctx, group, "GET", f"{BASE}/loans", params)

    @server.tool(annotations=WRITE)
    async def issue_inventory_item(
        ctx: Context,
        item: ItemArg,
        data: IssueInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Issue an inventory item, or units of a stock, to a member or a person without account
        (needs inventar.ausgeben, for a shared item a grant to issue). with_parts issues the
        parts of a set too. Refused with 409 when the item is out already or a project reserved
        it for the period (list_item_reservations), unless override_reservation is set and the
        member may."""
        current = await find_item(call, ctx, group, item)
        if current["retired_on"]:
            raise refuse(409, "Der Gegenstand ist ausgemustert.")
        if current["free_quantity"] == 0:
            raise refuse(409, "Der Gegenstand ist schon ausgegeben.")
        if data.quantity > current["free_quantity"]:
            raise refuse(422, f"Es sind nur noch {current['free_quantity']} Stück frei.")
        body = dump(data)
        if dry_run:
            return plan(item=compact_item(current), would_issue=body)
        loan = await call(ctx, group, "POST", f"{BASE}/items/{current['id']}/loans", body=body)
        return done(loan=loan)

    @server.tool(annotations=WRITE)
    async def return_inventory_loan(
        ctx: Context,
        loan_id: LoanIdArg,
        data: ItemReturnInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take an issued inventory item back (needs inventar.ausgeben), with its parts that are
        still out with the same recipient if with_parts is set. For a stock quantity returns
        some units, the rest stays open."""
        current = await loan_of(ctx, group, loan_id)
        body = dump(data)
        if dry_run:
            return plan(loan=current, would_return=body)
        back = await call(ctx, group, "POST", f"{BASE}/loans/{loan_id}/return", body=body)
        return done(loan=back)

    @server.tool(annotations=WRITE)
    async def extend_inventory_loan(
        ctx: Context,
        loan_id: LoanIdArg,
        data: ExtendInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set a new planned return of an issued inventory item (null for open-ended). Refused
        with 409 when the new return reaches into a reservation of a project, unless
        override_reservation is set and the member may."""
        current = await loan_of(ctx, group, loan_id)
        body = dump(data)
        if dry_run:
            return plan(loan=current, would_extend=body)
        loan = await call(ctx, group, "POST", f"{BASE}/loans/{loan_id}/extend", body=body)
        return done(loan=loan)

    @server.tool(annotations=DELETE)
    async def write_off_inventory_loan(
        ctx: Context,
        loan_id: LoanIdArg,
        data: WriteOffInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write lost units of an issued stock off: closes them on the loan and lowers the
        stock (needs the right to change the stock, 403 otherwise). Only for a stock, not for a
        single item."""
        current = await loan_of(ctx, group, loan_id)
        body = dump(data)
        if dry_run:
            return plan(loan=current, would_write_off=body)
        loan = await call(ctx, group, "POST", f"{BASE}/loans/{loan_id}/write-off", body=body)
        return done(loan=loan)

    @server.tool(annotations=WRITE)
    async def batch_inventory_loans(
        ctx: Context, data: LoanBatchInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Issue several inventory items to one recipient or take several items back, all or
        nothing (needs inventar.ausgeben). When one item fails nothing is written and the 422
        names every item that failed. The dry run names the items and the ones it cannot find."""
        body = dump(data)
        if dry_run:
            found: list[dict[str, Any]] = []
            unknown: list[str] = []
            for line in data.items:
                try:
                    found.append(compact_item(await find_item(call, ctx, group, str(line.item_id))))
                except ToolError as error:
                    unknown.append(f"{line.item_id}: {error}")
            return plan(action=data.action, items=found, not_found=unknown, would_send=body)
        result = await call(ctx, group, "POST", f"{BASE}/loans/batch", body=body)
        return done(**result)

    @server.tool(annotations=WRITE)
    async def batch_loan(
        ctx: Context, data: LoanManyInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Issue several objects of one kind (score sets or inventory items, kind) to one
        recipient, one loan each and as one handover, all or nothing. When one object cannot go
        out nothing is written and the 422 names every such object in problems; send the others
        again without them. The dry run only shows what would be sent."""
        body = dump(data)
        if dry_run:
            return plan(kind=data.kind, count=len(data.items), would_send=body)
        result = await call(ctx, group, "POST", "/loans/batch", body=body)
        return done(**result)

    @server.tool(annotations=DELETE)
    async def write_off_loan(
        ctx: Context,
        loan_id: LoanIdArg,
        data: WriteOffInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write lost units of a lent stock off, whatever its kind: closes them on the loan and
        lowers the stock (needs the right to change the stock, 403 otherwise)."""
        current = await loan_of(ctx, group, loan_id)
        body = dump(data)
        if dry_run:
            return plan(loan=current, would_write_off=body)
        loan = await call(ctx, group, "POST", f"/loans/{loan_id}/write-off", body=body)
        return done(loan=loan)

    @server.tool(annotations=READ)
    async def list_loan_people(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str | None, Field(max_length=200, description="Part of the name")] = None,
        overdue: Annotated[bool, Field(description="Only people with an overdue loan")] = False,
        page: Annotated[int, Field(ge=1)] = 1,
        per_page: PerPage = 50,
    ) -> Any:
        """List everyone who has open loans of the group (members and people without account)
        with the number of open, overdue and unconfirmed loans and the earliest return date."""
        params = {"q": query, "overdue": overdue, "page": page, "per_page": per_page}
        return await call(ctx, group, "GET", "/loans/people", params)

    @server.tool(annotations=READ)
    async def get_person_loans(
        ctx: Context,
        group: GroupArg = None,
        membership_id: Annotated[
            uuid.UUID | None, Field(description="Membership of a member of the group")
        ] = None,
        loan_id: Annotated[
            uuid.UUID | None,
            Field(
                description="Any loan of the person (open or returned), for people without account"
            ),
        ] = None,
    ) -> Any:
        """List the open loans of one person: a member of the group (membership_id) or the
        person a loan went to (loan_id, e.g. from list_loan_people anchor_loan_id). Give exactly
        one of the two."""
        if (membership_id is None) == (loan_id is None):
            raise ToolError("Genau eines von membership_id und loan_id angeben.")
        path = (
            f"/loans/people/members/{membership_id}"
            if membership_id is not None
            else f"/loans/people/loans/{loan_id}"
        )
        return await call(ctx, group, "GET", path)
