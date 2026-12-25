# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the shift plan and the card index of helpers (#588).

A whole shift plan of a fête has some 60 shifts, a few hundred places and a card index of the
people who fill them. With only ``call_api`` an assistant had to put each day, area, shift and
place together from ``describe_api`` and learnt of a broken rule only after sending it. These
tools take the whole lot at once, like ``create_tasks``:

- ``get_shift_plan`` reads days, areas, shifts with their people, duties and the open places.
- ``create_shifts`` enters days, areas and shifts together; ``create_helpers`` adds people to the
  card index; ``assign_helpers`` fills places and duties with people of the card index.

The writing tools run as a dry run unless the assistant passes ``dry_run=false``, and already the
dry run checks the rules of the service (quarter hours, an end or „bis Schluss“, a shift or person
entered twice), so errors show before anything is written. With an error or an open question
nothing is written. Names of people are matched against the card index as ``create_tasks``
matches members: exactly one match becomes that person, several return a question. Overlapping
shifts of a person are only a warning, as in the app (decision of 05.12.2026, #541).

Every tool goes through the API of the group, so the rights of the member apply: the shift plan
is read with ``organisation.lesen``, changed with ``organisation.schichten``; the card index needs
``organisation.helfer``. As in ``tools.py`` the docstring of each tool is its description and the
parameters are described in their ``Field``.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from itertools import batched
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from tutti.api.models import Shown
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    ProjectIdArg,
)
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold, match_members
from tutti.models import PlanningShift, PlanningShiftAssignment
from tutti.modules.organisation.blueprint import MAX_OFFSET
from tutti.modules.organisation.contacts import EMAIL, MAX_EMAIL, MAX_PHONE, PHONE
from tutti.modules.organisation.helpers import MAX_PERSON_NAME
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    PlanningError,
    check_time,
)
from tutti.modules.organisation.shift_api import (
    MAX_LOOKED_UP,
    AreaColor,
    ShiftElsewhereOut,
    ShiftText,
)
from tutti.modules.organisation.shifts import (
    AREA_COLORS,
    MAX_AREAS,
    MAX_ASSIGNED,
    MAX_DAYS,
    MAX_NEEDED,
    MAX_PLACES,
    MAX_ROLES,
    MAX_SHIFTS,
    check_own_time,
    interval,
    own_span,
)

# Checks a permission of the member in a group before a dry run: (ctx, group, permission) -> None
Require = Callable[..., Awaitable[None]]

SHIFTS_RIGHT = "organisation.schichten"
HELPERS_RIGHT = "organisation.helfer"
# Most shifts, people or places one call writes; a plan of a fête over three days fits
MAX_SHIFT_BATCH = 500
UNTIL_CLOSE = "Schluss"

DAY_KINDS = Literal["setup", "event", "teardown"]
DUTY_KINDS = Literal["lead", "first", "last"]


# --- Reading -----------------------------------------------------------------------------------


def clock(value: str | None) -> str | None:
    """Shortens a time of the API (``HH:MM:SS``) to ``HH:MM``.

    :param value: Time as the API writes it, or ``None``.
    :return: ``HH:MM`` or ``None``.
    """
    return value[:5] if value else None


def span_text(start_time: str, end_time: str | None, until_close: bool) -> str:
    """Writes a time span as the app does, e.g. ``16:30–21:00`` or ``21:00–Schluss``.

    :param start_time: Start as the API writes it.
    :param end_time: End as the API writes it, ``None`` with „bis Schluss“.
    :param until_close: Whether the span runs until close.
    :return: The text.
    """
    end = UNTIL_CLOSE if until_close or not end_time else clock(end_time)
    return f"{clock(start_time)}–{end}"


def compact_shift_plan(plan: dict[str, Any], open_only: bool = False) -> dict[str, Any]:
    """Shortens the shift plan of the API to what the assistant needs to talk about it.

    Days and areas stay lists with their ids; shifts and duties name their day and area instead
    of ids, so the plan reads like the table in the app.

    :param plan: Answer of ``GET /projects/{id}/shift-plan``.
    :param open_only: Only shifts with places still free.
    :return: ``days``, ``areas``, ``shifts`` (with ``people`` and ``open``), ``duties`` and
        ``summary`` (in total, by day and by area).
    """
    day_of = {day["id"]: day["day"] for day in plan["days"]}
    area_of = {area["id"]: area["name"] for area in plan["areas"]}
    shifts = []
    for shift in plan["shifts"]:
        if open_only and shift["figures"]["open"] == 0:
            continue
        people = []
        for entry in shift["assignments"]:
            person: dict[str, Any] = {
                "assignment_id": entry["id"],
                "person_id": entry["person_id"],
                "name": entry["name"],
                "kind": entry["kind"],
                "tentative": entry["tentative"],
            }
            if entry["places"] > 1:
                person["places"] = entry["places"]
            if entry["start_time"] or entry["end_time"]:
                person["own_time"] = span_text(
                    entry["start_time"] or shift["start_time"],
                    entry["end_time"] or shift["end_time"],
                    entry["end_time"] is None and shift["until_close"],
                )
            people.append(person)
        shifts.append(
            {
                "id": shift["id"],
                "day": day_of.get(shift["day_id"]),
                "area": area_of.get(shift["area_id"]),
                "time": span_text(shift["start_time"], shift["end_time"], shift["until_close"]),
                "label": shift["label"],
                "needed": shift["needed"],
                "open": shift["figures"]["open"],
                "people": people,
            }
        )
    duties = [
        {
            "id": role["id"],
            "day": day_of.get(role["day_id"]),
            "area": area_of.get(role["area_id"]) if role["area_id"] else None,
            "kind": role["kind"],
            "name": role["name"],
            "role": role["role"],
        }
        for role in plan["roles"]
    ]
    summary = plan["summary"]
    return {
        "project_id": plan["project_id"],
        "days": plan["days"],
        "areas": [{"id": area["id"], "name": area["name"]} for area in plan["areas"]],
        "shifts": shifts,
        "duties": duties,
        "summary": {
            "total": summary["total"],
            "by_day": {day_of.get(key, key): value for key, value in summary["by_day"].items()},
            "by_area": {area_of.get(key, key): value for key, value in summary["by_area"].items()},
        },
    }


