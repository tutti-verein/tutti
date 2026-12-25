# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the bank statements of the bookkeeping (#696).

Whoever may read the books (``buchhaltung.lesen``) sees the transactions of the bank with what may
belong to them; assigning them and keeping the rules needs ``buchhaltung.buchen``. A statement is
uploaded in the app, tools take no files. A new entry is made from a transaction with
``create_accounting_entry`` and ``bank_transactions``.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. As in ``tools.py`` the docstring of
each tool is its description for the assistant and has no ``:param`` lines; the parameters are
described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, ConfigDict, Field

from tutti.mcp_server.accounting_common import (
    BASE,
    MONEY,
    SETUP,
    BookLookup,
    CenterArg,
    EntryArg,
    LedgerArg,
    MoneyArg,
)
from tutti.mcp_server.accounting_entry_tools import PageArg, given
from tutti.mcp_server.inventory_common import DELETE, done, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

TRANSACTIONS = f"{BASE}/bank-transactions"
IMPORTS = f"{BASE}/bank-imports"
RULES = f"{SETUP}/bank-rules"

TransactionArg = Annotated[
    uuid.UUID, Field(description="UUID from list_accounting_bank_transactions")
]
RuleArg = Annotated[uuid.UUID, Field(description="UUID from list_accounting_bank_rules")]
RuleDirectionArg = Annotated[
    str, Field(pattern="^(in|out)$", description="in (income) or out (expense)")
]
RuleTextArg = Annotated[
    str, Field(max_length=100, description="Text in name, purpose or kind of the transaction")
]
ColumnArg = Annotated[str, Field(max_length=100)]


class SkipRowsDraft(BaseModel):
    """Rows of a CSV file to leave out."""

    model_config = ConfigDict(extra="forbid")

    column: Annotated[str, Field(min_length=1, max_length=100)]
    text: Annotated[
        str, Field(min_length=1, max_length=100, description="What its cell contains then")
    ]


