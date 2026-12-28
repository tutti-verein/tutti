# SPDX-License-Identifier: AGPL-3.0-or-later
"""List to bring of a project (#544): categories per day and the pledges of people.

The only place writing the list. It replaces the sheet "Kuchen" a club fills per festival day in
its spreadsheet: name, sort, the number needed (e.g. 30 cakes), the number pledged so far and the
difference, hints such as "gluten-/laktosefrei" or "was für Kinder" beside it and a "?" behind
unsure pledges.

- A category ("Kuchen", "Salat") belongs to a project and one day of its shift plan (#541) and
  has the number needed and a place in the order. Categories are free per project and day
  (recommendation of the issue, following the decisions of #541); templates and copies take
  categories and numbers along (copy part ``BRING_PART``, days relative to the anchor day), never
  the pledges.
- A pledge names a person of the card index (#542) or a name in free text, the sort, the number,
  a hint and "unsicher". Unsure pledges count apart and do not cover the need.
- Maintaining needs ``organisation.helfer`` (``access.HELPERS``), the right of the card index.
  Members do not pledge themselves for now (as with the shift plan): the people maintaining the
  list enter what they were told. Reading needs the read permission and shows names, sorts and
  figures, never phone numbers or notes of the card index.
- Slips (#608, ``bring_slips``): a category names its slip template, where and from when things
  are handed in; copies and templates take these along, never the numbers of the slips. A pledge
  whose quantity goes down drops the numbers of the pieces it no longer has.
- Deleting a person of the card index anonymises their pledges (``anonymise_person``): the pledge
  keeps counting as "Person gelöscht".
- The previous project ("Vorjahr", ``plan_templates.previous_project``, #448) gives each category
  last year's need and pledges as orientation, matched by name and day relative to the anchor.

Objects are loaded restricted to the group (``*_in_group``); an id of another group raises
``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.error_codes import coded
from tutti.i18n import N_, _
from tutti.models import (
    Group,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningPerson,
    PlanningProject,
    PlanningShiftDay,
    ShiftDayKind,
)
from tutti.modules.organisation.blueprint import (
    COPY_PARTS,
    MAX_OFFSET,
    Anchor,
    CopyPart,
    anchor_of,
    day_of,
    offset_of,
)
from tutti.modules.organisation.bring_slips import (
    apply_copy_fields,
    check_copy_fields,
    copy_fields,
    template_in_group,
    trim_numbers,
)
from tutti.modules.organisation.duplicates import refuse_duplicate
from tutti.modules.organisation.helpers import person_rows
from tutti.modules.organisation.service import MAX_NAME, PlanningError, check_time
from tutti.modules.organisation.shifts import DELETED, days

# Most categories of one project and pledges of one category; a festival of three days has a
# handful of categories per day and a few dozen pledges each
MAX_CATEGORIES = 200
MAX_PLEDGES = 500
MAX_NEEDED = 999
MAX_QUANTITY = 99
# Hints offered in the form; any other text is allowed as well
HINTS = (
    N_("glutenfrei"),
    N_("laktosefrei"),
    N_("vegan"),
    N_("vegetarisch"),
    N_("für Kinder"),
    N_("ohne Nüsse"),
)


# --- Values ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class CategoryValues:
    """Values of a category as entered.

    :param day_id: Day of the shift plan; required.
    :param name: Name, e.g. "Kuchen"; required.
    :param needed: Pieces needed, 0 (no target) to ``MAX_NEEDED``.
    :param position: Place in the order, ``None`` puts a new category last and keeps the place of
        an existing one.
    :param slip_template_id: Slip template of the group (#608), ``None`` for none.
    :param drop_off_place: Where things are handed in, e.g. "Kuchenstand".
    :param drop_off_from: From what time, on a quarter of an hour.
    """

    day_id: uuid.UUID | None
    name: str
    needed: int = 0
    position: int | None = None
    slip_template_id: uuid.UUID | None = None
    drop_off_place: str | None = None
    drop_off_from: time | None = None


@dataclass(frozen=True)
class PledgeValues:
    """A pledge as entered.

    :param person_id: Person of the card index, or ``None`` for a name in free text.
    :param name: Name of somebody not in the card index; ignored with a person.
    :param variety: Sort, e.g. "Käsekuchen".
    :param quantity: Pieces, 1 to ``MAX_QUANTITY``.
    :param hint: Hint such as "glutenfrei" or "für Kinder".
    :param tentative: "unsicher", the "?" behind a name.
    """

    person_id: uuid.UUID | None = None
    name: str | None = None
    variety: str | None = None
    quantity: int = 1
    hint: str | None = None
    tentative: bool = False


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


def _whole(value: Any, low: int, high: int) -> bool:
    """Tells whether a value is a whole number in a range (no ``bool``).

    :param value: The value.
    :param low: Smallest value.
    :param high: Largest value.
    :return: ``True`` when it is.
    """
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def category_in_group(db: Session, group: Group, category_id: uuid.UUID) -> PlanningBringCategory:
    """Loads a category of a list to bring of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param category_id: Id of the category.
    :return: The category.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(PlanningBringCategory, category_id)
    if row is None or row.group_id != group.id:
        raise LookupError(category_id)
    return row


def pledge_in_group(db: Session, group: Group, pledge_id: uuid.UUID) -> PlanningBringPledge:
    """Loads a pledge of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param pledge_id: Id of the pledge.
    :return: The pledge.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(PlanningBringPledge, pledge_id)
    if row is None or row.group_id != group.id:
        raise LookupError(pledge_id)
    return row


def categories(db: Session, project: PlanningProject) -> list[PlanningBringCategory]:
    """Lists the categories of a project.

    :param db: Database session.
    :param project: The project.
    :return: The categories by day, then in their order, then by name.
    """
    return list(
        db.scalars(
            select(PlanningBringCategory)
            .join(PlanningShiftDay, PlanningShiftDay.id == PlanningBringCategory.day_id)
            .where(PlanningBringCategory.project_id == project.id)
            .order_by(
                PlanningShiftDay.day, PlanningBringCategory.position, PlanningBringCategory.name
            )
        )
    )


def pledges(db: Session, category_ids: Iterable[uuid.UUID]) -> list[PlanningBringPledge]:
    """Lists the pledges of categories.

    :param db: Database session.
    :param category_ids: The categories.
    :return: The pledges in the order they were entered.
    """
    ids = list(category_ids)
    if not ids:
        return []
    return list(
        db.scalars(
            select(PlanningBringPledge)
            .where(PlanningBringPledge.category_id.in_(ids))
            .order_by(PlanningBringPledge.created_at, PlanningBringPledge.id)
        )
    )


# --- Categories ---------------------------------------------------------------------------------


def _category_taken() -> PlanningError:
    """Builds the refusal of a name the day already has.

    :return: The error.
    """
    return coded(PlanningError(_("Diese Kategorie hat der Tag schon."), "name"), "already_exists")


def _apply_category(
    db: Session,
    group: Group,
    project: PlanningProject,
    category: PlanningBringCategory,
    values: CategoryValues,
) -> None:
    """Checks the values of a category and writes them into it.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project.
    :param category: The category to fill.
    :param values: Entered values.
    :raises PlanningError: without a day of the project, without a name, for a name the day has
        already, a number outside the range, a slip template of another group or a time off the
        quarter-hour grid.
    """
    if values.day_id is None:
        raise PlanningError(_("Bitte einen Tag wählen."), "day_id")
    day = db.get(PlanningShiftDay, values.day_id)
    if day is None or day.group_id != group.id or day.project_id != project.id:
        raise PlanningError(_("Diesen Tag hat das Projekt nicht."), "day_id")
    name = _text(values.name, "name", _("Der Name"))
    if name is None:
        raise PlanningError(_("Bitte einen Namen eingeben, z. B. Kuchen."), "name")
    if not _whole(values.needed, 0, MAX_NEEDED):
        raise PlanningError(
            _("Bedarf: eine Zahl von 0 bis {max}.").format(max=MAX_NEEDED), "needed"
        )
    taken = db.scalar(
        select(PlanningBringCategory.id).where(
            PlanningBringCategory.day_id == day.id,
            func.lower(PlanningBringCategory.name) == name.lower(),
            PlanningBringCategory.id != category.id,
        )
    )
    if taken is not None:
        raise _category_taken()
    if values.position is not None:
        category.position = values.position
    elif category.day_id != day.id:
        last = db.scalar(
            select(func.max(PlanningBringCategory.position)).where(
                PlanningBringCategory.day_id == day.id
            )
        )
        category.position = (last if last is not None else -1) + 1
    if values.slip_template_id is not None:
        try:
            template_in_group(db, group, values.slip_template_id)
        except LookupError:
            raise PlanningError(
                _("Diese Zettelvorlage gibt es in der Gruppe nicht."), "slip_template_id"
            ) from None
    place = _text(values.drop_off_place, "drop_off_place", _("Der Abgabeort"))
    drop_off_from = check_time(values.drop_off_from, "drop_off_from")
    category.day_id = day.id
    category.name = name
    category.needed = values.needed
    category.slip_template_id = values.slip_template_id
    category.drop_off_place = place
    category.drop_off_from = drop_off_from


def create_category(
    db: Session, group: Group, project: PlanningProject, values: CategoryValues
) -> PlanningBringCategory:
    """Adds a category to a day of the list to bring.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :return: The new category, flushed.
    :raises PlanningError: when a value breaks a rule or the project has ``MAX_CATEGORIES``.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count()).where(PlanningBringCategory.project_id == project.id))
    if (count or 0) >= MAX_CATEGORIES:
        raise coded(
            PlanningError(
                _("Ein Projekt hat höchstens {max} Kategorien.").format(max=MAX_CATEGORIES), "name"
            ),
            "limit_reached",
        )
    category = PlanningBringCategory(id=uuid.uuid4(), group_id=group.id, project_id=project.id)
    with refuse_duplicate(db, _category_taken()):
        _apply_category(db, group, project, category, values)
        db.add(category)
    return category


