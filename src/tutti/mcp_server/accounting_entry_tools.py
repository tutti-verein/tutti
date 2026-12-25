# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the entries and receipts of the bookkeeping (#694).

Whoever may read the books (``buchhaltung.lesen``) reads journal, ledger and receipts, every change
needs ``buchhaltung.buchen``. An entry is named by its number or UUID, accounts and cost centers by
what the lists of the setup show. A new entry is always a draft first: booking is a tool of its
own, because a booked entry keeps its number and can never be deleted, only taken back by a reversal
(#695). A receipt is uploaded by a
person in Tutti (or by an app); the tools link it, change what is known about it and delete it, but
neither take nor return the file.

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
    ENTRIES,
    BookLookup,
    CenterArg,
    EntryArg,
    LedgerArg,
    MoneyArg,
    YearArg,
)
from tutti.mcp_server.inventory_common import DELETE, done, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

DOCUMENTS = f"{BASE}/documents"

DocumentArg = Annotated[uuid.UUID, Field(description="UUID of the receipt")]
DocumentsArg = Annotated[
    list[uuid.UUID], Field(max_length=20, description="UUIDs from list_accounting_documents")
]
Amount = Annotated[
    str, Field(pattern=r"^\d{1,8}(\.\d{1,2})?$", description="Euros, e.g. 129.50, never negative")
]
DirectionArg = Annotated[
    str,
    Field(
        pattern="^(in|out|transfer)$",
        description="in (income), out (expense) or transfer (between two money accounts)",
    ),
]
SphereArg = Annotated[
    str,
    Field(
        pattern="^(ideal|asset_management|purpose_business|commercial)$",
        description="ideal, asset_management, purpose_business or commercial",
    ),
]
DocumentKindArg = Annotated[
    str,
    Field(
        pattern="^(invoice|receipt|bank_statement|cash_count|donation|other)$",
        description="invoice, receipt, bank_statement, cash_count, donation or other",
    ),
]
DayOrNone = Annotated[
    str,
    Field(pattern=r"^(\d{4}-\d{2}-\d{2}|none)$", description="ISO date; none removes it"),
]
ReasonArg = Annotated[
    str, Field(max_length=200, description="Why there is no receipt, in the member's own words")
]
PageArg = Annotated[int, Field(ge=1, le=10000)]


class EntryLineDraft(BaseModel):
    """A line of an entry as the assistant passes it."""

    model_config = ConfigDict(extra="forbid")

    ledger_account: LedgerArg
    amount: Annotated[
        str | None,
        Field(
            pattern=r"^-?\d{1,8}(\.\d{1,2})?$",
            description="Gross in euros, negative for a fee that was kept back; leave it out only "
            "for a single line, it then gets the whole amount",
        ),
    ] = None
    tax_key: Annotated[
        str | None,
        Field(description="Key from list_accounting_tax_keys, else the usual one of the account"),
    ] = None
    sphere: Annotated[
        SphereArg | None, Field(description="Leave it out for the usual one of the account")
    ] = None
    cost_center: CenterArg | None = None
    text: Annotated[str, Field(max_length=200)] = ""


LinesArg = Annotated[
    list[EntryLineDraft],
    Field(
        max_length=50,
        description="What the money was for. The lines add up to the amount; none for a transfer",
    ),
]


def given(**values: Any) -> dict[str, Any]:
    """Keeps the arguments the assistant really passed.

    :param values: Arguments by the name of the field.
    :return: Those that are not ``None``; the text ``none`` of a date becomes ``None``.
    """
    return {
        name: None if name.endswith("_date") and value == "none" else value
        for name, value in values.items()
        if value is not None
    }