def register_accounting_bank_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the bank statements on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def find_rule(ctx: Context, group: str | None, wanted: uuid.UUID) -> dict[str, Any]:
        """Finds a rule by its UUID.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID of the rule.
        :return: The rule of the API.
        :raises ToolError: 404 for a rule that does not exist.
        """
        for rule in await call(ctx, group, "GET", RULES):
            if rule["id"] == str(wanted):
                return rule
        raise not_found("Die Bankregel")

    async def mapping_path(ctx: Context, group: str | None, money_account: str) -> str:
        """Builds the path of the CSV columns of a money account.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param money_account: Name or UUID of the money account.
        :return: The path.
        :raises ToolError: 404 for an unknown money account.
        """
        found = await lookup.money(ctx, group, money_account)
        return f"{MONEY}/{found['id']}/csv-mapping"

    # --- transactions ----------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_accounting_bank_status(ctx: Context, group: GroupArg = None) -> Any:
        """Compare every money account with its bank statements: open transactions, balance of the
        bank and of the books on the same day and what explains the difference (needs
        buchhaltung.lesen)."""
        return await call(ctx, group, "GET", f"{BASE}/bank")

    @server.tool(annotations=READ)
    async def list_accounting_bank_transactions(
        ctx: Context,
        search: Annotated[
            str, Field(max_length=100, description="Name, purpose, reference or an amount")
        ] = "",
        money_account: MoneyArg | None = None,
        status: Annotated[
            str | None,
            Field(
                pattern="^(open|matched|booked)$",
                description="open (not in the books yet), matched (assigned to an entry that was "
                "there) or booked (the entry was made from it)",
            ),
        ] = "open",
        starts_on: date | None = None,
        ends_on: date | None = None,
        bank_import: Annotated[
            uuid.UUID | None, Field(description="Only of this imported file")
        ] = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the transactions of the bank, the newest first, open ones with up to five
        suggestions: an entry goes to match_accounting_bank_transaction, a proposal of another
        module to create_accounting_entry (needs buchhaltung.lesen). status=null lists all."""
        params: dict[str, Any] = {"page": page} | given(
            q=search or None,
            status=status,
            starts_on=starts_on and starts_on.isoformat(),
            ends_on=ends_on and ends_on.isoformat(),
            import_id=bank_import and str(bank_import),
        )
        if money_account:
            params["money_account_id"] = (await lookup.money(ctx, group, money_account))["id"]
        return await call(ctx, group, "GET", TRANSACTIONS, params)

    @server.tool(annotations=READ)
    async def get_accounting_bank_transaction(
        ctx: Context,
        bank_transaction: TransactionArg,
        with_candidates: Annotated[
            bool,
            Field(description="Also list every entry and open transaction it could go with"),
        ] = False,
        group: GroupArg = None,
    ) -> Any:
        """Read a transaction of the bank with its entries, or while it is open with suggestions
        and the rule that says how it is usually booked (needs buchhaltung.lesen)."""
        path = f"{TRANSACTIONS}/{bank_transaction}"
        found = await call(ctx, group, "GET", path)
        if with_candidates:
            found["candidates"] = await call(ctx, group, "GET", f"{path}/candidates")
        return found

    @server.tool(annotations=WRITE)
    async def match_accounting_bank_transaction(
        ctx: Context,
        bank_transaction: TransactionArg,
        entries: Annotated[
            list[EntryArg],
            Field(min_length=1, max_length=100, description="Entries it pays"),
        ],
        further_transactions: Annotated[
            list[uuid.UUID] | None,
            Field(max_length=100, description="More transactions for the same entries (rates)"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Assign a transaction of the bank to entries that are in the books already (needs
        buchhaltung.buchen). Both sides have to add up to the same amount. With dry_run=true
        (default) it only shows both sides."""
        path = f"{TRANSACTIONS}/{bank_transaction}"
        found = await call(ctx, group, "GET", path)
        chosen = [await lookup.entry(ctx, group, entry) for entry in entries]
        body = {
            "entry_ids": [entry["id"] for entry in chosen],
            "transaction_ids": [str(row) for row in further_transactions or []],
        }
        if dry_run:
            return plan(bank_transaction=found, would_match=body, entries=chosen)
        return done(bank_transaction=await call(ctx, group, "POST", f"{path}/match", body=body))

    @server.tool(annotations=WRITE)
    async def release_accounting_bank_transaction(
        ctx: Context,
        bank_transaction: TransactionArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take the assignment of a transaction of the bank back, with everything that was assigned
        together (needs buchhaltung.buchen); the entries stay. With dry_run=true (default) it only
        shows it."""
        path = f"{TRANSACTIONS}/{bank_transaction}"
        if dry_run:
            return plan(would_release=await call(ctx, group, "GET", path))
        return done(bank_transaction=await call(ctx, group, "DELETE", f"{path}/match"))

    # --- files -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_bank_imports(
        ctx: Context,
        money_account: MoneyArg | None = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the imported bank statements, the newest first, with their days, balances and
        counts (needs buchhaltung.lesen); expense_count are claims of members it reimbursed. A
        balance_gap other than 0 means that a file is not
        complete. New files are uploaded in the app under "Bankabgleich"."""
        params: dict[str, Any] = {"page": page}
        if money_account:
            params["money_account_id"] = (await lookup.money(ctx, group, money_account))["id"]
        return await call(ctx, group, "GET", IMPORTS, params)

    @server.tool(annotations=DELETE)
    async def delete_accounting_bank_import(
        ctx: Context,
        bank_import: Annotated[
            uuid.UUID, Field(description="UUID from list_accounting_bank_imports")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an imported statement with its transactions and its file (needs
        buchhaltung.buchen); refused once one of them is assigned. With dry_run=true (default) it
        only shows it."""
        path = f"{IMPORTS}/{bank_import}"
        found = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", path)
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_accounting_csv_mapping(
        ctx: Context, money_account: MoneyArg, group: GroupArg = None
    ) -> Any:
        """Read which columns of a CSV file mean what for a money account (needs
        buchhaltung.lesen); csv_mapping is null while only the known layouts (CSV-CAMT, PayPal)
        are read."""
        path = await mapping_path(ctx, group, money_account)
        return {"csv_mapping": await call(ctx, group, "GET", path)}

    @server.tool(annotations=WRITE)
    async def set_accounting_csv_mapping(
        ctx: Context,
        money_account: MoneyArg,
        booked_on: Annotated[
            str, Field(min_length=1, max_length=100, description="Column with the day")
        ],
        amount: Annotated[ColumnArg, Field(description="Amount with its sign")] = "",
        amount_in: Annotated[ColumnArg, Field(description="Money in, without amount")] = "",
        amount_out: Annotated[ColumnArg, Field(description="Money out, without amount")] = "",
        value_date: ColumnArg = "",
        counterparty: Annotated[ColumnArg, Field(description="Who paid or got the money")] = "",
        iban: Annotated[ColumnArg, Field(description="IBAN of the other side")] = "",
        purpose: Annotated[list[ColumnArg] | None, Field(max_length=3)] = None,
        booking_text: Annotated[ColumnArg, Field(description="Kind of the transaction")] = "",
        reference: Annotated[ColumnArg, Field(description="Unique per transaction")] = "",
        fee: Annotated[ColumnArg, Field(description="Fee that is part of the amount")] = "",
        balance: Annotated[ColumnArg, Field(description="Balance after the transaction")] = "",
        currency: ColumnArg = "",
        own_iban: Annotated[ColumnArg, Field(description="IBAN of the club")] = "",
        skip: Annotated[
            list[SkipRowsDraft] | None, Field(max_length=5, description="Rows to leave out")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Say which columns of the CSV files of a money account mean what (needs
        buchhaltung.buchen), each by its name in the header. It replaces what was there. With
        dry_run=true (default) it only shows both."""
        path = await mapping_path(ctx, group, money_account)
        body = {
            "booked_on": booked_on,
            "amount": amount,
            "amount_in": amount_in,
            "amount_out": amount_out,
            "value_date": value_date,
            "counterparty": counterparty,
            "iban": iban,
            "purpose": purpose or [],
            "booking_text": booking_text,
            "reference": reference,
            "fee": fee,
            "balance": balance,
            "currency": currency,
            "own_iban": own_iban,
            "skip": [row.model_dump() for row in skip or []],
        }
        if dry_run:
            return plan(now=await call(ctx, group, "GET", path), would_set=body)
        return done(csv_mapping=await call(ctx, group, "PUT", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_csv_mapping(
        ctx: Context, money_account: MoneyArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Forget the columns of the CSV files of a money account (needs buchhaltung.buchen); the
        known layouts are read again. With dry_run=true (default) it only shows them."""
        path = await mapping_path(ctx, group, money_account)
        found = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", path)
        return done(deleted=found)

    # --- rules -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_bank_rules(ctx: Context, group: GroupArg = None) -> Any:
        """List the rules that say how transactions of the bank are usually booked: whose IBAN or
        which text goes to which ledger account and cost center (needs buchhaltung.lesen)."""
        return await call(ctx, group, "GET", RULES)

    @server.tool(annotations=WRITE)
    async def create_accounting_bank_rule(
        ctx: Context,
        ledger_account: LedgerArg,
        cost_center: CenterArg | None = None,
        bank_transaction: Annotated[
            uuid.UUID | None,
            Field(
                description="Takes direction and name from this transaction, and without a "
                "search_text its IBAN"
            ),
        ] = None,
        direction: Annotated[
            RuleDirectionArg | None, Field(description="Needed without a bank_transaction")
        ] = None,
        search_text: RuleTextArg = "",
        iban: Annotated[
            str, Field(max_length=60, description="IBAN of the other side, stored encrypted")
        ] = "",
        counterparty: Annotated[
            str, Field(max_length=200, description="Name behind the IBAN, only shown")
        ] = "",
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a rule how transactions of the bank are booked (needs buchhaltung.buchen). It only
        fills in the form of an entry, nothing is booked by itself. The same condition again
        changes the rule that has it. With dry_run=true (default) it only says what would be
        created."""
        center = cost_center and await lookup.center(ctx, group, cost_center)
        body = {
            "transaction_id": bank_transaction and str(bank_transaction),
            "direction": direction,
            "search_text": search_text,
            "iban": iban,
            "counterparty": counterparty,
            "ledger_account_id": (await lookup.ledger(ctx, group, ledger_account))["id"],
            "cost_center_id": center["id"] if center else None,
        }
        if dry_run:
            return plan(would_create=body)
        return done(bank_rule=await call(ctx, group, "POST", RULES, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_bank_rule(
        ctx: Context,
        bank_rule: RuleArg,
        ledger_account: LedgerArg | None = None,
        cost_center: Annotated[
            str | None, Field(description="Code of the cost center or its UUID; none removes it")
        ] = None,
        direction: RuleDirectionArg | None = None,
        search_text: RuleTextArg | None = None,
        iban: Annotated[str | None, Field(max_length=60)] = None,
        clear_iban: Annotated[bool, Field(description="Removes the stored IBAN")] = False,
        counterparty: Annotated[str | None, Field(max_length=200)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a rule how transactions of the bank are booked (needs buchhaltung.buchen);
        entries made with it stay. With dry_run=true (default) it only shows the changes."""
        found = await find_rule(ctx, group, bank_rule)
        changes = given(
            direction=direction,
            search_text=search_text,
            iban=iban,
            counterparty=counterparty,
        )
        if clear_iban:
            changes["iban"] = None
        if ledger_account:
            ledger = await lookup.ledger(ctx, group, ledger_account)
            changes["ledger_account_id"] = ledger["id"]
        if cost_center == "none":
            changes["cost_center_id"] = None
        elif cost_center:
            changes["cost_center_id"] = (await lookup.center(ctx, group, cost_center))["id"]
        if dry_run:
            return plan(would_change=found, changes=changes)
        path = f"{RULES}/{found['id']}"
        return done(bank_rule=await call(ctx, group, "PATCH", path, body=changes))

    @server.tool(annotations=DELETE)
    async def delete_accounting_bank_rule(
        ctx: Context, bank_rule: RuleArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a rule how transactions of the bank are booked (needs buchhaltung.buchen);
        entries made with it stay. With dry_run=true (default) it only shows it."""
        found = await find_rule(ctx, group, bank_rule)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{RULES}/{found['id']}")
        return done(deleted=found)
