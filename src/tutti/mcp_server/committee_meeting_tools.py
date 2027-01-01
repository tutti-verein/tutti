# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for meetings of the committee beyond planning and minutes (#864).

``committee_tools.py`` plans meetings and writes results, decisions and tasks. This file serves the
rest of ``/committee/meetings/{id}``: changing, cancelling and deleting a meeting, the attendance,
the status, the order of the agenda, the minutes with their versions and signatures, the documents,
the general meeting (``/committee/assemblies``, the elections of a meeting, ``/elections-due``) and
the signatures asked of the member. Every tool goes through the API of the group (``call`` of
``tools.py``), so the rights of the member apply (403 without the right, 404 for another group or a
module that is off) and the API decides what an assistant may do.

Decisions of 14.12.2026: tools may delete, and every tool that writes (also delete) runs as a dry
run unless the assistant passes ``dry_run=false``. An assistant writes and edits minutes as long as
they are a draft. What stays with a member in Tutti is refused by the API for every call through
this server (``refuse_assistant``, #602) and has no tool: signing, closing (``final``) and
reopening minutes, taking an election result over into the line-up, sending to the committee. So
``set_meeting_status`` only takes the steps ``planned``, ``running`` and ``review``; the API still
answers 403 when the minutes are in ``signing`` or ``final`` already.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date, time
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from tutti.mcp_server.committee_tools import (
    LOCKED_STATUSES,
    MEETING_MISSING,
    MODULE_OFF,
    MeetingIdArg,
    dropped_empty,
    meeting_view,
    person_name,
    seat_candidates,
)
from tutti.mcp_server.inventory_common import DELETE, done, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import People
from tutti.models import AttendanceStatus, MeetingKind
from tutti.modules.ausschuss.assembly_api import ElectionCandidateInput
from tutti.modules.ausschuss.assembly_rules_api import AssemblyRulesInput
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    CastingVoteUsed,
    CommitteeError,
    RulesFixed,
    check_times,
)
from tutti.modules.ausschuss.meetings_api import HeadCount
from tutti.modules.ausschuss.quorum import Rules, checked_rules, require_open_quorum, rules_for
from tutti.modules.ausschuss.quorum_api import (
    CommitteeRulesInput,
    CommitteeRulesOut,
    merged_rules,
)

BASE = "/committee"
# Statuses a call of ``set_meeting_status`` may name; closing (`final`) stays with a member
STEP_STATUSES = ("planned", "running", "review")
# Steps of the minutes the API knows between those statuses
STEPS = {
    ("planned", "running"),
    ("running", "review"),
    ("running", "planned"),
    ("review", "running"),
}
ELECTION_MISSING = "Tutti antwortet 404: Diese Wahl gibt es in dieser Sitzung nicht."
SIGNATURES_MISSING = (
    "Tutti antwortet 404: Zu dieser Sitzung gibt es keine Unterschriften (die Sitzung gibt es "
    "nicht, sie betrifft das Mitglied nicht, oder das Protokoll ist nicht im Status signing oder "
    "final)."
)
# Closing sentence of the answers that leave a step to a member
CLOSE_NOTE = (
    "Abschließen, Unterschreiben und Wiedereröffnen eines Protokolls macht ein Mitglied in "
    "Tutti, der Assistent kann es nicht."
)
ADOPT_NOTE = "Ein Wahlergebnis in die Besetzung übernimmt ein Mitglied in Tutti."

SectionIdsArg = Annotated[
    list[uuid.UUID] | None,
    Field(max_length=200, description="Section ids in the wanted order; those left out keep place"),
]
ElectionIdArg = Annotated[uuid.UUID, Field(description="UUID of the election (list_elections)")]


class AttendanceEntry(BaseModel):
    """One person of the attendance list given to ``set_attendances``."""

    name: str | None = Field(
        None,
        max_length=MAX_NAME,
        description="Name, nickname or function of a member as in the line-up; a name that fits "
        "nobody becomes a guest or a free-text person",
    )
    membership_id: uuid.UUID | None = Field(
        None, description="Membership of the member; wins over `name`"
    )
    status: AttendanceStatus = Field(
        description="`expected`, `present`, `online`, `excused`, `absent` or `guest`"
    )


def compact_meeting(meeting: dict[str, Any]) -> dict[str, Any]:
    """Names a meeting for the answer of a dry run: id, title, day and status.

    :param meeting: A meeting of the API (summary or full).
    :return: The short form.
    """
    return {
        "id": meeting["id"],
        "title": meeting["title"],
        "day": meeting["day"],
        "status": meeting["status"],
    }


def compact_election(election: dict[str, Any]) -> dict[str, Any]:
    """Shortens an election of the API to what the assistant needs.

    :param election: ``ElectionOut``.
    :return: Id, office, kind, whether the elected person accepted, whether the result was taken
        over and the candidates by name with votes and who is elected.
    """
    return dropped_empty(
        {
            "id": election["id"],
            "office": election["office_name"],
            "by_election": election["by_election"] or None,
            "accepted": election["accepted"],
            "adopted": election["adopted"],
            "term_starts_on": election["term_starts_on"],
            "candidates": [
                dropped_empty(
                    {
                        "name": each["display_name"],
                        "votes": each["votes"],
                        "elected": each["elected"] or None,
                    }
                )
                for each in election["candidates"]
            ],
        }
    )


def refuse_locked(meeting: dict[str, Any]) -> None:
    """Refuses a dry run on minutes that are closed, as the API would answer.

    :param meeting: A meeting of the API.
    :raises ToolError: 409 for a meeting in signing or final.
    """
    if meeting["status"] in LOCKED_STATUSES:
        raise refuse(
            409,
            f"Das Protokoll „{meeting['title']}“ ist abgeschlossen (Status {meeting['status']}) "
            "und wird nicht geändert. Zum Ändern muss es ein Mitglied in Tutti wieder öffnen.",
        )


