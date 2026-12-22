# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for qualifications and teacher data of the member records (#718).

The overview of the club (every reader), the qualifications of a person (list for every reader;
enter, change and remove with ``mitglieder.bearbeiten``) and the teacher data of a person (read
for every reader, the hourly rate only with ``mitglieder.beitraege``; change with
``mitglieder.bearbeiten``). People and qualifications are named by UUID or by name as the lists
show them; the list of qualifications itself is kept with the other value lists
(``list_register_values``). The download and the upload of a proof are binary and have no tool
(``EXCEPTIONS`` of ``tests/test_mcp_api_coverage.py``). Every tool goes through the API of the
group (``call`` of ``tools.py``), so the rights of the member apply, and every writing tool answers
a plan unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.modules.mitglieder.qualifications_api import TeacherPatch

BASE = "/register"
PEOPLE = f"{BASE}/people"
OVERVIEW = f"{BASE}/qualifications"
PersonArg = Annotated[str, Field(description="UUID, member number or name")]
QualificationArg = Annotated[
    str,
    Field(
        description="UUID of the qualification, or its name as list_register_values (kind "
        "qualification) shows it"
    ),
]
EntryArg = Annotated[
    str | None,
    Field(
        description="UUID of one entry, needed only when the person holds the qualification more "
        "than once (list_register_person_qualifications shows the ids)"
    ),
]


