# SPDX-License-Identifier: AGPL-3.0-or-later
"""The organisation in the account export and import (#451).

``tutti.groups.account_export`` writes what ``export_group`` returns as ``modules.organisation``
of a group into ``export.json``, ``tutti.groups.account_import`` hands it back to ``import_group``
on the new installation (``ACCOUNT_TRANSFER``, the hook ``ModuleSpec.account_transfer``). The part
holds every table of the module: projects with their work packages, tasks, milestones,
dependencies, checklists with their items, notes, contact links, helper requests (#542), shift
plan (#541), list to bring (#544) with the numbers of its slips (#608), reserved material and
setlists (#453), feedback entries (#620), cash registers (#698, ``cash_transfer.py``), drinks
(#1005, ``drink_transfer.py``), and besides the projects the contacts, the card index of helpers,
the settings, the templates (#448) and the slip templates (#608) of the group. The history of
projects, tasks, requests, registers and drinks is generic and travels with the core, keyed by the
ids ``import_group`` maps; documents and photos (#449) and the pictures of slip templates (#608)
travel as files through ``export_files`` and ``import_files``.

People: members are not part of the export, only their display names (``members``). A responsible
person, lead, asker or duty that was a member is linked to the membership of the new group whose
member has the same display name (the owners of the imported account); otherwise the name stays as
free text, the way the plan showed it. Who ticked an item off or finished a task is an account and
is not taken over, the tick and its time are. The author of a feedback entry (#620) keeps their
name; the account is linked when the member with the same display name came along, its
``client_id`` of the app is not taken over. A change of a template made from an entry keeps its
template when the template came along, the templates keep the origin of their entries in their
file.

Links to other modules: reservations name an object of a loan kind (``inventar.item``) and
references a setlist (``noten.setlist``) by their id in the export. ``import_links`` runs once
every group exists and looks them up in ``objects``, the ids the core and the other modules mapped;
an object that did not arrive, is not the group's own or cannot be reserved any more is left out
with a note. The module imports neither the inventory nor the score archive, it asks the kinds
the modules register (``ModuleSpec.loan_kinds``, ``ModuleSpec.reference_kinds``).

The archive is untrusted: every entry goes through the checks of the service like a form, each in
a savepoint of its own, and what does not fit is left out with a German note for the person
importing; a broken entry never stops the import.
"""

