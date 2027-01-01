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
the access to bank data (the log holds no bank value), ``set_register_privacy`` saves the settings
(#960). Deleting a person or erasing one who is due is locked for the assistant and has no tool
(#1078); ``check_register_person_erasure`` tells what it would touch in other modules (#1152).
``get_register_lineup`` the people per instrument on a day, ``get_register_person_history`` the
history of a person (#928) and ``add_register_person_correction`` adds a note to it (#960).

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.history.views import CorrectionInput
from tutti.mcp_server.inventory_common import done, dump, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

BASE = "/register"
ListKind = Literal[
    "address", "phone", "birthdays", "round_birthdays", "anniversaries", "areas", "report"
]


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
                description="`address`, `phone`, `birthdays`, `round_birthdays` (50, 60, 70, then "
                "every fifth, of a calendar year), `anniversaries`, `areas` or `report` "
                "(association report: members by status, age and gender)"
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
        year: Annotated[
            int | None,
            Field(description="Calendar year, only for `round_birthdays`, this year when left out"),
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
            "status_id": status,
            "area_id": area,
            "function_id": function,
            "instrument_id": instrument,
            "on": on,
            "starts_on": first,
            "ends_on": last,
            "year": year,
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
        chronicle stays, and who is due for erasure. left_on_unknown names those who left or
        died on a day nobody knows: no period runs for them until the day, if need be an estimated
        one, is entered at their status."""
        return await call(ctx, group, "GET", f"{BASE}/privacy")

    @server.tool(annotations=WRITE)
    async def set_register_privacy(
        ctx: Context,
        left_months: Annotated[
            int,
            Field(
                ge=1,
                le=240,
                description="Months after leaving until the data may be erased, 1 to 240",
            ),
        ],
        deceased_months: Annotated[
            int | None,
            Field(ge=1, le=600, description="Months after death, 1 to 600; leave out for never"),
        ] = None,
        keep_chronicle: Annotated[
            bool,
            Field(
                description="true (default): name, member number, honours and periods stay "
                "after an erasure; false: the whole record is deleted"
            ),
        ] = True,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save the retention settings of the member records (needs mitglieder.einrichten): they
        replace all three values and decide who is due for erasure (see get_register_privacy). With
        dry_run=true (default) it only shows the stored settings and the new ones."""
        body = {
            "left_months": left_months,
            "deceased_months": deceased_months,
            "keep_chronicle": keep_chronicle,
        }
        if dry_run:
            current = await call(ctx, group, "GET", f"{BASE}/privacy")
            return plan(settings=current["retention"], would_set=body)
        return done(settings=await call(ctx, group, "PUT", f"{BASE}/privacy", body=body))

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
    async def check_register_person_erasure(
        ctx: Context,
        person_id: Annotated[str, Field(description="UUID of the person")],
        group: GroupArg = None,
    ) -> Any:
        """Tell what deleting a person of the member records, or erasing their data once the
        retention period is over, would touch in other modules (needs mitglieder.bearbeiten or
        mitglieder.einrichten): open loans, which block it until everything is back or written
        off (`blocked`), closed loans that lose name and contact, helper cards that are emptied,
        birthdays of the committee that are deleted. Loans that only have the same name are a hint
        (`stays`), they are not changed. Without the right in the other module only the number is
        told. Changes nothing; the deletion itself is done in the app by a member."""
        return await call(ctx, group, "GET", f"{BASE}/people/{person_id}/erasure")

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