def register_register_qualification_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the qualifications and the teacher data on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def person_id(ctx: Context, group: str | None, wanted: str) -> str:
        """Finds a person by UUID, member number or name through the people list.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID, exact member number or exact name.
        :return: The id of the person.
        :raises ToolError: 404 for nobody, 409 for several.
        """
        text = wanted.strip()
        if is_uuid(text):
            return str(uuid.UUID(text))
        page = await call(ctx, group, "GET", PEOPLE, {"q": text, "per_page": 10})
        found = [
            r
            for r in page["people"]
            if r["member_number"].casefold() == text.casefold() or fold(r["name"]) == fold(text)
        ]
        if not found:
            raise not_found(f"Die Person „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ passt auf mehrere Personen, gib die UUID an.")
        return found[0]["id"]

    async def kind_id(ctx: Context, group: str | None, wanted: str) -> str:
        """Finds a qualification of the club by UUID or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name from the assistant.
        :return: The id of the value.
        :raises ToolError: 404 when nothing matches.
        """
        text = wanted.strip()
        rows = await call(ctx, group, "GET", f"{BASE}/values", {"kind": "qualification"})
        if is_uuid(text):
            found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
        else:
            found = [r for r in rows if fold(r["name"]) == fold(text)]
        if not found:
            raise not_found(f"Die Qualifikation „{wanted}“")
        return found[0]["id"]

    async def entry_of(
        ctx: Context, group: str | None, person: str, qualification: str, entry: str | None
    ) -> tuple[str, dict[str, Any]]:
        """Finds the entry of a person for a qualification.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param person: Person as the assistant named them.
        :param qualification: Qualification as the assistant named it.
        :param entry: UUID of one entry, ``None`` when the person holds it once.
        :return: The id of the person and the ``QualificationOut`` row.
        :raises ToolError: 404 when the person does not hold it, 409 when several entries fit.
        """
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/qualifications")
        if entry and is_uuid(entry):
            found = [r for r in rows if r["id"] == str(uuid.UUID(entry))]
        else:
            wanted = await kind_id(ctx, group, qualification)
            found = [r for r in rows if r["kind_value_id"] == wanted]
        if not found:
            raise not_found(f"Die Qualifikation „{qualification}“ dieser Person")
        if len(found) > 1:
            raise refuse(
                409, "Die Person hat diese Qualifikation mehrfach, gib die UUID des Eintrags an."
            )
        return pid, found[0]

    @server.tool(annotations=READ)
    async def list_register_qualifications(
        ctx: Context,
        qualification: Annotated[
            str | None, Field(description="Only this qualification (UUID or name)")
        ] = None,
        state: Annotated[
            str | None,
            Field(
                pattern="^(valid|expiring|expired|superseded)$",
                description="valid, expiring (ends within 60 days), expired or superseded",
            ),
        ] = None,
        q: Annotated[str | None, Field(max_length=100, description="Part of a name")] = None,
        group: GroupArg = None,
    ) -> Any:
        """List the qualifications of the whole club (needs mitglieder.lesen), those ending
        soonest first: person, qualification, day it was earned, last valid day, state and days
        left. state=expiring is the list of proofs that end within 60 days; it leaves out people
        who left or died. A superseded entry was replaced by a later one of the same
        qualification and never warns."""
        params: dict[str, Any] = {"state": state, "q": q}
        if qualification:
            params["kind_value_id"] = await kind_id(ctx, group, qualification)
        rows = await call(ctx, group, "GET", OVERVIEW, {k: v for k, v in params.items() if v})
        return {"count": len(rows), "qualifications": rows}

    @server.tool(annotations=READ)
    async def list_register_person_qualifications(
        ctx: Context, person: PersonArg, group: GroupArg = None
    ) -> Any:
        """List the qualifications of a person (needs mitglieder.lesen), in the order of the
        list, newest first: day, last valid day, state, remark and whether a proof is stored (the
        file itself is not available through the assistant)."""
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/qualifications")
        return {"person_id": pid, "count": len(rows), "qualifications": rows}

    @server.tool(annotations=WRITE)
    async def add_register_person_qualification(
        ctx: Context,
        person: PersonArg,
        qualification: QualificationArg,
        obtained_on: Annotated[
            date, Field(description="Day it was earned, or checked; not in the future")
        ],
        valid_to: Annotated[
            date | None, Field(description="Last day it counts, left out when it never expires")
        ] = None,
        remark: Annotated[str | None, Field(max_length=255)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter a qualification for a person (needs mitglieder.bearbeiten). A renewed course
        is a second entry. For the extended certificate of good conduct enter only the day it
        was inspected, never its content. With dry_run=true (default) it only says what would
        be entered."""
        pid = await person_id(ctx, group, person)
        body = {
            "kind_value_id": await kind_id(ctx, group, qualification),
            "obtained_on": obtained_on.isoformat(),
            "valid_to": valid_to.isoformat() if valid_to else None,
            "remark": remark,
        }
        if dry_run:
            return plan(person_id=pid, qualification=qualification, would_add=body)
        return done(
            qualification=await call(
                ctx, group, "POST", f"{PEOPLE}/{pid}/qualifications", body=body
            )
        )

    @server.tool(annotations=WRITE)
    async def update_register_person_qualification(
        ctx: Context,
        person: PersonArg,
        qualification: QualificationArg,
        obtained_on: Annotated[date | None, Field(description="New day, not in the future")] = None,
        valid_to: Annotated[date | None, Field(description="New last valid day")] = None,
        remark: Annotated[str | None, Field(max_length=255)] = None,
        clear_valid_to: Annotated[
            bool, Field(description="true removes the end (the proof never expires)")
        ] = False,
        entry: EntryArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the days or the remark of a qualification of a person (needs
        mitglieder.bearbeiten). Fields left out stay. With dry_run=true (default) it only shows
        the entry and the change."""
        pid, found = await entry_of(ctx, group, person, qualification, entry)
        body: dict[str, Any] = {}
        if obtained_on is not None:
            body["obtained_on"] = obtained_on.isoformat()
        if valid_to is not None:
            body["valid_to"] = valid_to.isoformat()
        elif clear_valid_to:
            body["valid_to"] = None
        if remark is not None:
            body["remark"] = remark
        if dry_run:
            return plan(person_id=pid, entry=found, would_change=body)
        return done(
            qualification=await call(
                ctx, group, "PATCH", f"{PEOPLE}/{pid}/qualifications/{found['id']}", body=body
            )
        )

    @server.tool(annotations=DELETE)
    async def delete_register_person_qualification(
        ctx: Context,
        person: PersonArg,
        qualification: QualificationArg,
        entry: EntryArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a qualification of a person with its proof (needs mitglieder.bearbeiten). With
        dry_run=true (default) it only shows the entry."""
        pid, found = await entry_of(ctx, group, person, qualification, entry)
        if dry_run:
            return plan(person_id=pid, would_delete=found)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/qualifications/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=DELETE)
    async def delete_register_qualification_proof(
        ctx: Context,
        person: PersonArg,
        qualification: QualificationArg,
        entry: EntryArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the stored proof (the file) of a qualification of a person but keep the entry
        (needs mitglieder.bearbeiten). 404 when none is stored. Uploading and showing a proof are
        not possible through the assistant (binary). With dry_run=true (default) it only names
        the entry."""
        pid, found = await entry_of(ctx, group, person, qualification, entry)
        if dry_run:
            return plan(person_id=pid, would_delete_proof_of=found)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/qualifications/{found['id']}/proof")
        return done(deleted_proof_of=found)

    @server.tool(annotations=READ)
    async def get_register_teacher(ctx: Context, person: PersonArg, group: GroupArg = None) -> Any:
        """Read the teacher data of a person (needs mitglieder.lesen): instruments taught,
        number of students, weekly hours and remark; exists is false when nothing is kept. The
        hourly rate is shown only to a member who also holds mitglieder.beitraege
        (hourly_rate_visible says so)."""
        pid = await person_id(ctx, group, person)
        return {
            "person_id": pid,
            "teacher": await call(ctx, group, "GET", f"{PEOPLE}/{pid}/teacher"),
        }

    @server.tool(annotations=WRITE)
    async def update_register_teacher(
        ctx: Context,
        person: PersonArg,
        data: TeacherPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create or change the teacher data of a person (needs mitglieder.bearbeiten; the
        hourly rate also needs mitglieder.beitraege, 403 without). Fields left out stay, null
        clears a number. With dry_run=true (default) it only shows the change."""
        pid = await person_id(ctx, group, person)
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            return plan(person_id=pid, would_change=body)
        return done(teacher=await call(ctx, group, "PATCH", f"{PEOPLE}/{pid}/teacher", body=body))

    @server.tool(annotations=DELETE)
    async def delete_register_teacher(
        ctx: Context, person: PersonArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Remove the teacher data of a person (needs mitglieder.bearbeiten). 404 when none is
        kept. With dry_run=true (default) it only names the person."""
        pid = await person_id(ctx, group, person)
        if dry_run:
            return plan(person_id=pid, would_delete="teacher data")
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/teacher")
        return done(deleted_teacher_data_of=pid)
