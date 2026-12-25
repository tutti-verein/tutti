# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the expense claims of the members (#699).

Two sides use them: a member (``buchhaltung.auslagen``) reads their own claims, corrects them and
answers questions, the treasurer (``buchhaltung.buchen``) decides, puts approved claims into a
payment file and settles them. A new claim starts as a draft (#707): the member adds the photo of
the receipt in the app, then either of them hands it in. What stays with a person: that photo, bank
data (an assistant only ever sees the masked IBAN and cannot set one), the
second approval, and the payment file itself, which is downloaded in the app.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. As in ``tools.py`` the docstring of
each tool is its description for the assistant and has no ``:param`` lines; the parameters are
described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import (
    BASE,
    BookLookup,
    CenterArg,
    LedgerArg,
    MoneyArg,
)
from tutti.mcp_server.accounting_entry_tools import Amount, PageArg, given
from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold

MINE = f"{BASE}/my-expenses"
DRAFTS = f"{MINE}/drafts"
EXPENSES = f"{BASE}/expenses"
PAYMENTS = f"{BASE}/expense-payments"

ExpenseArg = Annotated[str, Field(description="Number of the claim (AL-00017) or its UUID")]
DraftArg = Annotated[uuid.UUID, Field(description="UUID from list_my_expense_drafts")]
PaymentArg = Annotated[uuid.UUID, Field(description="UUID from list_accounting_expense_payments")]
Purpose = Annotated[str, Field(min_length=1, max_length=200, description="What it was for")]
CenterNameArg = Annotated[
    str,
    Field(description="Name of the group or project from list_my_expense_cost_centers, or none"),
]
DonateArg = Annotated[
    bool, Field(description="The member does without the money and donates it to the club")
]


def register_accounting_expense_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the expense claims on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def find(ctx: Context, group: str | None, base: str, wanted: str) -> dict[str, Any]:
        """Finds a claim by UUID or number.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param base: ``MINE`` for the claims of the member, else ``EXPENSES``.
        :param wanted: What the assistant passed.
        :return: The claim of the API.
        :raises ToolError: 404 for a claim that does not exist.
        """
        text = wanted.strip()
        if is_uuid(text):
            return await call(ctx, group, "GET", f"{base}/{uuid.UUID(text)}")
        params = {"q": text} if base == EXPENSES else {}
        for row in await read_all(lambda page: call(ctx, group, "GET", base, page), params):
            if row["number"].upper() == text.upper():
                return row
        raise not_found(f"Die Auslage „{wanted}“")

    async def decide(
        ctx: Context, group: str | None, found: dict[str, Any], action: str, **body: Any
    ) -> dict[str, Any]:
        """Sends a decision about the claim as it was just read.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param found: The claim of the API.
        :param action: Last part of the path.
        :param body: Values of the decision.
        :return: The answer of the tool.
        """
        path = f"{EXPENSES}/{found['id']}/{action}"
        body["version"] = found["version"]
        return done(expense=await call(ctx, group, "POST", path, body=body))

    async def center_id(ctx: Context, group: str | None, wanted: str) -> str | None:
        """Finds a group or project a member can choose.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: Its name or UUID, ``none`` for no one.
        :return: The UUID or ``None``.
        :raises ToolError: 404 for one the member cannot choose.
        """
        text = wanted.strip()
        if text == "none":
            return None
        rows = (await call(ctx, group, "GET", f"{MINE}/cost-centers"))["cost_centers"]
        for row in rows:
            if text.lower() == row["id"] or fold(row["name"]) == fold(text):
                return row["id"]
        raise not_found(f"Die Gruppe oder das Projekt „{wanted}“")

    # --- the member ------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_my_expenses(ctx: Context, page: PageArg = 1, group: GroupArg = None) -> Any:
        """List what the member paid for the club themselves and claimed back, the newest first,
        with its state (needs buchhaltung.auslagen). In status question the treasurer waits for
        an answer: see update_my_expense. A new claim starts with create_my_expense_draft; what is
        not handed in yet is in list_my_expense_drafts."""
        return await call(ctx, group, "GET", MINE, {"page": page})

    @server.tool(annotations=READ)
    async def get_my_expense(ctx: Context, expense: ExpenseArg, group: GroupArg = None) -> Any:
        """Read a claim of the member with question, reason and day of payment (needs
        buchhaltung.auslagen)."""
        return await find(ctx, group, MINE, expense)

    @server.tool(annotations=READ)
    async def list_my_expense_cost_centers(ctx: Context, group: GroupArg = None) -> Any:
        """List the groups and projects an expense claim of the member can be for (needs
        buchhaltung.auslagen)."""
        return await call(ctx, group, "GET", f"{MINE}/cost-centers")

    @server.tool(annotations=WRITE)
    async def update_my_expense(
        ctx: Context,
        expense: ExpenseArg,
        amount: Amount | None = None,
        spent_on: Annotated[date | None, Field(description="Day on the receipt")] = None,
        purpose: Purpose | None = None,
        cost_center: CenterNameArg | None = None,
        donate: DonateArg | None = None,
        answer: Annotated[
            str | None,
            Field(
                min_length=1,
                max_length=500,
                description="Answer to the question of the treasurer, in the member's own words; "
                "needed while the claim is in question",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a claim of the member until it is approved, or answer the question about it,
        which hands it in again (needs buchhaltung.auslagen). Fields left out stay. The IBAN and
        the receipt are changed in the app, so is a donated claim the member wants the money of
        after all. With dry_run=true (default) it only shows the claim and the changes."""
        found = await find(ctx, group, MINE, expense)
        changes = given(
            amount=amount,
            spent_on=spent_on and spent_on.isoformat(),
            purpose=purpose,
            donate=donate,
            answer=answer,
        )
        if cost_center is not None:
            changes["cost_center_id"] = await center_id(ctx, group, cost_center)
        if dry_run:
            return plan(expense=found, would_change=changes)
        body = changes | {"version": found["version"]}
        return done(expense=await call(ctx, group, "PATCH", f"{MINE}/{found['id']}", body=body))

    @server.tool(annotations=DELETE)
    async def delete_my_expense(
        ctx: Context, expense: ExpenseArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a claim of the member with its receipt, until it is approved or once it was
        rejected (needs buchhaltung.auslagen). With dry_run=true (default) it only shows it."""
        found = await find(ctx, group, MINE, expense)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{MINE}/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def list_my_expense_drafts(ctx: Context, group: GroupArg = None) -> Any:
        """List the expense claims the member has begun but not handed in, with what each one still
        needs in missing (needs buchhaltung.auslagen). Nobody else sees them."""
        return await call(ctx, group, "GET", DRAFTS)

    @server.tool(annotations=READ)
    async def get_my_expense_draft(ctx: Context, draft: DraftArg, group: GroupArg = None) -> Any:
        """Read a draft of an expense claim of the member (needs buchhaltung.auslagen)."""
        return await call(ctx, group, "GET", f"{DRAFTS}/{draft}")

    @server.tool(annotations=WRITE)
    async def create_my_expense_draft(
        ctx: Context,
        amount: Amount | None = None,
        spent_on: Annotated[date | None, Field(description="Day on the receipt")] = None,
        purpose: Purpose | None = None,
        cost_center: CenterNameArg | None = None,
        donate: DonateArg = False,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Begin an expense claim for what the member paid for the club themselves (needs
        buchhaltung.auslagen). Anything may be missing, never guess it. It reaches nobody until it
        is handed in, and that needs the receipt: the member adds the photo to the draft in the app
        under "Meine Auslagen" and hands it in there, or you do with submit_my_expense_draft. With
        dry_run=true (default) it only says what would be created."""
        body = given(
            amount=amount,
            spent_on=spent_on and spent_on.isoformat(),
            purpose=purpose,
            donate=donate,
        )
        if cost_center is not None:
            body["cost_center_id"] = await center_id(ctx, group, cost_center)
        if dry_run:
            return plan(would_create=body)
        return done(draft=await call(ctx, group, "POST", DRAFTS, body=body))

    @server.tool(annotations=WRITE)
    async def update_my_expense_draft(
        ctx: Context,
        draft: DraftArg,
        amount: Amount | None = None,
        spent_on: Annotated[date | None, Field(description="Day on the receipt")] = None,
        purpose: Purpose | None = None,
        cost_center: CenterNameArg | None = None,
        donate: DonateArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a draft of an expense claim of the member (needs buchhaltung.auslagen). Fields
        left out stay; the receipt is added in the app. With dry_run=true (default) it only shows
        the draft and the changes."""
        path = f"{DRAFTS}/{draft}"
        found = await call(ctx, group, "GET", path)
        changes = given(
            amount=amount,
            spent_on=spent_on and spent_on.isoformat(),
            purpose=purpose,
            donate=donate,
        )
        if cost_center is not None:
            changes["cost_center_id"] = await center_id(ctx, group, cost_center)
        if dry_run:
            return plan(draft=found, would_change=changes)
        body = changes | {"version": found["version"]}
        return done(draft=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=WRITE)
    async def submit_my_expense_draft(
        ctx: Context, draft: DraftArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Hand a draft in to the treasurer (needs buchhaltung.auslagen). It must have its receipt
        and an empty missing, so only do it after the member has uploaded the receipt and agreed.
        The money goes to the bank account kept for the member, shown in payout_details; without
        one, or for another one, the member hands it in in the app. With dry_run=true (default) it
        only shows both."""
        path = f"{DRAFTS}/{draft}"
        found = await call(ctx, group, "GET", path)
        if dry_run:
            kept = await call(ctx, group, "GET", f"{MINE}/payout-details")
            return plan(would_submit=found, payout_details=None if found["donate"] else kept)
        body = {"version": found["version"]}
        return done(expense=await call(ctx, group, "POST", f"{path}/submit", body=body))

    @server.tool(annotations=DELETE)
    async def delete_my_expense_draft(
        ctx: Context, draft: DraftArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a draft of an expense claim of the member with its receipt (needs
        buchhaltung.auslagen). With dry_run=true (default) it only shows it."""
        path = f"{DRAFTS}/{draft}"
        found = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", path)
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_my_payout_details(ctx: Context, group: GroupArg = None) -> Any:
        """Tell which bank account is kept for the next claim of the member, the IBAN masked
        (needs buchhaltung.auslagen)."""
        return await call(ctx, group, "GET", f"{MINE}/payout-details")

    @server.tool(annotations=DELETE)
    async def forget_my_payout_details(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Forget the bank account kept for the next claim of the member; claims handed in
        already keep theirs (needs buchhaltung.auslagen). With dry_run=true (default) it only
        shows what is kept."""
        path = f"{MINE}/payout-details"
        kept = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_forget=kept)
        await call(ctx, group, "DELETE", path)
        return done(forgotten=kept)

    # --- the treasurer ---------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_expenses(
        ctx: Context,
        tab: Annotated[
            str,
            Field(
                pattern="^(open|pay|done|all)$",
                description="open (wait for a decision or an answer), pay (approved, money not "
                "out yet), done (reimbursed, rejected, donated) or all",
            ),
        ] = "open",
        search: Annotated[
            str | None, Field(max_length=100, description="Member, purpose or number")
        ] = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the expense claims of the members with their sum (needs buchhaltung.lesen, .buchen
        or .freigeben). The receipt is looked at in the app; IBANs are masked."""
        params = {"tab": tab, "page": page} | given(q=search)
        return await call(ctx, group, "GET", EXPENSES, params)

    @server.tool(annotations=READ)
    async def get_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        with_history: Annotated[bool, Field(description="Also list what happened to it")] = False,
        group: GroupArg = None,
    ) -> Any:
        """Read an expense claim of a member with who approved it, its payment file, proposal and
        entry (needs buchhaltung.lesen, .buchen or .freigeben)."""
        found = await find(ctx, group, EXPENSES, expense)
        if with_history:
            answer = await call(ctx, group, "GET", f"{EXPENSES}/{found['id']}/events")
            found["events"] = answer["items"]
        return found

    @server.tool(annotations=READ)
    async def list_accounting_expense_members(ctx: Context, group: GroupArg = None) -> Any:
        """List the members the treasurer can enter a claim for (needs buchhaltung.buchen). The
        claim itself needs the receipt as a file and is entered in the app."""
        return await call(ctx, group, "GET", f"{EXPENSES}/members")

    @server.tool(annotations=WRITE)
    async def update_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        amount: Amount | None = None,
        spent_on: Annotated[date | None, Field(description="Day on the receipt")] = None,
        purpose: Purpose | None = None,
        cost_center: CenterArg | None = None,
        donate: DonateArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Correct a claim of a member before it is approved, e.g. an amount that differs from the
        receipt (needs buchhaltung.buchen). cost_center=none empties it. With dry_run=true
        (default) it only shows the claim and the changes."""
        found = await find(ctx, group, EXPENSES, expense)
        changes = given(
            amount=amount,
            spent_on=spent_on and spent_on.isoformat(),
            purpose=purpose,
            donate=donate,
        )
        if cost_center is not None:
            changes["cost_center_id"] = await treasurer_center(ctx, group, cost_center)
        if dry_run:
            return plan(expense=found, would_change=changes)
        body = changes | {"version": found["version"]}
        path = f"{EXPENSES}/{found['id']}"
        return done(expense=await call(ctx, group, "PATCH", path, body=body))

    async def treasurer_center(ctx: Context, group: str | None, wanted: str) -> str | None:
        """Finds a cost center of the setup.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: Code, UUID or ``none``.
        :return: The UUID or ``None``.
        """
        if wanted.strip() == "none":
            return None
        return (await lookup.center(ctx, group, wanted))["id"]

    @server.tool(annotations=WRITE)
    async def ask_about_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        question: Annotated[
            str, Field(min_length=1, max_length=500, description="The member gets it by mail")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Send a claim back to the member with a question (needs buchhaltung.buchen). With
        dry_run=true (default) it only shows the claim."""
        found = await find(ctx, group, EXPENSES, expense)
        if dry_run:
            return plan(would_ask_about=found, question=question)
        return await decide(ctx, group, found, "ask", question=question)

    @server.tool(annotations=WRITE)
    async def approve_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        ledger_account: LedgerArg,
        cost_center: Annotated[
            str | None,
            Field(description="Code or UUID; left out keeps the member's, none empties it"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Approve a claim and say what it is booked on (needs buchhaltung.buchen). Only do it
        after the user has looked at the receipt. From the amount of the setup on it then waits
        for a second approval, which a person gives in the app. With dry_run=true (default) it
        only shows both."""
        found = await find(ctx, group, EXPENSES, expense)
        ledger = await lookup.ledger(ctx, group, ledger_account)
        body: dict[str, Any] = {"ledger_account_id": ledger["id"]}
        if cost_center is not None:
            body["cost_center_id"] = await treasurer_center(ctx, group, cost_center)
        if dry_run:
            return plan(would_approve=found, ledger_account=ledger, values=body)
        return await decide(ctx, group, found, "approve", **body)

    @server.tool(annotations=WRITE)
    async def take_back_accounting_expense(
        ctx: Context, expense: ExpenseArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take the approval of a claim back while it is in no payment file and not paid (needs
        buchhaltung.buchen). With dry_run=true (default) it only shows the claim."""
        found = await find(ctx, group, EXPENSES, expense)
        if dry_run:
            return plan(would_take_back=found)
        return await decide(ctx, group, found, "take-back")

    @server.tool(annotations=WRITE)
    async def reject_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        reason: Annotated[
            str, Field(min_length=1, max_length=500, description="The member gets it by mail")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Reject a claim that is not approved yet (needs buchhaltung.buchen, or .freigeben while
        it waits for the second approval). With dry_run=true (default) it only shows the
        claim."""
        found = await find(ctx, group, EXPENSES, expense)
        if dry_run:
            return plan(would_reject=found, reason=reason)
        return await decide(ctx, group, found, "reject", reason=reason)

    @server.tool(annotations=WRITE)
    async def pay_accounting_expense(
        ctx: Context,
        expense: ExpenseArg,
        money_account: MoneyArg,
        paid_on: Annotated[date, Field(description="Day the money went out")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Settle an approved claim whose money the treasurer has transferred by hand: it makes a
        draft of an entry (needs buchhaltung.buchen). Tutti itself never moves money. When the
        debit is in the imported statements already, book the proposal of the claim with
        create_accounting_entry instead. With dry_run=true (default) it only shows both."""
        found = await find(ctx, group, EXPENSES, expense)
        money = await lookup.money(ctx, group, money_account)
        if dry_run:
            return plan(would_settle=found, money_account=money, paid_on=paid_on.isoformat())
        body = {"money_account_id": money["id"], "paid_on": paid_on.isoformat()}
        return await decide(ctx, group, found, "pay", **body)

    @server.tool(annotations=WRITE)
    async def take_accounting_expense_out(
        ctx: Context, expense: ExpenseArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take a claim out of its payment file, e.g. because the bank refused this transfer; it
        can be paid again then (needs buchhaltung.buchen). With dry_run=true (default) it only
        shows the claim."""
        found = await find(ctx, group, EXPENSES, expense)
        if dry_run:
            return plan(would_take_out=found)
        return await decide(ctx, group, found, "take-out")

    # --- payment files ---------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_expense_payments(ctx: Context, group: GroupArg = None) -> Any:
        """List the payment files with claims whose debit is not in the books yet, the oldest
        first (needs buchhaltung.buchen)."""
        return await call(ctx, group, "GET", PAYMENTS)

    @server.tool(annotations=WRITE)
    async def create_accounting_expense_payment(
        ctx: Context,
        expenses: Annotated[
            list[ExpenseArg],
            Field(min_length=1, max_length=50, description="Approved claims with an IBAN"),
        ],
        money_account: MoneyArg,
        execute_on: Annotated[date, Field(description="Today or up to 15 days ahead")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Put approved claims into one payment file for the online banking (needs
        buchhaltung.buchen). A person downloads it in the app and releases it at the bank; the
        imported statement settles the claims by itself later. With dry_run=true (default) it
        only shows claims and account."""
        found = [await find(ctx, group, EXPENSES, each) for each in expenses]
        money = await lookup.money(ctx, group, money_account)
        if dry_run:
            return plan(would_pay=found, money_account=money, execute_on=execute_on.isoformat())
        body = {
            "expense_ids": [each["id"] for each in found],
            "money_account_id": money["id"],
            "execute_on": execute_on.isoformat(),
        }
        return done(payment=await call(ctx, group, "POST", PAYMENTS, body=body))

    @server.tool(annotations=DELETE)
    async def book_accounting_expense_payment(
        ctx: Context,
        payment: PaymentArg,
        paid_on: Annotated[date, Field(description="Day of the debit")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Settle all claims of a payment file the bank has carried out, for clubs that import no
        statements: a draft per claim (needs buchhaltung.buchen). With dry_run=true (default) it
        only shows the file."""
        path = f"{PAYMENTS}/{payment}"
        if dry_run:
            found = await call(ctx, group, "GET", path)
            return plan(would_book=found, paid_on=paid_on.isoformat())
        body = {"paid_on": paid_on.isoformat()}
        return done(payment=await call(ctx, group, "POST", f"{path}/book", body=body))

    @server.tool(annotations=DELETE)
    async def cancel_accounting_expense_payment(
        ctx: Context, payment: PaymentArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Give a payment file up; its claims are approved again and can be paid anew (needs
        buchhaltung.buchen). Only when it was not released at the bank: ask the user first. With
        dry_run=true (default) it only shows the file."""
        path = f"{PAYMENTS}/{payment}"
        found = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_cancel=found)
        await call(ctx, group, "DELETE", path)
        return done(cancelled=found)
