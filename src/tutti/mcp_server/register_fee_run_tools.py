# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for fee runs and what members owe (#720, #1225).

An assistant prepares a run, looks at what it would charge and collect, writes down payments and
debits that came back, and waives an open fee. Closing a run, taking it back and the file for the
bank stay with the member in Tutti (``refuse_assistant``), they have no tool: money leaves the
accounts of the members only after a person has looked. No answer holds an IBAN. Everything needs
``mitglieder.beitraege``. Every tool goes through the API of the group (``call`` of ``tools.py``),
and every writing tool answers a plan unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from functools import partial
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_entry_tools import PageArg, given
from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.mcp_server.register_common import PEOPLE, find_person_row
from tutti.mcp_server.register_fee_tools import (
    BASE,
    KINDS,
    Amount,
    EntityArg,
    PersonArg,
    find_books_id,
)

RUNS = f"{BASE}/fee-runs"
CHARGES = f"{BASE}/fee-charges"
RunArg = Annotated[str, Field(description="UUID of the fee run or its title")]
KindsArg = Annotated[
    list[str],
    Field(
        min_length=1,
        max_length=50,
        description="Fee kinds, each by UUID or name, all paid to the same legal entity",
    ),
]
ChargeArg = Annotated[
    uuid.UUID, Field(description="UUID of the charge, from list_register_fee_charges")
]


