# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checklists of the module Organisation (#447): the only place that writes them.

A project has any number of checklists in an order of their own, each optionally tied to one of
its work packages (decision of 05.12.2026: not to single tasks). Items have a title, an optional
responsible person (a membership or a free-text name, ``service.resolve_person``) and an optional
time of day on a quarter of an hour (decision of 05.12.2026, ``service.check_time``). An item with
a time is placed among the timed items by time, so the run of the event day reads in order;
other items keep the order they were entered in. Ticking off remembers when and by whom, the
state lives in the database so everybody sees the same list. Resetting a list clears every tick,
e.g. for the second day of a festival.

Creating takes its items at once (``create_checklist(..., items=...)``) and ``copy_checklist``
copies a list without ticks: templates (#448) and the material of inventory reservations (#453)
build on both. Pages and API load every object restricted to the group (``*_in_group``); an id
of another group raises ``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    Group,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningPackage,
    PlanningProject,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.organisation.service import (
    MAX_NAME,
    PROJECT_KIND,
    Person,
    PlanningError,
    check_time,
    resolve_person,
    with_roles,
)


@dataclass(frozen=True)
class ChecklistValues:
    """Values of a checklist as entered.

    :param name: Name, required, e.g. "Packliste".
    :param package_id: Work package of the same project, or none.
    """

    name: str
    package_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ItemValues:
    """Values of a checklist item as entered.

    :param title: What to do or bring, required.
    :param assignee: Responsible person, nobody by default.
    :param at_time: Time of day on a quarter of an hour, for the run of the event day.
    """

    title: str
    assignee: Person = Person()
    at_time: time | None = None


@dataclass(frozen=True)
class ChecklistProgress:
    """How many items of a checklist are ticked off.

    :param checked: Items ticked off.
    :param total: All items.
    """

    checked: int = 0
    total: int = 0

    @property
    def complete(self) -> bool:
        """Whether every item of a non-empty list is ticked off.

        :return: ``True`` when nothing is left.
        """
        return self.total > 0 and self.checked == self.total


def _name(value: str | None, field: str, label: str) -> str:
    """Trims a required name and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :return: The trimmed text.
    :raises PlanningError: when it is empty or too long.
    """
    trimmed = (value or "").strip()
    if not trimmed:
        raise PlanningError(_("{label} fehlt.").format(label=label), field)
    if len(trimmed) > MAX_NAME:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                label=label, limit=MAX_NAME
            ),
            field,
        )
    return trimmed


# --- Loading --------------------------------------------------------------------------------


def checklist_in_group(db: Session, group: Group, checklist_id: uuid.UUID) -> PlanningChecklist:
    """Loads a checklist of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param checklist_id: Id of the checklist.
    :return: The checklist.
    :raises LookupError: when it does not exist in this group.
    """
    checklist = db.get(PlanningChecklist, checklist_id)
    if checklist is None or checklist.group_id != group.id:
        raise LookupError(checklist_id)
    return checklist


def item_in_group(db: Session, group: Group, item_id: uuid.UUID) -> PlanningChecklistItem:
    """Loads a checklist item of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param item_id: Id of the item.
    :return: The item.
    :raises LookupError: when it does not exist in this group.
    """
    item = db.get(PlanningChecklistItem, item_id)
    if item is None or item.group_id != group.id:
        raise LookupError(item_id)
    return item


def checklists(db: Session, project: PlanningProject) -> list[PlanningChecklist]:
    """Lists the checklists of a project in their order.

    :param db: Database session.
    :param project: The project.
    :return: Checklists by position, then name.
    """
    return list(
        db.scalars(
            select(PlanningChecklist)
            .where(PlanningChecklist.project_id == project.id)
            .order_by(PlanningChecklist.position, PlanningChecklist.name)
        )
    )


def items(db: Session, checklist: PlanningChecklist) -> list[PlanningChecklistItem]:
    """Lists the items of a checklist in their order.

    :param db: Database session.
    :param checklist: The checklist.
    :return: Items by position, then title.
    """
    return list(
        db.scalars(
            select(PlanningChecklistItem)
            .where(PlanningChecklistItem.checklist_id == checklist.id)
            .order_by(PlanningChecklistItem.position, PlanningChecklistItem.title)
        )
    )


