# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for donors, donations and their receipts (#700).

The treasurer (``buchhaltung.buchen``) enters who gave what and says with which entry the money is
booked. What stays with a person: issuing, cancelling and mailing a donation receipt, because the
club is liable for a wrong one (§ 10b Abs. 4 EStG), and the picture of the signature. The PDFs are
downloaded in the app.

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
    SETUP,
    BookLookup,
    CenterArg,
    LedgerArg,
)
from tutti.mcp_server.accounting_entry_tools import Amount, PageArg, given
from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold

DONORS = f"{BASE}/donors"
DONATIONS = f"{BASE}/donations"
RECEIPTS = f"{BASE}/donation-receipts"
SETTINGS = f"{SETUP}/donations"

DonorArg = Annotated[str, Field(description="Name of the donor or the UUID")]
DonationArg = Annotated[uuid.UUID, Field(description="UUID from list_accounting_donations")]
PersonArg = Annotated[str, Field(description="UUID from list_accounting_donor_people")]
KindArg = Annotated[
    str,
    Field(
        pattern="^(money|in_kind|expense_waiver)$",
        description="money, in_kind (a thing) or expense_waiver (an expense the donor had a "
        "claim to get back and waived)",
    ),
]
OriginArg = Annotated[
    str,
    Field(
        pattern="^(private|business|unknown)$",
        description="Where a thing was before: private, business (taken out of a business) or "
        "unknown (the donor did not say)",
    ),
]
DonationEntryArg = Annotated[
    str,
    Field(description="Number or UUID of the income that holds the money, none removes the link"),
]
YearNumberArg = Annotated[int, Field(ge=1900, le=2999, description="Calendar year")]
Short = Annotated[str, Field(max_length=200)]


