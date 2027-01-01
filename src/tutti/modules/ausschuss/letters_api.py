# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the letters of the committee (#1433), below ``/api/v1/g/{slug}/committee``.

``GET|POST /letters``, ``GET|PATCH|DELETE /letters/{letter_id}``, ``POST …/mark-sent``,
``POST …/copy``, ``GET …/pdf``; the setup ``GET|POST /letter-templates``,
``PATCH|DELETE /letter-templates/{letter_template_id}`` and ``GET|PUT /letter-settings``. The
address book is shared and has routes of its own (``tutti.address_book.api``). Reading needs the
read permission of the module (checked by the registry), letters are written with
``ausschuss.schreiben``, the setup with ``ausschuss.vorlagen``, a sent letter is deleted only with
``ausschuss.freigeben``. An object of another group answers 404, a value that breaks a rule 422
with a German message, a change of a sent letter 409 (``closed``). Tutti sends no letter: the client
hands the PDF on.
"""

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.address_book.service import MAX_ADDRESS, MAX_EMAIL, AddressValues
from tutti.api.errors import refusal
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.history.api import add_event_routes
from tutti.models import (
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
)
from tutti.modules.ausschuss.access import (
    RELEASE,
    ApiCommitteeTemplatesAccess,
    ApiCommitteeWriteAccess,
)
from tutti.modules.ausschuss.api import unprocessable
from tutti.modules.ausschuss.appointments import can_see_projects, project_names
from tutti.modules.ausschuss.appointments_api import CommitteeProjectOut
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError, lock_and_reread
from tutti.modules.ausschuss.history import LETTER_KIND
from tutti.modules.ausschuss.letter_download import letter_response
from tutti.modules.ausschuss.letter_setup import (
    MAX_FOOTER,
    LetterSettings,
    TemplateValues,
    create_letter_template,
    delete_letter_template,
    letter_settings,
    list_letter_templates,
    store_letter_settings,
    template_values,
    update_letter_template,
)
from tutti.modules.ausschuss.letters import (
    MAX_RECIPIENTS,
    LetterSent,
    LetterValues,
    RecipientValues,
    SentLetterKept,
    copy_letter,
    create_letter,
    delete_letter,
    list_letters,
    mark_sent,
    open_points,
    recipients,
    recipients_of,
    starting_values,
    update_letter,
    values_from,
)
from tutti.modules.ausschuss.loading import (
    letter_in_group,
    letter_template_in_group,
)
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])

_PDF = {200: {"content": {"application/pdf": {}}, "description": "The PDF file"}}
_SALUTATION = "Whole line, e.g. `Liebe Erika,`"


# --- Answers ---------------------------------------------------------------------------------


class LetterTemplateOut(ResponseModel):
    """A template of a letter."""

    id: uuid.UUID
    name: str
    subject: str | None
    salutation: str | None
    body: str | None = Field(description="Markdown with placeholders")
    closing: str | None
    created_at: datetime
    updated_at: datetime


class LetterSettingsBody(RequestModel):
    """Sender and footer of the letters of the group."""

    sender: str = Field("", max_length=MAX_NAME, description="Small line above the address")
    footer: str = Field(
        "",
        max_length=MAX_FOOTER,
        description="Lines at the bottom of every page; a blank line starts the next of at most "
        "three columns",
    )


class LetterRecipientOut(ResponseModel):
    """A recipient of a letter."""

    id: uuid.UUID
    address_id: uuid.UUID | None = Field(
        description="Entry of the address book it follows while the letter is a draft"
    )
    name: str
    contact_person: str | None
    address: str | None
    email: str | None
    salutation: str | None = Field(description="`null` takes the salutation of the letter")


class LetterOpenPointOut(ResponseModel):
    """A placeholder without a value; the letter cannot be marked as sent with it."""

    placeholder: str = Field(description="Name without the braces, e.g. `uhrzeit`")
    recipient: str | None = Field(
        description="Recipient it has no value for, `null` for the whole letter"
    )


class CommitteeLetterSummaryOut(ResponseModel):
    """A letter in the list, without its texts."""

    id: uuid.UUID
    subject: str
    status: Literal["draft", "sent"]
    written_on: date = Field(description="Day above the subject")
    sent_on: date | None = Field(description="Day it was marked as sent")
    project: CommitteeProjectOut | None = Field(
        description="Project of the organisation; `null` without one, and for callers who may "
        "not read the organisation"
    )
    recipient_names: list[str]
    created_at: datetime
    updated_at: datetime


class CommitteeLetterPage(PageOut[CommitteeLetterSummaryOut]):
    """One page of the letters."""


class CommitteeLetterOut(ResponseModel):
    """A letter."""

    id: uuid.UUID
    subject: str
    status: Literal["draft", "sent"]
    salutation: str | None = Field(description="For recipients without their own")
    body: str | None = Field(description="Markdown")
    place: str | None
    written_on: date = Field(description="Day above the subject")
    closing: str | None
    signer: str | None = Field(description="Name below the signature")
    signer_role: str | None = Field(description="Office below the name")
    sent_on: date | None = Field(description="Day it was marked as sent")
    project: CommitteeProjectOut | None = Field(
        description="Project of the organisation; `null` without one, and for callers who may "
        "not read the organisation"
    )
    recipients: list[LetterRecipientOut] = Field(
        description="Each gets a letter of their own; empty for a sheet without an address"
    )
    open_points: list[LetterOpenPointOut]
    created_at: datetime
    updated_at: datetime


def template_out(template: CommitteeLetterTemplate) -> LetterTemplateOut:
    """Converts a template.

    :param template: The template.
    :return: The answer.
    """
    return LetterTemplateOut.model_validate(template, from_attributes=True)


def _status(letter: CommitteeLetter) -> Literal["draft", "sent"]:
    """Names the state of a letter.

    :param letter: The letter.
    :return: ``draft`` or ``sent``.
    """
    return "draft" if letter.sent_on is None else "sent"


def _project_out(
    letter: CommitteeLetter, names: dict[uuid.UUID, str]
) -> CommitteeProjectOut | None:
    """Names the project of a letter.

    :param letter: The letter.
    :param names: Names the caller may see (``project_names``).
    :return: The project, ``None`` without one to name.
    """
    name = names.get(letter.link_id) if letter.link_id else None
    return CommitteeProjectOut(id=letter.link_id, name=name) if name and letter.link_id else None


def summaries_out(
    db: Session, ctx: ApiGroupAccess, letters: Sequence[CommitteeLetter]
) -> list[CommitteeLetterSummaryOut]:
    """Converts letters for the list.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param letters: The letters of the page.
    :return: The answers.
    """
    names = project_names(db, ctx.group, letters, can_see_projects(ctx))
    addressed = recipients_of(db, [letter.id for letter in letters])
    return [
        CommitteeLetterSummaryOut(
            id=letter.id,
            subject=letter.subject,
            status=_status(letter),
            written_on=letter.written_on,
            sent_on=letter.sent_on,
            project=_project_out(letter, names),
            recipient_names=[each.name for each in addressed.get(letter.id, [])],
            created_at=letter.created_at,
            updated_at=letter.updated_at,
        )
        for letter in letters
    ]


def recipient_out(row: CommitteeLetterRecipient) -> LetterRecipientOut:
    """Converts a recipient.

    :param row: The recipient.
    :return: The answer.
    """
    return LetterRecipientOut.model_validate(row, from_attributes=True)


def letter_out(db: Session, ctx: ApiGroupAccess, letter: CommitteeLetter) -> CommitteeLetterOut:
    """Converts a letter with its recipients.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param letter: The letter.
    :return: The answer.
    """
    addressed = recipients(db, letter)
    points = open_points(letter, addressed) if letter.sent_on is None else []
    return CommitteeLetterOut(
        id=letter.id,
        subject=letter.subject,
        status=_status(letter),
        salutation=letter.salutation,
        body=letter.body,
        place=letter.place,
        written_on=letter.written_on,
        closing=letter.closing,
        signer=letter.signer,
        signer_role=letter.signer_role,
        sent_on=letter.sent_on,
        project=_project_out(letter, project_names(db, ctx.group, [letter], can_see_projects(ctx))),
        recipients=[recipient_out(each) for each in addressed],
        open_points=[
            LetterOpenPointOut(placeholder=point.name, recipient=point.recipient)
            for point in points
        ],
        created_at=letter.created_at,
        updated_at=letter.updated_at,
    )


# --- Inputs ----------------------------------------------------------------------------------


_PLACEHOLDERS = (
    "`{projekt}`, `{tag}` and `{ort}` are filled from the project, `{uhrzeit}` by hand, "
    "`{verein}` and `{ansprechperson}` for every recipient"
)


class LetterTemplateInput(RequestModel):
    """A new template of a letter."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    subject: str | None = Field(None, max_length=MAX_NAME, description=_PLACEHOLDERS)
    salutation: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT, description=f"Markdown; {_PLACEHOLDERS}")
    closing: str | None = Field(None, max_length=MAX_NAME)


