# SPDX-License-Identifier: AGPL-3.0-or-later
"""Info sheets for everybody in the shift plan of a project (#607): content, setup and prints.

Many helpers of a festival have no access to Tutti. Their info sheet tells them what they need on
an A5 note: on the front their name, the texts of the project (greeting, the plan, set-up and food,
thanks), the days of set-up and tear-down; on the back each of their duties with "Wo?", "Wann?",
"Was?" and "Wer ist dabei?", their pledges of the list to bring and whom to ask. ``info_sheet_pdf``
draws it, this module gathers what it shows.

Decisions of 08.12.2026: printed only (no email yet); four clear fields with symbols, headings in
the heading font of the group. From the issue:

- Setting up and printing for everybody need ``organisation.schichten``; a member prints their
  own sheet under "Meine Aufgaben" with ``organisation.eigene``.
- Phone numbers of the card index never appear. The only number printed is the one entered as
  contact on the setup page; it comes along when a project is copied with its people, never into
  a template (``INFO_SHEET_PART``). "Wer ist dabei?" can be switched off.
- Placeholders of a group (a friendly club) and people deleted since get no sheet; their names
  still show under "Wer ist dabei?" of the others.
- Texts start from the defaults of the group (``print_templates``), with placeholders such as
  ``{vorname}``; places and hints come from the areas of the shift plan, else the place of the
  project.
- "Seit dem letzten Druck geändert": every print stores a fingerprint of each printed sheet
  (``planning_info_sheet_prints``); a sheet whose fingerprint differs, or that was never
  printed, is marked.

Objects are loaded restricted to the group; input that breaks a rule raises ``PlanningError``.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, time
from typing import Any

from sqlalchemy import ColumnElement, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.i18n import SOURCE_LANGUAGE, _, format_day, reset_language, set_language
from tutti.models import (
    AttachmentKind,
    Group,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningInfoSheet,
    PlanningInfoSheetPrint,
    PlanningPerson,
    PlanningProject,
    PlanningShiftDay,
    ShiftDayKind,
    ShiftRoleKind,
)
from tutti.models.base import utc_now
from tutti.modules.organisation.blueprint import COPY_PARTS, Anchor, CopyPart
from tutti.modules.organisation.helpers import person_rows, split_name
from tutti.modules.organisation.print_templates import (
    INFO_SHEET,
    MAX_TEXT,
    clean_text,
    fill,
    group_texts,
)
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.modules.organisation.shifts import (
    DELETED,
    PersonDuties,
    ShiftPlan,
    ShiftView,
    minutes,
    people_duties,
    shift_plan,
)

# Texts of the front, in the order they are printed
TEXT_FIELDS = ("intro", "plan_note", "work_note", "closing")
# Most characters of the phone number of the contact
MAX_PHONE = 50
# A phone number: digits, spaces and the usual signs, nothing else
PHONE = re.compile(r"^[0-9+()/ .\-]{3,50}$")
# Formats of the picture that end up on the sheet; the same as the logo of the group
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")


@dataclass(frozen=True)
class SheetValues:
    """Texts and switches of the info sheet of a project.

    :param intro: Greeting at the top of the front.
    :param plan_note: "Zum Einteilungsplan".
    :param work_note: Set-up, tear-down and food.
    :param closing: Thanks and sender.
    :param contact_name: Whom to ask, printed under "Fragen?".
    :param contact_phone: Their phone number, the only one on the sheet.
    :param image_id: A photo of the project's documents for the front.
    :param show_setup_days: Table of the days of set-up and tear-down.
    :param show_team: "Wer ist dabei?" on each duty.
    :param show_pledges: Pledges of the list to bring.
    :param show_tentative: Duties marked "vorläufig"; without, they are left out.
    """

    intro: str | None = None
    plan_note: str | None = None
    work_note: str | None = None
    closing: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    image_id: uuid.UUID | None = None
    show_setup_days: bool = True
    show_team: bool = True
    show_pledges: bool = True
    show_tentative: bool = True


def sheet_row(db: Session, project: PlanningProject) -> PlanningInfoSheet | None:
    """Loads the stored info sheet of a project.

    :param db: Database session.
    :param project: The project, loaded restricted to the group.
    :return: The row, ``None`` while the project uses the defaults of the group.
    """
    return db.get(PlanningInfoSheet, project.id)


def reset_sheet(db: Session, project: PlanningProject) -> bool:
    """Drops the texts of a project, so it uses the default texts of the group again.

    :param db: Database session, the caller commits.
    :param project: The project, loaded restricted to the group.
    :return: ``True`` when the project had texts of its own.
    """
    row = sheet_row(db, project)
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def sheet_values(db: Session, group: Group, project: PlanningProject) -> SheetValues:
    """Reads the info sheet of a project, or the defaults of the group for a project without one.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project.
    :return: The values; a picture that may not be on the front (``_front_photo``) is left out.
    """
    row = sheet_row(db, project)
    if row is None:
        return SheetValues(**group_texts(db, group, INFO_SHEET))
    return SheetValues(
        intro=row.intro,
        plan_note=row.plan_note,
        work_note=row.work_note,
        closing=row.closing,
        contact_name=row.contact_name,
        contact_phone=row.contact_phone,
        image_id=image.id if (image := _chosen_image(db, project, row.image_id)) else None,
        show_setup_days=row.show_setup_days,
        show_team=row.show_team,
        show_pledges=row.show_pledges,
        show_tentative=row.show_tentative,
    )


def _front_photo(project: PlanningProject) -> tuple[ColumnElement[bool], ...]:
    """Narrows documents to the photos of a project everybody in the shift plan may see.

    Photos of a feedback entry are for its author and the team, those of a cash register for the
    treasurers (#1051): on a sheet they would reach every helper.

    :param project: The project.
    :return: Conditions for ``where``.
    """
    return (
        PlanningAttachment.project_id == project.id,
        PlanningAttachment.kind == AttachmentKind.PHOTO,
        PlanningAttachment.feedback_id.is_(None),
        PlanningAttachment.cash_register_id.is_(None),
    )


def _chosen_image(
    db: Session, project: PlanningProject, image_id: uuid.UUID | None
) -> PlanningAttachment | None:
    """Loads the stored picture of a sheet, if it may be on the front.

    :param db: Database session.
    :param project: The project.
    :param image_id: Stored id of the photo.
    :return: The photo, ``None`` without one or for one that is not for everybody.
    """
    if image_id is None:
        return None
    return db.scalar(
        select(PlanningAttachment).where(PlanningAttachment.id == image_id, *_front_photo(project))
    )


def image_choices(db: Session, project: PlanningProject) -> list[PlanningAttachment]:
    """Lists the photos of a project that can stand on the front.

    :param db: Database session.
    :param project: The project.
    :return: Photos as PNG, JPEG or WebP, newest first.
    """
    return list(
        db.scalars(
            select(PlanningAttachment)
            .where(
                *_front_photo(project),
                PlanningAttachment.content_type.in_(IMAGE_TYPES),
            )
            .order_by(PlanningAttachment.created_at.desc(), PlanningAttachment.id.desc())
        )
    )


def _one_line(value: str | None, field_name: str, limit: int) -> str | None:
    """Trims a text to one line and checks its length.

    :param value: Entered text.
    :param field_name: Field for the message.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = " ".join((value or "").split())
    if len(trimmed) > limit:
        raise PlanningError(
            _("Höchstens {limit} Zeichen.").format(limit=limit),
            field_name,
        )
    return trimmed or None


def check_values(db: Session, project: PlanningProject, values: SheetValues) -> SheetValues:
    """Checks and cleans the values of an info sheet.

    :param db: Database session.
    :param project: The project.
    :param values: Entered values.
    :return: The cleaned values.
    :raises PlanningError: for a text that is too long, a phone number with letters, a phone
        number without a name or a picture that is not a photo of the project.
    """
    texts = {name: clean_text(getattr(values, name), name) for name in TEXT_FIELDS}
    contact_name = _one_line(values.contact_name, "contact_name", MAX_NAME)
    phone = _one_line(values.contact_phone, "contact_phone", MAX_PHONE)
    if phone is not None and not PHONE.match(phone):
        raise PlanningError(
            _("Die Telefonnummer darf nur Ziffern, Leerzeichen und + ( ) / . - enthalten."),
            "contact_phone",
        )
    if phone is not None and contact_name is None:
        raise PlanningError(_("Bitte auch den Namen des Ansprechpartners angeben."), "contact_name")
    if values.image_id is not None and values.image_id not in {
        each.id for each in image_choices(db, project)
    }:
        raise PlanningError(_("Dieses Bild gehört nicht zum Projekt."), "image_id")
    return replace(values, contact_name=contact_name, contact_phone=phone, **texts)


def save_sheet(
    db: Session, group: Group, project: PlanningProject, values: SheetValues
) -> PlanningInfoSheet:
    """Stores the info sheet of a project.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The row, flushed.
    :raises PlanningError: when a value breaks a rule (``check_values``).
    """
    cleaned = check_values(db, project, values)
    row = sheet_row(db, project)
    if row is None:
        row = PlanningInfoSheet(project_id=project.id, group_id=group.id)
        db.add(row)
    for name, value in asdict(cleaned).items():
        setattr(row, name, value)
    db.flush()
    return row


# --- Content of the sheets --------------------------------------------------------------------


@dataclass(frozen=True)
class SheetDuty:
    """One duty on the back of a sheet.

    :param day: The day.
    :param when: Time, e.g. "16:30–21:00"; empty for a duty of the whole day.
    :param what: Area and label, or the duty ("Verantwortlich: Kasse").
    :param where: Place of the area, else of the project; empty without one.
    :param hint: Hint of the area.
    :param team: The others of the shift, placeholders with their places.
    :param leads: Responsible people of the area that day.
    :param tentative: "vorläufig".
    :param duty: A duty of the day (responsible, first, last) rather than a shift.
    """

    day: date
    when: str
    what: str
    where: str = ""
    hint: str = ""
    team: tuple[str, ...] = ()
    leads: tuple[str, ...] = ()
    tentative: bool = False
    duty: bool = False


@dataclass(frozen=True)
class SetupDay:
    """A day of set-up or tear-down for the table on the front.

    :param day: The day.
    :param kind: Set-up or tear-down.
    :param starts: Earliest shift of the day, ``None`` without shifts.
    :param title: What happens, e.g. "Zelt aufstellen".
    """

    day: date
    kind: ShiftDayKind
    starts: time | None
    title: str


@dataclass(frozen=True)
class PersonSheet:
    """Everything the sheet of one person shows.

    :param key: ``p:<id>`` for a person of the card index, ``m:<id>`` for a member named only as
        a duty.
    :param name: Name to print.
    :param first_name: First name for ``{vorname}``, the name when there is none.
    :param sort_key: Last name, then first name.
    :param duties: Duties by day and time.
    :param pledges: Pledges of the list to bring, e.g. "1 × Kuchen (Käsekuchen)".
    :param person_id: Person of the card index, ``None`` for a member.
    :param areas: Areas of the shifts and duties, for printing by area.
    """

    key: str
    name: str
    first_name: str
    sort_key: tuple[str, str]
    duties: tuple[SheetDuty, ...]
    pledges: tuple[str, ...] = ()
    person_id: uuid.UUID | None = None
    areas: frozenset[uuid.UUID] = field(default_factory=frozenset)


@dataclass(frozen=True)
class SheetSet:
    """The sheets of a project and what they share.

    :param project: The project.
    :param values: Texts and switches.
    :param setup_days: Days of set-up and tear-down.
    :param people: One sheet per person, by last name.
    :param first_day: First day of the event for ``{datum}``.
    """

    project: PlanningProject
    values: SheetValues
    setup_days: tuple[SetupDay, ...]
    people: tuple[PersonSheet, ...]
    first_day: date | None = None

    def placeholders(self, group: Group, person: PersonSheet) -> dict[str, str]:
        """Gives the values of the placeholders for one person.

        :param group: The group.
        :param person: The person.
        :return: Value by placeholder name.
        """
        return {
            "vorname": person.first_name,
            "name": person.name,
            "fest": self.project.name,
            "verein": group.name,
            "datum": format_day(self.first_day) if self.first_day else "",
        }

    def text(self, group: Group, person: PersonSheet, name: str) -> str:
        """Gives one text of the front with its placeholders filled.

        :param group: The group.
        :param person: The person.
        :param name: One of ``TEXT_FIELDS``.
        :return: The text, empty when the section is left out.
        """
        return fill(getattr(self.values, name), self.placeholders(group, person))


def _setup_days(plan: ShiftPlan) -> tuple[SetupDay, ...]:
    """Lists the days of set-up and tear-down with their earliest shift.

    :param plan: The plan.
    :return: The days by date.
    """
    result = []
    for day in plan.days:
        if day.kind == ShiftDayKind.EVENT:
            continue
        starts = [each.shift.starts_at for each in plan.views if each.shift.day_id == day.id]
        result.append(
            SetupDay(
                day.day,
                day.kind,
                min(starts, key=minutes) if starts else None,
                day.title or "",
            )
        )
    return tuple(result)


def _team(view: ShiftView, assignment_id: uuid.UUID) -> tuple[str, ...]:
    """Names the others of a shift.

    :param view: The shift with its entries.
    :param assignment_id: The place of the person the sheet is for.
    :return: People by name, then placeholders with their places; people deleted since are left
        out.
    """
    names = []
    for entry in view.entries:
        if entry.assignment.id == assignment_id or entry.kind == "deleted":
            continue
        if entry.kind == "placeholder" and entry.assignment.places > 1:
            names.append(f"{entry.name} ({entry.assignment.places})")
        else:
            names.append(entry.name)
    return tuple(names)


def _person_sheets(
    db: Session, group: Group, plan: ShiftPlan, values: SheetValues
) -> list[PersonSheet]:
    """Builds the sheet of every person of a plan.

    :param db: Database session.
    :param group: The group.
    :param plan: The plan.
    :param values: Texts and switches (tentative duties, pledges).
    :return: The sheets by last name; people without a duty left are missing.
    """
    project = plan.project
    view_by_shift = {view.shift.id: view for view in plan.views}
    leads: dict[tuple[uuid.UUID, uuid.UUID], list[str]] = {}
    for entry in plan.roles:
        role = entry.role
        named = bool(entry.name) and entry.name != _(DELETED)
        if role.kind == ShiftRoleKind.LEAD and role.area_id is not None and named:
            leads.setdefault((role.day_id, role.area_id), []).append(entry.text)
    rows: list[PersonDuties] = people_duties(plan)
    person_ids = {row.person_id for row in rows if row.person_id is not None}
    people = {
        each.person.id: each
        for each in person_rows(
            db,
            group,
            db.scalars(
                select(PlanningPerson).where(
                    PlanningPerson.group_id == group.id, PlanningPerson.id.in_(person_ids)
                )
            ),
        )
    }
    pledges = _pledges(db, project, person_ids) if values.show_pledges else {}
    result = []
    for row in rows:
        duties = []
        areas: set[uuid.UUID] = set()
        for duty in row.duties:
            tentative = bool(duty.assignment and duty.assignment.tentative)
            if tentative and not values.show_tentative:
                continue
            area = duty.area
            if area is not None:
                areas.add(area.id)
            where = (area.location if area is not None else None) or project.location or ""
            if duty.shift is not None and duty.assignment is not None:
                view = view_by_shift[duty.shift.id]
                duties.append(
                    SheetDuty(
                        day=duty.day.day,
                        when=duty.time_text,
                        what=duty.title,
                        where=where,
                        hint=(area.hint if area is not None else None) or "",
                        team=_team(view, duty.assignment.id) if values.show_team else (),
                        leads=tuple(leads.get((duty.day.id, area.id), ())) if area else (),
                        tentative=tentative,
                    )
                )
            else:
                duties.append(
                    SheetDuty(
                        day=duty.day.day,
                        when="",
                        what=duty.title,
                        where=where,
                        hint=(area.hint if area is not None else None) or "",
                        duty=True,
                    )
                )
        if not duties:
            continue
        person_row = people.get(row.person_id) if row.person_id else None
        member = next(
            (each.role.membership_id for each in row.duties if each.role is not None),
            None,
        )
        if person_row is not None:
            key = f"p:{person_row.person.id}"
            first, last = person_row.name_parts
        else:
            key = f"m:{member}"
            first, last = split_name(row.name)
        result.append(
            PersonSheet(
                key=key,
                name=row.name,
                first_name=first or row.name,
                sort_key=(last.casefold(), (first or "").casefold()),
                duties=tuple(duties),
                pledges=tuple(pledges.get(row.person_id, ())) if row.person_id else (),
                person_id=row.person_id,
                areas=frozenset(areas),
            )
        )
    return sorted(result, key=lambda each: each.sort_key)


def _pledges(
    db: Session, project: PlanningProject, person_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Writes the pledges of the list to bring of people, e.g. "1 × Kuchen (Käsekuchen)".

    :param db: Database session.
    :param project: The project.
    :param person_ids: The people of the card index.
    :return: Lines by person, with the day of the category in front.
    """
    ids = list(person_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(PlanningBringPledge, PlanningBringCategory, PlanningShiftDay)
        .join(PlanningBringCategory, PlanningBringCategory.id == PlanningBringPledge.category_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningBringCategory.day_id)
        .where(
            PlanningBringCategory.project_id == project.id,
            PlanningBringPledge.person_id.in_(ids),
        )
        .order_by(PlanningShiftDay.day, PlanningBringCategory.position, PlanningBringCategory.name)
    ).all()
    result: dict[uuid.UUID, list[str]] = {}
    for pledge, category, day in rows:
        what = f"{pledge.quantity} × {category.name}"
        if pledge.variety:
            what += f" ({pledge.variety})"
        line = _("{what} am {day}").format(what=what, day=format_day(day.day))
        if pledge.tentative:
            line += " (" + _("vorläufig") + ")"
        result.setdefault(pledge.person_id, []).append(line)  # type: ignore[arg-type]
    return result


def sheet_image(db: Session, sheets: SheetSet) -> PlanningAttachment | None:
    """Loads the picture chosen for the front, only a public photo of the sheets' own project.

    Saving already checks the picture; this check keeps every reader safe on its own.

    :param db: Database session.
    :param sheets: The sheets of the project.
    :return: The photo, ``None`` without one.
    """
    return _chosen_image(db, sheets.project, sheets.values.image_id)


def sheet_set(db: Session, group: Group, project: PlanningProject) -> SheetSet:
    """Gathers the info sheets of every person in the shift plan of a project.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project, loaded restricted to the group.
    :return: The sheets and what they share.
    """
    plan = shift_plan(db, group, project)
    values = sheet_values(db, group, project)
    event_days = [each.day for each in plan.days if each.kind == ShiftDayKind.EVENT]
    return SheetSet(
        project=project,
        values=values,
        setup_days=_setup_days(plan) if values.show_setup_days else (),
        people=tuple(_person_sheets(db, group, plan, values)),
        first_day=project.event_starts_on or (event_days[0] if event_days else None),
    )


def choose(
    sheets: SheetSet,
    keys: Sequence[str] | None = None,
    day: date | None = None,
    area_id: uuid.UUID | None = None,
) -> list[PersonSheet]:
    """Picks the sheets to print: a selection, the people of a day or of an area.

    :param sheets: All sheets of the project.
    :param keys: Keys of ``PersonSheet`` to print, ``None`` for everybody.
    :param day: Only people with a duty on this day.
    :param area_id: Only people with a duty in this area.
    :return: The sheets by last name; each person's sheet keeps all of their duties.
    """
    wanted = set(keys) if keys is not None else None
    return [
        each
        for each in sheets.people
        if (wanted is None or each.key in wanted)
        and (day is None or any(duty.day == day for duty in each.duties))
        and (area_id is None or area_id in each.areas)
    ]


def own_sheets(
    db: Session, group: Group, sheets: SheetSet, membership_id: uuid.UUID
) -> list[PersonSheet]:
    """Finds the own sheet of a member among the sheets of a project.

    :param db: Database session.
    :param group: Group of the request.
    :param sheets: The sheets of the project.
    :param membership_id: Membership of the member asking.
    :return: The sheet, empty when the member has no duty there.
    """
    own = set(
        db.scalars(
            select(PlanningPerson.id).where(
                PlanningPerson.group_id == group.id,
                PlanningPerson.membership_id == membership_id,
            )
        )
    )
    keys = {f"p:{each}" for each in own} | {f"m:{membership_id}"}
    return [each for each in sheets.people if each.key in keys]


# --- Prints -------------------------------------------------------------------------------------


def fingerprint(sheets: SheetSet, person: PersonSheet) -> str:
    """Hashes what the sheet of a person shows, so a changed sheet can be told apart.

    :param sheets: The sheets of the project.
    :param person: The person.
    :return: Hex SHA-256.
    """
    content = {
        "values": {
            key: str(value) if value is not None else None
            for key, value in asdict(sheets.values).items()
        },
        "setup": [
            [str(each.day), each.kind.value, str(each.starts), each.title]
            for each in sheets.setup_days
        ],
        "name": person.name,
        "duties": [
            [str(each.day), each.when, each.what, each.where, each.hint, list(each.team)]
            + [list(each.leads), each.tentative, each.duty]
            for each in person.duties
        ],
        "pledges": list(person.pledges),
        "project": [sheets.project.name, sheets.project.location],
    }
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _fingerprints(db: Session, sheets: SheetSet) -> dict[str, str]:
    """Hashes every sheet of a project as it reads in the source language.

    The sheets of a request carry texts in its language (default texts, "Verantwortlich",
    pledge lines); a print in English must not mark every sheet as changed for German readers,
    so the hashes come from the same sheets built in German.

    :param db: Database session.
    :param sheets: The sheets of the project, in any language.
    :return: Hex SHA-256 by key of ``PersonSheet``.
    """
    group = db.get(Group, sheets.project.group_id)
    if group is None:
        return {}
    token = set_language(SOURCE_LANGUAGE)
    try:
        neutral = sheet_set(db, group, sheets.project)
        return {each.key: fingerprint(neutral, each) for each in neutral.people}
    finally:
        reset_language(token)


def changed_keys(db: Session, sheets: SheetSet) -> set[str]:
    """Finds the sheets that differ from their last print or were never printed.

    :param db: Database session.
    :param sheets: The sheets of the project.
    :return: Keys of ``PersonSheet``.
    """
    printed = dict(
        db.execute(
            select(PlanningInfoSheetPrint.person_key, PlanningInfoSheetPrint.fingerprint).where(
                PlanningInfoSheetPrint.project_id == sheets.project.id
            )
        ).all()
    )
    current = _fingerprints(db, sheets)
    return {each.key for each in sheets.people if printed.get(each.key) != current.get(each.key)}


def record_prints(db: Session, sheets: SheetSet, printed: Sequence[PersonSheet]) -> None:
    """Remembers what the printed sheets showed.

    :param db: Database session, the caller commits.
    :param sheets: The sheets of the project.
    :param printed: The sheets just printed.
    """
    if not printed:
        return
    current = _fingerprints(db, sheets)
    now = utc_now()
    rows = [
        {
            "id": uuid.uuid4(),
            "group_id": sheets.project.group_id,
            "project_id": sheets.project.id,
            "person_key": each.key,
            "fingerprint": current.get(each.key, ""),
            "printed_at": now,
        }
        for each in printed
    ]
    statement = insert(PlanningInfoSheetPrint).values(rows)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["project_id", "person_key"],
            set_={
                "fingerprint": statement.excluded.fingerprint,
                "printed_at": statement.excluded.printed_at,
            },
        )
    )


# --- Copies and templates (#448) ----------------------------------------------------------------

# Key of the info sheet among the parts of a copy (``blueprint.COPY_PARTS``)
INFO_SHEET_PART_KEY = "info_sheet"
_SWITCHES = ("show_setup_days", "show_team", "show_pledges", "show_tentative")


def _read_part(db: Session, project: PlanningProject, anchor: date | None) -> dict[str, Any]:
    """Reads the info sheet of a project for a copy or a template.

    :param db: Database session.
    :param project: The project.
    :param anchor: Unused, the info sheet has no days.
    :return: Texts, switches and contact; empty while the project uses the group's defaults.
        The picture stays with the project, documents are not copied.
    """
    row = sheet_row(db, project)
    if row is None:
        return {}
    data: dict[str, Any] = {name: getattr(row, name) for name in TEXT_FIELDS + _SWITCHES}
    data["contact_name"] = row.contact_name
    data["contact_phone"] = row.contact_phone
    return data


def _check_part(data: Any) -> dict[str, Any]:
    """Checks the info sheet of a template, an import or the API and cleans it.

    The contact never goes into a template: a template names no people, and the phone number
    of a person belongs to one event only.

    :param data: The data.
    :return: Texts and switches, empty for none.
    :raises PlanningError: for something else than an object or a text that is too long.
    """
    if not data:
        return {}
    if not isinstance(data, dict):
        raise PlanningError(_("Der Infozettel der Vorlage ist kein Objekt."), "extras.info_sheet")
    result: dict[str, Any] = {}
    for name in TEXT_FIELDS:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise PlanningError(
                _("„{name}“ ist kein Text.").format(name=name), f"extras.info_sheet.{name}"
            )
        result[name] = clean_text(value, f"extras.info_sheet.{name}")
    for name in _SWITCHES:
        result[name] = data.get(name, True) is not False
    return result


def _write_part(
    db: Session,
    group: Group,
    project: PlanningProject,
    data: Any,
    anchor: Anchor,
    keep_people: bool,
) -> None:
    """Creates the info sheet of a new project from a copy or template.

    :param db: Database session.
    :param group: Group of the new project.
    :param project: The new project.
    :param data: Value of ``_read_part`` or ``_check_part``.
    :param anchor: Unused, the info sheet has no days.
    :param keep_people: Whether the contact comes along (a copy with its people).
    """
    if not isinstance(data, dict) or not data:
        return
    row = PlanningInfoSheet(project_id=project.id, group_id=group.id)
    for name in TEXT_FIELDS:
        value = data.get(name)
        setattr(row, name, value[:MAX_TEXT] if isinstance(value, str) else None)
    for name in _SWITCHES:
        setattr(row, name, data.get(name, True) is not False)
    if keep_people:
        row.contact_name = data.get("contact_name")
        row.contact_phone = data.get("contact_phone")
    db.add(row)
    db.flush()


INFO_SHEET_PART = CopyPart(
    key=INFO_SHEET_PART_KEY,
    read_project=_read_part,
    write_project=_write_part,
    check=_check_part,
)
if all(part.key != INFO_SHEET_PART_KEY for part in COPY_PARTS):
    COPY_PARTS.append(INFO_SHEET_PART)
