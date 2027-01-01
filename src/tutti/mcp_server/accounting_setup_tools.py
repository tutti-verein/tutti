# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server that set up the bookkeeping of the club (#693).

Settings and VAT status, chart of accounts, money accounts, cost centers, fiscal years and opening
balances; budget and account groups are in ``accounting_budget_tools.py``. Whoever may read the
books (``buchhaltung.lesen``) reads all of it, every change needs ``buchhaltung.einrichten``.
Objects are named by UUID or by what the lists show: a ledger account by its number, a cost center
by its code, a money account and a fiscal year by the name. The IBAN of a bank account is never
returned and the assistant cannot set it: it would pass through the model, so a person types it on
the page "Geldkonten". Every tool goes through the API of the group (``call`` of ``tools.py``), and
every writing tool answers a plan unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.i18n import _
from tutti.mcp_server.accounting_common import (
    CENTERS,
    LEDGERS,
    MONEY,
    SETUP,
    YEARS,
    BookLookup,
    CenterArg,
    LedgerArg,
    MoneyArg,
    YearArg,
)
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    not_found,
    plan,
    refuse,
    refuse_for_assistant,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.modules.buchhaltung.money_accounts import BOOKED

Name = Annotated[str, Field(min_length=1, max_length=100)]
CenterName = Annotated[str, Field(min_length=1, max_length=200)]
Code = Annotated[str, Field(max_length=36, description="Letters a-z, digits and $&%*+-/")]
Euros = Annotated[
    str, Field(pattern=r"^-?\d{1,8}(\.\d{1,2})?$", description="Euros, e.g. 1250.00 or -20.00")
]
LedgerKindArg = Annotated[
    str,
    Field(
        pattern="^(income|expense|asset|money|transit|tax)$",
        description="income, expense, asset (bought for years), money, transit or tax",
    ),
]
SphereArg = Annotated[
    str,
    Field(
        pattern="^(ideal|asset_management|purpose_business|commercial|none)$",
        description="ideal, asset_management, purpose_business, commercial; none removes it",
    ),
]
TaxKeyArg = Annotated[
    str,
    Field(max_length=40, description="Key from list_accounting_tax_keys; none removes it"),
]
MoneyKindArg = Annotated[
    str, Field(pattern="^(bank|cash|paypal|other)$", description="bank, cash, paypal or other")
]
LedgerGroupOption = Annotated[
    str | None,
    Field(description="Name or UUID of an account group; none removes it"),
]
Archived = Annotated[bool | None, Field(description="true hides it for new entries")]


def given(**values: Any) -> dict[str, Any]:
    """Keeps the arguments the assistant really passed.

    :param values: Arguments by the name of the field.
    :return: Those that are not ``None``; ``"none"`` of sphere and tax key becomes ``None``.
    """
    return {
        name: None if name in {"sphere", "default_tax_key"} and value == "none" else value
        for name, value in values.items()
        if value is not None
    }