import json
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from tutti.attachment_files import AttachmentFileError
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.table_helpers import stored_file_path
from tutti.groups.transfer_kinds import (
    AccountTransfer,
    ArchiveReader,
    ArchiveWriter,
    CsvTable,
    ImportedGroup,
    Objects,
)
from tutti.history.service import jsonable
from tutti.i18n import _, ngettext
from tutti.models import (
    AttachmentKind,
    FeedbackCategory,
    FeedbackImportance,
    FeedbackPhase,
    FeedbackStatus,
    Group,
    Membership,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningFeedback,
    PlanningInfoSheet,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningReference,
    PlanningRequest,
    PlanningReservation,
    PlanningSettings,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTask,
    PlanningTemplate,
    ProjectKind,
    ProjectStatus,
    RequestStatus,
    ShiftDayKind,
    ShiftRoleKind,
    TaskPriority,
    TaskStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.organisation import (
    bring,
    bring_slips,
    checklists,
    contacts,
    feedback,
    helpers,
    info_sheets,
    notes,
    print_templates,
    shifts,
)
from tutti.modules.organisation.blueprint import read_template
from tutti.modules.organisation.blueprint_doc import read_file, write_file
from tutti.modules.organisation.cash_figures import CASH_KIND
from tutti.modules.organisation.documents import add_document, document_files
from tutti.modules.organisation.helpers import REQUEST_KIND
from tutti.modules.organisation.module_links import MAX_DAYS, MAX_NOTE, MAX_QUANTITY
from tutti.modules.organisation.plan_templates import create_template
from tutti.modules.organisation.service import (
    MAX_NAME,
    PROJECT_KIND,
    PROJECT_STATUS_LABELS,
    TASK_KIND,
    DependencyKind,
    DependencyRef,
    MilestoneValues,
    PackageValues,
    Person,
    PlanningError,
    ProjectValues,
    TaskValues,
    _apply_milestone,
    _apply_package,
    _apply_project,
    _apply_task,
    project_dependencies,
    set_dependencies,
)

# What a broken value of the archive raises while it is read or checked; ``PlanningError`` is a
# ``ValueError`` and carries the German message of the service. ``DataError`` is what Postgres
# answers to a value the checks let through but the column refuses
BROKEN = (
    LookupError,
    ValueError,
    ArithmeticError,
    TypeError,
    AttributeError,
    IntegrityError,
    DataError,
)
# Largest position taken over; a larger one is a broken archive, not a long list
MAX_POSITION = 100_000
# Kind of milestones in ``objects``; projects, tasks and requests use the kinds of their history
MILESTONE_KIND = "organisation.milestone"
# People of the card index of helpers; the member records link them again (#1042)
PERSON_KIND = "organisation.person"
# Kind of feedback entries in ``objects``, so their photos find them again (#620)
FEEDBACK_KIND = "organisation.feedback"
# Largest stored change of a template taken over, as JSON text; a real one is a few hundred bytes
MAX_APPLIED_CHANGE = 4000


# --- Export ---------------------------------------------------------------------------------


def _who(membership_id: uuid.UUID | None, name: str | None) -> dict[str, Any]:
    """Describes a person of the plan: membership and the name as the plan shows it.

    :param membership_id: Membership of the group, or ``None``.
    :param name: Stored name, member or free text.
    :return: ``{"member": id or None, "name": text or None}``.
    """
    return {"member": str(membership_id) if membership_id else None, "name": name}


def _id(value: uuid.UUID | None) -> str | None:
    """Writes an id of this installation for the archive.

    :param value: The id or ``None``.
    :return: Its text or ``None``.
    """
    return str(value) if value is not None else None


def _rows_of[T](db: Session, table: type[T], column: Any, value: uuid.UUID, *order: Any) -> list[T]:
    """Loads the rows of one parent in a fixed order.

    :param db: Database session.
    :param table: Model of the rows.
    :param column: Column naming the parent.
    :param value: Id of the parent.
    :param order: Columns to sort by; the id breaks ties.
    :return: The rows.
    """
    return list(db.scalars(select(table).where(column == value).order_by(*order, table.id)))  # type: ignore[attr-defined]


def _project_data(db: Session, project: PlanningProject) -> dict[str, Any]:
    """Describes one project with everything in it.

    :param db: Database session.
    :param project: The project.
    :return: JSON-compatible description.
    """
    # Imported here: the services of the registers need the module registry, which loads this file
    from tutti.modules.organisation.cash_transfer import register_data
    from tutti.modules.organisation.drink_transfer import drinks_data

    pid = project.id
    packages = _rows_of(
        db, PlanningPackage, PlanningPackage.project_id, pid, PlanningPackage.position
    )
    tasks = _rows_of(db, PlanningTask, PlanningTask.project_id, pid, PlanningTask.position)
    milestones = _rows_of(
        db, PlanningMilestone, PlanningMilestone.project_id, pid, PlanningMilestone.due_on
    )
    task_ids = {task.id for task in tasks}
    milestone_ids = {milestone.id for milestone in milestones}
    dependencies = [
        {
            "task": _id(each.task_id),
            "milestone": _id(each.milestone_id),
            "after_task": _id(each.predecessor_task_id),
            "after_milestone": _id(each.predecessor_milestone_id),
        }
        for each in project_dependencies(db, pid)
        if (each.task_id in task_ids or each.milestone_id in milestone_ids)
    ]
    lists = _rows_of(
        db, PlanningChecklist, PlanningChecklist.project_id, pid, PlanningChecklist.position
    )
    days = _rows_of(db, PlanningShiftDay, PlanningShiftDay.project_id, pid, PlanningShiftDay.day)
    areas = _rows_of(
        db, PlanningShiftArea, PlanningShiftArea.project_id, pid, PlanningShiftArea.position
    )
    plan = _rows_of(
        db,
        PlanningShift,
        PlanningShift.project_id,
        pid,
        PlanningShift.day_id,
        PlanningShift.starts_at,
    )
    categories = _rows_of(
        db,
        PlanningBringCategory,
        PlanningBringCategory.project_id,
        pid,
        PlanningBringCategory.position,
    )
    entries = _rows_of(
        db, PlanningFeedback, PlanningFeedback.project_id, pid, PlanningFeedback.noted_at
    )
    # Authors are accounts; the export names them by their membership, as every other person
    authors = {
        user_id: membership_id
        for membership_id, user_id in db.execute(
            select(Membership.id, Membership.user_id).where(
                Membership.group_id == project.group_id,
                Membership.user_id.in_({e.author_id for e in entries if e.author_id}),
            )
        )
    }
    return {
        "id": str(pid),
        "name": project.name,
        "kind": project.kind.value,
        "description": project.description,
        "location": project.location,
        "starts_on": jsonable(project.starts_on),
        "ends_on": jsonable(project.ends_on),
        "event_starts_on": jsonable(project.event_starts_on),
        "event_ends_on": jsonable(project.event_ends_on),
        "status": project.status.value,
        "closed_on": jsonable(project.closed_on),
        "lead": _who(project.lead_membership_id, project.lead_name),
        "lead_role": project.lead_role,
        "origin_project": _id(project.origin_project_id),
        "origin_template": _id(project.origin_template_id),
        "review": project.review,
        "review_updated_at": jsonable(project.review_updated_at),
        "created_at": jsonable(project.created_at),
        "packages": [
            {
                "id": str(each.id),
                "name": each.name,
                "description": each.description,
                "position": each.position,
                "assignee": _who(each.assignee_membership_id, each.assignee_name),
                "assignee_role": each.assignee_role,
                "starts_on": jsonable(each.starts_on),
                "ends_on": jsonable(each.ends_on),
            }
            for each in packages
        ],
        "tasks": [
            {
                "id": str(each.id),
                "package": _id(each.package_id),
                "title": each.title,
                "description": each.description,
                "position": each.position,
                "assignee": _who(each.assignee_membership_id, each.assignee_name),
                "assignee_role": each.assignee_role,
                "starts_on": jsonable(each.starts_on),
                "start_time": jsonable(each.start_time),
                "due_on": jsonable(each.due_on),
                "due_time": jsonable(each.due_time),
                "status": each.status.value,
                "priority": each.priority.value,
                "completed_at": jsonable(each.completed_at),
                "created_at": jsonable(each.created_at),
            }
            for each in tasks
        ],
        "milestones": [
            {
                "id": str(each.id),
                "package": _id(each.package_id),
                "name": each.name,
                "due_on": jsonable(each.due_on),
                "due_time": jsonable(each.due_time),
                "reached_on": jsonable(each.reached_on),
            }
            for each in milestones
        ],
        "dependencies": dependencies,
        "checklists": [
            {
                "id": str(each.id),
                "package": _id(each.package_id),
                "name": each.name,
                "position": each.position,
                "items": [
                    {
                        "title": item.title,
                        "position": item.position,
                        "assignee": _who(item.assignee_membership_id, item.assignee_name),
                        "assignee_role": item.assignee_role,
                        "at_time": jsonable(item.at_time),
                        "checked_at": jsonable(item.checked_at),
                    }
                    for item in _rows_of(
                        db,
                        PlanningChecklistItem,
                        PlanningChecklistItem.checklist_id,
                        each.id,
                        PlanningChecklistItem.position,
                    )
                ],
            }
            for each in lists
        ],
        "notes": [
            {
                "package": _id(each.package_id),
                "title": each.title,
                "body": each.body,
                "noted_on": jsonable(each.noted_on),
                "author_name": each.author_name,
                "created_at": jsonable(each.created_at),
            }
            for each in _rows_of(
                db, PlanningNote, PlanningNote.project_id, pid, PlanningNote.noted_on
            )
        ],
        "contacts": [
            {"contact": _id(each.contact_id), "role": each.role}
            for each in _rows_of(
                db,
                PlanningContactLink,
                PlanningContactLink.project_id,
                pid,
                PlanningContactLink.created_at,
            )
        ],
        "requests": [
            {
                "id": str(each.id),
                "person": _id(each.person_id),
                "status": each.status.value,
                "requested_by": _who(each.requested_by_membership_id, each.requested_by_name),
                "requested_on": jsonable(each.requested_on),
                "note": each.note,
                "shifts": each.shifts,
                "wishes": each.wishes,
            }
            for each in _rows_of(
                db, PlanningRequest, PlanningRequest.project_id, pid, PlanningRequest.created_at
            )
        ],
        "shift_days": [
            {
                "id": str(each.id),
                "day": jsonable(each.day),
                "kind": each.kind.value,
                "title": each.title,
            }
            for each in days
        ],
        "shift_areas": [
            {
                "id": str(each.id),
                "name": each.name,
                "position": each.position,
                "color": each.color,
                "location": each.location,
                "hint": each.hint,
            }
            for each in areas
        ],
        "shifts": [
            {
                "id": str(each.id),
                "area": str(each.area_id),
                "day": str(each.day_id),
                "starts_at": jsonable(each.starts_at),
                "ends_at": jsonable(each.ends_at),
                "until_close": each.until_close,
                "needed": each.needed,
                "label": each.label,
                "assignments": [
                    {
                        "person": _id(entry.person_id),
                        "placeholder": entry.placeholder,
                        "places": entry.places,
                        "starts_at": jsonable(entry.starts_at),
                        "ends_at": jsonable(entry.ends_at),
                        "tentative": entry.tentative,
                    }
                    for entry in _rows_of(
                        db,
                        PlanningShiftAssignment,
                        PlanningShiftAssignment.shift_id,
                        each.id,
                        PlanningShiftAssignment.created_at,
                    )
                ],
            }
            for each in plan
        ],
        "shift_roles": [
            {
                "day": str(each.day_id),
                "area": _id(each.area_id),
                "kind": each.kind.value,
                "person": _id(each.person_id),
                "member": _id(each.membership_id),
                "role": each.role,
            }
            for each in _rows_of(
                db,
                PlanningShiftRole,
                PlanningShiftRole.project_id,
                pid,
                PlanningShiftRole.created_at,
            )
        ],
        "bring": [
            {
                "day": str(each.day_id),
                "name": each.name,
                "needed": each.needed,
                "position": each.position,
                # Slips (#608): template by its id in the export, drop-off, the numbers given
                "slip_template": _id(each.slip_template_id),
                "drop_off_place": each.drop_off_place,
                "drop_off_from": jsonable(each.drop_off_from),
                "next_slip_number": each.next_slip_number,
                "pledges": [
                    {
                        "person": _id(pledge.person_id),
                        "name": pledge.name,
                        "variety": pledge.variety,
                        "quantity": pledge.quantity,
                        "hint": pledge.hint,
                        "tentative": pledge.tentative,
                        "slip_numbers": list(pledge.slip_numbers or []),
                    }
                    for pledge in _rows_of(
                        db,
                        PlanningBringPledge,
                        PlanningBringPledge.category_id,
                        each.id,
                        PlanningBringPledge.created_at,
                    )
                ],
            }
            for each in categories
        ],
        "feedback": [
            {
                "id": str(each.id),
                "text": each.body,
                "category": each.category.value if each.category else None,
                "importance": each.importance.value if each.importance else None,
                "status": each.status.value,
                "phase": each.phase.value if each.phase else None,
                "noted_at": jsonable(each.noted_at),
                "author": _who(authors.get(each.author_id), each.author_name),
                "package": _id(each.package_id),
                "task": _id(each.task_id),
                "shift": _id(each.shift_id),
                "merged_into": _id(each.merged_into_id),
                "applied_template": _id(each.applied_template_id),
                "applied_at": jsonable(each.applied_at),
                "applied_change": each.applied_change,
                "created_at": jsonable(each.created_at),
            }
            for each in entries
        ],
        "cash_registers": register_data(db, project),
        "drinks": drinks_data(db, project),
        "reservations": [
            {
                "kind": each.kind,
                "object": str(each.object_id),
                "quantity": each.quantity,
                "starts_on": jsonable(each.starts_on),
                "ends_on": jsonable(each.ends_on),
                "note": each.note,
            }
            for each in _rows_of(
                db,
                PlanningReservation,
                PlanningReservation.project_id,
                pid,
                PlanningReservation.starts_on,
            )
        ],
        "references": [
            {"kind": each.kind, "object": str(each.object_id)}
            for each in _rows_of(
                db,
                PlanningReference,
                PlanningReference.project_id,
                pid,
                PlanningReference.created_at,
            )
        ],
        "info_sheet": _info_sheet(db, project),
    }


def _info_sheet(db: Session, project: PlanningProject) -> dict[str, Any] | None:
    """Describes the info sheet of a project (#607), its picture by the id of the document.

    :param db: Database session.
    :param project: The project.
    :return: Texts, contact, switches and picture; ``None`` while the project uses the defaults.
    """
    row = info_sheets.sheet_row(db, project)
    if row is None:
        return None
    names = (
        *info_sheets.TEXT_FIELDS,
        "contact_name",
        "contact_phone",
        "show_setup_days",
        "show_team",
        "show_pledges",
        "show_tentative",
    )
    return {**{name: getattr(row, name) for name in names}, "image": _id(row.image_id)}


def export_group(db: Session, group: Group) -> dict[str, Any]:
    """Describes the planning of a group: projects, contacts, helpers, settings and templates.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible description; ids are those of this installation, the import maps
        them.
    """
    members = db.execute(
        select(Membership.id, User.display_name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id)
        .order_by(Membership.id)
    ).all()
    settings = db.get(PlanningSettings, group.id)
    projects = db.scalars(
        select(PlanningProject)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.created_at, PlanningProject.id)
    ).all()
    templates = db.scalars(
        select(PlanningTemplate)
        .where(PlanningTemplate.group_id == group.id)
        .order_by(PlanningTemplate.created_at, PlanningTemplate.id)
    ).all()
    return {
        "members": [{"id": str(row[0]), "name": row[1]} for row in members],
        "settings": {
            "helper_retention_years": settings.helper_retention_years,
            # Default texts of printed sheets (#607), by kind
            "print_texts": settings.print_texts or {},
        }
        if settings is not None
        else {},
        "contacts": [
            {
                "id": str(each.id),
                "name": each.name,
                "company": each.company,
                "phone": each.phone,
                "email": each.email,
                "note": each.note,
            }
            for each in _rows_of(
                db, PlanningContact, PlanningContact.group_id, group.id, PlanningContact.name
            )
        ],
        "people": [
            {
                "id": str(each.id),
                "first_name": each.first_name,
                "last_name": each.last_name,
                "phone": each.phone,
                "email": each.email,
                "circle": each.circle,
                "affiliation": each.affiliation,
                "note": each.note,
                "member": _id(each.membership_id),
                "archived": each.archived,
            }
            for each in _rows_of(
                db, PlanningPerson, PlanningPerson.group_id, group.id, PlanningPerson.last_name
            )
        ],
        "projects": [_project_data(db, project) for project in projects],
        # Slip templates of the list to bring (#608); their pictures travel as files
        "slip_templates": [
            {
                "id": str(each.id),
                "name": each.name,
                "title": each.title,
                "body": each.body,
                "ingredients": list(each.ingredients or []),
            }
            for each in bring_slips.slip_templates(db, group)
        ],
        "templates": [
            {
                "id": str(template.id),
                "source_project": _id(template.source_project_id),
                # The template file of #448, checked again like an upload on import
                "document": json.loads(write_file(read_template(db, template))),
            }
            for template in templates
        ],
    }


