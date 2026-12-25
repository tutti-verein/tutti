# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the module "Mitgliederverwaltung" (#708).

Tools for the module: whether it is on in a group, the value lists (#710), the people of the card
index (#711: search, master sheet, create, change) and their histories (#712: add, change,
delete and switch a status, area, function or instrument, change a status or area for many).
Further the own entry "Meine Daten" (mitglieder.selbst), the consents and the notices of changed
data (#715). More follow with the issues of the milestone "Modul: Mitgliederverwaltung".
Deleting a person and creating an access link are locked for the assistant and have no tool (#1078).
Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: 403 without ``mitglieder.lesen`` and a clear message when the module is off.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold
from tutti.modules.mitglieder.consent_models import ConsentChanges
from tutti.modules.mitglieder.own_api import OwnContactPatch, OwnPatch
from tutti.modules.mitglieder.people_api import ContactIn, PersonIn, PersonPatch, SortKey
from tutti.modules.mitglieder.periods_api import PeriodIn, PeriodPatch, SwitchIn
from tutti.modules.mitglieder.values_api import RegisterValueIn, RegisterValuePatch

BASE = "/register"
VALUES = f"{BASE}/values"
PEOPLE = f"{BASE}/people"
USERS = f"{BASE}/users"
ME = f"{BASE}/me"
CHANGES = f"{BASE}/changes"
KindArg = Literal["status", "area", "function", "qualification", "relation"]
PeriodKindArg = Literal["status", "areas", "functions", "instruments"]
# The value list a history draws from (instruments come from the catalog instead)
LIST_OF = {"status": "status", "areas": "area", "functions": "function"}
ValueArg = Annotated[
    str,
    Field(
        description="UUID of the value, or its name as list_register_values shows it (ignoring "
        "case); a name used in several lists must be given as UUID or with kind"
    ),
]


def resolve(rows: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Picks a value from the list by UUID or by name (ignoring case and accents).

    :param rows: The ``RegisterValueOut`` rows, already narrowed to a kind if the caller asked.
    :param wanted: UUID or name from the assistant.
    :return: The row.
    :raises ToolError: 404 when nothing matches, 409 when a name matches in several lists.
    """
    text = wanted.strip()
    if is_uuid(text):
        found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
    else:
        found = [r for r in rows if fold(r["name"]) == fold(text)]
    if not found:
        raise not_found(f"Den Eintrag „{wanted}“")
    if len(found) > 1:
        kinds = ", ".join(r["kind"] for r in found)
        raise refuse(409, f"„{wanted}“ steht in mehreren Listen ({kinds}), gib kind an.")
    return found[0]


PersonOfMine = Annotated[
    str | None,
    Field(
        description="UUID of a minor child you maintain as guardian (list_my_register_people); "
        "left out it is your own entry"
    ),
]


def me_path(person: str | None) -> str:
    """Builds the API path of "Meine Daten" for your own entry or a maintained child.

    :param person: UUID of the child, ``None`` or empty for the own entry.
    :return: ``/register/me`` or ``/register/me/people/<id>``.
    :raises ToolError: 422 for text that is no UUID.
    """
    if person is None or not person.strip():
        return ME
    if not is_uuid(person.strip()):
        raise refuse(422, "Gib die UUID der Person an (list_my_register_people).")
    return f"{ME}/people/{uuid.UUID(person.strip())}"


def register_register_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the member records on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def get_register_info(ctx: Context, group: GroupArg = None) -> Any:
        """Check whether the member records (Mitgliederverwaltung) are on in a group and the
        member may read them (needs mitglieder.lesen); answers 404 when the module is off. The
        card index belongs to the club: every group of it with the module on shows the same."""
        return await call(ctx, group, "GET", BASE)

    async def values_of(ctx: Context, group: str | None, kind: str | None = None) -> list[Any]:
        """Reads the value lists of the club.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param kind: Only this list.
        :return: The ``RegisterValueOut`` rows of the API.
        """
        return await call(ctx, group, "GET", VALUES, {"kind": kind} if kind else None)

    async def find(ctx: Context, group: str | None, wanted: str, kind: str | None) -> dict:
        """Finds a value by UUID or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name.
        :param kind: Narrows a name to one list.
        :return: The value row.
        :raises ToolError: 404 for no match, 409 for a name used in several lists.
        """
        return resolve(await values_of(ctx, group, kind), wanted)

    @server.tool(annotations=READ)
    async def list_register_values(
        ctx: Context, kind: KindArg | None = None, group: GroupArg = None
    ) -> Any:
        """List the value lists of the member records (needs mitglieder.lesen): statuses, areas,
        functions, qualifications and relations with their order (the first running status is
        the main status), archived ones marked, the group of an area, the role of a function and
        how many periods use each value (usage). The lists belong to the club."""
        rows = await values_of(ctx, group, kind)
        return {"count": len(rows), "values": rows}

    @server.tool(annotations=WRITE)
    async def create_register_value(
        ctx: Context, data: RegisterValueIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a value at the end of a list of the member records (needs
        mitglieder.einrichten). An area may point at a group of the club (group_id). A function with
        a role (role_id) is refused (403), a person links roles in Tutti. A status may say what it
        means (meaning: left and deceased end the membership, external, helper and guest are no
        members); leaving, figures and honours go by that and not by the name. A function may carry
        the name its association uses (association_name). 409 for a name already in the list."""
        # What was left out stays out: a status then gets the meaning of its name (#1066)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            same = [
                v["name"]
                for v in await values_of(ctx, group, data.kind)
                if fold(v["name"]) == fold(data.name)
            ]
            return plan(would_create=body, same_name_exists=same)
        return done(value=await call(ctx, group, "POST", VALUES, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_value(
        ctx: Context,
        value: ValueArg,
        data: RegisterValuePatch,
        kind: KindArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename, archive (archived=true) or restore (archived=false) a value of the member
        records, or change its group (needs mitglieder.einrichten). A new name shows
        everywhere at once because periods point at the value; an archived value stays on old
        records but is no longer offered. Fields left out stay, null removes a group or the
        meaning of a status. Another group or null for an area takes effect at once: whoever
        belongs to the area loses the membership in the old group and gets one in the new group,
        so tell the user first (dry_run shows the periods that use the value).
        Changing or removing the role of a function (role_id) is refused (403), a person does
        that in Tutti."""
        found = await find(ctx, group, value, kind)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(
                value={k: found[k] for k in ("id", "kind", "name", "usage")},
                would_change=body,
            )
        changed = await call(ctx, group, "PATCH", f"{VALUES}/{found['id']}", body=body)
        return done(value=changed)

    @server.tool(annotations=DELETE)
    async def delete_register_value(
        ctx: Context,
        value: ValueArg,
        kind: KindArg | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a value of the member records that no period uses (needs
        mitglieder.einrichten); 409 with the number of uses otherwise, archive it then. With
        dry_run=true (default) it only names the value and says whether it could go; call again
        with dry_run=false to delete."""
        found = await find(ctx, group, value, kind)
        shown = {k: found[k] for k in ("id", "kind", "name", "usage")}
        if dry_run:
            return plan(would_delete=shown, deletable=found["usage"] == 0)
        await call(ctx, group, "DELETE", f"{VALUES}/{found['id']}")
        return done(deleted=shown)

    @server.tool(annotations=WRITE)
    async def reorder_register_values(
        ctx: Context,
        kind: KindArg,
        values: Annotated[
            list[str],
            Field(
                max_length=1000,
                description="Values of that list (UUID or name) in the new order; values not "
                "named follow in their old order",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the order of one value list of the member records (needs mitglieder.einrichten).
        The order decides which running status is the main status of a person."""
        rows = await values_of(ctx, group, kind)
        ids = [resolve(rows, wanted)["id"] for wanted in values]
        if dry_run:
            named = set(ids)
            rest = [r["id"] for r in rows if r["id"] not in named]
            return plan(kind=kind, would_order=ids + rest)
        ordered = await call(ctx, group, "PUT", f"{VALUES}/order", body={"kind": kind, "ids": ids})
        return done(values=ordered)

    # --- People of the card index (#711) -------------------------------------------------

    async def person_of(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a person by UUID, exact member number or exact name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID, member number or full name (case and accents do not matter).
        :return: The list row of the person.
        :raises ToolError: 404 when nobody matches, 409 with the candidates when several do.
        """
        text = wanted.strip()
        if is_uuid(text):
            sheet = await call(ctx, group, "GET", f"{PEOPLE}/{uuid.UUID(text)}")
            return {"id": sheet["id"], "member_number": sheet["member_number"]} | {
                "name": f"{sheet['first_name']} {sheet['last_name']}".strip()
            }
        page = await call(ctx, group, "GET", PEOPLE, {"q": text, "per_page": 10})
        # Only an exact member number or an exact name counts, never a hit on city or contact
        found = [
            r
            for r in page["items"]
            if r["member_number"].casefold() == text.casefold() or fold(r["name"]) == fold(text)
        ]
        if not found:
            if page["items"]:
                names = "; ".join(f"{r['member_number']} {r['name']}" for r in page["items"])
                raise refuse(
                    404,
                    f"Keine Person mit genau dieser Mitgliedsnummer oder diesem Namen „{wanted}“. "
                    f"Ähnliche Treffer: {names}. Gib UUID, Nummer oder vollen Namen an.",
                )
            raise not_found(f"Die Person „{wanted}“")
        if len(found) > 1:
            names = "; ".join(f"{r['member_number']} {r['name']}" for r in found)
            raise refuse(409, f"„{wanted}“ passt auf mehrere Personen ({names}), gib die UUID an.")
        return found[0]

    @server.tool(annotations=READ)
    async def search_register_people(
        ctx: Context,
        q: Annotated[
            str, Field(max_length=200, description="Words in name, member number, city or contact")
        ] = "",
        status: Annotated[str | None, Field(description="Status name or UUID")] = None,
        area: Annotated[str | None, Field(description="Area name or UUID")] = None,
        function: Annotated[str | None, Field(description="Function name or UUID")] = None,
        instrument: Annotated[
            uuid.UUID | None,
            Field(description="Catalog id of an instrument (instruments of get_register_person)"),
        ] = None,
        field: Annotated[
            str | None,
            Field(description="Custom field to filter by, name or UUID (list_register_fields)"),
        ] = None,
        field_value: Annotated[
            str,
            Field(
                max_length=500,
                description="Wanted value of that field: text, a number, YYYY-MM-DD, 1 or 0 for "
                "yes/no (0 also holds for people without a value) or the name of a choice",
            ),
        ] = "",
        incomplete: Annotated[
            Literal["any", "contacts", "mandate"] | None,
            Field(
                description="Only people who lack something: contacts (no contact value), mandate "
                "(direct debit without a mandate, needs mitglieder.beitraege) or any of both"
            ),
        ] = None,
        former: Annotated[
            bool,
            Field(
                description="true also lists people who left or died (status Ausgetreten or "
                "Verstorben on the day); by default they are left out unless status is given"
            ),
        ] = False,
        unguarded: Annotated[
            bool,
            Field(description="true lists only minors without a guardian among their relations"),
        ] = False,
        on: Annotated[
            str | None, Field(description="Day (YYYY-MM-DD) of the filters, default today")
        ] = None,
        sort: Annotated[
            SortKey, Field(description="number, name, city, age or status; a leading - reverses")
        ] = "number",
        page: Annotated[int, Field(ge=1, le=10000)] = 1,
        per_page: Annotated[int, Field(ge=1, le=200)] = 50,
        group: GroupArg = None,
    ) -> Any:
        """Search the people of the member records (needs mitglieder.lesen): list with main
        status, areas, city, age on the day and whether a photo exists. Status, area and function
        filters hold on the day `on`, so you can ask who was in an area on a past day; field and
        field_value filter by a custom field. The card index belongs to
        the club, every group with the module on shows the same people."""
        params: dict[str, Any] = {"q": q, "on": on, "sort": sort, "page": page}
        params["per_page"] = per_page
        if former:
            params["former"] = True
        if incomplete:
            params["incomplete"] = incomplete

        if unguarded:
            params["unguarded"] = True
        for key, kind, wanted in (
            ("status_id", "status", status),
            ("area_id", "area", area),
            ("function_id", "function", function),
        ):
            if wanted:
                params[key] = (await find(ctx, group, wanted, kind))["id"]
        if instrument:
            params["instrument_id"] = str(instrument)
        if field:
            fields = await call(ctx, group, "GET", f"{BASE}/fields")
            text = field.strip()
            hit = [f for f in fields if f["id"] == text.lower() or fold(f["name"]) == fold(text)]
            if not hit:
                raise not_found(f"Das Feld „{field}“")
            params["field_id"] = hit[0]["id"]
            params["field_value"] = field_value
        return await call(ctx, group, "GET", PEOPLE, params)

    @server.tool(annotations=READ)
    async def get_register_person(
        ctx: Context,
        person: Annotated[
            str, Field(description="UUID, member number or name as search_register_people shows")
        ],
        on: Annotated[str | None, Field(description="Day (YYYY-MM-DD), default today")] = None,
        group: GroupArg = None,
    ) -> Any:
        """Read the master sheet of a person (needs mitglieder.lesen): data, contacts, statuses,
        areas, functions and instruments. The memo is null without mitglieder.bearbeiten."""
        found = await person_of(ctx, group, person)
        return await call(ctx, group, "GET", f"{PEOPLE}/{found['id']}", {"on": on})

    @server.tool(annotations=WRITE)
    async def create_register_person(
        ctx: Context, data: PersonIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a person to the member records (needs mitglieder.bearbeiten). A first or last
        name is required; the member number defaults to the next free one (409 if taken). A
        person with the same name and birth date is reported as 409 unless confirm_duplicate is
        true. With dry_run=true (default) it only shows what would be created and the possible
        duplicates; call again with dry_run=false to create."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            words = f"{data.first_name} {data.last_name}".strip()
            hits = (
                await call(ctx, group, "GET", PEOPLE, {"q": words, "per_page": 10})
                if words and data.birth_date
                else {"items": []}
            )
            same = [
                {"id": r["id"], "member_number": r["member_number"], "name": r["name"]}
                for r in hits["items"]
                if fold(r["name"]) == fold(words)
                and (await call(ctx, group, "GET", f"{PEOPLE}/{r['id']}"))["birth_date"]
                == str(data.birth_date)
            ]
            return plan(would_create=body, possible_duplicates=same)
        return done(person=await call(ctx, group, "POST", PEOPLE, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_person(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        data: PersonPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change master data, member number or contacts of a person (needs
        mitglieder.bearbeiten). Fields left out stay, null empties a text or date; contacts
        replaces the whole contact list. With dry_run=true (default) it only names the person
        and the change."""
        found = await person_of(ctx, group, person)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(person=found, would_change=sorted(body))
        changed = await call(ctx, group, "PATCH", f"{PEOPLE}/{found['id']}", body=body)
        return done(person=changed)

    # --- Histories of a person (#712) -----------------------------------------------------

    async def ref_body(
        ctx: Context, group: str | None, kind: str, value: str | None
    ) -> dict[str, Any]:
        """Names the value of a period for the API body.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param kind: The history.
        :param value: Name or UUID of the value, or of the catalog instrument.
        :return: ``{"value_id": ...}``, ``{"instrument_id": ...}`` or ``{"instrument_name": ...}``,
            empty without a value.
        :raises ToolError: 404 or 409 when a value name matches nothing or several lists.
        """
        if not value:
            return {}
        if kind == "instruments":
            return (
                {"instrument_id": value} if is_uuid(value.strip()) else {"instrument_name": value}
            )
        return {"value_id": (await find(ctx, group, value, LIST_OF[kind]))["id"]}

    async def fee_plan(
        ctx: Context, group: str | None, verb: str, path: str, kind: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        """Asks what a change of a status would do to fees (#1224), for a plan.

        The API plays the real call through and saves nothing, so a change it refuses is refused
        here already.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param verb: Method of the real call.
        :param path: Path of the real call.
        :param kind: The history; only a status can be a leaving.
        :param body: Body of the real call.
        :return: ``would_end_fees`` and ``would_end_fee_count`` when fees would end (the first one
            is empty without the fees right), ``kept_ended_fee_count`` when some stay ended.
        """
        if kind != "status":
            return {}
        result = await call(ctx, group, verb, path, {"dry_run": True}, body=body)
        out: dict[str, Any] = {}
        if result["ended_fee_count"]:
            out["would_end_fees"] = result["ended_fees"]
            out["would_end_fee_count"] = result["ended_fee_count"]
        if result["kept_ended_fee_count"]:
            out["kept_ended_fee_count"] = result["kept_ended_fee_count"]
        return out

    async def kept_fees(
        ctx: Context, group: str | None, person_id: str, kind: str, period: str
    ) -> dict[str, Any]:
        """Asks how many fees ended with a leaving and stay ended when it is deleted (#1224).

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param person_id: The person.
        :param kind: The history; only a status can be a leaving.
        :param period: UUID of the period.
        :return: ``kept_ended_fee_count``, nothing without such fees.
        """
        if kind != "status":
            return {}
        sheet = await call(ctx, group, "GET", f"{PEOPLE}/{person_id}")
        wanted = period.strip().lower()
        count = next(
            (row.get("ended_fee_count") for row in sheet["statuses"] if row["id"] == wanted), None
        )
        return {"kept_ended_fee_count": count} if count else {}

    @server.tool(annotations=WRITE)
    async def add_register_period(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        kind: PeriodKindArg,
        value: Annotated[
            str,
            Field(
                description="Name or UUID of the status, area or function as list_register_values "
                "shows it; for instruments the name or UUID of the catalog instrument"
            ),
        ],
        data: PeriodIn | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a period to the status, areas, functions or instruments of a person (needs
        mitglieder.bearbeiten). Give the days in data (valid_from defaults to today, null when
        nobody knows the day; valid_to empty = runs on; remark, counts_for_honours for a status,
        rank for an instrument); the value is the argument value, not data.value_id. An archived
        value is refused (422), an overlap with a period of the same value is saved and returned
        in warnings. A leaving that would delete or cut what the person has had since is refused
        (409). A status that means a leaving or a death also ends the running fees of the person
        and those the person pays for others: the dry run names them in would_end_fees, the
        answer in ended_fees. Tell the user about them first. Without mitglieder.beitraege the
        list is empty and only the number is told (would_end_fee_count, ended_fee_count).
        A function that gives a role (role_id in list_register_values) is refused (403), a person
        changes roles in Tutti. With dry_run=true (default) it only shows what would be added."""
        found = await person_of(ctx, group, person)
        given = data or PeriodIn()
        body = given.model_dump(mode="json", by_alias=True, exclude_none=True)
        if given.valid_from is None and "valid_from" in given.model_fields_set:
            body["valid_from"] = None
        body.pop("value_id", None)
        body.pop("instrument_id", None)
        body.pop("instrument_name", None)
        body |= await ref_body(ctx, group, kind, value)
        if dry_run:
            path = f"{PEOPLE}/{found['id']}/{kind}"
            fees = await fee_plan(ctx, group, "POST", path, kind, body)
            return plan(person=found, kind=kind, would_add=body, **fees)
        made = await call(ctx, group, "POST", f"{PEOPLE}/{found['id']}/{kind}", body=body)
        return done(result=made)

    @server.tool(annotations=WRITE)
    async def update_register_period(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        kind: PeriodKindArg,
        period: Annotated[str, Field(description="UUID of the period, from get_register_person")],
        data: PeriodPatch,
        value: Annotated[
            str | None, Field(description="New value (name or UUID), only to change it")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the days, value, remark, honours flag or rank of a period of a person (needs
        mitglieder.bearbeiten). Fields left out stay, valid_to null reopens the period. A
        function that gives a role is refused (403), a person changes roles in Tutti. So is a
        leaving that would delete or cut what the person has had since (409). A new leaving ends
        fees like add_register_period, the dry run names them as well. When a leaving is moved or
        turned into another status, the fees that ended with it stay ended
        (kept_ended_fee_count): tell the user, new ones may be needed. With
        dry_run=true (default) it only names the period and the change."""
        found = await person_of(ctx, group, person)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        for key in ("value_id", "instrument_id", "instrument_name"):
            body.pop(key, None)
        body |= await ref_body(ctx, group, kind, value)
        if dry_run:
            path = f"{PEOPLE}/{found['id']}/{kind}/{period}"
            fees = await fee_plan(ctx, group, "PATCH", path, kind, body)
            return plan(person=found, kind=kind, period=period, would_change=body, **fees)
        changed = await call(
            ctx, group, "PATCH", f"{PEOPLE}/{found['id']}/{kind}/{period}", body=body
        )
        return done(result=changed)

    @server.tool(annotations=DELETE)
    async def delete_register_period(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        kind: PeriodKindArg,
        period: Annotated[str, Field(description="UUID of the period")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a period of a person for good (needs mitglieder.bearbeiten). To end a status
        or area use switch_register_period or update_register_period with valid_to instead.
        A function that gives a role is refused (403), a person changes roles in Tutti. The fees
        that ended with a deleted leaving stay ended (kept_ended_fee_count): tell the user first.
        With dry_run=true (default) it only names the period."""
        found = await person_of(ctx, group, person)
        fees = await kept_fees(ctx, group, found["id"], kind, period)
        if dry_run:
            return plan(would_delete={"person": found, "kind": kind, "period": period}, **fees)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{found['id']}/{kind}/{period}")
        return done(deleted={"person": found["id"], "kind": kind, "period": period}, **fees)

    @server.tool(annotations=WRITE)
    async def switch_register_period(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        kind: PeriodKindArg,
        value: Annotated[str, Field(description="The new value (name or UUID)")],
        data: SwitchIn | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Switch a person to a new status, area, function or instrument on a cut-off day (needs
        mitglieder.bearbeiten): the running period ends the day before data.on (default today)
        and the new one starts on it, without a gap or an overlap. Name data.period_id when
        several periods run (422 otherwise). Without a running period it only adds the new one.
        A leaving after which something began already is refused (409), add it with valid_to.
        A leaving or a death also ends the running fees of the person and those the person pays
        for others: the dry run names them in would_end_fees, the answer in ended_fees (without
        mitglieder.beitraege only their number, as in add_register_period).
        A function that gives a role is refused (403), a person changes roles in Tutti.
        With dry_run=true (default) it only shows the switch."""
        found = await person_of(ctx, group, person)
        body = (data or SwitchIn()).model_dump(mode="json", by_alias=True, exclude_none=True)
        for key in ("value_id", "instrument_id", "instrument_name"):
            body.pop(key, None)
        body |= await ref_body(ctx, group, kind, value)
        if dry_run:
            path = f"{PEOPLE}/{found['id']}/{kind}/switch"
            fees = await fee_plan(ctx, group, "POST", path, kind, body)
            return plan(person=found, kind=kind, would_switch=body, **fees)
        made = await call(ctx, group, "POST", f"{PEOPLE}/{found['id']}/{kind}/switch", body=body)
        return done(result=made)

    @server.tool(annotations=WRITE)
    async def bulk_register_periods(
        ctx: Context,
        action: Annotated[
            Literal["assign", "end"],
            Field(description="assign gives the value from valid_from on, end ends it on valid_to"),
        ],
        kind: Literal["status", "areas"],
        people: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=500,
                description="People as UUID, member number or full name",
            ),
        ],
        value: Annotated[str, Field(description="The status or area (name or UUID)")],
        valid_from: Annotated[
            str | None, Field(description="Only assign: start day YYYY-MM-DD, default today")
        ] = None,
        valid_to: Annotated[
            str | None, Field(description="Only end: last day YYYY-MM-DD, default today")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Give many people a status or area, or end it for them (needs mitglieder.bearbeiten).
        The answer lists every person as ok or skipped with the reason (already holds the value,
        value does not run, entered again after a leaving) and in ended_fees the fees that end
        with a leaving or a death, also those the person pays for others: tell the user about
        them first. Without mitglieder.beitraege only ended_fee_count tells their number. With
        dry_run=true (default) nothing is changed and the list shows what would happen; call
        again with dry_run=false to apply it."""
        ids = [(await person_of(ctx, group, wanted))["id"] for wanted in people]
        body: dict[str, Any] = {
            "action": action,
            "kind": kind,
            "person_ids": ids,
            "value_id": (await find(ctx, group, value, LIST_OF[kind]))["id"],
            "dry_run": dry_run,
        }
        if valid_from:
            body["valid_from"] = valid_from
        if valid_to:
            body["valid_to"] = valid_to
        outcome = await call(ctx, group, "POST", f"{PEOPLE}/bulk-periods", body=body)
        return plan(outcome=outcome) if dry_run else done(outcome=outcome)

    # --- Logins of the people: access link and linking (#713) -----------------------------

    async def user_of(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a candidate login by UUID or exact name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or full display name (case and accents do not matter).
        :return: The candidate row (id and name).
        :raises ToolError: 404 when no candidate matches, 409 when several do.
        """
        text = wanted.strip()
        rows = await call(ctx, group, "GET", USERS, {"q": "" if is_uuid(text) else text})
        if is_uuid(text):
            found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
        else:
            found = [r for r in rows if fold(r["display_name"]) == fold(text)]
        if not found:
            raise not_found(f"Das Konto „{wanted}“ unter den Kandidaten")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ passt auf mehrere Konten, gib die UUID an.")
        return found[0]

    @server.tool(annotations=READ)
    async def list_register_user_candidates(
        ctx: Context,
        q: Annotated[str, Field(max_length=100, description="Part of the name")] = "",
        group: GroupArg = None,
    ) -> Any:
        """List the logins a person of the member records may be linked to (needs
        mitglieder.bearbeiten): users without a record in this club, no service accounts, only
        those who wait without a group or belong to a group of this club. In an installation with
        several clubs those who wait are missing, the keeper creates an access link for them in
        Tutti. Id and name only; nobody is linked by name automatically, the keeper picks."""
        rows = await call(ctx, group, "GET", USERS, {"q": q})
        return {"count": len(rows), "users": rows}

    @server.tool(annotations=DELETE)
    async def revoke_register_access_link(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Revoke the open access link of a person (needs mitglieder.bearbeiten); without an open
        link nothing changes. With dry_run=true (default) it only names the person."""
        found = await person_of(ctx, group, person)
        if dry_run:
            return plan(would_revoke_link_of=found)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{found['id']}/access-link")
        return done(revoked_link_of=found)

    @server.tool(annotations=WRITE)
    async def link_register_user(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        user: Annotated[
            str, Field(description="UUID or full name from list_register_user_candidates")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link a login to a person of the member records (needs mitglieder.bearbeiten). The
        login joins the groups of the person's running areas as a member. 409 when the person
        is linked already, 404 for a login that is no candidate (linked already, another club),
        403 when a function of the person gives a role (a person does that in Tutti) or when it is
        your own login, the person has bank data and you lack mitglieder.beitraege. With
        dry_run=true (default) it only names both."""
        found = await person_of(ctx, group, person)
        candidate = await user_of(ctx, group, user)
        if dry_run:
            return plan(person=found, would_link_user=candidate)
        linked = await call(
            ctx, group, "PUT", f"{PEOPLE}/{found['id']}/user", body={"user_id": candidate["id"]}
        )
        return done(person=linked)

    @server.tool(annotations=DELETE)
    async def unlink_register_user(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        wrong_link: Annotated[
            bool,
            Field(description="The login never was this person, only when the member says so"),
        ] = False,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Cut the link between a person and their login (needs mitglieder.bearbeiten). The
        memberships the register created end, memberships made by hand stay. Loans and helper
        cards of the login go on counting as those of the person when their data are disclosed or
        erased; with wrong_link=true they do not, for a link that was a mistake. 409 when the person
        has no login, 403 when a function of the person gives a role (a person does that in
        Tutti). With dry_run=true (default) it only names the person."""
        found = await person_of(ctx, group, person)
        if dry_run:
            return plan(would_unlink=found, wrong_link=wrong_link)
        params = {"wrong_link": True} if wrong_link else None
        unlinked = await call(ctx, group, "DELETE", f"{PEOPLE}/{found['id']}/user", params)
        return done(person=unlinked)

    # --- Own master sheet, consents and changed data (#715) --------------------------------

    @server.tool(annotations=READ)
    async def get_my_register_entry(
        ctx: Context, group: GroupArg = None, person: PersonOfMine = None
    ) -> Any:
        """Read your own entry of the member records, "Meine Daten" (needs mitglieder.selbst):
        data, contacts with their ids and sharing level, consents with date, statuses, areas,
        functions, instruments and your bank data (payment method, masked IBAN hint, account
        holder, SEPA mandate; null when nothing is stored). The memo is never part of it. 404
        when your login is linked to no entry of the club. With person it is the entry of a minor
        child you maintain as guardian (404 for anybody else). The entry of a minor is always
        without bank data."""
        return await call(ctx, group, "GET", me_path(person))

    @server.tool(annotations=READ)
    async def list_my_register_people(ctx: Context, group: GroupArg = None) -> Any:
        """List the entries you maintain in "Meine Daten" (needs mitglieder.selbst): your own and
        those of minor children without a login of whom you are guardian (a relation of a kind
        marked as guardian). Each has id, name, own and minor. Pass the id as person to the
        other "my entry" tools. The access ends by itself when the child turns 18 or logs in."""
        rows = await call(ctx, group, "GET", f"{ME}/people")
        return {"count": len(rows), "people": rows}

    @server.tool(annotations=WRITE)
    async def update_my_register_entry(
        ctx: Context, data: OwnPatch, group: GroupArg = None, person: PersonOfMine = None
    ) -> dict[str, Any]:
        """Change your own address and your consents (needs mitglieder.selbst): street,
        postal_code, city, district, country and consents (photo_web, photo_tutti, association,
        birthday: true gives, false withdraws). Fields left out stay. Name, birth data, status,
        memo and the rest cannot be changed by you (422); ask the member keeper. The keeper sees a
        notice that something changed, without the values. Contacts have their own tools. With
        person you change the entry of a minor child you maintain as guardian."""
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return done(entry=await call(ctx, group, "PATCH", me_path(person), body=body))

    @server.tool(annotations=WRITE)
    async def add_my_register_contact(
        ctx: Context, data: ContactIn, group: GroupArg = None, person: PersonOfMine = None
    ) -> dict[str, Any]:
        """Add a phone number or email address to your own entry (needs mitglieder.selbst).
        sharing says who may see it: intern (board only, default), verein (own club) or
        verband (association). The keeper sees a notice that your contacts changed. With person it
        is a contact of a minor child you maintain as guardian."""
        body = data.model_dump(mode="json", by_alias=True)
        return done(
            contact=await call(ctx, group, "POST", f"{me_path(person)}/contacts", body=body)
        )

    async def my_contact(
        ctx: Context, group: str | None, wanted: str, person: str | None = None
    ) -> dict[str, Any]:
        """Finds a contact of the own entry by UUID or exact value.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or the number or address as ``get_my_register_entry`` shows it.
        :param person: UUID of the maintained child, ``None`` for the own entry.
        :return: The contact.
        :raises ToolError: 404 when nothing matches, 409 when several do.
        """
        text = wanted.strip()
        contacts = (await call(ctx, group, "GET", me_path(person)))["contacts"]
        if is_uuid(text):
            found = [c for c in contacts if c["id"] == str(uuid.UUID(text))]
        else:
            found = [c for c in contacts if fold(c["value"]) == fold(text)]
        if not found:
            raise not_found(f"Den Kontakt „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ passt auf mehrere Kontakte, gib die UUID an.")
        return found[0]

    @server.tool(annotations=WRITE)
    async def update_my_register_contact(
        ctx: Context,
        contact: Annotated[str, Field(description="UUID of the contact or its exact value")],
        data: OwnContactPatch,
        group: GroupArg = None,
        person: PersonOfMine = None,
    ) -> dict[str, Any]:
        """Change a contact of your own entry (needs mitglieder.selbst): kind, scope, value,
        remark or sharing (intern, verein, verband). Fields left out stay. 404 for a contact that
        is not yours. The keeper sees a notice, without the values."""
        found = await my_contact(ctx, group, contact, person)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return done(
            contact=await call(
                ctx, group, "PATCH", f"{me_path(person)}/contacts/{found['id']}", body=body
            )
        )

    @server.tool(annotations=DELETE)
    async def delete_my_register_contact(
        ctx: Context,
        contact: Annotated[str, Field(description="UUID of the contact or its exact value")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
        person: PersonOfMine = None,
    ) -> dict[str, Any]:
        """Delete a contact of your own entry (needs mitglieder.selbst), or of a minor child you
        maintain with person. With dry_run=true (default) it only names the contact; call again
        with dry_run=false to delete."""
        found = await my_contact(ctx, group, contact, person)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{me_path(person)}/contacts/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=WRITE)
    async def set_register_consents(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        data: ConsentChanges,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter consents of a person, for example from a paper consent (needs
        mitglieder.bearbeiten): photo_web, photo_tutti, association, birthday (true gives, false
        withdraws; fields left out stay). The change is recorded with your name and the date.
        With dry_run=true (default) it only names the person and the change."""
        found = await person_of(ctx, group, person)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(person=found, would_set=body)
        result = await call(ctx, group, "PUT", f"{PEOPLE}/{found['id']}/consents", body=body)
        return done(person=found, consents=result)

    @server.tool(annotations=READ)
    async def list_register_changes(ctx: Context, group: GroupArg = None) -> Any:
        """List what members changed on their own entries and nobody ticked off yet (needs
        mitglieder.bearbeiten), the oldest first: person, part (address, contact, sharing,
        consent, photo), when and by whom. Never the values; read them on the master sheet."""
        rows = await read_all(lambda page: call(ctx, group, "GET", CHANGES, page))
        return {"count": len(rows), "changes": rows}

    @server.tool(annotations=WRITE)
    async def resolve_register_change(
        ctx: Context,
        change: Annotated[str, Field(description="UUID of the notice from list_register_changes")],
        group: GroupArg = None,
    ) -> dict[str, Any]:
        """Tick off a notice of changed data as done (needs mitglieder.bearbeiten). A notice that
        is done already stays as it is."""
        if not is_uuid(change.strip()):
            raise refuse(422, "Gib die UUID des Hinweises an (list_register_changes).")
        notice = await call(ctx, group, "POST", f"{CHANGES}/{uuid.UUID(change.strip())}/done")
        return done(change=notice)