class LetterTemplatePatch(RequestModel):
    """Changes to a template; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    subject: str | None = Field(None, max_length=MAX_NAME, description=_PLACEHOLDERS)
    salutation: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT, description=f"Markdown; {_PLACEHOLDERS}")
    closing: str | None = Field(None, max_length=MAX_NAME)


class LetterRecipientInput(RequestModel):
    """A recipient in the whole list of a letter."""

    id: uuid.UUID | None = Field(None, description="Of a recipient the letter has already")
    address_id: uuid.UUID | None = Field(
        None,
        description="Entry of the address book. Its data are taken and the fields below ignored; "
        "send `null` to enter data of your own",
    )
    name: str | None = Field(None, max_length=MAX_NAME, description="Needed without `address_id`")
    contact_person: str | None = Field(None, max_length=MAX_NAME)
    address: str | None = Field(None, max_length=MAX_ADDRESS)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    salutation: str | None = Field(None, max_length=MAX_NAME, description=_SALUTATION)


_RECIPIENTS = "The whole list in its order; each gets a letter of their own"


class CommitteeLetterInput(RequestModel):
    """A new draft. What is not sent comes from the template or from the last letter."""

    letter_template_id: uuid.UUID | None = Field(None, description="Template to start from")
    subject: str | None = Field(
        None, max_length=MAX_NAME, description="Needed without a template that has one"
    )
    salutation: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT, description=f"Markdown; {_PLACEHOLDERS}")
    place: str | None = Field(None, max_length=MAX_NAME)
    written_on: Omittable[date] = Field(None, description="Default: today")
    closing: str | None = Field(None, max_length=MAX_NAME)
    signer: str | None = Field(None, max_length=MAX_NAME)
    signer_role: str | None = Field(None, max_length=MAX_NAME)
    project_id: uuid.UUID | None = Field(
        None, description="Project of the organisation; needs `organisation.lesen`"
    )
    recipients: list[LetterRecipientInput] = Field(
        default_factory=list, max_length=MAX_RECIPIENTS, description=_RECIPIENTS
    )


class CommitteeLetterPatch(RequestModel):
    """Changes to a draft; only the fields sent change."""

    subject: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    salutation: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT, description=f"Markdown; {_PLACEHOLDERS}")
    place: str | None = Field(None, max_length=MAX_NAME)
    written_on: Omittable[date] = None
    closing: str | None = Field(None, max_length=MAX_NAME)
    signer: str | None = Field(None, max_length=MAX_NAME)
    signer_role: str | None = Field(None, max_length=MAX_NAME)
    project_id: uuid.UUID | None = Field(
        None, description="`null` removes the project; needs `organisation.lesen`"
    )
    recipients: Omittable[list[LetterRecipientInput]] = Field(
        None, max_length=MAX_RECIPIENTS, description=_RECIPIENTS
    )


def entered_recipients(entries: Sequence[LetterRecipientInput]) -> list[RecipientValues]:
    """Converts the recipients of a request.

    :param entries: The entries.
    :return: The values for the service.
    """
    return [
        RecipientValues(
            id=each.id,
            address_id=each.address_id,
            contact=AddressValues(
                name=each.name or "",
                contact_person=each.contact_person,
                address=each.address,
                email=each.email,
                salutation=each.salutation,
            ),
        )
        for each in entries
    ]


# --- Loading ---------------------------------------------------------------------------------


def get_letter(letter_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeLetter:
    """Loads the letter of the path from the group.

    :param letter_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The letter.
    :raises HTTPException: 404 for a letter of another group.
    """
    try:
        return letter_in_group(db, ctx.group, letter_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_letter_template(
    letter_template_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> CommitteeLetterTemplate:
    """Loads the template of the path from the group.

    :param letter_template_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return letter_template_in_group(db, ctx.group, letter_template_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


LetterByPath = Annotated[CommitteeLetter, Depends(get_letter)]
LetterTemplateByPath = Annotated[CommitteeLetterTemplate, Depends(get_letter_template)]


def refused(error: CommitteeError) -> HTTPException:
    """Turns a refused change into the answer.

    :param error: Error of a service.
    :return: 409 for a sent letter, else 422.
    """
    if isinstance(error, LetterSent):
        return refusal(status.HTTP_409_CONFLICT, error)
    return unprocessable(error)


# --- Letters ---------------------------------------------------------------------------------


@router.get("/letters")
def list_letters_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    status_filter: Annotated[
        Literal["draft", "sent"] | None, Query(alias="status", description="Only this status")
    ] = None,
    project_id: Annotated[
        uuid.UUID | None,
        Query(description="Only of this project; empty without `organisation.lesen`"),
    ] = None,
    q: Annotated[
        str,
        Query(max_length=MAX_NAME, description="Text in subject, letter or name of a recipient"),
    ] = "",
) -> CommitteeLetterPage:
    """Lists the letters, drafts first, then the newest.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param status_filter: Only this status (query parameter ``status``).
    :param project_id: Only letters of this project.
    :param q: Text to look for.
    :return: The page, without the texts of the letters.
    """
    # Without the organisation the filter must not tell that a letter belongs to a project
    hidden = project_id is not None and not can_see_projects(ctx)
    found = (
        []
        if hidden
        else list_letters(db, ctx.group, state=status_filter, project_id=project_id, query=q)
    )
    page = summaries_out(db, ctx, paging.slice(found))
    return CommitteeLetterPage(**paging.of(page, len(found)))