def update_category(
    db: Session,
    group: Group,
    project: PlanningProject,
    category: PlanningBringCategory,
    values: CategoryValues,
) -> PlanningBringCategory:
    """Changes a category; its pledges stay with it, also when it moves to another day.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: Project of the category.
    :param category: The category, loaded with ``category_in_group``.
    :param values: Entered values.
    :return: The category, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    # Before looking for the name, so no other category takes it meanwhile
    lock_groups(db, [group.id])
    with refuse_duplicate(db, _category_taken()):
        _apply_category(db, group, project, category, values)
    return category


def delete_category(db: Session, category: PlanningBringCategory) -> None:
    """Deletes a category with its pledges.

    :param db: Database session, the caller commits.
    :param category: The category, loaded with ``category_in_group``.
    """
    db.delete(category)
    db.flush()


# --- Pledges ------------------------------------------------------------------------------------


def _apply_pledge(
    db: Session,
    group: Group,
    pledge: PlanningBringPledge,
    values: PledgeValues,
    *,
    anonymous: bool = False,
) -> None:
    """Checks the values of a pledge and writes them into it.

    :param db: Database session.
    :param group: Group of the request.
    :param pledge: The pledge to fill.
    :param values: Entered values.
    :param anonymous: Whether the pledge may be without person and name: its person was deleted
        from the card index ("Person gelöscht").
    :raises PlanningError: for a person of another group, neither person nor name, or a number
        outside the range.
    """
    name = None
    if values.person_id is not None:
        person = db.get(PlanningPerson, values.person_id)
        if person is None or person.group_id != group.id:
            raise PlanningError(_("Diese Person gibt es in der Helferkartei nicht."), "person_id")
    else:
        name = _text(values.name, "name", _("Der Name"))
        if name is None and not anonymous:
            raise PlanningError(
                _("Bitte eine Person aus der Helferkartei wählen oder einen Namen eingeben."),
                "person_id",
            )
    if not _whole(values.quantity, 1, MAX_QUANTITY):
        raise PlanningError(
            _("Anzahl: eine Zahl von 1 bis {max}.").format(max=MAX_QUANTITY), "quantity"
        )
    pledge.person_id = values.person_id
    pledge.name = name
    pledge.variety = _text(values.variety, "variety", _("Die Sorte"))
    pledge.quantity = values.quantity
    pledge.hint = _text(values.hint, "hint", _("Der Hinweis"))
    pledge.tentative = values.tentative
    trim_numbers(pledge)


def add_pledge(
    db: Session, group: Group, category: PlanningBringCategory, values: PledgeValues
) -> PlanningBringPledge:
    """Records a pledge in a category; the same person may pledge several sorts.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param category: The category, loaded with ``category_in_group``.
    :param values: Entered values.
    :return: The new pledge, flushed.
    :raises PlanningError: when a value breaks a rule or the category has ``MAX_PLEDGES``.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count()).where(PlanningBringPledge.category_id == category.id))
    if (count or 0) >= MAX_PLEDGES:
        raise coded(
            PlanningError(
                _("Eine Kategorie hat höchstens {max} Zusagen.").format(max=MAX_PLEDGES),
                "person_id",
            ),
            "limit_reached",
        )
    pledge = PlanningBringPledge(id=uuid.uuid4(), group_id=group.id, category_id=category.id)
    _apply_pledge(db, group, pledge, values)
    db.add(pledge)
    db.flush()
    return pledge


