# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server that write setlists and repertoire folders (#851, delete #861).

Before these tools an assistant had to send the whole setlist back with ``call_api`` (``PUT``
replaces every entry). The tools here do the common jobs on their own: create a setlist or folder,
change its details, mark it played or reopen it, add, remove and move pieces and headings. They go
through the API of the group (``call`` of ``tools.py``), so the rights of the member apply: all of
them need ``noten.schreiben`` (403 otherwise, also in a dry run, like the other tools).

The assistant speaks of ``setlist`` and ``folder``; the API calls them ``event`` and
``repertoire``. Positions count from 1 and include the headings, as ``get_setlist`` lists the rows.

Every tool is a dry run unless the assistant passes ``dry_run=false``. A dry run reads, checks what
the API would refuse and shows the entries before and after, but writes nothing. The tools that
change entries re-read the setlist right before the ``PUT`` (a full replace) and refuse with 409
when somebody else changed the entries since the plan, so a concurrent edit is not overwritten.
Pieces are named as score set UUID, archive number or title; several matches are an error that
lists them, no match is an error too, nothing is guessed.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from datetime import date
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field, model_validator

from tutti.api.models import Shown
from tutti.mcp_server.inventory_common import (
    DELETE,
)
from tutti.mcp_server.organisation_tools import WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold
from tutti.mcp_server.setlist_template_tools import API_KIND, TOOL_KIND, find_by_id_or_name
from tutti.mcp_server.setlist_type_tools import find_type
from tutti.mcp_server.shift_tools import Require
from tutti.modules.noten.api import Location, PieceText
from tutti.modules.noten.setlists.service import MAX_ENTRIES, SetlistName

RIGHT = "noten.schreiben"

SetlistArg = Annotated[
    str,
    Field(
        description="UUID of the setlist or folder, or its name as list_setlists shows it "
        "(ignoring case); an unknown or ambiguous one is an error that lists the matches"
    ),
]

# One line of a setlist as the tools handle it: kind, score_set_id, title, archive_number, text
Entry = dict[str, Any]


class EntryInput(BaseModel):
    """One piece or heading the assistant wants on a setlist."""

    piece: str | None = Field(
        None,
        description="A piece: UUID of its score set, its archive number or its title (several "
        "matches are an error that lists them)",
    )
    heading: PieceText | None = Field(None, description="A heading with this text, e.g. 'Pause'")

    @model_validator(mode="after")
    def exactly_one(self) -> "EntryInput":
        """Checks that the line is either a piece or a heading.

        :return: The line.
        :raises ValueError: When both or none of ``piece`` and ``heading`` are given.
        """
        if bool(self.piece and self.piece.strip()) == bool(self.heading and self.heading.strip()):
            raise ValueError("Je Eintrag genau eines von piece und heading angeben.")
        return self


class EntryRef(BaseModel):
    """Points at one line of a setlist: by position, by piece or by heading."""

    position: int | None = Field(None, ge=1, description="Place in the setlist, 1 is the first")
    piece: str | None = Field(
        None, description="A piece of the setlist: score set UUID, archive number or title"
    )
    heading: str | None = Field(None, description="A heading of the setlist by its text")

    @model_validator(mode="after")
    def exactly_one(self) -> "EntryRef":
        """Checks that exactly one way of pointing is used.

        :return: The reference.
        :raises ValueError: When none or several of the three are given.
        """
        given = [self.position is not None, bool(self.piece), bool(self.heading)]
        if sum(given) != 1:
            raise ValueError("Je Angabe genau eines von position, piece und heading nennen.")
        return self


class Move(EntryRef):
    """One entry and the place it moves to."""

    to_position: int = Field(ge=1, description="New place, 1 is first; past the end means last")


