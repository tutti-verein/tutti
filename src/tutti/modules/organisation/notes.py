# SPDX-License-Identifier: AGPL-3.0-or-later
"""Notes and the review of projects in the module Organisation (#449): the only place writing them.

A note records what was agreed: results of a meeting, arrangements, things to remember. It has a
title, a plain text, the day it is about (today unless entered) and its author, and hangs at a
project, optionally at one of its work packages. The text follows the rules of the loan terms
(#437): blank lines separate paragraphs, a line starting with ``# `` is a heading, nothing else is
markup; pages draw it with the macro ``terms_text`` and never as HTML.

The review is a text of the project itself, written when it is finished: what went well, what to
change next time. ``project_review`` hands it to "Nächstes Mal planen" (#448), which shows the
review of last year's project when the new one is created from it.

Objects are loaded restricted to the group (``*_in_group``); an id of another group raises
``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.date_limits import check_days
from tutti.i18n import _, format_number
from tutti.models import Group, PlanningNote, PlanningPackage, PlanningProject, User
from tutti.models.base import utc_now
from tutti.modules.organisation.service import MAX_DESCRIPTION, MAX_NAME, PlanningError

# Longest text of a note or a review, like a description
MAX_TEXT = MAX_DESCRIPTION


@dataclass(frozen=True)
class NoteValues:
    """Values of a note as entered.

    :param title: Title, required.
    :param body: Plain text with headings and paragraphs, may be empty.
    :param noted_on: Day the note is about; empty takes today.
    :param package_id: Work package of the same project, or none.
    """

    title: str
    body: str | None = None
    noted_on: date | None = None
    package_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ProjectReview:
    """The review of a project, for the project page and for "Nächstes Mal planen" (#448).

    :param project_id: The project.
    :param project_name: Its name, to say whose review it is.
    :param text: The review as stored, plain text with headings.
    :param updated_at: When it was written last.
    :param updated_by: Name of who wrote it last, empty when unknown.
    :param closed_on: Day the project was finished or cancelled, ``None`` while open.
    """

    project_id: uuid.UUID
    project_name: str
    text: str
    updated_at: datetime | None
    updated_by: str
    closed_on: date | None


def _clean(value: str | None, field: str, label: str, limit: int) -> str | None:
    """Trims a text, turns Windows line breaks into one and checks the length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = (value or "").replace("\r\n", "\n").strip()
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                label=label, limit=format_number(limit)
            ),
            field,
        )
    return trimmed or None


# --- Notes ----------------------------------------------------------------------------------


def note_in_group(db: Session, group: Group, note_id: uuid.UUID) -> PlanningNote:
    """Loads a note of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param note_id: Id of the note.
    :return: The note.
    :raises LookupError: when it does not exist in this group.
    """
    note = db.get(PlanningNote, note_id)
    if note is None or note.group_id != group.id:
        raise LookupError(note_id)
    return note


def notes(db: Session, project: PlanningProject) -> list[PlanningNote]:
    """Lists the notes of a project, the newest day first.

    :param db: Database session.
    :param project: The project.
    :return: Notes by day (newest first), then by creation.
    """
    return list(
        db.scalars(
            select(PlanningNote)
            .where(PlanningNote.project_id == project.id)
            .order_by(
                PlanningNote.noted_on.desc(), PlanningNote.created_at.desc(), PlanningNote.id.desc()
            )
        )
    )