def refuse_rules(
    meeting: dict[str, Any], rules: CommitteeRulesInput, assembly: AssemblyRulesInput | None
) -> None:
    """Refuses a dry run on rules the meeting cannot take, as the API would answer (#1449).

    :param meeting: A meeting of the API, not in signing or final.
    :param rules: Rules sent; the fields left out stay as they are in the meeting.
    :param assembly: Kind sent in the same call, it decides whether a share is possible.
    :raises ToolError: 409 for a meeting that is not planned, 422 for a rule that is not possible.
    """
    if meeting["status"] != "planned":
        raise refuse(409, str(RulesFixed()))
    held = CommitteeRulesOut.model_validate(meeting["rules"])
    kind = MeetingKind(meeting["kind"])
    if assembly is not None and assembly.kind is not None:
        kind = assembly.kind
    base = Rules(**{**held.model_dump(), "signature_lines": tuple(held.signature_lines)})
    try:
        require_open_quorum(kind, checked_rules(merged_rules(rules_for(kind, base), rules)))
    except CommitteeError as error:
        raise refuse(422, str(error)) from error


def register_committee_meeting_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the meeting tools of the committee module on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def read(
        ctx: Context,
        group: str | None,
        tail: str,
        params: dict[str, Any] | None = None,
        *,
        missing: str = MEETING_MISSING,
    ) -> Any:
        """Reads a route of the committee and names a 404 in words.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param tail: Path below ``/committee``.
        :param params: Query parameters; ``None`` values are left out.
        :param missing: Message for a 404.
        :return: The JSON of the API.
        :raises ToolError: With ``missing`` for a 404, else as ``call``.
        """
        try:
            return await call(ctx, group, "GET", f"{BASE}{tail}", params)
        except ToolError as error:
            if str(error).startswith("Tutti antwortet 404"):
                raise ToolError(missing) from error
            raise

    async def send(
        ctx: Context,
        group: str | None,
        method: str,
        tail: str,
        body: Any = None,
        *,
        missing: str = MEETING_MISSING,
    ) -> Any:
        """Writes to a route of the committee and names a 404 in words.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: ``POST``, ``PATCH``, ``PUT`` or ``DELETE``.
        :param tail: Path below ``/committee``.
        :param body: JSON body.
        :param missing: Message for a 404.
        :return: The JSON of the API.
        :raises ToolError: With ``missing`` for a 404, else as ``call``.
        """
        try:
            return await call(ctx, group, method, f"{BASE}{tail}", None, body)
        except ToolError as error:
            if str(error).startswith("Tutti antwortet 404"):
                raise ToolError(missing) from error
            raise

    async def meeting_of(ctx: Context, group: str | None, meeting_id: uuid.UUID) -> Any:
        """Reads a meeting.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param meeting_id: The meeting.
        :return: The meeting of the API.
        """
        return await read(ctx, group, f"/meetings/{meeting_id}")

    async def line_up(
        ctx: Context, group: str | None, attendance: list[dict[str, Any]] | None = None
    ) -> People:
        """Reads the line-up (and people on an attendance list) to turn names into people.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param attendance: Entries of a meeting's attendance list to add as candidates.
        :return: The resolver.
        """
        seats = await read(ctx, group, "/seats", {"current": True}, missing=MODULE_OFF)
        candidates = seat_candidates(seats)
        known = {each["membership_id"] for each in candidates}
        for entry in attendance or []:
            if entry["membership_id"] and entry["membership_id"] not in known:
                candidates.append(
                    {"membership_id": entry["membership_id"], "name": entry["display_name"]}
                )
        return People(candidates)

    # --- Reading ------------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_minutes(
        ctx: Context,
        meeting_id: MeetingIdArg,
        group: GroupArg = None,
        version_id: Annotated[
            uuid.UUID | None,
            Field(
                description="UUID of an earlier closed version (list_minutes_versions); left "
                "out, the current minutes"
            ),
        ] = None,
    ) -> Any:
        """Read the minutes (Protokoll) of a meeting in one piece: header, attendance, sections
        with numbered items, decisions, tasks, topics left over. Closed minutes come from their
        snapshot. With version_id the minutes of an earlier closed version. Confidential
        items are never delivered to assistants. Needs ausschuss.lesen; a member asked to sign
        reads the closed minutes without it. Whether confidential items were left out of the
        current closed minutes says get_signatures (`confidential_left_out`)."""
        tail = f"/meetings/{meeting_id}/minutes"
        if version_id is not None:
            tail = f"/meetings/{meeting_id}/versions/{version_id}/minutes"
        return await read(ctx, group, tail)

    @server.tool(annotations=READ)
    async def list_minutes_versions(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the earlier closed versions of the minutes of a meeting (kept when a member
        reopened them), the latest reopened first, with checksum, days, reason and the signatures
        revoked then. Read one with get_minutes and version_id (needs ausschuss.lesen)."""
        versions = await read(ctx, group, f"/meetings/{meeting_id}/versions")
        return {"count": len(versions), "versions": versions}

    @server.tool(annotations=READ)
    async def get_meeting_checks(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the hints before closing minutes: items without result, tasks without a person,
        no next meeting. Hints block nothing. Empty means all is in order."""
        checks = await read(ctx, group, f"/meetings/{meeting_id}/checks")
        return {"count": len(checks), "checks": checks}

    @server.tool(annotations=READ)
    async def suggest_meeting_topics(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the topics worth putting on the agenda of a meeting: first those wanted for its
        day or month (reason `wanted`), then the waiting ones (`deferred` before `open`).
        Confidential topics are never delivered to assistants. Put them on with plan_meeting."""
        found = await read(ctx, group, f"/meetings/{meeting_id}/topic-suggestions")
        return {"count": len(found), "suggestions": found}

    @server.tool(annotations=READ)
    async def list_meeting_documents(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the documents, photos and links of a meeting and its agenda items (names, kinds,
        ids; the files themselves are not delivered). Those of confidential items are left out."""
        documents = await read(ctx, group, f"/meetings/{meeting_id}/documents")
        return {"count": len(documents), "documents": documents}

    @server.tool(annotations=READ)
    async def get_meeting_recipients(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> Any:
        """Show who the agenda or the minutes of a meeting could be sent to: what would be sent
        and the people of the line-up with an address who may read it (needs ausschuss.schreiben).
        `in_committee` is false for those outside the committee, such as auditors.
        Answers 409 `mail_not_configured` without a mail relay. Sending itself is done by a member
        in Tutti, never by the assistant."""
        return await read(ctx, group, f"/meetings/{meeting_id}/recipients")

    @server.tool(annotations=READ)
    async def get_signatures(
        ctx: Context,
        meeting_id: MeetingIdArg,
        group: GroupArg = None,
        verify: Annotated[
            bool,
            Field(description="true: also compare the stored checksums with the snapshot (verify)"),
        ] = False,
    ) -> dict[str, Any]:
        """Read who has to sign the minutes of a meeting, who has signed and which signatures
        were revoked, with the checksum of the snapshot. Drawings are never delivered to
        assistants. `confidential_left_out` true: the minutes hold confidential items you do not
        get; say so when you sum up the minutes for somebody who signs. Answers 404 for minutes
        that are not in signing or final. Signing is done by a member in Tutti, never by the
        assistant."""
        answer: dict[str, Any] = {
            "signatures": await read(
                ctx, group, f"/meetings/{meeting_id}/signatures", missing=SIGNATURES_MISSING
            )
        }
        if verify:
            answer["verify"] = await read(
                ctx, group, f"/meetings/{meeting_id}/verify", missing=SIGNATURES_MISSING
            )
        return answer

    @server.tool(annotations=READ)
    async def list_my_signatures(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the signatures asked of the member under minutes in signing ("Wartet auf
        Unterschrift"). Always empty for assistants, an assistant never signs."""
        lines = await read(ctx, group, "/mine/signatures", missing=MODULE_OFF)
        return dropped_empty(
            {
                "count": len(lines),
                "signatures": lines,
                "hint": None
                if lines
                else "Ein Assistent unterschreibt nie, die Liste bleibt leer.",
            }
        )

    @server.tool(annotations=READ)
    async def get_assembly_preparation(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> Any:
        """Read the preparation of a general meeting (Mitgliederversammlung) for the committee:
        the periods (invitation, motions) with warnings, the seats and places to elect on the day
        and the election results noted so far (needs ausschuss.schreiben). 422 for a sitting of the
        committee."""
        return await read(ctx, group, f"/meetings/{meeting_id}/assembly")

    @server.tool(annotations=READ)
    async def list_elections(
        ctx: Context,
        meeting_id: MeetingIdArg,
        group: GroupArg = None,
        election_id: Annotated[
            uuid.UUID | None, Field(description="One election; left out, all of the meeting")
        ] = None,
    ) -> dict[str, Any]:
        """List the election results of a general meeting (office, candidates with votes, who is
        elected, whether the person accepted and whether the result was taken over into the
        line-up), or read one with election_id (needs ausschuss.schreiben)."""
        if election_id is not None:
            found = await read(
                ctx,
                group,
                f"/meetings/{meeting_id}/elections/{election_id}",
                missing=ELECTION_MISSING,
            )
            return {"election": found}
        elections = await read(ctx, group, f"/meetings/{meeting_id}/elections")
        return {"count": len(elections), "elections": elections}

    @server.tool(annotations=READ)
    async def list_assemblies(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the general meetings (Mitgliederversammlungen) a member may read, the latest first:
        published, running or closed ones, with day, status and whether closed minutes exist
        (needs ausschuss.satzung, ausschuss.lesen or ausschuss.vorlagen). Read one with
        get_assembly."""
        found = await read_all(
            lambda page: read(ctx, group, "/assemblies", page, missing=MODULE_OFF)
        )
        return {"count": len(found), "assemblies": found}

    @server.tool(annotations=READ)
    async def get_assembly(ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None) -> Any:
        """Read a general meeting as a member sees it: the agenda once the invitation is
        published and the minutes once closed, without confidential points (needs
        ausschuss.satzung, ausschuss.lesen or ausschuss.vorlagen). The committee's own view with
        periods and elections is get_assembly_preparation."""
        return await read(ctx, group, f"/assemblies/{meeting_id}")

    @server.tool(annotations=READ)
    async def get_assembly_invitation(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> Any:
        """Read the invitation to a general meeting: day, time, place, how it is published, the
        last day for motions, the agenda and announced changes of the statute as data, and the
        finished text for the gazette or the website (field text). Never with confidential
        points. Members with only ausschuss.satzung get it from the day of publication, readers
        of the committee before. The PDF is made in the app."""
        return await read(ctx, group, f"/assemblies/{meeting_id}/invitation")

    @server.tool(annotations=READ)
    async def get_elections_due(
        ctx: Context,
        group: GroupArg = None,
        cutoff: Annotated[
            date | None,
            Field(
                description="Day of the general meeting, `YYYY-MM-DD`; left out, the next one "
                "of the settings, else a year from today"
            ),
        ] = None,
    ) -> Any:
        """List the seats of the line-up whose term ends by a cut-off day, by-elections and
        acting seats, and the offices with too few places: what the next general meeting has to
        elect or the committee to appoint."""
        return await read(ctx, group, "/elections-due", {"cutoff": cutoff}, missing=MODULE_OFF)

    # --- Changing a meeting -------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def update_meeting(
        ctx: Context,
        meeting_id: MeetingIdArg,
        group: GroupArg = None,
        day: Annotated[date | None, Field(description="New day, `YYYY-MM-DD`")] = None,
        title: Annotated[str | None, Field(max_length=MAX_NAME, description="New title")] = None,
        start_time: Annotated[
            time | None, Field(description="`HH:MM`, on a quarter of an hour")
        ] = None,
        end_time: Annotated[
            time | None, Field(description="`HH:MM`, on a quarter of an hour")
        ] = None,
        location: Annotated[
            str | None, Field(max_length=MAX_NAME, description="Place; an empty text clears it")
        ] = None,
        online_url: Annotated[
            str | None, Field(max_length=500, description="Link; an empty text clears it")
        ] = None,
        chair: Annotated[
            str | None,
            Field(
                description="Name, nickname or function from the line-up who chairs; "
                'an empty text `""` clears the field'
            ),
        ] = None,
        chair_membership_id: Annotated[
            uuid.UUID | None, Field(description="Membership of the chair, wins over `chair`")
        ] = None,
        minutes_by: Annotated[
            str | None,
            Field(description='Who keeps the minutes; as `chair`, an empty text `""` clears it'),
        ] = None,
        minutes_by_membership_id: Annotated[
            uuid.UUID | None, Field(description="Membership of who keeps the minutes")
        ] = None,
        assembly: Annotated[
            AssemblyRulesInput | None,
            Field(description="General meeting only: kind and periods; fields left out stay"),
        ] = None,
        voters_present: Annotated[
            HeadCount | None,
            Field(ge=0, description="General meeting: people entitled to vote who were there"),
        ] = None,
        guests: Annotated[
            HeadCount | None, Field(ge=0, description="General meeting: guests")
        ] = None,
        rules: Annotated[
            CommitteeRulesInput | None,
            Field(
                description="Rules of procedure of this meeting (quorum, majority, casting vote, "
                "chair, lines to sign); only while it is planned, fields left out stay"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a meeting of the committee (Sitzung); fields left out stay. A new day moves it.
        A dry run by default: it shows before and after and writes nothing; dry_run=false writes
        (needs ausschuss.schreiben, `rules` needs ausschuss.vorlagen instead). Closed minutes are
        refused (409), and so are `rules` of a meeting that is no longer planned. The day the
        invitation to a general meeting was published (`published_on`) is not set by the
        assistant: it matters legally and a member enters it in Tutti."""
        meeting = await meeting_of(ctx, group, meeting_id)
        body: dict[str, Any] = {}
        for key, value in (
            ("day", day),
            ("title", title),
            ("start_time", start_time),
            ("end_time", end_time),
            ("location", location),
            ("online_url", online_url),
            ("voters_present", voters_present),
            ("guests", guests),
        ):
            if value is not None:
                body[key] = value.isoformat() if isinstance(value, date | time) else value
        if "start_time" in body:
            body["start_time"] = f"{start_time:%H:%M}"
        if "end_time" in body:
            body["end_time"] = f"{end_time:%H:%M}"
        for key in ("location", "online_url"):
            if key in body and not body[key].strip():
                body[key] = None
        if assembly is not None:
            body["assembly"] = assembly.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if any(
            each is not None
            for each in (chair, chair_membership_id, minutes_by, minutes_by_membership_id)
        ):
            people = await line_up(ctx, group, meeting["attendance"])
            asked: list[tuple[str, str | None, uuid.UUID | None]] = [
                ("chair", chair, chair_membership_id),
                ("minutes_by", minutes_by, minutes_by_membership_id),
            ]
            for prefix, name, membership in asked:
                if name is None and membership is None:
                    continue
                resolver = People(people.members)
                person = resolver.resolve(name, membership)
                question = resolver.question(f"{prefix}_membership_id")
                if question:
                    return question
                body[f"{prefix}_membership_id"] = person["membership_id"] if person else None
                body[f"{prefix}_name"] = (
                    person["name"] if person and not person["membership_id"] else None
                )
        if rules is not None and rules.model_fields_set:
            body["rules"] = rules.model_dump(mode="json", exclude_unset=True)
        if not body:
            raise ToolError("Nichts zu ändern: mindestens ein Feld angeben.")
        try:
            check_times(
                time.fromisoformat(body.get("start_time") or meeting["start_time"])
                if body.get("start_time") or meeting["start_time"]
                else None,
                time.fromisoformat(body.get("end_time") or meeting["end_time"])
                if body.get("end_time") or meeting["end_time"]
                else None,
            )
        except CommitteeError as error:
            raise refuse(422, str(error)) from error
        if dry_run:
            refuse_locked(meeting)
            if rules is not None and "rules" in body:
                refuse_rules(meeting, rules, assembly)
                if rules.casting_vote is False:
                    minutes = await read(ctx, group, f"/meetings/{meeting_id}/minutes")
                    if any(
                        (each["casting_vote"] or {}).get("used") for each in minutes["decisions"]
                    ):
                        raise refuse(409, str(CastingVoteUsed()))
            shown = {
                key: {"from": meeting.get(key), "to": value}
                for key, value in body.items()
                if key in ("day", "title", "start_time", "end_time", "location", "online_url")
            }
            for prefix in ("chair", "minutes_by"):
                if f"{prefix}_membership_id" in body:
                    shown[prefix] = {
                        "from": person_name(meeting[prefix]),
                        "to": body[f"{prefix}_name"]
                        or (body[f"{prefix}_membership_id"] and "Mitglied")
                        or None,
                    }
            if "rules" in body:
                shown["rules"] = {
                    name: {"from": meeting["rules"][name], "to": value}
                    for name, value in body["rules"].items()
                }
            others = {
                key: value
                for key, value in body.items()
                if key not in shown and not key.startswith(("chair_", "minutes_by_"))
            }
            return plan(
                meeting=compact_meeting(meeting),
                would_change={**shown, **others},
                note="Nichts geschrieben. Zum Ändern noch einmal mit dry_run=false aufrufen.",
            )
        changed = await send(ctx, group, "PATCH", f"/meetings/{meeting_id}", body)
        return done(meeting=meeting_view(changed, [], []))

    async def refuse_kept(ctx: Context, group: str | None, meeting: dict[str, Any]) -> None:
        """Refuses a dry run of a deletion the API would refuse because the minutes stay.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param meeting: A meeting of the API, not in signing or final.
        :raises ToolError: 409 with an earlier closed version or a numbered decision.
        """
        kept = await read(ctx, group, f"/meetings/{meeting['id']}/versions")
        if not kept:
            minutes = await read(ctx, group, f"/meetings/{meeting['id']}/minutes")
            kept = [entry for entry in minutes["decisions"] if entry["number"]]
        if kept:
            raise refuse(
                409,
                f"Die Sitzung „{meeting['title']}“ hat eine abgeschlossene Fassung des Protokolls "
                "oder nummerierte Beschlüsse und kann deshalb nicht gelöscht werden.",
            )

    @server.tool(annotations=DELETE)
    async def delete_meeting(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a meeting of the committee for good, with its agenda items, decisions, tasks,
        documents and history; submitted topics stay and become open again (needs
        ausschuss.freigeben). Meant for meetings entered by mistake; cancel_meeting keeps them.
        With dry_run=true (default) it only names what would go; minutes in signing or final, and
        meetings whose minutes were closed once or that hold numbered decisions, are refused
        (409)."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            refuse_locked(meeting)
            await refuse_kept(ctx, group, meeting)
            documents = await read(ctx, group, f"/meetings/{meeting_id}/documents")
            return plan(
                would_delete=compact_meeting(meeting),
                items=sum(len(section["items"]) for section in meeting["sections"]),
                documents=len(documents),
                hint="Beschlüsse, Aufgaben, Dokumente und Verlauf der Sitzung gehen mit.",
                note="Nichts gelöscht. Zum Löschen noch einmal mit dry_run=false aufrufen.",
            )
        await send(ctx, group, "DELETE", f"/meetings/{meeting_id}")
        return done(deleted=compact_meeting(meeting))

    @server.tool(annotations=WRITE)
    async def cancel_meeting(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Cancel a planned or running meeting of the committee (Sitzung absagen); topics only it
        had scheduled become open again. Undo with reinstate_meeting. A dry run by default;
        dry_run=false cancels (needs ausschuss.schreiben)."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            if meeting["status"] not in ("planned", "running"):
                raise refuse(409, "Nur eine geplante oder laufende Sitzung lässt sich absagen.")
            return plan(
                would_cancel=compact_meeting(meeting),
                note="Nichts geschrieben. Zum Absagen noch einmal mit dry_run=false aufrufen.",
            )
        cancelled = await send(ctx, group, "POST", f"/meetings/{meeting_id}/cancel")
        return done(meeting=compact_meeting(cancelled))

    @server.tool(annotations=WRITE)
    async def reinstate_meeting(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take a cancelled meeting of the committee back to planned; its topics are scheduled
        again. A dry run by default; dry_run=false does it (needs ausschuss.schreiben)."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            if meeting["status"] != "cancelled":
                raise refuse(409, "Nur eine abgesagte Sitzung lässt sich wieder ansetzen.")
            return plan(
                would_reinstate=compact_meeting(meeting),
                note="Nichts geschrieben. Zum Ansetzen noch einmal mit dry_run=false aufrufen.",
            )
        planned = await send(ctx, group, "POST", f"/meetings/{meeting_id}/reinstate")
        return done(meeting=compact_meeting(planned))

    @server.tool(annotations=WRITE)
    async def save_meeting_as_template(
        ctx: Context,
        meeting_id: MeetingIdArg,
        name: Annotated[str, Field(min_length=1, max_length=MAX_NAME, description="Template name")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save the structure of a meeting (place, times, sections) as a new template (Vorlage);
        no item, text, person, decision or attendance is copied. A dry run by default;
        dry_run=false creates it (needs ausschuss.vorlagen)."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if not name.strip():
            raise refuse(422, "Der Name darf nicht leer sein.")
        if dry_run:
            return plan(
                meeting=compact_meeting(meeting),
                would_create={
                    "template": name.strip(),
                    "sections": [section["name"] for section in meeting["sections"]],
                    "location": meeting["location"],
                },
                note="Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            )
        template = await send(
            ctx, group, "POST", f"/meetings/{meeting_id}/save-as-template", {"name": name}
        )
        return done(template={"id": template["id"], "name": template["name"]})

    @server.tool(annotations=WRITE)
    async def add_meeting_section(
        ctx: Context,
        meeting_id: MeetingIdArg,
        rubric_id: Annotated[
            uuid.UUID | None,
            Field(description="UUID of a rubric of the group (list_committee_rubrics)"),
        ] = None,
        name: Annotated[
            str | None, Field(max_length=200, description="Name of a rubric of its own")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a rubric to the end of the agenda of a meeting, from a rubric of the group or
        with a name of its own (needs ausschuss.schreiben). Closed minutes are refused. A dry run
        by default; dry_run=false writes."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            refuse_locked(meeting)
            if rubric_id is None and not (name or "").strip():
                raise refuse(422, "Bitte eine Rubrik wählen oder einen Namen angeben.")
            return plan(
                meeting=compact_meeting(meeting),
                would_add={"rubric_id": str(rubric_id) if rubric_id else None, "name": name},
                note="Nichts geschrieben. Zum Hinzufügen noch einmal mit dry_run=false aufrufen.",
            )
        body = {"rubric_id": str(rubric_id) if rubric_id else None, "name": name}
        changed = await send(ctx, group, "POST", f"/meetings/{meeting_id}/sections", body)
        return done(meeting=meeting_view(changed, [], []))

    @server.tool(annotations=DELETE)
    async def delete_meeting_section(
        ctx: Context,
        meeting_id: MeetingIdArg,
        section: Annotated[
            str, Field(description="UUID or name of the rubric in the agenda (see get_meeting)")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a rubric without items from the agenda of a meeting (needs
        ausschuss.schreiben). A rubric that still has items is refused (409), closed minutes
        too (409). With dry_run=true (default) it only names the rubric."""
        meeting = await meeting_of(ctx, group, meeting_id)
        wanted = section.strip().casefold()
        matches = [
            each
            for each in meeting["sections"]
            if each["id"] == wanted or each["name"].strip().casefold() == wanted
        ]
        if not matches:
            raise refuse(404, "Diese Rubrik gibt es in der Sitzung nicht.")
        if len(matches) > 1:
            raise refuse(422, "Mehrere Rubriken heißen so, bitte die UUID angeben.")
        found = matches[0]
        if dry_run:
            refuse_locked(meeting)
            if found["items"]:
                raise refuse(409, "Die Rubrik kann nicht entfernt werden.")
            return plan(
                meeting=compact_meeting(meeting),
                would_delete={"id": found["id"], "name": found["name"]},
                note="Nichts gelöscht. Zum Entfernen noch einmal mit dry_run=false aufrufen.",
            )
        await send(ctx, group, "DELETE", f"/meetings/{meeting_id}/sections/{found['id']}")
        return done(deleted={"id": found["id"], "name": found["name"]})

    @server.tool(annotations=WRITE)
    async def order_meeting(
        ctx: Context,
        meeting_id: MeetingIdArg,
        group: GroupArg = None,
        sections: SectionIdsArg = None,
        items: Annotated[
            dict[uuid.UUID, list[uuid.UUID]] | None,
            Field(
                description="Item ids by section id, in order; an item under another section "
                "moves there, items not listed stay where they are (see get_meeting for ids)"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Sort the sections and agenda items of a meeting in one call. A dry run by default: it
        names the sections and items in the wanted order and checks that the ids belong to the
        meeting; dry_run=false writes (needs ausschuss.schreiben). Closed minutes are refused."""
        if sections is None and items is None:
            raise ToolError("Nichts zu ordnen: sections oder items angeben.")
        meeting = await meeting_of(ctx, group, meeting_id)
        names = {section["id"]: section["name"] for section in meeting["sections"]}
        titles = {
            item["id"]: item["title"]
            for section in meeting["sections"]
            for item in section["items"]
        }
        if dry_run:
            refuse_locked(meeting)
            unknown = [str(each) for each in sections or [] if str(each) not in names]
            unknown += [str(each) for each in (items or {}) if str(each) not in names]
            unknown += [
                str(each)
                for each in (item for listed in (items or {}).values() for item in listed)
                if str(each) not in titles
            ]
            if unknown:
                raise refuse(
                    404,
                    "Diese Ids sind kein Abschnitt oder Punkt der Sitzung: " + ", ".join(unknown),
                )
            return plan(
                meeting=compact_meeting(meeting),
                sections=[names[str(each)] for each in sections or []],
                items={
                    names[str(section)]: [titles[str(each)] for each in listed]
                    for section, listed in (items or {}).items()
                },
                note="Nichts geschrieben. Zum Sortieren noch einmal mit dry_run=false aufrufen.",
            )
        body = {
            "section_ids": [str(each) for each in sections] if sections is not None else None,
            "item_ids": {str(key): [str(each) for each in value] for key, value in items.items()}
            if items is not None
            else None,
        }
        ordered = await send(ctx, group, "PUT", f"/meetings/{meeting_id}/order", body)
        return done(meeting=meeting_view(ordered, [], []))

    # --- Attendance and status ----------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def set_attendances(
        ctx: Context,
        meeting_id: MeetingIdArg,
        entries: Annotated[
            list[AttendanceEntry],
            Field(
                max_length=300,
                description="The WHOLE attendance list: people left out are removed, so send "
                "everybody, also those who stay (see get_meeting)",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace the attendance list (Anwesenheit) of a meeting: members and guests with their
        status. A name is resolved over the line-up (name, nickname, function); one match is that
        member, none a free-text guest, several a question. A dry run by default: it shows who
        is added, changed and removed; dry_run=false writes (needs ausschuss.schreiben). Closed
        minutes are refused (409)."""
        meeting = await meeting_of(ctx, group, meeting_id)
        people = await line_up(ctx, group, meeting["attendance"])
        resolver = People(people.members)
        body_entries: list[dict[str, Any]] = []
        for entry in entries:
            if entry.name is None and entry.membership_id is None:
                raise ToolError("Jeder Eintrag braucht name oder membership_id.")
            person = resolver.resolve(entry.name, entry.membership_id)
            if person is None:
                continue
            body_entries.append(
                {
                    "membership_id": person["membership_id"],
                    "name": None if person["membership_id"] else person["name"],
                    "status": entry.status.value,
                    "label": person["name"],
                }
            )
        question = resolver.question("membership_id")
        if question:
            return question
        if dry_run:
            refuse_locked(meeting)
            before = {each["display_name"]: each["status"] for each in meeting["attendance"]}
            after = {each["label"]: each["status"] for each in body_entries}
            return plan(
                meeting=compact_meeting(meeting),
                attendance=[{"name": key, "status": value} for key, value in after.items()],
                added=[key for key in after if key not in before],
                changed=[
                    {"name": key, "from": before[key], "to": value}
                    for key, value in after.items()
                    if key in before and before[key] != value
                ],
                removed=[key for key in before if key not in after],
                note="Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen.",
            )
        stored = await send(
            ctx,
            group,
            "PUT",
            f"/meetings/{meeting_id}/attendances",
            {
                "entries": [
                    {key: value for key, value in each.items() if key != "label"}
                    for each in body_entries
                ]
            },
        )
        return done(
            meeting=compact_meeting(meeting),
            attendance=[
                {"name": each["display_name"], "status": each["status"]} for each in stored
            ],
        )

    @server.tool(annotations=WRITE)
    async def set_my_attendance(
        ctx: Context,
        meeting_id: MeetingIdArg,
        status: Annotated[
            Literal["present", "online", "excused"],
            Field(description="`present`, `online` or `excused`"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Say for the signed-in member whether they come to a planned or running meeting, come
        online or are excused (the answer to the invitation); only for a member of the
        committee or a person on the list.
        A dry run by default; dry_run=false writes."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            refuse_locked(meeting)
            if meeting["status"] not in ("planned", "running"):
                raise refuse(409, "Für diese Sitzung lässt sich die Teilnahme nicht mehr melden.")
            return plan(
                meeting=compact_meeting(meeting),
                would_set=status,
                note="Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen.",
            )
        entry = await send(
            ctx, group, "PUT", f"/meetings/{meeting_id}/attendance/me", {"status": status}
        )
        return done(
            meeting=compact_meeting(meeting),
            attendance={"name": entry["display_name"], "status": entry["status"]},
        )

    @server.tool(annotations=WRITE)
    async def set_meeting_status(
        ctx: Context,
        meeting_id: MeetingIdArg,
        status: Annotated[
            Literal["planned", "running", "review"],
            Field(
                description="`running` starts the meeting, `review` hands the minutes in for "
                "review, `planned` and `running` also go one step back"
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take the minutes of a meeting one step: planned to running to review, back from running
        to planned and from review to running (needs ausschuss.schreiben). The minutes stay a
        draft in all of these. Closing (final), signing and reopening closed minutes are refused
        by Tutti for assistants, a member does that. A dry run by default; dry_run=false writes."""
        meeting = await meeting_of(ctx, group, meeting_id)
        if dry_run:
            if meeting["status"] in LOCKED_STATUSES:
                raise refuse(
                    403,
                    "Das Abschließen und Wiedereröffnen von Protokollen ist über einen "
                    "KI-Assistenten nicht möglich. Bitte direkt in Tutti erledigen.",
                )
            if meeting["imported"] and status in ("planned", "running"):
                raise refuse(
                    409,
                    "Eine übernommene Sitzung wird nicht geplant oder geführt, sie bleibt ein "
                    "Entwurf.",
                )
            if (meeting["status"], status) not in STEPS:
                raise refuse(
                    409,
                    f"Aus dem Status „{meeting['status']}“ geht es nicht nach „{status}“.",
                )
            return plan(
                meeting=compact_meeting(meeting),
                would_change={"status": {"from": meeting["status"], "to": status}},
                note="Nichts geschrieben. Zum Ändern noch einmal mit dry_run=false aufrufen. "
                + CLOSE_NOTE,
            )
        changed = await send(
            ctx, group, "POST", f"/meetings/{meeting_id}/status", {"status": status}
        )
        return done(meeting=compact_meeting(changed), note=CLOSE_NOTE)

    # --- Elections of a general meeting -------------------------------------------------------

    async def assembly_of(ctx: Context, group: str | None, meeting_id: uuid.UUID) -> Any:
        """Reads a meeting for an election tool and checks it is a general meeting.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param meeting_id: The meeting.
        :return: The meeting of the API.
        :raises ToolError: 422 for a sitting of the committee.
        """
        meeting = await meeting_of(ctx, group, meeting_id)
        if meeting.get("kind") != "general_assembly":
            raise refuse(422, "Das gibt es nur bei einer Mitgliederversammlung.")
        return meeting

    @server.tool(annotations=WRITE)
    async def create_election(
        ctx: Context,
        meeting_id: MeetingIdArg,
        candidates: Annotated[
            list[ElectionCandidateInput],
            Field(max_length=50, description="Candidates; at most one has `elected` true"),
        ],
        group: GroupArg = None,
        office_id: Annotated[
            uuid.UUID | None, Field(description="Office of the group (see the line-up), if any")
        ] = None,
        office_name: Annotated[
            str | None, Field(max_length=MAX_NAME, description="Name; left out, the office's")
        ] = None,
        seat_id: Annotated[
            uuid.UUID | None, Field(description="Seat of the predecessor this election replaces")
        ] = None,
        by_election: Annotated[bool, Field(description="A by-election (Nachwahl)")] = False,
        term_starts_on: Annotated[
            date | None, Field(description="First day of the term; left out, the meeting day")
        ] = None,
        accepted: Annotated[
            bool | None, Field(description="Whether the elected person accepts; left out: open")
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Note the result of an election at a general meeting (Mitgliederversammlung): office,
        candidates with votes, who is elected and whether they accept. A dry run by default;
        dry_run=false writes (needs ausschuss.schreiben). Taking the result over into the
        line-up is done by a member in Tutti, not by the assistant."""
        meeting = await assembly_of(ctx, group, meeting_id)
        if sum(1 for each in candidates if each.elected) > 1:
            raise refuse(422, "Es kann nur eine Person gewählt sein.")
        body = {
            "office_id": str(office_id) if office_id else None,
            "office_name": office_name,
            "seat_id": str(seat_id) if seat_id else None,
            "by_election": by_election,
            "term_starts_on": term_starts_on.isoformat() if term_starts_on else None,
            "accepted": accepted,
            "candidates": [each.model_dump(mode="json", by_alias=True) for each in candidates],
        }
        if dry_run:
            refuse_locked(meeting)
            return plan(
                meeting=compact_meeting(meeting),
                would_create=dropped_empty(
                    {
                        "office": office_name or (str(office_id) if office_id else None),
                        "by_election": by_election or None,
                        "accepted": accepted,
                        "candidates": [
                            dropped_empty(
                                {
                                    "name": each.name
                                    or (
                                        f"Mitglied {each.membership_id}"
                                        if each.membership_id
                                        else None
                                    ),
                                    "votes": each.votes,
                                    "elected": each.elected or None,
                                }
                            )
                            for each in candidates
                        ],
                    }
                ),
                note="Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen. "
                + ADOPT_NOTE,
            )
        created = await send(ctx, group, "POST", f"/meetings/{meeting_id}/elections", body)
        return done(election=compact_election(created), note=ADOPT_NOTE)

    @server.tool(annotations=WRITE)
    async def prepare_elections(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Make an empty result row for every seat and place a general meeting has to elect
        (see get_assembly_preparation); what has a row already gets none. A dry run by default:
        it names the seats and places due; dry_run=false makes the rows (needs
        ausschuss.schreiben)."""
        meeting = await assembly_of(ctx, group, meeting_id)
        if dry_run:
            refuse_locked(meeting)
            prepared = await read(ctx, group, f"/meetings/{meeting_id}/assembly")
            return plan(
                meeting=compact_meeting(meeting),
                due=[
                    dropped_empty({"office": each["office_name"], "missing": each["missing"]})
                    for each in prepared["elections_due"]
                ],
                existing=[each["office_name"] for each in prepared["elections"]],
                hint="Für jeden Eintrag in due ohne Zeile in existing entsteht eine leere Zeile.",
                note="Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            )
        made = await send(ctx, group, "POST", f"/meetings/{meeting_id}/elections/prepare")
        return done(
            meeting=compact_meeting(meeting),
            made=[compact_election(each) for each in made],
        )

    @server.tool(annotations=WRITE)
    async def update_election(
        ctx: Context,
        meeting_id: MeetingIdArg,
        election_id: ElectionIdArg,
        group: GroupArg = None,
        office_id: Annotated[uuid.UUID | None, Field(description="Office of the group")] = None,
        office_name: Annotated[str | None, Field(max_length=MAX_NAME)] = None,
        seat_id: Annotated[uuid.UUID | None, Field(description="Seat of the predecessor")] = None,
        by_election: Annotated[bool | None, Field(description="A by-election")] = None,
        term_starts_on: Annotated[date | None, Field(description="First day of the term")] = None,
        accepted: Annotated[
            bool | None, Field(description="Whether the elected person accepts")
        ] = None,
        candidates: Annotated[
            list[ElectionCandidateInput] | None,
            Field(
                max_length=50,
                description="The WHOLE candidate list, it replaces the old list",
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the result of an election that was not taken over into the line-up yet; fields
        left out stay, `candidates` replaces the list. A dry run by default: it shows before and
        after; dry_run=false writes (needs ausschuss.schreiben)."""
        body: dict[str, Any] = {}
        for key, value in (
            ("office_id", office_id),
            ("office_name", office_name),
            ("seat_id", seat_id),
            ("by_election", by_election),
            ("term_starts_on", term_starts_on),
            ("accepted", accepted),
        ):
            if value is not None:
                body[key] = (
                    value.isoformat()
                    if isinstance(value, date)
                    else (str(value) if isinstance(value, uuid.UUID) else value)
                )
        if candidates is not None:
            if sum(1 for each in candidates if each.elected) > 1:
                raise refuse(422, "Es kann nur eine Person gewählt sein.")
            body["candidates"] = [
                each.model_dump(mode="json", by_alias=True) for each in candidates
            ]
        if not body:
            raise ToolError("Nichts zu ändern: mindestens ein Feld angeben.")
        path = f"/meetings/{meeting_id}/elections/{election_id}"
        current = await read(ctx, group, path, missing=ELECTION_MISSING)
        if dry_run:
            refuse_locked(await meeting_of(ctx, group, meeting_id))
            if current["adopted"]:
                raise refuse(409, "Das Ergebnis ist schon übernommen und lässt sich nicht ändern.")
            return plan(
                election=compact_election(current),
                would_change={
                    key: {"from": current.get(key), "to": value}
                    for key, value in body.items()
                    if key != "candidates"
                }
                | ({"candidates": body["candidates"]} if candidates is not None else {}),
                note="Nichts geschrieben. Zum Ändern noch einmal mit dry_run=false aufrufen.",
            )
        changed = await send(ctx, group, "PATCH", path, body, missing=ELECTION_MISSING)
        return done(election=compact_election(changed))

    @server.tool(annotations=DELETE)
    async def delete_election(
        ctx: Context,
        meeting_id: MeetingIdArg,
        election_id: ElectionIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete the result of an election of a general meeting that was not taken over into the
        line-up yet (needs ausschuss.schreiben). With dry_run=true (default) it only names the
        election; call again with dry_run=false to delete. Taken over results and closed minutes
        are refused."""
        path = f"/meetings/{meeting_id}/elections/{election_id}"
        current = await read(ctx, group, path, missing=ELECTION_MISSING)
        if dry_run:
            refuse_locked(await meeting_of(ctx, group, meeting_id))
            if current["adopted"]:
                raise refuse(409, "Das Ergebnis ist schon übernommen und lässt sich nicht löschen.")
            return plan(
                would_delete=compact_election(current),
                note="Nichts gelöscht. Zum Löschen noch einmal mit dry_run=false aufrufen.",
            )
        await send(ctx, group, "DELETE", path, missing=ELECTION_MISSING)
        return done(deleted=compact_election(current))