@router.post("/letters", status_code=status.HTTP_201_CREATED)
def create_letter_api(
    body: CommitteeLetterInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeLetterOut:
    """Writes a new draft, from a template when one is named.

    What is not sent is filled in: the texts from the template, the place from the last letter of
    the group, the signer from the last letter of the caller, the day is today.

    :param body: The letter.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new draft.
    :raises HTTPException: 404 for a template of another group, 422 for a value that breaks a rule.
    """
    template = None
    if body.letter_template_id is not None:
        template = get_letter_template(body.letter_template_id, ctx, db)
    sent = body.model_dump(exclude_unset=True, exclude={"letter_template_id", "recipients"})
    if sent.get("subject", "") is None:
        del sent["subject"]
    values: LetterValues = replace(starting_values(db, ctx.group, ctx.user, template), **sent)
    try:
        letter = create_letter(
            db,
            ctx.group,
            ctx.user,
            values,
            addressed=entered_recipients(body.recipients),
            may_link_project=can_see_projects(ctx),
        )
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return letter_out(db, ctx, letter)


@router.get("/letters/{letter_id}")
def get_letter_api(ctx: ApiGroupAccess, db: DbSession, letter: LetterByPath) -> CommitteeLetterOut:
    """Reads a letter with its recipients.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: The letter.
    """
    return letter_out(db, ctx, letter)


@router.patch("/letters/{letter_id}")
def update_letter_api(
    body: CommitteeLetterPatch, ctx: ApiCommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> CommitteeLetterOut:
    """Changes a draft; only the fields sent change.

    :param body: Fields to change; `recipients` replaces the whole list.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: The changed letter.
    :raises HTTPException: 409 for a sent letter, 422 for a value that breaks a rule.
    """
    sent = body.model_dump(exclude_unset=True, exclude={"recipients"})
    sees = can_see_projects(ctx)
    # Before the values are read: a field that is not sent keeps what somebody saved just now
    lock_and_reread(db, letter)
    try:
        update_letter(
            db,
            ctx.group,
            letter,
            replace(values_from(letter), **sent),
            addressed=entered_recipients(body.recipients) if body.recipients is not None else None,
            may_link_project=sees,
            keep_project="project_id" not in sent or not sees,
        )
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return letter_out(db, ctx, letter)


@router.delete("/letters/{letter_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_letter_api(
    request: Request, ctx: ApiCommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> Response:
    """Deletes a letter; a sent one goes with its PDF and needs ``ausschuss.freigeben``.

    :param request: Current request, for the settings.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: Empty answer.
    :raises HTTPException: 403 for a sent letter without ``ausschuss.freigeben``.
    """
    try:
        delete_letter(db, request.app.state.settings, letter, may_delete_sent=ctx.can(RELEASE))
    except SentLetterKept:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/letters/{letter_id}/mark-sent")
def mark_letter_sent_api(
    request: Request, ctx: ApiCommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> CommitteeLetterOut:
    """Marks a letter as sent: stores its PDF and closes it. Tutti itself sends nothing.

    :param request: Current request, for the settings.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: The closed letter.
    :raises HTTPException: 409 for a letter that is sent already, 422 without a text or with a
        placeholder that has no value, 409 when the storage of the
        account is full.
    """
    try:
        mark_sent(db, request.app.state.settings, ctx.group, letter)
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return letter_out(db, ctx, letter)


@router.post("/letters/{letter_id}/copy", status_code=status.HTTP_201_CREATED)
def copy_letter_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> CommitteeLetterOut:
    """Makes a new draft with the same texts and recipients and the day of today.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path, draft or sent.
    :return: The new draft.
    :raises HTTPException: 422 for a recipient that breaks a rule.
    """
    try:
        copy = copy_letter(db, letter, ctx.user)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return letter_out(db, ctx, copy)


@router.get("/letters/{letter_id}/pdf", response_class=Response, responses=_PDF)
def get_letter_pdf(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    letter: LetterByPath,
    recipient_id: Annotated[
        uuid.UUID | None, Query(description="Only the letter of this recipient")
    ] = None,
) -> Response:
    """Prints a letter as a PDF: a draft as it is now, a sent letter as it was sent.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param recipient_id: Only the letter of this recipient, default all in one file.
    :return: The PDF.
    :raises HTTPException: 404 for a recipient the letter does not have or a file that is gone.
    """
    try:
        return letter_response(request, db, ctx, letter, recipient_id)
    except CommitteeError as error:
        raise unprocessable(error) from None


add_event_routes(
    router,
    path="/letters/{letter_id}",
    kind_key=LETTER_KIND,
    loader=LetterByPath,
    name="letter",
    label="a letter",
)


# --- Setup -----------------------------------------------------------------------------------


@router.get("/letter-templates")
def list_letter_templates_api(ctx: ApiGroupAccess, db: DbSession) -> list[LetterTemplateOut]:
    """Lists the templates of letters by name.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The templates.
    """
    return [template_out(each) for each in list_letter_templates(db, ctx.group)]


@router.post("/letter-templates", status_code=status.HTTP_201_CREATED)
def create_letter_template_api(
    body: LetterTemplateInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> LetterTemplateOut:
    """Adds a template of a letter.

    :param body: The template.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The new template.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    try:
        template = create_letter_template(db, ctx.group, TemplateValues(**body.model_dump()))
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return template_out(template)


@router.patch("/letter-templates/{letter_template_id}")
def update_letter_template_api(
    body: LetterTemplatePatch,
    ctx: ApiCommitteeTemplatesAccess,
    db: DbSession,
    template: LetterTemplateByPath,
) -> LetterTemplateOut:
    """Changes a template; letters written from it stay as they are.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The changed template.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    lock_and_reread(db, template)
    values = replace(template_values(template), **body.model_dump(exclude_unset=True))
    try:
        update_letter_template(db, template, values)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return template_out(template)


@router.delete("/letter-templates/{letter_template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_letter_template_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession, template: LetterTemplateByPath
) -> Response:
    """Deletes a template; letters written from it stay as they are.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Empty answer.
    """
    delete_letter_template(db, template)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/letter-settings")
def get_letter_settings(ctx: ApiGroupAccess, db: DbSession) -> LetterSettingsBody:
    """Reads sender and footer of the letters.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The settings, empty while none were set.
    """
    return LetterSettingsBody(**vars(letter_settings(db, ctx.group)))


@router.put("/letter-settings")
def put_letter_settings(
    body: LetterSettingsBody, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> LetterSettingsBody:
    """Sets sender and footer of the letters. Letters already sent keep theirs.

    :param body: The whole settings.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The settings as stored.
    :raises HTTPException: 422 for a footer with too many lines.
    """
    try:
        stored = store_letter_settings(db, ctx.group, LetterSettings(**body.model_dump()))
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return LetterSettingsBody(**vars(stored))