def items_of(
    db: Session, checklist_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[PlanningChecklistItem]]:
    """Reads the items of several checklists in one query.

    :param db: Database session.
    :param checklist_ids: The checklists.
    :return: Items by checklist in their order; lists without items are missing.
    """
    if not checklist_ids:
        return {}
    found: dict[uuid.UUID, list[PlanningChecklistItem]] = {}
    for item in db.scalars(
        select(PlanningChecklistItem)
        .where(PlanningChecklistItem.checklist_id.in_(checklist_ids))
        .order_by(PlanningChecklistItem.position, PlanningChecklistItem.title)
    ):
        found.setdefault(item.checklist_id, []).append(item)
    return found


def progress_of(
    db: Session, checklist_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, ChecklistProgress]:
    """Counts the ticked and all items of several checklists in one query.

    :param db: Database session.
    :param checklist_ids: The checklists.
    :return: Progress by checklist; lists without items are missing.
    """
    if not checklist_ids:
        return {}
    rows = db.execute(
        select(
            PlanningChecklistItem.checklist_id,
            func.count(PlanningChecklistItem.checked_at),
            func.count(),
        )
        .where(PlanningChecklistItem.checklist_id.in_(checklist_ids))
        .group_by(PlanningChecklistItem.checklist_id)
    ).all()
    return {row[0]: ChecklistProgress(checked=row[1], total=row[2]) for row in rows}


def checker_names(db: Session, entries: Iterable[PlanningChecklistItem]) -> dict[uuid.UUID, str]:
    """Reads the names of the people who ticked items off, in one query.

    :param db: Database session.
    :param entries: The items.
    :return: Display name by user id.
    """
    user_ids = {item.checked_by_id for item in entries if item.checked_by_id is not None}
    if not user_ids:
        return {}
    rows = db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids))).all()
    return {row[0]: row[1] for row in rows}


# --- Checklists -----------------------------------------------------------------------------


