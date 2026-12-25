# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server to change and delete single parts of a shift plan (#863).

``shift_tools.py`` enters a whole plan (days, areas, shifts, people). Here is what is left to do
with one part of it: read a shift, change or delete a day, an area, a shift, a filled place or a
duty ("verantwortlich", first, last).

The API reaches days, areas, places and duties only through their id, so a dry run could not name
them. Each tool therefore takes the ``project_id`` as well, reads the shift plan of the project
and names the part as the plan shows it (day, area, time, person). An id the plan does not have
is a 404, like an id of another group.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
checks the right of the real run first (``organisation.schichten``). As in ``tools.py`` the
docstring of each tool is its description for the assistant and has no ``:param`` lines; the
parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.edit_common import (
    Require,
    changed_body,
    delete_entry,
    loaded,
    patch_entry,
)
from tutti.mcp_server.inventory_common import DELETE, refuse
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    ProjectIdArg,
)
from tutti.mcp_server.shift_tools import SHIFTS_RIGHT, span_text
from tutti.modules.organisation.shift_api import (
    ShiftAreaPatch,
    ShiftAssignmentPatch,
    ShiftDayPatch,
    ShiftPatch,
)

ShiftIdArg = Annotated[uuid.UUID, Field(description="UUID of the shift (see get_shift_plan)")]
VersionArg = Annotated[
    int | None,
    Field(description="Version of the shift read (see get_shift); another one answers 409"),
]
DayIdArg = Annotated[uuid.UUID, Field(description="UUID of the day (see get_shift_plan)")]
AreaIdArg = Annotated[uuid.UUID, Field(description="UUID of the area (see get_shift_plan)")]
AssignmentIdArg = Annotated[
    uuid.UUID,
    Field(description="assignment_id of the place in get_shift_plan (a person in a shift)"),
]
DutyIdArg = Annotated[uuid.UUID, Field(description="id of the duty in get_shift_plan (duties)")]


class PlanIndex:
    """The parts of a shift plan by id, with the names that describe them."""

    def __init__(self, plan: dict[str, Any]) -> None:
        """Indexes a plan.

        :param plan: Answer of ``GET /projects/{id}/shift-plan``.
        """
        self.plan = plan
        self.days = {day["id"]: day for day in plan["days"]}
        self.areas = {area["id"]: area for area in plan["areas"]}
        self.shifts = {shift["id"]: shift for shift in plan["shifts"]}
        self.roles = {role["id"]: role for role in plan["roles"]}
        self.assignments = {
            entry["id"]: (shift, entry)
            for shift in plan["shifts"]
            for entry in shift["assignments"]
        }

    def day(self, wanted: uuid.UUID) -> dict[str, Any]:
        """Finds a day of the plan.

        :param wanted: Id of the day.
        :return: The day (``ShiftDayOut``).
        :raises ToolError: 404 for a day the plan does not have.
        """
        return self._find(self.days, wanted, "Der Tag")

    def area(self, wanted: uuid.UUID) -> dict[str, Any]:
        """Finds an area of the plan.

        :param wanted: Id of the area.
        :return: The area (``ShiftAreaOut``).
        :raises ToolError: 404 for an area the plan does not have.
        """
        return self._find(self.areas, wanted, "Der Bereich")

    def shift(self, wanted: uuid.UUID) -> dict[str, Any]:
        """Finds a shift of the plan.

        :param wanted: Id of the shift.
        :return: The shift (``ShiftOut``).
        :raises ToolError: 404 for a shift the plan does not have.
        """
        return self._find(self.shifts, wanted, "Die Schicht")

    def role(self, wanted: uuid.UUID) -> dict[str, Any]:
        """Finds a duty of the plan.

        :param wanted: Id of the duty.
        :return: The duty (``ShiftRoleOut``).
        :raises ToolError: 404 for a duty the plan does not have.
        """
        return self._find(self.roles, wanted, "Die Aufgabe")

    def assignment(self, wanted: uuid.UUID) -> tuple[dict[str, Any], dict[str, Any]]:
        """Finds a filled place of the plan.

        :param wanted: Id of the place.
        :return: The shift and the place (``ShiftAssignmentOut``).
        :raises ToolError: 404 for a place the plan does not have.
        """
        return self._find(self.assignments, wanted, "Der Platz")

    def name_shift(self, shift: dict[str, Any]) -> dict[str, Any]:
        """Names a shift as the plan shows it.

        :param shift: A ``ShiftOut``.
        :return: Id, day, area, time, label, places needed and the people in it.
        """
        return {
            "id": shift["id"],
            "day": self.days[shift["day_id"]]["day"],
            "area": self.areas[shift["area_id"]]["name"],
            "time": span_text(shift["start_time"], shift["end_time"], shift["until_close"]),
            "label": shift["label"],
            "needed": shift["needed"],
            "people": [entry["name"] for entry in shift["assignments"]],
            "version": shift["version"],
        }

    def name_day(self, day: dict[str, Any]) -> dict[str, Any]:
        """Names a day with the number of shifts on it.

        :param day: A ``ShiftDayOut``.
        :return: Id, date, kind, title and the shifts of the day.
        """
        shifts = [shift for shift in self.shifts.values() if shift["day_id"] == day["id"]]
        return {**{key: day[key] for key in ("id", "day", "kind", "title")}, "shifts": len(shifts)}

    def name_area(self, area: dict[str, Any]) -> dict[str, Any]:
        """Names an area with the number of shifts in it.

        :param area: A ``ShiftAreaOut``.
        :return: Id, name, colour and the shifts of the area.
        """
        shifts = [shift for shift in self.shifts.values() if shift["area_id"] == area["id"]]
        return {**{key: area[key] for key in ("id", "name", "color")}, "shifts": len(shifts)}

    def name_role(self, role: dict[str, Any]) -> dict[str, Any]:
        """Names a duty with its day and area.

        :param role: A ``ShiftRoleOut``.
        :return: Id, day, area, kind, name of the person and function.
        """
        area = self.areas.get(role["area_id"]) if role["area_id"] else None
        return {
            "id": role["id"],
            "day": self.days[role["day_id"]]["day"],
            "area": area["name"] if area else None,
            "kind": role["kind"],
            "name": role["name"],
            "role": role["role"],
        }

    @staticmethod
    def _find(table: dict[Any, Any], wanted: uuid.UUID, what: str) -> Any:
        """Looks an id up.

        :param table: Entries by id.
        :param wanted: Id to find.
        :param what: German noun with article for the error.
        :return: The entry.
        :raises ToolError: 404 when the plan does not have it.
        """
        found = table.get(str(wanted))
        if found is None:
            raise refuse(404, f"{what} gibt es im Schichtplan dieses Projekts nicht.")
        return found


