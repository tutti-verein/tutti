# SPDX-License-Identifier: AGPL-3.0-or-later
"""Documents and photos of projects in the module Organisation (#449): the only place writing them.

Built after the attachments of inventory items (#203) and with the same file checks
(``tutti.attachment_files.prepare_file``, a pure function without database or module state):
uploads are judged by their content, photos are turned upright and written again without EXIF,
HEIC becomes JPEG, documents are PDFs or pictures, every file gets a JPEG preview. Examples are a
permit, a contract, a site plan, an offer, a poster or photos of the day.

- Reading needs the read permission of the module, uploading, changing and removing
  ``organisation.schreiben``. A photo of a feedback entry (``feedback_id``, #620) is the exception:
  it is shown, listed, synced and sent only to whoever may see the entry (its author and the
  evaluators); every loading of documents for a caller goes through ``visible_to`` for that.
  Receipts and sheets of a cash register (``cash_register_id``, #698) are never shown here, only on
  the pages of the register.
- A document may be tied to a task of the same project (e.g. the permit to "Genehmigung
  beantragen"); deleting the task keeps the document in the project.
- Files lie below the group (``storage.planning_file_key``). New files are written before the
  commit and removed again on a rollback, the files of removed rows go only after the commit
  (``tutti.file_cleanup``). Deleting a project removes its documents through
  ``forget_project_documents`` first, so the quota gets the bytes back.
- File and preview count towards the storage quota (``quotas/events.py``, nightly comparison in
  ``quotas/reconcile.py``); an upload is refused when the account is full.
- The account export (#451) can take the files along with ``document_files``: key, name and
  checksum per document, the bytes come from the file store like the inventory's.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.config import Settings
from tutti.error_codes import coded
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore, file_store
from tutti.i18n import _, _l
from tutti.models import (
    AttachmentKind,
    Group,
    PlanningAttachment,
    PlanningFeedback,
    PlanningProject,
    PlanningTask,
    QuotaMetric,
    User,
)
from tutti.modules.organisation.access import FEEDBACK
from tutti.purchase import clean_filename
from tutti.quotas.usage import ensure_room
from tutti.storage import planning_file_key

# Documents per project; permits, contracts, plans and a good set of photos fit easily
MAX_DOCUMENTS = 200
TITLE_LENGTH = 200
KIND_LABELS = {AttachmentKind.PHOTO: _l("Foto"), AttachmentKind.DOCUMENT: _l("Dokument")}


class DocumentError(AttachmentFileError):
    """A document that cannot be stored or changed, with a German message."""


@dataclass(frozen=True)
class DocumentFile:
    """One stored file of a project document, for the account export (#451).

    :param key: Key in the file store.
    :param filename: Name of the upload.
    :param sha256: Checksum of the stored bytes.
    :param document_id: The document the file belongs to.
    """

    key: str
    filename: str
    sha256: str
    document_id: uuid.UUID


def clean_title(title: str | None) -> str | None:
    """Trims a title, empty becomes ``None``.

    :param title: Title as typed.
    :return: The title or ``None``.
    :raises DocumentError: When it is longer than ``TITLE_LENGTH``.
    """
    title = (title or "").strip()
    if len(title) > TITLE_LENGTH:
        raise DocumentError(
            _("Der Titel darf höchstens {limit} Zeichen haben.").format(limit=TITLE_LENGTH), "title"
        )
    return title or None


def file_key(document: PlanningAttachment) -> str:
    """Key of the stored file of a document.

    :param document: The document.
    :return: The key below its group and project.
    """
    return planning_file_key(document.group_id, document.project_id, document.stored_name)


def preview_key(document: PlanningAttachment) -> str | None:
    """Key of the preview of a document.

    :param document: The document.
    :return: The key, ``None`` without a preview.
    """
    if document.preview_stored_name is None:
        return None
    return planning_file_key(document.group_id, document.project_id, document.preview_stored_name)


def visible_to(ctx: GroupContext) -> ColumnElement[bool]:
    """Builds the condition for the documents the member asking may see.

    A photo of a feedback entry (#620) is as private as the entry: only its author and whoever
    evaluates the project (``organisation.feedback`` or its lead, as ``feedback.may_see``) see it.
    All other documents follow the read permission, which the routes already check. Every query
    for documents of a caller (list, load by id, sync) adds this, so a new way to read documents
    cannot forget the rule.

    :param ctx: Group context of the request.
    :return: A condition on ``PlanningAttachment``.
    """
    # Receipts and sheets of a cash register (#698) have pages and rules of their own (``cash.py``)
    no_cash = PlanningAttachment.cash_register_id.is_(None)
    if ctx.can(FEEDBACK):
        return no_cash
    entries = select(PlanningFeedback.id).where(PlanningFeedback.group_id == ctx.group.id)
    allowed = [
        PlanningAttachment.feedback_id.is_(None),
        PlanningAttachment.feedback_id.in_(
            entries.where(PlanningFeedback.author_id == ctx.user.id)
        ),
    ]
    if ctx.is_member:
        led = entries.join(
            PlanningProject, PlanningProject.id == PlanningFeedback.project_id
        ).where(PlanningProject.lead_membership_id == ctx.membership.id)
        allowed.append(PlanningAttachment.feedback_id.in_(led))
    return and_(no_cash, or_(*allowed))


def document_in_group(db: Session, ctx: GroupContext, document_id: uuid.UUID) -> PlanningAttachment:
    """Loads a document of the group the member asking may see.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param document_id: Id of the document.
    :return: The document.
    :raises LookupError: when it does not exist in this group or is the photo of a feedback entry
        the member may not see (the same answer as for a missing one).
    """
    document = db.scalar(
        select(PlanningAttachment).where(
            PlanningAttachment.id == document_id,
            PlanningAttachment.group_id == ctx.group.id,
            visible_to(ctx),
        )
    )
    if document is None:
        raise LookupError(document_id)
    return document


def documents(db: Session, project: PlanningProject, ctx: GroupContext) -> list[PlanningAttachment]:
    """Lists the documents of a project the member asking may see, photos after the documents.

    :param db: Database session.
    :param project: The project.
    :param ctx: Group context of the request.
    :return: Documents, then photos, each newest first.
    """
    return list(
        db.scalars(
            select(PlanningAttachment)
            .where(PlanningAttachment.project_id == project.id, visible_to(ctx))
            .order_by(
                PlanningAttachment.kind,
                PlanningAttachment.created_at.desc(),
                PlanningAttachment.id.desc(),
            )
        )
    )


def document_files(db: Session, group: Group) -> list[DocumentFile]:
    """Lists the stored files of every project document of a group, for the account export (#451).

    Previews are left out, the import draws them again from the file.

    :param db: Database session.
    :param group: The group.
    :return: One entry per document.
    """
    return [
        DocumentFile(file_key(document), document.filename, document.sha256, document.id)
        for document in db.scalars(
            select(PlanningAttachment)
            .where(PlanningAttachment.group_id == group.id)
            .order_by(PlanningAttachment.created_at, PlanningAttachment.id)
        )
    ]


def _lock_project(db: Session, project_id: uuid.UUID) -> None:
    """Locks the row of a project before its documents are counted.

    Parallel uploads then count one after the other. The group row is locked first, as the flush
    raises its change number anyway (``tutti.change_seq``). Rows that merely refer to the group can
    still be added: whoever holds the storage counter this upload waits for next may need to.

    :param db: Database session, the locks hold until the commit.
    :param project_id: The project.
    :raises LookupError: When the project was deleted in the meantime.
    """
    group_id = db.scalar(select(PlanningProject.group_id).where(PlanningProject.id == project_id))
    if group_id is None:
        raise LookupError(project_id)
    db.execute(select(Group.id).where(Group.id == group_id).with_for_update(key_share=True))
    found = db.execute(
        select(PlanningProject.id).where(PlanningProject.id == project_id).with_for_update()
    ).first()
    if found is None:
        raise LookupError(project_id)


def _task_of_project(
    db: Session, project_id: uuid.UUID, task_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that a task belongs to the project of the document.

    :param db: Database session.
    :param project_id: The project.
    :param task_id: Chosen task, or none.
    :return: The task id, ``None`` for none.
    :raises DocumentError: when the task belongs to another project.
    """
    if task_id is None:
        return None
    task = db.get(PlanningTask, task_id)
    if task is None or task.project_id != project_id:
        raise DocumentError(_("Diese Aufgabe gehört nicht zum Projekt."), "task_id")
    return task.id


def add_document(
    db: Session,
    settings: Settings,
    project: PlanningProject,
    kind: AttachmentKind,
    content: bytes,
    filename: str | None,
    *,
    title: str | None = None,
    task_id: uuid.UUID | None = None,
    feedback_id: uuid.UUID | None = None,
    cash_register_id: uuid.UUID | None = None,
    user: User | None = None,
    check_quota: bool = True,
) -> PlanningAttachment:
    """Checks and stores a new document or photo of a project.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param project: The project, loaded with ``project_in_group``.
    :param kind: Photo (pictures only) or document (PDF or picture).
    :param content: Uploaded bytes (``attachment_files.read_upload``).
    :param filename: Name of the upload.
    :param title: Title shown instead of the file name.
    :param task_id: Task of the same project the document belongs to.
    :param feedback_id: Feedback entry of the same project the photo belongs to (#620), checked
        by the caller (``feedback.add_feedback_photo``).
    :param cash_register_id: Cash register of the same project the file belongs to (#698), checked
        by the caller (``cash.py``); such files do not count towards the documents.
    :param user: Who uploads it.
    :param check_quota: Refuse when the storage of the account is full; the account import
        leaves this out, like all its writes.
    :return: The new document, flushed.
    :raises DocumentError: For too many documents, a task of another project, a bad file or title.
    :raises AttachmentFileError: For a file of the wrong kind or a broken one.
    :raises QuotaExceededError: When the account has used up its storage.
    :raises LookupError: When the project was deleted in the meantime.
    """
    title = clean_title(title)
    task = _task_of_project(db, project.id, task_id)
    _lock_project(db, project.id)
    count = db.scalar(
        select(func.count(PlanningAttachment.id)).where(
            PlanningAttachment.project_id == project.id,
            PlanningAttachment.cash_register_id.is_(None),
        )
    )
    if cash_register_id is None and count >= MAX_DOCUMENTS:
        raise coded(
            DocumentError(
                _("Ein Projekt hat höchstens {limit} Dokumente und Fotos.").format(
                    limit=MAX_DOCUMENTS
                )
            ),
            "limit_reached",
        )
    if check_quota:
        group = db.get(Group, project.group_id)
        ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    prepared = prepare_file(content, kind)
    store = file_store(settings)
    document = PlanningAttachment(
        id=uuid.uuid4(),
        group_id=project.group_id,
        project_id=project.id,
        task_id=task,
        feedback_id=feedback_id,
        cash_register_id=cash_register_id,
        kind=kind,
        title=title,
        filename=clean_filename(filename, prepared.suffix),
        stored_name=f"{uuid.uuid4().hex}{prepared.suffix}",
        preview_stored_name=f"{uuid.uuid4().hex}.jpg" if prepared.preview else None,
        content_type=prepared.content_type,
        size_bytes=len(prepared.content),
        preview_size_bytes=len(prepared.preview or b""),
        sha256=prepared.sha256,
        created_by_id=user.id if user else None,
    )
    keys = [file_key(document), preview_key(document)]
    delete_after_rollback(db, store, keys)
    store.write_bytes(keys[0], prepared.content)
    if prepared.preview is not None:
        store.write_bytes(keys[1], prepared.preview)
    db.add(document)
    db.flush()
    return document


def update_document(
    db: Session,
    document: PlanningAttachment,
    *,
    title: str | None = None,
    task_id: uuid.UUID | None = None,
    change_task: bool = False,
) -> PlanningAttachment:
    """Changes the title of a document or the task it belongs to.

    :param db: Database session, the caller commits.
    :param document: The document, loaded with ``document_in_group``.
    :param title: New title, empty removes it; ``None`` keeps it.
    :param task_id: New task of the same project, ``None`` for none.
    :param change_task: Whether ``task_id`` is applied; otherwise the task stays.
    :return: The document, flushed.
    :raises DocumentError: For a title that is too long or a task of another project.
    """
    if title is not None:
        document.title = clean_title(title)
    if change_task:
        document.task_id = _task_of_project(db, document.project_id, task_id)
    db.flush()
    return document


def delete_document(db: Session, settings: Settings, document: PlanningAttachment) -> None:
    """Removes a document; its files go after the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param document: The document, loaded with ``document_in_group``.
    """
    delete_after_commit(db, file_store(settings), [file_key(document), preview_key(document)])
    db.delete(document)
    db.flush()


def forget_project_documents(
    db: Session, store: FileStore, project_ids: Iterable[uuid.UUID]
) -> None:
    """Removes the documents of projects about to be deleted, through the session.

    The database cascade would skip the events, so the quota would not get the bytes back. The
    projects are locked first, an upload committing in between would otherwise be missed. The
    files go after the commit.

    :param db: Database session, the caller commits.
    :param store: The file store.
    :param project_ids: The projects.
    """
    project_ids = sorted(set(project_ids))
    if not project_ids:
        return
    db.execute(
        select(PlanningProject.id)
        .where(PlanningProject.id.in_(project_ids))
        .order_by(PlanningProject.id)
        .with_for_update()
    )
    for document in db.scalars(
        select(PlanningAttachment).where(PlanningAttachment.project_id.in_(project_ids))
    ):
        delete_after_commit(db, store, [file_key(document), preview_key(document)])
        db.delete(document)
    db.flush()


def task_titles(db: Session, project: PlanningProject) -> list[tuple[uuid.UUID, str]]:
    """Lists the tasks of a project to choose the task of a document from.

    :param db: Database session.
    :param project: The project.
    :return: Id and title, by title.
    """
    rows = db.execute(
        select(PlanningTask.id, PlanningTask.title)
        .where(PlanningTask.project_id == project.id)
        .order_by(PlanningTask.title)
    ).all()
    return [(row[0], row[1]) for row in rows]