# --- Entering shifts ---------------------------------------------------------------------------


class DayDraft(BaseModel):
    """A day of the plan to enter with ``create_shifts``."""

    day: date
    kind: Annotated[DAY_KINDS, Field(description="setup (Aufbau), event or teardown (Abbau)")] = (
        "event"
    )
    title: str | None = Field(None, max_length=MAX_NAME, description="E.g. „Festsonntag“")


class AreaDraft(BaseModel):
    """An area of the plan to enter with ``create_shifts``."""

    name: str = Field(min_length=1, max_length=MAX_NAME, description="E.g. Kasse, Theke, Spülen")
    color: AreaColor | None = Field(None, description="blau, orange, gruen or akzent")


class ShiftDraft(BaseModel):
    """A shift to enter with ``create_shifts``."""

    day: date = Field(description="Day of the shift; a day the plan lacks is added as an event day")
    area: str = Field(
        min_length=1,
        max_length=MAX_NAME,
        description="Name of the area; a name the plan lacks adds the area",
    )
    start_time: time = Field(description="HH:MM on a quarter of an hour")
    end_time: time | None = Field(
        None, description="HH:MM on a quarter of an hour; earlier than the start: next day"
    )
    until_close: bool = Field(False, description="Lasts „bis Schluss“, then without end_time")
    needed: Annotated[int, Shown(maximum=MAX_NEEDED)] = Field(
        1, description=f"Places needed, 1 to {MAX_NEEDED}"
    )
    label: str | None = Field(None, max_length=MAX_NAME, description="E.g. „Aufbau Zelt“")


def shift_problem(draft: ShiftDraft) -> str | None:
    """Checks the rules of the service for a shift before anything is written.

    The same rules as ``shifts._apply_shift`` for the fields a draft has; whether day and area
    exist the tool settles itself.

    :param draft: The shift.
    :return: The German message of the first broken rule, ``None`` when it passes.
    """
    try:
        starts = check_time(draft.start_time, "start_time")
        ends = check_time(draft.end_time, "end_time")
    except PlanningError as error:
        return str(error)
    if draft.until_close and ends is not None:
        return "Entweder ein Ende oder „bis Schluss“, nicht beides."
    if not draft.until_close and ends is None:
        return "Bitte das Ende eingeben oder „bis Schluss“ wählen."
    if ends is not None and ends == starts:
        return "Beginn und Ende dürfen nicht gleich sein."
    if not 1 <= draft.needed <= MAX_NEEDED:
        return f"Bitte eine Zahl von 1 bis {MAX_NEEDED} eingeben."
    return None


def shift_key(
    day: str, area: str, start_time: str, end_time: str | None, until_close: bool, label: str | None
) -> tuple[str, ...]:
    """Builds what makes a shift the same as another, to find one entered twice.

    :param day: Day ``YYYY-MM-DD``.
    :param area: Name of the area.
    :param start_time: Start ``HH:MM``.
    :param end_time: End ``HH:MM`` or ``None``.
    :param until_close: Whether it lasts „bis Schluss“.
    :param label: Name of the shift or ``None``.
    :return: The key.
    """
    end = UNTIL_CLOSE if until_close else (end_time or "")
    return (day, fold(area), start_time, end, fold(label or ""))


def draft_text(draft: ShiftDraft) -> str:
    """Names a shift of the input in messages, e.g. „2027-06-12 Kasse 16:00–20:00“.

    :param draft: The shift.
    :return: The text.
    """
    ends = draft.end_time.strftime("%H:%M") if draft.end_time else None
    span = span_text(draft.start_time.strftime("%H:%M"), ends, draft.until_close)
    return f"{draft.day.isoformat()} {draft.area} {span}"


# --- Card index --------------------------------------------------------------------------------


class HelperDraft(BaseModel):
    """A person to add to the card index with ``create_helpers``."""

    name: str | None = Field(
        None,
        max_length=2 * MAX_PERSON_NAME,
        description="Whole name „Vorname Nachname“; the last word becomes the last name. Leave "
        "out when first_name and last_name are given",
    )
    first_name: str | None = Field(None, max_length=MAX_PERSON_NAME)
    last_name: str | None = Field(None, max_length=MAX_PERSON_NAME)
    phone: str | None = Field(None, max_length=MAX_PHONE)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    circle: str | None = Field(
        None, max_length=MAX_NAME, description="Circle of the list of the group, e.g. Aktiv"
    )
    affiliation: str | None = Field(
        None, max_length=MAX_NAME, description="Where the person is known from"
    )
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)


def overlaps_with_projects(
    people: list[dict[str, Any]], places: dict[tuple[str, str], str]
) -> list[dict[str, Any]]:
    """Picks the overlaps of new places with shifts of other projects (#1182).

    :param people: Answer of ``GET …/shift-plan/people``.
    :param places: Text of the shift by person and shift of the new places.
    :return: Per place with an overlap the person, the shift and the shifts of the other projects.
    """
    return [
        {
            "person_id": person["person_id"],
            "name": person["name"],
            "shift": places[person["person_id"], duty["shift_id"]],
            "with": duty["overlaps_elsewhere"],
        }
        for person in people
        for duty in person["duties"]
        if duty["overlaps_elsewhere"] and (person["person_id"], duty["shift_id"]) in places
    ]


def split_name(draft: HelperDraft) -> tuple[str | None, str | None]:
    """Gives first and last name of a person to add.

    :param draft: The person.
    :return: First name (or ``None``) and last name (``None`` when nothing was given).
    """
    if draft.last_name and draft.last_name.strip():
        first = (draft.first_name or "").strip() or None
        return first, " ".join(draft.last_name.split())
    words = (draft.name or draft.first_name or "").split()
    if not words:
        return None, None
    if len(words) == 1:
        return None, words[0]
    return " ".join(words[:-1]), words[-1]