# --- Reading the archive --------------------------------------------------------------------


def _entries(data: Any, key: str) -> list[dict[str, Any]]:
    """Reads a list of entries of the archive, leaving out what is no object.

    :param data: An object of the archive.
    :param key: Name of the list.
    :return: The entries that are objects.
    """
    value = data.get(key) if isinstance(data, dict) else None
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _text(value: Any, limit: int = MAX_NAME) -> str | None:
    """Reads an optional text of the archive; the service checks its length.

    :param value: Value from ``export.json``.
    :param limit: Longest text read, longer ones are cut so a huge value costs nothing.
    :return: The text, ``None`` for empty values.
    :raises TypeError: for something that is no text.
    :raises ValueError: for a text with a NUL character, which Postgres cannot store.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(value)
    if "\x00" in value:
        raise ValueError(value)
    return value[: limit + 1] or None


def _day(value: Any) -> date | None:
    """Parses an ISO day of the archive.

    :param value: ``YYYY-MM-DD`` or empty.
    :return: The day, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return date.fromisoformat(str(value)) if value else None


def _clock(value: Any) -> time | None:
    """Parses a time of day of the archive.

    :param value: ``HH:MM`` or ``HH:MM:SS`` or empty.
    :return: The time, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return time.fromisoformat(str(value)) if value else None


def _moment(value: Any) -> datetime | None:
    """Parses an ISO timestamp of the archive, keeping only ones with a zone.

    :param value: Timestamp or empty.
    :return: The timestamp, ``None`` when empty or without a zone.
    :raises ValueError: for a broken timestamp.
    """
    if not value:
        return None
    moment = datetime.fromisoformat(str(value))
    return moment if moment.tzinfo is not None else None


def _whole(value: Any, low: int, high: int, default: int | None = None) -> int | None:
    """Reads a whole number of the archive within bounds.

    :param value: Number or empty.
    :param low: Smallest number allowed.
    :param high: Largest number allowed.
    :param default: Number for an empty value.
    :return: The number, ``default`` when empty.
    :raises ValueError: for a number outside the bounds or something that is no number.
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(value)
    if not low <= value <= high:
        raise ValueError(value)
    return value


def _reason(error: Exception) -> str:
    """Words why an entry of the archive was left out.

    :param error: The error of the check.
    :return: The German message of the service, or a general one.
    """
    if isinstance(error, PlanningError | AttachmentFileError):
        return str(error)
    return _("ungültige Angaben.")


def _attempt[T](db: Session, notes: list[str], label: str, write: Callable[[], T]) -> T | None:
    """Writes one entry of the archive in a savepoint of its own.

    :param db: Database session.
    :param notes: Collects what could not be taken over.
    :param label: German name of the entry for the note, e.g. ``Aufgabe „Bühne“``.
    :param write: Writes the entry; raises for one that does not fit.
    :return: What ``write`` returned, ``None`` when the entry was left out with a note.
    """
    try:
        with db.begin_nested():
            result = write()
            db.flush()
            return result
    except BROKEN as error:
        notes.append(_("{label} übersprungen: {reason}").format(label=label, reason=_reason(error)))
        return None


def _quoted(value: Any) -> str:
    """Names an entry of the archive in a note, short and safe.

    :param value: Its name or title.
    :return: The name in German quotation marks, at most 80 characters.
    """
    return f"„{str(value or '')[:80]}“"


class _Import:
    """The state of the import of one group: new ids by the id in the export, members, notes.

    :param db: Database session.
    :param group: The new group.
    :param objects: New ids of the account, filled for the history and the files.
    :param notes: Collects what could not be taken over.
    :param data: The part of the group as the export wrote it.
    """

    def __init__(
        self, db: Session, group: Group, objects: Objects, notes: list[str], data: dict[str, Any]
    ) -> None:
        self.db = db
        self.group = group
        self.objects = objects
        self.notes = notes
        self.members = self._members(_entries(data, "members"))
        self.contacts: dict[str, uuid.UUID] = {}
        self.people: dict[str, uuid.UUID] = {}
        self.projects: dict[str, PlanningProject] = {}
        self.templates: dict[str, uuid.UUID] = {}
        # Feedback entries by their id in the export, for the templates they changed (#620)
        self.feedback: dict[str, PlanningFeedback] = {}
        self.slip_templates: dict[str, uuid.UUID] = {}
        # Areas of the shift plans, for the cash registers (#698) and the drinks (#1005)
        self.areas: dict[str, uuid.UUID] = {}

    def _members(self, exported: list[dict[str, Any]]) -> dict[str, uuid.UUID]:
        """Links the members of the export to memberships of the new group with the same name.

        :param exported: ``members`` of the export: id and display name.
        :return: New membership by the id in the export; a name several members share links
            none.
        """
        rows = self.db.execute(
            select(Membership.id, User.display_name)
            .join(User, User.id == Membership.user_id)
            .where(Membership.group_id == self.group.id)
        ).all()
        counts = Counter(name.casefold() for _id, name in rows)
        by_name = {name.casefold(): mid for mid, name in rows if counts[name.casefold()] == 1}
        found = {}
        for entry in exported:
            name = entry.get("name")
            if isinstance(name, str) and name.casefold() in by_name and entry.get("id"):
                found[str(entry["id"])] = by_name[name.casefold()]
        return found

    def member(self, value: Any) -> uuid.UUID | None:
        """Finds the new membership of a member of the export.

        :param value: Membership id in the export, or empty.
        :return: The new membership, ``None`` when it did not come along.
        """
        return self.members.get(str(value)) if value else None

    def person(self, value: Any) -> Person:
        """Turns a person of the export into a member or a name in free text.

        :param value: ``{"member": …, "name": …}`` as ``_who`` writes it.
        :return: The person for the service; without a member the name as the plan showed it.
        :raises TypeError: for something that is no such object or a name that is no text.
        """
        if value is None:
            return Person()
        if not isinstance(value, dict):
            raise TypeError(value)
        membership = self.member(value.get("member"))
        if membership is not None:
            return Person(membership_id=membership)
        return Person(name=_text(value.get("name")))


# --- Import: group-wide parts ---------------------------------------------------------------


def _import_settings(run: _Import, data: dict[str, Any]) -> None:
    """Takes over the settings of the module: years of the card index, texts of printed sheets.

    :param run: The import of the group.
    :param data: The part of the group.
    """
    settings = data.get("settings")
    texts = settings.get("print_texts") if isinstance(settings, dict) else None
    known = {kind.key for kind in print_templates.PRINT_KINDS}
    for key, values in texts.items() if isinstance(texts, dict) else ():
        if key not in known or not isinstance(values, dict):
            continue
        _attempt(
            run.db,
            run.notes,
            _("Druckvorlage"),
            lambda key=key, values=values: print_templates.set_group_texts(
                run.db,
                run.group,
                key,
                {k: _text(v, print_templates.MAX_TEXT) for k, v in values.items()},
            ),
        )
    years = settings.get("helper_retention_years") if isinstance(settings, dict) else None
    if years is None:
        return
    _attempt(
        run.db,
        run.notes,
        _("Einstellung der Helferkartei"),
        lambda: helpers.set_retention_years(
            run.db, run.group, _whole(years, 1, helpers.MAX_RETENTION_YEARS)
        ),
    )


def _import_contacts(run: _Import, data: dict[str, Any]) -> None:
    """Creates the contacts of the group, checked like the form.

    :param run: The import of the group.
    :param data: The part of the group.
    """
    for entry in _entries(data, "contacts"):
        contact = _attempt(
            run.db,
            run.notes,
            _("Kontakt {name}").format(name=_quoted(entry.get("name"))),
            lambda entry=entry: contacts.create_contact(
                run.db,
                run.group,
                contacts.ContactValues(
                    name=_text(entry.get("name")) or "",
                    company=_text(entry.get("company")),
                    phone=_text(entry.get("phone"), contacts.MAX_PHONE),
                    email=_text(entry.get("email"), contacts.MAX_EMAIL),
                    note=_text(entry.get("note"), notes.MAX_TEXT),
                ),
            ),
        )
        if contact is not None and entry.get("id") is not None:
            run.contacts[str(entry["id"])] = contact.id