def _package_of_project(
    db: Session, project: PlanningProject, package_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that a work package belongs to the project of the checklist.

    :param db: Database session.
    :param project: The project.
    :param package_id: Chosen package, or none.
    :return: The package id, ``None`` for none.
    :raises PlanningError: when the package belongs to another project.
    """
    if package_id is None:
        return None
    package = db.get(PlanningPackage, package_id)
    if package is None or package.project_id != project.id:
        raise PlanningError(_("Dieses Arbeitspaket gehört nicht zum Projekt."), "package_id")
    return package.id


def create_checklist(
    db: Session,
    group: Group,
    project: PlanningProject,
    values: ChecklistValues,
    entries: Sequence[ItemValues] = (),
    roles: Sequence[str | None] | None = None,
) -> PlanningChecklist:
    """Adds a checklist at the end of a project, with its items at once.

    Templates (#448) and inventory reservations (#453) create their lists through this function.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Name and work package.
    :param entries: Items in their order.
    :param roles: Function of each item, one per entry, for a plan with functions.
    :return: The new checklist, flushed.
    :raises PlanningError: when a value breaks a rule, for an item with its place
        (``items.1.title``).
    """
    last = db.scalar(
        select(func.max(PlanningChecklist.position)).where(
            PlanningChecklist.project_id == project.id
        )
    )
    checklist = PlanningChecklist(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        name=_name(values.name, "name", _("Der Name")),
        package_id=_package_of_project(db, project, values.package_id),
        position=(last if last is not None else -1) + 1,
    )
    db.add(checklist)
    db.flush()
    # Placed in memory and written at once; one by one, each item would read the whole list
    ordered: list[PlanningChecklistItem] = []
    for place, (entry, role) in enumerate(with_roles(entries, roles)):
        item = PlanningChecklistItem(
            id=uuid.uuid4(), group_id=group.id, checklist_id=checklist.id, assignee_role=role
        )
        try:
            _apply_item(db, group, item, entry)
        except PlanningError as error:
            error.field = f"items.{place}.{error.field}"
            raise
        ordered = _place(ordered, item)
    _number(ordered)
    db.add_all(ordered)
    db.flush()
    return checklist


def update_checklist(
    db: Session, checklist: PlanningChecklist, values: ChecklistValues
) -> PlanningChecklist:
    """Renames a checklist or moves it to another work package.

    :param db: Database session, the caller commits.
    :param checklist: The checklist, loaded with ``checklist_in_group``.
    :param values: Entered values.
    :return: The checklist, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    project = db.get(PlanningProject, checklist.project_id)
    checklist.name = _name(values.name, "name", _("Der Name"))
    checklist.package_id = _package_of_project(db, project, values.package_id)
    db.flush()
    return checklist


def delete_checklist(db: Session, checklist: PlanningChecklist) -> None:
    """Deletes a checklist with its items.

    :param db: Database session, the caller commits.
    :param checklist: The checklist, loaded with ``checklist_in_group``.
    """
    db.delete(checklist)
    db.flush()


def _reorder[T: (PlanningChecklist, PlanningChecklistItem)](
    siblings: list[T], moved: T, index: int
) -> None:
    """Puts an entry at a place among its siblings and numbers them all from 0.

    :param siblings: The entries in their current order, ``moved`` among them.
    :param moved: The entry to move.
    :param index: New place from 0; beyond the ends it goes first or last.
    """
    rest = [each for each in siblings if each.id != moved.id]
    rest.insert(max(0, min(index, len(rest))), moved)
    for position, each in enumerate(rest):
        if each.position != position:
            each.position = position


def move_checklist(db: Session, checklist: PlanningChecklist, index: int) -> PlanningChecklist:
    """Moves a checklist to another place among the lists of its project.

    :param db: Database session, the caller commits.
    :param checklist: The checklist, loaded with ``checklist_in_group``.
    :param index: New place from 0.
    :return: The checklist, flushed.
    """
    project = db.get(PlanningProject, checklist.project_id)
    _reorder(checklists(db, project), checklist, index)
    db.flush()
    return checklist


def reset_checklist(db: Session, checklist: PlanningChecklist) -> int:
    """Clears every tick of a checklist, e.g. for the second day of a festival.

    The project history records the reset once (``reset``, with the list and the number of ticks
    cleared), not every item, so a reset is told apart from ticks taken back one by one (#451).
    A list without ticks records nothing.

    :param db: Database session, the caller commits.
    :param checklist: The checklist, loaded with ``checklist_in_group``.
    :return: How many ticks were cleared.
    """
    cleared = 0
    for item in items(db, checklist):
        if item.checked_at is not None:
            item.checked_at = None
            item.checked_by_id = None
            cleared += 1
    if cleared:
        record_event(
            db,
            group_id=checklist.group_id,
            kind=PROJECT_KIND,
            object_id=checklist.project_id,
            event="reset",
            data={"checklist": checklist.name, "cleared": cleared},
        )
    db.flush()
    return cleared


def copy_checklist(
    db: Session,
    group: Group,
    source: PlanningChecklist,
    project: PlanningProject,
    package_id: uuid.UUID | None = None,
) -> PlanningChecklist:
    """Copies a checklist with its items into a project, without ticks (for #448).

    Responsible members stay when they still belong to the group, else their stored name stays.

    :param db: Database session, the caller commits.
    :param group: Group of the request; ``source`` and ``project`` belong to it.
    :param source: The checklist to copy.
    :param project: Project of the copy, may be the same.
    :param package_id: Work package of the copy in ``project``, or none.
    :return: The copy, flushed.
    :raises PlanningError: when the package belongs to another project.
    """
    entries = [
        ItemValues(
            title=item.title,
            assignee=Person(membership_id=item.assignee_membership_id)
            if item.assignee_membership_id
            else Person(name=item.assignee_name),
            at_time=item.at_time,
        )
        for item in items(db, source)
    ]
    return create_checklist(
        db, group, project, ChecklistValues(name=source.name, package_id=package_id), entries
    )


# --- Items ----------------------------------------------------------------------------------


def _place(
    siblings: list[PlanningChecklistItem], item: PlanningChecklistItem
) -> list[PlanningChecklistItem]:
    """Puts an item at its place: a timed item right after the last timed item that is not later.

    Without such an item it goes before the first timed item, and an item without a time (or a list
    without any timed item) goes to the end. Looking at the neighbours instead of sorting keeps the
    order sensible after items were moved by hand.

    :param siblings: The other items of the list in their order, without ``item``.
    :param item: The item to place.
    :return: All items in their new order.
    """
    index = len(siblings)
    if item.at_time is not None:
        timed = [
            (position, other.at_time) for position, other in enumerate(siblings) if other.at_time
        ]
        earlier = [position for position, at in timed if at <= item.at_time]
        if earlier:
            index = earlier[-1] + 1
        elif timed:
            index = timed[0][0]
    ordered = list(siblings)
    ordered.insert(index, item)
    return ordered


def _number(ordered: list[PlanningChecklistItem]) -> None:
    """Numbers items from 0 in the given order.

    :param ordered: The items.
    """
    for position, each in enumerate(ordered):
        if each.position != position:
            each.position = position


def _apply_item(db: Session, group: Group, item: PlanningChecklistItem, values: ItemValues) -> None:
    """Checks the values of an item and writes them into it.

    :param db: Database session.
    :param group: Group of the item.
    :param item: The item to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    item.title = _name(values.title, "title", _("Der Punkt"))
    item.at_time = check_time(values.at_time, "at_time")
    item.assignee_membership_id, item.assignee_name = resolve_person(
        db, group, values.assignee, "assignee"
    )


def create_item(
    db: Session, group: Group, checklist: PlanningChecklist, values: ItemValues
) -> PlanningChecklistItem:
    """Adds an item to a checklist, timed items by their time, others at the end.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param checklist: The checklist, loaded with ``checklist_in_group``.
    :param values: Entered values.
    :return: The new item, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    item = PlanningChecklistItem(id=uuid.uuid4(), group_id=group.id, checklist_id=checklist.id)
    _apply_item(db, group, item, values)
    siblings = items(db, checklist)
    db.add(item)
    _number(_place(siblings, item))
    db.flush()
    return item


def update_item(
    db: Session, group: Group, item: PlanningChecklistItem, values: ItemValues
) -> PlanningChecklistItem:
    """Changes an item; a changed time moves it to its place among the timed items.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param item: The item, loaded with ``item_in_group``.
    :param values: Entered values.
    :return: The item, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    old_time = item.at_time
    _apply_item(db, group, item, values)
    if item.at_time != old_time and item.at_time is not None:
        checklist = db.get(PlanningChecklist, item.checklist_id)
        siblings = [each for each in items(db, checklist) if each.id != item.id]
        _number(_place(siblings, item))
    db.flush()
    return item


def move_item(db: Session, item: PlanningChecklistItem, index: int) -> PlanningChecklistItem:
    """Moves an item to another place in its checklist.

    :param db: Database session, the caller commits.
    :param item: The item, loaded with ``item_in_group``.
    :param index: New place from 0.
    :return: The item, flushed.
    """
    checklist = db.get(PlanningChecklist, item.checklist_id)
    _reorder(items(db, checklist), item, index)
    db.flush()
    return item


def delete_item(db: Session, item: PlanningChecklistItem) -> None:
    """Deletes an item.

    :param db: Database session, the caller commits.
    :param item: The item, loaded with ``item_in_group``.
    """
    db.delete(item)
    db.flush()


def set_item_checked(
    db: Session, item: PlanningChecklistItem, checked: bool, user: User | None
) -> PlanningChecklistItem:
    """Ticks an item off (remembering when and by whom) or unticks it.

    A tick already set stays as it was, so a second tick after the first keeps who ticked first.
    A change of the tick is recorded in the history of the project (#451): ticks the app made
    offline arrive later through the same routes, the last one wins, and the history shows who
    changed it when.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param checked: ``True`` to tick off, ``False`` to clear the tick.
    :param user: Who ticks, ``None`` for the system.
    :return: The item, flushed.
    """
    changed = checked != (item.checked_at is not None)
    if checked and item.checked_at is None:
        item.checked_at = utc_now()
        item.checked_by_id = user.id if user is not None else None
    elif not checked and item.checked_at is not None:
        item.checked_at = None
        item.checked_by_id = None
    db.flush()
    if changed:
        checklist = db.get(PlanningChecklist, item.checklist_id)
        record_event(
            db,
            group_id=item.group_id,
            kind=PROJECT_KIND,
            object_id=checklist.project_id,
            event="checked" if checked else "unchecked",
            data={"checklist": checklist.name, "item": item.title},
        )
    return item
