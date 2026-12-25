# SPDX-License-Identifier: AGPL-3.0-or-later
"""Templates and copies of setlists and repertoire folders (#854).

A template keeps the entries (pieces and headings, in order) of a setlist or a folder under a
name of the group. A setlist template (``kind`` ``event``) comes only from a setlist and starts
only setlists, a folder template (``kind`` ``repertoire``) only from folders. Type, date, place
and sort order are not part of it. A copy takes the whole setlist, planned and without date,
recordings or share link. The functions flush and the caller commits, only ``copy_setlist`` commits
itself. A new setlist notes its origin for the history (``note_origin``).
"""

import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tutti.i18n import _
from tutti.models import (
    Group,
    Setlist,
    SetlistEntryKind,
    SetlistKind,
    SetlistTemplate,
    SetlistTemplateEntry,
)
from tutti.modules.noten.setlists.history import ORIGIN_COPY, ORIGIN_TEMPLATE, note_origin
from tutti.modules.noten.setlists.service import (
    EntryDraft,
    SetlistDetails,
    apply_details,
    is_repertoire,
    replace_entries,
)
from tutti.modules.noten.setlists.types import MAX_NAME_LENGTH, SetlistTypeError, clean_name


class TemplateError(ValueError):
    """A template cannot be saved, renamed or used; the message is meant for the user.

    :param message: Translated text.
    :param field: Name of the field of the request.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


class TemplateNameTakenError(TemplateError):
    """Another template of the group and kind has the name."""

    api_code = "already_exists"


@dataclass
class TemplateUse:
    """What applying a template to a setlist did.

    :param dropped: Titles of the pieces left out because their score set no longer exists.
    """

    dropped: list[str] = field(default_factory=list)


def _clean(name: str) -> str:
    """Tidies a template name like a setlist type name.

    :param name: Name as entered.
    :return: The cleaned name.
    :raises TemplateError: When it is empty or too long.
    """
    try:
        return clean_name(name)
    except SetlistTypeError as error:
        raise TemplateError(str(error), "name") from error


def _check_free(
    db: Session, group: Group, kind: SetlistKind, name: str, own: SetlistTemplate | None = None
) -> None:
    """Makes sure no other template of the group and kind has the name, ignoring case.

    :param db: Database session.
    :param group: The group.
    :param kind: Kind of the template.
    :param name: Cleaned name.
    :param own: Template that may keep the name (on a rename).
    :raises TemplateError: When the name is taken.
    """
    query = select(SetlistTemplate.id).where(
        SetlistTemplate.group_id == group.id,
        SetlistTemplate.kind == kind,
        func.lower(SetlistTemplate.name) == name.lower(),
    )
    if own is not None:
        query = query.where(SetlistTemplate.id != own.id)
    if db.scalar(query) is not None:
        raise TemplateNameTakenError(_("Es gibt schon eine Vorlage mit diesem Namen."), "name")


def list_templates(
    db: Session, group: Group, kind: SetlistKind | None = None
) -> list[SetlistTemplate]:
    """Lists the templates of a group by name.

    :param db: Database session.
    :param group: The group.
    :param kind: Only setlist (``event``) or folder (``repertoire``) templates; all when ``None``.
    :return: The templates with their entries loaded.
    """
    query = (
        select(SetlistTemplate)
        .where(SetlistTemplate.group_id == group.id)
        .options(selectinload(SetlistTemplate.entries))
        .execution_options(populate_existing=True)
        .order_by(func.lower(SetlistTemplate.name), SetlistTemplate.id)
    )
    if kind is not None:
        query = query.where(SetlistTemplate.kind == kind)
    return list(db.scalars(query))


def template_for_group(
    db: Session, group: Group, template_id: uuid.UUID | None
) -> SetlistTemplate | None:
    """Loads a template of the group.

    :param db: Database session.
    :param group: The group.
    :param template_id: Id to look for.
    :return: The template, ``None`` when missing or of another group.
    """
    if template_id is None:
        return None
    return db.scalar(
        select(SetlistTemplate)
        .where(SetlistTemplate.id == template_id, SetlistTemplate.group_id == group.id)
        .options(selectinload(SetlistTemplate.entries))
        # The database empties the score set of a line when the score set is deleted, behind the
        # back of an entry that this session may still hold
        .execution_options(populate_existing=True)
    )


def save_as_template(db: Session, setlist: Setlist, name: str) -> SetlistTemplate:
    """Saves the entries of a setlist or folder as a template of the same kind.

    A played setlist works too; its stored entries are used, not the snapshot.

    :param db: Database session; flushed, the caller commits.
    :param setlist: Setlist with entries loaded.
    :param name: Name of the template.
    :return: The new template.
    :raises TemplateError: When the name is empty, too long or taken for this kind.
    """
    group = db.get(Group, setlist.group_id)
    cleaned = _clean(name)
    _check_free(db, group, setlist.kind, cleaned)
    template = SetlistTemplate(group_id=setlist.group_id, kind=setlist.kind, name=cleaned)
    for position, entry in enumerate(sorted(setlist.entries, key=lambda e: e.position)):
        is_piece = entry.kind == SetlistEntryKind.PIECE
        template.entries.append(
            SetlistTemplateEntry(
                group_id=setlist.group_id,
                position=position,
                kind=entry.kind,
                score_set_id=entry.score_set_id,
                title=entry.score_set.piece.title if is_piece and entry.score_set else None,
                text=entry.text,
            )
        )
    db.add(template)
    db.flush()
    return template


def rename_template(db: Session, template: SetlistTemplate, name: str) -> SetlistTemplate:
    """Renames a template.

    :param db: Database session; flushed, the caller commits.
    :param template: The template.
    :param name: New name.
    :return: The template.
    :raises TemplateError: When the name is empty, too long or taken for this kind.
    """
    cleaned = _clean(name)
    _check_free(db, db.get(Group, template.group_id), template.kind, cleaned, template)
    template.name = cleaned
    db.flush()
    return template


def delete_template(db: Session, template: SetlistTemplate) -> None:
    """Deletes a template with its entries; setlists made from it stay as they are.

    :param db: Database session; flushed, the caller commits.
    :param template: The template.
    """
    db.delete(template)
    db.flush()


def template_drafts(template: SetlistTemplate) -> tuple[list[EntryDraft], list[str]]:
    """Turns the entries of a template into drafts, leaving out pieces that are gone.

    :param template: Template with entries loaded.
    :return: The drafts in order and the titles of the pieces left out. A folder template lists
        a score set only once.
    """
    drafts: list[EntryDraft] = []
    dropped: list[str] = []
    seen: set[uuid.UUID] = set()
    for entry in sorted(template.entries, key=lambda e: e.position):
        if entry.kind == SetlistEntryKind.HEADING:
            drafts.append(EntryDraft(SetlistEntryKind.HEADING, text=entry.text))
        elif entry.score_set_id is None:
            dropped.append(entry.title or _("(ohne Titel)"))
        elif template.kind == SetlistKind.REPERTOIRE and entry.score_set_id in seen:
            continue
        else:
            seen.add(entry.score_set_id)
            drafts.append(EntryDraft(SetlistEntryKind.PIECE, score_set_id=entry.score_set_id))
    return drafts, dropped


def check_fits(template: SetlistTemplate, kind: SetlistKind) -> None:
    """Checks that a template is meant for the kind of the setlist.

    :param template: The template.
    :param kind: Kind of the new setlist or folder.
    :raises TemplateError: When a setlist template meets a folder or the other way round.
    """
    if template.kind != kind:
        raise TemplateError(
            _("Eine Vorlage für Mappen passt nicht zu einer Setlist und umgekehrt."),
            "template_id",
        )


def note_template_origin(db: Session, setlist: Setlist, template: SetlistTemplate) -> None:
    """Records for the history that a new setlist starts from a template.

    :param db: Session that will flush the new setlist.
    :param setlist: The new setlist, not flushed yet.
    :param template: The template used.
    """
    note_origin(db, setlist, ORIGIN_TEMPLATE, template.name)


def apply_template(db: Session, setlist: Setlist, template: SetlistTemplate) -> TemplateUse:
    """Copies the entries of a template into a setlist, replacing its entries.

    :param db: Database session; flushed, the caller commits.
    :param setlist: Planned setlist of the same kind as the template, entries loaded.
    :param template: The template.
    :return: What was left out.
    :raises TemplateError: When the kinds do not fit.
    :raises InvalidEntryError: When a piece is being deleted at this moment; the caller rolls back.
    """
    check_fits(template, setlist.kind)
    drafts, dropped = template_drafts(template)
    replace_entries(db, setlist, drafts)
    return TemplateUse(dropped)


def default_copy_name(original: Setlist) -> str:
    """Gives the name a copy gets when none is chosen.

    :param original: The setlist to copy.
    :return: ``Kopie von <name>`` in the language of the request, cut to the length of a name.
    """
    return (_("Kopie von %(name)s") % {"name": original.name})[:MAX_NAME_LENGTH].rstrip()


def copy_setlist(
    db: Session,
    original: Setlist,
    name: str | None = None,
    event_date: date | None = None,
    location: str | None = None,
) -> Setlist:
    """Makes a planned copy of a setlist or folder, played or not; commits.

    The copy takes the entries (with ``replace_entries``, so the history counts them), the type
    and the sort order. Recordings, share link, played state and the original's date and place
    are not taken. A folder stays a folder and takes only the name.

    :param db: Database session.
    :param original: Setlist with entries loaded.
    :param name: Name of the copy; ``default_copy_name`` when empty.
    :param event_date: Date of the copy, ignored for a folder.
    :param location: Place of the copy, ignored for a folder.
    :return: The new setlist.
    :raises TemplateError: When the chosen name is longer than a setlist name; nothing is added.
    :raises InvalidEntryError: When a piece is being deleted at this moment; the caller rolls back.
    """
    chosen = _clean(name) if (name or "").strip() else default_copy_name(original)
    copy = Setlist(group_id=original.group_id, id=uuid.uuid4())
    apply_details(
        copy,
        SetlistDetails(
            name=chosen,
            kind=original.kind,
            event_date=None if is_repertoire(original) else event_date,
            location=None if is_repertoire(original) else location,
            sort_mode=original.sort_mode,
            type=original.type,
        ),
    )
    drafts = [
        EntryDraft(entry.kind, score_set_id=entry.score_set_id, text=entry.text)
        for entry in sorted(original.entries, key=lambda e: e.position)
    ]
    # The original is read before the copy joins the session: loading may autoflush, and the copy
    # must reach its first flush together with the announced entries
    note_origin(db, copy, ORIGIN_COPY, original.name)
    db.add(copy)
    replace_entries(db, copy, drafts)
    db.commit()
    return copy
