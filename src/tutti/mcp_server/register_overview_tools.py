# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for what is coming up and for the lists of the member records (#727).

``get_register_upcoming`` answers what the start page of the module shows ("Demnächst": birthdays
and anniversaries, honours and qualifications falling due, by right mandates, open notices and
erasures), ``get_register_list`` one of the lists of the board, among them the association report
(Verbandsmeldung). Both only read, need ``mitglieder.lesen`` and go through the API of the group
(``call`` of ``tools.py``), so consents, sharing levels and the rights of the member apply; bank
data and the memo never appear. The tools that change status and area with a dry run are in
``register_tools.py``.

``get_register_privacy`` and ``get_register_bank_log`` read the retention settings and the log of
the access to bank data (the log holds no bank value), ``set_register_privacy`` and
``erase_register_person`` save the settings and erase a person who is due (#960),
``get_register_lineup`` the people per instrument on a day, ``get_register_person_history`` the
history of a person (#928) and ``add_register_person_correction`` adds a note to it (#960).

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.history.views import CorrectionInput
from tutti.mcp_server.inventory_common import DELETE, done, dump, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

BASE = "/register"
ListKind = Literal["address", "phone", "birthdays", "anniversaries", "areas", "report"]


def register_register_overview_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools for the upcoming dates and the lists on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def get_register_upcoming(ctx: Context, group: GroupArg = None) -> Any:
        """Get what is coming up in the member records (needs mitglieder.lesen): birthdays
        (only of people who agreed to it) and membership anniversaries of the next days, the
        number of honours falling due this year, qualification proofs that end soon and, with the
        matching rights, expiring SEPA mandates (mitglieder.beitraege), open notices of changed
        data (mitglieder.bearbeiten) and people whose retention period is over
        (mitglieder.einrichten)."""
        return await call(ctx, group, "GET", f"{BASE}/upcoming")

    @server.tool(annotations=READ)
    async def get_register_list(
        ctx: Context,
        kind: Annotated[
            ListKind,
            Field(
                description="`address`, `phone`, `birthdays`, `anniversaries`, `areas` or "
                "`report` (association report: members by status, age and gender)"
            ),
        ],
        search: Annotated[str, Field(max_length=200, description="Words of the search")] = "",
        status: Annotated[str | None, Field(description="UUID of a status to filter by")] = None,
        area: Annotated[str | None, Field(description="UUID of an area to filter by")] = None,
        function: Annotated[str | None, Field(description="UUID of a function")] = None,
        instrument: Annotated[str | None, Field(description="UUID of an instrument")] = None,
        on: Annotated[
            str | None, Field(description="Reference day (YYYY-MM-DD), today when left out")
        ] = None,
        first: Annotated[
            str | None, Field(description="First day of the period (YYYY-MM-DD), for birthdays")
        ] = None,
        last: Annotated[
            str | None, Field(description="Last day of the period (YYYY-MM-DD)")
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """Get one list of the member records as a table (needs mitglieder.lesen): addresses,
        phone numbers (only those shared with the club or the association), birthdays and
        anniversaries (only of people who agreed), members per area or the association report
        (Verbandsmeldung: members by status, age and gender on the reference day; the gender
        follows the salutation). Bank data and memos never appear. The files for printing (CSV,
        PDF) are downloads and not available through the assistant."""
        params = {
            "q": search,
            "status": status,
            "area": area,
            "function": function,
            "instrument": instrument,
            "on": on,
            "first": first,
            "last": last,
        }
        return await call(
            ctx,
            group,
            "GET",
            f"{BASE}/lists/{kind}",
            {key: value for key, value in params.items() if value},
        )

    @server.tool(annotations=READ)
    async def get_register_privacy(ctx: Context, group: GroupArg = None) -> Any:
        """Get the retention settings of the member records and the people whose retention period
        is over (needs mitglieder.einrichten): months after leaving and after death, whether the
        chronicle stays, and who is due for erasure."""
        return await call(ctx, group, "GET", f"{BASE}/privacy")

    @server.tool(annotations=WRITE)
    async def set_register_privacy(
        ctx: Context,
        left_months: Annotated[
            int, Field(description="Months after leaving until the data may be erased, 1 to 240")
        ],
        deceased_months: Annotated[
            int | None,
            Field(description="Months after death, 1 to 600; leave out for never"),
        ] = None,
        keep_chronicle: Annotated[
            bool,
            Field(
                description="true: name, member number, honours and periods stay after an "
                "erasure; false: the whole record is deleted"
            ),
        ] = False,
        group: GroupArg = None,
    ) -> Any:
        """Save the retention settings of the member records (needs mitglieder.einrichten): they
        replace all three values and decide who is due for erasure (see get_register_privacy)."""
        body = {
            "left_months": left_months,
            "deceased_months": deceased_months,
            "keep_chronicle": keep_chronicle,
        }
        return await call(ctx, group, "PUT", f"{BASE}/privacy", body=body)

    @server.tool(annotations=DELETE)
    async def erase_register_person(
        ctx: Context,
        person_id: Annotated[
            str, Field(description="UUID of the person (see get_register_privacy)")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Erase the personal data of a person whose retention period is over (needs
        mitglieder.einrichten). It cannot be undone: contacts, bank data, consents, qualifications
        and the photo go, and with keep_chronicle off the whole record. With dry_run=true
        (default) it only says whether the person is due; call again with dry_run=false after the
        user agreed."""
        privacy = await call(ctx, group, "GET", f"{BASE}/privacy")
        due = next((row for row in privacy["due"] if row["person_id"] == person_id), None)
        if dry_run:
            return plan(
                would_erase=due,
                due=due is not None,
                keep_chronicle=privacy["retention"]["keep_chronicle"],
            )
        if due is None:
            raise refuse(409, "Die Frist dieser Person ist noch nicht abgelaufen.")
        await call(ctx, group, "POST", f"{BASE}/privacy/{person_id}/erase")
        return done(erased=due)

    @server.tool(annotations=READ)
    async def get_register_bank_log(
        ctx: Context,
        page: Annotated[int, Field(ge=1, le=100000, description="Page number from 1")] = 1,
        group: GroupArg = None,
    ) -> Any:
        """Get who looked at or changed bank data, newest first, page by page (needs
        mitglieder.protokoll). An entry names the member number, the user and the action
        (view, change, delete, information) and never a bank value."""
        return await call(ctx, group, "GET", f"{BASE}/bank-log", {"page": page})

    @server.tool(annotations=READ)
    async def get_register_lineup(
        ctx: Context,
        on: Annotated[
            str | None, Field(description="Reference day (YYYY-MM-DD), today when left out")
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """Get how many people play each instrument on a day (needs mitglieder.lesen): the
        total, those for whom it is the main instrument and those without a login."""
        return await call(ctx, group, "GET", f"{BASE}/lineup", {"on": on} if on else None)

    @server.tool(annotations=READ)
    async def get_register_person_history(
        ctx: Context,
        person_id: Annotated[str, Field(description="UUID of the person")],
        event: Annotated[str | None, Field(max_length=32, description="Only this event")] = None,
        page: Annotated[int, Field(ge=1, le=10000, description="Page number from 1")] = 1,
        group: GroupArg = None,
    ) -> Any:
        """Get the history of a person in the member records, newest first (needs
        mitglieder.bearbeiten): who changed what and when, with the events of every group of
        the club."""
        params: dict[str, Any] = {"page": page}
        if event:
            params["event"] = event
        return await call(ctx, group, "GET", f"{BASE}/people/{person_id}/events", params)

    @server.tool(annotations=WRITE)
    async def add_register_person_correction(
        ctx: Context,
        person_id: Annotated[str, Field(description="UUID of the person")],
        data: CorrectionInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a correction note to the history of a person in the member records (needs
        mitglieder.bearbeiten). Earlier events stay unchanged. With dry_run=true (default) it
        only shows the note; call again with dry_run=false to write it."""
        body = dump(data)
        if dry_run:
            return plan(person_id=person_id, would_add=body)
        event = await call(ctx, group, "POST", f"{BASE}/people/{person_id}/events", body=body)
        return done(event=event)
