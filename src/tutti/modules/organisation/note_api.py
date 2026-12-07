# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the notes and the review of a project (#449).

Below ``/api/v1/g/{slug}/organisation``: ``GET|POST …/projects/{project_id}/notes`` list the
notes of a project (newest day first) and add one, ``GET|PATCH|DELETE …/notes/{note_id}`` read,
change and delete one.
``GET|PUT …/projects/{project_id}/review`` read and write the review of a project; an empty text
removes it. Texts are plain with headings (``# ``) and paragraphs (blank lines), as the loan terms;
a client draws them itself and never as HTML. Reading needs the read permission of the module
(checked by the registry), writing ``organisation.schreiben``. A note or project of another group
answers 404, a value that breaks a rule 422 with a German message.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PlanningNote, PlanningProject
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.notes import (
    MAX_TEXT,
    NoteValues,
    create_note,
    delete_note,
    note_in_group,
    notes,
    review_of,
    set_review,
    update_note,
)
from tutti.modules.organisation.service import MAX_NAME, PlanningError

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ProjectNoteOut(BaseModel):
    """A note of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for the project")
    title: str
    body: str | None = Field(
        description="Plain text: blank lines separate paragraphs, `# ` starts a heading"
    )
    noted_on: date = Field(description="Day the note is about")
    author_name: str | None = Field(description="Who wrote it, `null` when unknown")
    created_at: datetime
    updated_at: datetime


class ProjectNoteInput(BaseModel):
    """A new note."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT, description="Plain text with headings")
    noted_on: date | None = Field(None, description="Day of the note, empty for today")
    package_id: uuid.UUID | None = Field(None, description="Work package of the same project")


class ProjectNotePatch(BaseModel):
    """Changes to a note; only the fields sent change."""

    title: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT)
    noted_on: date | None = None
    package_id: uuid.UUID | None = None


class ReviewOut(BaseModel):
    """The review of a project."""

    project_id: uuid.UUID
    text: str | None = Field(description="Plain text with headings, `null` without a review")
    updated_at: datetime | None = Field(description="When it was written last")
    updated_by_name: str | None = Field(description="Who wrote it last")


class ReviewInput(BaseModel):
    """The review of a project; an empty text removes it."""

    text: str | None = Field(None, max_length=MAX_TEXT)


def project_note_out(note: PlanningNote) -> ProjectNoteOut:
    """Converts a note.

    :param note: The note.
    :return: The answer.
    """
    return ProjectNoteOut(
        id=note.id,
        project_id=note.project_id,
        package_id=note.package_id,
        title=note.title,
        body=note.body,
        noted_on=note.noted_on,
        author_name=note.author_name,
        created_at=note.created_at,
        updated_at=note.updated_at,
    )


def review_out(db: DbSession, project: PlanningProject) -> ReviewOut:
    """Converts the review of a project, also when it has none.

    :param db: Database session.
    :param project: The project.
    :return: The answer.
    """
    review = review_of(db, project)
    return ReviewOut(
        project_id=project.id,
        text=review.text if review else None,
        updated_at=review.updated_at if review else None,
        updated_by_name=(review.updated_by or None) if review else None,
    )


def get_note(note_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningNote:
    """Loads the note of the path from the group.

    :param note_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The note.
    :raises HTTPException: 404 for a note of another group.
    """
    try:
        return note_in_group(db, ctx.group, note_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


NoteByPath = Annotated[PlanningNote, Depends(get_note)]


@router.get("/projects/{project_id}/notes")
def list_notes(project: ProjectByPath, db: DbSession) -> list[ProjectNoteOut]:
    """Lists the notes of a project, the newest day first.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The notes.
    """
    return [project_note_out(note) for note in notes(db, project)]


@router.post("/projects/{project_id}/notes", status_code=status.HTTP_201_CREATED)
def create_note_api(
    body: ProjectNoteInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ProjectNoteOut:
    """Adds a note to a project, written by the caller.

    :param body: Title, text, day and work package.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new note.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = NoteValues(
        title=body.title, body=body.body, noted_on=body.noted_on, package_id=body.package_id
    )
    try:
        note = create_note(db, ctx.group, project, values, ctx.user)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return project_note_out(note)


@router.get("/notes/{note_id}")
def get_note_api(note: NoteByPath) -> ProjectNoteOut:
    """Reads one note.

    :param note: Note from the path.
    :return: The note.
    """
    return project_note_out(note)


@router.patch("/notes/{note_id}")
def update_note_api(
    body: ProjectNotePatch, ctx: ApiOrganisationWriteAccess, db: DbSession, note: NoteByPath
) -> ProjectNoteOut:
    """Changes a note; only the fields sent change, the author stays.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param note: Note from the path.
    :return: The changed note.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied title.
    """
    sent = body.model_fields_set
    if "title" in sent and body.title is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Das Feld {field} braucht einen Wert.").format(field="title"),
        )
    values = NoteValues(
        title=body.title if "title" in sent else note.title,  # type: ignore[arg-type]
        body=body.body if "body" in sent else note.body,
        noted_on=body.noted_on if "noted_on" in sent and body.noted_on else note.noted_on,
        package_id=body.package_id if "package_id" in sent else note.package_id,
    )
    try:
        update_note(db, note, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return project_note_out(note)


@router.delete("/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note_api(ctx: ApiOrganisationWriteAccess, db: DbSession, note: NoteByPath) -> Response:
    """Deletes a note.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param note: Note from the path.
    :return: Empty answer.
    """
    delete_note(db, note)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/projects/{project_id}/review")
def get_review_api(project: ProjectByPath, db: DbSession) -> ReviewOut:
    """Reads the review of a project; ``text`` is ``null`` without one.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The review.
    """
    return review_out(db, project)


@router.put("/projects/{project_id}/review")
def put_review_api(
    body: ReviewInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ReviewOut:
    """Writes the review of a project; an empty text removes it.

    :param body: The review.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The review as stored.
    :raises HTTPException: 422 for a text that is too long.
    """
    try:
        set_review(db, project, body.text, ctx.user)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return review_out(db, project)