def update_pledge(
    db: Session, group: Group, pledge: PlanningBringPledge, values: PledgeValues
) -> PlanningBringPledge:
    """Changes a pledge.

    A pledge of a deleted person stays "Person gelöscht" until it gets a new person or name, so
    its number, sort or hint can still change (#1341).

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param pledge: The pledge, loaded with ``pledge_in_group``.
    :param values: Entered values.
    :return: The pledge, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    deleted_person = pledge.person_id is None and pledge.name is None
    _apply_pledge(db, group, pledge, values, anonymous=deleted_person)
    db.flush()
    return pledge


def delete_pledge(db: Session, pledge: PlanningBringPledge) -> None:
    """Deletes a pledge.

    :param db: Database session, the caller commits.
    :param pledge: The pledge, loaded with ``pledge_in_group``.
    """
    db.delete(pledge)
    db.flush()


def anonymise_person(db: Session, person_id: uuid.UUID) -> int:
    """Removes a person deleted from the card index from every pledge (#542).

    The pledges stay as "Person gelöscht" with sort, number, hint and "unsicher", so the figures
    (missing, surplus) do not change because a card was deleted.

    :param db: Database session, the caller commits and has locked the group.
    :param person_id: The person about to be deleted.
    :return: How many pledges were anonymised.
    """
    rows = list(
        db.scalars(
            select(PlanningBringPledge)
            .where(PlanningBringPledge.person_id == person_id)
            .execution_options(populate_existing=True)
        )
    )
    for row in rows:
        row.person_id = None
    db.flush()
    return len(rows)


# --- Figures and views --------------------------------------------------------------------------


@dataclass(frozen=True)
class Figures:
    """Pieces of a category, a day or a project counted.

    :param needed: Pieces needed.
    :param firm: Pieces pledged firmly.
    :param tentative: Pieces pledged "unsicher", not counted against the need.
    :param missing: Pieces still missing; per day the sum of its categories, a surplus of cakes
        does not cover missing salads.
    :param surplus: Pieces pledged firmly beyond the need, only for categories with a need.
    :param pledges: Number of pledges.
    """

    needed: int = 0
    firm: int = 0
    tentative: int = 0
    missing: int = 0
    surplus: int = 0
    pledges: int = 0

    def __add__(self, other: "Figures") -> "Figures":
        """Adds two counts.

        :param other: The other count.
        :return: The sum of every field.
        """
        return Figures(
            self.needed + other.needed,
            self.firm + other.firm,
            self.tentative + other.tentative,
            self.missing + other.missing,
            self.surplus + other.surplus,
            self.pledges + other.pledges,
        )

    @property
    def difference(self) -> int:
        """Firm pieces minus the need: negative is missing, positive a surplus.

        :return: The difference.
        """
        return self.firm - self.needed


def figures_of(needed: int, rows: Iterable[PlanningBringPledge]) -> Figures:
    """Counts the pledges of one category against its need.

    :param needed: Pieces needed, 0 for no target.
    :param rows: The pledges.
    :return: The figures.
    """
    firm = tentative = count = 0
    for row in rows:
        count += 1
        if row.tentative:
            tentative += row.quantity
        else:
            firm += row.quantity
    return Figures(
        needed=needed,
        firm=firm,
        tentative=tentative,
        missing=max(0, needed - firm),
        surplus=max(0, firm - needed) if needed else 0,
        pledges=count,
    )


@dataclass(frozen=True)
class Entry:
    """A pledge with the name to show.

    :param pledge: The pledge.
    :param name: Name of the person, the free text or "Person gelöscht".
    :param kind: ``person``, ``free`` or ``deleted``.
    """

    pledge: PlanningBringPledge
    name: str
    kind: str


@dataclass
class CategoryView:
    """A category with its pledges and figures.

    :param category: The category.
    :param day: Its day of the shift plan.
    :param entries: The pledges with names, by name.
    :param figures: The figures.
    """

    category: PlanningBringCategory
    day: PlanningShiftDay
    entries: list[Entry]
    figures: Figures


@dataclass
class DayList:
    """One day of the list to bring.

    :param day: The day of the shift plan.
    :param views: Its categories in their order.
    """

    day: PlanningShiftDay
    views: list[CategoryView] = field(default_factory=list)

    @property
    def figures(self) -> Figures:
        """Sums the categories of the day.

        :return: The figures of the day.
        """
        total = Figures()
        for view in self.views:
            total = total + view.figures
        return total


@dataclass
class BringList:
    """The list to bring of a project.

    :param project: The project.
    :param days: Every day of the shift plan, with or without categories, by date.
    """

    project: PlanningProject
    days: list[DayList]

    @property
    def views(self) -> list[CategoryView]:
        """Lists every category of the project.

        :return: Categories by day and order.
        """
        return [view for day in self.days for view in day.views]

    @property
    def figures(self) -> Figures:
        """Sums every category of the project.

        :return: The figures.
        """
        total = Figures()
        for view in self.views:
            total = total + view.figures
        return total

    def day_of(self, chosen: date | None) -> DayList | None:
        """Finds a day of the list.

        :param chosen: The calendar day, ``None`` for none.
        :return: The day, ``None`` when the plan does not have it.
        """
        return next((each for each in self.days if each.day.day == chosen), None)


def _names(db: Session, group: Group, person_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Reads the names of people of the card index, members by their current display name.

    :param db: Database session.
    :param group: The group.
    :param person_ids: The people.
    :return: Name by person.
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
    return {row.person.id: row.name for row in rows}


def entries_of(db: Session, group: Group, rows: Sequence[PlanningBringPledge]) -> list[Entry]:
    """Adds the names to pledges.

    :param db: Database session.
    :param group: The group.
    :param rows: The pledges.
    :return: Entries with names, in the order of the rows.
    """
    names = _names(db, group, (row.person_id for row in rows if row.person_id))
    result = []
    for row in rows:
        if row.person_id is not None and row.person_id in names:
            result.append(Entry(row, names[row.person_id], "person"))
        elif row.name is not None:
            result.append(Entry(row, row.name, "free"))
        else:
            result.append(Entry(row, _(DELETED), "deleted"))
    return result


def _sorted(entries: list[Entry]) -> list[Entry]:
    """Sorts the entries of a category: firm before unsure, then by name, deleted people last.

    :param entries: The entries.
    :return: The sorted entries.
    """
    return sorted(
        entries,
        key=lambda each: (each.pledge.tentative, each.kind == "deleted", each.name.casefold()),
    )


def bring_list(db: Session, group: Group, project: PlanningProject) -> BringList:
    """Loads the list to bring of a project with names and figures.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: Every day of the shift plan with its categories.
    """
    plan_days = days(db, project)
    rows = categories(db, project)
    by_category: dict[uuid.UUID, list[PlanningBringPledge]] = defaultdict(list)
    for pledge in pledges(db, [row.id for row in rows]):
        by_category[pledge.category_id].append(pledge)
    all_entries = entries_of(db, group, [p for each in by_category.values() for p in each])
    entries_by: dict[uuid.UUID, list[Entry]] = defaultdict(list)
    for entry in all_entries:
        entries_by[entry.pledge.category_id].append(entry)
    result = {day.id: DayList(day) for day in plan_days}
    for row in rows:
        day_list = result.get(row.day_id)
        if day_list is None:
            continue
        day_list.views.append(
            CategoryView(
                row,
                day_list.day,
                _sorted(entries_by.get(row.id, [])),
                figures_of(row.needed, by_category.get(row.id, [])),
            )
        )
    return BringList(project, [result[day.id] for day in plan_days])


def category_view(db: Session, group: Group, category: PlanningBringCategory) -> CategoryView:
    """Loads one category with its pledges and figures.

    :param db: Database session.
    :param group: The group.
    :param category: The category.
    :return: The view.
    """
    rows = pledges(db, [category.id])
    day = db.get(PlanningShiftDay, category.day_id)
    assert day is not None
    return CategoryView(
        category, day, _sorted(entries_of(db, group, rows)), figures_of(category.needed, rows)
    )


def bring_summary(db: Session, group: Group, project: PlanningProject) -> list[DayList] | None:
    """Gives the days with categories of a project for its page.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: The days that have categories, ``None`` while the project has none.
    """
    if not db.scalar(
        select(PlanningBringCategory.id).where(PlanningBringCategory.project_id == project.id)
    ):
        return None
    return [day for day in bring_list(db, group, project).days if day.views]


# --- Last year ("Vorjahr", #448) ----------------------------------------------------------------


def _key(view: CategoryView, anchor: date | None, order: dict[date, int]) -> tuple[str, int, str]:
    """Builds the key that matches a category with the one of another year.

    :param view: The category.
    :param anchor: Anchor day of its project.
    :param order: Place of each day among the days with categories, for a project without anchor.
    :return: Days from the anchor (or the place of the day without one) and the name in lower
        case, so categories of the same name on different days stay apart.
    """
    if anchor is not None:
        return ("offset", (view.day.day - anchor).days, view.category.name.casefold())
    return ("place", order[view.day.day], view.category.name.casefold())


def _order(views: list[CategoryView]) -> dict[date, int]:
    """Numbers the days that have categories, earliest first.

    :param views: The categories of a list.
    :return: Place of each day.
    """
    return {day: index for index, day in enumerate(sorted({view.day.day for view in views}))}


@dataclass(frozen=True)
class LastYear:
    """The list to bring of the previous project, as orientation.

    :param project: The previous project.
    :param bring: Its list to bring.
    :param matches: Last year's category by id of a category of this year (same name, same day
        relative to the anchor day).
    """

    project: PlanningProject
    bring: BringList
    matches: dict[uuid.UUID, CategoryView]


def last_year(db: Session, group: Group, current: BringList) -> LastYear | None:
    """Loads last year's list to bring and matches its categories with this year's.

    :param db: Database session.
    :param group: The group.
    :param current: This year's list.
    :return: Last year's list, ``None`` without a previous project or when it has no categories.
    """
    from tutti.modules.organisation.plan_templates import previous_project

    previous = previous_project(db, current.project)
    if previous is None:
        return None
    before = bring_list(db, group, previous)
    if not before.views:
        return None
    old_anchor = anchor_of(previous)
    old_order = _order(before.views)
    old = {_key(view, old_anchor, old_order): view for view in before.views}
    anchor = anchor_of(current.project)
    order = _order(current.views)
    keys = {view.category.id: _key(view, anchor, order) for view in current.views}
    matches = {
        view.category.id: old[keys[view.category.id]]
        for view in current.views
        if keys[view.category.id] in old
    }
    return LastYear(previous, before, matches)


@dataclass(frozen=True)
class LastYearOfCategory:
    """Last year's category matching one category of this year.

    :param project: The previous project.
    :param view: The matching category with its pledges.
    """

    project: PlanningProject
    view: CategoryView


def _plain_keys(
    db: Session, project: PlanningProject
) -> dict[tuple[str, int, str], PlanningBringCategory]:
    """Builds the keys of ``_key`` for every category of a project without loading pledges.

    :param db: Database session.
    :param project: The project.
    :return: Category by key.
    """
    rows = categories(db, project)
    day_of = {day.id: day for day in days(db, project)}
    anchor = anchor_of(project)
    order = {
        day: index for index, day in enumerate(sorted({day_of[row.day_id].day for row in rows}))
    }
    result = {}
    for row in rows:
        day = day_of[row.day_id]
        result[_key(CategoryView(row, day, [], Figures()), anchor, order)] = row
    return result


def last_year_of(
    db: Session, group: Group, category: PlanningBringCategory
) -> LastYearOfCategory | None:
    """Loads last year's category for one category, with pledges only of that one.

    The same matching as ``last_year``, for the page of a single category.

    :param db: Database session.
    :param group: The group.
    :param category: This year's category.
    :return: Last year's category, ``None`` without a previous project or a match.
    """
    from tutti.modules.organisation.plan_templates import previous_project

    project = db.get(PlanningProject, category.project_id)
    if project is None:
        return None
    previous = previous_project(db, project)
    if previous is None:
        return None
    wanted = next(
        (key for key, row in _plain_keys(db, project).items() if row.id == category.id), None
    )
    match = _plain_keys(db, previous).get(wanted) if wanted is not None else None
    if match is None:
        return None
    return LastYearOfCategory(previous, category_view(db, group, match))


# --- Choices ------------------------------------------------------------------------------------


def pledge_counts(db: Session, project: PlanningProject) -> dict[uuid.UUID, int]:
    """Counts the pledges of each person of the card index in a project.

    :param db: Database session.
    :param project: The project.
    :return: Number of pledges by person.
    """
    rows = db.execute(
        select(PlanningBringPledge.person_id, func.count())
        .join(PlanningBringCategory, PlanningBringCategory.id == PlanningBringPledge.category_id)
        .where(
            PlanningBringCategory.project_id == project.id,
            PlanningBringPledge.person_id.is_not(None),
        )
        .group_by(PlanningBringPledge.person_id)
    )
    return {person_id: count for person_id, count in rows}


# --- Copies and templates (#448) ----------------------------------------------------------------

# Key of the list to bring among the parts of a copy (``blueprint.COPY_PARTS``)
BRING_PART_KEY = "bring"


def _read_part(db: Session, project: PlanningProject, anchor: date | None) -> dict[str, Any]:
    """Reads the categories with need and slip fields (#608), days relative to the anchor day.

    :param db: Database session.
    :param project: The project.
    :param anchor: Anchor day of the project, ``None`` without one.
    :return: JSON data, empty when the project has no categories; pledges never come along.
    :raises PlanningError: when there are categories but the project has no anchor day.
    """
    rows = categories(db, project)
    if not rows:
        return {}
    day_by_id = {day.id: day.day for day in days(db, project)}
    return {
        "categories": [
            {
                "offset": offset_of(day_by_id[row.day_id], anchor),
                "name": row.name,
                "needed": row.needed,
                **copy_fields(row),
            }
            for row in rows
        ]
    }


def _check_part(data: Any) -> dict[str, Any]:
    """Checks the list to bring of a template, an import or the API and cleans it.

    :param data: The data.
    :return: The cleaned data, empty for an empty list.
    :raises PlanningError: for a structure or value that breaks a rule.
    """
    if not data:
        return {}
    if not isinstance(data, dict):
        raise PlanningError(_("Die Mitbringliste der Vorlage ist kein Objekt."), "extras.bring")
    entries = data.get("categories") or []
    if not isinstance(entries, list) or not all(isinstance(each, dict) for each in entries):
        raise PlanningError(
            _("„categories“ ist keine Liste von Objekten."), "extras.bring.categories"
        )
    if len(entries) > MAX_CATEGORIES:
        raise PlanningError(
            _("Höchstens {max} Kategorien.").format(max=MAX_CATEGORIES), "extras.bring.categories"
        )
    result = []
    seen: set[tuple[int, str]] = set()
    for index, entry in enumerate(entries):
        path = f"extras.bring.categories.{index}"
        offset = entry.get("offset")
        if not _whole(offset, -MAX_OFFSET, MAX_OFFSET):
            raise PlanningError(_("Der Abstand eines Tages muss eine ganze Zahl sein."), path)
        raw = entry.get("name")
        if raw is not None and not isinstance(raw, str):
            raise PlanningError(_("Der Name einer Kategorie muss ein Text sein."), path)
        name = _text(raw, path, "Der Name")
        if name is None:
            raise PlanningError(_("Jede Kategorie braucht einen Namen."), path)
        if (offset, name.casefold()) in seen:
            raise PlanningError(_("Eine Kategorie steht zweimal am selben Tag."), path)
        needed = entry.get("needed", 0)
        if not _whole(needed, 0, MAX_NEEDED):
            raise PlanningError(
                _("Bedarf: eine Zahl von 0 bis {max}.").format(max=MAX_NEEDED), path
            )
        seen.add((offset, name.casefold()))
        result.append(
            {"offset": offset, "name": name, "needed": needed, **check_copy_fields(entry, path)}
        )
    return {"categories": result} if result else {}


def _write_part(
    db: Session,
    group: Group,
    project: PlanningProject,
    data: Any,
    anchor: Anchor,
    keep_people: bool,
) -> None:
    """Creates the categories in a new project, each on the day of the shift plan at its offset.

    Slip template, place and time come along (#608), numbers start at 1 again.

    The shift plan (written before) brings the days; a category whose day it does not have gets
    a new event day.

    :param db: Database session.
    :param group: Group of the new project.
    :param project: The new project.
    :param data: Value of ``_read_part`` or ``_check_part``.
    :param anchor: Anchor day of the new project.
    :param keep_people: Unused, pledges never come along.
    """
    if not isinstance(data, dict) or not data:
        return
    by_date = {day.day: day for day in days(db, project)}
    positions: dict[uuid.UUID, int] = defaultdict(int)
    for entry in data.get("categories") or []:
        when = day_of(entry["offset"], anchor, entry["name"])
        assert when is not None
        day = by_date.get(when)
        if day is None:
            day = PlanningShiftDay(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                day=when,
                kind=ShiftDayKind.EVENT,
            )
            db.add(day)
            db.flush()
            by_date[when] = day
        category = PlanningBringCategory(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            day_id=day.id,
            name=entry["name"],
            needed=entry.get("needed") or 0,
            position=positions[day.id],
        )
        apply_copy_fields(db, group, category, entry)
        db.add(category)
        positions[day.id] += 1
    db.flush()


BRING_PART = CopyPart(
    key=BRING_PART_KEY, read_project=_read_part, write_project=_write_part, check=_check_part
)
if all(part.key != BRING_PART_KEY for part in COPY_PARTS):
    COPY_PARTS.append(BRING_PART)