def helper_problem(draft: HelperDraft, circles: list[str]) -> str | None:
    """Checks the rules of the card index for a person before anything is written.

    :param draft: The person.
    :param circles: Circles of the group (``GET /helpers/settings``).
    :return: The German message of the first broken rule, ``None`` when it passes.
    """
    first, last = split_name(draft)
    if last is None:
        return "Der Name fehlt."
    if len(last) > MAX_PERSON_NAME or (first and len(first) > MAX_PERSON_NAME):
        return f"Ein Name darf höchstens {MAX_PERSON_NAME} Zeichen lang sein."
    if draft.phone and draft.phone.strip() and not PHONE.match(draft.phone.strip()):
        return "Bitte eine Telefonnummer aus Ziffern eingeben."
    if draft.email and draft.email.strip() and not EMAIL.match(draft.email.strip()):
        return "Bitte eine gültige E-Mail-Adresse eingeben."
    circle = " ".join((draft.circle or "").split())
    if circle and circle.casefold() not in {entry.casefold() for entry in circles}:
        return f"Diesen Kreis gibt es nicht. Vorhanden: {', '.join(circles) or 'keine'}."
    return None


def full_name(first: str | None, last: str) -> str:
    """Writes a name as the card index shows it.

    :param first: First name or ``None``.
    :param last: Last name.
    :return: „Vorname Nachname“.
    """
    return f"{first} {last}" if first else last


class CardIndex:
    """Turns names into people of the card index and collects the names that fit several.

    :param people: Answer of ``GET /helpers`` (active people).
    :param check_ids: Whether a ``person_id`` must be one of ``people``; ``False`` when the card
        index was not read (no names given), then the API checks the ids when writing.
    """

    def __init__(self, people: list[dict[str, Any]], check_ids: bool = True) -> None:
        """Keeps the people of the card index.

        :param people: Answer of ``GET /helpers``.
        :param check_ids: Whether ids must be found in ``people``.
        """
        self.people = people
        self.check_ids = check_ids
        self.ambiguous: list[dict[str, Any]] = []
        self.unknown: list[str] = []

    def resolve(self, name: str | None, person_id: uuid.UUID | None) -> dict[str, Any] | None:
        """Finds the person a name or an id stands for.

        :param name: Name as the user or the list gives it.
        :param person_id: Id of the card index, wins over the name.
        :return: ``person_id`` and ``name``; ``None`` when the name fits nobody (noted in
            ``unknown``) or several people (noted in ``ambiguous``).
        """
        if person_id is not None and not self.check_ids:
            return {"person_id": str(person_id), "name": str(person_id)}
        if person_id is not None:
            found = [entry for entry in self.people if entry["id"] == str(person_id)]
            if not found:
                self.unknown.append(str(person_id))
                return None
            return {"person_id": found[0]["id"], "name": found[0]["name"]}
        if not name or not name.strip():
            return None
        found = match_members(name, self.people)
        if len(found) == 1:
            return {"person_id": found[0]["id"], "name": found[0]["name"]}
        if not found:
            if name not in self.unknown:
                self.unknown.append(name)
            return None
        if not any(entry["name"] == name for entry in self.ambiguous):
            self.ambiguous.append(
                {
                    "name": name,
                    "candidates": [
                        {
                            "person_id": entry["id"],
                            "name": entry["name"],
                            "circle": entry["circle"],
                            "affiliation": entry["affiliation"],
                        }
                        for entry in found
                    ],
                }
            )
        return None

    def question(self) -> dict[str, Any] | None:
        """Builds the answer for names that fit several people or nobody.

        :return: The answer of a tool that wrote nothing, ``None`` when every name was clear.
        """
        if not self.ambiguous and not self.unknown:
            return None
        parts = []
        if self.ambiguous:
            names = ", ".join(f'"{entry["name"]}"' for entry in self.ambiguous)
            parts.append(
                f"Mehrere Personen der Kartei passen zu {names}. Welche ist gemeint? Rufe das "
                "Tool noch einmal mit der person_id auf oder mit dem vollen Namen."
            )
        if self.unknown:
            names = ", ".join(f'"{name}"' for name in self.unknown)
            parts.append(
                f"Nicht in der Kartei: {names}. Lege sie erst mit create_helpers an oder "
                "nimm einen Platzhalter."
            )
        return {
            "written": False,
            "question": " ".join(parts),
            "ambiguous": self.ambiguous,
            "unknown": self.unknown,
        }


# --- Assigning ---------------------------------------------------------------------------------


class PlaceDraft(BaseModel):
    """A place to fill with ``assign_helpers``."""

    shift_id: uuid.UUID | None = Field(
        None, description="UUID of the shift (see get_shift_plan); or day, area and start_time"
    )
    day: date | None = None
    area: str | None = Field(None, max_length=MAX_NAME, description="Name of the area")
    start_time: time | None = Field(None, description="Start of the shift, HH:MM")
    label: ShiftText | None = Field(
        None, description="Name of the shift when several start together"
    )
    person: str | None = Field(None, description="Name of a person of the card index")
    person_id: uuid.UUID | None = Field(None, description="Person of the card index, wins")
    placeholder: str | None = Field(
        None, max_length=MAX_NAME, description="Group a placeholder stands for, e.g. „Jugend“"
    )
    places: Annotated[int, Shown(maximum=MAX_PLACES)] = Field(
        1, description=f"Places of a placeholder, 1 to {MAX_PLACES}"
    )
    own_start_time: time | None = Field(None, description="Own start inside the shift")
    own_end_time: time | None = Field(None, description="Own end inside the shift")
    tentative: bool = Field(False, description="Only „vorläufig“, shown with a „?“")


