# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the regulations of the committee module (#858): Satzung, Ordnungen.

The statute and the rules (procedure, youth, fees) with their versions and sections get tools of
their own, so an assistant that is asked "What does § 8 of the statute say?" or "Draft a change of
§ 5" does not have to look up paths with ``describe_api``. Every tool goes through the API of the
group (``call`` of ``tools.py``), so the rights of the member apply: reading needs
``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen``, drafts and writing need
``ausschuss.vorlagen`` (403), and the API answers 404 for another group, a module that is off, an
object of another regulation and a draft the member may not see.

Decisions of the issue: tools that change data (``create_bylaw``, ``update_bylaw``,
``create_bylaw_version``, ``update_bylaw_version``) run as a dry run unless the assistant passes
``dry_run=false``; ``parse_bylaw_text`` and ``diff_bylaw_versions`` only read. Adopting a version,
putting it in force and adopting a change of the statute from a decision have no tool: the API
refuses them for every call through this server (``refuse_assistant``, decision of #602), so they
stay with a member in Tutti. ``delete_bylaw`` and ``delete_bylaw_version`` delete a regulation
without adopted versions or a draft (dry run first, #864); the API refuses everything else.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.mcp_server.shift_tools import Require
from tutti.models import BylawKind
from tutti.modules.ausschuss.bylaw_paste import MAX_PASTE
from tutti.modules.ausschuss.bylaws_api import CommitteeBylawSectionIn
from tutti.modules.ausschuss.common import MAX_NAME

BASE = "/committee/bylaws"
OBJECT_MISSING = (
    "Tutti antwortet 404: Diese Satzung oder Ordnung (oder Fassung) gibt es nicht, der "
    "Ausschuss ist in dieser Gruppe nicht eingeschaltet, oder die Fassung ist ein Entwurf bzw. "
    "beschlossen und das Mitglied hat nicht das Recht ausschuss.vorlagen."
)
NO_DRAFT = (
    "Die Satzung oder Ordnung hat keinen Entwurf. Zuerst create_bylaw_version aufrufen, der "
    "Entwurf beginnt als Kopie der Fassung in Kraft."
)
# Closing sentence of the answers that change a draft: what an assistant never does
STATUS_NOTE = (
    "Beschließen und Inkraftsetzen einer Fassung macht ein Mitglied in Tutti, der Assistent "
    "kann es nicht."
)

BylawArg = Annotated[
    str,
    Field(
        description="UUID of the regulation, or its title or kind (`statute`, `procedure`, "
        "`youth`, `fees`, `other`) as list_bylaws shows it; several matches are an error that "
        "names them"
    ),
]
VersionIdArg = Annotated[
    uuid.UUID | None,
    Field(description="UUID of a version (see get_bylaw); default is the draft"),
]


def compact_bylaw(bylaw: dict[str, Any]) -> dict[str, Any]:
    """Shortens a regulation of the API to what the assistant needs.

    :param bylaw: A regulation of the API (``CommitteeBylawOut``).
    :return: Id, kind, title and the ids of the version in force and of the draft.
    """
    return {
        "id": bylaw["id"],
        "kind": bylaw["kind"],
        "title": bylaw["title"],
        "in_force_version_id": bylaw["in_force_version_id"],
        "draft_version_id": bylaw["draft_version_id"],
    }


def compact_version(version: dict[str, Any]) -> dict[str, Any]:
    """Shortens a version of the API (without its outline).

    :param version: A version of the API (``CommitteeBylawVersionOut``).
    :return: Id, status, label, the days and the body that decided; empty fields are left out.
    """
    short = {
        "id": version["id"],
        "status": version["status"],
        "label": version["label"],
        "adopted_on": version["adopted_on"],
        "adopted_by": version["adopted_by"],
        "in_force_from": version["in_force_from"],
    }
    return {key: value for key, value in short.items() if value is not None}


def compact_sections(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shortens the outline of a version.

    :param sections: Sections of the API.
    :return: Number, heading and paragraphs (number and text) of each section.
    """
    return [
        {
            "number": section["number"],
            "heading": section["heading"],
            "paragraphs": [
                {key: value for key, value in paragraph.items() if value is not None}
                for paragraph in section["paragraphs"]
            ],
        }
        for section in sections
    ]


def compact_detail(version: dict[str, Any]) -> dict[str, Any]:
    """Shortens a version with its outline.

    :param version: A version of the API (``CommitteeBylawVersionDetailOut``).
    :return: The version data and its sections.
    """
    return {**compact_version(version), "sections": compact_sections(version["sections"])}


def outline_changes(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> dict[str, list[str]]:
    """Compares two outlines by section number, for the dry run of ``update_bylaw_version``.

    :param before: Sections of the draft as it is (compact or API form).
    :param after: Sections as the assistant sends them.
    :return: Section numbers that are `added`, `removed`, `changed` (heading or paragraphs differ)
        and `unchanged`.
    """

    def shape(section: dict[str, Any]) -> tuple[Any, ...]:
        """Reduces a section to what makes it differ.

        :param section: A section.
        :return: Heading and the paragraphs as number and text pairs.
        """
        return (
            section.get("heading"),
            tuple((each.get("number"), each["text"]) for each in section["paragraphs"]),
        )

    old = {section["number"]: shape(section) for section in before}
    new = {section["number"]: shape(section) for section in after}
    return {
        "added": [number for number in new if number not in old],
        "removed": [number for number in old if number not in new],
        "changed": [number for number in new if number in old and new[number] != old[number]],
        "unchanged": [number for number in new if number in old and new[number] == old[number]],
    }


def compact_diff(diff: dict[str, Any], *, with_unchanged: bool) -> dict[str, Any]:
    """Shortens the comparison of two versions to the changes.

    :param diff: The comparison of the API (``CommitteeBylawDiffOut``).
    :param with_unchanged: Whether unchanged sections stay in the list.
    :return: Both versions, the changed sections with their changed paragraphs and the counts.
    """
    sections = []
    for section in diff["sections"]:
        if section["change"] == "unchanged" and not with_unchanged:
            continue
        sections.append(
            {
                "number": section["number"],
                "change": section["change"],
                "heading_before": section["heading_before"],
                "heading_after": section["heading_after"],
                "paragraphs": [
                    {key: value for key, value in paragraph.items() if value is not None}
                    for paragraph in section["paragraphs"]
                    if with_unchanged or paragraph["change"] != "unchanged"
                ],
            }
        )
    counts: dict[str, int] = {}
    for section in diff["sections"]:
        counts[section["change"]] = counts.get(section["change"], 0) + 1
    return {
        "from": compact_version(diff["from_version"]),
        "to": compact_version(diff["to_version"]),
        "counts": counts,
        "sections": sections,
    }


def register_bylaw_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of the regulations (reading and writing) on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the real call.
    """

    async def send(
        ctx: Context,
        group: str | None,
        method: str,
        tail: str,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        """Calls a route of the regulations and names a 404 in words.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: HTTP method.
        :param tail: Path below ``/committee/bylaws``.
        :param params: Query parameters.
        :param body: JSON body.
        :return: The JSON of the API.
        :raises ToolError: With ``OBJECT_MISSING`` for a 404, else as ``call``.
        """
        try:
            return await call(ctx, group, method, f"{BASE}{tail}", params, body)
        except ToolError as error:
            if str(error).startswith("Tutti antwortet 404"):
                raise ToolError(OBJECT_MISSING) from error
            raise

    async def newest_in_force(ctx: Context, group: str | None, bylaw_id: str) -> str | None:
        """Finds the version a new draft is a copy of: the one last put in force.

        It may apply only from a later day, so it need not be ``in_force_version_id`` (#1088).

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param bylaw_id: Id of the regulation.
        :return: Id of the version, ``None`` while none was put in force.
        """
        versions = await send(ctx, group, "GET", f"/{bylaw_id}/versions")
        return next((each["id"] for each in versions if each["status"] == "in_force"), None)

    async def find_bylaw(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a regulation by id, title or kind.

        A UUID is read directly from the API; when it does not exist, or the text is no UUID, the
        list of the group is searched by title and kind.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param wanted: UUID, title or kind as the assistant gives it.
        :return: The regulation of the API.
        :raises ToolError: When none or several regulations fit, with the ones there are.
        """
        try:
            return await send(ctx, group, "GET", f"/{uuid.UUID(wanted.strip())}")
        except ValueError:
            pass  # not an id: look it up by title or kind
        except ToolError as error:
            if str(error) != OBJECT_MISSING:
                raise
        bylaws = await send(ctx, group, "GET", "")
        text = fold(wanted)
        found = (
            [each for each in bylaws if each["id"] == wanted.strip().lower()]
            or [each for each in bylaws if fold(each["title"]) == text]
            or [each for each in bylaws if each["kind"] == text]
            or [each for each in bylaws if text in fold(each["title"])]
        )
        if len(found) == 1:
            return found[0]
        names = "; ".join(f"{each['title']} ({each['kind']}, {each['id']})" for each in bylaws)
        reason = "ist mehrdeutig" if found else "gibt es nicht"
        raise ToolError(f"Satzung oder Ordnung „{wanted}“ {reason}. Vorhanden: {names or 'keine'}")

    async def draft_of(
        ctx: Context, group: str | None, bylaw: dict[str, Any], version_id: uuid.UUID | None
    ) -> dict[str, Any]:
        """Reads the version to change: the given one or the draft.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param bylaw: The regulation of the API.
        :param version_id: A version, or ``None`` for the draft.
        :return: The version with its outline.
        :raises ToolError: When there is no draft (and no version was named).
        """
        target = str(version_id) if version_id else bylaw["draft_version_id"]
        if target is None:
            raise ToolError(NO_DRAFT)
        return await send(ctx, group, "GET", f"/{bylaw['id']}/versions/{target}")

    @server.tool(annotations=READ)
    async def list_bylaws(
        ctx: Context,
        group: GroupArg = None,
        kind: Annotated[
            BylawKind | None, Field(description="Only regulations of this kind")
        ] = None,
    ) -> list[dict[str, Any]]:
        """List the regulations (Satzung, statute, Geschäftsordnung, Ordnungen, bylaws) of the
        committee (Ausschuss) with id, kind, title and the ids of the version in force and of
        the draft. Members without ausschuss.vorlagen see only regulations that have a public
        version and no draft id (needs ausschuss.satzung, ausschuss.lesen or
        ausschuss.vorlagen)."""
        bylaws = await send(ctx, group, "GET", "")
        return [compact_bylaw(each) for each in bylaws if kind is None or each["kind"] == kind]

    @server.tool(annotations=READ)
    async def get_bylaw(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        day: Annotated[
            date | None,
            Field(
                description="Return only the version that applied on this day (YYYY-MM-DD) "
                "with its sections; without it the version in force today and the draft"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Read a regulation (Satzung, Ordnung, statute, bylaw) of the committee (Ausschuss):
        its versions with status and days and the sections with paragraphs. Without `day` you get
        the version in force today and, for members with ausschuss.vorlagen, the draft; with
        `day` the version that applied on that day (404-style message when none did)."""
        found = await find_bylaw(ctx, group, bylaw)
        base = compact_bylaw(found)
        if day is not None:
            try:
                version = await send(
                    ctx, group, "GET", f"/{found['id']}/at", {"day": day.isoformat()}
                )
            except ToolError as error:
                if str(error) == OBJECT_MISSING:
                    raise ToolError(
                        f"Am {day.isoformat()} galt noch keine Fassung von „{found['title']}“."
                    ) from error
                raise
            return {"bylaw": base, "day": day.isoformat(), "version": compact_detail(version)}
        versions = await send(ctx, group, "GET", f"/{found['id']}/versions")
        answer: dict[str, Any] = {
            "bylaw": base,
            "versions": [compact_version(each) for each in versions],
            "in_force": None,
            "draft": None,
        }
        if found["in_force_version_id"]:
            answer["in_force"] = compact_detail(
                await send(
                    ctx, group, "GET", f"/{found['id']}/versions/{found['in_force_version_id']}"
                )
            )
        if found["draft_version_id"]:
            answer["draft"] = compact_detail(
                await send(
                    ctx, group, "GET", f"/{found['id']}/versions/{found['draft_version_id']}"
                )
            )
        return answer

    @server.tool(annotations=WRITE)
    async def create_bylaw(
        ctx: Context,
        kind: Annotated[
            BylawKind,
            Field(
                description="`statute` (only one per group), `procedure`, `youth`, `fees`, `other`"
            ),
        ],
        title: Annotated[str, Field(max_length=MAX_NAME, description="Title, e.g. Jugendordnung")],
        group: GroupArg = None,
        sort: Annotated[
            int | None, Field(ge=0, le=100_000, description="Place in the list")
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a regulation (Satzung, Ordnung, bylaw) of the committee (Ausschuss) without
        versions. A dry run by default: it checks title and the rule of one statute per group and
        writes nothing; dry_run=false creates it (needs ausschuss.vorlagen). Start the text with
        create_bylaw_version and update_bylaw_version afterwards."""
        await require(ctx, group, "ausschuss.vorlagen")
        existing = await send(ctx, group, "GET", "")
        problem = None
        if not title.strip():
            problem = "Der Titel darf nicht leer sein."
        elif kind == BylawKind.STATUTE and any(each["kind"] == "statute" for each in existing):
            problem = "Die Gruppe hat schon eine Satzung (Art statute), eine zweite gibt es nicht."
        if problem:
            raise ToolError(f"Tutti antwortet 422: {problem}")
        body = {"kind": kind.value, "title": title, "position": sort}
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_create": {"kind": kind.value, "title": title, "sort": sort},
                "note": "Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            }
        created = await send(ctx, group, "POST", "", body=body)
        return {"dry_run": False, "written": True, "bylaw": compact_bylaw(created)}

    @server.tool(annotations=WRITE)
    async def update_bylaw(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        title: Annotated[str | None, Field(max_length=MAX_NAME, description="New title")] = None,
        kind: Annotated[BylawKind | None, Field(description="New kind")] = None,
        sort: Annotated[int | None, Field(ge=0, le=100_000, description="New place")] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change title, kind or place of a regulation (Satzung, Ordnung, bylaw) of the committee
        (Ausschuss); fields left out stay. A dry run by default: it shows before and after and
        writes nothing; dry_run=false writes (needs ausschuss.vorlagen). The text of a regulation
        is changed with update_bylaw_version."""
        await require(ctx, group, "ausschuss.vorlagen")
        found = await find_bylaw(ctx, group, bylaw)
        changes = {
            key: value
            for key, value in (
                ("title", title),
                ("kind", kind.value if kind else None),
                ("sort", sort),
            )
            if value is not None
        }
        if not changes:
            raise ToolError("Nichts zu ändern: title, kind oder sort angeben.")
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "bylaw": compact_bylaw(found),
                "would_change": changes,
                "note": "Nichts geschrieben. Zum Ändern noch einmal mit dry_run=false aufrufen.",
            }
        # The API calls the place of a regulation position like every other list (#1275)
        body = {"position" if key == "sort" else key: value for key, value in changes.items()}
        changed = await send(ctx, group, "PATCH", f"/{found['id']}", body=body)
        return {"dry_run": False, "written": True, "bylaw": compact_bylaw(changed)}

    @server.tool(annotations=WRITE)
    async def create_bylaw_version(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        label: Annotated[
            str | None, Field(max_length=MAX_NAME, description='Name, e.g. "Fassung 2027"')
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Start a draft (new version, Entwurf) of a regulation (Satzung, Ordnung, bylaw) of the
        committee (Ausschuss) as a copy of the version in force (empty when there is none). A
        regulation has one draft at a time. A dry run by default: it says what would be copied and
        writes nothing; dry_run=false creates the draft (needs ausschuss.vorlagen). Change its
        text with update_bylaw_version."""
        await require(ctx, group, "ausschuss.vorlagen")
        found = await find_bylaw(ctx, group, bylaw)
        if found["draft_version_id"]:
            raise ToolError(
                "Tutti antwortet 409: Die Satzung oder Ordnung hat schon einen Entwurf "
                f"({found['draft_version_id']}), ihn mit update_bylaw_version ändern."
            )
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "bylaw": compact_bylaw(found),
                "copies": await newest_in_force(ctx, group, found["id"]),
                "label": label,
                "note": "Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            }
        version = await send(ctx, group, "POST", f"/{found['id']}/versions", body={"label": label})
        return {
            "dry_run": False,
            "written": True,
            "draft": compact_detail(version),
            "note": STATUS_NOTE,
        }

    @server.tool(annotations=WRITE)
    async def update_bylaw_version(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        sections: Annotated[
            list[CommitteeBylawSectionIn] | None,
            Field(
                max_length=500,
                description="The WHOLE new outline of the draft; it replaces every section "
                "there is, so send every section, also the unchanged ones (see get_bylaw). "
                '`number` is the section number as text ("8", "8a"), unique in the version; '
                "paragraphs have an optional `number` and the `text` in restricted Markdown",
            ),
        ] = None,
        label: Annotated[
            str | None,
            Field(
                max_length=MAX_NAME,
                description="New name of the draft; an empty text clears it, left out it stays",
            ),
        ] = None,
        version_id: VersionIdArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the draft (Entwurf) of a regulation (Satzung, Ordnung, statute, bylaw) of the
        committee (Ausschuss): replace its sections and/or its label. Only a draft can be
        changed. A dry run by default: it shows which sections would be added, removed or
        changed and writes nothing; dry_run=false writes (needs ausschuss.vorlagen). Read the
        draft with get_bylaw first and send the whole outline; to turn pasted text into sections
        use parse_bylaw_text. Adopting the draft is done by a member in Tutti."""
        await require(ctx, group, "ausschuss.vorlagen")
        if sections is None and label is None:
            raise ToolError("Nichts zu ändern: sections oder label angeben.")
        found = await find_bylaw(ctx, group, bylaw)
        draft = await draft_of(ctx, group, found, version_id)
        if draft["status"] != "draft":
            raise ToolError(
                f"Tutti antwortet 409: Die Fassung hat den Status {draft['status']}, nur ein "
                "Entwurf lässt sich ändern."
            )
        body: dict[str, Any] = {}
        if sections is not None:
            body["sections"] = [each.model_dump(mode="json", by_alias=True) for each in sections]
            numbers = [each.number for each in sections]
            repeated = sorted({number for number in numbers if numbers.count(number) > 1})
            if repeated:
                raise ToolError(
                    "Tutti antwortet 422: Paragraphennummer doppelt: " + ", ".join(repeated)
                )
        if label is not None:
            body["label"] = label.strip() or None
        if dry_run:
            plan: dict[str, Any] = {
                "dry_run": True,
                "written": False,
                "version": compact_version(draft),
            }
            if "label" in body:
                plan["label_change"] = {"from": draft["label"], "to": body["label"]}
            if sections is not None:
                plan["sections"] = outline_changes(draft["sections"], body["sections"])
            plan["note"] = (
                "Nichts geschrieben. Zum Schreiben noch einmal mit dry_run=false aufrufen. "
                "Regeln der Gliederung prüft Tutti erst beim Schreiben."
            )
            return plan
        if sections is not None:
            # A save between reading and writing is refused with 409
            body["version"] = draft["version"]
        written = await send(
            ctx, group, "PATCH", f"/{found['id']}/versions/{draft['id']}", body=body
        )
        return {
            "dry_run": False,
            "written": True,
            "version": compact_detail(written),
            "note": STATUS_NOTE,
        }

    @server.tool(annotations=READ)
    async def parse_bylaw_text(
        ctx: Context,
        bylaw: BylawArg,
        text: Annotated[
            str,
            Field(
                max_length=MAX_PASTE,
                description="Plain text of the regulation, copied from a PDF or Word file; "
                "sections start with `§`",
            ),
        ],
        group: GroupArg = None,
    ) -> dict[str, Any]:
        """Turn the pasted text of a regulation (Satzung, Ordnung, statute, bylaw) of the
        committee (Ausschuss) into sections and paragraphs. Only a preview: nothing is stored
        (needs ausschuss.vorlagen and a draft; create it with create_bylaw_version). Check the
        sections and warnings, correct them, then store them with update_bylaw_version."""
        found = await find_bylaw(ctx, group, bylaw)
        draft = await draft_of(ctx, group, found, None)
        parsed = await send(
            ctx, group, "POST", f"/{found['id']}/versions/{draft['id']}/parse", body={"text": text}
        )
        return {
            "sections": compact_sections(parsed["sections"]),
            "warnings": parsed["warnings"],
            "ignored": parsed["ignored"],
            "note": "Nichts gespeichert. Zum Speichern update_bylaw_version mit diesen Sections.",
        }

    @server.tool(annotations=READ)
    async def diff_bylaw_versions(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        from_version_id: Annotated[
            uuid.UUID | None,
            Field(
                description="The earlier version; default is the one last put in force, also "
                "when it applies only from a later day"
            ),
        ] = None,
        to_version_id: Annotated[
            uuid.UUID | None, Field(description="The later version; default is the draft")
        ] = None,
        with_unchanged: Annotated[
            bool, Field(description="Also list sections and paragraphs that did not change")
        ] = False,
    ) -> dict[str, Any]:
        """Compare two versions of a regulation (Satzung, Ordnung, statute, bylaw) of the
        committee (Ausschuss) per section and paragraph as text (not the PDF): added, changed,
        removed, moved. Default: the version last put in
        force, which the draft is a copy of, against the draft."""
        found = await find_bylaw(ctx, group, bylaw)
        earlier = (
            str(from_version_id)
            if from_version_id
            else await newest_in_force(ctx, group, found["id"])
        )
        later = str(to_version_id) if to_version_id else found["draft_version_id"]
        if earlier is None or later is None:
            raise ToolError(
                "Zum Vergleichen from_version_id und to_version_id angeben (Ids aus get_bylaw): "
                "ohne Angabe braucht es eine Fassung in Kraft und einen Entwurf."
            )
        diff = await send(
            ctx, group, "GET", f"/{found['id']}/versions/{earlier}/diff", {"to_version_id": later}
        )
        return compact_diff(diff, with_unchanged=with_unchanged)

    @server.tool(annotations=DELETE)
    async def delete_bylaw(
        ctx: Context, bylaw: BylawArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a regulation (Satzung, Ordnung, bylaw) of the committee (Ausschuss) that never
        applied, with its drafts (needs ausschuss.vorlagen). A regulation with an adopted, valid
        or superseded version is kept: Tutti answers 409. With dry_run=true (default) it only
        names the regulation and the versions it has."""
        await require(ctx, group, "ausschuss.vorlagen")
        found = await find_bylaw(ctx, group, bylaw)
        versions = await send(ctx, group, "GET", f"/{found['id']}/versions")
        if any(each["status"] != "draft" for each in versions):
            raise ToolError(
                "Tutti antwortet 409: Eine Satzung oder Ordnung mit beschlossener oder geltender "
                "Fassung lässt sich nicht löschen."
            )
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_delete": compact_bylaw(found),
                "versions": [compact_version(each) for each in versions],
                "note": "Nichts gelöscht. Zum Löschen noch einmal mit dry_run=false aufrufen.",
            }
        await send(ctx, group, "DELETE", f"/{found['id']}")
        return {"dry_run": False, "written": True, "deleted": compact_bylaw(found)}

    @server.tool(annotations=DELETE)
    async def delete_bylaw_version(
        ctx: Context,
        bylaw: BylawArg,
        group: GroupArg = None,
        version_id: VersionIdArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a draft (Entwurf) of a regulation (Satzung, Ordnung, bylaw) of the committee
        (Ausschuss) with its sections (needs ausschuss.vorlagen). Default is the draft; a version
        that is no draft (adopted, in force, superseded) cannot be deleted, Tutti answers 409.
        With dry_run=true (default) it only names the draft."""
        await require(ctx, group, "ausschuss.vorlagen")
        found = await find_bylaw(ctx, group, bylaw)
        draft = await draft_of(ctx, group, found, version_id)
        if draft["status"] != "draft":
            raise ToolError(
                f"Tutti antwortet 409: Die Fassung hat den Status {draft['status']}, nur ein "
                "Entwurf lässt sich löschen."
            )
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "bylaw": compact_bylaw(found),
                "would_delete": compact_version(draft),
                "note": "Nichts gelöscht. Zum Löschen noch einmal mit dry_run=false aufrufen.",
            }
        await send(ctx, group, "DELETE", f"/{found['id']}/versions/{draft['id']}")
        return {"dry_run": False, "written": True, "deleted": compact_version(draft)}