def check_date(value: str | None) -> str | None:
    """Checks a date of the assistant.

    :param value: ``YYYY-MM-DD``, empty text to clear, ``None`` for not given.
    :return: The date as text, ``""`` to clear, ``None`` when not given.
    :raises ToolError: 422 when it is no date.
    """
    if value is None or not value.strip():
        return None if value is None else ""
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as error:
        raise ToolError("Tutti antwortet 422: Das Datum muss die Form JJJJ-MM-TT haben.") from error


def entries_of(detail: dict[str, Any]) -> list[Entry]:
    """Turns the rows of a setlist of the API into lines.

    :param detail: A setlist (``SetlistDetail``).
    :return: The lines in display order.
    """
    return [
        {
            "kind": row["kind"],
            "score_set_id": row.get("score_set_id"),
            "title": row.get("title"),
            "archive_number": row.get("archive_number"),
            "text": row.get("text"),
        }
        for row in detail["rows"]
    ]


def key_of(entry: Entry) -> tuple[Any, ...]:
    """Gives the part of a line that counts when two lists are compared.

    :param entry: A line.
    :return: Kind, score set and text.
    """
    return (entry["kind"], entry["score_set_id"], entry["text"])


def same_entries(first: list[Entry], second: list[Entry]) -> bool:
    """Tells whether two lists hold the same lines in the same order.

    :param first: A list of lines.
    :param second: Another one.
    :return: ``True`` when they are equal.
    """
    return [key_of(item) for item in first] == [key_of(item) for item in second]


def shown(entries: list[Entry]) -> list[dict[str, Any]]:
    """Shortens lines for the answer.

    :param entries: The lines.
    :return: Position, and piece with archive number or heading, for each.
    """
    lines: list[dict[str, Any]] = []
    for number, entry in enumerate(entries, start=1):
        if entry["kind"] == "heading":
            lines.append({"position": number, "heading": entry["text"]})
        else:
            lines.append(
                {
                    "position": number,
                    "piece": entry["title"],
                    "archive_number": entry["archive_number"],
                    "score_set_id": entry["score_set_id"],
                }
            )
    return lines


def label(entry: Entry) -> str:
    """Names a line in an error text.

    :param entry: A line.
    :return: Title of the piece or text of the heading.
    """
    return entry["text"] if entry["kind"] == "heading" else str(entry["title"])


def api_entries(entries: list[Entry]) -> list[dict[str, Any]]:
    """Turns lines into the entries of the request body.

    :param entries: The lines.
    :return: ``EntryInput`` objects of the API.
    """
    return [
        {"kind": "heading", "text": item["text"]}
        if item["kind"] == "heading"
        else {"kind": "piece", "score_set_id": item["score_set_id"]}
        for item in entries
    ]


def compact_setlist(detail: dict[str, Any]) -> dict[str, Any]:
    """Shortens a setlist of the API for the answer.

    :param detail: A setlist (``SetlistDetail``).
    :return: Id, name, kind as ``setlist``/``folder``, details, status and the lines.
    """
    return {
        "id": detail["id"],
        "name": detail["name"],
        "kind": TOOL_KIND.get(detail["kind"], detail["kind"]),
        "type_name": detail["type_name"],
        "event_date": detail["event_date"],
        "location": detail["location"],
        "sort": detail["sort_mode"],
        "status": detail["status"],
        "entries": shown(entries_of(detail)),
    }


def refuse_played(detail: dict[str, Any]) -> None:
    """Refuses a change of entries on a played setlist, like the API does.

    :param detail: The setlist.
    :raises ToolError: 409 when it was played; it is frozen until ``update_setlist`` reopens it.
    """
    if detail["status"] == "played":
        raise ToolError(
            "Tutti antwortet 409: Die Setlist wurde gespielt und ist eingefroren. Erst mit "
            "update_setlist (status planned) wieder öffnen."
        )


def describe(entry: Entry, position: int) -> str:
    """Names a line with its place for an error text.

    :param entry: A line.
    :param position: Its place, from 1.
    :return: Text such as ``3: Marsch (A-12)``.
    """
    extra = f" ({entry['archive_number']})" if entry["archive_number"] else ""
    return f"{position}: {label(entry)}{extra}"


