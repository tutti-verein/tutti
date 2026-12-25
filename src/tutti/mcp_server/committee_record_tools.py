# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the records of the committee module (#864): dates, birthdays,
decisions, tasks, topics, documents, project links and the overview.

``committee_tools.py`` plans meetings and writes minutes, ``committee_setup_tools.py`` holds the
setup. Here are the routes that change or delete single records: appointments and birthdays, a
decision (change, delete, link to a project), a task (delete, hand over to a project), a topic of
the topic store (read, change, delete), an agenda item (delete, link to a project, read and take
over the state of the project), a document of a meeting (read, delete), the member's own tasks and
the overview of the committee.

Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: reading needs ``ausschuss.lesen``, writing ``ausschuss.schreiben`` (403 without it), the
own tasks ``ausschuss.eigene``, linking and handing over also the rights of the organisation
(``organisation.lesen`` / ``organisation.schreiben``). Closed minutes are never changed: the API
answers 409 and a tool passes that on. Tools that change data run as a dry run unless the assistant
passes ``dry_run=false``; a dry run reads what it names, so deleting takes two calls.

``take_over_project_status`` writes the state of a linked project as text into the result of an
agenda item. That is no resolution and no locked step: the API does not refuse it for an
assistant, and a person reads the minutes before they are closed.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.committee_setup_tools import named, pick, planned
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.shift_tools import Require
from tutti.models import AppointmentStatus
from tutti.modules.ausschuss.appointments_api import (
    CommitteeAppointmentInput,
    CommitteeAppointmentPatch,
    CommitteeBirthdayInput,
    CommitteeBirthdayPatch,
)
from tutti.modules.ausschuss.decisions_api import CommitteeDecisionPatch
from tutti.modules.ausschuss.mine_api import CommitteeMyTaskPatch
from tutti.modules.ausschuss.project_links import MAX_LINKS
from tutti.modules.ausschuss.project_links_api import (
    CommitteeProjectAdoptInput,
    CommitteeProjectLinkInput,
)
from tutti.modules.ausschuss.topics_api import CommitteeTopicPatch

BASE = "/committee"

AppointmentIdArg = Annotated[uuid.UUID, Field(description="UUID of the appointment")]
BirthdayIdArg = Annotated[uuid.UUID, Field(description="UUID of the birthday")]
DecisionIdArg = Annotated[uuid.UUID, Field(description="UUID of the decision (see list_decisions)")]
TaskIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the task of a meeting (see list_committee_tasks)")
]
TopicIdArg = Annotated[uuid.UUID, Field(description="UUID of the topic (see add_topic)")]
ItemIdArg = Annotated[uuid.UUID, Field(description="UUID of the agenda item (see get_meeting)")]
LinkIdArg = Annotated[uuid.UUID, Field(description="UUID of the link (see the list of links)")]
DocumentIdArg = Annotated[uuid.UUID, Field(description="UUID of the document of a meeting")]
ProjectIdArg = Annotated[
    uuid.UUID,
    Field(description="UUID of a project of the organisation (see list_linkable_projects)"),
]