def _import_people(run: _Import, data: dict[str, Any]) -> None:
    """Creates the card index of helpers, linking members by name.

    A circle the list of the group does not have (the core imported the lists before) is dropped
    with a note, the person stays.

    :param run: The import of the group.
    :param data: The part of the group.
    """
    linked: set[uuid.UUID] = set()
    for entry in _entries(data, "people"):
        label = _("Person {name} der Helferkartei").format(name=_quoted(entry.get("last_name")))

        def write(entry: dict[str, Any] = entry, label: str = label) -> PlanningPerson:
            values = helpers.PersonValues(
                last_name=_text(entry.get("last_name"), helpers.MAX_PERSON_NAME) or "",
                first_name=_text(entry.get("first_name"), helpers.MAX_PERSON_NAME),
                phone=_text(entry.get("phone"), contacts.MAX_PHONE),
                email=_text(entry.get("email"), contacts.MAX_EMAIL),
                circle=_text(entry.get("circle")),
                affiliation=_text(entry.get("affiliation")),
                note=_text(entry.get("note"), notes.MAX_TEXT),
                archived=entry.get("archived") is True,
            )
            try:
                with run.db.begin_nested():
                    person = helpers.create_person(run.db, run.group, values)
            except PlanningError as error:
                if error.field != "circle":
                    raise
                run.notes.append(
                    _("Kreis von {label} gibt es hier nicht: {circle}.").format(
                        label=label, circle=_quoted(values.circle)
                    )
                )
                person = helpers.create_person(run.db, run.group, replace(values, circle=None))
            membership = run.member(entry.get("member"))
            if membership is not None and membership not in linked:
                linked.add(membership)
                person.membership_id = membership
            return person

        person = _attempt(run.db, run.notes, label, write)
        if person is not None and entry.get("id") is not None:
            run.people[str(entry["id"])] = person.id
            run.objects[(PERSON_KIND, str(entry["id"]))] = person.id


def _import_slip_templates(run: _Import, data: dict[str, Any]) -> None:
    """Creates the slip templates of the list to bring (#608), checked like the form.

    Their pictures follow in ``import_files``.

    :param run: The import of the group.
    :param data: The part of the group.
    """
    for entry in _entries(data, "slip_templates"):
        raw = entry.get("ingredients")

        def write(entry: dict[str, Any] = entry, raw: Any = raw) -> PlanningBringSlipTemplate:
            ingredients = tuple(
                bring_slips.Ingredient(
                    name=str(item.get("name") or ""), variety=item.get("variety") is True
                )
                for item in (raw if isinstance(raw, list) else [])
                if isinstance(item, dict)
            )
            return bring_slips.create_slip_template(
                run.db,
                run.group,
                bring_slips.SlipTemplateValues(
                    name=_text(entry.get("name")) or "",
                    title=_text(entry.get("title")),
                    body=_text(entry.get("body"), print_templates.MAX_TEXT),
                    ingredients=ingredients,
                ),
            )

        template = _attempt(
            run.db,
            run.notes,
            _("Zettelvorlage {name}").format(name=_quoted(entry.get("name"))),
            write,
        )
        if template is not None and entry.get("id") is not None:
            run.slip_templates[str(entry["id"])] = template.id


def _slip_numbers(value: Any) -> list[int]:
    """Reads the slip numbers of a pledge of the archive (#608).

    :param value: The list as the export wrote it.
    :return: The distinct whole numbers from 1, ascending; anything else is left out.
    """
    if not isinstance(value, list):
        return []
    # Up to the largest value of the integer column
    return sorted(
        {
            each
            for each in value
            if isinstance(each, int) and not isinstance(each, bool) and 0 < each < 2**31
        }
    )


def _import_templates(run: _Import, data: dict[str, Any]) -> None:
    """Creates the templates of the group from their template files, checked like an upload.

    :param run: The import of the group.
    :param data: The part of the group.
    """
    for entry in _entries(data, "templates"):
        document = entry.get("document")
        name = document.get("name") if isinstance(document, dict) else None

        def write(document: Any = document) -> PlanningTemplate:
            plan = read_file(json.dumps(document).encode("utf-8"))
            return create_template(run.db, run.group, plan)

        template = _attempt(
            run.db, run.notes, _("Vorlage {name}").format(name=_quoted(name)), write
        )
        if template is None:
            continue
        if entry.get("id") is not None:
            run.templates[str(entry["id"])] = template.id
        source = run.projects.get(str(entry.get("source_project")))
        template.source_project_id = source.id if source is not None else None


# --- Import: projects -----------------------------------------------------------------------


def _new_project(run: _Import, entry: dict[str, Any]) -> PlanningProject:
    """Checks the head of a project of the archive and creates it.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :return: The new project, flushed.
    :raises PlanningError: for a value the form refuses; other errors of ``BROKEN`` likewise.
    """
    project = PlanningProject(id=uuid.uuid4(), group_id=run.group.id)
    _apply_project(
        run.db,
        run.group,
        project,
        ProjectValues(
            name=_text(entry.get("name")) or "",
            kind=ProjectKind(str(entry.get("kind"))),
            description=_text(entry.get("description"), notes.MAX_TEXT),
            location=_text(entry.get("location")),
            starts_on=_day(entry.get("starts_on")),
            ends_on=_day(entry.get("ends_on")),
            event_starts_on=_day(entry.get("event_starts_on")),
            event_ends_on=_day(entry.get("event_ends_on")),
            status=ProjectStatus(str(entry.get("status"))),
            lead=run.person(entry.get("lead")),
            closed_on=_day(entry.get("closed_on")),
        ),
    )
    project.lead_role = _text(entry.get("lead_role"))
    if project.lead_role is not None and len(project.lead_role) > MAX_NAME:
        raise PlanningError(_("Die Funktion der Projektleitung ist zu lang."), "lead_role")
    created_at = _moment(entry.get("created_at"))
    if created_at is not None:
        project.created_at = created_at
    run.db.add(project)
    run.db.flush()
    review = _text(entry.get("review"), notes.MAX_TEXT)
    if review is not None:
        notes.set_review(run.db, project, review, None)
        project.review_updated_at = (
            _moment(entry.get("review_updated_at")) or project.review_updated_at
        )
    return project


def _role(value: Any) -> str | None:
    """Reads the function of a responsible person as a template names it.

    :param value: Text or empty.
    :return: The function, ``None`` for none.
    :raises PlanningError: when it is too long.
    """
    role = _text(value)
    if role is not None and len(role.strip()) > MAX_NAME:
        raise PlanningError(
            _("Die Funktion darf höchstens {max} Zeichen lang sein.").format(max=MAX_NAME), "role"
        )
    return role.strip() if role else None


def _import_project(run: _Import, entry: dict[str, Any]) -> None:
    """Creates one project of the archive with everything in it.

    The head is checked first; a project whose head does not fit is left out whole. Every other
    entry is checked on its own, so one broken task costs only that task.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    """
    name = _quoted(entry.get("name"))
    project = _attempt(
        run.db, run.notes, _("Projekt {name}").format(name=name), lambda: _new_project(run, entry)
    )
    if project is None:
        return
    if entry.get("id") is not None:
        run.projects[str(entry["id"])] = project
        run.objects[(PROJECT_KIND, str(entry["id"]))] = project.id
    # Imported here: the services of the registers need the module registry, which loads this file
    from tutti.modules.organisation.cash_transfer import import_registers
    from tutti.modules.organisation.drink_transfer import import_drinks

    db, group = run.db, run.group
    prefix = _("Projekt {name}:").format(name=name)

    packages: dict[str, uuid.UUID] = {}
    for item in _entries(entry, "packages"):

        def write_package(item: dict[str, Any] = item) -> PlanningPackage:
            package = PlanningPackage(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                position=_whole(item.get("position"), 0, MAX_POSITION, 0),
            )
            _apply_package(
                db,
                group,
                package,
                PackageValues(
                    name=_text(item.get("name")) or "",
                    description=_text(item.get("description"), notes.MAX_TEXT),
                    assignee=run.person(item.get("assignee")),
                    starts_on=_day(item.get("starts_on")),
                    ends_on=_day(item.get("ends_on")),
                ),
            )
            package.assignee_role = _role(item.get("assignee_role"))
            db.add(package)
            return package

        package = _attempt(
            db,
            run.notes,
            _("{prefix} Arbeitspaket {name}").format(prefix=prefix, name=_quoted(item.get("name"))),
            write_package,
        )
        if package is not None and item.get("id") is not None:
            packages[str(item["id"])] = package.id

    def package_of(value: Any) -> uuid.UUID | None:
        """Finds the new work package; an unknown one leaves the entry in the project.

        :param value: Id of the package in the export.
        :return: The new package or ``None``.
        """
        return packages.get(str(value)) if value else None

    tasks: dict[str, PlanningTask] = {}
    for item in _entries(entry, "tasks"):

        def write_task(item: dict[str, Any] = item) -> PlanningTask:
            task = PlanningTask(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                position=_whole(item.get("position"), 0, MAX_POSITION, 0),
            )
            _apply_task(
                db,
                group,
                project,
                task,
                TaskValues(
                    title=_text(item.get("title")) or "",
                    description=_text(item.get("description"), notes.MAX_TEXT),
                    package_id=package_of(item.get("package")),
                    assignee=run.person(item.get("assignee")),
                    starts_on=_day(item.get("starts_on")),
                    start_time=_clock(item.get("start_time")),
                    due_on=_day(item.get("due_on")),
                    due_time=_clock(item.get("due_time")),
                    priority=TaskPriority(str(item.get("priority") or "normal")),
                ),
            )
            task.assignee_role = _role(item.get("assignee_role"))
            task.status = TaskStatus(str(item.get("status") or "open"))
            if task.status == TaskStatus.DONE:
                task.completed_at = _moment(item.get("completed_at"))
            created_at = _moment(item.get("created_at"))
            if created_at is not None:
                task.created_at = created_at
            db.add(task)
            return task

        task = _attempt(
            db,
            run.notes,
            _("{prefix} Aufgabe {name}").format(prefix=prefix, name=_quoted(item.get("title"))),
            write_task,
        )
        if task is not None and item.get("id") is not None:
            tasks[str(item["id"])] = task
            run.objects[(TASK_KIND, str(item["id"]))] = task.id

    milestones: dict[str, PlanningMilestone] = {}
    for item in _entries(entry, "milestones"):

        def write_milestone(item: dict[str, Any] = item) -> PlanningMilestone:
            milestone = PlanningMilestone(id=uuid.uuid4(), group_id=group.id, project_id=project.id)
            _apply_milestone(
                db,
                project,
                milestone,
                MilestoneValues(
                    name=_text(item.get("name")) or "",
                    due_on=_day(item.get("due_on")),  # type: ignore[arg-type]
                    due_time=_clock(item.get("due_time")),
                    package_id=package_of(item.get("package")),
                ),
            )
            reached = _day(item.get("reached_on"))
            if reached is not None and reached > today():
                raise PlanningError(_("Das Datum darf nicht in der Zukunft liegen."), "reached_on")
            milestone.reached_on = reached
            db.add(milestone)
            return milestone

        milestone = _attempt(
            db,
            run.notes,
            _("{prefix} Meilenstein {name}").format(prefix=prefix, name=_quoted(item.get("name"))),
            write_milestone,
        )
        if milestone is not None and item.get("id") is not None:
            milestones[str(item["id"])] = milestone
            run.objects[(MILESTONE_KIND, str(item["id"]))] = milestone.id

    _import_dependencies(run, entry, prefix, tasks, milestones)
    _import_checklists(run, entry, project, prefix, package_of)
    _import_notes(run, entry, project, prefix, package_of)
    _import_contact_links(run, entry, project, prefix)
    _import_requests(run, entry, project, prefix)
    run.areas = {}
    shift_ids = _import_shift_plan(run, entry, project, prefix)
    _import_feedback(
        run,
        entry,
        project,
        prefix,
        package_of,
        {old: task.id for old, task in tasks.items()},
        shift_ids,
    )
    import_registers(run, entry, project, prefix, run.areas)
    import_drinks(run, entry, project, prefix, run.areas)


