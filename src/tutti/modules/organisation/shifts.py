# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shift plan of a project (#541): days, areas, shifts, assignments and roles of a day.

The only place writing the shift plan. It replaces the spreadsheet a club fills for its festival:
one sheet per day (set-up, event days, tear-down), a column per area with one or two responsible
people, rows of shift blocks, open places as "?", unsure ones with "?" behind the name, a friendly
club filling places without names and per day and area who opens and who leaves last.

Decisions of 05.12.2026:

- Assigning needs ``organisation.schichten`` (``access.SHIFTS``), independent of writing the rest
  of the project; the role "Organisation" and the board have it, members do not. Members read the
  plan with ``organisation.lesen`` and see only names, never phone numbers or notes; whoever
  assigns without ``organisation.helfer`` sees names as well and nothing more.
- Members do not put themselves into free shifts; overlaps of a person are warned, not refused.
- A shift ends on the next day when its end lies at or before its start; "bis Schluss" is a value
  of its own without a time (``until_close``).
- No import of the old spreadsheet, only the list of people goes into the card index (#542).

Several people fill the plan at the same time. Every change of a shift or its assignments raises
``PlanningShift.version``; whoever changes a cell sends the version they saw, a different one
raises ``ShiftConflict`` instead of "the last one wins". The shift row is locked while it is
checked, so two requests in the same moment cannot both pass.

Areas (with the place and hint of the info sheets, #607), days, shifts and responsible people
come along when a project is copied or saved as a template (copy part ``SHIFTS_PART``, #448),
days relative to the anchor day; assignments, first and last do not. Templates keep only the
function of a responsible person, never the person.

Objects are loaded restricted to the group (``*_in_group``); an id of another group raises
``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.change_seq import lock_groups
from tutti.clock import now, today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.i18n import N_, _, _l
from tutti.models import (
    Group,
    PlanningBringCategory,
    PlanningPerson,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    ProjectStatus,
    ShiftDayKind,
    ShiftRoleKind,
)
from tutti.modules.organisation.blueprint import (
    COPY_PARTS,
    MAX_OFFSET,
    Anchor,
    CopyPart,
    day_of,
    offset_of,
)
from tutti.modules.organisation.duplicates import refuse_duplicate
from tutti.modules.organisation.helpers import member_names, people, person_rows
from tutti.modules.organisation.service import (
    CLOSED_STATUSES,
    MAX_NAME,
    PlanningError,
    add_days,
    check_time,
)

# Most days, areas and shifts of one plan; a festival of three days with set-up and tear-down
# has about eight days, a dozen areas and a few hundred shifts
MAX_DAYS = 31
MAX_AREAS = 40
MAX_SHIFTS = 2000
MAX_NEEDED = 99
MAX_PLACES = 99
# Most characters of the hint of an area for the info sheets (#607)
MAX_HINT = 500
# Most people assigned to one shift
MAX_ASSIGNED = 99
# Most roles of one day
MAX_ROLES = 100
# When "bis Schluss" ends for the warning of overlaps: three in the morning of the next day
CLOSING = time(3, 0)
UNTIL_CLOSE_TEXT = N_("Schluss")
# Name shown for an assignment or role whose person was deleted
DELETED = N_("Person gelöscht")

DAY_KIND_LABELS = {
    ShiftDayKind.SETUP: _l("Aufbau"),
    ShiftDayKind.EVENT: _l("Veranstaltung"),
    ShiftDayKind.TEARDOWN: _l("Abbau"),
}
ROLE_KIND_LABELS = {
    ShiftRoleKind.LEAD: _l("Verantwortlich"),
    ShiftRoleKind.FIRST: _l("Erster"),
    ShiftRoleKind.LAST: _l("Letzter"),
}
# Colours of an area: keys of classes drawn with the tokens of the app (``nw-shift-color-*`` in
# layout.css), never a free colour, so light, dark and print stay readable
AREA_COLORS = {
    "blau": _l("Blau"),
    "orange": _l("Orange"),
    "gruen": _l("Grün"),
    "akzent": _l("Akzentfarbe"),
}


class ShiftConflict(PlanningError):
    """Somebody else changed the shift since the caller loaded it.

    :param shift: The shift as it is now.
    """

    api_code = "version_conflict"

    def __init__(self, shift: PlanningShift) -> None:
        super().__init__(
            _(
                "Die Schicht wurde inzwischen von jemand anderem geändert. Sie ist neu geladen, "
                "bitte prüfen und noch einmal versuchen."
            ),
            "version",
        )
        self.shift = shift


# --- Values ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class DayValues:
    """Values of a day of the plan as entered.

    :param day: The calendar day; required.
    :param kind: Set-up, event or tear-down.
    :param title: What happens, e.g. "Schilder aufstellen".
    """

    day: date | None
    kind: ShiftDayKind = ShiftDayKind.EVENT
    title: str | None = None


@dataclass(frozen=True)
class AreaValues:
    """Values of an area as entered.

    :param name: Name, e.g. "Kasse"; required.
    :param position: Place in the order, ``None`` puts a new area last and keeps the place of an
        existing one.
    :param color: Key of ``AREA_COLORS`` or empty.
    :param location: Where the helpers of the area go, for their info sheet (#607); empty for the
        place of the project.
    :param hint: What they should know there, e.g. "Eingang über den Hof" (#607).
    """

    name: str
    position: int | None = None
    color: str | None = None
    location: str | None = None
    hint: str | None = None


@dataclass(frozen=True)
class ShiftValues:
    """Values of a shift as entered.

    :param area_id: Area of the project.
    :param day_id: Day of the plan.
    :param starts_at: Start on a quarter of an hour; required.
    :param ends_at: End on a quarter of an hour, on the next day when at or before the start.
    :param until_close: "bis Schluss" instead of an end.
    :param needed: Helpers needed, 1 to ``MAX_NEEDED``.
    :param label: What the shift is when it is more than its area, e.g. "Nachtwache".
    """

    area_id: uuid.UUID | None
    day_id: uuid.UUID | None
    starts_at: time | None
    ends_at: time | None = None
    until_close: bool = False
    needed: int = 1
    label: str | None = None


@dataclass(frozen=True)
class AssignmentValues:
    """A place of a shift filled, as entered.

    :param person_id: Person of the card index, or ``None`` for a placeholder.
    :param placeholder: Name of a group filling places without names, e.g. a friendly club.
    :param places: Places of the placeholder; a person fills one.
    :param starts_at: Own start inside the shift, empty for the start of the shift.
    :param ends_at: Own end inside the shift, empty for the end of the shift.
    :param tentative: "vorläufig", the "?" behind a name.
    """

    person_id: uuid.UUID | None = None
    placeholder: str | None = None
    places: int = 1
    starts_at: time | None = None
    ends_at: time | None = None
    tentative: bool = False


@dataclass(frozen=True)
class RoleValues:
    """A duty of a day as entered.

    :param day_id: Day of the plan.
    :param kind: Responsible, first or last.
    :param area_id: Area, ``None`` for the whole event (not for a responsible person).
    :param person_id: Person of the card index.
    :param membership_id: Member of the group, instead of a person of the card index.
    :param role: Function in free text, e.g. "Thekenchef"; templates keep only this.
    """

    day_id: uuid.UUID | None
    kind: ShiftRoleKind = ShiftRoleKind.LEAD
    area_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    membership_id: uuid.UUID | None = None
    role: str | None = None


# --- Small helpers ----------------------------------------------------------------------------


def _text(value: str | None, field_name: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text to one line and checks its length.

    :param value: Entered text.
    :param field_name: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = " ".join((value or "").split())
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field_name,
        )
    return trimmed or None


def minutes(value: time) -> int:
    """Turns a time of day into minutes after midnight.

    :param value: The time.
    :return: Minutes, 0 to 1439.
    """
    return value.hour * 60 + value.minute


def shift_span(shift: PlanningShift) -> tuple[int, int | None]:
    """Gives start and end of a shift in minutes after midnight of its day.

    :param shift: The shift.
    :return: Start and end; the end is past 1440 on the next day and ``None`` for "bis Schluss".
    """
    start = minutes(shift.starts_at)
    if shift.until_close or shift.ends_at is None:
        return start, None
    end = minutes(shift.ends_at)
    if end <= start:
        end += 24 * 60
    return start, end


def slot_text(starts_at: time, ends_at: time | None, until_close: bool) -> str:
    """Writes a time span for people, e.g. "16:30–21:00" or "21:00–Schluss".

    :param starts_at: Start.
    :param ends_at: End, ``None`` with "bis Schluss".
    :param until_close: Whether the span runs until close.
    :return: The text.
    """
    start = starts_at.strftime("%H:%M")
    if until_close or ends_at is None:
        return f"{start}–{_(UNTIL_CLOSE_TEXT)}"
    return f"{start}–{ends_at.strftime('%H:%M')}"


def shift_text(shift: PlanningShift) -> str:
    """Writes the time of a shift.

    :param shift: The shift.
    :return: E.g. "16:30–21:00".
    """
    return slot_text(shift.starts_at, shift.ends_at, shift.until_close)


def own_span(shift: PlanningShift, assignment: PlanningShiftAssignment) -> tuple[int, int | None]:
    """Gives the time a person is in a shift, their own time or the shift's.

    :param shift: The shift.
    :param assignment: The assignment.
    :return: Start and end in minutes after midnight of the day of the shift, the end ``None``
        until close.
    """
    start, end = shift_span(shift)
    if assignment.starts_at is not None:
        own = minutes(assignment.starts_at)
        start = own + 24 * 60 if own < start else own
    if assignment.ends_at is not None:
        own = minutes(assignment.ends_at)
        end = own + 24 * 60 if own <= minutes(shift.starts_at) else own
        if end <= start:
            end += 24 * 60
    return start, end


def own_text(shift: PlanningShift, assignment: PlanningShiftAssignment) -> str | None:
    """Writes the own time of a person in a shift, if they have one.

    :param shift: The shift.
    :param assignment: The assignment.
    :return: E.g. "18:00–22:00", ``None`` without an own time.
    """
    if assignment.starts_at is None and assignment.ends_at is None:
        return None
    starts = assignment.starts_at or shift.starts_at
    ends = assignment.ends_at if assignment.ends_at is not None else shift.ends_at
    return slot_text(starts, ends, assignment.ends_at is None and shift.until_close)


def _moment(day: date, after: int) -> datetime:
    """Turns minutes after midnight of a day into a wall-clock time.

    A shift of the last day there is (31.12.9999, a mistyped year) ends with the calendar.

    :param day: The day.
    :param after: Minutes after midnight, also of the next day.
    :return: The time.
    """
    try:
        return datetime.combine(day, time()) + timedelta(minutes=after)
    except OverflowError:
        return datetime.max


def interval(day: date, start: int, end: int | None) -> tuple[datetime, datetime]:
    """Turns minutes of a day into a span of wall-clock times, for the warning of overlaps.

    :param day: Day of the shift.
    :param start: Start in minutes after midnight.
    :param end: End in minutes, ``None`` until close (``CLOSING`` on the next day).
    :return: Start and end.
    """
    if end is None:
        end = max(24 * 60 + minutes(CLOSING), start + 60)
    return _moment(day, start), _moment(day, end)


def _bump(shift: PlanningShift) -> None:
    """Raises the version of a shift after a change of it or its assignments.

    :param shift: The shift.
    """
    shift.version = (shift.version or 0) + 1


def _locked(
    db: Session, group_id: uuid.UUID, shift_id: uuid.UUID, version: int | None
) -> PlanningShift:
    """Locks a shift for the change and checks the version the caller saw.

    :param db: Database session.
    :param group_id: Group of the shift, locked first as every flush of the module does.
    :param shift_id: The shift.
    :param version: Version the caller saw, ``None`` skips the check (e.g. the API without one).
    :return: The shift, freshly read and locked until the commit.
    :raises LookupError: when it was deleted meanwhile.
    :raises ShiftConflict: when the version differs.
    """
    lock_groups(db, [group_id])
    locked = db.scalar(
        select(PlanningShift)
        .where(PlanningShift.id == shift_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise LookupError(shift_id)
    if version is not None and locked.version != version:
        raise ShiftConflict(locked)
    return locked


def _locked_place(
    db: Session, assignment: PlanningShiftAssignment, version: int | None
) -> PlanningShift:
    """Locks the shift of an assignment, which has to be there still.

    :param db: Database session.
    :param assignment: The assignment.
    :param version: Version of the shift the caller saw, ``None`` skips the check.
    :return: The shift, see ``_locked``.
    :raises LookupError: when the shift or the assignment was deleted meanwhile.
    :raises ShiftConflict: when the version differs.
    """
    shift = _locked(db, assignment.group_id, assignment.shift_id, version)
    there = select(PlanningShiftAssignment.id).where(PlanningShiftAssignment.id == assignment.id)
    if db.scalar(there) is None:
        raise LookupError(assignment.id)
    return shift


# --- Loading ------------------------------------------------------------------------------------


def _in_group[T](db: Session, model: type[T], group: Group, object_id: uuid.UUID) -> T:
    """Loads a row of the shift plan of the group.

    :param db: Database session.
    :param model: One of the shift plan models.
    :param group: Group of the request.
    :param object_id: Id of the row.
    :return: The row.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(model, object_id)
    if row is None or row.group_id != group.id:  # type: ignore[attr-defined]
        raise LookupError(object_id)
    return row


def day_in_group(db: Session, group: Group, day_id: uuid.UUID) -> PlanningShiftDay:
    """Loads a day of a shift plan of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param day_id: Id of the day.
    :return: The day.
    :raises LookupError: when it does not exist in this group.
    """
    return _in_group(db, PlanningShiftDay, group, day_id)


def area_in_group(db: Session, group: Group, area_id: uuid.UUID) -> PlanningShiftArea:
    """Loads an area of a shift plan of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param area_id: Id of the area.
    :return: The area.
    :raises LookupError: when it does not exist in this group.
    """
    return _in_group(db, PlanningShiftArea, group, area_id)


def shift_in_group(db: Session, group: Group, shift_id: uuid.UUID) -> PlanningShift:
    """Loads a shift of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param shift_id: Id of the shift.
    :return: The shift.
    :raises LookupError: when it does not exist in this group.
    """
    return _in_group(db, PlanningShift, group, shift_id)


def assignment_in_group(
    db: Session, group: Group, assignment_id: uuid.UUID
) -> PlanningShiftAssignment:
    """Loads an assignment of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param assignment_id: Id of the assignment.
    :return: The assignment.
    :raises LookupError: when it does not exist in this group.
    """
    return _in_group(db, PlanningShiftAssignment, group, assignment_id)


def role_in_group(db: Session, group: Group, role_id: uuid.UUID) -> PlanningShiftRole:
    """Loads a role of a day of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param role_id: Id of the role.
    :return: The role.
    :raises LookupError: when it does not exist in this group.
    """
    return _in_group(db, PlanningShiftRole, group, role_id)


def days(db: Session, project: PlanningProject) -> list[PlanningShiftDay]:
    """Lists the days of the shift plan of a project.

    :param db: Database session.
    :param project: The project.
    :return: The days by date.
    """
    return list(
        db.scalars(
            select(PlanningShiftDay)
            .where(PlanningShiftDay.project_id == project.id)
            .order_by(PlanningShiftDay.day)
        )
    )


def areas(db: Session, project: PlanningProject) -> list[PlanningShiftArea]:
    """Lists the areas of the shift plan of a project.

    :param db: Database session.
    :param project: The project.
    :return: The areas in their order, then by name.
    """
    return list(
        db.scalars(
            select(PlanningShiftArea)
            .where(PlanningShiftArea.project_id == project.id)
            .order_by(PlanningShiftArea.position, PlanningShiftArea.name)
        )
    )


def project_shifts(db: Session, project: PlanningProject) -> list[PlanningShift]:
    """Lists the shifts of a project.

    :param db: Database session.
    :param project: The project.
    :return: The shifts by start.
    """
    return list(
        db.scalars(
            select(PlanningShift)
            .where(PlanningShift.project_id == project.id)
            .order_by(
                PlanningShift.starts_at,
                PlanningShift.ends_at,
                PlanningShift.created_at,
                PlanningShift.id,
            )
        )
    )


def has_shift_plan(db: Session, project_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Tells which projects have at least one shift.

    :param db: Database session.
    :param project_ids: The projects.
    :return: Ids of the projects with shifts.
    """
    if not project_ids:
        return set()
    return set(
        db.scalars(
            select(PlanningShift.project_id)
            .where(PlanningShift.project_id.in_(list(project_ids)))
            .distinct()
        )
    )


# --- Days ---------------------------------------------------------------------------------------


def _day_taken() -> PlanningError:
    """Builds the refusal of a date the plan already has.

    :return: The error.
    """
    return coded(PlanningError(_("Diesen Tag hat der Schichtplan schon."), "day"), "already_exists")


def _apply_day(
    db: Session, project: PlanningProject, day: PlanningShiftDay, values: DayValues
) -> None:
    """Checks the values of a day and writes them into it.

    :param db: Database session.
    :param project: The project.
    :param day: The day to fill.
    :param values: Entered values.
    :raises PlanningError: without a date, for a date the plan already has or more than
        ``MAX_OFFSET`` days away from the event.
    """
    if values.day is None:
        raise PlanningError(_("Bitte ein Datum eingeben."), "day")
    check_days(PlanningError, day, day=values.day)
    anchor = project.event_starts_on or project.starts_on
    if anchor is not None and abs((values.day - anchor).days) > MAX_OFFSET:
        raise PlanningError(_("Der Tag liegt zu weit vom Projekt entfernt."), "day")
    taken = db.scalar(
        select(PlanningShiftDay.id).where(
            PlanningShiftDay.project_id == project.id,
            PlanningShiftDay.day == values.day,
            PlanningShiftDay.id != day.id,
        )
    )
    if taken is not None:
        raise _day_taken()
    day.day = values.day
    day.kind = values.kind
    day.title = _text(values.title, "title", _("Der Titel"))


def create_day(
    db: Session, group: Group, project: PlanningProject, values: DayValues
) -> PlanningShiftDay:
    """Adds a day to the shift plan of a project.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new day, flushed.
    :raises PlanningError: when a value breaks a rule or the plan has ``MAX_DAYS`` days.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count()).where(PlanningShiftDay.project_id == project.id))
    if (count or 0) >= MAX_DAYS:
        raise coded(
            PlanningError(
                _("Ein Schichtplan hat höchstens {max} Tage.").format(max=MAX_DAYS), "day"
            ),
            "limit_reached",
        )
    day = PlanningShiftDay(id=uuid.uuid4(), group_id=group.id, project_id=project.id)
    with refuse_duplicate(db, _day_taken()):
        _apply_day(db, project, day, values)
        db.add(day)
    return day


def update_day(
    db: Session, project: PlanningProject, day: PlanningShiftDay, values: DayValues
) -> PlanningShiftDay:
    """Changes a day of the plan; its shifts and roles stay with it.

    :param db: Database session, the caller commits.
    :param project: Project of the day.
    :param day: The day, loaded with ``day_in_group``.
    :param values: Entered values.
    :return: The day, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    # Before looking for the date, so no other day takes it meanwhile
    lock_groups(db, [project.group_id])
    with refuse_duplicate(db, _day_taken()):
        _apply_day(db, project, day, values)
    return day


def delete_day(db: Session, day: PlanningShiftDay) -> None:
    """Deletes a day with its shifts, assignments and roles.

    A day with categories of the list to bring (#544) stays: deleting it would take the pledges
    along without anyone in charge of the list noticing.

    :param db: Database session, the caller commits.
    :param day: The day, loaded with ``day_in_group``.
    :raises PlanningError: while the list to bring has categories on the day.
    """
    # Before looking, so no category comes in meanwhile and goes with the day
    lock_groups(db, [day.group_id])
    used = db.scalar(
        select(PlanningBringCategory.id).where(PlanningBringCategory.day_id == day.id).limit(1)
    )
    if used is not None:
        raise coded(
            PlanningError(
                _(
                    "Der Tag hat Kategorien in der Mitbringliste. Bitte sie zuerst löschen oder "
                    "auf einen anderen Tag legen."
                ),
                "day",
            ),
            "in_use",
        )
    db.delete(day)
    db.flush()


# --- Areas --------------------------------------------------------------------------------------


def _area_taken() -> PlanningError:
    """Builds the refusal of a name the plan already has.

    :return: The error.
    """
    return coded(
        PlanningError(_("Diesen Bereich hat der Schichtplan schon."), "name"), "already_exists"
    )


def _apply_area(
    db: Session, project: PlanningProject, area: PlanningShiftArea, values: AreaValues
) -> None:
    """Checks the values of an area and writes them into it.

    :param db: Database session.
    :param project: The project.
    :param area: The area to fill.
    :param values: Entered values.
    :raises PlanningError: without a name, for a name the plan already has, an unknown colour or
        a place or hint that is too long.
    """
    name = _text(values.name, "name", _("Der Name"))
    if name is None:
        raise PlanningError(_("Der Name fehlt."), "name")
    taken = db.scalars(
        select(PlanningShiftArea.name).where(
            PlanningShiftArea.project_id == project.id, PlanningShiftArea.id != area.id
        )
    )
    if name.casefold() in {each.casefold() for each in taken}:
        raise _area_taken()
    color = (values.color or "").strip() or None
    if color is not None and color not in AREA_COLORS:
        raise PlanningError(_("Diese Farbe gibt es nicht."), "color")
    if values.position is not None:
        if not 0 <= values.position <= 999:
            raise PlanningError(_("Bitte eine Zahl von 0 bis 999 eingeben."), "position")
        area.position = values.position
    area.name = name
    area.color = color
    area.location = _text(values.location, "location", _("Der Ort"))
    area.hint = _text(values.hint, "hint", _("Der Hinweis"), MAX_HINT)


def create_area(
    db: Session, group: Group, project: PlanningProject, values: AreaValues
) -> PlanningShiftArea:
    """Adds an area to the shift plan of a project, last unless a place is given.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new area, flushed.
    :raises PlanningError: when a value breaks a rule or the plan has ``MAX_AREAS`` areas.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    existing = areas(db, project)
    if len(existing) >= MAX_AREAS:
        raise coded(
            PlanningError(
                _("Ein Schichtplan hat höchstens {max} Bereiche.").format(max=MAX_AREAS), "name"
            ),
            "limit_reached",
        )
    area = PlanningShiftArea(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        position=min(max((each.position for each in existing), default=-1) + 1, 999),
    )
    with refuse_duplicate(db, _area_taken()):
        _apply_area(db, project, area, values)
        db.add(area)
    return area


def update_area(
    db: Session, project: PlanningProject, area: PlanningShiftArea, values: AreaValues
) -> PlanningShiftArea:
    """Changes an area of the plan.

    :param db: Database session, the caller commits.
    :param project: Project of the area.
    :param area: The area, loaded with ``area_in_group``.
    :param values: Entered values.
    :return: The area, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    # Before looking for the name, so no other area takes it meanwhile
    lock_groups(db, [project.group_id])
    with refuse_duplicate(db, _area_taken()):
        _apply_area(db, project, area, values)
    return area


def delete_area(db: Session, area: PlanningShiftArea) -> None:
    """Deletes an area with its shifts, assignments and responsible people.

    :param db: Database session, the caller commits.
    :param area: The area, loaded with ``area_in_group``.
    """
    db.delete(area)
    db.flush()


# --- Shifts -------------------------------------------------------------------------------------


def _apply_shift(
    db: Session, group: Group, project: PlanningProject, shift: PlanningShift, values: ShiftValues
) -> None:
    """Checks the values of a shift and writes them into it.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project.
    :param shift: The shift to fill.
    :param values: Entered values.
    :raises PlanningError: for an area or day of another project, a time off the quarter-hour
        grid, a missing start or end, equal start and end or a number outside 1 to
        ``MAX_NEEDED``.
    """
    try:
        area = area_in_group(db, group, values.area_id) if values.area_id else None
    except LookupError:
        area = None
    if area is None or area.project_id != project.id:
        raise PlanningError(_("Bitte einen Bereich des Schichtplans wählen."), "area_id")
    try:
        day = day_in_group(db, group, values.day_id) if values.day_id else None
    except LookupError:
        day = None
    if day is None or day.project_id != project.id:
        raise PlanningError(_("Bitte einen Tag des Schichtplans wählen."), "day_id")
    starts = check_time(values.starts_at, "starts_at")
    if starts is None:
        raise PlanningError(_("Bitte den Beginn eingeben."), "starts_at")
    ends = None if values.until_close else check_time(values.ends_at, "ends_at")
    if not values.until_close and ends is None:
        raise PlanningError(_("Bitte das Ende eingeben oder „bis Schluss“ wählen."), "ends_at")
    if ends is not None and ends == starts:
        raise PlanningError(_("Beginn und Ende dürfen nicht gleich sein."), "ends_at")
    if not 1 <= values.needed <= MAX_NEEDED:
        raise PlanningError(
            _("Bitte eine Zahl von 1 bis {max} eingeben.").format(max=MAX_NEEDED), "needed"
        )
    shift.area_id = area.id
    shift.day_id = day.id
    shift.starts_at = starts
    shift.ends_at = ends
    shift.until_close = values.until_close
    shift.needed = values.needed
    shift.label = _text(values.label, "label", _("Die Bezeichnung"))


def create_shift(
    db: Session, group: Group, project: PlanningProject, values: ShiftValues
) -> PlanningShift:
    """Adds a shift to an area on a day of the plan.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new shift, flushed.
    :raises PlanningError: when a value breaks a rule or the plan has ``MAX_SHIFTS`` shifts.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count()).where(PlanningShift.project_id == project.id))
    if (count or 0) >= MAX_SHIFTS:
        raise coded(
            PlanningError(
                _("Ein Schichtplan hat höchstens {max} Schichten.").format(max=MAX_SHIFTS)
            ),
            "limit_reached",
        )
    shift = PlanningShift(id=uuid.uuid4(), group_id=group.id, project_id=project.id, version=0)
    _apply_shift(db, group, project, shift, values)
    db.add(shift)
    db.flush()
    return shift


def update_shift(
    db: Session,
    group: Group,
    project: PlanningProject,
    shift: PlanningShift,
    values: ShiftValues,
    version: int | None = None,
) -> PlanningShift:
    """Changes a shift; the people assigned stay.

    Own times that no longer lie inside the changed shift are reset to the whole shift, so no
    place points outside its shift.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: Project of the shift.
    :param shift: The shift, loaded with ``shift_in_group``.
    :param values: Entered values.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The shift, flushed.
    :raises LookupError: when somebody deleted it in between.
    :raises ShiftConflict: when somebody changed the shift in between.
    :raises PlanningError: when a value breaks a rule.
    """
    shift = _locked(db, shift.group_id, shift.id, version)
    _apply_shift(db, group, project, shift, values)
    for row in assignments(db, [shift.id]):
        try:
            row.starts_at, row.ends_at = check_own_time(shift, row.starts_at, row.ends_at)
        except PlanningError:
            row.starts_at, row.ends_at = None, None
    _bump(shift)
    db.flush()
    return shift


def delete_shift(db: Session, shift: PlanningShift, version: int | None = None) -> None:
    """Deletes a shift with its assignments.

    :param db: Database session, the caller commits.
    :param shift: The shift, loaded with ``shift_in_group``.
    :param version: Version the caller saw, ``None`` skips the check.
    :raises LookupError: when somebody else deleted it in between.
    :raises ShiftConflict: when somebody changed the shift in between.
    """
    shift = _locked(db, shift.group_id, shift.id, version)
    db.delete(shift)
    db.flush()


# --- Assignments --------------------------------------------------------------------------------


def assignments(db: Session, shift_ids: Iterable[uuid.UUID]) -> list[PlanningShiftAssignment]:
    """Lists the assignments of shifts.

    :param db: Database session.
    :param shift_ids: The shifts.
    :return: The assignments, the earliest added first.
    """
    ids = list(shift_ids)
    if not ids:
        return []
    return list(
        db.scalars(
            select(PlanningShiftAssignment)
            .where(PlanningShiftAssignment.shift_id.in_(ids))
            .order_by(PlanningShiftAssignment.created_at, PlanningShiftAssignment.id)
        )
    )


def check_own_time(
    shift: PlanningShift, starts_at: time | None, ends_at: time | None
) -> tuple[time | None, time | None]:
    """Checks that an own time lies inside the shift and on the quarter-hour grid.

    :param shift: The shift.
    :param starts_at: Own start or ``None``.
    :param ends_at: Own end or ``None``.
    :return: Both times as stored; a time equal to the shift's is dropped.
    :raises PlanningError: for a time off the grid or outside the shift.
    """
    starts = check_time(starts_at, "starts_at")
    ends = check_time(ends_at, "ends_at")
    if starts == shift.starts_at:
        starts = None
    if ends is not None and ends == shift.ends_at:
        ends = None
    if starts is None and ends is None:
        return None, None
    first, last = shift_span(shift)
    probe = PlanningShiftAssignment(starts_at=starts, ends_at=ends)
    own_first, own_last = own_span(shift, probe)
    if own_first < first or (last is not None and own_first >= last):
        raise PlanningError(_("Die eigene Zeit muss in der Schicht liegen."), "starts_at")
    # "bis Schluss" ends at CLOSING on the next day at the latest
    limit = last if last is not None else 24 * 60 + minutes(CLOSING)
    if own_last is not None and (own_last <= own_first or own_last > limit):
        raise PlanningError(_("Die eigene Zeit muss in der Schicht liegen."), "ends_at")
    return starts, ends


def _apply_assignment(
    db: Session,
    group: Group,
    shift: PlanningShift,
    assignment: PlanningShiftAssignment,
    values: AssignmentValues,
    new: bool = False,
) -> None:
    """Checks the values of an assignment and writes them into it.

    :param db: Database session.
    :param group: Group of the request.
    :param shift: The shift.
    :param assignment: The assignment to fill.
    :param values: Entered values.
    :param new: Whether the assignment is new; an existing one without person and placeholder
        (a person deleted since) may still change its time or "vorläufig".
    :raises PlanningError: without person and placeholder for a new place, for both, a person of
        another group, archived (for a new place or another person) or already in the shift,
        places outside 1 to ``MAX_PLACES`` or an own time outside.
    """
    placeholder = _text(values.placeholder, "placeholder", _("Der Platzhalter"))
    if values.person_id is None and placeholder is None and new:
        raise PlanningError(_("Bitte eine Person oder einen Platzhalter wählen."), "person_id")
    if values.person_id is not None and placeholder is not None:
        raise PlanningError(_("Entweder eine Person oder ein Platzhalter."), "placeholder")
    if values.person_id is not None:
        person = db.get(PlanningPerson, values.person_id)
        if person is None or person.group_id != group.id:
            raise PlanningError(_("Diese Person gibt es in der Kartei nicht."), "person_id")
        if person.archived and (new or assignment.person_id != person.id):
            raise coded(PlanningError(_("Diese Person ist archiviert."), "person_id"), "archived")
        taken = db.scalar(
            select(PlanningShiftAssignment.id).where(
                PlanningShiftAssignment.shift_id == shift.id,
                PlanningShiftAssignment.person_id == person.id,
                PlanningShiftAssignment.id != assignment.id,
            )
        )
        if taken is not None:
            raise coded(
                PlanningError(_("Diese Person ist schon in der Schicht."), "person_id"),
                "already_exists",
            )
        assignment.person_id = person.id
        assignment.placeholder = None
        assignment.places = 1
    elif placeholder is not None:
        if not 1 <= values.places <= MAX_PLACES:
            raise PlanningError(
                _("Bitte eine Zahl von 1 bis {max} eingeben.").format(max=MAX_PLACES), "places"
            )
        assignment.person_id = None
        assignment.placeholder = placeholder
        assignment.places = values.places
    assignment.starts_at, assignment.ends_at = check_own_time(
        shift, values.starts_at, values.ends_at
    )
    assignment.tentative = values.tentative


def add_assignment(
    db: Session,
    group: Group,
    shift: PlanningShift,
    values: AssignmentValues,
    version: int | None = None,
) -> PlanningShiftAssignment:
    """Fills a place of a shift with a person or places with a placeholder.

    More people than needed are allowed (the overview counts them as "mehr als nötig"), overlaps
    with other shifts of the person are warned on the pages, not refused (``overlaps_of``).

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param shift: The shift, loaded with ``shift_in_group``.
    :param values: Entered values.
    :param version: Version of the shift the caller saw, ``None`` skips the check.
    :return: The new assignment, flushed.
    :raises LookupError: when somebody deleted the shift in between.
    :raises ShiftConflict: when somebody changed the shift in between.
    :raises PlanningError: when a value breaks a rule or the shift has ``MAX_ASSIGNED`` entries.
    """
    shift = _locked(db, group.id, shift.id, version)
    count = db.scalar(select(func.count()).where(PlanningShiftAssignment.shift_id == shift.id))
    if (count or 0) >= MAX_ASSIGNED:
        raise coded(
            PlanningError(
                _("Eine Schicht hat höchstens {max} Einträge.").format(max=MAX_ASSIGNED),
                "person_id",
            ),
            "limit_reached",
        )
    assignment = PlanningShiftAssignment(id=uuid.uuid4(), group_id=group.id, shift_id=shift.id)
    _apply_assignment(db, group, shift, assignment, values, new=True)
    db.add(assignment)
    _bump(shift)
    db.flush()
    return assignment


def update_assignment(
    db: Session,
    group: Group,
    assignment: PlanningShiftAssignment,
    values: AssignmentValues,
    version: int | None = None,
) -> PlanningShiftAssignment:
    """Changes own time, "vorläufig" or the places of an assignment.

    The person stays; sending another person moves the place to them. An anonymised row keeps
    neither person nor placeholder.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param assignment: The assignment, loaded with ``assignment_in_group``.
    :param values: Entered values.
    :param version: Version of the shift the caller saw, ``None`` skips the check.
    :return: The assignment, flushed.
    :raises LookupError: when somebody deleted the shift or the assignment in between.
    :raises ShiftConflict: when somebody changed the shift in between.
    :raises PlanningError: when a value breaks a rule.
    """
    shift = _locked_place(db, assignment, version)
    _apply_assignment(db, group, shift, assignment, values)
    _bump(shift)
    db.flush()
    return assignment


def remove_assignment(
    db: Session, assignment: PlanningShiftAssignment, version: int | None = None
) -> None:
    """Frees the place of an assignment.

    :param db: Database session, the caller commits.
    :param assignment: The assignment, loaded with ``assignment_in_group``.
    :param version: Version of the shift the caller saw, ``None`` skips the check.
    :raises LookupError: when somebody deleted the shift or the assignment in between.
    :raises ShiftConflict: when somebody changed the shift in between.
    """
    shift = _locked_place(db, assignment, version)
    db.delete(assignment)
    _bump(shift)
    db.flush()


def anonymise_person(db: Session, person_id: uuid.UUID) -> int:
    """Removes a person deleted from the card index from every shift and duty (#542).

    Assignments stay as "Person gelöscht" and keep filling their place, so old plans still add
    up; the version of their shifts rises. Duties lose the person and keep their function.

    :param db: Database session, the caller commits and has locked the group.
    :param person_id: The person about to be deleted.
    :return: How many assignments were anonymised.
    """
    rows = list(
        db.scalars(
            select(PlanningShiftAssignment)
            .where(PlanningShiftAssignment.person_id == person_id)
            .execution_options(populate_existing=True)
        )
    )
    for row in rows:
        row.person_id = None
        row.tentative = False
        shift = db.get(PlanningShift, row.shift_id, populate_existing=True)
        if shift is not None:
            _bump(shift)
    for role in db.scalars(
        select(PlanningShiftRole).where(PlanningShiftRole.person_id == person_id)
    ):
        role.person_id = None
    db.flush()
    return len(rows)


# --- Roles of a day -----------------------------------------------------------------------------


def create_role(
    db: Session,
    group: Group,
    project: PlanningProject,
    values: RoleValues,
    *,
    anonymous: bool = False,
) -> PlanningShiftRole:
    """Adds a responsible person, a first or a last to a day of the plan.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :param anonymous: Whether the role may be without person, member and function: whoever had it
        was deleted or has left ("Person gelöscht"). Only the import passes it.
    :return: The new role, flushed.
    :raises PlanningError: for a day or area of another project, a responsible person without
        area, a person of another group, both a person and a member, neither a person nor a
        function, or more than ``MAX_ROLES`` roles on the day.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    try:
        day = day_in_group(db, group, values.day_id) if values.day_id else None
    except LookupError:
        day = None
    if day is None or day.project_id != project.id:
        raise PlanningError(_("Bitte einen Tag des Schichtplans wählen."), "day_id")
    area = None
    if values.area_id is not None:
        try:
            area = area_in_group(db, group, values.area_id)
        except LookupError:
            area = None
        if area is None or area.project_id != project.id:
            raise PlanningError(_("Bitte einen Bereich des Schichtplans wählen."), "area_id")
    if values.kind == ShiftRoleKind.LEAD and area is None:
        raise PlanningError(_("Verantwortliche gehören zu einem Bereich."), "area_id")
    if values.person_id is not None and values.membership_id is not None:
        raise PlanningError(_("Entweder eine Person der Kartei oder ein Mitglied."), "person_id")
    if values.person_id is not None:
        person = db.get(PlanningPerson, values.person_id)
        if person is None or person.group_id != group.id:
            raise PlanningError(_("Diese Person gibt es in der Kartei nicht."), "person_id")
    if values.membership_id is not None and values.membership_id not in member_names(db, group):
        raise PlanningError(_("Dieses Mitglied gehört nicht zur Gruppe."), "membership_id")
    role = _text(values.role, "role", _("Die Funktion"))
    nobody = values.person_id is None and values.membership_id is None and role is None
    if nobody and not anonymous:
        raise PlanningError(_("Bitte eine Person wählen oder eine Funktion eingeben."), "person_id")
    count = db.scalar(select(func.count()).where(PlanningShiftRole.day_id == day.id))
    if (count or 0) >= MAX_ROLES:
        raise coded(
            PlanningError(_("Ein Tag hat höchstens {max} Dienste.").format(max=MAX_ROLES), "kind"),
            "limit_reached",
        )
    row = PlanningShiftRole(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        day_id=day.id,
        area_id=area.id if area else None,
        kind=values.kind,
        person_id=values.person_id,
        membership_id=values.membership_id,
        role=role,
    )
    db.add(row)
    db.flush()
    return row


def delete_role(db: Session, role: PlanningShiftRole) -> None:
    """Deletes a role of a day.

    :param db: Database session, the caller commits.
    :param role: The role, loaded with ``role_in_group``.
    """
    db.delete(role)
    db.flush()


# --- The plan as pages and the API show it ----------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """An assignment with the name to show.

    :param assignment: The assignment.
    :param name: Name of the person, the placeholder or ``DELETED``.
    :param own_time: Own time of the person, ``None`` for the whole shift.
    :param membership_id: Member the person of the card index is linked to.
    """

    assignment: PlanningShiftAssignment
    name: str
    own_time: str | None = None
    membership_id: uuid.UUID | None = None

    @property
    def kind(self) -> str:
        """Tells what fills the place.

        :return: ``person``, ``placeholder`` or ``deleted``.
        """
        if self.assignment.placeholder is not None:
            return "placeholder"
        return "person" if self.assignment.person_id is not None else "deleted"


@dataclass(frozen=True)
class Figures:
    """Places of shifts counted.

    :param needed: Helpers needed.
    :param firm: Places filled by people for sure (also people deleted since).
    :param tentative: Places filled "vorläufig".
    :param placeholders: Places filled by placeholders of a group.
    :param open: Places nobody fills yet.
    :param over: People more than needed.
    :param shifts: Number of shifts.
    """

    needed: int = 0
    firm: int = 0
    tentative: int = 0
    placeholders: int = 0
    open: int = 0
    over: int = 0
    shifts: int = 0

    @property
    def filled(self) -> int:
        """Counts every place filled, sure, tentative or by a placeholder.

        :return: The sum.
        """
        return self.firm + self.tentative + self.placeholders

    def __add__(self, other: "Figures") -> "Figures":
        """Adds two counts.

        :param other: The other count.
        :return: The sum of every field.
        """
        return Figures(
            self.needed + other.needed,
            self.firm + other.firm,
            self.tentative + other.tentative,
            self.placeholders + other.placeholders,
            self.open + other.open,
            self.over + other.over,
            self.shifts + other.shifts,
        )


def figures_of(shift: PlanningShift, entries: Sequence[Entry]) -> Figures:
    """Counts the places of one shift.

    :param shift: The shift.
    :param entries: Its assignments.
    :return: The figures.
    """
    firm = sum(
        1 for each in entries if each.kind != "placeholder" and not each.assignment.tentative
    )
    tentative = sum(
        1 for each in entries if each.kind != "placeholder" and each.assignment.tentative
    )
    placeholders = sum(each.assignment.places for each in entries if each.kind == "placeholder")
    taken = firm + tentative + placeholders
    return Figures(
        needed=shift.needed,
        firm=firm,
        tentative=tentative,
        placeholders=placeholders,
        open=max(shift.needed - taken, 0),
        over=max(taken - shift.needed, 0),
        shifts=1,
    )


@dataclass(frozen=True)
class RoleEntry:
    """A role of a day with the name to show.

    :param role: The role.
    :param name: Name of the person or member, ``None`` while only a function is named,
        ``DELETED`` for a person deleted since or a member who left.
    :param member: Membership behind the duty: the member named, or the one the person of the
        card index is linked to; joins both in the person view.
    """

    role: PlanningShiftRole
    name: str | None
    member: uuid.UUID | None = None

    @property
    def text(self) -> str:
        """Writes name and function, e.g. "Mia Muster (Thekenchef)".

        :return: The text.
        """
        if self.name and self.role.role:
            return f"{self.name} ({self.role.role})"
        if self.name:
            return self.name
        if self.role.role:
            return _("{role} (offen)").format(role=self.role.role)
        # Neither person, member nor function: the person was deleted or the member left
        return _(DELETED)


@dataclass(frozen=True)
class ShiftView:
    """A shift with its entries and figures.

    :param shift: The shift.
    :param entries: Its assignments with names.
    :param figures: Its counted places.
    """

    shift: PlanningShift
    entries: list[Entry]
    figures: Figures

    @property
    def time_text(self) -> str:
        """Writes the time of the shift.

        :return: E.g. "16:30–21:00".
        """
        return shift_text(self.shift)


@dataclass(frozen=True)
class Slot:
    """A row of the grid of a day: shifts starting and ending at the same time."""

    starts_at: time
    ends_at: time | None
    until_close: bool

    @property
    def text(self) -> str:
        """Writes the time of the row.

        :return: E.g. "21:00–Schluss".
        """
        return slot_text(self.starts_at, self.ends_at, self.until_close)

    @property
    def key(self) -> str:
        """Gives a stable key of the row for anchors.

        :return: E.g. "1630-2100".
        """
        end = (
            "schluss" if self.until_close or self.ends_at is None else self.ends_at.strftime("%H%M")
        )
        return f"{self.starts_at.strftime('%H%M')}-{end}"


@dataclass
class DayGrid:
    """The grid of one day: columns are areas, rows are shift blocks.

    :param day: The day.
    :param areas: Areas with shifts on the day, in their order.
    :param rows: Shift blocks by start, each with the shifts per area.
    :param leads: Responsible people per area.
    :param firsts: First per area, ``None`` the whole event.
    :param lasts: Last per area, ``None`` the whole event.
    :param figures: Places of the day counted.
    """

    day: PlanningShiftDay
    areas: list[PlanningShiftArea]
    rows: list[tuple[Slot, dict[uuid.UUID, list[ShiftView]]]]
    leads: dict[uuid.UUID, list[RoleEntry]] = field(default_factory=dict)
    firsts: dict[uuid.UUID | None, list[RoleEntry]] = field(default_factory=dict)
    lasts: dict[uuid.UUID | None, list[RoleEntry]] = field(default_factory=dict)
    figures: Figures = field(default_factory=Figures)

    @property
    def event_roles(self) -> list[RoleEntry]:
        """Lists first and last of the whole event on this day.

        :return: Firsts, then lasts.
        """
        return [*self.firsts.get(None, []), *self.lasts.get(None, [])]


@dataclass
class ShiftPlan:
    """Everything of the shift plan of a project, read in a few queries.

    :param project: The project.
    :param days: Days by date.
    :param areas: Areas in their order.
    :param views: Shifts with entries and figures, by start.
    :param roles: Roles of the days with names.
    """

    project: PlanningProject
    days: list[PlanningShiftDay]
    areas: list[PlanningShiftArea]
    views: list[ShiftView]
    roles: list[RoleEntry]

    @property
    def figures(self) -> Figures:
        """Counts the places of the whole plan.

        :return: The sum over all shifts.
        """
        return sum((view.figures for view in self.views), Figures())

    def view(self, shift_id: uuid.UUID) -> ShiftView | None:
        """Finds one shift of the plan.

        :param shift_id: Id of the shift.
        :return: The shift, ``None`` when it is not part of the plan.
        """
        return next((each for each in self.views if each.shift.id == shift_id), None)

    def day_of(self, day: date | None) -> PlanningShiftDay | None:
        """Finds the day of a date, else the first day of the plan.

        :param day: The date asked for, ``None`` for the first day not past (or the last one).
        :return: The day, ``None`` without days.
        """
        if not self.days:
            return None
        if day is not None:
            found = next((each for each in self.days if each.day == day), None)
            if found is not None:
                return found
        now = today()
        return next((each for each in self.days if each.day >= now), self.days[-1])

    def grid(self, day: PlanningShiftDay) -> DayGrid:
        """Builds the grid of one day.

        :param day: A day of the plan.
        :return: The grid.
        """
        views = [each for each in self.views if each.shift.day_id == day.id]
        used = {each.shift.area_id for each in views}
        roles = [each for each in self.roles if each.role.day_id == day.id]
        used |= {each.role.area_id for each in roles if each.role.area_id is not None}
        rows: dict[Slot, dict[uuid.UUID, list[ShiftView]]] = {}
        for view in sorted(views, key=lambda each: shift_span(each.shift)[0]):
            slot = Slot(view.shift.starts_at, view.shift.ends_at, view.shift.until_close)
            rows.setdefault(slot, defaultdict(list))[view.shift.area_id].append(view)
        ordered = sorted(
            rows.items(),
            key=lambda item: (
                minutes(item[0].starts_at),
                item[0].until_close,
                minutes(item[0].ends_at) if item[0].ends_at else 0,
            ),
        )
        grid = DayGrid(
            day=day,
            areas=[each for each in self.areas if each.id in used],
            rows=[(slot, dict(cells)) for slot, cells in ordered],
            figures=sum((each.figures for each in views), Figures()),
        )
        for entry in roles:
            if entry.role.kind == ShiftRoleKind.LEAD and entry.role.area_id is not None:
                grid.leads.setdefault(entry.role.area_id, []).append(entry)
            elif entry.role.kind == ShiftRoleKind.FIRST:
                grid.firsts.setdefault(entry.role.area_id, []).append(entry)
            elif entry.role.kind == ShiftRoleKind.LAST:
                grid.lasts.setdefault(entry.role.area_id, []).append(entry)
        return grid


def _names(
    db: Session, group: Group, person_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, uuid.UUID | None]]:
    """Reads the names of people of the card index, members by their current display name.

    :param db: Database session.
    :param group: The group.
    :param person_ids: The people.
    :return: Name and linked membership by person.
    """
    ids = list(set(person_ids))
    if not ids:
        return {}
    found = db.scalars(
        select(PlanningPerson).where(
            PlanningPerson.id.in_(ids), PlanningPerson.group_id == group.id
        )
    )
    rows = person_rows(db, group, found)
    return {row.person.id: (row.name, row.person.membership_id) for row in rows}


def person_names(
    db: Session, group: Group, person_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, uuid.UUID | None]]:
    """Reads the names people of the card index show in the plan, for the offline sync (#451).

    Only the name, never phone, email or note, so every reader of the plan may have it.

    :param db: Database session.
    :param group: The group.
    :param person_ids: The people.
    :return: Name and linked membership by person; a person of another group is missing.
    """
    return _names(db, group, person_ids)


def _entries(
    db: Session, group: Group, shifts: Sequence[PlanningShift]
) -> dict[uuid.UUID, list[Entry]]:
    """Builds the entries of shifts with names.

    :param db: Database session.
    :param group: The group.
    :param shifts: The shifts.
    :return: Entries by shift: people by name, then placeholders, then people deleted since.
    """
    by_id = {shift.id: shift for shift in shifts}
    rows = assignments(db, by_id)
    names = _names(db, group, (row.person_id for row in rows if row.person_id))
    result: dict[uuid.UUID, list[Entry]] = {shift_id: [] for shift_id in by_id}
    for row in rows:
        if row.placeholder is not None:
            name, membership = row.placeholder, None
        elif row.person_id is not None and row.person_id in names:
            name, membership = names[row.person_id]
        else:
            name, membership = _(DELETED), None
        result[row.shift_id].append(
            Entry(row, name, own_text(by_id[row.shift_id], row), membership)
        )
    order = {"person": 0, "placeholder": 1, "deleted": 2}
    for entries in result.values():
        entries.sort(key=lambda each: (order[each.kind], each.name.casefold()))
    return result


def role_entries(db: Session, group: Group, roles: Sequence[PlanningShiftRole]) -> list[RoleEntry]:
    """Adds the names to roles of days.

    :param db: Database session.
    :param group: The group.
    :param roles: The roles.
    :return: The roles with names, in the same order.
    """
    names = _names(db, group, (each.person_id for each in roles if each.person_id))
    members = member_names(db, group) if any(each.membership_id for each in roles) else {}
    result = []
    for role in roles:
        member = role.membership_id
        if role.person_id is not None:
            name, member = names.get(role.person_id, (_(DELETED), None))
        elif role.membership_id is not None:
            name = members.get(role.membership_id, _(DELETED))
        else:
            name = None
        result.append(RoleEntry(role, name, member))
    return result


def shift_plan(db: Session, group: Group, project: PlanningProject) -> ShiftPlan:
    """Reads the whole shift plan of a project.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :return: Days, areas, shifts with entries and figures, roles with names.
    """
    shifts = project_shifts(db, project)
    entries = _entries(db, group, shifts)
    roles = list(
        db.scalars(
            select(PlanningShiftRole)
            .where(PlanningShiftRole.project_id == project.id)
            .order_by(PlanningShiftRole.kind, PlanningShiftRole.created_at, PlanningShiftRole.id)
        )
    )
    return ShiftPlan(
        project=project,
        days=days(db, project),
        areas=areas(db, project),
        views=[
            ShiftView(shift, entries[shift.id], figures_of(shift, entries[shift.id]))
            for shift in shifts
        ],
        roles=role_entries(db, group, roles),
    )


def shift_view(db: Session, group: Group, shift: PlanningShift) -> ShiftView:
    """Reads one shift with its entries, for the cell sent back after a change.

    :param db: Database session.
    :param group: Group of the request.
    :param shift: The shift.
    :return: The shift with entries and figures.
    """
    entries = _entries(db, group, [shift])[shift.id]
    return ShiftView(shift, entries, figures_of(shift, entries))


@dataclass(frozen=True)
class Summary:
    """Places of a plan counted, for the project page and the API.

    :param total: The whole plan.
    :param by_day: Each day with its figures, by date.
    :param by_area: Each area with its figures, in its order.
    """

    total: Figures
    by_day: list[tuple[PlanningShiftDay, Figures]]
    by_area: list[tuple[PlanningShiftArea, Figures]]


def summary_of(plan: ShiftPlan) -> Summary:
    """Counts needed, filled and open places of a plan in total, per day and per area.

    :param plan: The plan.
    :return: The figures; days and areas without shifts count zero.
    """
    by_day: dict[uuid.UUID, Figures] = defaultdict(Figures)
    by_area: dict[uuid.UUID, Figures] = defaultdict(Figures)
    for view in plan.views:
        by_day[view.shift.day_id] = by_day[view.shift.day_id] + view.figures
        by_area[view.shift.area_id] = by_area[view.shift.area_id] + view.figures
    return Summary(
        total=plan.figures,
        by_day=[(day, by_day.get(day.id, Figures())) for day in plan.days],
        by_area=[(area, by_area.get(area.id, Figures())) for area in plan.areas],
    )


def shift_summary(db: Session, group: Group, project: PlanningProject) -> Summary | None:
    """Counts the places of a project's plan for its page.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: The figures, ``None`` while the project has neither days nor areas.
    """
    plan = shift_plan(db, group, project)
    if not plan.days and not plan.areas:
        return None
    return summary_of(plan)


# --- People and overlaps ------------------------------------------------------------------------


@dataclass(frozen=True)
class Duty:
    """A shift or duty of one person, for the person view and "Meine Aufgaben".

    :param day: The day of the plan.
    :param area: The area, ``None`` for a duty of the whole event.
    :param shift: The shift, ``None`` for a role of the day.
    :param assignment: The assignment, ``None`` for a role.
    :param role: The role of the day, ``None`` for a shift.
    :param starts: Start as wall-clock time, ``None`` for a role.
    :param ends: End as wall-clock time ("bis Schluss" until ``CLOSING``), ``None`` for a role.
    :param project_name: Name of the project, only in a warning about a shift of another one.
    """

    day: PlanningShiftDay
    area: PlanningShiftArea | None
    shift: PlanningShift | None = None
    assignment: PlanningShiftAssignment | None = None
    role: PlanningShiftRole | None = None
    starts: datetime | None = None
    ends: datetime | None = None
    project_name: str | None = None

    @property
    def time_text(self) -> str:
        """Writes the time of the duty.

        :return: The own time or the shift's; empty for a role of the day.
        """
        if self.shift is None:
            return ""
        if self.assignment is not None:
            own = own_text(self.shift, self.assignment)
            if own:
                return own
        return shift_text(self.shift)

    @property
    def title(self) -> str:
        """Names the duty, e.g. "Kasse" or "Erster (ganze Veranstaltung)".

        :return: The text.
        """
        if self.role is not None:
            kind = str(ROLE_KIND_LABELS[self.role.kind])
            return f"{kind}: {self.area.name if self.area else _('ganze Veranstaltung')}"
        name = self.area.name if self.area else ""
        if self.shift is not None and self.shift.label:
            return f"{name} · {self.shift.label}"
        return name


def overlapping(duties: Sequence[Duty]) -> set[int]:
    """Finds the shifts of one person that overlap.

    :param duties: The duties of the person.
    :return: Positions of the duties that overlap with another one.
    """
    found: set[int] = set()
    timed = [(index, each) for index, each in enumerate(duties) if each.starts and each.ends]
    for position, (index, first) in enumerate(timed):
        for other, second in timed[position + 1 :]:
            if first.starts < second.ends and second.starts < first.ends:  # type: ignore[operator]
                found.update((index, other))
    return found


@dataclass(frozen=True)
class PersonDuties:
    """The shifts and duties of one person in a project.

    :param name: Name of the person.
    :param person_id: Person of the card index, ``None`` for a member named only as duty.
    :param duties: Shifts and duties by day and time.
    :param overlaps: Positions of the duties that overlap with another one.
    """

    name: str
    person_id: uuid.UUID | None
    duties: list[Duty]
    overlaps: set[int]

    @property
    def shift_count(self) -> int:
        """Counts the shifts of the person, not the roles.

        :return: The number.
        """
        return sum(1 for each in self.duties if each.shift is not None)


def _duty_key(duty: Duty) -> tuple[date, int, datetime]:
    """Sorts duties by day, roles of the day first, then by start.

    :param duty: The duty.
    :return: The key.
    """
    return (
        duty.day.day,
        0 if duty.shift is None else 1,
        duty.starts or datetime.combine(duty.day.day, time()),
    )


def _shift_duty(
    shift: PlanningShift,
    assignment: PlanningShiftAssignment,
    day: PlanningShiftDay,
    area: PlanningShiftArea | None,
) -> Duty:
    """Builds the duty of an assignment with its wall-clock times.

    :param shift: The shift.
    :param assignment: The assignment.
    :param day: Day of the shift.
    :param area: Area of the shift.
    :return: The duty.
    """
    starts, ends = interval(day.day, *own_span(shift, assignment))
    return Duty(day, area, shift, assignment, None, starts, ends)


def people_duties(plan: ShiftPlan) -> list[PersonDuties]:
    """Lists every person of a plan with their shifts and duties and the overlaps.

    Placeholders and people deleted since are left out, they have nobody to warn.

    :param plan: The plan.
    :return: The people by name.
    """
    day_by_id = {day.id: day for day in plan.days}
    area_by_id = {area.id: area for area in plan.areas}
    found: dict[tuple[str, uuid.UUID | str], tuple[str, uuid.UUID | None, list[Duty]]] = {}
    for view in plan.views:
        day = day_by_id[view.shift.day_id]
        for entry in view.entries:
            if entry.kind != "person":
                continue
            # A person linked to a member is the same as that member named in a duty
            key = (
                ("member", entry.membership_id)
                if entry.membership_id
                else ("person", entry.assignment.person_id)
            )  # type: ignore[assignment]
            found.setdefault(key, (entry.name, entry.assignment.person_id, []))[2].append(
                _shift_duty(view.shift, entry.assignment, day, area_by_id.get(view.shift.area_id))
            )
    for entry in plan.roles:
        role = entry.role
        if not entry.name or entry.name == _(DELETED):
            continue
        key = ("member", entry.member) if entry.member else ("person", role.person_id)  # type: ignore[assignment]
        found.setdefault(key, (entry.name, role.person_id, []))[2].append(
            Duty(
                day_by_id[role.day_id],
                area_by_id.get(role.area_id) if role.area_id else None,
                role=role,
            )
        )
    result = []
    for name, person_id, duties in found.values():
        duties.sort(key=_duty_key)
        result.append(PersonDuties(name, person_id, duties, overlapping(duties)))
    return sorted(result, key=lambda each: each.name.casefold())


def overlaps_of(plan: ShiftPlan, person_id: uuid.UUID, shift_id: uuid.UUID) -> list[Duty]:
    """Lists the other shifts of a person that overlap with one shift, for the warning.

    :param plan: The plan.
    :param person_id: The person.
    :param shift_id: The shift the person was just put into.
    :return: The overlapping shifts; empty when there are none.
    """
    for person in people_duties(plan):
        if person.person_id != person_id:
            continue
        mine = [
            index
            for index, each in enumerate(person.duties)
            if each.shift is not None and each.shift.id == shift_id
        ]
        if not mine or mine[0] not in person.overlaps:
            return []
        own = person.duties[mine[0]]
        return [
            each
            for index, each in enumerate(person.duties)
            if index in person.overlaps
            and index != mine[0]
            and each.starts < own.ends  # type: ignore[operator]
            and own.starts < each.ends  # type: ignore[operator]
        ]
    return []


def _other_shifts(
    db: Session, project: PlanningProject, person_ids: Collection[uuid.UUID], on: Iterable[date]
) -> dict[uuid.UUID, list[Duty]]:
    """Reads the shifts of people in the other open projects of the group around some days.

    One query, no matter how many people. The rights of the module hold for every project of the
    group, so whoever sees this plan may read the names of the others too (``access.READ``,
    checked for every route of the module). Other groups are never looked at.

    :param db: Database session.
    :param project: The project left out, its group is the one looked at.
    :param person_ids: People of the card index.
    :param on: Days of interest; the day before and after each are read as well.
    :return: By person the shifts by start, each with the name of its project; people without one
        are missing.
    """
    days = set()
    for day in on:
        days.add(day)
        # A night shift reaches into the next day; a mistyped year may be at the end of the calendar
        if day > date.min:
            days.add(day - timedelta(days=1))
        if day < date.max:
            days.add(day + timedelta(days=1))
    if not person_ids or not days:
        return {}
    found = db.execute(
        select(
            PlanningShiftAssignment,
            PlanningShift,
            PlanningShiftDay,
            PlanningShiftArea,
            PlanningProject.name,
        )
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .join(PlanningShiftArea, PlanningShiftArea.id == PlanningShift.area_id)
        .join(PlanningProject, PlanningProject.id == PlanningShift.project_id)
        .where(
            PlanningShiftAssignment.group_id == project.group_id,
            PlanningShiftAssignment.person_id.in_(person_ids),
            PlanningProject.id != project.id,
            PlanningProject.status.not_in(CLOSED_STATUSES),
            PlanningShiftDay.day.in_(days),
        )
    ).all()
    others: dict[uuid.UUID, list[Duty]] = {}
    for assignment, shift, day, area, name in found:
        others.setdefault(assignment.person_id, []).append(
            replace(_shift_duty(shift, assignment, day, area), project_name=name)
        )
    for duties in others.values():
        duties.sort(key=_duty_key)
    return others


def shifts_elsewhere(
    db: Session, project: PlanningProject, person_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[Duty]]:
    """Lists the shifts of people in other open projects on the days of a plan (#1257).

    For the look ahead before somebody is assigned: ``overlaps_elsewhere`` only knows the people
    who are in the plan already.

    :param db: Database session.
    :param project: Project of the plan.
    :param person_ids: People of the card index, in the plan or not.
    :return: As ``_other_shifts``; people of another group are missing like those without a shift.
    """
    days = db.scalars(select(PlanningShiftDay.day).where(PlanningShiftDay.project_id == project.id))
    return _other_shifts(db, project, person_ids, days)


def overlaps_elsewhere(
    db: Session, project: PlanningProject, rows: Sequence[PersonDuties]
) -> dict[uuid.UUID, list[Duty]]:
    """Finds the shifts people of a plan have in other open projects at the same time (#1058).

    The page that assigns and the person view of page and API ask here, the assistant through the
    API (#1182). One query, no matter how many people (``_other_shifts``).

    :param db: Database session.
    :param project: Project of the plan.
    :param rows: People of the plan with their shifts (``people_duties``).
    :return: By assignment the overlapping shifts by start, each with the name of its project;
        without an entry when there are none.
    """
    # Members named only in a duty and duties of a day have no times and so no overlap
    own = [
        (duty.assignment, duty)
        for row in rows
        for duty in row.duties
        if duty.assignment is not None and duty.assignment.person_id is not None
    ]
    others = _other_shifts(
        db,
        project,
        {place.person_id for place, _duty in own if place.person_id is not None},
        {duty.day.day for _place, duty in own},
    )
    result = {}
    for place, duty in own:
        same_time = [
            each
            for each in others.get(place.person_id, [])  # type: ignore[arg-type]
            if each.starts < duty.ends and duty.starts < each.ends  # type: ignore[operator]
        ]
        if same_time:
            result[place.id] = same_time
    return result


@dataclass(frozen=True)
class PlanPeople:
    """What the person view shows, on the page and in the API.

    :param rows: The people by name.
    :param elsewhere: Shifts in other projects at the same time by assignment.
    """

    rows: list[PersonDuties]
    elsewhere: dict[uuid.UUID, list[Duty]]

    def others(self, duty: Duty) -> list[Duty]:
        """Gives the shifts of other projects that overlap with one of the plan.

        :param duty: A shift or duty of ``rows``.
        :return: The shifts, empty for none and for a duty of a day.
        """
        return self.elsewhere.get(duty.assignment.id, []) if duty.assignment is not None else []

    def warned(self, row: PersonDuties) -> bool:
        """Tells whether a person has an overlap, in this plan or with another project.

        :param row: The person.
        :return: Whether the view warns.
        """
        return bool(row.overlaps) or any(self.others(duty) for duty in row.duties)


def plan_people(
    db: Session, group: Group, project: PlanningProject, only_overlaps: bool = False
) -> PlanPeople:
    """Lists the people of a plan with every overlap, also with other projects (#1182).

    :param db: Database session.
    :param group: Group of the project.
    :param project: The project.
    :param only_overlaps: Only people with an overlap.
    :return: The people.
    """
    rows = people_duties(shift_plan(db, group, project))
    found = PlanPeople(rows, overlaps_elsewhere(db, project, rows))
    if only_overlaps:
        return replace(found, rows=[row for row in rows if found.warned(row)])
    return found


def shift_counts(
    db: Session, project_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], int]:
    """Counts the shifts each person of the card index is assigned to per project (#542).

    :param db: Database session.
    :param project_ids: The projects.
    :return: Number by project and person; people without a shift are missing.
    """
    if not project_ids:
        return {}
    rows = db.execute(
        select(PlanningShift.project_id, PlanningShiftAssignment.person_id, func.count())
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .where(
            PlanningShift.project_id.in_(list(project_ids)),
            PlanningShiftAssignment.person_id.is_not(None),
        )
        .group_by(PlanningShift.project_id, PlanningShiftAssignment.person_id)
    ).all()
    return {(row[0], row[1]): int(row[2]) for row in rows}


def assigned_people(db: Session, project: PlanningProject) -> set[uuid.UUID]:
    """Lists the people of the card index with at least one shift in a project.

    :param db: Database session.
    :param project: The project.
    :return: Ids of the people.
    """
    return {person_id for _, person_id in shift_counts(db, [project.id])}


def person_choices(
    db: Session, group: Group, project: PlanningProject
) -> list[tuple[uuid.UUID, str, int]]:
    """Lists the active people of the card index to put into a shift, only with their names.

    :param db: Database session.
    :param group: The group.
    :param project: The project; the number of shifts each person already has there is added.
    :return: Id, name and shifts in the project, by name.
    """
    counts = shift_counts(db, [project.id])
    return [
        (row.person.id, row.name, counts.get((project.id, row.person.id), 0))
        for row in people(db, group, details=False)
    ]


# --- "Meine Aufgaben" (#444) -------------------------------------------------------------------


@dataclass(frozen=True)
class MyDuty:
    """A shift or duty of the member asking, with its project.

    :param project: The project.
    :param duty: The shift or role.
    :param overlaps: Whether it overlaps with another shift of the list, also of another project.
    """

    project: PlanningProject
    duty: Duty
    overlaps: bool = False


def my_duties(db: Session, ctx: GroupContext, back: timedelta = timedelta(0)) -> list[MyDuty]:
    """Lists the shifts and duties of the member asking in projects that are not over.

    A shift counts when the member's own entry of the card index is assigned; a role when it
    names the member or their entry. Past days are left out, but a shift that began yesterday
    counts until its end (#1054).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param back: How far to look back, e.g. for the calendar; then duties of finished projects
        count as well.
    :return: The duties by day and time; empty without membership.
    """
    if not ctx.is_member:
        return []
    group = ctx.group
    me = ctx.membership.id
    people_ids = set(
        db.scalars(
            select(PlanningPerson.id).where(
                PlanningPerson.group_id == group.id, PlanningPerson.membership_id == me
            )
        )
    )
    since = today() - back
    # Wall-clock time without a zone, like the times of the shifts
    moment = now().replace(tzinfo=None)
    hidden = [each for each in CLOSED_STATUSES if not back or each != ProjectStatus.DONE]
    open_projects = select(PlanningProject.id).where(
        PlanningProject.group_id == group.id, PlanningProject.status.not_in(hidden)
    )
    result: list[MyDuty] = []
    if people_ids:
        rows = db.execute(
            select(
                PlanningShiftAssignment,
                PlanningShift,
                PlanningShiftDay,
                PlanningShiftArea,
                PlanningProject,
            )
            .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
            .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
            .join(PlanningProject, PlanningProject.id == PlanningShift.project_id)
            .outerjoin(PlanningShiftArea, PlanningShiftArea.id == PlanningShift.area_id)
            .where(
                PlanningShiftAssignment.group_id == group.id,
                PlanningShiftAssignment.person_id.in_(people_ids),
                PlanningShift.project_id.in_(open_projects),
                # The night before too, filtered below
                PlanningShiftDay.day >= since - timedelta(days=1),
            )
        ).all()
        for assignment, shift, day, area, project in rows:
            duty = _shift_duty(shift, assignment, day, area)
            if day.day < since and (back or duty.ends <= moment):  # type: ignore[operator]
                continue
            result.append(MyDuty(project, duty))
    condition = PlanningShiftRole.membership_id == me
    if people_ids:
        condition = condition | PlanningShiftRole.person_id.in_(people_ids)
    roles = db.execute(
        select(PlanningShiftRole, PlanningShiftDay, PlanningShiftArea, PlanningProject)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShiftRole.day_id)
        .join(PlanningProject, PlanningProject.id == PlanningShiftRole.project_id)
        .outerjoin(PlanningShiftArea, PlanningShiftArea.id == PlanningShiftRole.area_id)
        .where(
            PlanningShiftRole.group_id == group.id,
            condition,
            PlanningShiftRole.project_id.in_(open_projects),
            PlanningShiftDay.day >= since,
        )
    ).all()
    for role, day, area, project in roles:
        result.append(MyDuty(project, Duty(day, area, role=role)))
    result.sort(key=lambda each: (_duty_key(each.duty), each.project.name))
    double = overlapping([each.duty for each in result])
    return [replace(each, overlaps=index in double) for index, each in enumerate(result)]


# --- Copies and templates (#448) ----------------------------------------------------------------

# Key of the shift plan among the parts of a copy (``blueprint.COPY_PARTS``)
SHIFTS_PART_KEY = "shifts"


def _read_part(db: Session, project: PlanningProject, anchor: date | None) -> dict[str, Any]:
    """Reads days, areas, shifts and responsible people of a project relative to its anchor day.

    :param db: Database session.
    :param project: The project.
    :param anchor: Anchor day of the project, ``None`` without one.
    :return: JSON data; responsible people keep person and member for a copy, ``_check_part``
        drops them for templates. Empty when the project has no shift plan.
    :raises PlanningError: when the plan has days but the project no anchor day.
    """
    plan_days = days(db, project)
    plan_areas = areas(db, project)
    if not plan_days and not plan_areas:
        return {}
    shifts = project_shifts(db, project)
    leads = db.scalars(
        select(PlanningShiftRole).where(
            PlanningShiftRole.project_id == project.id,
            PlanningShiftRole.kind == ShiftRoleKind.LEAD,
        )
    )
    return {
        "days": [
            {
                "key": str(day.id),
                "offset": offset_of(day.day, anchor),
                "kind": day.kind.value,
                "title": day.title,
            }
            for day in plan_days
        ],
        "areas": [
            {
                "key": str(area.id),
                "name": area.name,
                "color": area.color,
                "location": area.location,
                "hint": area.hint,
            }
            for area in plan_areas
        ],
        "shifts": [
            {
                "area": str(shift.area_id),
                "day": str(shift.day_id),
                "starts": shift.starts_at.strftime("%H:%M"),
                "ends": shift.ends_at.strftime("%H:%M") if shift.ends_at else None,
                "until_close": shift.until_close,
                "needed": shift.needed,
                "label": shift.label,
            }
            for shift in shifts
        ],
        "leads": [
            {
                "area": str(lead.area_id),
                "day": str(lead.day_id),
                "role": lead.role,
                "person": str(lead.person_id) if lead.person_id else None,
                "membership": str(lead.membership_id) if lead.membership_id else None,
            }
            for lead in leads
        ],
    }


def _parse_time(value: Any, path: str) -> time | None:
    """Reads a time "HH:MM" of the data of a template.

    :param value: The value.
    :param path: Where it stands, for the message.
    :return: The time, ``None`` for none.
    :raises PlanningError: for anything else or a time off the quarter-hour grid.
    """
    if value is None or value == "":
        return None
    try:
        parsed = time.fromisoformat(str(value))
    except ValueError:
        raise PlanningError(
            _("„{value}“ ist keine Uhrzeit (HH:MM).").format(value=value), path
        ) from None
    return check_time(parsed, path)


def _part_text(value: Any, path: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Reads a text of the data of a template.

    :param value: The value.
    :param path: Where it stands, for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: for something else than a text, or one that is too long.
    """
    if value is not None and not isinstance(value, str):
        raise PlanningError(_("{label} muss ein Text sein.").format(label=label), path)
    return _text(value, path, label, limit)


def _named(value: Any, keys: set[str]) -> bool:
    """Tells whether an entry of a template names one of its days or areas.

    :param value: Key in the entry.
    :param keys: Keys of the days or areas.
    :return: ``True`` when it does; ``False`` for anything that is no text.
    """
    return isinstance(value, str) and value in keys


def _check_part(data: Any) -> dict[str, Any]:
    """Checks the shift plan of a template, an import or the API and cleans it.

    People are dropped, a template names only the function of a responsible person; a
    responsible person without function is left out.

    :param data: The data.
    :return: The cleaned data, empty for an empty plan.
    :raises PlanningError: for a structure or value that breaks a rule.
    """
    if not data:
        return {}
    if not isinstance(data, dict):
        raise PlanningError(_("Der Schichtplan der Vorlage ist kein Objekt."), "extras.shifts")
    result: dict[str, list[dict[str, Any]]] = {"days": [], "areas": [], "shifts": [], "leads": []}

    def entries(name: str, limit: int) -> list[dict[str, Any]]:
        """Reads one list of the data.

        :param name: Key of the list.
        :param limit: Most entries.
        :return: The entries.
        :raises PlanningError: for something else than a list of objects or too many.
        """
        value = data.get(name) or []
        if not isinstance(value, list) or not all(isinstance(each, dict) for each in value):
            raise PlanningError(
                _("„{name}“ ist keine Liste von Objekten.").format(name=name),
                f"extras.shifts.{name}",
            )
        if len(value) > limit:
            raise PlanningError(
                _("Höchstens {limit} Einträge in „{name}“.").format(limit=limit, name=name),
                f"extras.shifts.{name}",
            )
        return value

    day_keys: set[str] = set()
    offsets: set[int] = set()
    for index, entry in enumerate(entries("days", MAX_DAYS)):
        path = f"extras.shifts.days.{index}"
        key = str(entry.get("key") or "").strip()
        offset = entry.get("offset")
        if not key or key in day_keys:
            raise PlanningError(_("Jeder Tag braucht einen eigenen Schlüssel."), path)
        if not isinstance(offset, int) or isinstance(offset, bool) or abs(offset) > MAX_OFFSET:
            raise PlanningError(_("Der Abstand eines Tages muss eine ganze Zahl sein."), path)
        if offset in offsets:
            raise PlanningError(_("Zwei Tage liegen auf demselben Abstand."), path)
        try:
            kind = ShiftDayKind(entry.get("kind") or ShiftDayKind.EVENT.value)
        except ValueError:
            raise PlanningError(_("Unbekannte Art eines Tages."), path) from None
        day_keys.add(key)
        offsets.add(offset)
        result["days"].append(
            {
                "key": key,
                "offset": offset,
                "kind": kind.value,
                "title": _part_text(entry.get("title"), path, _("Der Titel")),
            }
        )
    area_keys: set[str] = set()
    names: set[str] = set()
    for index, entry in enumerate(entries("areas", MAX_AREAS)):
        path = f"extras.shifts.areas.{index}"
        key = str(entry.get("key") or "").strip()
        name = _part_text(entry.get("name"), path, _("Der Name"))
        if not key or key in area_keys:
            raise PlanningError(_("Jeder Bereich braucht einen eigenen Schlüssel."), path)
        if name is None or name.casefold() in names:
            raise PlanningError(_("Jeder Bereich braucht einen eigenen Namen."), path)
        color = entry.get("color") or None
        if color is not None and (not isinstance(color, str) or color not in AREA_COLORS):
            raise PlanningError(_("Diese Farbe gibt es nicht."), path)
        area_keys.add(key)
        names.add(name.casefold())
        result["areas"].append(
            {
                "key": key,
                "name": name,
                "color": color,
                # Place and hint of the info sheets (#607) come along with copies and templates
                "location": _part_text(entry.get("location"), path, _("Der Ort")),
                "hint": _part_text(entry.get("hint"), path, _("Der Hinweis"), MAX_HINT),
            }
        )
    for index, entry in enumerate(entries("shifts", MAX_SHIFTS)):
        path = f"extras.shifts.shifts.{index}"
        if not _named(entry.get("area"), area_keys) or not _named(entry.get("day"), day_keys):
            raise PlanningError(_("Eine Schicht nennt einen unbekannten Bereich oder Tag."), path)
        starts = _parse_time(entry.get("starts"), path)
        until_close = bool(entry.get("until_close"))
        ends = None if until_close else _parse_time(entry.get("ends"), path)
        if starts is None or (ends is None and not until_close) or ends == starts:
            raise PlanningError(_("Eine Schicht braucht Beginn und Ende oder „bis Schluss“."), path)
        needed = entry.get("needed", 1)
        if not isinstance(needed, int) or isinstance(needed, bool) or not 1 <= needed <= MAX_NEEDED:
            raise PlanningError(
                _("Benötigte Helfer: eine Zahl von 1 bis {max}.").format(max=MAX_NEEDED), path
            )
        result["shifts"].append(
            {
                "area": entry["area"],
                "day": entry["day"],
                "starts": starts.strftime("%H:%M"),
                "ends": ends.strftime("%H:%M") if ends else None,
                "until_close": until_close,
                "needed": needed,
                "label": _part_text(entry.get("label"), path, _("Die Bezeichnung")),
            }
        )
    for index, entry in enumerate(entries("leads", MAX_ROLES * MAX_DAYS)):
        path = f"extras.shifts.leads.{index}"
        if not _named(entry.get("area"), area_keys) or not _named(entry.get("day"), day_keys):
            raise PlanningError(
                _("Ein Verantwortlicher nennt einen unbekannten Bereich oder Tag."), path
            )
        role = _part_text(entry.get("role"), path, _("Die Funktion"))
        if role is not None:
            result["leads"].append({"area": entry["area"], "day": entry["day"], "role": role})
    if not any(result.values()):
        return {}
    return result


def _uuid(value: Any) -> uuid.UUID | None:
    """Reads an id of the data of a copy.

    :param value: The value.
    :return: The id, ``None`` for anything else.
    """
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _write_part(
    db: Session,
    group: Group,
    project: PlanningProject,
    data: Any,
    anchor: Anchor,
    keep_people: bool,
) -> None:
    """Creates days, areas, shifts and responsible people in a new project.

    Responsible people come along with ``keep_people`` while they are still in the card index or
    the group; without them only their function, and a responsible person without function is
    left out.

    :param db: Database session.
    :param group: Group of the new project.
    :param project: The new project.
    :param data: Value of ``_read_part`` or ``_check_part``.
    :param anchor: Anchor day of the new project.
    :param keep_people: Whether responsible people are kept.
    """
    if not isinstance(data, dict) or not data:
        return
    day_ids: dict[str, uuid.UUID] = {}
    for entry in data.get("days") or []:
        day = PlanningShiftDay(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            day=day_of(entry["offset"], anchor, entry.get("title") or _("Schichtplan")),
            kind=ShiftDayKind(entry.get("kind") or ShiftDayKind.EVENT.value),
            title=entry.get("title"),
        )
        db.add(day)
        day_ids[str(entry["key"])] = day.id
    area_ids: dict[str, uuid.UUID] = {}
    for position, entry in enumerate(data.get("areas") or []):
        area = PlanningShiftArea(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            name=entry["name"],
            position=position,
            color=entry.get("color"),
            location=entry.get("location"),
            hint=entry.get("hint"),
        )
        db.add(area)
        area_ids[str(entry["key"])] = area.id
    db.flush()
    for entry in data.get("shifts") or []:
        until_close = bool(entry.get("until_close"))
        db.add(
            PlanningShift(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                area_id=area_ids[str(entry["area"])],
                day_id=day_ids[str(entry["day"])],
                starts_at=time.fromisoformat(entry["starts"]),
                ends_at=None if until_close else time.fromisoformat(entry["ends"]),
                until_close=until_close,
                needed=entry.get("needed") or 1,
                label=entry.get("label"),
                version=0,
            )
        )
    members = member_names(db, group) if keep_people else {}
    for entry in data.get("leads") or []:
        person_id = _uuid(entry.get("person")) if keep_people else None
        if person_id is not None:
            person = db.get(PlanningPerson, person_id)
            if person is None or person.group_id != group.id:
                person_id = None
        membership_id = _uuid(entry.get("membership")) if keep_people else None
        if membership_id is not None and membership_id not in members:
            membership_id = None
        if person_id is None and membership_id is None and not entry.get("role"):
            continue
        db.add(
            PlanningShiftRole(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                day_id=day_ids[str(entry["day"])],
                area_id=area_ids[str(entry["area"])],
                kind=ShiftRoleKind.LEAD,
                person_id=person_id,
                membership_id=membership_id,
                role=entry.get("role"),
            )
        )
    db.flush()


def _shift_part(db: Session, project: PlanningProject, days_moved: int) -> None:
    """Moves the days of the shift plan when the whole project is shifted (#448).

    Each day is written on its own, the latest first when moving later, so no two days of the
    plan ever share a date on the way.

    :param db: Database session.
    :param project: The project.
    :param days_moved: Days to move by, negative moves earlier.
    :raises PlanningError: see ``add_days``.
    """
    rows = days(db, project)
    if days_moved > 0:
        rows.reverse()
    for row in rows:
        row.day = add_days(row.day, days_moved)
        db.flush()


SHIFTS_PART = CopyPart(
    key=SHIFTS_PART_KEY,
    read_project=_read_part,
    write_project=_write_part,
    check=_check_part,
    shift=_shift_part,
)
if all(part.key != SHIFTS_PART_KEY for part in COPY_PARTS):
    COPY_PARTS.append(SHIFTS_PART)


def part_summary(data: Any) -> tuple[int, int, int] | None:
    """Counts the shift plan of a template for its page.

    :param data: The share of the shift plan in ``extras``.
    :return: Days, areas and shifts, ``None`` without a shift plan.
    """
    if not isinstance(data, dict) or not data:
        return None
    return (
        len(data.get("days") or []),
        len(data.get("areas") or []),
        len(data.get("shifts") or []),
    )