def register_accounting_donation_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the donations on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def find_donor(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a donor by UUID or the whole name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: What the assistant passed.
        :return: The donor of the API.
        :raises ToolError: 404 for nobody, 409 when several have the name.
        """
        text = wanted.strip()
        if is_uuid(text):
            return await call(ctx, group, "GET", f"{DONORS}/{uuid.UUID(text)}")
        answer = await call(ctx, group, "GET", DONORS, {"q": text, "per_page": 200})
        found = [row for row in answer["items"] if fold(row["name"]) == fold(text)]
        if not found:
            raise not_found(f"Der Spender „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ gibt es mehrmals, gib die UUID an.")
        return found[0]

    async def find_receipt(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a receipt by UUID or number.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: What the assistant passed.
        :return: The receipt of the API.
        :raises ToolError: 404 for a receipt that does not exist.
        """
        text = wanted.strip()
        if is_uuid(text):
            return await call(ctx, group, "GET", f"{RECEIPTS}/{uuid.UUID(text)}")
        answer = await call(ctx, group, "GET", RECEIPTS, {"q": text, "per_page": 200})
        for row in answer["items"]:
            if row["number"].upper() == text.upper():
                return row
        raise not_found(f"Die Zuwendungsbestätigung „{wanted}“")

    async def entry_id(ctx: Context, group: str | None, wanted: str) -> str | None:
        """Finds the entry of a donation.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: Number, UUID or ``none``.
        :return: The UUID or ``None``.
        """
        if wanted.strip() == "none":
            return None
        return (await lookup.entry(ctx, group, wanted))["id"]

    # --- donors ----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_donors(
        ctx: Context,
        search: Annotated[str | None, Field(max_length=100, description="Name or city")] = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List who gave something to the club, with address, number and sum of the donations
        (needs buchhaltung.lesen). Without a complete address no receipt can be issued."""
        return await call(ctx, group, "GET", DONORS, {"page": page} | given(q=search))

    @server.tool(annotations=READ)
    async def list_accounting_donor_people(ctx: Context, group: GroupArg = None) -> Any:
        """List the people of the member register who are no donor yet (needs buchhaltung.buchen
        and the right to read the register). A donor linked to one of them always has the name
        and address of the register."""
        return await call(ctx, group, "GET", f"{DONORS}/people")

    @server.tool(annotations=WRITE)
    async def create_accounting_donor(
        ctx: Context,
        name: Annotated[
            Short | None, Field(description="Person or company, not with person")
        ] = None,
        street: Annotated[Short | None, Field(description="Street and house number")] = None,
        postal_code: Annotated[str | None, Field(max_length=32)] = None,
        city: Annotated[str | None, Field(max_length=120)] = None,
        country: Annotated[
            str | None, Field(max_length=120, description="Only outside Germany")
        ] = None,
        email: Annotated[str | None, Field(max_length=254)] = None,
        person: PersonArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter a donor, either with name and address or linked to a person of the register
        (needs buchhaltung.buchen). Look with list_accounting_donors first whether the donor
        exists. With dry_run=true (default) it only shows what would be entered."""
        body = given(
            name=name,
            street=street,
            postal_code=postal_code,
            city=city,
            country=country,
            email=email,
            person_id=person and person.strip(),
        )
        if dry_run:
            return plan(would_create=body)
        return done(donor=await call(ctx, group, "POST", DONORS, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_donor(
        ctx: Context,
        donor: DonorArg,
        name: Short | None = None,
        street: Short | None = None,
        postal_code: Annotated[str | None, Field(max_length=32)] = None,
        city: Annotated[str | None, Field(max_length=120)] = None,
        country: Annotated[
            str | None, Field(max_length=120, description="Empty for Germany")
        ] = None,
        email: Annotated[str | None, Field(max_length=254)] = None,
        person: Annotated[
            str | None,
            Field(description="UUID from list_accounting_donor_people, none removes the link"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a donor; receipts issued before keep the former name and address (needs
        buchhaltung.buchen). While a person of the register is linked, name and address are
        changed there. With dry_run=true (default) it only shows the donor and the changes."""
        found = await find_donor(ctx, group, donor)
        changes = given(
            name=name,
            street=street,
            postal_code=postal_code,
            city=city,
            country=country,
            email=email,
        )
        if person is not None:
            changes["person_id"] = None if person.strip() == "none" else person.strip()
        if dry_run:
            return plan(donor=found, would_change=changes)
        body = changes | {"version": found["version"]}
        return done(donor=await call(ctx, group, "PATCH", f"{DONORS}/{found['id']}", body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_donor(
        ctx: Context, donor: DonorArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a donor who has neither donations nor receipts (needs buchhaltung.buchen). With
        dry_run=true (default) it only shows the donor."""
        found = await find_donor(ctx, group, donor)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{DONORS}/{found['id']}")
        return done(deleted=found)

    # --- donations -------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_donations(
        ctx: Context,
        year: YearNumberArg | None = None,
        state: Annotated[
            str | None,
            Field(
                pattern="^(unbooked|open|confirmed|reversed)$",
                description="unbooked (money without a booked entry), open (can be confirmed), "
                "confirmed or reversed (confirmed, but its entry is gone)",
            ),
        ] = None,
        kind: KindArg | None = None,
        donor: DonorArg | None = None,
        search: Annotated[
            str | None, Field(max_length=100, description="Donor, purpose, thing, number or amount")
        ] = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the donations to the club with their sum, the newest first (needs
        buchhaltung.lesen). blocked says why no receipt can be issued for one now."""
        params = {"page": page} | given(year=year, state=state, kind=kind, q=search)
        if donor is not None:
            params["donor_id"] = (await find_donor(ctx, group, donor))["id"]
        return await call(ctx, group, "GET", DONATIONS, params)

    @server.tool(annotations=READ)
    async def get_accounting_donation(
        ctx: Context,
        donation: DonationArg,
        with_history: Annotated[bool, Field(description="Also list what happened to it")] = False,
        group: GroupArg = None,
    ) -> Any:
        """Read a donation with its entry and its receipt (needs buchhaltung.lesen)."""
        found = await call(ctx, group, "GET", f"{DONATIONS}/{donation}")
        if with_history:
            answer = await call(ctx, group, "GET", f"{DONATIONS}/{donation}/events")
            found["events"] = answer["items"]
        return found

    @server.tool(annotations=READ)
    async def list_accounting_donation_entries(
        ctx: Context,
        donation: Annotated[
            uuid.UUID | None, Field(description="Only entries that hold enough for this donation")
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """List the income that can hold the money of a donation: booked on a ledger account for
        donations and not used up by other donations (needs buchhaltung.lesen)."""
        params = given(donation_id=donation and str(donation))
        return await call(ctx, group, "GET", f"{DONATIONS}/entries", params)

    @server.tool(annotations=WRITE)
    async def create_accounting_donation(
        ctx: Context,
        donor: DonorArg,
        kind: KindArg,
        amount: Amount,
        donated_on: Annotated[date, Field(description="Day the club got it")],
        purpose: Annotated[Short | None, Field(description="Note, not on the receipt")] = None,
        entry: DonationEntryArg | None = None,
        description: Annotated[
            str | None, Field(max_length=300, description="What the thing is")
        ] = None,
        age: Annotated[str | None, Field(max_length=100, description="Age of the thing")] = None,
        condition: Annotated[
            str | None, Field(max_length=100, description="Condition of the thing")
        ] = None,
        purchase_price: Annotated[
            Amount | None, Field(description="What the donor once paid for the thing")
        ] = None,
        origin: OriginArg | None = None,
        valuation: Annotated[
            str | None, Field(max_length=300, description="How the value was found")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter a donation (needs buchhaltung.buchen). The money of a donation is booked with an
        entry, see list_accounting_donation_entries; a credit of the bank that is not booked yet
        is done in one step with donate_accounting_bank_transaction. A thing needs description,
        condition, origin and, unless it comes out of a business, valuation. Never guess the value
        of a thing, ask. With dry_run=true (default) it only shows what would be entered."""
        giver = await find_donor(ctx, group, donor)
        body = {
            "donor_id": giver["id"],
            "kind": kind,
            "amount": amount,
            "donated_on": donated_on.isoformat(),
        } | given(
            purpose=purpose,
            description=description,
            age=age,
            condition=condition,
            purchase_price=purchase_price,
            origin=origin,
            valuation=valuation,
        )
        if entry is not None:
            body["entry_id"] = await entry_id(ctx, group, entry)
        if dry_run:
            return plan(donor=giver, would_create=body)
        return done(donation=await call(ctx, group, "POST", DONATIONS, body=body))

    @server.tool(annotations=WRITE)
    async def donate_accounting_bank_transaction(
        ctx: Context,
        bank_transaction: Annotated[
            uuid.UUID, Field(description="UUID from list_accounting_bank_transactions")
        ],
        donor: DonorArg,
        purpose: Annotated[Short | None, Field(description="Note, not on the receipt")] = None,
        ledger_account: LedgerArg | None = None,
        cost_center: CenterArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter an open credit of the bank as a donation: makes a draft of the entry, assigns the
        transaction and enters the donation (needs buchhaltung.buchen). The donation can be
        confirmed once the draft is booked (book_accounting_entry with its entry_id). Without
        ledger_account it takes the usual one for donations. With dry_run=true (default) it only
        shows the transaction and what would be created."""
        transaction = await call(ctx, group, "GET", f"{BASE}/bank-transactions/{bank_transaction}")
        giver = await find_donor(ctx, group, donor)
        body = {"donor_id": giver["id"]} | given(purpose=purpose)
        if ledger_account is not None:
            body["ledger_account_id"] = (await lookup.ledger(ctx, group, ledger_account))["id"]
        if cost_center is not None:
            body["cost_center_id"] = (await lookup.center(ctx, group, cost_center))["id"]
        if dry_run:
            return plan(transaction=transaction, donor=giver, would_create=body)
        path = f"{BASE}/bank-transactions/{bank_transaction}/donation"
        return done(donation=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_donation(
        ctx: Context,
        donation: DonationArg,
        donor: DonorArg | None = None,
        kind: KindArg | None = None,
        amount: Amount | None = None,
        donated_on: Annotated[date | None, Field(description="Day the club got it")] = None,
        purpose: Short | None = None,
        description: Annotated[str | None, Field(max_length=300)] = None,
        age: Annotated[str | None, Field(max_length=100)] = None,
        condition: Annotated[str | None, Field(max_length=100)] = None,
        purchase_price: Amount | None = None,
        origin: OriginArg | None = None,
        valuation: Annotated[str | None, Field(max_length=300)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a donation that has no valid receipt (needs buchhaltung.buchen). With a receipt a
        person has to cancel that in the app first. The entry is changed with
        link_accounting_donation. With dry_run=true (default) it only shows the donation and the
        changes."""
        found = await call(ctx, group, "GET", f"{DONATIONS}/{donation}")
        changes = given(
            kind=kind,
            amount=amount,
            donated_on=donated_on and donated_on.isoformat(),
            purpose=purpose,
            description=description,
            age=age,
            condition=condition,
            purchase_price=purchase_price,
            origin=origin,
            valuation=valuation,
        )
        if donor is not None:
            changes["donor_id"] = (await find_donor(ctx, group, donor))["id"]
        if dry_run:
            return plan(donation=found, would_change=changes)
        body = changes | {"version": found["version"]}
        return done(donation=await call(ctx, group, "PATCH", f"{DONATIONS}/{donation}", body=body))

    @server.tool(annotations=WRITE)
    async def link_accounting_donation(
        ctx: Context,
        donation: DonationArg,
        entry: DonationEntryArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Say with which entry the money of a donation is booked, also for one that is confirmed
        already, e.g. after its entry was corrected (needs buchhaltung.buchen). With dry_run=true
        (default) it only shows the donation and the entry."""
        found = await call(ctx, group, "GET", f"{DONATIONS}/{donation}")
        chosen = await entry_id(ctx, group, entry)
        if dry_run:
            return plan(donation=found, would_link=chosen)
        body = {"entry_id": chosen, "version": found["version"]}
        path = f"{DONATIONS}/{donation}/entry"
        return done(donation=await call(ctx, group, "PUT", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_donation(
        ctx: Context, donation: DonationArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a donation that was never confirmed; its entry stays in the books (needs
        buchhaltung.buchen). With dry_run=true (default) it only shows the donation."""
        found = await call(ctx, group, "GET", f"{DONATIONS}/{donation}")
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{DONATIONS}/{donation}")
        return done(deleted=found)

    # --- receipts --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_donation_receipts(
        ctx: Context,
        year: YearNumberArg | None = None,
        donor: DonorArg | None = None,
        search: Annotated[str | None, Field(max_length=100, description="Donor or number")] = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the donation receipts (Zuwendungsbestätigungen) with the cancelled ones and whether
        they were sent (needs buchhaltung.lesen). Issuing, cancelling, sending and downloading them
        is done by a person in the app under "Spenden"."""
        params = {"page": page} | given(year=year, q=search)
        if donor is not None:
            params["donor_id"] = (await find_donor(ctx, group, donor))["id"]
        return await call(ctx, group, "GET", RECEIPTS, params)

    @server.tool(annotations=READ)
    async def get_accounting_donation_receipt(
        ctx: Context,
        receipt: Annotated[str, Field(description="Number (ZB-2026-0001) or UUID")],
        group: GroupArg = None,
    ) -> Any:
        """Read a donation receipt as it was issued (needs buchhaltung.lesen)."""
        return await find_receipt(ctx, group, receipt)

    # --- setup -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_accounting_donation_setup(ctx: Context, group: GroupArg = None) -> Any:
        """Read what the donation receipts say about the club and what is still missing (needs
        buchhaltung.lesen). Tax number and tax office are in get_accounting_setup."""
        return await call(ctx, group, "GET", SETTINGS)

    @server.tool(annotations=WRITE)
    async def update_accounting_donation_setup(
        ctx: Context,
        club_name: Annotated[Short | None, Field(description="Name in the statutes")] = None,
        street: Short | None = None,
        postal_code: Annotated[str | None, Field(max_length=32)] = None,
        city: Annotated[str | None, Field(max_length=120)] = None,
        notice_kind: Annotated[
            str | None,
            Field(
                pattern="^(exemption|assessment|statutes)$",
                description="Notice of the tax office: exemption (Freistellungsbescheid), "
                "assessment (Anlage zum Körperschaftsteuerbescheid) or statutes (§ 60a AO)",
            ),
        ] = None,
        notice_date: Annotated[date | None, Field(description="Day of the notice")] = None,
        notice_period: Annotated[
            str | None, Field(max_length=40, description="Last assessment period, e.g. 2022-2024")
        ] = None,
        purposes: Annotated[
            str | None,
            Field(max_length=400, description='As in the notice, follows on "Förderung"'),
        ] = None,
        fees_deductible: Annotated[
            bool | None,
            Field(description="Membership fees are deductible too; not for music clubs"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change what the donation receipts say about the club (needs buchhaltung.einrichten). Take
        every value from the notice of the tax office, never guess one. Who signs, the signature
        and receipts without one by hand are set up by a person in the app. With dry_run=true
        (default) it only shows the settings and the change."""
        body = given(
            club_name=club_name,
            street=street,
            postal_code=postal_code,
            city=city,
            notice_kind=notice_kind,
            notice_date=notice_date and notice_date.isoformat(),
            notice_period=notice_period,
            purposes=purposes,
            fees_deductible=fees_deductible,
        )
        if dry_run:
            return plan(settings=await call(ctx, group, "GET", SETTINGS), would_change=body)
        return done(settings=await call(ctx, group, "PATCH", SETTINGS, body=body))