def _import_dependencies(
    run: _Import,
    entry: dict[str, Any],
    prefix: str,
    tasks: dict[str, PlanningTask],
    milestones: dict[str, PlanningMilestone],
) -> None:
    """Lets tasks and milestones wait for each other again, checked for cycles.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param prefix: Start of every note, names the project.
    :param tasks: New tasks by the id in the export.
    :param milestones: New milestones by the id in the export.
    """
    wanted: dict[tuple[str, str], list[DependencyRef]] = {}
    lost = 0
    for item in _entries(entry, "dependencies"):
        waiting = (
            ("task", str(item["task"]))
            if item.get("task")
            else ("milestone", str(item.get("milestone")))
        )
        before = (tasks.get(str(item["after_task"])) if item.get("after_task") else None) or (
            milestones.get(str(item["after_milestone"])) if item.get("after_milestone") else None
        )
        found = tasks.get(waiting[1]) if waiting[0] == "task" else milestones.get(waiting[1])
        if found is None or before is None:
            lost += 1
            continue
        kind = DependencyKind.TASK if isinstance(before, PlanningTask) else DependencyKind.MILESTONE
        wanted.setdefault(waiting, []).append(DependencyRef(kind, before.id))
    for (kind, old), refs in wanted.items():
        item = tasks[old] if kind == "task" else milestones[old]
        label = item.title if isinstance(item, PlanningTask) else item.name
        _attempt(
            run.db,
            run.notes,
            _("{prefix} „wartet auf“ von {name}").format(prefix=prefix, name=_quoted(label)),
            lambda item=item, refs=refs: set_dependencies(run.db, item, refs),
        )
    if lost:
        run.notes.append(
            ngettext(
                "{prefix} {num} Abhängigkeit ohne übernommene Aufgabe übersprungen.",
                "{prefix} {num} Abhängigkeiten ohne übernommene Aufgabe übersprungen.",
                lost,
            ).format(prefix=prefix, num=lost)
        )


def _import_checklists(
    run: _Import,
    entry: dict[str, Any],
    project: PlanningProject,
    prefix: str,
    package_of: Callable[[Any], uuid.UUID | None],
) -> None:
    """Creates the checklists of a project with their items and ticks.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :param package_of: Finds the new work package by its id in the export.
    """
    db, group = run.db, run.group
    for data in _entries(entry, "checklists"):

        def write_list(data: dict[str, Any] = data) -> PlanningChecklist:
            checklist = checklists.create_checklist(
                db,
                group,
                project,
                checklists.ChecklistValues(
                    name=_text(data.get("name")) or "", package_id=package_of(data.get("package"))
                ),
            )
            checklist.position = _whole(data.get("position"), 0, MAX_POSITION, checklist.position)
            return checklist

        checklist = _attempt(
            db,
            run.notes,
            _("{prefix} Checkliste {name}").format(prefix=prefix, name=_quoted(data.get("name"))),
            write_list,
        )
        if checklist is None:
            continue
        for item in _entries(data, "items"):

            def write_item(
                item: dict[str, Any] = item, checklist: PlanningChecklist = checklist
            ) -> PlanningChecklistItem:
                row = PlanningChecklistItem(
                    id=uuid.uuid4(),
                    group_id=group.id,
                    checklist_id=checklist.id,
                    position=_whole(item.get("position"), 0, MAX_POSITION, 0),
                )
                checklists._apply_item(  # noqa: SLF001
                    db,
                    group,
                    row,
                    checklists.ItemValues(
                        title=_text(item.get("title")) or "",
                        assignee=run.person(item.get("assignee")),
                        at_time=_clock(item.get("at_time")),
                    ),
                )
                row.assignee_role = _role(item.get("assignee_role"))
                checked_at = _moment(item.get("checked_at"))
                # A tick from the future would sort before every real one: it counts as now
                row.checked_at = min(checked_at, utc_now()) if checked_at else None
                db.add(row)
                return row

            _attempt(
                db,
                run.notes,
                _("{prefix} Checklistenpunkt {name}").format(
                    prefix=prefix, name=_quoted(item.get("title"))
                ),
                write_item,
            )


def _import_notes(
    run: _Import,
    entry: dict[str, Any],
    project: PlanningProject,
    prefix: str,
    package_of: Callable[[Any], uuid.UUID | None],
) -> None:
    """Creates the notes of a project with their day and author's name.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :param package_of: Finds the new work package by its id in the export.
    """
    for data in _entries(entry, "notes"):

        def write(data: dict[str, Any] = data) -> PlanningNote:
            note = notes.create_note(
                run.db,
                run.group,
                project,
                notes.NoteValues(
                    title=_text(data.get("title")) or "",
                    body=_text(data.get("body"), notes.MAX_TEXT),
                    noted_on=_day(data.get("noted_on")),
                    package_id=package_of(data.get("package")),
                ),
                None,
            )
            author = _text(data.get("author_name"))
            note.author_name = author.strip()[:MAX_NAME] if author else None
            note.created_at = _moment(data.get("created_at")) or note.created_at
            return note

        _attempt(
            run.db,
            run.notes,
            _("{prefix} Notiz {name}").format(prefix=prefix, name=_quoted(data.get("title"))),
            write,
        )


def _import_contact_links(
    run: _Import, entry: dict[str, Any], project: PlanningProject, prefix: str
) -> None:
    """Links the contacts of the group to a project; a deleted contact keeps its role.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    """
    for data in _entries(entry, "contacts"):
        contact = run.contacts.get(str(data.get("contact"))) if data.get("contact") else None

        def write(data: dict[str, Any] = data, contact: uuid.UUID | None = contact) -> Any:
            role = _text(data.get("role"))
            if contact is not None:
                return contacts.link_contact(run.db, run.group, project, contact, role)
            if data.get("contact"):
                raise PlanningError(_("Den Kontakt gibt es im Export nicht."), "contact_id")
            # A link whose contact was deleted before the export keeps its role, anonymised
            role = contacts._text(role, "role", _("Die Rolle"), MAX_NAME)  # noqa: SLF001
            link = PlanningContactLink(
                id=uuid.uuid4(), group_id=run.group.id, project_id=project.id, role=role
            )
            run.db.add(link)
            return link

        _attempt(
            run.db,
            run.notes,
            _("{prefix} Kontakt {name}").format(prefix=prefix, name=_quoted(data.get("role"))),
            write,
        )