def _package_of_project(
    db: Session, project_id: uuid.UUID, package_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that a work package belongs to the project of the note.

    :param db: Database session.
    :param project_id: The project.
    :param package_id: Chosen package, or none.
    :return: The package id, ``None`` for none.
    :raises PlanningError: when the package belongs to another project.
    """
    if package_id is None:
        return None
    package = db.get(PlanningPackage, package_id)
    if package is None or package.project_id != project_id:
        raise PlanningError(_("Dieses Arbeitspaket gehört nicht zum Projekt."), "package_id")
    return package.id


def _apply_note(db: Session, note: PlanningNote, values: NoteValues) -> None:
    """Checks the values of a note and writes them into it.

    :param db: Database session.
    :param note: The note to fill; ``project_id`` is set.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    title = (values.title or "").strip()
    if not title:
        raise PlanningError(_("{label} fehlt.").format(label=_("Der Titel")), "title")
    if len(title) > MAX_NAME:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                label=_("Der Titel"), limit=format_number(MAX_NAME)
            ),
            "title",
        )
    check_days(PlanningError, note, noted_on=values.noted_on)
    note.title = title
    note.body = _clean(values.body, "body", _("Der Text"), MAX_TEXT)
    note.noted_on = values.noted_on or note.noted_on or today()
    note.package_id = _package_of_project(db, note.project_id, values.package_id)


def create_note(
    db: Session,
    group: Group,
    project: PlanningProject,
    values: NoteValues,
    author: User | None,
) -> PlanningNote:
    """Adds a note to a project.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Entered values.
    :param author: Who writes it, ``None`` for the system (seed, import).
    :return: The new note, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    note = PlanningNote(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        author_id=author.id if author is not None else None,
        author_name=author.display_name if author is not None else None,
    )
    _apply_note(db, note, values)
    db.add(note)
    db.flush()
    return note


def update_note(db: Session, note: PlanningNote, values: NoteValues) -> PlanningNote:
    """Changes a note; the author stays who wrote it first.

    :param db: Database session, the caller commits.
    :param note: The note, loaded with ``note_in_group``.
    :param values: Entered values.
    :return: The note, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    _apply_note(db, note, values)
    db.flush()
    return note


def delete_note(db: Session, note: PlanningNote) -> None:
    """Deletes a note.

    :param db: Database session, the caller commits.
    :param note: The note, loaded with ``note_in_group``.
    """
    db.delete(note)
    db.flush()


# --- Review ---------------------------------------------------------------------------------


def set_review(
    db: Session, project: PlanningProject, text: str | None, user: User | None
) -> PlanningProject:
    """Writes the review of a project; an empty text removes it.

    Any status may hold a review, the page offers it once the project is finished or cancelled.

    :param db: Database session, the caller commits.
    :param project: The project, loaded with ``project_in_group``.
    :param text: The review, plain text with headings.
    :param user: Who writes it.
    :return: The project, flushed.
    :raises PlanningError: when the text is too long.
    """
    cleaned = _clean(text, "review", _("Der Rückblick"), MAX_TEXT)
    if cleaned != project.review:
        project.review = cleaned
        project.review_updated_at = utc_now() if cleaned else None
        project.review_updated_by_id = user.id if cleaned and user is not None else None
        db.flush()
    return project


def review_of(db: Session, project: PlanningProject) -> ProjectReview | None:
    """Gives the review of a loaded project.

    :param db: Database session.
    :param project: The project.
    :return: The review, ``None`` when the project has none.
    """
    if not project.review:
        return None
    writer = db.get(User, project.review_updated_by_id) if project.review_updated_by_id else None
    return ProjectReview(
        project_id=project.id,
        project_name=project.name,
        text=project.review,
        updated_at=project.review_updated_at,
        updated_by=writer.display_name if writer is not None else "",
        closed_on=project.closed_on,
    )


def project_review(db: Session, group: Group, project_id: uuid.UUID) -> ProjectReview | None:
    """Gives the review of a project of the group, for "Nächstes Mal planen" (#448).

    The new project is created from last year's (``origin_project_id``); this function shows what
    the club noted back then, without the caller loading the old project itself.

    :param db: Database session.
    :param group: Group of the request.
    :param project_id: The project whose review is wanted.
    :return: The review, ``None`` when the project has none or belongs to another group.
    """
    project = db.get(PlanningProject, project_id)
    if project is None or project.group_id != group.id:
        return None
    return review_of(db, project)