def match_in(entries: list[Entry], wanted: str) -> list[int]:
    """Finds the pieces of a setlist a text stands for.

    The first of these that has a match counts: the score set UUID, the archive number, the whole
    title, a part of the title (all ignoring case and accents).

    :param entries: The lines of the setlist.
    :param wanted: Text of the assistant.
    :return: Indexes of the matching pieces, empty when none.
    """
    text = fold(wanted)
    pieces = [(index, item) for index, item in enumerate(entries) if item["kind"] == "piece"]
    tiers = (
        lambda item: str(item["score_set_id"]).lower() == wanted.strip().lower(),  # noqa: E731
        lambda item: fold(item["archive_number"] or "") == text,
        lambda item: fold(item["title"] or "") == text,
        lambda item: len(text) >= 2 and text in fold(item["title"] or ""),
    )
    for tier in tiers:
        found = [index for index, item in pieces if tier(item)]
        if found:
            return found
    return []


def locate(entries: list[Entry], ref: EntryRef, single: bool) -> list[int]:
    """Finds the lines an ``EntryRef`` points at.

    :param entries: The lines of the setlist.
    :param ref: What the assistant named.
    :param single: ``True`` when only one line may match (a move); ``False`` lets a piece that
        stands several times in an event setlist match all of its places (a removal).
    :return: Indexes of the lines, at least one.
    :raises ToolError: 404 when nothing matches, 409 when the reference is ambiguous.
    """
    if ref.position is not None:
        if ref.position > len(entries):
            raise ToolError(
                f"Tutti antwortet 404: Platz {ref.position} gibt es nicht, die Setlist hat "
                f"{len(entries)} Einträge."
            )
        return [ref.position - 1]
    if ref.heading:
        wanted = fold(ref.heading)
        found = [
            index
            for index, item in enumerate(entries)
            if item["kind"] == "heading" and fold(item["text"] or "") == wanted
        ]
        what = f"Die Überschrift „{ref.heading}“"
    else:
        found = match_in(entries, ref.piece or "")
        what = f"Das Stück „{ref.piece}“"
    if not found:
        raise ToolError(f"Tutti antwortet 404: {what} steht nicht in der Setlist.")
    distinct = {key_of(entries[index]) for index in found}
    if len(distinct) > 1 or (single and len(found) > 1):
        listing = "; ".join(describe(entries[index], index + 1) for index in found)
        raise ToolError(
            f"Tutti antwortet 409: {what} passt auf mehrere Einträge ({listing}). Bitte die "
            "UUID, die Archivnummer oder die position nennen."
        )
    return found