def _import_requests(
    run: _Import, entry: dict[str, Any], project: PlanningProject, prefix: str
) -> None:
    """Creates the helper requests of a project with their answers.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    """
    for data in _entries(entry, "requests"):

        def write(data: dict[str, Any] = data) -> PlanningRequest:
            old_person = data.get("person")
            person = run.people.get(str(old_person)) if old_person else None
            if old_person and person is None:
                raise PlanningError(_("Die Person gibt es in der Helferkartei nicht."), "person_id")
            asker = data.get("requested_by")
            asker = asker if isinstance(asker, dict) else {}
            request = PlanningRequest(
                id=uuid.uuid4(), group_id=run.group.id, project_id=project.id, person_id=person
            )
            helpers._apply_request(  # noqa: SLF001
                run.db,
                run.group,
                request,
                helpers.RequestValues(
                    status=RequestStatus(str(data.get("status") or "open")),
                    note=_text(data.get("note"), notes.MAX_TEXT),
                    shifts=_whole(data.get("shifts"), 0, helpers.MAX_SHIFTS),
                    wishes=_text(data.get("wishes"), notes.MAX_TEXT),
                    requested_by_membership_id=run.member(asker.get("member")),
                    requested_on=_day(data.get("requested_on")),
                ),
                None,
            )
            if request.requested_by_membership_id is None:
                name = _text(asker.get("name"))
                request.requested_by_name = name.strip()[:MAX_NAME] if name else None
            run.db.add(request)
            return request

        request = _attempt(
            run.db, run.notes, _("{prefix} Helfer-Anfrage").format(prefix=prefix), write
        )
        if request is not None and data.get("id") is not None:
            run.objects[(REQUEST_KIND, str(data["id"]))] = request.id


def _import_shift_plan(
    run: _Import, entry: dict[str, Any], project: PlanningProject, prefix: str
) -> dict[str, uuid.UUID]:
    """Creates the shift plan (#541) and the list to bring (#544) of a project.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :return: New shifts by their id in the export, for the feedback entries naming them (#620).
    """
    shift_ids: dict[str, uuid.UUID] = {}
    db, group = run.db, run.group
    days: dict[str, uuid.UUID] = {}
    for data in _entries(entry, "shift_days"):
        day = _attempt(
            db,
            run.notes,
            _("{prefix} Tag {name} des Schichtplans").format(
                prefix=prefix, name=_quoted(data.get("day"))
            ),
            lambda data=data: shifts.create_day(
                db,
                group,
                project,
                shifts.DayValues(
                    day=_day(data.get("day")),
                    kind=ShiftDayKind(str(data.get("kind") or "event")),
                    title=_text(data.get("title")),
                ),
            ),
        )
        if day is not None and data.get("id") is not None:
            days[str(data["id"])] = day.id
    areas: dict[str, uuid.UUID] = {}
    for data in _entries(entry, "shift_areas"):
        area = _attempt(
            db,
            run.notes,
            _("{prefix} Bereich {name} des Schichtplans").format(
                prefix=prefix, name=_quoted(data.get("name"))
            ),
            lambda data=data: shifts.create_area(
                db,
                group,
                project,
                shifts.AreaValues(
                    name=_text(data.get("name")) or "",
                    position=_whole(data.get("position"), 0, 999),
                    color=_text(data.get("color"), 16),
                    location=_text(data.get("location")),
                    hint=_text(data.get("hint"), shifts.MAX_HINT),
                ),
            ),
        )
        if area is not None and data.get("id") is not None:
            areas[str(data["id"])] = area.id
            run.areas[str(data["id"])] = area.id

    def ref(found: dict[str, uuid.UUID], value: Any) -> uuid.UUID | None:
        """Finds a new day or area by its id in the export.

        :param found: New ids by the id in the export.
        :param value: Id in the export or empty.
        :return: The new id, ``None`` when it did not come along.
        """
        return found.get(str(value)) if value else None

    for data in _entries(entry, "shifts"):
        shift = _attempt(
            db,
            run.notes,
            _("{prefix} Schicht {name}").format(prefix=prefix, name=_quoted(data.get("starts_at"))),
            lambda data=data: shifts.create_shift(
                db,
                group,
                project,
                shifts.ShiftValues(
                    area_id=ref(areas, data.get("area")),
                    day_id=ref(days, data.get("day")),
                    starts_at=_clock(data.get("starts_at")),
                    ends_at=_clock(data.get("ends_at")),
                    until_close=data.get("until_close") is True,
                    needed=_whole(data.get("needed"), 1, shifts.MAX_NEEDED, 1),
                    label=_text(data.get("label")),
                ),
            ),
        )
        if shift is None:
            continue
        if data.get("id") is not None:
            shift_ids[str(data["id"])] = shift.id
        for place in _entries(data, "assignments"):

            def write_place(place: dict[str, Any] = place, shift: PlanningShift = shift) -> Any:
                assignment = PlanningShiftAssignment(
                    id=uuid.uuid4(),
                    group_id=group.id,
                    shift_id=shift.id,
                    # Set first: an archived person may keep a place they had (new=False)
                    person_id=ref(run.people, place.get("person")),
                )
                if place.get("person") and assignment.person_id is None:
                    raise PlanningError(_("Die Person gibt es in der Helferkartei nicht."))
                shifts._apply_assignment(  # noqa: SLF001
                    db,
                    group,
                    shift,
                    assignment,
                    shifts.AssignmentValues(
                        person_id=assignment.person_id,
                        placeholder=_text(place.get("placeholder")),
                        places=_whole(place.get("places"), 1, shifts.MAX_PLACES, 1),
                        starts_at=_clock(place.get("starts_at")),
                        ends_at=_clock(place.get("ends_at")),
                        tentative=place.get("tentative") is True,
                    ),
                )
                db.add(assignment)
                return assignment

            _attempt(
                db, run.notes, _("{prefix} Platz einer Schicht").format(prefix=prefix), write_place
            )
    for data in _entries(entry, "shift_roles"):

        def write_role(data: dict[str, Any] = data) -> PlanningShiftRole:
            membership = run.member(data.get("member"))
            role = _text(data.get("role"))
            person = ref(run.people, data.get("person"))
            if data.get("person") and person is None:
                raise PlanningError(_("Die Person gibt es in der Helferkartei nicht."))
            return shifts.create_role(
                db,
                group,
                project,
                shifts.RoleValues(
                    day_id=ref(days, data.get("day")),
                    kind=ShiftRoleKind(str(data.get("kind") or "lead")),
                    area_id=ref(areas, data.get("area")),
                    person_id=person,
                    membership_id=membership,
                    role=role,
                ),
                # Nobody named: the person was deleted from the card index or the member did not
                # come along, the duty stays as "Person gelöscht"
                anonymous=True,
            )

        _attempt(
            db,
            run.notes,
            _("{prefix} Dienst {name}").format(prefix=prefix, name=_quoted(data.get("role"))),
            write_role,
        )
    for data in _entries(entry, "bring"):
        category = _attempt(
            db,
            run.notes,
            _("{prefix} Mitbringliste {name}").format(
                prefix=prefix, name=_quoted(data.get("name"))
            ),
            lambda data=data: bring.create_category(
                db,
                group,
                project,
                bring.CategoryValues(
                    day_id=ref(days, data.get("day")),
                    name=_text(data.get("name")) or "",
                    needed=_whole(data.get("needed"), 0, bring.MAX_NEEDED, 0),
                    position=_whole(data.get("position"), 0, MAX_POSITION),
                    slip_template_id=ref(run.slip_templates, data.get("slip_template")),
                    drop_off_place=_text(data.get("drop_off_place")),
                    drop_off_from=_clock(data.get("drop_off_from")),
                ),
            ),
        )
        if category is None:
            continue
        # Numbers already printed stay with their pledges (#608); the counter goes on behind the
        # highest of them, so no number is given twice
        given: list[int] = []
        for pledge in _entries(data, "pledges"):

            def write_pledge(
                pledge: dict[str, Any] = pledge,
                category: PlanningBringCategory = category,
                given: list[int] = given,
            ) -> PlanningBringPledge:
                person = ref(run.people, pledge.get("person"))
                if pledge.get("person") and person is None:
                    raise PlanningError(_("Die Person gibt es in der Helferkartei nicht."))
                name = _text(pledge.get("name"))
                row = PlanningBringPledge(
                    id=uuid.uuid4(), group_id=group.id, category_id=category.id
                )
                bring._apply_pledge(  # noqa: SLF001
                    db,
                    group,
                    row,
                    bring.PledgeValues(
                        person_id=person,
                        name=name,
                        variety=_text(pledge.get("variety")),
                        quantity=_whole(pledge.get("quantity"), 1, bring.MAX_QUANTITY, 1),
                        hint=_text(pledge.get("hint")),
                        tentative=pledge.get("tentative") is True,
                    ),
                    # Neither person nor name: the person was deleted from the card index, the
                    # pledge still counts
                    anonymous=True,
                )
                numbers = [
                    each for each in _slip_numbers(pledge.get("slip_numbers")) if each not in given
                ]
                row.slip_numbers = numbers[: row.quantity]
                db.add(row)
                return row

            row = _attempt(
                db,
                run.notes,
                _("{prefix} Zusage der Mitbringliste").format(prefix=prefix),
                write_pledge,
            )
            if row is not None:
                given.extend(row.slip_numbers)
        counter = _whole(data.get("next_slip_number"), 1, 2**31 - 1, 1) or 1
        category.next_slip_number = max(counter, max(given, default=0) + 1)
    sheet = entry.get("info_sheet")
    if isinstance(sheet, dict):
        _attempt(
            db,
            run.notes,
            _("{prefix} Infozettel").format(prefix=prefix),
            lambda: info_sheets.save_sheet(
                db,
                group,
                project,
                info_sheets.SheetValues(
                    **{
                        name: _text(sheet.get(name), print_templates.MAX_TEXT)
                        for name in info_sheets.TEXT_FIELDS
                    },
                    contact_name=_text(sheet.get("contact_name")),
                    contact_phone=_text(sheet.get("contact_phone"), info_sheets.MAX_PHONE),
                    show_setup_days=sheet.get("show_setup_days") is not False,
                    show_team=sheet.get("show_team") is not False,
                    show_pledges=sheet.get("show_pledges") is not False,
                    show_tentative=sheet.get("show_tentative") is not False,
                ),
            ),
        )
    return shift_ids


