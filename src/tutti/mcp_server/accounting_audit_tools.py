# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the audit of the books by the auditors of the club (#704).

Whoever reads the books (``buchhaltung.lesen``) sees the audits, what stands out in their period and
the questions. An auditor (``buchhaltung.pruefen``) starts an audit, draws a sample and asks, the
treasurer (``buchhaltung.buchen``) answers. Ticking an entry off, objecting, closing with the report
and deleting stay with a person: the API refuses them for an assistant with 403. The report and the
receipts as ZIP are downloads of the web app.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. As in ``tools.py`` the docstring of
each tool is its description for the assistant and has no ``:param`` lines.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import AUDITS, BookLookup, EntryArg, YearArg
from tutti.mcp_server.inventory_common import DELETE, done, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

AuditArg = Annotated[
    str, Field(description="Label of the audit (2027) or its UUID, see list_accounting_audits")
]
Shown = Literal[
    "all",
    "sample",
    "to_check",
    "questions",
    "findings",
    "without_document",
    "reversals",
    "changed",
]


def register_accounting_audit_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the audit on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def path_of(ctx: Context, group: str | None, wanted: str) -> str:
        """Finds the path of an audit.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: Label or UUID.
        :return: Path below the group.
        :raises ToolError: 404 for nothing, 409 when several have the label.
        """
        rows = (await call(ctx, group, "GET", AUDITS))["audits"]
        found = lookup.pick(rows, "id", "label", wanted, "Die Kassenprüfung")
        return f"{AUDITS}/{found['id']}"

    async def entry_path(ctx: Context, group: str | None, audit: str, entry: str) -> str:
        """Finds the path of an entry in an audit.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param audit: Label or UUID of the audit.
        :param entry: Number or UUID of the entry.
        :return: Path below the group.
        :raises ToolError: 404 or 409 of the lookups.
        """
        found = await lookup.entry(ctx, group, entry)
        return f"{await path_of(ctx, group, audit)}/entries/{found['id']}"

    @server.tool(annotations=READ)
    async def list_accounting_audits(ctx: Context, group: GroupArg = None) -> Any:
        """List the audits of the books (Kassenprüfungen) with auditors and result, the questions
        that wait for the treasurer, and for an auditor who can audit (needs buchhaltung.lesen)."""
        return await call(ctx, group, "GET", AUDITS)

    @server.tool(annotations=READ)
    async def get_accounting_audit(ctx: Context, audit: AuditArg, group: GroupArg = None) -> Any:
        """Read an audit of the books (needs buchhaltung.lesen): how far it is, samples, questions
        and objections with the answers, and while it is open what stands out in its period
        (check): missing numbers, entries without a receipt, reversals, changes after booking, the
        money accounts beside the bank and whether the locked books are unchanged."""
        return await call(ctx, group, "GET", await path_of(ctx, group, audit))

    @server.tool(annotations=READ)
    async def list_accounting_audit_entries(
        ctx: Context,
        audit: AuditArg,
        show: Annotated[Shown, Field(description="Which entries of the period")] = "all",
        page: Annotated[int, Field(ge=1, le=100000)] = 1,
        group: GroupArg = None,
    ) -> Any:
        """List the entries of the period of an audit by number with what the auditors noted, 50
        per page (needs buchhaltung.lesen). sample are the drawn ones, to_check those nobody has
        looked at yet, changed those changed after booking."""
        path = await path_of(ctx, group, audit)
        return await call(ctx, group, "GET", f"{path}/entries", {"show": show, "page": page})

    @server.tool(annotations=WRITE)
    async def start_accounting_audit(
        ctx: Context,
        fiscal_year_name: YearArg,
        auditors: Annotated[
            list[str],
            Field(min_length=1, max_length=2, description="Names or UUIDs, see candidates"),
        ],
        starts_on: Annotated[date | None, Field(description="Else the start of the year")] = None,
        ends_on: Annotated[
            date | None, Field(description="At most today; else the end of the year or today")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Start an audit of the books for a fiscal year or a part of it (needs
        buchhaltung.pruefen). Auditors are one or two of the candidates of list_accounting_audits:
        members who hold the role Kassenprüfer and do not enter bookings. Only they can work on
        it. With dry_run=true (default) it only shows what would be started."""
        year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
        able = (await call(ctx, group, "GET", AUDITS))["candidates"]
        people = [
            lookup.pick(able, "user_id", "display_name", name, "Der Kassenprüfer")
            for name in auditors
        ]
        body: dict[str, Any] = {
            "fiscal_year_id": year["id"],
            "auditor_ids": [person["user_id"] for person in people],
        }
        for name, day in (("starts_on", starts_on), ("ends_on", ends_on)):
            if day is not None:
                body[name] = day.isoformat()
        if dry_run:
            return plan(would_start=body, auditors=[one["display_name"] for one in people])
        return done(audit=await call(ctx, group, "POST", AUDITS, body=body))

    @server.tool(annotations=DELETE)
    async def draw_accounting_audit_sample(
        ctx: Context,
        audit: AuditArg,
        size: Annotated[
            int | None, Field(ge=1, le=500, description="Number of random entries")
        ] = None,
        min_amount: Annotated[
            Decimal | None, Field(gt=0, description="Or all entries from this amount in euros on")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Draw a sample for an audit (needs buchhaltung.pruefen, only its auditors): random
        entries, or all from an amount on; give exactly one of the two. A random draw is stored
        with its seed so it can be repeated. A sample cannot be taken back, so ask first how
        many. With dry_run=true (default) nothing is drawn."""
        body: dict[str, Any] = {}
        if size is not None:
            body["size"] = size
        if min_amount is not None:
            body["min_amount"] = str(min_amount)
        path = await path_of(ctx, group, audit)
        if dry_run:
            return plan(would_draw=body)
        return done(sample=await call(ctx, group, "POST", f"{path}/samples", body=body))

    @server.tool(annotations=WRITE)
    async def ask_accounting_audit_question(
        ctx: Context,
        audit: AuditArg,
        entry: EntryArg,
        question: Annotated[str, Field(min_length=1, max_length=1000)],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Ask the treasurer about an entry of an audit (needs buchhaltung.pruefen, only its
        auditors). Question and answer are printed in the report for the assembly. Ticking an
        entry off or objecting to it is done by the auditor in Tutti. With dry_run=true (default)
        nothing is asked."""
        path = await entry_path(ctx, group, audit, entry)
        body = {"state": "question", "text": question}
        if dry_run:
            return plan(would_ask=question, entry=entry)
        return done(mark=await call(ctx, group, "POST", f"{path}/mark", body=body))

    @server.tool(annotations=WRITE)
    async def answer_accounting_audit_question(
        ctx: Context,
        audit: AuditArg,
        entry: EntryArg,
        answer: Annotated[str, Field(min_length=1, max_length=1000)],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Answer an open question of the auditors about an entry (needs buchhaltung.buchen). It is
        printed in the report and cannot be changed, so let the member confirm the wording. With
        dry_run=true (default) nothing is answered."""
        path = await entry_path(ctx, group, audit, entry)
        if dry_run:
            return plan(would_answer=answer, entry=entry)
        body = {"text": answer}
        return done(mark=await call(ctx, group, "POST", f"{path}/answer", body=body))