def register_committee_record_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the record tools of the committee module on the MCP server.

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
        ctx: Context,
        group: str | None,
        method: str,
        tail: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Writes to a route of the committee.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: ``POST``, ``PATCH``, ``PUT`` or ``DELETE``.
        :param tail: Path below ``/committee``.
        :param body: JSON body.
        :param params: Query parameters.
        :return: The JSON of the API, ``None`` for a delete.
        :raises ToolError: As ``call``.
        """
        return await call(ctx, group, method, f"{BASE}{tail}", params, body)

    def changes_of(data: Any) -> dict[str, Any]:
        """Takes the fields the assistant sent from a patch model.

        :param data: A patch model of the API.
        :return: The fields sent.
        :raises ToolError: When none was sent.
        """
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        return body

    async def decision_of(ctx: Context, group: str | None, decision_id: uuid.UUID) -> Any:
        """Finds a decision in the decision book.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param decision_id: The decision.
        :return: The decision of the API.
        :raises ToolError: 404 when the member sees no such decision.
        """
        return pick(
            await read_all(lambda page: get(ctx, group, "/decisions", page)),
            decision_id,
            "Den Beschluss",
        )

    async def task_of(ctx: Context, group: str | None, task_id: uuid.UUID) -> Any:
        """Finds a task of a meeting.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param task_id: The task.
        :return: The task of the API.
        :raises ToolError: 404 when the member sees no such task.
        """
        return pick(
            await read_all(lambda page: get(ctx, group, "/tasks", page)), task_id, "Die Aufgabe"
        )

    # --- Overview and projects to link --------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_committee_overview(ctx: Context, group: GroupArg = None) -> Any:
        """Get what is coming up in the committee (Ausschuss): next meeting, own and overdue
        tasks with totals, invitations, birthdays, the last closed minutes, drafts and the number
        of requested topics. Confidential items are not included for assistants."""
        return await get(ctx, group, "/overview")

    @server.tool(annotations=READ)
    async def list_linkable_projects(
        ctx: Context,
        group: GroupArg = None,
        q: Annotated[str, Field(max_length=100, description="Part of the name")] = "",
    ) -> dict[str, Any]:
        """List the projects of the organisation an agenda item or decision can be linked to,
        running ones first, at most 20 (needs organisation.lesen). Use the id with
        link_item_to_project or link_decision_to_project."""
        return listed("projects", await get(ctx, group, "/linkable-projects", {"q": q}))

    # --- Appointments -----------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_appointments(
        ctx: Context,
        group: GroupArg = None,
        status: Annotated[
            AppointmentStatus | None,
            Field(description="Only this status: open, polling, accepted, declined, cancelled"),
        ] = None,
        from_day: Annotated[
            str | None, Field(description="Only dates that last until this day (YYYY-MM-DD)")
        ] = None,
        to_day: Annotated[
            str | None, Field(description="Only dates that start by this day (YYYY-MM-DD)")
        ] = None,
    ) -> dict[str, Any]:
        """List the appointments and invitations (Termine, Einladungen) of the committee by
        first day, each with hints for collisions with other dates."""
        params = {"status": status, "starts_on": from_day, "ends_on": to_day}
        rows = await read_all(
            lambda page: get(ctx, group, "/appointments", page),
            {k: v for k, v in params.items() if v is not None},
        )
        return listed("appointments", rows)

    @server.tool(annotations=WRITE)
    async def create_committee_appointment(
        ctx: Context,
        data: CommitteeAppointmentInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add an appointment or invitation (Termin, Einladung) (needs ausschuss.schreiben). An
        own date is accepted or cancelled, an invitation starts open. With dry_run=true
        (default) it only shows the entry."""
        await require(ctx, group, "ausschuss.schreiben")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(appointment=await write(ctx, group, "POST", "/appointments", body))

    @server.tool(annotations=WRITE)
    async def update_committee_appointment(
        ctx: Context,
        appointment_id: AppointmentIdArg,
        data: CommitteeAppointmentPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an appointment or invitation; only the fields sent change (needs
        ausschuss.schreiben). The last change wins. With dry_run=true (default) it shows the
        entry as it is and the changes."""
        await require(ctx, group, "ausschuss.schreiben")
        body = changes_of(data)
        current = pick(
            await read_all(lambda page: get(ctx, group, "/appointments", page)),
            appointment_id,
            "Der Termin",
        )
        if dry_run:
            return planned(appointment=named(current, "starts_on", "status"), would_change=body)
        return done(
            appointment=await write(ctx, group, "PATCH", f"/appointments/{appointment_id}", body)
        )

    @server.tool(annotations=DELETE)
    async def delete_committee_appointment(
        ctx: Context,
        appointment_id: AppointmentIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an appointment or invitation; closed minutes keep it in their snapshot (needs
        ausschuss.schreiben). With dry_run=true (default) it only names the entry."""
        await require(ctx, group, "ausschuss.schreiben")
        current = pick(
            await read_all(lambda page: get(ctx, group, "/appointments", page)),
            appointment_id,
            "Der Termin",
        )
        if dry_run:
            return planned(would_delete=named(current, "starts_on", "status"))
        await write(ctx, group, "DELETE", f"/appointments/{appointment_id}")
        return done(deleted=named(current, "starts_on"))

    # --- Birthdays --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_birthdays(
        ctx: Context,
        group: GroupArg = None,
        from_day: Annotated[str | None, Field(description="This day or later (YYYY-MM-DD)")] = None,
        to_day: Annotated[str | None, Field(description="This day or earlier (YYYY-MM-DD)")] = None,
    ) -> dict[str, Any]:
        """List the birthdays the committee looks after (gift, serenade, visitors) by day."""
        params = {"starts_on": from_day, "ends_on": to_day}
        rows = await read_all(
            lambda page: get(ctx, group, "/birthdays", page),
            {k: v for k, v in params.items() if v is not None},
        )
        return listed("birthdays", rows)

    @server.tool(annotations=WRITE)
    async def create_committee_birthday(
        ctx: Context,
        data: CommitteeBirthdayInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a birthday (needs ausschuss.schreiben). With dry_run=true (default) it only shows
        the entry."""
        await require(ctx, group, "ausschuss.schreiben")
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(birthday=await write(ctx, group, "POST", "/birthdays", body))

    @server.tool(annotations=READ)
    async def list_committee_register_birthdays(
        ctx: Context,
        group: GroupArg = None,
        from_day: Annotated[
            str | None, Field(description="First day (YYYY-MM-DD), default today")
        ] = None,
        to_day: Annotated[
            str | None, Field(description="Last day (YYYY-MM-DD), default a year on")
        ] = None,
    ) -> dict[str, Any]:
        """List the round birthdays of the member records that the committee can take over (needs
        ausschuss.schreiben and mitglieder.lesen): only members who consented to "Geburtstag".
        The year of birth is not part of the answer. take_committee_birthday_from_register
        takes one over."""
        await require(ctx, group, "ausschuss.schreiben")
        params = {"starts_on": from_day, "ends_on": to_day}
        rows = await get(
            ctx, group, "/birthdays/register", {k: v for k, v in params.items() if v is not None}
        )
        return listed("birthdays", rows)

    @server.tool(annotations=WRITE)
    async def take_committee_birthday_from_register(
        ctx: Context,
        person_id: Annotated[
            uuid.UUID,
            Field(description="UUID of the record (see list_committee_register_birthdays)"),
        ],
        day: Annotated[
            str, Field(description="Day of the birthday (YYYY-MM-DD) as the list shows it")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take a round birthday of the member records over as a birthday of the committee, where
        gift, serenade and visitors are kept (needs ausschuss.schreiben and mitglieder.lesen).
        With dry_run=true (default) it only names the entry; one that is taken already is
        refused with 409."""
        await require(ctx, group, "ausschuss.schreiben")
        if dry_run:
            offered = await get(
                ctx, group, "/birthdays/register", {"starts_on": day, "ends_on": day}
            )
            entry = next((row for row in offered if row["person_id"] == str(person_id)), None)
            if entry is None:
                raise refuse(404, "Dieser Geburtstag steht nicht in der Liste.")
            if entry["taken"]:
                raise refuse(409, "Dieser Geburtstag steht schon in der Liste.")
            return planned(would_take=entry)
        body = {"person_id": str(person_id), "day": day}
        return done(birthday=await write(ctx, group, "POST", "/birthdays/from-register", body))

    @server.tool(annotations=WRITE)
    async def update_committee_birthday(
        ctx: Context,
        birthday_id: BirthdayIdArg,
        data: CommitteeBirthdayPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a birthday; only the fields sent change (needs ausschuss.schreiben). With
        dry_run=true (default) it shows the entry as it is and the changes."""
        await require(ctx, group, "ausschuss.schreiben")
        body = changes_of(data)
        current = pick(
            await read_all(lambda page: get(ctx, group, "/birthdays", page)),
            birthday_id,
            "Der Geburtstag",
        )
        if dry_run:
            return planned(birthday=named(current, "day"), would_change=body)
        return done(birthday=await write(ctx, group, "PATCH", f"/birthdays/{birthday_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_birthday(
        ctx: Context, birthday_id: BirthdayIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a birthday; only minutes closed before 2026-12-23 still show it (needs
        ausschuss.schreiben). With dry_run=true (default) it only names the entry."""
        await require(ctx, group, "ausschuss.schreiben")
        current = pick(
            await read_all(lambda page: get(ctx, group, "/birthdays", page)),
            birthday_id,
            "Der Geburtstag",
        )
        if dry_run:
            return planned(would_delete=named(current, "day"))
        await write(ctx, group, "DELETE", f"/birthdays/{birthday_id}")
        return done(deleted=named(current, "day"))

    # --- Decisions --------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def update_committee_decision(
        ctx: Context,
        decision_id: DecisionIdArg,
        data: CommitteeDecisionPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a decision (Beschluss); only the fields sent change, the number stays (needs
        ausschuss.schreiben). Only `replaces_ids` also works after the minutes are closed, every
        other field needs open minutes (409). Adopting a change of the statute from a decision is
        not possible for the assistant. With dry_run=true (default) it shows the decision as it
        is and the changes."""
        await require(ctx, group, "ausschuss.schreiben")
        body = changes_of(data)
        current = await decision_of(ctx, group, decision_id)
        if dry_run:
            return planned(
                decision=named(current, "text", "number", "result", "meeting_day"),
                would_change=body,
            )
        return done(decision=await write(ctx, group, "PATCH", f"/decisions/{decision_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_decision(
        ctx: Context, decision_id: DecisionIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a decision (Beschluss) of open minutes (needs ausschuss.schreiben); the API
        refuses one with a number (closed minutes) with 409. With dry_run=true (default) it only
        names the decision."""
        await require(ctx, group, "ausschuss.schreiben")
        current = await decision_of(ctx, group, decision_id)
        if current.get("number"):
            raise refuse(409, "Der Beschluss hat eine Nummer, sein Protokoll ist abgeschlossen.")
        if dry_run:
            return planned(would_delete=named(current, "text", "number", "meeting_day"))
        await write(ctx, group, "DELETE", f"/decisions/{decision_id}")
        return done(deleted=named(current, "text", "number"))

    @server.tool(annotations=READ)
    async def list_decision_links(
        ctx: Context, decision_id: DecisionIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the projects of the organisation a decision is linked to. Without
        organisation.lesen a link shows no title."""
        return listed("links", await get(ctx, group, f"/decisions/{decision_id}/links"))

    @server.tool(annotations=WRITE)
    async def link_decision_to_project(
        ctx: Context,
        decision_id: DecisionIdArg,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link a decision to a project of the organisation (needs ausschuss.schreiben and
        organisation.lesen, open minutes); it then shows in the project under "Besprochen im
        Ausschuss". With dry_run=true (default) it names decision and project."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.lesen")
        current = await decision_of(ctx, group, decision_id)
        if dry_run:
            return planned(decision=named(current, "text"), would_link_project=str(project_id))
        body = dump(CommitteeProjectLinkInput(project_id=project_id))
        return done(link=await write(ctx, group, "POST", f"/decisions/{decision_id}/links", body))

    @server.tool(annotations=DELETE)
    async def unlink_decision_from_project(
        ctx: Context,
        decision_id: DecisionIdArg,
        link_id: LinkIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the link between a decision and a project (needs ausschuss.schreiben and
        organisation.lesen, open minutes). With dry_run=true (default) it only names the link."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.lesen")
        link = pick(
            await get(ctx, group, f"/decisions/{decision_id}/links"), link_id, "Die Verknüpfung"
        )
        if dry_run:
            return planned(would_delete=link)
        await write(ctx, group, "DELETE", f"/decisions/{decision_id}/links/{link_id}")
        return done(deleted=link)

    # --- Tasks ------------------------------------------------------------------------------

    @server.tool(annotations=DELETE)
    async def delete_committee_task(
        ctx: Context, task_id: TaskIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a task of a meeting with its people (needs ausschuss.schreiben); closed minutes
        keep it in their snapshot, the API answers 409 while the minutes are closed. To end a task
        use update_committee_task with status done or dropped. With dry_run=true (default) it only
        names the task."""
        await require(ctx, group, "ausschuss.schreiben")
        current = await task_of(ctx, group, task_id)
        if dry_run:
            return planned(would_delete=named(current, "status", "due_on", "meeting_day"))
        await write(ctx, group, "DELETE", f"/tasks/{task_id}")
        return done(deleted=named(current))

    @server.tool(annotations=WRITE)
    async def hand_over_committee_task(
        ctx: Context,
        task_id: TaskIdArg,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Hand an open task over to a project of the organisation (needs ausschuss.schreiben and
        organisation.schreiben): a new task with the same title and due day for the first person
        of the task is made there, the committee task becomes done and keeps the reference. The
        later changes of the new task do not come back. With dry_run=true (default) it names task
        and project."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.schreiben")
        current = await task_of(ctx, group, task_id)
        if dry_run:
            return planned(
                task=named(current, "status", "due_on"), would_hand_over_to_project=str(project_id)
            )
        body = {"project_id": str(project_id)}
        return done(task=await write(ctx, group, "POST", f"/tasks/{task_id}/handover", body))

    # --- Own tasks --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_my_committee_tasks(ctx: Context, group: GroupArg = None) -> Any:
        """List the member's own tasks from the committee minutes (needs ausschuss.eigene): open
        and in progress with the next due first, and those done in the last 14 days."""
        return await get(ctx, group, "/mine/tasks")

    @server.tool(annotations=WRITE)
    async def update_my_committee_task(
        ctx: Context,
        task_id: Annotated[uuid.UUID, Field(description="UUID of the member's own task")],
        data: CommitteeMyTaskPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the status (open, in_progress, done) and the note of the member's own task (needs
        ausschuss.eigene); `dropped` is for the committee. With dry_run=true (default) it shows
        the task as it is and the changes."""
        await require(ctx, group, "ausschuss.eigene")
        body = changes_of(data)
        mine = await get(ctx, group, "/mine/tasks")
        known = [*mine["open"], *mine["recently_done"]]
        current = next((each for each in known if str(each["id"]) == str(task_id)), None)
        if dry_run:
            if current is None:
                return planned(
                    task=str(task_id),
                    would_change=body,
                    warning=(
                        "Die Aufgabe steht nicht unter den offenen und den zuletzt erledigten "
                        "Aufgaben; erst der Aufruf mit dry_run=false zeigt, ob Tutti sie ändert."
                    ),
                )
            return planned(task=named(current, "status", "due_on"), would_change=body)
        return done(task=await write(ctx, group, "PATCH", f"/mine/tasks/{task_id}", body))

    # --- Topics -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_committee_topic(
        ctx: Context, topic_id: TopicIdArg, group: GroupArg = None
    ) -> Any:
        """Read a topic of the topic store (Themenspeicher) with its course through the
        meetings, newest first."""
        return await get(ctx, group, f"/topics/{topic_id}")

    @server.tool(annotations=WRITE)
    async def update_committee_topic(
        ctx: Context,
        topic_id: TopicIdArg,
        data: CommitteeTopicPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a topic; only the fields sent change (needs ausschuss.schreiben). `status` can
        only be requested (take a finished topic back) or done (settle it); a scheduled topic
        cannot be changed by hand. With dry_run=true (default) it shows the topic as it is and
        the changes."""
        await require(ctx, group, "ausschuss.schreiben")
        body = changes_of(data)
        current = await get(ctx, group, f"/topics/{topic_id}")
        if dry_run:
            return planned(topic=named(current, "status", "wanted_for"), would_change=body)
        return done(topic=await write(ctx, group, "PATCH", f"/topics/{topic_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_topic(
        ctx: Context, topic_id: TopicIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a topic of the topic store; agenda items that dealt with it stay, without the
        link (needs ausschuss.schreiben). With dry_run=true (default) it only names the topic."""
        await require(ctx, group, "ausschuss.schreiben")
        current = await get(ctx, group, f"/topics/{topic_id}")
        if dry_run:
            return planned(would_delete=named(current, "status", "wanted_for"))
        await write(ctx, group, "DELETE", f"/topics/{topic_id}")
        return done(deleted=named(current))

    # --- Agenda items and their project links -----------------------------------------------

    @server.tool(annotations=DELETE)
    async def delete_committee_item(
        ctx: Context,
        meeting_id: Annotated[uuid.UUID, Field(description="UUID of the meeting of the item")],
        item_id: ItemIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an agenda item with its result of an open meeting (needs ausschuss.schreiben);
        a topic only it had scheduled becomes open again. The API answers 409 for closed minutes
        and for a confidential item that still has decisions, tasks or documents. With
        dry_run=true (default) it only names the item."""
        await require(ctx, group, "ausschuss.schreiben")
        meeting = await get(ctx, group, f"/meetings/{meeting_id}")
        items = [item for section in meeting["sections"] for item in section["items"]]
        current = pick(items, item_id, "Der Punkt")
        if dry_run:
            return planned(would_delete=named(current, "number", "outcome"))
        await write(
            ctx, group, "DELETE", f"/items/{item_id}", params={"version": current["version"]}
        )
        return done(deleted=named(current, "number"))

    @server.tool(annotations=READ)
    async def list_item_links(
        ctx: Context, item_id: ItemIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the projects of the organisation an agenda item is linked to, with the state
        taken over. Without organisation.lesen a link shows no title."""
        return listed("links", await get(ctx, group, f"/items/{item_id}/links"))

    @server.tool(annotations=WRITE)
    async def link_item_to_project(
        ctx: Context,
        item_id: ItemIdArg,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link an agenda item to a project of the organisation, up to ten per item (needs
        ausschuss.schreiben and organisation.lesen, open minutes). With dry_run=true (default)
        it names the existing links and the project."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.lesen")
        links = await get(ctx, group, f"/items/{item_id}/links")
        if any(str(each.get("project_id")) == str(project_id) for each in links):
            raise refuse(409, "Das Projekt ist mit dem Punkt schon verknüpft.")
        if len(links) >= MAX_LINKS:
            raise refuse(409, f"Ein Punkt kann höchstens {MAX_LINKS} Projekte verknüpfen.")
        if dry_run:
            return planned(existing_links=len(links), would_link_project=str(project_id))
        body = dump(CommitteeProjectLinkInput(project_id=project_id))
        return done(link=await write(ctx, group, "POST", f"/items/{item_id}/links", body))

    @server.tool(annotations=DELETE)
    async def unlink_item_from_project(
        ctx: Context,
        item_id: ItemIdArg,
        link_id: LinkIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the link between an agenda item and a project (needs ausschuss.schreiben and
        organisation.lesen, open minutes); text already taken over stays in the result. With
        dry_run=true (default) it only names the link."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.lesen")
        link = pick(await get(ctx, group, f"/items/{item_id}/links"), link_id, "Die Verknüpfung")
        if dry_run:
            return planned(would_delete=link)
        await write(ctx, group, "DELETE", f"/items/{item_id}/links/{link_id}")
        return done(deleted=link)

    @server.tool(annotations=READ)
    async def get_item_project_status(
        ctx: Context, item_id: ItemIdArg, link_id: LinkIdArg, group: GroupArg = None
    ) -> Any:
        """Read the state of a linked project now (checklists, tasks, milestones, notes and what
        is new since the previous meeting that linked it), to look at before
        take_over_project_status (needs organisation.lesen)."""
        return await get(ctx, group, f"/items/{item_id}/links/{link_id}/status")

    @server.tool(annotations=WRITE)
    async def take_over_project_status(
        ctx: Context,
        item_id: ItemIdArg,
        link_id: LinkIdArg,
        data: CommitteeProjectAdoptInput | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write the state of a linked project as text into the result of the agenda item (below
        what is there, editable afterwards) and keep the state with the link (needs
        ausschuss.schreiben and organisation.lesen, open minutes). Taking over again appends a
        new block. This is no resolution of the committee. With dry_run=true (default) it shows
        the state that would be taken over."""
        await require(ctx, group, "ausschuss.schreiben")
        await require(ctx, group, "organisation.lesen")
        body = dump(data or CommitteeProjectAdoptInput())
        if dry_run:
            state = await get(ctx, group, f"/items/{item_id}/links/{link_id}/status")
            return planned(parts=body["parts"] or "all", state=state)
        return done(
            **await write(
                ctx, group, "POST", f"/items/{item_id}/links/{link_id}/status/adopt", body
            )
        )

    # --- Documents of a meeting -------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_committee_document(
        ctx: Context, document_id: DocumentIdArg, group: GroupArg = None
    ) -> Any:
        """Read the data of a document or link of a meeting (title, kind, size, whether it is
        confidential). The file itself cannot be fetched through this server."""
        return await get(ctx, group, f"/documents/{document_id}")

    @server.tool(annotations=DELETE)
    async def delete_committee_document(
        ctx: Context, document_id: DocumentIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a document or link of a meeting with its files (needs ausschuss.schreiben); the
        API answers 409 for closed minutes. With dry_run=true (default) it only names the
        document."""
        await require(ctx, group, "ausschuss.schreiben")
        current = await get(ctx, group, f"/documents/{document_id}")
        if dry_run:
            return planned(would_delete=named(current, "kind", "meeting_id"))
        await write(ctx, group, "DELETE", f"/documents/{document_id}")
        return done(deleted=named(current))