def _applied_change(value: Any) -> dict[str, object] | None:
    """Reads the stored change of a template of a feedback entry, small and plain.

    :param value: ``applied_change`` of the archive.
    :return: The object, ``None`` for something else or one too big to be real.
    """
    if not isinstance(value, dict):
        return None
    if len(json.dumps(value, ensure_ascii=False)) > MAX_APPLIED_CHANGE:
        return None
    return value


def _import_feedback(
    run: _Import,
    entry: dict[str, Any],
    project: PlanningProject,
    prefix: str,
    package_of: Callable[[Any], uuid.UUID | None],
    tasks: dict[str, uuid.UUID],
    shift_ids: dict[str, uuid.UUID],
) -> None:
    """Creates the feedback entries of a project (#620), then merges them as in the export.

    The text and links go through the checks of the service; the author keeps their name, the
    account is linked only through a member of the new group with the same display name.

    :param run: The import of the group.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :param package_of: Finds the new work package by its id in the export.
    :param tasks: New tasks by their id in the export.
    :param shift_ids: New shifts by their id in the export.
    """
    db, group = run.db, run.group
    created: list[tuple[dict[str, Any], PlanningFeedback]] = []
    for data in _entries(entry, "feedback"):

        def write(data: dict[str, Any] = data) -> PlanningFeedback:
            moment = min(_moment(data.get("noted_at")) or utc_now(), utc_now())
            author = data.get("author")
            if author is not None and not isinstance(author, dict):
                raise TypeError(author)
            membership = run.member((author or {}).get("member"))
            name = _text((author or {}).get("name"))
            phase = data.get("phase")
            row = PlanningFeedback(
                id=uuid.uuid4(),
                group_id=group.id,
                project_id=project.id,
                noted_at=moment,
                phase=FeedbackPhase(phase) if phase else feedback.phase_of(project, moment),
                status=FeedbackStatus(data.get("status") or FeedbackStatus.NEW),
                author_id=db.get(Membership, membership).user_id if membership else None,
                author_name=name.strip()[:MAX_NAME] if name else None,
                applied_at=_moment(data.get("applied_at")),
                applied_change=_applied_change(data.get("applied_change")),
            )
            category, importance = data.get("category"), data.get("importance")
            feedback._apply_change(  # noqa: SLF001
                db,
                row,
                feedback.FeedbackChange(
                    text=_text(data.get("text"), feedback.MAX_TEXT) or "",
                    category=FeedbackCategory(category) if category else None,
                    importance=FeedbackImportance(importance) if importance else None,
                    package_id=package_of(data.get("package")),
                    task_id=tasks.get(str(data.get("task"))) if data.get("task") else None,
                    shift_id=shift_ids.get(str(data.get("shift"))) if data.get("shift") else None,
                ),
            )
            row.created_at = _moment(data.get("created_at")) or row.created_at or utc_now()
            db.add(row)
            return row

        row = _attempt(
            db,
            run.notes,
            _("{prefix} Feedback {name}").format(prefix=prefix, name=_quoted(data.get("text"))),
            write,
        )
        if row is not None and data.get("id") is not None:
            run.feedback[str(data["id"])] = row
            run.objects[(FEEDBACK_KIND, str(data["id"]))] = row.id
            created.append((data, row))
    # Merged entries, once every entry of the project exists; a missing target lists it again
    for data, row in created:
        target = run.feedback.get(str(data.get("merged_into")))
        if target is not None and target is not row and target.project_id == project.id:
            row.merged_into_id = target.id
    db.flush()


def import_group(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, notes_: list[str]
) -> dict[str, uuid.UUID]:
    """Creates the planning of one imported group.

    :param db: Database session, the caller commits.
    :param group: The new group, already flushed.
    :param data: The planning of the group as written by ``export_group``.
    :param objects: Collects the new ids of projects, tasks and requests (the kinds of their
        history) and of milestones.
    :param notes_: Collects what could not be taken over.
    :return: New project ids by the id in the export, for ``import_links``.
    """
    run = _Import(db, group, objects, notes_, data)
    _import_settings(run, data)
    _import_contacts(run, data)
    _import_people(run, data)
    # Before the projects: their categories name a slip template (#608)
    _import_slip_templates(run, data)
    for entry in _entries(data, "projects"):
        _import_project(run, entry)
    _import_templates(run, data)
    # Where a project came from, once every project and template exists
    for entry in _entries(data, "projects"):
        project = run.projects.get(str(entry.get("id")))
        if project is None:
            continue
        origin = run.projects.get(str(entry.get("origin_project")))
        project.origin_project_id = (
            origin.id if origin is not None and origin is not project else None
        )
        project.origin_template_id = run.templates.get(str(entry.get("origin_template")))
        # The template a feedback entry changed, when it came along (#620)
        for data in _entries(entry, "feedback"):
            row = run.feedback.get(str(data.get("id")))
            if row is not None:
                row.applied_template_id = run.templates.get(str(data.get("applied_template")))
    db.flush()
    return {old: project.id for old, project in run.projects.items()}


# --- Import: links to other modules ---------------------------------------------------------


def import_links(
    db: Session, groups: list[ImportedGroup], objects: Objects, notes_: list[str]
) -> None:
    """Takes over reserved material and linked setlists once every group and module exists.

    An object is found by its kind and its id in the export among what the core and the other
    modules imported (``objects``). One that did not arrive, belongs to another group or can no
    longer be reserved in the amount is left out with a note naming the project.

    :param db: Database session, the caller commits.
    :param groups: Every imported group with its part and its new project ids as state.
    :param objects: New ids of the whole account by kind and id in the export.
    :param notes_: Collects what could not be taken over.
    """
    # Imported here: the module registry imports this package while it builds its list
    from tutti.modules import MODULES

    loan_kinds = {
        kind.key: kind for module in MODULES for kind in module.loan_kinds if kind.reservable
    }
    reference_kinds = {kind.key: kind for module in MODULES for kind in module.reference_kinds}
    for imported in groups:
        project_ids = imported.state or {}
        for entry in _entries(imported.data, "projects"):
            project_id = project_ids.get(str(entry.get("id")))
            if project_id is None:
                continue
            project = db.get(PlanningProject, project_id)
            prefix = _("Projekt {name}:").format(name=_quoted(entry.get("name")))
            for data in _entries(entry, "reservations"):
                kind = loan_kinds.get(str(data.get("kind")))
                object_id = objects.get((str(data.get("kind")), str(data.get("object"))))

                def write(
                    data: dict[str, Any] = data,
                    kind: Any = kind,
                    object_id: Any = object_id,
                    imported: ImportedGroup = imported,
                    project: Any = project,
                ) -> Any:
                    if kind is None or object_id is None:
                        raise PlanningError(_("Den Gegenstand gibt es hier nicht."))
                    if object_id not in kind.describe(db, imported.group.id, [object_id]):
                        raise PlanningError(_("Den Gegenstand gibt es in der Gruppe nicht."))
                    if (
                        kind.owner_of is not None
                        and kind.owner_of(db, object_id) != imported.group.id
                    ):
                        raise PlanningError(_("Vormerken lassen sich nur eigene Gegenstände."))
                    start, end = _day(data.get("starts_on")), _day(data.get("ends_on"))
                    if (
                        start is None
                        or end is None
                        or end < start
                        or (end - start).days >= MAX_DAYS
                    ):
                        raise PlanningError(_("Der Zeitraum passt nicht."))
                    quantity = _whole(data.get("quantity"), 1, MAX_QUANTITY, 1)
                    stock = (kind.stocks(db, [object_id], False) if kind.stocks else {}).get(
                        object_id
                    )
                    if (stock is None and quantity != 1) or (
                        stock is not None and quantity > stock.quantity
                    ):
                        raise PlanningError(_("Die Menge passt nicht zum Bestand."))
                    note = _text(data.get("note"), MAX_NOTE)
                    if note is not None and len(note.strip()) > MAX_NOTE:
                        raise PlanningError(_("Die Notiz ist zu lang."))
                    row = PlanningReservation(
                        id=uuid.uuid4(),
                        group_id=imported.group.id,
                        project_id=project.id,
                        kind=kind.key,
                        object_id=object_id,
                        quantity=quantity,
                        starts_on=start,
                        ends_on=end,
                        note=note.strip() if note and note.strip() else None,
                    )
                    db.add(row)
                    return row

                _attempt(db, notes_, _("{prefix} Vormerkung").format(prefix=prefix), write)
            for data in _entries(entry, "references"):
                kind = reference_kinds.get(str(data.get("kind")))
                object_id = objects.get((str(data.get("kind")), str(data.get("object"))))

                def write_reference(
                    kind: Any = kind,
                    object_id: Any = object_id,
                    imported: ImportedGroup = imported,
                    project: Any = project,
                ) -> Any:
                    if kind is None or object_id is None:
                        raise PlanningError(_("Das verknüpfte Objekt gibt es hier nicht."))
                    if object_id not in kind.describe(db, imported.group.id, [object_id]):
                        raise PlanningError(
                            _("Diese {label} gibt es in der Gruppe nicht.").format(label=kind.label)
                        )
                    row = PlanningReference(
                        id=uuid.uuid4(),
                        group_id=imported.group.id,
                        project_id=project.id,
                        kind=kind.key,
                        object_id=object_id,
                    )
                    db.add(row)
                    return row

                _attempt(
                    db, notes_, _("{prefix} Verknüpfung").format(prefix=prefix), write_reference
                )


