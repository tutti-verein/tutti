# SPDX-License-Identifier: AGPL-3.0-or-later
"""Creating, changing and deleting a setlist or folder, for the pages and the API (#1092).

The routes read the request into ``SetlistDetails`` and ``EntryDraft``, resolve the type and the
template by the ids they got and lock a stored setlist (``lock_for_change``). The order of the
checks and of what is written stands here once. Nothing here commits: a refused entry leaves
nothing behind once the caller has rolled back.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import Group, Setlist, SetlistKind, SetlistStatus, SetlistTemplate, SetlistType
from tutti.modules.noten.setlists.recordings import set_recordings
from tutti.modules.noten.setlists.service import (
    EntryDraft,
    InvalidEntryError,
    SetlistDetails,
    apply_details,
    check_entries,
    lock_imports,
    lock_setlist,
    replace_entries,
)
from tutti.modules.noten.setlists.templates import (
    TemplateError,
    apply_template,
    check_fits,
    note_template_origin,
    template_for_group,
)
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    default_setlist_type,
    type_for_group,
)


class SetlistPlayedError(Exception):
    """A played setlist is read-only but for its recordings (#778); the message is German."""

    api_code = "closed"


def _played() -> SetlistPlayedError:
    """Says that a setlist is read-only.

    :return: The error to raise.
    """
    return SetlistPlayedError(_("Diese Setlist ist gespielt. Öffne sie wieder, um sie zu ändern."))


def check_planned(setlist: Setlist) -> None:
    """Lets only planned setlists through.

    :param setlist: The setlist.
    :raises SetlistPlayedError: When it was played.
    """
    if setlist.status == SetlistStatus.PLAYED:
        raise _played()


def event_type(
    db: Session,
    group: Group,
    kind: SetlistKind,
    type_id: uuid.UUID | None,
    current: SetlistType | None = None,
) -> SetlistType | None:
    """Resolves the type a request names (#853).

    :param db: Database session; the default types of a new group are flushed.
    :param group: The group.
    :param kind: Kind of the setlist.
    :param type_id: Id of the type, ``None`` when the request names none.
    :param current: Type of a stored setlist, which stays when the request names none.
    :return: ``None`` for a folder; else the named type, the current one or the first type.
    :raises SetlistTypeError: When the id is no type of the group.
    """
    if kind == SetlistKind.REPERTOIRE:
        return None
    if type_id is None:
        return current or default_setlist_type(db, group)
    setlist_type = type_for_group(db, group, type_id)
    if setlist_type is None:
        raise SetlistTypeError(_("Unbekannter Typ."), "type_id")
    return setlist_type


def template_to_use(
    db: Session, group: Group, kind: SetlistKind, template_id: uuid.UUID
) -> SetlistTemplate:
    """Loads the template a new setlist starts with (#854).

    :param db: Database session.
    :param group: The group.
    :param kind: Kind of the new setlist.
    :param template_id: Id of the template.
    :return: The template with its entries.
    :raises TemplateError: When the group has no such template or it is of the other kind.
    """
    template = template_for_group(db, group, template_id)
    if template is None:
        raise TemplateError(_("Unbekannte Vorlage."), "template_id")
    check_fits(template, kind)
    return template


def create_setlist(
    db: Session,
    group: Group,
    details: SetlistDetails,
    *,
    recordings: Sequence[tuple[str | None, str | None]] | None = None,
    template: SetlistTemplate | None = None,
    drafts: Sequence[EntryDraft] | None = None,
) -> tuple[Setlist, list[str]]:
    """Creates a setlist or folder, empty, with entries or from a template.

    :param db: Database session; flushed, the caller commits, or rolls back after an error.
    :param group: Group of the setlist.
    :param details: Its details.
    :param recordings: Own recordings (label and address) of an event.
    :param template: Template to start with (``template_to_use``), instead of ``drafts``.
    :param drafts: Entries in display order.
    :return: The new setlist, and the titles of the pieces of the template that are gone.
    :raises SetlistDayError: When the date is out of range.
    :raises InputLimitError: When a text is too long or there are too many entries.
    :raises RecordingError: For a wrong recording or recordings of a folder.
    :raises InvalidEntryError: For a wrong entry.
    :raises TemplateError: When a piece of the template was deleted a moment ago.
    """
    # The id is set up front: the history matches the counted entries to the setlist by it
    setlist = Setlist(group_id=group.id, id=uuid.uuid4())
    apply_details(setlist, details)
    if recordings is not None:
        set_recordings(setlist, recordings)
    if template is not None:
        note_template_origin(db, setlist, template)
    db.add(setlist)
    dropped: list[str] = []
    # Entries and origin reach the history together: one transaction, one "created" event
    if template is not None:
        try:
            dropped = apply_template(db, setlist, template).dropped
        except InvalidEntryError as error:
            # The entries are those of the template, the request has none to point at
            raise TemplateError(str(error), "template_id") from error
    elif drafts is not None:
        check_entries(setlist, drafts)
        replace_entries(db, setlist, drafts)
    db.flush()
    return setlist, dropped


def change_setlist(
    db: Session,
    setlist: Setlist,
    details: SetlistDetails,
    *,
    recordings: Sequence[tuple[str | None, str | None]] | None = None,
    drafts: Sequence[EntryDraft] | None = None,
) -> None:
    """Saves details and, if given, recordings and all entries of a setlist in one step.

    A played setlist takes its recordings only (#778): the details have to equal the stored ones,
    so that a client can send the setlist back unchanged, and entries are refused.

    :param db: Database session; the caller commits, or rolls back after an error.
    :param setlist: The setlist after ``lock_setlist``, so two saves do not mix (#1083).
    :param details: Its details.
    :param recordings: All own recordings (label and address), ``None`` to keep them.
    :param drafts: All entries in display order, ``None`` to keep them.
    :raises RecordingError: For a wrong recording or recordings of a folder.
    :raises SetlistPlayedError: When more than the recordings of a played setlist would change.
    :raises KindChangeError: When a setlist would become a folder or the other way round.
    :raises SetlistDayError: When the date is out of range.
    :raises InputLimitError: When a text is too long or there are too many entries.
    :raises InvalidEntryError: For a wrong entry.
    """
    if recordings is not None:
        set_recordings(setlist, recordings)
    if setlist.status == SetlistStatus.PLAYED:
        if drafts is not None or not _same_details(setlist, details):
            raise _played()
        return
    # Details first: the sort mode decides the order in which the entries are stored
    apply_details(setlist, details)
    if drafts is not None:
        check_entries(setlist, drafts)
        replace_entries(db, setlist, drafts)


def _same_details(setlist: Setlist, details: SetlistDetails) -> bool:
    """Tells whether a request leaves the details of a setlist as they are.

    :param setlist: The stored setlist.
    :param details: Details of the request.
    :return: ``True`` when all of them equal the stored ones; a folder has neither date nor place.
    """
    return details == SetlistDetails(
        name=setlist.name,
        kind=setlist.kind,
        event_date=setlist.event_date,
        location=setlist.location,
        sort_mode=setlist.sort_mode,
        type=setlist.type,
    )


def remove_setlist(db: Session, setlist: Setlist) -> None:
    """Deletes a setlist with all entries, planned or played.

    :param db: Database session; the caller commits.
    :param setlist: The setlist.
    :raises SetlistGoneError: When somebody else has deleted it meanwhile.
    """
    # The imports that wait for it first, as whoever confirms one does (#1085)
    lock_imports(db, setlist)
    lock_setlist(db, setlist)
    db.delete(setlist)
