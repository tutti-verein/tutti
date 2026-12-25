# SPDX-License-Identifier: AGPL-3.0-or-later
"""Feedback of events (#620): the only place writing feedback entries of a project.

During an event a lot strikes people, but nobody has time to write. An entry is therefore one
text, saved in seconds; author, moment and the phase of the event (before, during, after the event
days) are taken automatically. Category, importance, photos and a link to a work package, task or
shift of the same project are optional and added later. After the event the entries are evaluated:
each gets a status (``FeedbackStatus``), duplicates are merged into one entry, and an entry marked
"übernehmen" turns into a change of the template the project came from (``origin_template_id``,
else a template chosen then): a new task, a new checklist item or a task moved to another day
relative to the event day. The change is previewed first and written only when somebody with
``organisation.vorlagen`` confirms it (decision of 08.12.2026: nothing flows back on its own); the
template entry keeps the name of the project as its origin (``origin``).

Rights per project (decisions of 08.12.2026, no anonymous entries):

- ``may_capture``: who may read the plans (``organisation.lesen``) or works in the project (lead,
  responsible for a task, package or checklist item, assigned to a shift or a duty of the shift
  plan) notes entries and sees and changes their own;
- ``may_evaluate``: ``organisation.feedback`` or the lead of the project sees all entries and sets
  status, merges, exports and prepares changes of the template.

``client_id`` makes creating idempotent: the app captures entries offline with an id of its own
and sends them when the network is back; a second request with the same id returns the entry made
first. Entries are loaded restricted to the group (``feedback_in_group``); an id of another group
raises ``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from enum import StrEnum

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import to_local
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.i18n import _, _l, format_day, format_number
from tutti.models import (
    AttachmentKind,
    FeedbackCategory,
    FeedbackImportance,
    FeedbackPhase,
    FeedbackStatus,
    Group,
    PlanningAttachment,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningFeedback,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTask,
    PlanningTemplate,
    ProjectKind,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.organisation.access import FEEDBACK, OWN, READ
from tutti.modules.organisation.blueprint import (
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    TaskPlan,
    check_blueprint,
    describe_offset,
    read_template,
)
from tutti.modules.organisation.documents import add_document, delete_document
from tutti.modules.organisation.plan_templates import edit_template, template_in_group
from tutti.modules.organisation.service import MAX_NAME, PlanningError, check_time
from tutti.modules.organisation.shifts import shift_text

# Longest text of an entry: a few sentences dictated on the phone, not a report
MAX_TEXT = 2000
# Most entries one project holds, so a looping app cannot flood it
MAX_ENTRIES = 5000

CATEGORY_LABELS = {
    FeedbackCategory.SETUP: _l("Aufbau"),
    FeedbackCategory.TECHNOLOGY: _l("Technik"),
    FeedbackCategory.CATERING: _l("Verpflegung"),
    FeedbackCategory.STAFF: _l("Personal"),
    FeedbackCategory.PROCESS: _l("Ablauf"),
    FeedbackCategory.OTHER: _l("Sonstiges"),
}
STATUS_LABELS = {
    FeedbackStatus.NEW: _l("Neu"),
    FeedbackStatus.ADOPT: _l("Übernehmen"),
    FeedbackStatus.LATER: _l("Später"),
    FeedbackStatus.REJECTED: _l("Verworfen"),
    FeedbackStatus.DONE: _l("Erledigt"),
}
PHASE_LABELS = {
    FeedbackPhase.BEFORE: _l("Vor der Veranstaltung"),
    FeedbackPhase.DURING: _l("Während der Veranstaltung"),
    FeedbackPhase.AFTER: _l("Nach der Veranstaltung"),
}
IMPORTANCE_LABELS = {
    FeedbackImportance.LOW: _l("Gering"),
    FeedbackImportance.NORMAL: _l("Normal"),
    FeedbackImportance.HIGH: _l("Wichtig"),
}
# Orders of the list; the newest first is what the evaluation starts with
SORTS = ("newest", "oldest", "category", "status", "importance")
IMPORTANCE_ORDER = {
    FeedbackImportance.HIGH: 0,
    FeedbackImportance.NORMAL: 1,
    None: 2,
    FeedbackImportance.LOW: 3,
}
STATUS_ORDER = {status: index for index, status in enumerate(FeedbackStatus)}
CATEGORY_ORDER = {category: index for index, category in enumerate(FeedbackCategory)}


class Unset(StrEnum):
    """Marks a field of a change that was not sent, so it stays as it is."""

    UNSET = "unset"


UNSET = Unset.UNSET


class FeedbackConflictError(PlanningError):
    """The ``client_id`` of a new entry already names an entry of another project or author."""

    api_code = "client_id_taken"


# --- Rights per project -----------------------------------------------------------------------


def works_in(db: Session, ctx: GroupContext, project: PlanningProject) -> bool:
    """Tells whether the member asking works in the project: lead, responsible or assigned.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project.
    :return: True for the lead, the person responsible for a task, work package or checklist item
        and a member assigned to a shift or a duty of the shift plan (also through the card index).
    """
    if not ctx.is_member:
        return False
    me = ctx.membership.id
    if project.lead_membership_id == me:
        return True
    people = select(PlanningPerson.id).where(
        PlanningPerson.group_id == project.group_id, PlanningPerson.membership_id == me
    )
    checks = (
        select(PlanningTask.id).where(
            PlanningTask.project_id == project.id, PlanningTask.assignee_membership_id == me
        ),
        select(PlanningPackage.id).where(
            PlanningPackage.project_id == project.id, PlanningPackage.assignee_membership_id == me
        ),
        select(PlanningChecklistItem.id)
        .join(PlanningChecklist, PlanningChecklist.id == PlanningChecklistItem.checklist_id)
        .where(
            PlanningChecklist.project_id == project.id,
            PlanningChecklistItem.assignee_membership_id == me,
        ),
        select(PlanningShiftAssignment.id)
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .where(
            PlanningShift.project_id == project.id,
            PlanningShiftAssignment.person_id.in_(people),
        ),
        select(PlanningShiftRole.id).where(
            PlanningShiftRole.project_id == project.id,
            or_(
                PlanningShiftRole.membership_id == me,
                PlanningShiftRole.person_id.in_(people),
            ),
        ),
    )
    return any(db.scalar(select(exists(check))) for check in checks)


def may_capture(db: Session, ctx: GroupContext, project: PlanningProject) -> bool:
    """Tells whether the member asking may note feedback in a project and see their own.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, of the group of the request.
    :return: True with the read permission of the module, as evaluator, or with the own tasks
        (``organisation.eigene``) when working in the project.
    """
    if ctx.can(READ) or may_evaluate(ctx, project):
        return True
    return ctx.can(OWN) and works_in(db, ctx, project)


def may_evaluate(ctx: GroupContext, project: PlanningProject) -> bool:
    """Tells whether the member asking evaluates the feedback of a project: all entries.

    :param ctx: Group context of the request.
    :param project: The project, of the group of the request.
    :return: True with ``organisation.feedback`` or as lead of the project.
    """
    if ctx.can(FEEDBACK):
        return True
    return ctx.is_member and project.lead_membership_id == ctx.membership.id


def may_change(ctx: GroupContext, project: PlanningProject, entry: PlanningFeedback) -> bool:
    """Tells whether the member asking may change or delete an entry.

    :param ctx: Group context of the request.
    :param project: The project of the entry.
    :param entry: The entry.
    :return: True for the author (own entries always) and for whoever evaluates the project.
    """
    return entry.author_id == ctx.user.id or may_evaluate(ctx, project)


def may_see(ctx: GroupContext, project: PlanningProject, entry: PlanningFeedback) -> bool:
    """Tells whether the member asking sees an entry: their own, or all when evaluating.

    :param ctx: Group context of the request.
    :param project: The project of the entry.
    :param entry: The entry.
    :return: True when it may be shown.
    """
    return may_change(ctx, project, entry)


# --- Loading --------------------------------------------------------------------------------


def feedback_in_group(db: Session, group: Group, feedback_id: uuid.UUID) -> PlanningFeedback:
    """Loads a feedback entry of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param feedback_id: Id of the entry.
    :return: The entry.
    :raises LookupError: when it does not exist in this group.
    """
    entry = db.get(PlanningFeedback, feedback_id)
    if entry is None or entry.group_id != group.id:
        raise LookupError(feedback_id)
    return entry


@dataclass(frozen=True)
class FeedbackFilter:
    """What the list of a project shows.

    :param category: Only this category; ``"none"`` for entries without one.
    :param author_id: Only entries of this account.
    :param status: Only this status.
    :param query: Words the text must contain, case does not matter.
    :param sort: One of ``SORTS``.
    """

    category: FeedbackCategory | str | None = None
    author_id: uuid.UUID | None = None
    status: FeedbackStatus | None = None
    query: str | None = None
    sort: str = "newest"


@dataclass
class FeedbackRow:
    """An entry of the list with the entries merged into it and its photos.

    :param entry: The entry.
    :param merged: Entries merged into it, oldest first.
    :param photos: Photos naming it (documents of the project).
    """

    entry: PlanningFeedback
    merged: list[PlanningFeedback] = field(default_factory=list)
    photos: list[PlanningAttachment] = field(default_factory=list)


def _sort_key(sort: str):  # noqa: ANN202
    """Gives the key that orders entries of the list.

    :param sort: One of ``SORTS``; unknown values order by the newest first.
    :return: Function from an entry to its key.
    """
    if sort == "oldest":
        return lambda each: (each.noted_at, each.id)
    if sort == "category":
        return lambda each: (CATEGORY_ORDER.get(each.category, 99), -each.noted_at.timestamp())
    if sort == "status":
        return lambda each: (STATUS_ORDER[each.status], -each.noted_at.timestamp())
    if sort == "importance":
        return lambda each: (IMPORTANCE_ORDER[each.importance], -each.noted_at.timestamp())
    return lambda each: (-each.noted_at.timestamp(), each.id)


def feedback_rows(
    db: Session,
    project: PlanningProject,
    *,
    author_id: uuid.UUID | None = None,
    filters: FeedbackFilter | None = None,
) -> list[FeedbackRow]:
    """Lists the entries of a project with what was merged into them.

    Merged entries are not listed on their own, they hang at the entry they were merged into.
    Filters apply to the listed entries only.

    :param db: Database session.
    :param project: The project.
    :param author_id: Only entries of this account (a member who does not evaluate sees their own).
    :param filters: Category, author, status, words and order.
    :return: The rows in the order asked for.
    """
    filters = filters or FeedbackFilter()
    query = select(PlanningFeedback).where(PlanningFeedback.project_id == project.id)
    if author_id is not None:
        query = query.where(PlanningFeedback.author_id == author_id)
    entries = list(db.scalars(query))
    children: dict[uuid.UUID, list[PlanningFeedback]] = {}
    listed: list[PlanningFeedback] = []
    ids = {each.id for each in entries}
    for each in entries:
        if each.merged_into_id is not None and each.merged_into_id in ids:
            children.setdefault(each.merged_into_id, []).append(each)
        else:
            listed.append(each)
    if filters.category == "none":
        listed = [each for each in listed if each.category is None]
    elif filters.category:
        listed = [each for each in listed if each.category == filters.category]
    if filters.author_id is not None:
        listed = [each for each in listed if each.author_id == filters.author_id]
    if filters.status is not None:
        listed = [each for each in listed if each.status == filters.status]
    words = (filters.query or "").casefold().split()
    if words:
        listed = [
            each
            for each in listed
            if all(
                word
                in " ".join([each.body, *(c.body for c in children.get(each.id, []))]).casefold()
                for word in words
            )
        ]
    listed.sort(key=_sort_key(filters.sort))
    photos: dict[uuid.UUID, list[PlanningAttachment]] = {}
    if ids:
        for photo in db.scalars(
            select(PlanningAttachment)
            .where(PlanningAttachment.feedback_id.in_(ids))
            .order_by(PlanningAttachment.created_at, PlanningAttachment.id)
        ):
            photos.setdefault(photo.feedback_id, []).append(photo)  # type: ignore[arg-type]
    return [
        FeedbackRow(
            entry=each,
            merged=sorted(children.get(each.id, []), key=lambda c: (c.noted_at, c.id)),
            photos=photos.get(each.id, []),
        )
        for each in listed
    ]


def authors(db: Session, project: PlanningProject) -> list[tuple[uuid.UUID, str]]:
    """Lists the authors of entries of a project, for the filter of the list.

    :param db: Database session.
    :param project: The project.
    :return: Account id and name, by name; authors whose account is gone are left out.
    """
    rows = db.execute(
        select(PlanningFeedback.author_id, PlanningFeedback.author_name)
        .where(PlanningFeedback.project_id == project.id, PlanningFeedback.author_id.is_not(None))
        .distinct()
    ).all()
    names: dict[uuid.UUID, str] = {}
    for author_id, name in rows:
        names.setdefault(author_id, name or "")
    return sorted(names.items(), key=lambda row: row[1].lower())


def count_feedback(db: Session, project: PlanningProject) -> dict[FeedbackStatus, int]:
    """Counts the listed entries of a project by status, for the project page.

    :param db: Database session.
    :param project: The project.
    :return: Number of entries per status; merged entries do not count.
    """
    counts = dict.fromkeys(FeedbackStatus, 0)
    for status in db.scalars(
        select(PlanningFeedback.status).where(
            PlanningFeedback.project_id == project.id, PlanningFeedback.merged_into_id.is_(None)
        )
    ):
        counts[status] += 1
    return counts


# --- Capturing ------------------------------------------------------------------------------


def phase_of(project: PlanningProject, moment: datetime) -> FeedbackPhase | None:
    """Derives the phase of an event a moment lies in, from the event days of the project.

    :param project: The project.
    :param moment: When the entry was noted.
    :return: Before, during or after the event days in local time; ``None`` for a project
        without event days.
    """
    first = project.event_starts_on
    if project.kind != ProjectKind.EVENT or first is None:
        return None
    last = project.event_ends_on or first
    day = to_local(moment).date()
    if day < first:
        return FeedbackPhase.BEFORE
    if day > last:
        return FeedbackPhase.AFTER
    return FeedbackPhase.DURING


def clean_text(value: str | None) -> str:
    """Trims the text of an entry, turns Windows line breaks into one and checks it.

    :param value: Entered text.
    :return: The text.
    :raises PlanningError: when it is empty or too long.
    """
    text = (value or "").replace("\r\n", "\n").strip()
    if not text:
        raise PlanningError(_("Bitte einen Text eingeben."), "text")
    if len(text) > MAX_TEXT:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                label=_("Der Text"), limit=format_number(MAX_TEXT)
            ),
            "text",
        )
    return text


def _link_in_project[T](
    db: Session, table: type[T], project_id: uuid.UUID, object_id: uuid.UUID | None, field: str
) -> uuid.UUID | None:
    """Checks that a linked work package, task or shift belongs to the project of the entry.

    :param db: Database session.
    :param table: ``PlanningPackage``, ``PlanningTask`` or ``PlanningShift``.
    :param project_id: The project of the entry.
    :param object_id: The chosen object, or none.
    :param field: Form field for the message.
    :return: The id, ``None`` for none.
    :raises PlanningError: when it belongs to another project.
    """
    if object_id is None:
        return None
    row = db.get(table, object_id)
    if row is None or row.project_id != project_id:  # type: ignore[attr-defined]
        raise PlanningError(_("Diese Auswahl gehört nicht zum Projekt."), field)
    return object_id


@dataclass(frozen=True)
class FeedbackChange:
    """Changes of an entry; fields left at ``UNSET`` stay as they are.

    :param text: New text.
    :param category: Category, ``None`` for none.
    :param importance: Importance, ``None`` for none.
    :param status: Status, only for whoever evaluates.
    :param package_id: Work package of the same project, ``None`` for none.
    :param task_id: Task of the same project, ``None`` for none.
    :param shift_id: Shift of the same project, ``None`` for none.
    """

    text: str | Unset = UNSET
    category: FeedbackCategory | None | Unset = UNSET
    importance: FeedbackImportance | None | Unset = UNSET
    status: FeedbackStatus | Unset = UNSET
    package_id: uuid.UUID | None | Unset = UNSET
    task_id: uuid.UUID | None | Unset = UNSET
    shift_id: uuid.UUID | None | Unset = UNSET


def _apply_change(db: Session, entry: PlanningFeedback, change: FeedbackChange) -> None:
    """Checks the changed fields and writes them into an entry.

    :param db: Database session.
    :param entry: The entry; ``project_id`` is set.
    :param change: The fields to change.
    :raises PlanningError: when a value breaks a rule.
    """
    if not isinstance(change.text, Unset):
        entry.body = clean_text(change.text)
    if not isinstance(change.category, Unset):
        entry.category = change.category
    if not isinstance(change.importance, Unset):
        entry.importance = change.importance
    if not isinstance(change.status, Unset):
        entry.status = change.status
    for name, table in (
        ("package_id", PlanningPackage),
        ("task_id", PlanningTask),
        ("shift_id", PlanningShift),
    ):
        value = getattr(change, name)
        if not isinstance(value, Unset):
            setattr(entry, name, _link_in_project(db, table, entry.project_id, value, name))


def create_feedback(
    db: Session,
    group: Group,
    project: PlanningProject,
    text: str,
    author: User,
    *,
    client_id: uuid.UUID | None = None,
    noted_at: datetime | None = None,
    details: FeedbackChange | None = None,
) -> tuple[PlanningFeedback, bool]:
    """Notes a feedback entry in a project; the same ``client_id`` again returns the first entry.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``; the caller checked
        ``may_capture``.
    :param text: The entry.
    :param author: Who notes it, always stored.
    :param client_id: Id the app chose for an entry captured offline.
    :param noted_at: When the app captured it offline; not in the future, empty for now.
    :param details: Optional category, importance and links; a status is ignored (new).
    :return: The entry, flushed, and whether it was created now.
    :raises FeedbackConflictError: when the ``client_id`` names an entry of another project or
        author.
    :raises PlanningError: when a value breaks a rule or the project holds too many entries.
    """
    if client_id is not None:
        known = db.scalar(
            select(PlanningFeedback).where(
                PlanningFeedback.group_id == group.id, PlanningFeedback.client_id == client_id
            )
        )
        if known is not None:
            if known.project_id != project.id or known.author_id != author.id:
                raise FeedbackConflictError(
                    _("Diese Kennung gehört schon zu einem anderen Eintrag."), "client_id"
                )
            return known, False
    count = db.scalar(
        select(PlanningFeedback.id)
        .where(PlanningFeedback.project_id == project.id)
        .offset(MAX_ENTRIES - 1)
        .limit(1)
    )
    if count is not None:
        raise PlanningError(
            _("Ein Projekt hat höchstens {limit} Feedback-Einträge.").format(
                limit=format_number(MAX_ENTRIES)
            )
        )
    moment = utc_now()
    if noted_at is not None:
        if noted_at.tzinfo is None:
            raise PlanningError(_("Der Zeitpunkt braucht eine Zeitzone."), "noted_at")
        check_days(PlanningError, noted_at=noted_at)
        # A clock of a phone a few minutes ahead is no reason to refuse an entry
        moment = min(noted_at, moment)
    entry = PlanningFeedback(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        client_id=client_id,
        body=clean_text(text),
        author_id=author.id,
        author_name=author.display_name,
        noted_at=moment,
        phase=phase_of(project, moment),
        status=FeedbackStatus.NEW,
    )
    if details is not None:
        _apply_change(db, entry, replace(details, text=UNSET, status=UNSET))
    db.add(entry)
    db.flush()
    return entry, True


def update_feedback(
    db: Session, entry: PlanningFeedback, change: FeedbackChange, *, evaluate: bool
) -> PlanningFeedback:
    """Changes an entry; the author and the moment stay.

    :param db: Database session, the caller commits.
    :param entry: The entry, loaded with ``feedback_in_group``; the caller checked ``may_change``.
    :param change: The fields to change.
    :param evaluate: Whether the member evaluates the project; only then the status changes.
    :return: The entry, flushed.
    :raises PlanningError: when a value breaks a rule or the status is changed without the right.
    """
    if not isinstance(change.status, Unset) and change.status != entry.status and not evaluate:
        raise PlanningError(_("Den Status setzt, wer das Feedback auswertet."), "status")
    _apply_change(db, entry, change)
    db.flush()
    return entry


def delete_feedback(db: Session, settings: Settings, entry: PlanningFeedback) -> None:
    """Deletes an entry with its photos; entries merged into it are listed again.

    The photos go with it: kept as documents of the project they would turn into photos every
    reader of the project sees, while the entry was private to its author and the evaluators.
    They are removed through the session, so the quota gets the bytes back; the files go after
    the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param entry: The entry, loaded with ``feedback_in_group``.
    """
    for child in db.scalars(
        select(PlanningFeedback).where(PlanningFeedback.merged_into_id == entry.id)
    ):
        child.merged_into_id = None
    for photo in photos_of(db, entry):
        delete_document(db, settings, photo)
    db.flush()
    db.delete(entry)
    db.flush()


def photos_of(db: Session, entry: PlanningFeedback) -> list[PlanningAttachment]:
    """Lists the photos of an entry, oldest first; the caller checked ``may_see`` for the entry.

    :param db: Database session.
    :param entry: The entry.
    :return: Its photos.
    """
    return list(
        db.scalars(
            select(PlanningAttachment)
            .where(PlanningAttachment.feedback_id == entry.id)
            .order_by(PlanningAttachment.created_at, PlanningAttachment.id)
        )
    )


def photo_of(db: Session, entry: PlanningFeedback, document_id: uuid.UUID) -> PlanningAttachment:
    """Loads one photo of an entry; the caller checked ``may_see`` for the entry.

    :param db: Database session.
    :param entry: The entry.
    :param document_id: Id of the photo.
    :return: The photo.
    :raises LookupError: when the document is no photo of this entry.
    """
    photo = db.get(PlanningAttachment, document_id)
    if photo is None or photo.feedback_id != entry.id:
        raise LookupError(document_id)
    return photo


def add_feedback_photo(
    db: Session,
    settings: Settings,
    project: PlanningProject,
    entry: PlanningFeedback,
    content: bytes,
    filename: str | None,
    user: User,
) -> PlanningAttachment:
    """Adds a photo to an entry, as a document of the project naming it (#449).

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param project: The project of the entry.
    :param entry: The entry; the caller checked ``may_change``.
    :param content: Uploaded bytes (``attachment_files.read_upload``).
    :param filename: Name of the upload.
    :param user: Who uploads it.
    :return: The new document.
    :raises DocumentError: For too many documents or a bad file.
    :raises AttachmentFileError: For a file that is no picture or a broken one.
    :raises QuotaExceededError: When the account has used up its storage.
    """
    # The photo is a document of the project, but ``documents.visible_to`` shows it only to those
    # who may see the entry; the title does not repeat its text anyway
    title = _("Foto zu Feedback")
    return add_document(
        db,
        settings,
        project,
        AttachmentKind.PHOTO,
        content,
        filename,
        title=title[:MAX_NAME],
        feedback_id=entry.id,
        user=user,
    )


# --- Evaluating -----------------------------------------------------------------------------


def merge_feedback(
    db: Session, target: PlanningFeedback, others: Iterable[PlanningFeedback]
) -> PlanningFeedback:
    """Merges entries that say the same into one; their authors and texts stay visible at it.

    :param db: Database session, the caller commits.
    :param target: The entry that stays in the list.
    :param others: Entries of the same project merged into it; entries already merged into one of
        them move along.
    :return: The target, flushed.
    :raises PlanningError: when an entry belongs to another project, is the target or nothing is
        left to merge.
    """
    if target.merged_into_id is not None:
        raise coded(
            PlanningError(_("Dieser Eintrag ist schon mit einem anderen zusammengeführt.")),
            "already_done",
        )
    moved = [each for each in others if each.id != target.id]
    if not moved:
        raise PlanningError(_("Bitte mindestens zwei Einträge wählen."), "ids")
    for each in moved:
        if each.project_id != target.project_id:
            raise PlanningError(_("Diese Auswahl gehört nicht zum Projekt."), "ids")
    for each in moved:
        for child in db.scalars(
            select(PlanningFeedback).where(PlanningFeedback.merged_into_id == each.id)
        ):
            child.merged_into_id = target.id
        each.merged_into_id = target.id
    db.flush()
    return target


def unmerge_feedback(db: Session, entry: PlanningFeedback) -> PlanningFeedback:
    """Takes an entry out of the entry it was merged into, so it is listed on its own again.

    :param db: Database session, the caller commits.
    :param entry: A merged entry.
    :return: The entry, flushed.
    """
    entry.merged_into_id = None
    db.flush()
    return entry


@dataclass(frozen=True)
class ExportRow:
    """One line of the export of the list (CSV and PDF).

    :param noted_at: When it was noted, local time.
    :param phase: Phase as text, empty without event days.
    :param author: Name of the author.
    :param category: Category as text.
    :param importance: Importance as text.
    :param status: Status as text.
    :param text: The entry, with the texts merged into it.
    :param link: The linked work package, task or shift as text.
    :param applied: What was changed in which template, empty when nothing.
    """

    noted_at: datetime
    phase: str
    author: str
    category: str
    importance: str
    status: str
    text: str
    link: str
    applied: str


def shift_choices(db: Session, project: PlanningProject) -> list[tuple[uuid.UUID, str]]:
    """Lists the shifts of a project to link an entry to, e.g. "Sa. 12.07. Kasse 14:00–18:00".

    :param db: Database session.
    :param project: The project.
    :return: Id and text, by day, start and area.
    """
    rows = db.execute(
        select(PlanningShift, PlanningShiftDay.day, PlanningShiftArea.name)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .join(PlanningShiftArea, PlanningShiftArea.id == PlanningShift.area_id)
        .where(PlanningShift.project_id == project.id)
        .order_by(PlanningShiftDay.day, PlanningShift.starts_at, PlanningShiftArea.position)
    ).all()
    return [
        (shift.id, f"{format_day(day)} {area} {shift_text(shift)}".strip())
        for shift, day, area in rows
    ]


@dataclass(frozen=True)
class OwnLinks:
    """What a member with only their own tasks may link an entry to.

    :param packages: Work packages the member is responsible for.
    :param tasks: Tasks the member is responsible for.
    :param shifts: Shifts the member is assigned to.
    """

    packages: frozenset[uuid.UUID]
    tasks: frozenset[uuid.UUID]
    shifts: frozenset[uuid.UUID]


def own_links(db: Session, ctx: GroupContext, project: PlanningProject) -> OwnLinks | None:
    """Tells what the member asking may link an entry to; ``None`` means everything of the project.

    Whoever reads the module sees every work package, task and shift of the project anyway. A
    member with only ``organisation.eigene`` sees just their own, so the choice must not reveal
    the others (#620).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project.
    :return: ``None`` with the read permission, else the own packages, tasks and shifts.
    """
    if ctx.can(READ):
        return None
    if not ctx.is_member:
        return OwnLinks(frozenset(), frozenset(), frozenset())
    me = ctx.membership.id
    people = select(PlanningPerson.id).where(
        PlanningPerson.group_id == project.group_id, PlanningPerson.membership_id == me
    )
    return OwnLinks(
        packages=frozenset(
            db.scalars(
                select(PlanningPackage.id).where(
                    PlanningPackage.project_id == project.id,
                    PlanningPackage.assignee_membership_id == me,
                )
            )
        ),
        tasks=frozenset(
            db.scalars(
                select(PlanningTask.id).where(
                    PlanningTask.project_id == project.id,
                    PlanningTask.assignee_membership_id == me,
                )
            )
        ),
        shifts=frozenset(
            db.scalars(
                select(PlanningShift.id)
                .join(PlanningShiftAssignment, PlanningShiftAssignment.shift_id == PlanningShift.id)
                .where(
                    PlanningShift.project_id == project.id,
                    PlanningShiftAssignment.person_id.in_(people),
                )
            )
        ),
    )


def check_links(
    db: Session,
    ctx: GroupContext,
    project: PlanningProject,
    change: FeedbackChange,
    entry: PlanningFeedback | None = None,
) -> None:
    """Refuses a link to a work package, task or shift the member may not see (#620).

    A link the entry already has stays valid, so saving the page again does not fail for a link an
    evaluator set.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project of the entry.
    :param change: The change about to be written.
    :param entry: The entry changed, ``None`` for a new one.
    :raises PlanningError: with the message of a link into another project, at the field.
    """
    allowed = own_links(db, ctx, project)
    if allowed is None:
        return
    for name, own in (
        ("package_id", allowed.packages),
        ("task_id", allowed.tasks),
        ("shift_id", allowed.shifts),
    ):
        value = getattr(change, name)
        if isinstance(value, Unset) or value is None or value in own:
            continue
        if entry is not None and getattr(entry, name) == value:
            continue
        raise PlanningError(_("Diese Auswahl gehört nicht zum Projekt."), name)


def link_choices(
    db: Session,
    project: PlanningProject,
    ctx: GroupContext | None = None,
    entry: PlanningFeedback | None = None,
) -> tuple[list[tuple[uuid.UUID, str]], list[tuple[uuid.UUID, str]], list[tuple[uuid.UUID, str]]]:
    """Lists what an entry may link to: work packages, tasks and shifts of its project.

    With a context of a member who has only ``organisation.eigene`` the lists hold just their own
    packages, tasks and shifts, plus the ones the entry is linked to already (#620).

    :param db: Database session.
    :param project: The project.
    :param ctx: Group context of the request, ``None`` lists everything.
    :param entry: The entry shown, its present links stay in the lists.
    :return: Packages, tasks and shifts, each as id and text.
    """
    packages = [
        (row[0], row[1])
        for row in db.execute(
            select(PlanningPackage.id, PlanningPackage.name)
            .where(PlanningPackage.project_id == project.id)
            .order_by(PlanningPackage.position, PlanningPackage.name)
        )
    ]
    tasks = [
        (row[0], row[1])
        for row in db.execute(
            select(PlanningTask.id, PlanningTask.title)
            .where(PlanningTask.project_id == project.id)
            .order_by(PlanningTask.title)
        )
    ]
    shifts = shift_choices(db, project)
    allowed = own_links(db, ctx, project) if ctx is not None else None
    if allowed is None:
        return packages, tasks, shifts

    def keep(
        rows: list[tuple[uuid.UUID, str]], own: frozenset[uuid.UUID], current: uuid.UUID | None
    ) -> list[tuple[uuid.UUID, str]]:
        """Keeps the own rows and the one the entry has.

        :param rows: All rows of the project.
        :param own: Ids the member may link to.
        :param current: Id the entry is linked to now.
        :return: The rows left.
        """
        return [row for row in rows if row[0] in own or row[0] == current]

    return (
        keep(packages, allowed.packages, entry.package_id if entry else None),
        keep(tasks, allowed.tasks, entry.task_id if entry else None),
        keep(shifts, allowed.shifts, entry.shift_id if entry else None),
    )


def link_names(db: Session, project: PlanningProject) -> dict[uuid.UUID, str]:
    """Names the work packages, tasks and shifts of a project an entry may link to.

    :param db: Database session.
    :param project: The project.
    :return: Display text by id, e.g. "Aufgabe: Bühne aufbauen".
    """
    names: dict[uuid.UUID, str] = {}
    for package_id, name in db.execute(
        select(PlanningPackage.id, PlanningPackage.name).where(
            PlanningPackage.project_id == project.id
        )
    ):
        names[package_id] = _("Arbeitspaket: {name}").format(name=name)
    for task_id, title in db.execute(
        select(PlanningTask.id, PlanningTask.title).where(PlanningTask.project_id == project.id)
    ):
        names[task_id] = _("Aufgabe: {name}").format(name=title)
    for shift_id, label in shift_choices(db, project):
        names[shift_id] = _("Schicht: {name}").format(name=label)
    return names


def export_rows(db: Session, project: PlanningProject, rows: list[FeedbackRow]) -> list[ExportRow]:
    """Writes the listed entries as lines for the export, texts of merged entries included.

    :param db: Database session.
    :param project: The project.
    :param rows: Rows of ``feedback_rows``.
    :return: One line per listed entry.
    """
    names = link_names(db, project)
    templates = {
        template_id: name
        for template_id, name in db.execute(
            select(PlanningTemplate.id, PlanningTemplate.name).where(
                PlanningTemplate.group_id == project.group_id
            )
        )
    }
    lines = []
    for row in rows:
        entry = row.entry
        texts = [entry.body, *(f"{c.author_name or ''}: {c.body}" for c in row.merged)]
        links = [names[i] for i in (entry.package_id, entry.task_id, entry.shift_id) if i in names]
        applied = ""
        if entry.applied_change:
            summary = change_summary(entry.applied_change)
            template = (
                templates.get(entry.applied_template_id) if entry.applied_template_id else None
            )
            applied = (
                _("{change} (Vorlage {template})").format(change=summary, template=template)
                if template
                else summary
            )
        lines.append(
            ExportRow(
                noted_at=to_local(entry.noted_at),
                phase=str(PHASE_LABELS[entry.phase]) if entry.phase else "",
                author=entry.author_name or "",
                category=str(CATEGORY_LABELS[entry.category]) if entry.category else "",
                importance=str(IMPORTANCE_LABELS[entry.importance]) if entry.importance else "",
                status=str(STATUS_LABELS[entry.status]),
                text="\n".join(texts),
                link=", ".join(links),
                applied=applied,
            )
        )
    return lines


# --- Back into the template -----------------------------------------------------------------


class ChangeKind(StrEnum):
    """What an entry changes in its template."""

    TASK = "task"
    CHECKLIST_ITEM = "checklist_item"
    RESCHEDULE = "reschedule"


CHANGE_KIND_LABELS = {
    ChangeKind.TASK: _l("Neue Aufgabe"),
    ChangeKind.CHECKLIST_ITEM: _l("Neuer Checklistenpunkt"),
    ChangeKind.RESCHEDULE: _l("Aufgabe auf einen anderen Tag legen"),
}


@dataclass(frozen=True)
class TemplateChange:
    """A change of a template prepared from a feedback entry.

    :param kind: New task, new checklist item or a task moved to other days.
    :param template_id: Template to change; empty takes the template the project came from.
    :param title: Title of the new task or item; empty takes the first line of the entry.
    :param description: Description of a new task; empty takes the whole entry.
    :param package: Work package of the template for a new task (id of the template row).
    :param starts: First day of the task as offset to the event day.
    :param due: Due day of the task as offset to the event day.
    :param role: Function responsible for the new task or item.
    :param checklist: Checklist of the template for a new item (id of the template row).
    :param checklist_name: Name of a new checklist when ``checklist`` is empty.
    :param at_time: Time of day of a new item.
    :param task: Task of the template to move (id of the template row).
    """

    kind: ChangeKind
    template_id: uuid.UUID | None = None
    title: str | None = None
    description: str | None = None
    package: str | None = None
    starts: int | None = None
    due: int | None = None
    role: str | None = None
    checklist: str | None = None
    checklist_name: str | None = None
    at_time: time | None = None
    task: str | None = None


@dataclass(frozen=True)
class ChangePreview:
    """What a change of a template does, shown before it is confirmed.

    :param template: The template that changes.
    :param kind: Kind of the change.
    :param summary: One line naming the change, kept at the entry once confirmed.
    :param title: Title of the new or moved task, or of the new item.
    :param before: Days of a moved task before, empty otherwise.
    :param after: Days of the new or moved task, or the time of the item.
    :param target: Checklist or work package the new entry goes into, empty for none.
    :param origin: Name of the project the template entry names as its origin.
    :param data: The change as raw values, stored at the entry (``change_summary`` reads it).
    """

    template: PlanningTemplate
    kind: ChangeKind
    summary: str
    title: str
    before: str
    after: str
    target: str
    origin: str
    data: dict[str, object] = field(default_factory=dict)


def change_summary(data: dict[str, object]) -> str:
    """Writes a stored change of a template as one line in the language of the viewer.

    :param data: ``PlanningFeedback.applied_change``: ``kind``, ``template_kind``, ``title`` and
        per kind ``starts``/``due`` (new task), ``checklist``/``at_time`` (new item) or
        ``before_starts``/``before_due``/``starts``/``due`` (moved task).
    :return: The line, e.g. "Neue Aufgabe „Strom am Zelt prüfen“ (7 Tage vorher)".
    """
    try:
        kind = ProjectKind(str(data.get("template_kind") or ProjectKind.EVENT))
    except ValueError:
        kind = ProjectKind.EVENT

    def offset(key: str) -> int | None:
        """Reads an offset of the stored change.

        :param key: Name of the value.
        :return: Days, ``None`` when missing or not a number.
        """
        value = data.get(key)
        return value if isinstance(value, int) else None

    title = str(data.get("title") or "")
    if data.get("kind") == ChangeKind.TASK:
        days = _days_text(kind, offset("starts"), offset("due"))
        return _("Neue Aufgabe „{title}“ ({days})").format(title=title, days=days)
    if data.get("kind") == ChangeKind.CHECKLIST_ITEM:
        return _("Neuer Punkt „{title}“ in der Checkliste „{name}“").format(
            title=title, name=str(data.get("checklist") or "")
        )
    if data.get("kind") == ChangeKind.RESCHEDULE:
        return _("Aufgabe „{title}“ verschoben: {before} → {after}").format(
            title=title,
            before=_days_text(kind, offset("before_starts"), offset("before_due")),
            after=_days_text(kind, offset("starts"), offset("due")),
        )
    return title


def target_template(
    db: Session, group: Group, project: PlanningProject, template_id: uuid.UUID | None
) -> PlanningTemplate:
    """Picks the template a change goes into: the one asked for, else the project's origin.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project of the entry.
    :param template_id: Template chosen, or none.
    :return: The template.
    :raises PlanningError: in the field ``template_id`` when none is chosen and the project was
        not made from a template, or the template is not one of the group.
    """
    chosen = template_id or project.origin_template_id
    if chosen is None:
        raise PlanningError(
            _("Das Projekt stammt aus keiner Vorlage. Bitte eine Vorlage wählen."), "template_id"
        )
    try:
        return template_in_group(db, group, chosen)
    except LookupError:
        raise PlanningError(_("Bitte eine Vorlage der Liste wählen."), "template_id") from None


def _days_text(kind: ProjectKind, starts: int | None, due: int | None) -> str:
    """Writes the days of a template task for people, e.g. "7 Tage vorher – am Veranstaltungstag".

    :param kind: Kind of the template.
    :param starts: First day as offset.
    :param due: Due day as offset.
    :return: German text, "ohne Termin" without days.
    """
    first = describe_offset(starts, kind)
    last = describe_offset(due, kind)
    if first and last and first != last:
        return f"{first} – {last}"
    return first or last or _("ohne Termin")


def _first_line(entry: PlanningFeedback) -> str:
    """Gives the first line of an entry, short enough for a title.

    :param entry: The entry.
    :return: At most ``MAX_NAME`` characters.
    """
    line = entry.body.strip().splitlines()[0].strip()
    return line if len(line) <= MAX_NAME else line[: MAX_NAME - 1].rstrip() + "…"


def _changed_plan(
    plan: Blueprint,
    kind: ProjectKind,
    entry: PlanningFeedback,
    change: TemplateChange,
    origin: str,
) -> tuple[Blueprint, ChangePreview]:
    """Applies a change to the blueprint of a template and describes it.

    :param plan: The blueprint, read with ``read_template``; it is changed in place.
    :param kind: Kind of the template, for the wording of days.
    :param entry: The feedback entry.
    :param change: The change.
    :param origin: Name of the project, stored as the origin of the template entry.
    :return: The changed blueprint and a preview without the template (set by the caller).
    :raises PlanningError: when the change does not fit the template.
    """
    title = (change.title or "").strip() or _first_line(entry)
    if change.kind == ChangeKind.TASK:
        if change.package and change.package not in {each.key for each in plan.packages}:
            raise PlanningError(_("Bitte ein Arbeitspaket der Liste wählen."), "package")
        plan.tasks.append(
            TaskPlan(
                key=str(uuid.uuid4()),
                title=title,
                package=change.package or None,
                description=(change.description or "").strip() or entry.body,
                role=change.role,
                starts=change.starts,
                due=change.due,
                origin=origin,
            )
        )
        packages = {each.key: each.name for each in plan.packages}
        after = _days_text(kind, change.starts, change.due)
        data: dict[str, object] = {
            "kind": str(change.kind),
            "template_kind": str(kind),
            "title": title,
            "starts": change.starts,
            "due": change.due,
        }
        target = packages.get(change.package or "", "")
        return plan, ChangePreview(
            template=None,  # type: ignore[arg-type]
            kind=change.kind,
            summary=change_summary(data),
            data=data,
            title=title,
            before="",
            after=after,
            target=target,
            origin=origin,
        )
    if change.kind == ChangeKind.CHECKLIST_ITEM:
        at_time = check_time(change.at_time, "at_time")
        item = ItemPlan(title=title, role=change.role, at_time=at_time, origin=origin)
        found = next((each for each in plan.checklists if each.key == change.checklist), None)
        if change.checklist and found is None:
            raise PlanningError(_("Bitte eine Checkliste der Liste wählen."), "checklist")
        if found is not None:
            found.items.append(item)
            name = found.name
        else:
            name = (change.checklist_name or "").strip()
            if not name:
                raise PlanningError(
                    _("Bitte eine Checkliste wählen oder einen Namen für eine neue eingeben."),
                    "checklist",
                )
            plan.checklists.append(ChecklistPlan(key=str(uuid.uuid4()), name=name, items=[item]))
        after = at_time.strftime("%H:%M") if at_time else ""
        data = {
            "kind": str(change.kind),
            "template_kind": str(kind),
            "title": title,
            "checklist": name,
            "at_time": after or None,
        }
        return plan, ChangePreview(
            template=None,  # type: ignore[arg-type]
            kind=change.kind,
            summary=change_summary(data),
            data=data,
            title=title,
            before="",
            after=after,
            target=name,
            origin=origin,
        )
    task = next((each for each in plan.tasks if each.key == change.task), None)
    if task is None:
        raise PlanningError(_("Bitte eine Aufgabe der Vorlage wählen."), "task")
    if change.starts is None and change.due is None:
        raise PlanningError(_("Bitte einen neuen Tag eingeben."), "due")
    before = _days_text(kind, task.starts, task.due)
    index = plan.tasks.index(task)
    moved = replace(
        task,
        starts=change.starts,
        due=change.due,
        # A time of day needs its day; without the day it goes
        start_time=task.start_time if change.starts is not None else None,
        due_time=task.due_time if change.due is not None else None,
        origin=origin,
    )
    plan.tasks[index] = moved
    after = _days_text(kind, moved.starts, moved.due)
    data = {
        "kind": str(change.kind),
        "template_kind": str(kind),
        "title": task.title,
        "before_starts": task.starts,
        "before_due": task.due,
        "starts": moved.starts,
        "due": moved.due,
    }
    return plan, ChangePreview(
        template=None,  # type: ignore[arg-type]
        kind=change.kind,
        summary=change_summary(data),
        data=data,
        title=task.title,
        before=before,
        after=after,
        target="",
        origin=origin,
    )


def _check_ready(entry: PlanningFeedback) -> None:
    """Refuses entries that cannot change a template.

    :param entry: The entry.
    :raises PlanningError: when it was merged into another or its status is not "übernehmen".
    """
    if entry.merged_into_id is not None:
        raise coded(
            PlanningError(_("Dieser Eintrag ist mit einem anderen zusammengeführt."), "status"),
            "conflict",
        )
    if entry.status != FeedbackStatus.ADOPT:
        raise PlanningError(
            _("Nur Einträge mit dem Status „Übernehmen“ lassen sich in die Vorlage übernehmen."),
            "status",
        )


def preview_template_change(
    db: Session,
    group: Group,
    project: PlanningProject,
    entry: PlanningFeedback,
    change: TemplateChange,
) -> ChangePreview:
    """Shows what a change of the template would do, without writing it.

    :param db: Database session; nothing is written.
    :param group: Group of the request.
    :param project: The project of the entry.
    :param entry: The entry, status "übernehmen"; the caller checked ``may_evaluate``.
    :param change: The change.
    :return: The preview.
    :raises PlanningError: when the entry is not ready, no template fits or the change breaks a
        rule of templates.
    """
    _check_ready(entry)
    template = target_template(db, group, project, change.template_id)
    plan, preview = _changed_plan(
        read_template(db, template), template.kind, entry, change, project.name
    )
    check_blueprint(plan)
    return replace(preview, template=template)


def apply_template_change(
    db: Session,
    group: Group,
    project: PlanningProject,
    entry: PlanningFeedback,
    change: TemplateChange,
    user: User,
) -> ChangePreview:
    """Writes a change of the template made from an entry and marks the entry done.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project of the entry.
    :param entry: The entry, status "übernehmen"; the caller checked ``may_evaluate`` and
        ``organisation.vorlagen``.
    :param change: The change, as previewed.
    :param user: Who confirms it.
    :return: What was changed.
    :raises PlanningError: when the entry is not ready, no template fits or the change breaks a
        rule of templates.
    """
    _check_ready(entry)
    template = target_template(db, group, project, change.template_id)
    described: list[ChangePreview] = []

    def apply(plan: Blueprint) -> Blueprint:
        """Puts the change into the blueprint of the template.

        :param plan: The blueprint.
        :return: The changed blueprint.
        """
        changed, preview = _changed_plan(plan, template.kind, entry, change, project.name)
        described.append(preview)
        return changed

    edit_template(db, template, apply)
    preview = replace(described[0], template=template)
    entry.status = FeedbackStatus.DONE
    entry.applied_template_id = template.id
    entry.applied_at = utc_now()
    entry.applied_by_id = user.id
    entry.applied_change = preview.data
    db.flush()
    return preview


def template_choices(db: Session, group: Group) -> list[tuple[uuid.UUID, str]]:
    """Lists the templates of the group to choose the target of a change from.

    :param db: Database session.
    :param group: Group of the request.
    :return: Id and name, by name.
    """
    rows = db.execute(
        select(PlanningTemplate.id, PlanningTemplate.name)
        .where(PlanningTemplate.group_id == group.id)
        .order_by(PlanningTemplate.name)
    ).all()
    return [(row[0], row[1]) for row in rows]