def register_setlist_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools that write setlists on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing itself.
    """

    async def load_setlist(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Reads a setlist by id or name with its rows.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param wanted: UUID or name.
        :return: The setlist (``SetlistDetail``).
        :raises ToolError: 404 when unknown, 409 when the name is ambiguous.
        """
        found = await read_all(lambda page: call(ctx, group, "GET", "/setlists", page))
        current = find_by_id_or_name(found, wanted, "Die Setlist")
        return await call(ctx, group, "GET", f"/setlists/{current['id']}")

    async def load_catalog(ctx: Context, group: str | None) -> list[dict[str, Any]]:
        """Reads all score sets of the group, page by page.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :return: The score sets (``ScoreSetSummary``).
        """
        return await read_all(lambda page: call(ctx, group, "GET", "/scores", page))

    def resolve_piece(catalog: list[dict[str, Any]], wanted: str) -> Entry:
        """Finds the score set a text stands for.

        The first of these with a match counts: UUID, archive number, whole title, part of the
        title (ignoring case and accents).

        :param catalog: The score sets of the group.
        :param wanted: Text of the assistant.
        :return: The piece as a line.
        :raises ToolError: 404 when none matches, 409 listing the candidates when several do.
        """
        text = fold(wanted)
        tiers = (
            lambda item: item["id"].lower() == wanted.strip().lower(),  # noqa: E731
            lambda item: fold(item["archive_number"] or "") == text,
            lambda item: fold(item["piece"]["title"]) == text,
            lambda item: len(text) >= 2 and text in fold(item["piece"]["title"]),
        )
        for tier in tiers:
            found = [item for item in catalog if tier(item)]
            if len(found) == 1:
                item = found[0]
                return {
                    "kind": "piece",
                    "score_set_id": item["id"],
                    "title": item["piece"]["title"],
                    "archive_number": item["archive_number"],
                    "text": None,
                }
            if found:
                listing = "; ".join(
                    f"{item['piece']['title']} (Archivnummer {item['archive_number'] or '-'}, "
                    f"UUID {item['id']})"
                    for item in found[:10]
                )
                raise ToolError(
                    f"Tutti antwortet 409: „{wanted}“ passt auf {len(found)} Notensätze: "
                    f"{listing}. Bitte die UUID oder die Archivnummer nennen."
                )
        raise ToolError(f"Tutti antwortet 404: Zu „{wanted}“ gibt es keinen Notensatz.")

    async def entries_from(ctx: Context, group: str | None, items: list[EntryInput]) -> list[Entry]:
        """Turns the input lines into lines with their score sets resolved.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param items: Pieces and headings as the assistant gave them.
        :return: The lines in the given order.
        :raises ToolError: When a piece is unknown or ambiguous.
        """
        catalog: list[dict[str, Any]] | None = None
        lines: list[Entry] = []
        for item in items:
            if item.heading and item.heading.strip():
                text = item.heading.strip()
                lines.append(
                    {
                        "kind": "heading",
                        "score_set_id": None,
                        "title": None,
                        "archive_number": None,
                        "text": text,
                    }
                )
                continue
            if catalog is None:
                catalog = await load_catalog(ctx, group)
            lines.append(resolve_piece(catalog, item.piece or ""))
        return lines

    def drop_repeats(lines: list[Entry], present: set[str | None]) -> tuple[list[Entry], list[str]]:
        """Leaves out pieces a folder has already, as a folder lists each score set once.

        :param lines: New lines.
        :param present: Score sets that are in the folder.
        :return: The lines to add and the titles that were skipped.
        """
        seen = set(present)
        keep: list[Entry] = []
        skipped: list[str] = []
        for line in lines:
            if line["kind"] == "piece":
                if line["score_set_id"] in seen:
                    skipped.append(label(line))
                    continue
                seen.add(line["score_set_id"])
            keep.append(line)
        return keep, skipped

    async def edit_entries(
        ctx: Context,
        group: str | None,
        wanted: str,
        dry_run: bool,
        plan: Any,
    ) -> dict[str, Any]:
        """Runs a change of the entries of a planned setlist as plan and write.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param wanted: UUID or name of the setlist.
        :param dry_run: ``True`` only plans.
        :param plan: Function ``(detail, entries) -> (after, report)``; it raises ``ToolError``
            for what the API would refuse.
        :return: What was or would be changed, with the lines before and after.
        :raises ToolError: 403 without the right, 404/409 as named in the tools, 409 when the
            entries changed between plan and write.
        """
        await require(ctx, group, RIGHT)
        detail = await load_setlist(ctx, group, wanted)
        refuse_played(detail)
        before = entries_of(detail)
        after, report = plan(detail, before)
        outcome = {
            "setlist": {"id": detail["id"], "name": detail["name"]},
            **report,
            "before": shown(before),
            "after": shown(after),
        }
        if same_entries(before, after):
            return {"dry_run": dry_run, "written": False, "changed": False, **outcome}
        if dry_run:
            return {"dry_run": True, "written": False, "changed": True, **outcome}
        # PUT replaces every entry: read again right before and refuse when somebody was faster
        fresh = await call(ctx, group, "GET", f"/setlists/{detail['id']}")
        refuse_played(fresh)
        if not same_entries(entries_of(fresh), before):
            raise ToolError(
                "Tutti antwortet 409: Die Setlist hat sich seit der Planung geändert. Bitte neu "
                "mit get_setlist lesen und den Probelauf wiederholen."
            )
        saved = await call(
            ctx,
            group,
            "PUT",
            f"/setlists/{detail['id']}",
            body=details_body(fresh, entries=api_entries(after)),
        )
        return {
            "dry_run": False,
            "written": True,
            "changed": True,
            **outcome,
            "setlist": compact_setlist(saved),
        }

    def details_body(detail: dict[str, Any], **changes: Any) -> dict[str, Any]:
        """Builds the body of the ``PUT`` that keeps the details of a setlist.

        :param detail: The current setlist.
        :param changes: Fields to replace (``name``, ``type_id``, ``entries``, ...).
        :return: The body; ``entries`` and recordings stay out unless given, which keeps them.
        """
        body = {
            "name": detail["name"],
            "kind": detail["kind"],
            "type_id": detail["type_id"],
            "event_date": detail["event_date"],
            "location": detail["location"],
            "sort_mode": detail["sort_mode"],
            # A save between reading and writing is refused with 409 (#1083)
            "version": detail["version"],
        }
        body.update(changes)
        return body

    @server.tool(annotations=WRITE)
    async def create_setlist(
        ctx: Context,
        name: Annotated[SetlistName, Field(description="Name of the setlist or folder")],
        group: GroupArg = None,
        kind: Annotated[
            Literal["setlist", "folder"],
            Field(description="setlist: programme of an event; folder: repertoire folder"),
        ] = "setlist",
        type: Annotated[  # noqa: A002
            str | None,
            Field(
                description="Type of the setlist by name or UUID (see list_setlist_types), e.g. "
                "Konzert; left out: the first type of the group. Not for a folder"
            ),
        ] = None,
        event_date: Annotated[
            str | None, Field(description="Date (YYYY-MM-DD); not for a folder")
        ] = None,
        location: Annotated[Location | None, Field(description="Place; not for a folder")] = None,
        sort: Annotated[
            Literal["manual", "alphabetical"] | None,
            Field(description="Order of a folder; alphabetical sorts by title. Not for a setlist"),
        ] = None,
        template: Annotated[
            str | None,
            Field(
                description="Name or UUID of a template of the same kind to start from (see "
                "list_setlist_templates); not together with entries"
            ),
        ] = None,
        entries: Annotated[
            Annotated[list[EntryInput], Shown(max_items=MAX_ENTRIES)] | None,
            Field(description="Pieces and headings in order; not together with template"),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a setlist or a repertoire folder, optionally from a template or with pieces and
        headings (needs noten.schreiben). A folder lists each piece once: repeats are skipped and
        reported. Pieces of a template whose score set is gone are left out and reported as
        dropped_pieces. The new setlist is planned, not played."""
        await require(ctx, group, RIGHT)
        folder = kind == "folder"
        if folder and (type or event_date or location):
            raise ToolError(
                "Tutti antwortet 422: Eine Mappe hat keinen Typ, kein Datum und keinen Ort."
            )
        if not folder and sort:
            raise ToolError("Tutti antwortet 422: Nur eine Mappe kann sortiert werden (sort).")
        if template and entries is not None:
            raise ToolError("Tutti antwortet 422: Entweder template oder entries, nicht beides.")
        day = check_date(event_date)
        chosen_type = None
        if not folder:
            types = await call(ctx, group, "GET", "/setlist-types")
            chosen_type = find_type(types, type) if type else (types[0] if types else None)
        lines: list[Entry] = []
        skipped: list[str] = []
        would_drop: list[str] = []
        template_id = None
        if template:
            found = await call(ctx, group, "GET", "/setlist-templates")
            same_kind = [item for item in found if item["kind"] == API_KIND[kind]]
            chosen = find_by_id_or_name(same_kind, template, "Die Vorlage")
            template_id = chosen["id"]
            for item in chosen["entries"]:
                if item["kind"] == "piece" and not item["score_set_id"]:
                    would_drop.append(item["title"] or "?")
                    continue
                lines.append(
                    {
                        "kind": item["kind"],
                        "score_set_id": item["score_set_id"],
                        "title": item["title"],
                        "archive_number": None,
                        "text": item["text"],
                    }
                )
        elif entries is not None:
            lines = await entries_from(ctx, group, entries)
            if folder:
                lines, skipped = drop_repeats(lines, set())
        body: dict[str, Any] = {
            "name": name.strip(),
            "kind": API_KIND[kind],
            "event_date": day or None,
            "location": (location or "").strip() or None,
            "sort_mode": sort or "manual",
        }
        if chosen_type:
            body["type_id"] = chosen_type["id"]
        if template_id:
            body["template_id"] = template_id
        elif entries is not None:
            body["entries"] = api_entries(lines)
        plan = {
            "name": body["name"],
            "kind": kind,
            "type": chosen_type["name"] if chosen_type else None,
            "event_date": body["event_date"],
            "location": body["location"],
            "sort": body["sort_mode"] if folder else None,
            "template": template,
            "entries": shown(lines),
            "skipped_duplicates": skipped,
        }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_create": plan,
                "dropped_pieces": would_drop,
                "message": "Dry run: dropped_pieces lists the pieces the template would lose.",
            }
        created = await call(ctx, group, "POST", "/setlists", body=body)
        return {
            "dry_run": False,
            "written": True,
            "setlist": compact_setlist(created),
            "skipped_duplicates": skipped,
            "dropped_pieces": created.get("dropped_pieces", []),
        }

    @server.tool(annotations=WRITE)
    async def update_setlist(
        ctx: Context,
        setlist: SetlistArg,
        group: GroupArg = None,
        name: Annotated[SetlistName | None, Field(description="New name")] = None,
        type: Annotated[  # noqa: A002
            str | None,
            Field(
                description="New type by name or UUID (see list_setlist_types); not for a folder"
            ),
        ] = None,
        event_date: Annotated[
            str | None,
            Field(description="New date (YYYY-MM-DD); empty text removes it; not for a folder"),
        ] = None,
        location: Annotated[
            Location | None, Field(description="New place; empty text removes it; not for a folder")
        ] = None,
        sort: Annotated[
            Literal["manual", "alphabetical"] | None,
            Field(description="New order of a folder; alphabetical sorts at once by title"),
        ] = None,
        status: Annotated[
            Literal["planned", "played"] | None,
            Field(
                description="played: mark the event as played, which freezes its pieces as they "
                "are now (only an event, not a folder); planned: open a played one again"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change name, type, date, place, order or status of a setlist or folder without
        touching its entries (needs noten.schreiben). Fields left out stay. status played marks
        the event as played: its pieces are then frozen as a snapshot and nothing but the
        recordings can change until status planned opens it again (the dry run shows it). A
        played setlist refuses every other change with 409."""
        await require(ctx, group, RIGHT)
        detail = await load_setlist(ctx, group, setlist)
        folder = detail["kind"] == "repertoire"
        if (type or event_date is not None or location is not None) and folder:
            raise ToolError(
                "Tutti antwortet 422: Eine Mappe hat keinen Typ, kein Datum und keinen Ort."
            )
        if sort and not folder:
            raise ToolError("Tutti antwortet 422: Nur eine Mappe kann sortiert werden (sort).")
        if status == "played" and folder:
            raise ToolError("Tutti antwortet 409: Eine Mappe wird nicht gespielt.")
        day = check_date(event_date)
        changes: dict[str, tuple[Any, Any]] = {}
        body_changes: dict[str, Any] = {}
        if name is not None and name.strip() and name.strip() != detail["name"]:
            changes["name"] = (detail["name"], name.strip())
            body_changes["name"] = name.strip()
        if type:
            chosen = find_type(await call(ctx, group, "GET", "/setlist-types"), type)
            if chosen["id"] != detail["type_id"]:
                changes["type"] = (detail["type_name"], chosen["name"])
                body_changes["type_id"] = chosen["id"]
        if day is not None and (day or None) != detail["event_date"]:
            changes["event_date"] = (detail["event_date"], day or None)
            body_changes["event_date"] = day or None
        if location is not None and (location.strip() or None) != detail["location"]:
            changes["location"] = (detail["location"], location.strip() or None)
            body_changes["location"] = location.strip() or None
        if sort and sort != detail["sort_mode"]:
            changes["sort"] = (detail["sort_mode"], sort)
            body_changes["sort_mode"] = sort
        reopen = status == "planned" and detail["status"] == "played"
        play = status == "played" and detail["status"] != "played"
        if status == "played" and detail["status"] == "played" and not (body_changes or reopen):
            raise ToolError("Tutti antwortet 409: Die Setlist ist schon gespielt.")
        if detail["status"] == "played" and body_changes and not reopen:
            raise ToolError(
                "Tutti antwortet 409: Die Setlist wurde gespielt und ist eingefroren. Erst mit "
                "status planned wieder öffnen."
            )
        if reopen:
            changes["status"] = ("played", "planned")
        if play:
            changes["status"] = ("planned", "played")
        if all(value is None for value in (name, type, event_date, location, sort, status)):
            raise ToolError("Keine Änderung angegeben.")
        if not changes:
            return {"dry_run": dry_run, "written": False, "changed": False}
        outcome: dict[str, Any] = {
            "setlist": {"id": detail["id"], "name": detail["name"]},
            "changes": {key: {"from": old, "to": new} for key, (old, new) in changes.items()},
        }
        if play:
            outcome["frozen_after"] = (
                "Die Stücke werden als Stand von jetzt eingefroren; bis zur Wiedereröffnung "
                "(status planned) sind nur die Aufnahmen änderbar."
            )
            outcome["entries"] = shown(entries_of(detail))
        if dry_run:
            return {"dry_run": True, "written": False, "changed": True, **outcome}
        path = f"/setlists/{detail['id']}"
        saved = detail
        if reopen:
            saved = await call(ctx, group, "POST", f"{path}/reopen")
        if body_changes:
            # No entries in the body: the API keeps them, so nothing of them can be overwritten
            # From the reopened setlist: its version is the one the API compares with
            saved = await call(ctx, group, "PUT", path, body=details_body(saved, **body_changes))
        if play:
            saved = await call(ctx, group, "POST", f"{path}/played")
        return {
            "dry_run": False,
            "written": True,
            "changed": True,
            **outcome,
            "setlist": compact_setlist(saved),
        }

    @server.tool(annotations=WRITE)
    async def add_to_setlist(
        ctx: Context,
        setlist: SetlistArg,
        entries: Annotated[
            Annotated[list[EntryInput], Shown(max_items=MAX_ENTRIES)],
            Field(min_length=1, description="Pieces and headings to insert"),
        ],
        group: GroupArg = None,
        position: Annotated[
            int | None,
            Field(
                ge=1,
                description="Place of the first new entry, 1 is first, headings count; left "
                "out or past the end: at the end. Ignored by an alphabetical folder",
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Insert pieces or headings into a planned setlist or folder and keep all entries it
        has (needs noten.schreiben). A piece is named by score set UUID, archive number or
        title; several matches or none is an error. A folder takes each piece once: pieces it
        has already are skipped and listed. A played setlist is frozen (409)."""
        new = await entries_from(ctx, group, entries)

        def plan(detail: dict[str, Any], before: list[Entry]) -> tuple[list[Entry], dict]:
            """Inserts the new lines at the place.

            :param detail: The setlist.
            :param before: Its lines.
            :return: The lines after and the report.
            """
            lines, skipped = new, []
            if detail["kind"] == "repertoire":
                present = {item["score_set_id"] for item in before if item["kind"] == "piece"}
                lines, skipped = drop_repeats(new, present)
            at = len(before) if position is None else min(position - 1, len(before))
            report: dict[str, Any] = {
                "added": shown(lines),
                "skipped_duplicates": skipped,
            }
            if detail["sort_mode"] == "alphabetical":
                report["note"] = "Die Mappe ist alphabetisch: Tutti sortiert die Stücke nach Titel."
            return before[:at] + lines + before[at:], report

        return await edit_entries(ctx, group, setlist, dry_run, plan)

    @server.tool(annotations=DELETE)
    async def remove_from_setlist(
        ctx: Context,
        setlist: SetlistArg,
        entries: Annotated[
            Annotated[list[EntryRef], Shown(max_items=MAX_ENTRIES)],
            Field(min_length=1, description="What to remove, each by position, piece or heading"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove pieces or headings from a planned setlist or folder and keep the rest in
        order (needs noten.schreiben). A piece that stands several times in a setlist is removed
        at all its places. An unknown or ambiguous entry is an error that lists the matches.
        The piece stays in the archive. A played setlist is frozen (409)."""

        def plan(detail: dict[str, Any], before: list[Entry]) -> tuple[list[Entry], dict]:
            """Drops the named lines.

            :param detail: The setlist.
            :param before: Its lines.
            :return: The lines after and the report.
            """
            gone: set[int] = set()
            for ref in entries:
                gone.update(locate(before, ref, single=False))
            kept = [item for index, item in enumerate(before) if index not in gone]
            removed = [before[index] for index in sorted(gone)]
            return kept, {
                "removed": [
                    {**line, "position": index + 1}
                    for index, line in zip(sorted(gone), shown(removed), strict=True)
                ]
            }

        return await edit_entries(ctx, group, setlist, dry_run, plan)

    @server.tool(annotations=WRITE)
    async def reorder_setlist(
        ctx: Context,
        setlist: SetlistArg,
        moves: Annotated[
            Annotated[list[Move], Shown(max_items=MAX_ENTRIES)],
            Field(
                min_length=1,
                description="Moves in this order; each names an entry (position, piece or "
                "heading) and its new place. A position counts after the moves before it",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Move pieces or headings of a planned setlist to other places and keep everything
        else (needs noten.schreiben). Not for an alphabetical folder, whose order follows the
        titles (409). A played setlist is frozen (409)."""

        def plan(detail: dict[str, Any], before: list[Entry]) -> tuple[list[Entry], dict]:
            """Applies the moves one after the other.

            :param detail: The setlist.
            :param before: Its lines.
            :return: The lines after and the report.
            """
            if detail["sort_mode"] == "alphabetical":
                raise ToolError(
                    "Tutti antwortet 409: Die Mappe ist alphabetisch sortiert, ihre Reihenfolge "
                    "ergibt sich aus den Titeln. Erst mit update_setlist sort manual wählen."
                )
            lines = list(before)
            done: list[str] = []
            for move in moves:
                (index,) = locate(lines, move, single=True)
                line = lines.pop(index)
                target = min(move.to_position - 1, len(lines))
                lines.insert(target, line)
                done.append(f"{label(line)}: {index + 1} -> {target + 1}")
            return lines, {"moved": done}

        return await edit_entries(ctx, group, setlist, dry_run, plan)

    @server.tool(annotations=DELETE)
    async def delete_setlist(
        ctx: Context,
        setlist: SetlistArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a setlist or folder with all its entries for good (needs noten.schreiben);
        the pieces stay in the archive, also a played setlist can go. With dry_run=true
        (default) it only names the setlist and its entries; call again with dry_run=false to
        delete."""
        await require(ctx, group, RIGHT)
        detail = await load_setlist(ctx, group, setlist)
        shown_setlist = compact_setlist(detail)
        if dry_run:
            return {"dry_run": True, "written": False, "would_delete": shown_setlist}
        await call(ctx, group, "DELETE", f"/setlists/{detail['id']}")
        return {"dry_run": False, "written": True, "deleted": shown_setlist}