def register_accounting_setup_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the setup of the books on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    lookup = BookLookup(call)
    ledger, money = lookup.ledger, lookup.money
    center, fiscal_year = lookup.center, lookup.fiscal_year

    async def group_change(ctx: Context, group: str | None, wanted: str | None) -> dict[str, Any]:
        """Turns the account group of an argument into the field of the API.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: Name or UUID, ``none`` for no group, ``None`` to leave it as it is.
        :return: The field, empty when nothing was passed.
        :raises ToolError: 404 or 409 of the lookup.
        """
        if wanted is None:
            return {}
        if wanted == "none":
            return {"ledger_group_id": None}
        return {"ledger_group_id": (await lookup.ledger_group(ctx, group, wanted))["id"]}

    # --- settings, VAT ---------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_accounting_setup(ctx: Context, group: GroupArg = None) -> Any:
        """Read how the books of the club are set up (needs buchhaltung.lesen): settings, what is
        still missing before entries can be made (checklist), the VAT status with its history and
        the usual ledger account for proposals of other modules."""
        return {
            "settings": await call(ctx, group, "GET", f"{SETUP}/settings"),
            "checklist": await call(ctx, group, "GET", f"{SETUP}/checklist"),
            "vat": await call(ctx, group, "GET", f"{SETUP}/vat-periods"),
            "proposal_accounts": await call(ctx, group, "GET", f"{SETUP}/proposal-accounts"),
        }

    @server.tool(annotations=WRITE)
    async def update_accounting_settings(
        ctx: Context,
        fiscal_year_start_month: Annotated[int | None, Field(ge=1, le=12)] = None,
        nonprofit: Annotated[
            bool | None, Field(description="The club is recognised as non-profit")
        ] = None,
        tax_number: Annotated[str | None, Field(max_length=30)] = None,
        tax_office: Annotated[str | None, Field(max_length=100)] = None,
        datev_consultant_number: Annotated[
            str | None, Field(max_length=7, description="4 to 7 digits from the tax adviser")
        ] = None,
        datev_client_number: Annotated[
            str | None, Field(max_length=5, description="1 to 5 digits from the tax adviser")
        ] = None,
        account_number_length: Annotated[
            int | None, Field(ge=4, le=8, description="Only without ledger accounts")
        ] = None,
        expense_sheet_note: Annotated[
            str | None,
            Field(
                max_length=1000,
                description="Hint at the end of the blank paper sheet for expenses, empty for the "
                "built-in one",
            ),
        ] = None,
        expense_sheet_footer: Annotated[
            str | None,
            Field(
                max_length=1000,
                description="Footer of that sheet, a blank line starts the next of three columns",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the general settings of the books (needs buchhaltung.einrichten). Fields left out
        stay. A new start month counts for the next fiscal year only. The amount from which expense
        claims need a second approval is changed by a member in the app. With dry_run=true (default)
        it only shows the settings and the change."""
        body = given(
            fiscal_year_start_month=fiscal_year_start_month,
            nonprofit=nonprofit,
            tax_number=tax_number,
            tax_office=tax_office,
            datev_consultant_number=datev_consultant_number,
            datev_client_number=datev_client_number,
            account_number_length=account_number_length,
            expense_sheet_note=expense_sheet_note,
            expense_sheet_footer=expense_sheet_footer,
        )
        if dry_run:
            now = await call(ctx, group, "GET", f"{SETUP}/settings")
            return plan(settings=now, would_change=body)
        return done(settings=await call(ctx, group, "PATCH", f"{SETUP}/settings", body=body))

    @server.tool(annotations=WRITE)
    async def set_accounting_vat_status(
        ctx: Context,
        status: Annotated[
            str,
            Field(
                pattern="^(small_business|standard)$",
                description="small_business (§ 19 UStG) or standard (Regelbesteuerung)",
            ),
        ],
        valid_from: Annotated[date, Field(description="First day of a service it applies to")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the VAT status of the club from a day on (needs buchhaltung.einrichten). Earlier
        entries keep theirs. The answer counts the entries that do not fit the status of their day
        any more. Ask the member for the day, do not guess it. With dry_run=true (default) it only
        shows the history and the change."""
        body = {"status": status, "valid_from": valid_from.isoformat()}
        path = f"{SETUP}/vat-periods"
        if dry_run:
            return plan(vat=await call(ctx, group, "GET", path), would_add=body)
        return done(vat=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_vat_status(
        ctx: Context,
        valid_from: Annotated[date, Field(description="First day of the entry of the history")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove an entry from the history of the VAT status (needs buchhaltung.einrichten); the
        status before it applies again. With dry_run=true (default) it only shows the entry."""
        path = f"{SETUP}/vat-periods"
        rows = (await call(ctx, group, "GET", path))["periods"]
        found = next((row for row in rows if row["valid_from"] == valid_from.isoformat()), None)
        if found is None:
            raise not_found(f"Der Eintrag ab {valid_from.isoformat()}")
        if dry_run:
            return plan(would_delete=found)
        return done(vat=await call(ctx, group, "DELETE", f"{path}/{found['id']}"))

    @server.tool(annotations=READ)
    async def list_accounting_tax_keys(
        ctx: Context,
        day: Annotated[date | None, Field(description="Day of the service, else today")] = None,
        group: GroupArg = None,
    ) -> Any:
        """List the tax keys a line of an entry can have (needs buchhaltung.lesen): rate on that
        day, kinds of ledger accounts, whether the VAT status of that day allows it."""
        params = {"day": day.isoformat()} if day else {}
        return await call(ctx, group, "GET", f"{SETUP}/tax-keys", params)

    # --- chart of accounts -----------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_ledger_accounts(ctx: Context, group: GroupArg = None) -> Any:
        """List the chart of accounts of the club (needs buchhaltung.lesen): number, name, kind,
        usual sphere and tax key, account group, entries on it, archived or not."""
        rows = await call(ctx, group, "GET", LEDGERS)
        return {"count": len(rows), "ledger_accounts": rows}

    @server.tool(annotations=WRITE)
    async def load_accounting_chart(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take over the shipped excerpt of the DATEV chart SKR 42 for clubs (needs
        buchhaltung.einrichten); numbers that exist stay as they are. With dry_run=true (default) it
        lists the ledger accounts that would be added."""
        body = {"chart": "skr42", "dry_run": dry_run}
        result = await call(ctx, group, "POST", f"{LEDGERS}/load-chart", body=body)
        return plan(would_load=result) if dry_run else done(**result)

    @server.tool(annotations=WRITE)
    async def create_accounting_ledger_account(
        ctx: Context,
        number: Annotated[str, Field(pattern=r"^\d{4,8}$", description="As long as the others")],
        name: Name,
        kind: LedgerKindArg,
        sphere: SphereArg | None = None,
        default_tax_key: TaxKeyArg | None = None,
        ledger_group: LedgerGroupOption = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a ledger account (needs buchhaltung.einrichten). Sphere and tax key are what a line
        starts with; leave them out to have them chosen per entry. The account group must be for
        the same direction. With dry_run=true (default) it
        only says what would be created."""
        body = {"number": number, "name": name, "kind": kind} | given(
            sphere=sphere, default_tax_key=default_tax_key
        )
        body |= await group_change(ctx, group, ledger_group)
        if dry_run:
            return plan(would_create=body)
        return done(ledger_account=await call(ctx, group, "POST", LEDGERS, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_ledger_account(
        ctx: Context,
        ledger_account: LedgerArg,
        number: Annotated[str | None, Field(pattern=r"^\d{4,8}$")] = None,
        name: Name | None = None,
        kind: LedgerKindArg | None = None,
        sphere: SphereArg | None = None,
        default_tax_key: TaxKeyArg | None = None,
        ledger_group: LedgerGroupOption = None,
        archived: Archived = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a ledger account (needs buchhaltung.einrichten). Fields left out stay. Number and
        kind are fixed once there are entries on it. With dry_run=true (default) it only shows the
        account and the change."""
        found = await ledger(ctx, group, ledger_account)
        body = given(
            number=number,
            name=name,
            kind=kind,
            sphere=sphere,
            default_tax_key=default_tax_key,
            archived=archived,
        )
        body |= await group_change(ctx, group, ledger_group)
        if dry_run:
            return plan(ledger_account=found, would_change=body)
        path = f"{LEDGERS}/{found['id']}"
        return done(ledger_account=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_ledger_account(
        ctx: Context, ledger_account: LedgerArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a ledger account nothing uses (needs buchhaltung.einrichten); one in use can only
        be archived. With dry_run=true (default) it only shows the account."""
        found = await ledger(ctx, group, ledger_account)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{LEDGERS}/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=WRITE)
    async def set_accounting_proposal_account(
        ctx: Context,
        topic: Annotated[
            str,
            Field(
                pattern="^(score_purchase|item_purchase|repair|cash_desk|expense|membership_fee)$",
                description=(
                    "score_purchase, item_purchase, repair, cash_desk, expense or membership_fee"
                ),
            ),
        ],
        ledger_account: Annotated[
            str | None, Field(description="Number or UUID; leave it out for no account")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Choose the ledger account the proposals of other modules start with (needs
        buchhaltung.einrichten). With dry_run=true (default) it only shows the change."""
        found = await ledger(ctx, group, ledger_account) if ledger_account else None
        if dry_run:
            return plan(topic=topic, would_use=found)
        body = {"accounts": {topic: found["id"] if found else None}}
        path = f"{SETUP}/proposal-accounts"
        return done(proposal_accounts=await call(ctx, group, "PATCH", path, body=body))

    # --- money accounts --------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_money_accounts(ctx: Context, group: GroupArg = None) -> Any:
        """List where the money of the club lies (needs buchhaltung.lesen): bank accounts, cash
        boxes and payment services with their ledger account. Of an IBAN only a hint is shown."""
        rows = await call(ctx, group, "GET", MONEY)
        return {"count": len(rows), "money_accounts": rows}

    @server.tool(annotations=WRITE)
    async def create_accounting_money_account(
        ctx: Context,
        name: Name,
        kind: MoneyKindArg,
        ledger_account: LedgerArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a money account (needs buchhaltung.einrichten). It needs a ledger account of the kind
        money that no other one has. The IBAN is typed by a person in Tutti, never ask for it here.
        With dry_run=true (default) it only says what would be created."""
        found = await ledger(ctx, group, ledger_account)
        if dry_run:
            return plan(would_create={"name": name, "kind": kind}, ledger_account=found)
        body = {"name": name, "kind": kind, "ledger_account_id": found["id"]}
        return done(money_account=await call(ctx, group, "POST", MONEY, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_money_account(
        ctx: Context,
        money_account: MoneyArg,
        name: Name | None = None,
        kind: MoneyKindArg | None = None,
        ledger_account: Annotated[
            str | None, Field(description="Number or UUID, only without entries")
        ] = None,
        archived: Archived = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a money account (needs buchhaltung.einrichten), except its IBAN. Fields left out
        stay. Another kind than bank would remove a stored IBAN, so Tutti refuses it with 403 for
        an account with one: a person does that in Tutti. With dry_run=true (default) it only
        shows the account and the change."""
        found = await money(ctx, group, money_account)
        target = await ledger(ctx, group, ledger_account) if ledger_account else None
        body = given(
            name=name,
            kind=kind,
            ledger_account_id=target["id"] if target else None,
            archived=archived,
        )
        if dry_run:
            if found["iban_hint"] and kind not in (None, "bank"):
                raise refuse_for_assistant(_("Das Ändern der Art eines Geldkontos mit IBAN"))
            return plan(money_account=found, would_change=body)
        path = f"{MONEY}/{found['id']}"
        return done(money_account=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_money_account(
        ctx: Context, money_account: MoneyArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a money account without entries together with its opening balances (needs
        buchhaltung.einrichten); one with entries is refused with 409, archive it instead. One
        with an IBAN is refused with 403, a person deletes it in Tutti. With dry_run=true
        (default) it only shows the account."""
        found = await money(ctx, group, money_account)
        if dry_run:
            if found["entries"]:
                raise refuse(409, _(BOOKED))
            if found["iban_hint"]:
                raise refuse_for_assistant(_("Das Löschen eines Geldkontos mit IBAN"))
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{MONEY}/{found['id']}")
        return done(deleted=found)

    # --- cost centers ----------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_cost_centers(ctx: Context, group: GroupArg = None) -> Any:
        """List the cost centers of the club (needs buchhaltung.lesen): one per group, one per
        project that is tracked and custom ones, with code and entries."""
        rows = await call(ctx, group, "GET", CENTERS)
        return {"count": len(rows), "cost_centers": rows}

    @server.tool(annotations=WRITE)
    async def create_accounting_cost_center(
        ctx: Context,
        name: CenterName,
        code: Code,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a cost center of its own, e.g. for youth work (needs buchhaltung.einrichten). Groups
        have theirs already and projects get one with set_project_cost_center. With dry_run=true
        (default) it only says what would be created."""
        body = {"name": name, "code": code}
        if dry_run:
            return plan(would_create=body)
        return done(cost_center=await call(ctx, group, "POST", CENTERS, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_cost_center(
        ctx: Context,
        cost_center: CenterArg,
        name: CenterName | None = None,
        code: Code | None = None,
        archived: Archived = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a cost center (needs buchhaltung.einrichten). Fields left out stay. With
        dry_run=true (default) it only shows the cost center and the change."""
        found = await center(ctx, group, cost_center)
        body = given(name=name, code=code, archived=archived)
        if dry_run:
            return plan(cost_center=found, would_change=body)
        path = f"{CENTERS}/{found['id']}"
        return done(cost_center=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_cost_center(
        ctx: Context, cost_center: CenterArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a cost center without entries that stands for no group and no project (needs
        buchhaltung.einrichten); others can be archived. With dry_run=true (default) it only shows
        the cost center."""
        found = await center(ctx, group, cost_center)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{CENTERS}/{found['id']}")
        return done(deleted=found)

    # --- fiscal years ----------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_fiscal_years(ctx: Context, group: GroupArg = None) -> Any:
        """List the fiscal years of the club, the newest first (needs buchhaltung.lesen)."""
        rows = await call(ctx, group, "GET", YEARS)
        return {"count": len(rows), "fiscal_years": rows}

    @server.tool(annotations=WRITE)
    async def create_accounting_fiscal_year(
        ctx: Context,
        year: Annotated[
            int | None,
            Field(ge=2000, le=2100, description="Year it starts in, else the one after the last"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a fiscal year directly before or after the existing ones (needs
        buchhaltung.einrichten). With dry_run=true (default) it only shows the existing ones."""
        if dry_run:
            return plan(fiscal_years=await call(ctx, group, "GET", YEARS), would_create=year)
        return done(fiscal_year=await call(ctx, group, "POST", YEARS, body={"year": year}))

    @server.tool(annotations=DELETE)
    async def delete_accounting_fiscal_year(
        ctx: Context, fiscal_year_name: YearArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete the first or last fiscal year while it is open and has no entries (needs
        buchhaltung.einrichten). With dry_run=true (default) it only shows the year."""
        found = await fiscal_year(ctx, group, fiscal_year_name)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{YEARS}/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_accounting_opening_balances(
        ctx: Context, fiscal_year_name: YearArg, group: GroupArg = None
    ) -> Any:
        """Read what each money account held at the start of a fiscal year (needs
        buchhaltung.lesen), with a suggestion from the end of the year before."""
        found = await fiscal_year(ctx, group, fiscal_year_name)
        rows = await call(ctx, group, "GET", f"{YEARS}/{found['id']}/opening-balances")
        return {"fiscal_year": found, "opening_balances": rows}

    @server.tool(annotations=WRITE)
    async def set_accounting_opening_balance(
        ctx: Context,
        fiscal_year_name: YearArg,
        money_account: MoneyArg,
        amount: Annotated[Euros | None, Field(description="Leave it out to remove it")] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set what a money account held at the start of an open fiscal year (needs
        buchhaltung.einrichten); the other money accounts keep theirs. With dry_run=true (default)
        it only shows the change."""
        found = await fiscal_year(ctx, group, fiscal_year_name)
        account = await money(ctx, group, money_account)
        if dry_run:
            return plan(fiscal_year=found, money_account=account, would_set=amount)
        body = {"balances": [{"money_account_id": account["id"], "amount": amount}]}
        path = f"{YEARS}/{found['id']}/opening-balances"
        return done(opening_balances=await call(ctx, group, "PUT", path, body=body))