async def lines_of(
    lookup: BookLookup, ctx: Context, group: str | None, lines: list[EntryLineDraft], amount: str
) -> list[dict[str, Any]]:
    """Turns the lines of the assistant into those of the API.

    :param lookup: Finds accounts and cost centers.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param lines: Lines of the tool call.
    :param amount: Amount of the entry, for a single line without its own.
    :return: The lines with ids.
    :raises ToolError: 404 for an unknown account or cost center, 422 for a missing amount.
    """
    rows = []
    for line in lines:
        if line.amount is None and len(lines) > 1:
            raise refuse(422, "Bei mehreren Zeilen braucht jede einen Betrag.")
        center = line.cost_center and await lookup.center(ctx, group, line.cost_center)
        rows.append(
            {
                "ledger_account_id": (await lookup.ledger(ctx, group, line.ledger_account))["id"],
                "amount": amount if line.amount is None else line.amount,
                "tax_key": line.tax_key,
                "sphere": line.sphere,
                "cost_center_id": center["id"] if center else None,
                "text": line.text,
            }
        )
    return rows


def register_accounting_entry_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of entries and receipts on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    # --- journal and ledger ----------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_entries(
        ctx: Context,
        search: Annotated[
            str,
            Field(
                max_length=100,
                description="Text, payment partner, number or amount; ~50 also finds amounts "
                "nearby",
            ),
        ] = "",
        starts_on: Annotated[date | None, Field(description="First day of the payment")] = None,
        ends_on: Annotated[date | None, Field(description="Last day of the payment")] = None,
        money_account: MoneyArg | None = None,
        ledger_account: LedgerArg | None = None,
        cost_center: CenterArg | None = None,
        sphere: SphereArg | None = None,
        direction: DirectionArg | None = None,
        status: Annotated[
            str | None, Field(pattern="^(draft|booked)$", description="draft or booked")
        ] = None,
        without_document: Annotated[bool, Field(description="Only without a receipt")] = False,
        tax_misfit: Annotated[
            bool, Field(description="Only with a tax key the VAT status of the day does not allow")
        ] = False,
        changeable: Annotated[
            bool,
            Field(description="Only what can still be changed: neither locked nor reversed"),
        ] = False,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the entries of the books, the newest first, with income and expenses of all that
        match (needs buchhaltung.lesen). Drafts are not part of the sums unless status=draft, a
        transfer only counts with money_account."""
        params: dict[str, Any] = {"page": page} | given(
            q=search or None,
            starts_on=starts_on and starts_on.isoformat(),
            ends_on=ends_on and ends_on.isoformat(),
            sphere=sphere,
            direction=direction,
            status=status,
            without_document=without_document or None,
            tax_misfit=tax_misfit or None,
            changeable=changeable or None,
        )
        if money_account:
            params["money_account_id"] = (await lookup.money(ctx, group, money_account))["id"]
        if ledger_account:
            params["ledger_account_id"] = (await lookup.ledger(ctx, group, ledger_account))["id"]
        if cost_center:
            params["cost_center_id"] = (await lookup.center(ctx, group, cost_center))["id"]
        return await call(ctx, group, "GET", ENTRIES, params)

    @server.tool(annotations=READ)
    async def get_accounting_entry(ctx: Context, entry: EntryArg, group: GroupArg = None) -> Any:
        """Read an entry with its lines, tax and receipts (needs buchhaltung.lesen). Its history is
        in list_history_events with object_type accounting_entry."""
        return await lookup.entry(ctx, group, entry)

    @server.tool(annotations=READ)
    async def get_accounting_ledger(
        ctx: Context,
        money_account: MoneyArg,
        fiscal_year_name: YearArg | None = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """Read what was booked on a money account in a fiscal year, the oldest first, with the
        balance after each entry (needs buchhaltung.lesen). Without a year the current one."""
        found = await lookup.money(ctx, group, money_account)
        params: dict[str, Any] = {"page": page}
        if fiscal_year_name:
            year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
            params["fiscal_year_id"] = year["id"]
        return await call(ctx, group, "GET", f"{BASE}/money-accounts/{found['id']}/ledger", params)

    # --- entries ---------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def create_accounting_entry(
        ctx: Context,
        booked_on: Annotated[date, Field(description="Day of the payment, not of the invoice")],
        direction: DirectionArg,
        amount: Amount,
        money_account: MoneyArg,
        lines: LinesArg | None = None,
        transfer_to: Annotated[
            str | None, Field(description="Money account a transfer goes to, name or UUID")
        ] = None,
        counterparty: Annotated[
            str, Field(max_length=200, description="Who paid or got the money")
        ] = "",
        text: Annotated[str, Field(max_length=500, description="What it was for")] = "",
        document_date: Annotated[date | None, Field(description="Date of the receipt")] = None,
        service_date: Annotated[
            date | None, Field(description="Only when it differs from document_date")
        ] = None,
        external_reference: Annotated[
            str, Field(max_length=100, description="Invoice number of the issuer")
        ] = "",
        document_number: Annotated[
            str, Field(max_length=50, description="Own number of the club for the receipt")
        ] = "",
        documents: DocumentsArg | None = None,
        no_document_reason: ReasonArg = "",
        bank_transactions: Annotated[
            list[uuid.UUID] | None,
            Field(
                max_length=100,
                description="UUIDs of the bank transactions this entry comes from, their sum is "
                "the amount",
            ),
        ] = None,
        proposal: Annotated[
            uuid.UUID | None,
            Field(
                description="UUID of the proposal it is made from: of list_accounting_proposals "
                "or suggested for a bank transaction"
            ),
        ] = None,
        proposal_version: Annotated[
            int | None, Field(description="version of the proposal whose values are passed")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a draft of an entry (needs buchhaltung.buchen); book_accounting_entry books it. Take
        the amounts from the receipt or the member, never guess the tax key or the sphere: left out,
        the usual ones of the ledger account count. With dry_run=true (default) it only says what
        would be created."""
        body: dict[str, Any] = {
            "booked_on": booked_on.isoformat(),
            "direction": direction,
            "amount": amount,
            "money_account_id": (await lookup.money(ctx, group, money_account))["id"],
            "lines": await lines_of(lookup, ctx, group, lines or [], amount),
            "counterparty": counterparty,
            "text": text,
            "document_date": document_date and document_date.isoformat(),
            "service_date": service_date and service_date.isoformat(),
            "external_reference": external_reference,
            "document_number": document_number,
            "document_ids": [str(row) for row in documents or []],
            "no_document_reason": no_document_reason,
            "bank_transaction_ids": [str(row) for row in bank_transactions or []],
            "proposal_id": proposal and str(proposal),
            "proposal_version": proposal_version,
        }
        if transfer_to:
            body["transfer_money_account_id"] = (await lookup.money(ctx, group, transfer_to))["id"]
        if dry_run:
            return plan(would_create=body)
        return done(entry=await call(ctx, group, "POST", ENTRIES, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_entry(
        ctx: Context,
        entry: EntryArg,
        booked_on: Annotated[
            date | None, Field(description="Stays in the fiscal year once booked")
        ] = None,
        direction: DirectionArg | None = None,
        amount: Amount | None = None,
        money_account: MoneyArg | None = None,
        lines: Annotated[LinesArg | None, Field(description="Replaces all lines")] = None,
        transfer_to: Annotated[
            str | None, Field(description="Money account a transfer goes to, name or UUID")
        ] = None,
        counterparty: Annotated[str | None, Field(max_length=200)] = None,
        text: Annotated[str | None, Field(max_length=500)] = None,
        document_date: DayOrNone | None = None,
        service_date: DayOrNone | None = None,
        external_reference: Annotated[str | None, Field(max_length=100)] = None,
        document_number: Annotated[str | None, Field(max_length=50)] = None,
        documents: Annotated[
            DocumentsArg | None, Field(description="Replaces all receipts of the entry")
        ] = None,
        no_document_reason: ReasonArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a draft or a booked entry that is not locked yet (needs buchhaltung.buchen).
        Fields left out stay; with another amount pass the lines as well. The history keeps the old
        values. With dry_run=true (default) it only shows the entry and the change."""
        found = await lookup.entry(ctx, group, entry)
        body = given(
            booked_on=booked_on and booked_on.isoformat(),
            direction=direction,
            amount=amount,
            counterparty=counterparty,
            text=text,
            document_date=document_date,
            service_date=service_date,
            external_reference=external_reference,
            document_number=document_number,
            no_document_reason=no_document_reason,
        )
        if money_account:
            body["money_account_id"] = (await lookup.money(ctx, group, money_account))["id"]
        if transfer_to:
            body["transfer_money_account_id"] = (await lookup.money(ctx, group, transfer_to))["id"]
        if (direction or found["direction"]) != "transfer" and found["transfer_money_account_id"]:
            body["transfer_money_account_id"] = None
        if direction == "transfer" and lines is None and found["lines"]:
            body["lines"] = []
        if lines is not None:
            body["lines"] = await lines_of(lookup, ctx, group, lines, amount or found["amount"])
        if documents is not None:
            body["document_ids"] = [str(row) for row in documents]
        if dry_run:
            return plan(entry=found, would_change=body)
        body["version"] = found["version"]
        path = f"{ENTRIES}/{found['id']}"
        return done(entry=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def book_accounting_entry(
        ctx: Context,
        entry: Annotated[str, Field(description="UUID of the draft")],
        no_document_reason: ReasonArg = "",
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Book a draft (needs buchhaltung.buchen): it gets the next number of its fiscal year and
        can never be deleted again. Only do it when the member asked for it. Without a receipt it
        needs a reason, ask the member for it. With dry_run=true (default) it only shows the
        draft."""
        found = await lookup.entry(ctx, group, entry)
        if dry_run:
            return plan(would_book=found)
        body = {"version": found["version"], "no_document_reason": no_document_reason}
        path = f"{ENTRIES}/{found['id']}/book"
        return done(entry=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_entry(
        ctx: Context,
        entry: Annotated[str, Field(description="UUID of the draft")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a draft (needs buchhaltung.buchen); its receipts stay. A booked entry cannot be
        deleted. With dry_run=true (default) it only shows the draft."""
        found = await lookup.entry(ctx, group, entry)
        if dry_run:
            return plan(would_delete=found)
        version = {"version": found["version"]}
        await call(ctx, group, "DELETE", f"{ENTRIES}/{found['id']}", version)
        return done(deleted=found)

    # --- receipts --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_documents(
        ctx: Context,
        search: Annotated[str, Field(max_length=100, description="File, issuer or amount")] = "",
        kind: DocumentKindArg | None = None,
        unlinked: Annotated[
            bool, Field(description="Only receipts that wait for their entry")
        ] = False,
        damaged: Annotated[
            bool, Field(description="Only receipts whose file a check found missing or changed")
        ] = False,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the receipts of the books, the newest first, with their entries (needs
        buchhaltung.lesen). A person uploads receipts in Tutti."""
        params = {"page": page} | given(
            q=search or None, kind=kind, unlinked=unlinked or None, damaged=damaged or None
        )
        return await call(ctx, group, "GET", DOCUMENTS, params)

    @server.tool(annotations=READ)
    async def get_accounting_document(
        ctx: Context, document: DocumentArg, group: GroupArg = None
    ) -> Any:
        """Read what is known about a receipt and which entries it belongs to (needs
        buchhaltung.lesen), without the file itself."""
        return await call(ctx, group, "GET", f"{DOCUMENTS}/{document}")

    @server.tool(annotations=WRITE)
    async def update_accounting_document(
        ctx: Context,
        document: DocumentArg,
        kind: DocumentKindArg | None = None,
        document_date: DayOrNone | None = None,
        amount: Annotated[
            str | None,
            Field(
                pattern=r"^(\d{1,8}(\.\d{1,2})?|none)$",
                description="Euros on the receipt, e.g. 129.50; none removes it",
            ),
        ] = None,
        issuer: Annotated[str | None, Field(max_length=200)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change what is known about a receipt (needs buchhaltung.buchen), not while an entry of
        it is locked. Fields left out stay. With dry_run=true (default) it only shows the receipt
        and the change."""
        path = f"{DOCUMENTS}/{document}"
        body = given(kind=kind, document_date=document_date, amount=amount, issuer=issuer)
        if amount == "none":
            body["amount"] = None
        if dry_run:
            return plan(document=await call(ctx, group, "GET", path), would_change=body)
        return done(document=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_document(
        ctx: Context, document: DocumentArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a receipt with its file (needs buchhaltung.buchen); one of a booked entry stays.
        With dry_run=true (default) it only shows the receipt."""
        path = f"{DOCUMENTS}/{document}"
        found = await call(ctx, group, "GET", path)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", path)
        return done(deleted=found)