def register_register_fee_run_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the fee runs and charges on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def run_row(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a fee run by UUID or title.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or title from the assistant.
        :return: The ``FeeRunOut`` row.
        :raises ToolError: 404 when nothing matches, 409 when several do.
        """
        text = wanted.strip()
        if is_uuid(text):
            return await call(ctx, group, "GET", f"{RUNS}/{uuid.UUID(text)}")
        page = await call(ctx, group, "GET", RUNS, {"per_page": 200})
        found = [row for row in page["items"] if fold(row["title"]) == fold(text)]
        if not found:
            raise not_found(f"Der Beitragslauf „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ passt auf mehrere Läufe, gib die UUID an.")
        return found[0]

    async def kind_ids(ctx: Context, group: str | None, wanted: list[str]) -> list[str]:
        """Finds fee kinds by UUID or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUIDs or names from the assistant.
        :return: Their ids.
        :raises ToolError: 404 for an unknown one.
        """
        rows = await call(ctx, group, "GET", KINDS)
        found = []
        for text in wanted:
            fitting = [
                row["id"]
                for row in rows
                if row["id"] == text.strip().casefold() or fold(row["name"]) == fold(text)
            ]
            if not fitting:
                raise not_found(f"Die Beitragsart „{text}“")
            found.append(fitting[0])
        return found

    person_row = partial(find_person_row, call)

    # ---- fee runs --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_register_fee_runs(
        ctx: Context, page: PageArg = 1, group: GroupArg = None
    ) -> Any:
        """List the fee runs of the club (needs mitglieder.beitraege), the newest first: days, fee
        kinds, legal entity, status (draft, closed, cancelled), number and sum of charges and
        direct debits."""
        return await call(ctx, group, "GET", RUNS, {"page": page})

    @server.tool(annotations=READ)
    async def get_register_fee_run(ctx: Context, fee_run: RunArg, group: GroupArg = None) -> Any:
        """Read a fee run (needs mitglieder.beitraege). A draft comes with the preview of what it
        would charge and collect now: positions by payer, problems, fees left out and what stands
        in the way of closing it. A closed run comes with its direct debits. Closing a run and the
        file for the bank stay with the member in Tutti."""
        run = await run_row(ctx, group, fee_run)
        if run["status"] == "draft":
            preview = await call(ctx, group, "GET", f"{RUNS}/{run['id']}/preview")
            # Only closing needs it, and that is not for an assistant
            preview.pop("fingerprint", None)
            return {"fee_run": run, "preview": preview}
        debits = await call(ctx, group, "GET", f"{RUNS}/{run['id']}/debits")
        return {"fee_run": run, "debits": debits}

    @server.tool(annotations=WRITE)
    async def create_register_fee_run(
        ctx: Context,
        title: Annotated[str, Field(min_length=1, max_length=100, description="Name in the list")],
        ends_on: Annotated[date, Field(description="Last due day it charges")],
        collect_on: Annotated[
            date, Field(description="Day the bank debits: a bank day, not before ends_on")
        ],
        fee_kinds: KindsArg,
        starts_on: Annotated[
            date | None, Field(description="First due day, else 1 January of the same year")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Prepare a fee run as a draft (needs mitglieder.beitraege); nothing is charged before a
        member closes it in Tutti. With dry_run=true (default) it only says what would be
        prepared."""
        body: dict[str, Any] = {
            "title": title,
            "ends_on": ends_on.isoformat(),
            "collect_on": collect_on.isoformat(),
            "fee_kind_ids": await kind_ids(ctx, group, fee_kinds),
        }
        if starts_on is not None:
            body["starts_on"] = starts_on.isoformat()
        if dry_run:
            return plan(would_create=body)
        return done(fee_run=await call(ctx, group, "POST", RUNS, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_fee_run(
        ctx: Context,
        fee_run: RunArg,
        title: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        starts_on: Annotated[date | None, Field(description="First due day")] = None,
        ends_on: Annotated[date | None, Field(description="Last due day")] = None,
        collect_on: Annotated[date | None, Field(description="Day the bank debits")] = None,
        fee_kinds: Annotated[
            list[str] | None, Field(description="All fee kinds of the run, by UUID or name")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a draft of a fee run (needs mitglieder.beitraege); what you leave out stays. With
        dry_run=true (default) it only shows the change."""
        run = await run_row(ctx, group, fee_run)
        body: dict[str, Any] = given(title=title)
        for name, day in (
            ("starts_on", starts_on),
            ("ends_on", ends_on),
            ("collect_on", collect_on),
        ):
            if day is not None:
                body[name] = day.isoformat()
        if fee_kinds is not None:
            body["fee_kind_ids"] = await kind_ids(ctx, group, fee_kinds)
        if not body:
            raise refuse(422, "Es ist nichts zu ändern.")
        if dry_run:
            return plan(fee_run=run, would_change=body)
        return done(fee_run=await call(ctx, group, "PATCH", f"{RUNS}/{run['id']}", body=body))

    @server.tool(annotations=DELETE)
    async def delete_register_fee_run(
        ctx: Context, fee_run: RunArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a draft of a fee run (needs mitglieder.beitraege); a closed run stays. With
        dry_run=true (default) it only shows the run."""
        run = await run_row(ctx, group, fee_run)
        if dry_run:
            return plan(would_delete=run)
        await call(ctx, group, "DELETE", f"{RUNS}/{run['id']}")
        return done(deleted=run)

    @server.tool(annotations=WRITE)
    async def exclude_from_register_fee_run(
        ctx: Context,
        fee_run: RunArg,
        payer: PersonArg,
        excluded: Annotated[
            bool, Field(description="true takes the payer out, false takes them back in")
        ] = True,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take a payer out of a draft of a fee run or back into it (needs mitglieder.beitraege);
        nothing of an excluded payer is charged or collected. With dry_run=true (default) it only
        says what would happen."""
        run, person = await run_row(ctx, group, fee_run), await person_row(ctx, group, payer)
        change = {"fee_run": run["title"], "payer_person_id": person["id"], "excluded": excluded}
        if dry_run:
            return plan(would_set=change)
        path = f"{RUNS}/{run['id']}/exclusions/{person['id']}"
        await call(ctx, group, "PUT" if excluded else "DELETE", path)
        return done(set=change)

    @server.tool(annotations=WRITE)
    async def return_register_fee_debit(
        ctx: Context,
        fee_run: RunArg,
        debit_id: Annotated[uuid.UUID, Field(description="UUID, from get_register_fee_run")],
        returned_on: Annotated[date, Field(description="Day the bank gave the money back")],
        reason: Annotated[str, Field(max_length=200, description="What the bank says")] = "",
        fee: Annotated[Amount | None, Field(description="What the bank charged the club")] = None,
        charge_fee: Annotated[bool, Field(description="The payer owes that fee")] = False,
        collect_again: Annotated[bool, Field(description="The next run tries again")] = False,
        confirm_refused: Annotated[
            bool,
            Field(
                description="Before the day of the debit only: the member said that the bank "
                "refused it. Ask them, never assume it: the next run would collect twice"
            ),
        ] = False,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write down that the bank gave a direct debit back (needs mitglieder.beitraege): its
        charges are open again. With dry_run=true (default) it only shows the debit and what would
        be written."""
        run = await run_row(ctx, group, fee_run)
        rows = await call(ctx, group, "GET", f"{RUNS}/{run['id']}/debits")
        debit = next((row for row in rows if row["id"] == str(debit_id)), None)
        if debit is None:
            raise not_found(f"Die Lastschrift „{debit_id}“ dieses Laufs")
        body: dict[str, Any] = {
            "returned_on": returned_on.isoformat(),
            "reason": reason,
            "charge_fee": charge_fee,
            "collect_again": collect_again,
            "confirm_refused": confirm_refused,
        } | given(fee=fee)
        if dry_run:
            return plan(debit=debit, would_write=body)
        path = f"{RUNS}/{run['id']}/debits/{debit_id}/return"
        return done(debit=await call(ctx, group, "POST", path, body=body))

    # ---- charges ---------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_register_fee_charges(
        ctx: Context,
        status: Annotated[
            str | None,
            Field(
                pattern="^(open|paid|waived)$",
                description="open, paid or waived (the club does without it), else all",
            ),
        ] = "open",
        search: Annotated[
            str | None, Field(max_length=100, description="Part of a name or member number")
        ] = None,
        legal_entity: EntityArg = None,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List what members owe the club from closed fee runs, or paid (needs
        mitglieder.beitraege), with the sum of all matching charges. Each names the legal entity
        it is owed to."""
        params = {"page": page} | given(status=status, q=search)
        if legal_entity is not None:
            params["books_id"] = await find_books_id(call, ctx, group, legal_entity)
        return await call(ctx, group, "GET", CHARGES, params)

    @server.tool(annotations=READ)
    async def list_register_fee_bank_matches(ctx: Context, group: GroupArg = None) -> Any:
        """Suggest transactions of the bank statement that pay open charges (needs
        mitglieder.beitraege and the right to read the books). Nothing is written down; use
        record_register_fee_payment with the bank_transaction_id for that."""
        rows = await call(ctx, group, "GET", f"{CHARGES}/bank-matches")
        return {"count": len(rows), "matches": rows}

    @server.tool(annotations=WRITE)
    async def record_register_fee_payment(
        ctx: Context,
        charge_ids: Annotated[
            list[uuid.UUID], Field(min_length=1, max_length=200, description="Open charges")
        ],
        paid_on: Annotated[
            date | None, Field(description="Day the money came; not needed with a transaction")
        ] = None,
        method: Annotated[
            str, Field(pattern="^(transfer|cash)$", description="transfer or cash")
        ] = "transfer",
        bank_transaction_id: Annotated[
            uuid.UUID | None, Field(description="Transaction of exactly the same amount")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write down that open charges were paid by transfer or in cash (needs
        mitglieder.beitraege). With dry_run=true (default) it only says what would be written."""
        body: dict[str, Any] = {
            "fee_charge_ids": [str(each) for each in charge_ids],
            "method": method,
        }
        if paid_on is not None:
            body["paid_on"] = paid_on.isoformat()
        if bank_transaction_id is not None:
            body["bank_transaction_id"] = str(bank_transaction_id)
        if dry_run:
            return plan(would_write=body)
        return done(charges=await call(ctx, group, "POST", f"{CHARGES}/payments", body=body))

    @server.tool(annotations=WRITE)
    async def undo_register_fee_payment(
        ctx: Context, charge_id: ChargeArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Open a charge again whose payment was written down by mistake (needs
        mitglieder.beitraege); one collected by direct debit only opens through its return. With
        dry_run=true (default) it only says so."""
        if dry_run:
            return plan(would_open=str(charge_id))
        await call(ctx, group, "DELETE", f"{CHARGES}/{charge_id}/payment")
        return done(opened=str(charge_id))

    @server.tool(annotations=WRITE)
    async def waive_register_fee_charge(
        ctx: Context,
        charge_id: ChargeArg,
        reason: Annotated[
            str, Field(min_length=1, max_length=200, description="Why the club does without it")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Waive an open charge (needs mitglieder.beitraege): the club does without the money, it
        counts as settled and no run collects it. The reason must come from the user, do not make
        one up. A paid or collected charge is refused (409). With dry_run=true (default) it only
        says what would be written; undo_register_fee_waiver takes it back."""
        body = {"reason": reason}
        if dry_run:
            return plan(would_waive=str(charge_id), **body)
        waived = await call(ctx, group, "POST", f"{CHARGES}/{charge_id}/waiver", body=body)
        return done(charge=waived)

    @server.tool(annotations=WRITE)
    async def undo_register_fee_waiver(
        ctx: Context, charge_id: ChargeArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Open a waived charge again (needs mitglieder.beitraege); its reason is lost, and no run
        collects it before update_register_fee_charge asks for it. With dry_run=true (default) it
        only says so."""
        if dry_run:
            return plan(would_open=str(charge_id))
        await call(ctx, group, "DELETE", f"{CHARGES}/{charge_id}/waiver")
        return done(opened=str(charge_id))

    @server.tool(annotations=WRITE)
    async def update_register_fee_charge(
        ctx: Context,
        charge_id: ChargeArg,
        to_collect: Annotated[
            bool, Field(description="Whether the next fee run collects it by direct debit")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Decide whether the next fee run collects an open charge by direct debit (needs
        mitglieder.beitraege). With dry_run=true (default) it only says what would be set."""
        body = {"to_collect": to_collect}
        if dry_run:
            return plan(charge_id=str(charge_id), would_set=body)
        return done(charge=await call(ctx, group, "PATCH", f"{CHARGES}/{charge_id}", body=body))

    @server.tool(annotations=READ)
    async def get_register_person_fee_account(
        ctx: Context, person: PersonArg, group: GroupArg = None
    ) -> Any:
        """Read what a person paid and still owes by year (needs mitglieder.beitraege), with every
        charge; what others pay for the person is listed but not in the sums."""
        row = await person_row(ctx, group, person)
        years = await call(ctx, group, "GET", f"{PEOPLE}/{row['id']}/fee-account")
        return {"person_id": row["id"], "years": years}