# --- Files ----------------------------------------------------------------------------------


def export_files(db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter) -> None:
    """Puts the documents and photos of the group's projects into the archive (#449).

    Previews are not exported, the import draws them again.

    :param db: Database session.
    :param group: The group.
    :param data: The group's part from ``export_group``; gets the list ``documents``.
    :param writer: Writes the files into the archive.
    """
    # Imported here: the services of the registers need the module registry, which loads this file
    from tutti.modules.organisation.cash_transfer import file_data

    entries = []
    for file in document_files(db, group):
        path = writer.add(
            file.key,
            file.filename,
            stored_file_path("organisation", "documents", file.document_id, file.filename),
        )
        if not path:
            continue
        document = db.get(PlanningAttachment, file.document_id)
        entries.append(
            {
                # Lets the info sheet of the project find its picture again (#607)
                "id": str(document.id),
                "project": str(document.project_id),
                "task": _id(document.task_id),
                "feedback": _id(document.feedback_id),
                "kind": document.kind.value,
                "title": document.title,
                "filename": file.filename,
                "sha256": file.sha256,
                "created_at": jsonable(document.created_at),
                "path": path,
                **file_data(db, document),
            }
        )
    data["documents"] = entries
    pictures = []
    for template in bring_slips.slip_templates(db, group):
        key = bring_slips.image_key(template)
        path = (
            writer.add(
                key,
                f"{template.name}.png",
                stored_file_path(
                    "organisation", "slip-templates", template.id, template.image_name or ""
                ),
            )
            if key is not None
            else ""
        )
        if path:
            pictures.append({"template": str(template.id), "path": path})
    # Pictures of the slip templates (#608), by the id of the template in the export
    data["slip_pictures"] = pictures


def _feedback_of(
    db: Session, project: PlanningProject, objects: Objects, value: Any
) -> uuid.UUID | None:
    """Finds the new feedback entry a photo of the archive belongs to (#620).

    :param db: Database session.
    :param project: The new project of the photo.
    :param objects: New ids by the id in the export.
    :param value: Id of the entry in the export, or empty.
    :return: The new entry, ``None`` when it did not come along or is of another project.
    """
    found = objects.get((FEEDBACK_KIND, str(value))) if value else None
    entry = db.get(PlanningFeedback, found) if found else None
    return entry.id if entry is not None and entry.project_id == project.id else None


def import_files(
    db: Session,
    settings: Settings,
    imported: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes_: list[str],
) -> None:
    """Stores the documents and photos of the imported projects, checked like an upload (#449).

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param imported: The new group with its part of the archive.
    :param objects: New ids of projects and tasks by the id in the export.
    :param reader: Reads the files from the archive.
    :param notes_: Collects what could not be taken over.
    """
    # Imported here: the services of the registers need the module registry, which loads this file
    from tutti.modules.organisation.cash_transfer import EXPENSE_KIND, link_file

    skipped = 0
    documents: dict[str, uuid.UUID] = {}
    for entry in _entries(imported.data, "documents"):
        project_id = objects.get((PROJECT_KIND, str(entry.get("project"))))
        project = db.get(PlanningProject, project_id) if project_id else None
        if project is None or project.group_id != imported.group.id:
            skipped += 1
            continue
        register = None
        if entry.get("cash_register"):
            register_id = objects.get((CASH_KIND, str(entry["cash_register"])))
            register = db.get(PlanningCashRegister, register_id) if register_id else None
            # Never among the documents instead, there everybody would see it (#698)
            if register is None or register.project_id != project.id:
                skipped += 1
                continue
        feedback_id = _feedback_of(db, project, objects, entry.get("feedback"))
        # Private like the files of a register, without its entry everybody would see it (#1051)
        if entry.get("feedback") and feedback_id is None:
            skipped += 1
            continue
        try:
            content = reader.read(str(entry.get("path") or ""), _text(entry.get("sha256"), 64))
            if content is None:
                continue
            with db.begin_nested():
                document = add_document(
                    db,
                    settings,
                    project,
                    AttachmentKind(str(entry.get("kind"))),
                    content,
                    _text(entry.get("filename"), 255),
                    title=_text(entry.get("title"), 200),
                    task_id=objects.get((TASK_KIND, str(entry.get("task"))))
                    if entry.get("task")
                    else None,
                    feedback_id=feedback_id,
                    cash_register_id=register.id if register is not None else None,
                    check_quota=False,
                )
                if register is not None:
                    expense = entry.get("cash_expense")
                    link_file(
                        db,
                        register,
                        document,
                        objects.get((EXPENSE_KIND, str(expense))) if expense else None,
                    )
                document.created_at = _moment(entry.get("created_at")) or document.created_at
                db.flush()
            if entry.get("id") is not None:
                documents[str(entry["id"])] = document.id
        except (*BROKEN, AttachmentFileError):
            skipped += 1
    _link_sheet_pictures(db, imported, objects, documents)
    skipped += _import_slip_pictures(db, settings, imported, reader)
    if skipped:
        notes_.append(
            ngettext(
                "{num} Dokument oder Foto von Projekten übersprungen.",
                "{num} Dokumente oder Fotos von Projekten übersprungen.",
                skipped,
            ).format(num=skipped)
        )


def _import_slip_pictures(
    db: Session, settings: Settings, imported: ImportedGroup, reader: ArchiveReader
) -> int:
    """Gives the imported slip templates their pictures back (#608), checked like an upload.

    The templates are found by name: the import keeps the names of the export, and a name is
    unique within a group.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param imported: The new group with its part of the archive.
    :param reader: Reads the files from the archive.
    :return: Number of pictures left out.
    """
    names = {
        str(entry.get("id")): entry.get("name")
        for entry in _entries(imported.data, "slip_templates")
    }
    by_name = {each.name: each for each in bring_slips.slip_templates(db, imported.group)}
    store = file_store(settings)
    skipped = 0
    for entry in _entries(imported.data, "slip_pictures"):
        template = by_name.get(names.get(str(entry.get("template"))))
        if template is None:
            skipped += 1
            continue
        try:
            content = reader.read(str(entry.get("path") or ""))
            if content is None:
                continue
            with db.begin_nested():
                bring_slips.set_image(db, store, template, content)
        except BROKEN:
            skipped += 1
    return skipped


def _link_sheet_pictures(
    db: Session, imported: ImportedGroup, objects: Objects, documents: dict[str, uuid.UUID]
) -> None:
    """Gives the info sheets of the imported projects their picture back (#607).

    :param db: Database session.
    :param imported: The new group with its part of the archive.
    :param objects: New ids of projects by the id in the export.
    :param documents: New ids of documents by the id in the export.
    """
    for entry in _entries(imported.data, "projects"):
        sheet = entry.get("info_sheet")
        if not isinstance(sheet, dict) or str(sheet.get("image")) not in documents:
            continue
        project_id = objects.get((PROJECT_KIND, str(entry.get("id"))))
        row = db.get(PlanningInfoSheet, project_id) if project_id else None
        if row is not None and row.group_id == imported.group.id:
            row.image_id = documents[str(sheet["image"])]
    db.flush()


# --- Table for people -----------------------------------------------------------------------

# Columns of ``metadata/organisation.csv``, the readable list of the projects
CSV_COLUMNS = (
    "Gruppe",
    "Projekt",
    "Art",
    "Status",
    "Beginn",
    "Ende",
    "Veranstaltung von",
    "Veranstaltung bis",
    "Leitung",
    "Aufgaben",
    "Erledigt",
)


def csv_rows(group_name: str, data: dict[str, Any]) -> list[list[Any]]:
    """Lists the projects of an exported group for ``metadata/organisation.csv``.

    :param group_name: Name of the group.
    :param data: The planning of the group as written by ``export_group``.
    :return: One row per project, in the order of ``CSV_COLUMNS``.
    """
    kinds = {ProjectKind.EVENT.value: "Veranstaltung", ProjectKind.PROJECT.value: "Projekt"}
    statuses = {status.value: label for status, label in PROJECT_STATUS_LABELS.items()}
    rows = []
    for project in data["projects"]:
        tasks = project["tasks"]
        rows.append(
            [
                group_name,
                project["name"],
                kinds.get(project["kind"], project["kind"]),
                statuses.get(project["status"], project["status"]),
                project["starts_on"],
                project["ends_on"],
                project["event_starts_on"],
                project["event_ends_on"],
                project["lead"]["name"],
                len(tasks),
                sum(1 for task in tasks if task["status"] == TaskStatus.DONE.value),
            ]
        )
    return rows


ACCOUNT_TRANSFER = AccountTransfer(
    export_group=export_group,
    import_group=import_group,
    import_account=import_links,
    csv=CsvTable(name="organisation.csv", columns=CSV_COLUMNS, rows=csv_rows),
    export_files=export_files,
    import_files=import_files,
)