class DutyDraft(BaseModel):
    """A duty of a day to assign with ``assign_helpers``."""

    day: date
    kind: Annotated[
        DUTY_KINDS, Field(description="lead (responsible for an area), first or last")
    ] = "lead"
    area: str | None = Field(None, max_length=MAX_NAME, description="Area, required for lead")
    person: str | None = Field(None, description="Name of a person of the card index")
    person_id: uuid.UUID | None = Field(None, description="Person of the card index")
    membership_id: uuid.UUID | None = Field(None, description="A member instead of a person")
    role: str | None = Field(None, max_length=MAX_NAME, description="Function, e.g. Thekenchef")


def service_rows(
    start_time: str, end_time: str | None, own_start: time | None, own_end: time | None
) -> tuple[PlanningShift, PlanningShiftAssignment]:
    """Carries the times of a place to the rules of the service; the rows are never stored.

    :param start_time: Start of the shift ``HH:MM``.
    :param end_time: End of the shift, ``None`` until close.
    :param own_start: Own start or ``None``.
    :param own_end: Own end or ``None``.
    :return: The shift and the place.
    """
    shift = PlanningShift(
        starts_at=time.fromisoformat(start_time),
        ends_at=time.fromisoformat(end_time) if end_time else None,
        until_close=not end_time,
    )
    return shift, PlanningShiftAssignment(starts_at=own_start, ends_at=own_end)


def busy_span(
    day: str, start_time: str, end_time: str | None, own_start: str | None, own_end: str | None
) -> tuple[datetime, datetime]:
    """Gives the wall-clock span a person is in a shift, by the rule of the service.

    :param day: Day of the shift ``YYYY-MM-DD``.
    :param start_time: Start of the shift.
    :param end_time: End of the shift, ``None`` until close.
    :param own_start: Own start or ``None``.
    :param own_end: Own end or ``None``.
    :return: Start and end; „bis Schluss“ ends at ``CLOSING`` on the next day.
    """
    rows = service_rows(
        start_time,
        end_time,
        time.fromisoformat(own_start) if own_start else None,
        time.fromisoformat(own_end) if own_end else None,
    )
    return interval(date.fromisoformat(day), *own_span(*rows))


def find_shift(
    draft: PlaceDraft, shifts: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, str | None]:
    """Picks the shift a place belongs to.

    :param draft: The place.
    :param shifts: Shifts of ``compact_shift_plan``, each with ``start_time`` of the API.
    :return: The shift and ``None``, or ``None`` and the German message why none fits.
    """
    if draft.shift_id is not None:
        found = [shift for shift in shifts if shift["id"] == str(draft.shift_id)]
        if not found:
            return None, "Diese Schicht gibt es im Schichtplan des Projekts nicht."
        return found[0], None
    if draft.day is None or not draft.area or draft.start_time is None:
        return None, "Bitte shift_id angeben oder day, area und start_time."
    start = draft.start_time.strftime("%H:%M")
    found = [
        shift
        for shift in shifts
        if shift["day"] == draft.day.isoformat()
        and fold(shift["area"] or "") == fold(draft.area)
        and shift["time"].startswith(start)
        and (draft.label is None or fold(shift["label"] or "") == fold(draft.label))
    ]
    if len(found) == 1:
        return found[0], None
    where = f"{draft.day.isoformat()} {draft.area} {start}"
    if not found:
        return None, f"Keine Schicht {where}."
    return None, f"Mehrere Schichten {where}; bitte label oder shift_id angeben."


def own_time_problem(shift: dict[str, Any], draft: PlaceDraft) -> str | None:
    """Checks an own time of a place: quarter hours and inside the shift.

    :param shift: The shift, with ``start_time`` and ``end_time`` of the API.
    :param draft: The place.
    :return: The German message of the first broken rule, ``None`` when it passes.
    """
    own = (draft.own_start_time, draft.own_end_time)
    row, _place = service_rows(shift["start_time"], shift["end_time"], *own)
    try:
        check_own_time(row, *own)
    except PlanningError as error:
        return str(error)
    return None


# A busy span of a person: start, end, text naming the shift, whether the place is new
Span = tuple[datetime, datetime, str, bool]


def overlaps(spans: dict[str, list[Span]], names: dict[str, str]) -> list[dict[str, Any]]:
    """Finds people who are in two shifts at the same time, where one of them is a new place.

    Overlaps that already stood in the plan are left out, so a large plan does not bury the
    warnings about the places just entered.

    :param spans: Per person id the busy spans.
    :param names: Name per person id, for the warning.
    :return: One warning per pair of overlapping shifts.
    """
    found = []
    for key, entries in spans.items():
        ordered = sorted(entries)
        for index, (_begins, ends, text, new) in enumerate(ordered):
            for other_begins, _other_ends, other_text, other_new in ordered[index + 1 :]:
                if other_begins >= ends:
                    break
                if new or other_new:
                    found.append({"name": names.get(key, key), "shifts": [text, other_text]})
    return found


