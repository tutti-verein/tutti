# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the honours of the member records (#717).

The catalogue (list for every reader; create, change, delete, order and the default steps with
``mitglieder.einrichten``), the rules of the club for all honours (#1440, #1442), the honours of a
person (list for every reader; enter, change and remove with ``mitglieder.bearbeiten``) and the
honours falling due in a year, with the status of the honorary members (#1441): who reaches an
honour on 31 December, planning, awarding and unplanning a selection in one step, and handing the
list to the committee as a topic (#960). People and honours are named by UUID or by their name as
the lists show them. Downloads (the order list as CSV and the certificates) and the upload of a
certificate are binary and have no tool (``EXCEPTIONS`` of ``tests/test_mcp_api_coverage.py``).
Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply, and every writing tool answers a plan unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from functools import partial
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.mcp_server.register_common import PEOPLE, find_person_id
from tutti.mcp_server.shift_tools import Require
from tutti.modules.mitglieder.honours import DEFAULT_HONOURS, missing_default_honours
from tutti.modules.mitglieder.honours_api import (
    YEAR_RULE,
    CeremonyYear,
    HonourIn,
    HonourPatch,
    HonourSettingsPatch,
    PersonHonourPatch,
)

BASE = "/register"
CATALOGUE = f"{BASE}/honour-catalog"
DUE = f"{BASE}/honours"
SETTINGS = f"{BASE}/honour-settings"
HonourArg = Annotated[
    str, Field(description="UUID of the honour, or its name as list_register_honours shows it")
]
PersonArg = Annotated[str, Field(description="UUID, member number or name")]
YearArg = Annotated[
    int | None, Field(ge=1900, le=2200, description="The year, this year when left out")
]


class SelectedHonour(BaseModel):
    """One person and the honour they are selected for."""

    person: PersonArg
    honour: HonourArg


def pick_honour(rows: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Picks an honour from the catalogue by UUID or by name (ignoring case and accents).

    :param rows: The ``HonourOut`` rows.
    :param wanted: UUID or name from the assistant.
    :return: The row.
    :raises ToolError: 404 when nothing matches.
    """
    text = wanted.strip()
    if is_uuid(text):
        found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
    else:
        found = [r for r in rows if fold(r["name"]) == fold(text)]
    if not found:
        raise not_found(f"Die Ehrung „{wanted}“")
    return found[0]


def register_register_honour_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of the honours on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a tool call when the member lacks a permission.
    """

    async def catalogue(ctx: Context, group: str | None) -> list[dict[str, Any]]:
        """Reads the catalogue of the club.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :return: The ``HonourOut`` rows of the API.
        """
        return await call(ctx, group, "GET", CATALOGUE)

    person_id = partial(find_person_id, call)

    async def entry_of(
        ctx: Context, group: str | None, person: str, honour: str
    ) -> tuple[str, dict[str, Any]]:
        """Finds the entry of a person for an honour.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param person: Person as the assistant named them.
        :param honour: Honour as the assistant named it.
        :return: The id of the person and the ``PersonHonourOut`` row.
        :raises ToolError: 404 when the person does not hold the honour.
        """
        pid = await person_id(ctx, group, person)
        wanted = pick_honour(await catalogue(ctx, group), honour)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/honours")
        found = [r for r in rows if r["honour_id"] == wanted["id"]]
        if not found:
            raise not_found(f"Die Ehrung „{wanted['name']}“ dieser Person")
        return pid, found[0]

    async def pairs_of(
        ctx: Context, group: str | None, selection: list[SelectedHonour]
    ) -> list[dict[str, str]]:
        """Turns a selection of names into the pairs of ids the API takes.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param selection: People and honours as the assistant named them.
        :return: ``{"person_id", "honour_id"}`` pairs.
        """
        rows = await catalogue(ctx, group)
        return [
            {
                "person_id": await person_id(ctx, group, item.person),
                "honour_id": pick_honour(rows, item.honour)["id"],
            }
            for item in selection
        ]

    @server.tool(annotations=READ)
    async def list_register_honours(ctx: Context, group: GroupArg = None) -> Any:
        """List the catalogue of honours of the member records (needs mitglieder.lesen): name,
        issuer (verband, verein, kreis), the rule (basis active_years, member_years, function_years,
        supporting_years, total_years, conditions or none, and the years), the conditions
        (member_years and office_years, one is enough), offices (the functions that count for
        function_years, empty for any, or for the office_years of the conditions),
        grants_honorary (the honour is the honorary membership), min_active_years,
        max_years_after_end, own_club_only (the time in another club does not count), whether it is
        archived and how many people hold it. The catalogue belongs to the club."""
        rows = await catalogue(ctx, group)
        return {"count": len(rows), "honours": rows}

    @server.tool(annotations=WRITE)
    async def create_register_honour(
        ctx: Context, data: HonourIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add an honour to the catalogue (needs mitglieder.einrichten). basis is active_years
        (years with a status that counts for honours), member_years (all years of membership),
        function_years (years in the functions of office_value_ids together, functions held at once
        count once, any function when empty; function_value_id names a single one), supporting_years
        (years as a supporting or honorary member), total_years (active and supporting years
        together, min_active_years says how many of them must be active), conditions (one of up to
        five conditions is enough: member_years and optional office_years, counted in the functions
        of office_value_ids) or none (no rule, never falls due); years is required with a rule and
        stays empty with conditions. grants_honorary marks the honorary membership. supporting_years
        and total_years are only for people who are not active at the end of the year.
        max_years_after_end leaves out people whose counted time ended more years ago. own_club_only
        leaves out statuses that stand for the time in another club (other_club of the value list),
        not with function_years. 409 for a name that exists. With dry_run=true (default) it only
        shows what would be created."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            same = [
                h["name"] for h in await catalogue(ctx, group) if fold(h["name"]) == fold(data.name)
            ]
            return plan(would_create=body, same_name_exists=same)
        return done(honour=await call(ctx, group, "POST", CATALOGUE, body=body))

    @server.tool(annotations=WRITE)
    async def create_default_register_honours(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add the usual steps to the catalogue (needs mitglieder.einrichten): the association
        pin in bronze (10 active years), silver (20), gold (30), gold with diamond (40) and platin
        (50) and the club pin for 25 and 40 years of membership. Names that exist are skipped. With
        dry_run=true (default) it only names what would be created and the steps that are already
        there."""
        if dry_run:
            missing = missing_default_honours([h["name"] for h in await catalogue(ctx, group)])
            return plan(
                would_create=[
                    {"name": name, "issuer": issuer, "basis": basis, "years": years}
                    for name, issuer, basis, years in missing
                ],
                already_there=[step[0] for step in DEFAULT_HONOURS if step not in missing],
            )
        created = await call(ctx, group, "POST", f"{CATALOGUE}/defaults")
        return done(created=created)

    @server.tool(annotations=WRITE)
    async def update_register_honour(
        ctx: Context,
        honour: HonourArg,
        data: HonourPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an honour of the catalogue, also archive it with archived=true (needs
        mitglieder.einrichten). Fields left out stay; people who hold it keep it. office_value_ids
        replaces all functions the rule counts (an empty list: any function counts again),
        function_value_id puts a single one in their place.
        With dry_run=true (default) it only names the honour and the change."""
        found = pick_honour(await catalogue(ctx, group), honour)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(honour={k: found[k] for k in ("id", "name")}, would_change=body)
        return done(honour=await call(ctx, group, "PATCH", f"{CATALOGUE}/{found['id']}", body=body))

    @server.tool(annotations=READ)
    async def get_register_honour_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read the rules of the club for all honours (needs mitglieder.lesen):
        active_covers_supporting (an awarded honour for active years stands for the steps for
        supporting years and the whole membership of the same issuer up to the same years) and
        honorary_ends_club_honours (honorary members get no further honours of the issuer verein,
        those of verband and kreis still fall due)."""
        return await call(ctx, group, "GET", SETTINGS)

    @server.tool(annotations=WRITE)
    async def update_register_honour_settings(
        ctx: Context, data: HonourSettingsPatch, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Change the rules of the club for all honours (needs mitglieder.einrichten), see
        get_register_honour_settings. Fields left out stay; honours that are awarded or planned
        stay too. With dry_run=true (default) it only shows the settings and the change."""
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(settings=await call(ctx, group, "GET", SETTINGS), would_change=body)
        return done(settings=await call(ctx, group, "PATCH", SETTINGS, body=body))

    @server.tool(annotations=DELETE)
    async def delete_register_honour(
        ctx: Context, honour: HonourArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an honour from the catalogue (needs mitglieder.einrichten). 409 while people
        hold it; archive it with update_register_honour instead. With dry_run=true (default) it
        only names the honour and how many people hold it."""
        found = pick_honour(await catalogue(ctx, group), honour)
        shown = {k: found[k] for k in ("id", "name", "usage")}
        if dry_run:
            return plan(would_delete=shown)
        await call(ctx, group, "DELETE", f"{CATALOGUE}/{found['id']}")
        return done(deleted=shown)

    @server.tool(annotations=WRITE)
    async def reorder_register_honours(
        ctx: Context,
        honours: Annotated[
            list[str],
            Field(
                max_length=200,
                description="Honours (UUID or name) in the new order; honours not named follow "
                "in their old order",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the order of the catalogue (needs mitglieder.einrichten). With dry_run=true
        (default) it only shows the new order."""
        rows = await catalogue(ctx, group)
        ids = [pick_honour(rows, wanted)["id"] for wanted in honours]
        if dry_run:
            named = set(ids)
            return plan(would_order=ids + [r["id"] for r in rows if r["id"] not in named])
        return done(honours=await call(ctx, group, "PUT", f"{CATALOGUE}/order", body={"ids": ids}))

    @server.tool(annotations=READ)
    async def list_register_person_honours(
        ctx: Context, person: PersonArg, group: GroupArg = None
    ) -> Any:
        """List the honours of a person (needs mitglieder.lesen): awarded ones newest first, then
        the planned ones, each with honour, issuer, state (planned or awarded), year or day,
        occasion, remark and whether a certificate is stored (the file itself is not available
        through the assistant)."""
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/honours")
        return {"person_id": pid, "count": len(rows), "honours": rows}

    @server.tool(annotations=WRITE)
    async def add_register_person_honour(
        ctx: Context,
        person: PersonArg,
        honour: HonourArg,
        state: Annotated[
            str, Field(pattern="^(planned|awarded)$", description="planned or awarded")
        ],
        year: Annotated[
            CeremonyYear | None,
            Field(description=f"Year of the ceremony, required if planned. {YEAR_RULE}"),
        ] = None,
        awarded_on: Annotated[
            date | None,
            Field(description="Day of the award, required if awarded, not in the future"),
        ] = None,
        occasion: Annotated[str | None, Field(max_length=200)] = None,
        remark: Annotated[str | None, Field(max_length=255)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter an honour for a person, planned for a year or already awarded (needs
        mitglieder.bearbeiten). 409 when the person holds that honour already. With dry_run=true
        (default) it only says what would be entered."""
        pid = await person_id(ctx, group, person)
        found = pick_honour(await catalogue(ctx, group), honour)
        body = {
            "honour_id": found["id"],
            "state": state,
            "year": year,
            "awarded_on": awarded_on.isoformat() if awarded_on else None,
            "occasion": occasion,
            "remark": remark,
        }
        if dry_run:
            return plan(person_id=pid, honour=found["name"], would_add=body)
        return done(honour=await call(ctx, group, "POST", f"{PEOPLE}/{pid}/honours", body=body))

    @server.tool(annotations=WRITE)
    async def update_register_person_honour(
        ctx: Context,
        person: PersonArg,
        honour: HonourArg,
        data: PersonHonourPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an honour of a person, for example from planned to awarded with the day
        (needs mitglieder.bearbeiten). Fields left out stay. With dry_run=true (default) it only
        shows the entry and the change."""
        pid, entry = await entry_of(ctx, group, person, honour)
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if dry_run:
            return plan(person_id=pid, entry=entry, would_change=body)
        return done(
            honour=await call(
                ctx, group, "PATCH", f"{PEOPLE}/{pid}/honours/{entry['id']}", body=body
            )
        )

    @server.tool(annotations=DELETE)
    async def delete_register_person_honour(
        ctx: Context,
        person: PersonArg,
        honour: HonourArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove an honour of a person with its certificate (needs mitglieder.bearbeiten). With
        dry_run=true (default) it only shows the entry."""
        pid, entry = await entry_of(ctx, group, person, honour)
        if dry_run:
            return plan(person_id=pid, would_delete=entry)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/honours/{entry['id']}")
        return done(deleted=entry)

    @server.tool(annotations=DELETE)
    async def delete_register_certificate(
        ctx: Context,
        person: PersonArg,
        honour: HonourArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the stored certificate (the file) of an honour of a person but keep the honour
        (needs mitglieder.bearbeiten). 404 when none is stored. Uploading and showing a
        certificate are not possible through the assistant (binary). With dry_run=true (default)
        it only names the entry."""
        pid, entry = await entry_of(ctx, group, person, honour)
        if dry_run:
            return plan(person_id=pid, would_delete_certificate_of=entry)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/honours/{entry['id']}/certificate")
        return done(deleted_certificate_of=entry)

    @server.tool(annotations=READ)
    async def list_due_register_honours(
        ctx: Context, year: YearArg = None, group: GroupArg = None
    ) -> Any:
        """List who reaches an honour in a year (needs mitglieder.lesen). The day of reckoning is
        31 December of the year; a person reaches an honour when the years its rule counts are
        full calendar years (joining on 1 January 2017 makes 10 years at the end of 2026).
        Honours already awarded or planned are not listed again, a lower step is left out when a
        higher one of the same series was awarded, honorary members are left out of an honour with
        grants_honorary, people who died or want no further honours
        (no_honours of the person) are never due. Of the rules
        supporting_years and total_years only the highest step reached is listed. The rules of the
        club (get_register_honour_settings) can take out more; honorary_member=true marks a
        planned honour of the club for somebody who gets none any more. For an honour with
        conditions the entry names the condition met and office_years_exact, for one with
        function_years function_names tells which functions the years come from. With
        incomplete=true the years are a minimum because a period has no known start; whoever
        reaches the years only with such a period is missing. Also lists the honours planned for
        that year. The order list as CSV is a download and not available through the assistant."""
        params = {"year": year} if year else None
        return await call(ctx, group, "GET", f"{DUE}/due", params)

    @server.tool(annotations=WRITE)
    async def plan_register_honours(
        ctx: Context,
        year: Annotated[int, Field(ge=1900, le=2200, description="Year of the ceremony")],
        selection: Annotated[list[SelectedHonour], Field(min_length=1, max_length=500)],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Mark people as planned for the ceremony of a year (needs mitglieder.bearbeiten). Every
        selected person must reach that honour in the year (list_due_register_honours); all pairs
        are checked first and a refusal changes nothing (409). With dry_run=true (default) it
        only shows which pairs would be planned."""
        pairs = await pairs_of(ctx, group, selection)
        if dry_run:
            due = await call(ctx, group, "GET", f"{DUE}/due", {"year": year})
            ok = {(d["person_id"], d["honour_id"]) for d in due["due"]}
            return plan(
                year=year,
                would_plan=[p for p in pairs if (p["person_id"], p["honour_id"]) in ok],
                not_due=[p for p in pairs if (p["person_id"], p["honour_id"]) not in ok],
            )
        body = {"year": year, "items": pairs}
        return done(planned=await call(ctx, group, "POST", f"{DUE}/plan", body=body))

    @server.tool(annotations=WRITE)
    async def award_register_honours(
        ctx: Context,
        year: Annotated[int, Field(ge=1900, le=2200, description="The year the list was made for")],
        awarded_on: Annotated[date, Field(description="Day of the award, not in the future")],
        selection: Annotated[list[SelectedHonour], Field(min_length=1, max_length=500)],
        occasion: Annotated[
            str | None, Field(max_length=200, description="For example the annual concert")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter honours as awarded in one step (needs mitglieder.bearbeiten). A pair planned
        before turns into an awarded entry, a pair that falls due in the year is created as
        awarded; any other pair is refused (409) and nothing changes. With dry_run=true
        (default) it only shows the pairs."""
        pairs = await pairs_of(ctx, group, selection)
        body = {
            "year": year,
            "items": pairs,
            "awarded_on": awarded_on.isoformat(),
            "occasion": occasion,
        }
        if dry_run:
            return plan(would_award=body)
        return done(awarded=await call(ctx, group, "POST", f"{DUE}/award", body=body))

    @server.tool(annotations=DELETE)
    async def unplan_register_honours(
        ctx: Context,
        year: Annotated[int, Field(ge=1900, le=2200, description="Year they are planned for")],
        selection: Annotated[list[SelectedHonour], Field(min_length=1, max_length=500)],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove planned honours again (needs mitglieder.bearbeiten). Awarded ones stay: a
        pair that is not planned for the year is refused (404) and nothing changes. With
        dry_run=true (default) it only shows the entries that would be removed."""
        pairs = await pairs_of(ctx, group, selection)
        due = await call(ctx, group, "GET", f"{DUE}/due", {"year": year})
        by_pair = {(p["person_id"], p["honour_id"]): p for p in due["planned"]}
        missing = [p for p in pairs if (p["person_id"], p["honour_id"]) not in by_pair]
        if missing:
            raise not_found("Eine vorgesehene Ehrung dieser Auswahl")
        entries = [by_pair[(p["person_id"], p["honour_id"])] for p in pairs]
        if dry_run:
            return plan(would_unplan=entries)
        await call(
            ctx, group, "POST", f"{DUE}/unplan", body={"entry_ids": [e["id"] for e in entries]}
        )
        return done(unplanned=entries)

    @server.tool(annotations=READ)
    async def list_open_honorary_members(ctx: Context, group: GroupArg = None) -> Any:
        """List who has the honour of the honorary membership (planned or awarded) and not the
        status yet (needs mitglieder.lesen), with the statuses that run today and whether each
        ends by default, and the statuses of the club for honorary members (values). Tutti never
        enters the status by itself: enter_honorary_status does, once the club has decided."""
        return await call(ctx, group, "GET", f"{DUE}/honorary")

    @server.tool(annotations=WRITE)
    async def enter_honorary_status(
        ctx: Context,
        person: PersonArg,
        honour: HonourArg,
        on: Annotated[
            date | None, Field(description="First day as an honorary member, today when left out")
        ] = None,
        value_id: Annotated[
            uuid.UUID | None,
            Field(description="One of values, the first one when left out"),
        ] = None,
        end_period_ids: Annotated[
            list[uuid.UUID] | None,
            Field(
                max_length=50,
                description="Status periods that end the day before; left out the supporting ones "
                "end and an active one runs on, an empty list ends none",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Make a person an honorary member after the club has decided it (needs
        mitglieder.bearbeiten): starts the status on a day and ends the supporting status the day
        before, an active one runs on unless end_period_ids says otherwise. The person must have
        the honour with grants_honorary (list_open_honorary_members). 409 for somebody who is an
        honorary member already. With dry_run=true (default) it shows the new status and what
        ends, show both to the user before writing."""
        pid, entry = await entry_of(ctx, group, person, honour)
        body: dict[str, Any] = {}
        if on is not None:
            body["on"] = on.isoformat()
        if value_id is not None:
            body["value_id"] = str(value_id)
        if end_period_ids is not None:
            body["end_period_ids"] = [str(each) for each in end_period_ids]
        path = f"{PEOPLE}/{pid}/honours/{entry['id']}/honorary-status"
        if dry_run:
            outcome = await call(ctx, group, "POST", path, {"dry_run": True}, body=body)
            return plan(person_id=pid, honour=entry["honour_name"], would_enter=outcome)
        return done(person_id=pid, result=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=WRITE)
    async def submit_register_honours_topic(
        ctx: Context,
        year: YearArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Note the honours of a year (falling due and planned) as a topic "Ehrungen <year>" for
        the committee (needs mitglieder.lesen and ausschuss.schreiben; writing answers 404
        without the committee module). Through the assistant the topic is always open: everyone
        who reads the topics sees names, honours and years. A confidential topic is only
        possible in Tutti itself, say so before writing. Every call makes a new topic. With
        dry_run=true (default) it only lists the honours."""
        await require(ctx, group, "ausschuss.schreiben")
        if dry_run:
            due = await call(ctx, group, "GET", f"{DUE}/due", {"year": year} if year else None)
            # The right for confidential items is blocked for assistants (#602)
            return plan(
                year=due["year"], confidential=False, would_list=due["due"] + due["planned"]
            )
        return done(topic=await call(ctx, group, "POST", f"{DUE}/topic", body={"year": year}))
