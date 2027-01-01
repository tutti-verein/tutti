# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the setup of the committee module (#864): offices, line-up, rubrics,
templates and the settings.

``committee_tools.py`` and ``bylaw_tools.py`` cover the daily work (meetings, minutes, tasks,
decisions, regulations). Here is what a committee sets up once and changes rarely: the offices
and their history, the line-up (seats), the rubrics of the agenda, the meeting templates, and the
settings of the offices and of the reminders, plus reading the settings of signing.

Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: reading needs ``ausschuss.lesen``, everything that changes needs ``ausschuss.vorlagen``
(403 without it), an object of another group is a 404 and a value that breaks a rule a 422. Tools
that change data run as a dry run unless the assistant passes ``dry_run=false``; a dry run reads
what it names and shows what would be written, so deleting takes two calls. Roles and rights are
never changed here: the offices and the line-up grant no rights, and roles are read only through
MCP (#865).

Locked for the assistant (``refuse_assistant``, #602): what the group allows when somebody signs
(``PUT /signing-settings``) and signing itself (``POST /meetings/{meeting_id}/signatures``) stay
with a member in Tutti. ``get_committee_signing_settings`` only reads.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold
from tutti.mcp_server.shift_tools import Require
from tutti.modules.ausschuss.offices_api import OfficeInput, OfficePatch, OfficeSettingsBody
from tutti.modules.ausschuss.reminders_api import CommitteeReminderSettingsBody
from tutti.modules.ausschuss.setup_api import (
    CommitteeTemplateCopyInput,
    CommitteeTemplateInput,
    CommitteeTemplatePatch,
    RubricInput,
    RubricPatch,
    SeatInput,
    SeatPatch,
)

BASE = "/committee"
DRY_RUN_NOTE = "Nichts geschrieben. Zum Ausführen noch einmal mit dry_run=false aufrufen."
# Fields that name an object in a plan, in the order they are looked for
NAME_KEYS = ("id", "name", "title", "display_name", "function", "short_name")

OfficeIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the office (see list_committee_offices)")
]
SeatIdArg = Annotated[uuid.UUID, Field(description="UUID of the seat (see list_committee_seats)")]
RubricArg = Annotated[
    str, Field(description="UUID or name of the rubric (see list_committee_rubrics)")
]
TemplateArg = Annotated[
    str, Field(description="UUID or name of the template (see list_committee_templates)")
]
OrderArg = Annotated[
    list[uuid.UUID],
    Field(
        max_length=500,
        description="Ids in the wanted order; what is not listed follows in its old order",
    ),
]


def planned(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a dry run with the usual note that nothing was written.

    :param fields: What would be written, with the object it concerns.
    :return: The answer of ``plan`` with ``note``.
    """
    return plan(note=DRY_RUN_NOTE, **fields)


def named(entry: dict[str, Any], *extra: str) -> dict[str, Any]:
    """Shortens an object of the API to what names it in a plan.

    :param entry: An object of the API.
    :param extra: Further fields to keep.
    :return: The id, the name-like fields that exist and the extra fields.
    """
    keys = [key for key in (*NAME_KEYS, *extra) if key in entry]
    return {key: entry[key] for key in dict.fromkeys(keys) if entry[key] is not None}


def pick(rows: list[dict[str, Any]], wanted: uuid.UUID | str, what: str) -> dict[str, Any]:
    """Finds an object by its id in a list the API returned.

    :param rows: The list of the API.
    :param wanted: The id.
    :param what: What was asked for, e.g. ``Das Amt``, for the message of a miss.
    :return: The object.
    :raises ToolError: 404 like the API when the group has no such object.
    """
    for row in rows:
        if str(row["id"]) == str(wanted):
            return row
    raise refuse(404, f"{what} gibt es in dieser Gruppe nicht.")


def pick_named(rows: list[dict[str, Any]], wanted: str, what: str) -> dict[str, Any]:
    """Finds an object by its id or its name in a list the API returned.

    :param rows: The list of the API, each entry with ``id`` and ``name``.
    :param wanted: UUID or name as the assistant gives it; the whole name wins over a part.
    :param what: What was asked for, e.g. ``Die Rubrik``.
    :return: The object.
    :raises ToolError: 404 for none, and a message that names all for several matches.
    """
    text = wanted.strip()
    found = [row for row in rows if str(row["id"]) == text.lower()]
    folded = fold(text)
    found = found or [row for row in rows if fold(row["name"]) == folded]
    found = found or [row for row in rows if folded in fold(row["name"])]
    if len(found) == 1:
        return found[0]
    names = ", ".join(f"{row['name']} ({row['id']})" for row in rows) or "keine"
    if not found:
        raise refuse(404, f"{what} „{wanted}“ gibt es nicht. Vorhanden: {names}")
    raise refuse(422, f"{what} „{wanted}“ ist nicht eindeutig. Vorhanden: {names}")


def order_plan(rows: list[dict[str, Any]], ids: list[uuid.UUID]) -> list[str]:
    """Computes the order a sort call would produce, as names.

    :param rows: The objects in their current order, each with ``id``.
    :param ids: The ids as sent: they come first, the rest follows in its old order.
    :return: The names of the new order.
    :raises ToolError: 404 for an id the group does not have, 422 for an id listed twice.
    """
    known = {str(row["id"]): row for row in rows}
    if len(set(ids)) != len(ids):
        raise refuse(422, "Eine Id steht mehrfach in der Reihenfolge.")
    for each in ids:
        if str(each) not in known:
            raise refuse(404, f"Der Eintrag {each} gibt es in dieser Gruppe nicht.")
    first = [known[str(each)] for each in ids]
    rest = [row for row in rows if row["id"] not in {str(each) for each in ids}]
    return [
        str(named(row).get("name") or named(row).get("display_name") or row["id"])
        for row in first + rest
    ]


def register_committee_setup_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the setup tools of the committee module on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the real call.
    """

    async def get(
        ctx: Context, group: str | None, tail: str, params: dict[str, Any] | None = None
    ) -> Any:
        """Reads a route of the committee.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param tail: Path below ``/committee``.
        :param params: Query parameters.
        :return: The JSON of the API.
        :raises ToolError: As ``call``.
        """
        return await call(ctx, group, "GET", f"{BASE}{tail}", params)

    async def write(
        ctx: Context, group: str | None, method: str, tail: str, body: Any = None
    ) -> Any:
        """Writes to a route of the committee.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: ``POST``, ``PATCH``, ``PUT`` or ``DELETE``.
        :param tail: Path below ``/committee``.
        :param body: JSON body.
        :return: The JSON of the API, ``None`` for a delete.
        :raises ToolError: As ``call``.
        """
        return await call(ctx, group, method, f"{BASE}{tail}", None, body)

    async def merged_settings(
        ctx: Context, group: str | None, tail: str, changes: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Reads settings and merges the changes into them, for a route that replaces them whole.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param tail: Path of the settings below ``/committee``.
        :param changes: The fields the assistant sent.
        :return: The settings as they are, and the whole settings with the changes.
        :raises ToolError: When no field was sent.
        """
        if not changes:
            raise ToolError("Keine Änderung angegeben.")
        current = await get(ctx, group, tail)
        return current, {**current, **changes}

    # --- Module and offices ------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_committee_info(ctx: Context, group: GroupArg = None) -> Any:
        """Check whether the committee (Ausschuss) module is on in a group and the member may
        read it (needs ausschuss.lesen); answers 404 when the module is off."""
        return await get(ctx, group, "")

    @server.tool(annotations=READ)
    async def list_committee_offices(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the offices (Ämter, e.g. Vorsitz, Kassier) of the committee in their order, with
        number of places, term, whether the general meeting elects or the committee appoints,
        and how many people hold each now. The holders are the seats (list_committee_seats)."""
        return listed("offices", await get(ctx, group, "/offices"))

    @server.tool(annotations=WRITE)
    async def create_committee_office(
        ctx: Context, data: OfficeInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add an office (Amt) at the end of the order (needs ausschuss.vorlagen). An office
        grants no rights. With dry_run=true (default) it only shows the office."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(office=await write(ctx, group, "POST", "/offices", body))

    @server.tool(annotations=WRITE)
    async def create_default_committee_offices(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add the usual offices of a club that the group does not have yet (needs
        ausschuss.vorlagen); the names follow the language of the request. With dry_run=true
        (default) it only names the offices the group has now."""
        await require(ctx, group, "ausschuss.vorlagen")
        if dry_run:
            existing = await get(ctx, group, "/offices")
            return planned(
                existing=[named(each) for each in existing],
                would_create="the usual offices that are missing",
            )
        return done(created=await write(ctx, group, "POST", "/offices/defaults"))

    @server.tool(annotations=WRITE)
    async def update_committee_office(
        ctx: Context,
        office_id: OfficeIdArg,
        data: OfficePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an office (Amt); only the fields sent change (needs ausschuss.vorlagen). With
        dry_run=true (default) it shows the office as it is and the changes."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        current = pick(await get(ctx, group, "/offices"), office_id, "Das Amt")
        if dry_run:
            return planned(office=named(current), would_change=body)
        return done(office=await write(ctx, group, "PATCH", f"/offices/{office_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_office(
        ctx: Context, office_id: OfficeIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an office (Amt); its seats stay and keep its name as their function (needs
        ausschuss.vorlagen). With dry_run=true (default) it only names the office and how many
        people hold it."""
        await require(ctx, group, "ausschuss.vorlagen")
        current = pick(await get(ctx, group, "/offices"), office_id, "Das Amt")
        if dry_run:
            return planned(would_delete=named(current, "held"))
        await write(ctx, group, "DELETE", f"/offices/{office_id}")
        return done(deleted=named(current))

    @server.tool(annotations=READ)
    async def get_committee_office_hints(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the hints on the occupation of the offices (too many offices for one person,
        chair staffing, auditor in the committee, overstaffed, seats without an office, missing
        roles). They block nothing; an empty list means all is in order."""
        return listed("hints", await get(ctx, group, "/offices/hints"))

    @server.tool(annotations=READ)
    async def list_committee_office_history(
        ctx: Context,
        group: GroupArg = None,
        office_id: Annotated[uuid.UUID | None, Field(description="Only this office")] = None,
        membership_id: Annotated[uuid.UUID | None, Field(description="Only this member")] = None,
    ) -> dict[str, Any]:
        """Tell who held which office when (the chronicle), ended seats included, by start."""
        params = {"office_id": office_id, "membership_id": membership_id}
        rows = await read_all(
            lambda page: get(ctx, group, "/offices/history", page),
            {k: v for k, v in params.items() if v},
        )
        return listed("history", rows)

    @server.tool(annotations=READ)
    async def get_committee_office_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read the settings of the offices: day of the next general meeting (by hand) and
        which hints are on."""
        return await get(ctx, group, "/office-settings")

    @server.tool(annotations=WRITE)
    async def set_committee_office_settings(
        ctx: Context, data: OfficeSettingsBody, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Change the settings of the offices; fields left out stay as they are (needs
        ausschuss.vorlagen). `next_assembly_on` null clears the day. With dry_run=true (default)
        it shows the settings now and after."""
        await require(ctx, group, "ausschuss.vorlagen")
        current, merged = await merged_settings(
            ctx, group, "/office-settings", dump(data, only_set=True)
        )
        if dry_run:
            return planned(current=current, would_set=merged)
        return done(settings=await write(ctx, group, "PUT", "/office-settings", merged))

    # --- Seats ------------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_seats(
        ctx: Context,
        group: GroupArg = None,
        current: Annotated[bool, Field(description="Only seats that have not ended")] = True,
    ) -> dict[str, Any]:
        """List the line-up (Besetzung) of the committee in its order: who holds which seat, with
        function, office, kind (elected, appointed, by-election, acting), term and last day.
        The ids are those of get_committee_seat, update_committee_seat and the like."""
        rows = await get(ctx, group, "/seats", {"current": current})
        return listed("seats", rows)

    @server.tool(annotations=READ)
    async def get_committee_seat(ctx: Context, seat_id: SeatIdArg, group: GroupArg = None) -> Any:
        """Read one seat of the line-up (Besetzung)."""
        return await get(ctx, group, f"/seats/{seat_id}")

    @server.tool(annotations=WRITE)
    async def create_committee_seat(
        ctx: Context, data: SeatInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a seat at the end of the line-up (needs ausschuss.vorlagen): a member
        (membership_id) or a free name. A seat grants no rights. With dry_run=true (default)
        it only shows the seat."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(seat=await write(ctx, group, "POST", "/seats", body))

    @server.tool(annotations=WRITE)
    async def update_committee_seat(
        ctx: Context,
        seat_id: SeatIdArg,
        data: SeatPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a seat; only the fields sent change (needs ausschuss.vorlagen). `ends_on`
        lets somebody step down; sending membership_id or name replaces the person (a member
        becomes a name with name set and membership_id null). With dry_run=true (default) it
        shows the seat as it is and the changes."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        current = await get(ctx, group, f"/seats/{seat_id}")
        if dry_run:
            return planned(seat=named(current, "kind", "ends_on"), would_change=body)
        return done(seat=await write(ctx, group, "PATCH", f"/seats/{seat_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_seat(
        ctx: Context, seat_id: SeatIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a seat; old minutes keep the names they show (needs ausschuss.vorlagen). To let
        somebody step down, set ends_on with update_committee_seat instead. With dry_run=true
        (default) it only names the seat."""
        await require(ctx, group, "ausschuss.vorlagen")
        current = await get(ctx, group, f"/seats/{seat_id}")
        if dry_run:
            return planned(would_delete=named(current, "kind", "ends_on"))
        await write(ctx, group, "DELETE", f"/seats/{seat_id}")
        return done(deleted=named(current))

    @server.tool(annotations=WRITE)
    async def order_committee_seats(
        ctx: Context, ids: OrderArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Sort the line-up: the listed seats come first, the rest follows in its old order
        (needs ausschuss.vorlagen). With dry_run=true (default) it shows the new order."""
        await require(ctx, group, "ausschuss.vorlagen")
        rows = await get(ctx, group, "/seats")
        order = order_plan(rows, ids)
        if dry_run:
            return planned(would_order=order)
        answer = await write(ctx, group, "PUT", "/seats/order", {"ids": [str(i) for i in ids]})
        return done(seats=[named(each) for each in answer])

    @server.tool(annotations=WRITE)
    async def order_committee_offices(
        ctx: Context, ids: OrderArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Sort the offices (Ämter): the listed ones come first, the rest follows in its old
        order (needs ausschuss.vorlagen). With dry_run=true (default) it shows the new order."""
        await require(ctx, group, "ausschuss.vorlagen")
        rows = await get(ctx, group, "/offices")
        order = order_plan(rows, ids)
        if dry_run:
            return planned(would_order=order)
        answer = await write(ctx, group, "PUT", "/offices/order", {"ids": [str(i) for i in ids]})
        return done(offices=[named(each) for each in answer])

    # --- Rubrics ----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_rubrics(
        ctx: Context,
        group: GroupArg = None,
        include_archived: Annotated[bool, Field(description="Also archived rubrics")] = True,
    ) -> dict[str, Any]:
        """List the rubrics of the agenda (Rubriken) in their order, with the number of meetings
        and templates that use each and the members responsible for it."""
        rows = await get(ctx, group, "/rubrics", {"include_archived": include_archived})
        return listed("rubrics", rows)

    @server.tool(annotations=READ)
    async def get_committee_rubric(ctx: Context, rubric: RubricArg, group: GroupArg = None) -> Any:
        """Read one rubric of the agenda (Rubrik) by id or name."""
        return pick_named(await get(ctx, group, "/rubrics"), rubric, "Die Rubrik")

    @server.tool(annotations=WRITE)
    async def create_committee_rubric(
        ctx: Context, data: RubricInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a rubric at the end of the order (needs ausschuss.vorlagen). With dry_run=true
        (default) it only shows the name."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(rubric=await write(ctx, group, "POST", "/rubrics", body))

    @server.tool(annotations=WRITE)
    async def create_default_committee_rubrics(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add the usual rubrics of a club that the group does not have yet (needs
        ausschuss.vorlagen); the names follow the language of the request. With dry_run=true
        (default) it only names the rubrics there are."""
        await require(ctx, group, "ausschuss.vorlagen")
        if dry_run:
            existing = await get(ctx, group, "/rubrics")
            return planned(
                existing=[each["name"] for each in existing],
                would_create="the usual rubrics that are missing",
            )
        return done(created=await write(ctx, group, "POST", "/rubrics/defaults"))

    @server.tool(annotations=WRITE)
    async def update_committee_rubric(
        ctx: Context,
        rubric: RubricArg,
        data: RubricPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename or archive a rubric or set its responsible members; only the fields sent
        change (needs ausschuss.vorlagen). Meetings keep the name they copied. With dry_run=true
        (default) it shows the rubric as it is and the changes."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        current = pick_named(await get(ctx, group, "/rubrics"), rubric, "Die Rubrik")
        if dry_run:
            return planned(rubric=named(current, "archived"), would_change=body)
        return done(rubric=await write(ctx, group, "PATCH", f"/rubrics/{current['id']}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_rubric(
        ctx: Context, rubric: RubricArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a rubric that no meeting and no template uses (needs ausschuss.vorlagen); a
        rubric in use cannot be deleted, archive it with update_committee_rubric instead. With
        dry_run=true (default) it names the rubric and how often it is used."""
        await require(ctx, group, "ausschuss.vorlagen")
        current = pick_named(await get(ctx, group, "/rubrics"), rubric, "Die Rubrik")
        if current.get("meetings") or current.get("templates"):
            raise refuse(
                409,
                "Die Rubrik wird noch von Sitzungen oder Vorlagen genutzt, sie lässt sich nur "
                "archivieren (update_committee_rubric).",
            )
        if dry_run:
            return planned(would_delete=named(current, "meetings", "templates"))
        await write(ctx, group, "DELETE", f"/rubrics/{current['id']}")
        return done(deleted=named(current))

    @server.tool(annotations=WRITE)
    async def order_committee_rubrics(
        ctx: Context, ids: OrderArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Sort the rubrics: the listed ones come first, the rest follows in its old order
        (needs ausschuss.vorlagen). With dry_run=true (default) it shows the new order."""
        await require(ctx, group, "ausschuss.vorlagen")
        rows = await get(ctx, group, "/rubrics")
        order = order_plan(rows, ids)
        if dry_run:
            return planned(would_order=order)
        answer = await write(ctx, group, "PUT", "/rubrics/order", {"ids": [str(i) for i in ids]})
        return done(rubrics=[each["name"] for each in answer])

    # --- Templates --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_templates(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the meeting templates (Vorlagen) of the committee, the default first: name,
        title, place, times, rules of procedure and their rubrics in order."""
        return listed("templates", await get(ctx, group, "/templates"))

    @server.tool(annotations=READ)
    async def get_committee_template(
        ctx: Context, template: TemplateArg, group: GroupArg = None
    ) -> Any:
        """Read one meeting template (Vorlage) by id or name, with its rubrics, building blocks
        and rules."""
        found = pick_named(await get(ctx, group, "/templates"), template, "Die Vorlage")
        return await get(ctx, group, f"/templates/{found['id']}")

    @server.tool(annotations=WRITE)
    async def create_committee_template(
        ctx: Context,
        data: CommitteeTemplateInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a meeting template (Vorlage) with its rubrics in order (needs
        ausschuss.vorlagen); the first template of a group becomes its default. With dry_run=true
        (default) it only shows what would be created."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(template=await write(ctx, group, "POST", "/templates", body))

    @server.tool(annotations=WRITE)
    async def create_general_assembly_template(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Make the template of the general meeting (Mitgliederversammlung) with the fixed points
        of its agenda (needs ausschuss.vorlagen). Idempotent: a group that has one gets it back
        with `created` false. With dry_run=true (default) it says whether it would be made."""
        await require(ctx, group, "ausschuss.vorlagen")
        if dry_run:
            existing = [
                each
                for each in await get(ctx, group, "/templates")
                if each.get("assembly", {}).get("kind") == "general_assembly"
            ]
            return planned(
                existing=[named(each) for each in existing],
                would_create=not existing,
            )
        answer = await write(ctx, group, "POST", "/templates/general-assembly-default")
        return done(**answer)

    @server.tool(annotations=WRITE)
    async def update_committee_template(
        ctx: Context,
        template: TemplateArg,
        data: CommitteeTemplatePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a meeting template; only the fields sent change, `sections` replaces ALL its
        rubrics (needs ausschuss.vorlagen). With dry_run=true (default) it shows the template
        as it is and the changes."""
        await require(ctx, group, "ausschuss.vorlagen")
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        current = pick_named(await get(ctx, group, "/templates"), template, "Die Vorlage")
        if dry_run:
            return planned(template=named(current, "is_default"), would_change=body)
        return done(template=await write(ctx, group, "PATCH", f"/templates/{current['id']}", body))

    @server.tool(annotations=WRITE)
    async def copy_committee_template(
        ctx: Context,
        template: TemplateArg,
        data: CommitteeTemplateCopyInput | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Copy a meeting template with its rubrics; the copy is never the default (needs
        ausschuss.vorlagen). Without a name it is called "<name> (Kopie)". With dry_run=true
        (default) it only names the template and the name of the copy."""
        await require(ctx, group, "ausschuss.vorlagen")
        current = pick_named(await get(ctx, group, "/templates"), template, "Die Vorlage")
        body = dump(data or CommitteeTemplateCopyInput())
        if dry_run:
            return planned(
                template=named(current), copy_name=body["name"] or f"{current['name']} (Kopie)"
            )
        return done(
            template=await write(ctx, group, "POST", f"/templates/{current['id']}/copy", body)
        )

    @server.tool(annotations=DELETE)
    async def delete_committee_template(
        ctx: Context, template: TemplateArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a meeting template; meetings made from it stay (needs ausschuss.vorlagen).
        With dry_run=true (default) it only names the template."""
        await require(ctx, group, "ausschuss.vorlagen")
        current = pick_named(await get(ctx, group, "/templates"), template, "Die Vorlage")
        if dry_run:
            return planned(would_delete=named(current, "is_default"))
        await write(ctx, group, "DELETE", f"/templates/{current['id']}")
        return done(deleted=named(current))

    # --- Settings of reminders and signing --------------------------------------------------

    @server.tool(annotations=READ)
    async def get_committee_reminder_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read whether and when the responsible members get a reminder mail before a meeting
        (on or off, days before, hour)."""
        return await get(ctx, group, "/reminder-settings")

    @server.tool(annotations=WRITE)
    async def set_committee_reminder_settings(
        ctx: Context,
        data: CommitteeReminderSettingsBody,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the reminder settings; fields left out stay as they are (needs
        ausschuss.vorlagen). With dry_run=true (default) it shows the settings now and after."""
        await require(ctx, group, "ausschuss.vorlagen")
        current, merged = await merged_settings(
            ctx, group, "/reminder-settings", dump(data, only_set=True)
        )
        if dry_run:
            return planned(current=current, would_set=merged)
        return done(settings=await write(ctx, group, "PUT", "/reminder-settings", merged))

    @server.tool(annotations=READ)
    async def get_committee_signing_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read what the group allows when minutes are signed: a confirmation without a drawing,
        and collecting the signature of a person without an account on the keeper's device."""
        return await get(ctx, group, "/signing-settings")