def overlaps_ahead(
    spans: dict[str, list[Span]], names: dict[str, str], elsewhere: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Finds the overlaps of places not written yet with shifts of other projects (#1257).

    :param spans: Per person id the busy spans, as for ``overlaps``.
    :param names: Name per person id; the id itself without ``organisation.helfer``.
    :param elsewhere: Answer of ``GET …/shift-plan/elsewhere`` for the people of the new places.
    :return: The same entries as ``overlaps_with_projects`` gives after writing.
    """
    others: dict[str, list[tuple[datetime, datetime, dict[str, Any]]]] = {}
    for row in elsewhere:
        others.setdefault(row["person_id"], []).append(
            (
                datetime.fromisoformat(f"{row['starts_on']}T{row['start_time']}"),
                datetime.fromisoformat(f"{row['ends_on']}T{row['end_time']}"),
                {field: row[field] for field in ShiftElsewhereOut.model_fields},
            )
        )
    found = []
    for key in sorted(others, key=lambda each: names[each].casefold()):
        for begins, ends, text, new in sorted(spans[key]):
            same_time = [
                shift
                for other_begins, other_ends, shift in others[key]
                if new and other_begins < ends and begins < other_ends
            ]
            if same_time:
                found.append(
                    {"person_id": key, "name": names[key], "shift": text, "with": same_time}
                )
    return found


def iso_time(value: time | None) -> str | None:
    """Writes a time for a JSON body.

    :param value: The time or ``None``.
    :return: ``HH:MM`` or ``None``.
    """
    return value.strftime("%H:%M") if value else None


# --- Tools -------------------------------------------------------------------------------------


def register_shift_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools for the shift plan and the card index on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing it previews.
    """

    async def read_plan(ctx: Context, group: str | None, project_id: uuid.UUID) -> dict[str, Any]:
        """Reads the shift plan of a project.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: The project.
        :return: Answer of ``GET /projects/{id}/shift-plan``.
        """
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/shift-plan")

    @server.tool(annotations=READ)
    async def get_shift_plan(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        open_only: Annotated[bool, Field(description="Only shifts with places still free")] = False,
    ) -> dict[str, Any]:
        """Get the shift plan of a project: days (Aufbau, event, Abbau), areas, every shift
        with its time, the people and placeholders in it ("?" = tentative) and the places still
        open, the duties of each day (responsible for an area, first, last) and the figures in
        total, by day and by area. Names only, never phone numbers."""
        plan = await read_plan(ctx, group, project_id)
        return compact_shift_plan(plan, open_only)

    @server.tool(annotations=WRITE)
    async def create_shifts(
        ctx: Context,
        project_id: ProjectIdArg,
        shifts: Annotated[
            list[ShiftDraft],
            Field(min_length=1, max_length=MAX_SHIFT_BATCH, description="The shifts"),
        ],
        days: Annotated[
            list[DayDraft] | None,
            Field(
                max_length=MAX_DAYS,
                description="Days with kind and title, e.g. the Aufbau day; days of the shifts "
                "the plan lacks are added as event days anyway",
            ),
        ] = None,
        areas: Annotated[
            list[AreaDraft] | None,
            Field(
                max_length=MAX_AREAS,
                description="Areas with colour and in this order; areas of the shifts the plan "
                "lacks are added anyway",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter a shift plan or part of it at once, e.g. from last year's list: the days, the
        areas and the shifts with their times and places needed. Runs as a dry run by default:
        it shows the new days, areas and shifts and writes nothing. Already the dry run checks
        the rules (times on a quarter of an hour, an end or until_close "bis Schluss", start and
        end not equal, 1 to 99 places, a shift the plan already has or the list holds twice);
        with errors nothing is written. An end earlier than the start lies on the next day.

        With dry_run=false new days and areas come first, then the shifts one by one; when
        Tutti refuses one, the ones before stay written and the answer lists the failed ones
        with the reason. Fill the places afterwards with assign_helpers. Needs the permission
        organisation.schichten."""
        await require(ctx, group, SHIFTS_RIGHT)
        base = f"{BASE}/projects/{project_id}"
        project = await call(ctx, group, "GET", base)
        plan = await read_plan(ctx, group, project_id)
        existing_days = {day["day"]: day["id"] for day in plan["days"]}
        existing_areas = {fold(area["name"]): area["id"] for area in plan["areas"]}
        day_of = {day["id"]: day["day"] for day in plan["days"]}
        area_of = {area["id"]: area["name"] for area in plan["areas"]}
        taken = {
            shift_key(
                day_of[shift["day_id"]],
                area_of[shift["area_id"]],
                clock(shift["start_time"]) or "",
                clock(shift["end_time"]),
                shift["until_close"],
                shift["label"],
            )
            for shift in plan["shifts"]
        }
        anchor_text = project.get("event_starts_on") or project.get("starts_on")
        anchor = date.fromisoformat(anchor_text) if anchor_text else None
        errors: list[dict[str, str]] = []
        new_days: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        kind_of = {day["day"]: day["kind"] for day in plan["days"]}
        color_of = {fold(area["name"]): area["color"] for area in plan["areas"]}
        for entry in days or []:
            key = entry.day.isoformat()
            if key in existing_days and kind_of.get(key) != entry.kind:
                notes.append(f"Den Tag {key} hat der Plan schon, seine Art bleibt unverändert.")
            if key not in existing_days and key not in new_days:
                new_days[key] = {"day": key, "kind": entry.kind, "title": entry.title}
        new_areas: dict[str, dict[str, Any]] = {}
        for entry in areas or []:
            name = " ".join(entry.name.split())
            if entry.color is not None and entry.color not in AREA_COLORS:
                errors.append(
                    {
                        "area": name,
                        "error": "Diese Farbe gibt es nicht: blau, orange, gruen, akzent.",
                    }
                )
            if (
                entry.color is not None
                and fold(name) in existing_areas
                and color_of.get(fold(name)) != entry.color
            ):
                notes.append(f"Den Bereich {name} hat der Plan schon, seine Farbe bleibt.")
            if fold(name) not in existing_areas and fold(name) not in new_areas:
                new_areas[fold(name)] = {"name": name, "color": entry.color}
        planned = []
        for draft in shifts:
            text = draft_text(draft)
            day_key = draft.day.isoformat()
            if day_key not in existing_days and day_key not in new_days:
                new_days[day_key] = {"day": day_key, "kind": "event", "title": None}
            area_name = " ".join(draft.area.split())
            if fold(area_name) not in existing_areas and fold(area_name) not in new_areas:
                new_areas[fold(area_name)] = {"name": area_name, "color": None}
            problem = shift_problem(draft)
            key = shift_key(
                day_key,
                area_name,
                draft.start_time.strftime("%H:%M"),
                iso_time(draft.end_time),
                draft.until_close,
                draft.label,
            )
            if problem is None and key in taken:
                problem = (
                    "Diese Schicht steht doppelt in der Liste."
                    if any(key == other for _, other in planned)
                    else "Diese Schicht hat der Schichtplan schon."
                )
            if problem:
                errors.append({"shift": text, "error": problem})
            taken.add(key)
            planned.append((draft, key))
        for day_key in new_days:
            if anchor is not None and abs((date.fromisoformat(day_key) - anchor).days) > MAX_OFFSET:
                errors.append(
                    {"day": day_key, "error": "Der Tag liegt zu weit vom Projekt entfernt."}
                )
        if len(existing_days) + len(new_days) > MAX_DAYS:
            errors.append({"error": f"Ein Schichtplan hat höchstens {MAX_DAYS} Tage."})
        if len(existing_areas) + len(new_areas) > MAX_AREAS:
            errors.append({"error": f"Ein Schichtplan hat höchstens {MAX_AREAS} Bereiche."})
        if len(plan["shifts"]) + len(planned) > MAX_SHIFTS:
            errors.append({"error": f"Ein Schichtplan hat höchstens {MAX_SHIFTS} Schichten."})
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        preview = [
            {
                "day": draft.day.isoformat(),
                "area": " ".join(draft.area.split()),
                "time": span_text(
                    draft.start_time.strftime("%H:%M"), iso_time(draft.end_time), draft.until_close
                ),
                "needed": draft.needed,
                "label": draft.label,
            }
            for draft, _ in planned
        ]
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "project": project["name"],
                "new_days": list(new_days.values()),
                "new_areas": list(new_areas.values()),
                "shifts": preview,
                "places_needed": sum(draft.needed for draft, _ in planned),
                "notes": notes,
                "note": "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen.",
            }
        failed: list[dict[str, str]] = []
        days_created = []
        for key, body in sorted(new_days.items()):
            try:
                created = await call(ctx, group, "POST", f"{base}/shift-days", body=body)
            except ToolError as error:
                failed.append({"day": key, "error": str(error)})
                continue
            existing_days[key] = created["id"]
            days_created.append(key)
        areas_created = []
        for key, body in new_areas.items():
            try:
                created = await call(ctx, group, "POST", f"{base}/shift-areas", body=body)
            except ToolError as error:
                failed.append({"area": body["name"], "error": str(error)})
                continue
            existing_areas[key] = created["id"]
            areas_created.append(body["name"])
        written = []
        for draft, _ in planned:
            text = draft_text(draft)
            day_id = existing_days.get(draft.day.isoformat())
            area_id = existing_areas.get(fold(" ".join(draft.area.split())))
            if day_id is None or area_id is None:
                failed.append({"shift": text, "error": "Tag oder Bereich fehlt."})
                continue
            body = {
                "day_id": day_id,
                "area_id": area_id,
                "start_time": iso_time(draft.start_time),
                "end_time": None if draft.until_close else iso_time(draft.end_time),
                "until_close": draft.until_close,
                "needed": draft.needed,
                "label": draft.label,
            }
            try:
                created = await call(ctx, group, "POST", f"{base}/shift-plan/shifts", body=body)
            except ToolError as error:
                failed.append({"shift": text, "error": str(error)})
                continue
            written.append({"id": created["id"], "shift": text, "needed": created["needed"]})
        return {
            "dry_run": False,
            "written": bool(written or days_created or areas_created),
            "project": project["name"],
            "days_created": days_created,
            "areas_created": areas_created,
            "shifts": written,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def create_helpers(
        ctx: Context,
        people: Annotated[
            list[HelperDraft],
            Field(min_length=1, max_length=MAX_SHIFT_BATCH, description="The people"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add people to the card index of helpers (people without an account who help at
        events), e.g. from last year's list. Runs as a dry run by default and writes nothing.
        A person whose whole name the card index already has is not added again but listed
        under existing with their person_id. The dry run checks the rules (a name, phone
        digits, a valid email, a circle of the group); with errors nothing is written. With
        dry_run=false the people are added one by one, refused ones are listed under failed.
        Needs the permission organisation.helfer."""
        await require(ctx, group, HELPERS_RIGHT)
        settings = await call(ctx, group, "GET", f"{BASE}/helpers/settings")
        known = await read_all(lambda page: call(ctx, group, "GET", f"{BASE}/helpers", page))
        archived = await read_all(
            lambda page: call(ctx, group, "GET", f"{BASE}/helpers", page), {"archived": True}
        )
        by_name = {fold(entry["name"]): entry for entry in [*known, *archived]}
        errors: list[dict[str, str]] = []
        existing = []
        planned = []
        seen: set[str] = set()
        for draft in people:
            first, last = split_name(draft)
            name = full_name(first, last) if last else (draft.name or "")
            problem = helper_problem(draft, settings["circles"])
            if problem:
                errors.append({"name": name, "error": problem})
                continue
            if fold(name) in seen:
                errors.append({"name": name, "error": "Diese Person steht doppelt in der Liste."})
                continue
            seen.add(fold(name))
            if fold(name) in by_name:
                found = by_name[fold(name)]
                existing.append(
                    {"person_id": found["id"], "name": found["name"], "archived": found["archived"]}
                )
                continue
            body = {
                "first_name": first,
                "last_name": last,
                "phone": (draft.phone or "").strip() or None,
                "email": (draft.email or "").strip() or None,
                "circle": " ".join((draft.circle or "").split()) or None,
                "affiliation": draft.affiliation,
                "note": draft.note,
            }
            planned.append((name, body))
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Personen korrigieren.",
            }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "new": [
                    {key: value for key, value in body.items() if value is not None}
                    for _, body in planned
                ],
                "existing": existing,
                "note": "Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            }
        created = []
        failed = []
        for name, body in planned:
            try:
                person = await call(ctx, group, "POST", f"{BASE}/helpers", body=body)
            except ToolError as error:
                failed.append({"name": name, "error": str(error)})
                continue
            created.append({"person_id": person["id"], "name": person["name"]})
        return {
            "dry_run": False,
            "written": bool(created),
            "created": created,
            "existing": existing,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def assign_helpers(
        ctx: Context,
        project_id: ProjectIdArg,
        places: Annotated[
            list[PlaceDraft] | None,
            Field(
                max_length=MAX_SHIFT_BATCH,
                description="Places to fill: a shift (shift_id, or day, area and start_time) "
                "with a person of the card index or a placeholder",
            ),
        ] = None,
        duties: Annotated[
            list[DutyDraft] | None,
            Field(
                max_length=MAX_SHIFT_BATCH,
                description="Duties of a day: responsible for an area (lead), first or last",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Fill places of the shift plan with people of the card index or placeholders, and
        assign the duties of a day (responsible for an area, first, last). Runs as a dry run by
        default and writes nothing. Names are matched against the card index like create_tasks
        matches members: exactly one match is taken, several or none return a question and
        nothing is written (add missing people with create_helpers first). The dry run checks
        the rules (person twice in a shift, own time inside the shift and on quarter hours,
        placeholder places 1 to 99) and warns about overlapping shifts of a person, which are
        allowed. overlaps_elsewhere names shifts of the same person at the same time in other
        open projects of the group, already in the dry run; they are only a hint as well. With
        dry_run=false the places are written one by one, refused ones are listed under failed.
        Needs organisation.schichten; names need organisation.helfer to read the card index."""
        if not places and not duties:
            raise ToolError("Keine Plätze und keine Dienste angegeben.")
        await require(ctx, group, SHIFTS_RIGHT)
        plan = await read_plan(ctx, group, project_id)
        compact = compact_shift_plan(plan)
        raw = {shift["id"]: shift for shift in plan["shifts"]}
        shifts = [
            {
                **shift,
                "start_time": clock(raw[shift["id"]]["start_time"]),
                "end_time": clock(raw[shift["id"]]["end_time"]),
            }
            for shift in compact["shifts"]
        ]
        by_name = any((entry.person and entry.person_id is None) for entry in places or []) or any(
            (entry.person and entry.person_id is None) for entry in duties or []
        )
        with_ids = any(entry.person_id is not None for entry in [*(places or []), *(duties or [])])
        notes: list[str] = []
        card = CardIndex([], check_ids=False)
        if by_name:
            # Names need the card index and so organisation.helfer; a 403 ends the call here
            card = CardIndex(
                await read_all(lambda page: call(ctx, group, "GET", f"{BASE}/helpers", page))
            )
        elif with_ids:
            try:
                card = CardIndex(
                    await read_all(lambda page: call(ctx, group, "GET", f"{BASE}/helpers", page))
                )
            except ToolError as error:
                if "403" not in str(error):
                    raise
                notes.append(
                    "Ohne organisation.helfer sind die person_id nicht vorab geprüft; eine "
                    "unbekannte oder archivierte Person lehnt Tutti erst beim Schreiben ab."
                )
        errors: list[dict[str, Any]] = []
        planned_places = []
        in_shift = {
            (shift["id"], person["person_id"])
            for shift in shifts
            for person in shift["people"]
            if person["person_id"]
        }
        spans: dict[str, list[Span]] = {}
        names: dict[str, str] = {}
        taken_places = {shift["id"]: len(shift["people"]) for shift in shifts}
        for shift in shifts:
            for person in shift["people"]:
                if person["person_id"]:
                    names[person["person_id"]] = person["name"]
                    raw_entry = next(
                        each
                        for each in raw[shift["id"]]["assignments"]
                        if each["id"] == person["assignment_id"]
                    )
                    begins, ends = busy_span(
                        shift["day"],
                        shift["start_time"],
                        shift["end_time"],
                        clock(raw_entry["start_time"]),
                        clock(raw_entry["end_time"]),
                    )
                    spans.setdefault(person["person_id"], []).append(
                        (begins, ends, f"{shift['day']} {shift['area']} {shift['time']}", False)
                    )
        for draft in places or []:
            shift, problem = find_shift(draft, shifts)
            where = (
                f"{shift['day']} {shift['area']} {shift['time']}"
                if shift
                else str(draft.shift_id or f"{draft.day} {draft.area} {draft.start_time}")
            )
            if shift is None:
                errors.append({"shift": where, "error": problem or ""})
                continue
            placeholder = " ".join((draft.placeholder or "").split()) or None
            if (draft.person or draft.person_id) and placeholder:
                errors.append(
                    {"shift": where, "error": "Entweder eine Person oder ein Platzhalter."}
                )
                continue
            if not (draft.person or draft.person_id) and not placeholder:
                errors.append(
                    {"shift": where, "error": "Bitte eine Person oder einen Platzhalter angeben."}
                )
                continue
            if placeholder and not 1 <= draft.places <= MAX_PLACES:
                errors.append(
                    {"shift": where, "error": f"Bitte eine Zahl von 1 bis {MAX_PLACES} eingeben."}
                )
                continue
            problem = own_time_problem(shift, draft)
            if problem is None and taken_places[shift["id"]] >= MAX_ASSIGNED:
                problem = f"Eine Schicht hat höchstens {MAX_ASSIGNED} Einträge."
            if problem:
                errors.append({"shift": where, "error": problem})
                continue
            person = None
            if not placeholder:
                person = card.resolve(draft.person, draft.person_id)
                if person is None:
                    continue
                if (shift["id"], person["person_id"]) in in_shift:
                    errors.append(
                        {"shift": where, "error": f"{person['name']} ist schon in der Schicht."}
                    )
                    continue
                in_shift.add((shift["id"], person["person_id"]))
                begins, ends = busy_span(
                    shift["day"],
                    shift["start_time"],
                    shift["end_time"],
                    iso_time(draft.own_start_time),
                    iso_time(draft.own_end_time),
                )
                names.setdefault(person["person_id"], person["name"])
                spans.setdefault(person["person_id"], []).append((begins, ends, where, True))
            taken_places[shift["id"]] += 1
            body = {
                "person_id": person["person_id"] if person else None,
                "placeholder": placeholder,
                "places": draft.places if placeholder else 1,
                "start_time": iso_time(draft.own_start_time),
                "end_time": iso_time(draft.own_end_time),
                "tentative": draft.tentative,
            }
            planned_places.append((where, shift["id"], person, body))
        day_ids = {day["day"]: day["id"] for day in plan["days"]}
        area_ids = {fold(area["name"]): area["id"] for area in plan["areas"]}
        roles_per_day: dict[str, int] = {}
        for role in plan["roles"]:
            roles_per_day[role["day_id"]] = roles_per_day.get(role["day_id"], 0) + 1
        member_ids: set[str] | None = None
        if any(duty.membership_id for duty in duties or []):
            try:
                members = await call(ctx, group, "GET", f"{BASE}/members")
            except ToolError as error:
                # The list of members needs organisation.schreiben; without it the API checks
                if "403" not in str(error):
                    raise
            else:
                member_ids = {entry["membership_id"] for entry in members}
        planned_duties = []
        for duty in duties or []:
            where = f"{duty.day.isoformat()} {duty.kind} {duty.area or ''}".strip()
            day_id = day_ids.get(duty.day.isoformat())
            if day_id is None:
                errors.append({"duty": where, "error": "Diesen Tag hat der Schichtplan nicht."})
                continue
            area_id = area_ids.get(fold(duty.area)) if duty.area else None
            if duty.area and area_id is None:
                errors.append({"duty": where, "error": "Diesen Bereich hat der Schichtplan nicht."})
                continue
            if duty.kind == "lead" and area_id is None:
                errors.append({"duty": where, "error": "Verantwortliche gehören zu einem Bereich."})
                continue
            if duty.membership_id and (duty.person or duty.person_id):
                errors.append(
                    {"duty": where, "error": "Entweder eine Person der Kartei oder ein Mitglied."}
                )
                continue
            if (
                duty.membership_id
                and member_ids is not None
                and str(duty.membership_id) not in member_ids
            ):
                errors.append({"duty": where, "error": "Dieses Mitglied gehört nicht zur Gruppe."})
                continue
            if roles_per_day.get(day_id, 0) >= MAX_ROLES:
                errors.append(
                    {"duty": where, "error": f"Ein Tag hat höchstens {MAX_ROLES} Dienste."}
                )
                continue
            roles_per_day[day_id] = roles_per_day.get(day_id, 0) + 1
            person = None
            if duty.person or duty.person_id:
                person = card.resolve(duty.person, duty.person_id)
                if person is None:
                    continue
            if person is None and duty.membership_id is None and not (duty.role or "").strip():
                errors.append(
                    {"duty": where, "error": "Bitte eine Person angeben oder eine Funktion."}
                )
                continue
            body = {
                "day_id": day_id,
                "kind": duty.kind,
                "area_id": area_id,
                "person_id": person["person_id"] if person else None,
                "membership_id": str(duty.membership_id) if duty.membership_id else None,
                "role": (duty.role or "").strip() or None,
            }
            planned_duties.append((where, person, body))
        question = card.question()
        if question:
            return question
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        warnings = overlaps(spans, names)
        if dry_run:
            ahead: list[dict[str, Any]] = []
            new_people = list(
                dict.fromkeys(person["person_id"] for _, _, person, _ in planned_places if person)
            )
            try:
                busy = [
                    row
                    for chunk in batched(new_people, MAX_LOOKED_UP, strict=False)
                    for row in await call(
                        ctx,
                        group,
                        "GET",
                        f"{BASE}/projects/{project_id}/shift-plan/elsewhere",
                        {"person_ids": list(chunk)},
                    )
                ]
            except ToolError as error:
                # Only a hint is missing; the checks above still hold
                notes.append(f"Überschneidungen mit anderen Projekten nicht geprüft: {error}")
            else:
                ahead = overlaps_ahead(spans, names, busy)
            return {
                "dry_run": True,
                "written": False,
                "places": [
                    {
                        "shift": where,
                        "person": person["name"] if person else None,
                        "placeholder": body["placeholder"],
                        "places": body["places"],
                        "own_time": (
                            f"{body['start_time'] or ''}–{body['end_time'] or ''}"
                            if body["start_time"] or body["end_time"]
                            else None
                        ),
                        "tentative": body["tentative"],
                    }
                    for where, _, person, body in planned_places
                ],
                "duties": [
                    {
                        "duty": where,
                        "person": person["name"] if person else None,
                        "membership_id": body["membership_id"],
                        "role": body["role"],
                    }
                    for where, person, body in planned_duties
                ],
                "overlaps": warnings,
                "overlaps_elsewhere": ahead,
                "notes": notes,
                "note": "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."
                + (
                    " Überschneidungen sind erlaubt, aber prüfenswert." if warnings or ahead else ""
                ),
            }
        written = []
        failed = []
        new_places: dict[tuple[str, str], str] = {}
        for where, shift_id, person, body in planned_places:
            try:
                await call(ctx, group, "POST", f"{BASE}/shifts/{shift_id}/assignments", body=body)
            except ToolError as error:
                failed.append({"shift": where, "error": str(error)})
                continue
            written.append(
                {"shift": where, "person": person["name"] if person else body["placeholder"]}
            )
            if person:
                new_places[person["person_id"], shift_id] = where
        duties_written = []
        for where, person, body in planned_duties:
            try:
                await call(
                    ctx, group, "POST", f"{BASE}/projects/{project_id}/shift-roles", body=body
                )
            except ToolError as error:
                failed.append({"duty": where, "error": str(error)})
                continue
            duties_written.append({"duty": where, "person": person["name"] if person else None})
        elsewhere: list[dict[str, Any]] = []
        if new_places:
            try:
                people = await call(
                    ctx,
                    group,
                    "GET",
                    f"{BASE}/projects/{project_id}/shift-plan/people",
                    {"overlaps": True},
                )
            except ToolError as error:
                # The places are written; a failed look at the other projects must not hide that
                notes.append(f"Überschneidungen mit anderen Projekten nicht geprüft: {error}")
            else:
                elsewhere = overlaps_with_projects(people, new_places)
        return {
            "dry_run": False,
            "written": bool(written or duties_written),
            "places": written,
            "duties": duties_written,
            "overlaps": warnings,
            "overlaps_elsewhere": elsewhere,
            "failed": failed,
            "notes": notes,
        }