def register_shift_edit_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools for single parts of a shift plan on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing it previews.
    """

    async def refuse_bring_categories(
        ctx: Context, group: str | None, project_id: uuid.UUID, day: dict[str, Any]
    ) -> None:
        """Refuses a dry run for a day whose list to bring still has categories, like the real run.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: Id of the project.
        :param day: The day (``ShiftDayOut``).
        :raises ToolError: 409 naming the categories.
        """
        listed = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/bring-list")
        for entry in listed["days"]:
            if entry["id"] == day["id"] and entry["categories"]:
                names = ", ".join(category["name"] for category in entry["categories"])
                raise refuse(
                    409,
                    f"Die Mitbringliste hat an diesem Tag noch Kategorien ({names}). "
                    "Zuerst löschen oder auf einen anderen Tag legen.",
                )

    async def index_of(ctx: Context, group: str | None, project_id: uuid.UUID) -> PlanIndex:
        """Reads the shift plan of a project.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: The project.
        :return: The indexed plan.
        :raises ToolError: 404 for a project of another group.
        """
        return PlanIndex(await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/shift-plan"))

    @server.tool(annotations=READ)
    async def get_shift(ctx: Context, shift_id: ShiftIdArg, group: GroupArg = None) -> Any:
        """Get one shift with its places: time, area, places needed, the people in it with their
        own times and "vorläufig" marks, the figures and its version (send it back on changes to
        notice another change in between)."""
        return await call(ctx, group, "GET", f"{BASE}/shifts/{shift_id}")

    # --- Days and areas --------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def update_shift_day(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_day_id: DayIdArg,
        data: ShiftDayPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a day of a shift plan: its date, kind (setup, event, teardown) or title
        (needs organisation.schichten); only the fields sent change."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(plan.day(shift_day_id)),
            name=plan.name_day,
            noun="day",
            path=f"{BASE}/shift-days/{shift_day_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_shift_day(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_day_id: DayIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a day of a shift plan with its shifts, places and duties (needs
        organisation.schichten). 409 while the list to bring has categories on the day. With
        dry_run=true (default) it only names the day and counts its shifts."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        day = plan.day(shift_day_id)
        if dry_run:
            await refuse_bring_categories(ctx, group, project_id, day)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(day),
            name=plan.name_day,
            path=f"{BASE}/shift-days/{shift_day_id}",
            dry_run=dry_run,
            hint=f"Mit dem Tag gehen {plan.name_day(day)['shifts']} Schichten samt Plätzen und "
            "Aufgaben verloren.",
        )

    @server.tool(annotations=WRITE)
    async def update_shift_area(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_area_id: AreaIdArg,
        data: ShiftAreaPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an area of a shift plan: name, position, colour (blau, orange, gruen,
        akzent), place and hint for the info sheets (needs organisation.schichten); only the
        fields sent change."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(plan.area(shift_area_id)),
            name=plan.name_area,
            noun="area",
            path=f"{BASE}/shift-areas/{shift_area_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_shift_area(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_area_id: AreaIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an area of a shift plan with its shifts, places and responsible people
        (needs organisation.schichten). With dry_run=true (default) it only names the area and
        counts its shifts."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        area = plan.area(shift_area_id)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(area),
            name=plan.name_area,
            path=f"{BASE}/shift-areas/{shift_area_id}",
            dry_run=dry_run,
            hint=f"Mit dem Bereich gehen {plan.name_area(area)['shifts']} Schichten samt Plätzen "
            "und Verantwortlichen verloren.",
        )

    # --- Shifts and places -----------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def update_shift(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_id: ShiftIdArg,
        data: ShiftPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a shift: day, area, times on quarter hours, until_close, places needed or
        label (needs organisation.schichten); only the fields sent change, the places stay.
        Send version (see get_shift) to get a 409 when someone changed the shift meanwhile."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(plan.shift(shift_id)),
            name=plan.name_shift,
            noun="shift",
            path=f"{BASE}/shifts/{shift_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_shift(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_id: ShiftIdArg,
        version: VersionArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a shift with its places (needs organisation.schichten). Send version (see
        get_shift) to get a 409 when someone changed the shift meanwhile. With dry_run=true
        (default) it only names the shift and the people in it."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        shift = plan.shift(shift_id)
        people = len(shift["assignments"])
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(shift),
            name=plan.name_shift,
            path=f"{BASE}/shifts/{shift_id}",
            dry_run=dry_run,
            hint=f"{people} Plätze sind besetzt und würden frei." if people else None,
            params={"version": version},
        )

    @server.tool(annotations=WRITE)
    async def update_shift_assignment(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_assignment_id: AssignmentIdArg,
        data: ShiftAssignmentPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a filled place of a shift: own time inside the shift, tentative ("vorläufig",
        shown with a "?"), or for a placeholder its name and places (needs
        organisation.schichten); only the fields sent change. Send version (the shift's) to get
        a 409 when someone changed it meanwhile."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        shift, entry = plan.assignment(shift_assignment_id)

        def name(current: dict[str, Any]) -> dict[str, Any]:
            return {"assignment_id": current["id"], "name": current["name"], **_where(plan, shift)}

        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(entry),
            name=name,
            noun="assignment",
            result_noun="shift",
            path=f"{BASE}/shift-assignments/{shift_assignment_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def remove_shift_assignment(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_assignment_id: AssignmentIdArg,
        version: VersionArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Free a place of a shift: the person leaves the shift, the person stays in the card
        index (needs organisation.schichten). With dry_run=true (default) it only names the
        person and the shift. Send version (the shift's) to get a 409 when someone changed it
        meanwhile."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        shift, entry = plan.assignment(shift_assignment_id)

        def name(current: dict[str, Any]) -> dict[str, Any]:
            return {"assignment_id": current["id"], "name": current["name"], **_where(plan, shift)}

        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(entry),
            name=name,
            path=f"{BASE}/shift-assignments/{shift_assignment_id}",
            dry_run=dry_run,
            params={"version": version},
        )

    @server.tool(annotations=DELETE)
    async def delete_shift_duty(
        ctx: Context,
        project_id: ProjectIdArg,
        shift_role_id: DutyIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a duty of a day (responsible for an area, first, last; needs
        organisation.schichten). With dry_run=true (default) it only names the duty."""
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await index_of(ctx, group, project_id)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=SHIFTS_RIGHT,
            load=loaded(plan.role(shift_role_id)),
            name=plan.name_role,
            path=f"{BASE}/shift-roles/{shift_role_id}",
            dry_run=dry_run,
        )


def _where(plan: PlanIndex, shift: dict[str, Any]) -> dict[str, Any]:
    """Names the shift a place belongs to.

    :param plan: The indexed plan.
    :param shift: The shift of the place.
    :return: ``shift`` with day, area and time.
    """
    named = plan.name_shift(shift)
    return {"shift": {key: named[key] for key in ("id", "day", "area", "time")}}
