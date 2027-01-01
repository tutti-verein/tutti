# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages "Schreiben" of the committee (#1433), below ``/g/{slug}/committee/letters``.

``/letters`` lists drafts and sent letters and starts a new one from a template,
``/letters/{id}`` shows a letter with its recipients and everything that is done with it (PDF,
share, mark as sent, copy, delete), ``/letters/{id}/edit`` is the form of its texts. They have a
page of their own so that no button beside them works on an older state than the one on the screen.
The setup is in ``letter_setup_routes.py``, the address book is shared (``tutti.address_book``).

Reading needs the read permission of the module (checked by the registry), changing
``ausschuss.schreiben``, deleting a sent letter ``ausschuss.freigeben`` (403 without); a letter of
another group answers 404. Tutti sends nothing itself: ``static/js/letter-share.js`` hands the PDF
to the apps of the device, a ``mailto:`` link opens the mail program.
"""

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.address_book.service import (
    MAX_ADDRESS,
    MAX_EMAIL,
    AddressError,
    AddressValues,
    create_address,
    list_addresses,
)
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import CommitteeLetter, CommitteeLetterRecipient
from tutti.modules.ausschuss.access import RELEASE, WRITE, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_views import project_choices
from tutti.modules.ausschuss.appointments import can_see_projects, project_names
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError, lock_and_reread
from tutti.modules.ausschuss.history import LETTER_KIND
from tutti.modules.ausschuss.letter_download import letter_response
from tutti.modules.ausschuss.letter_setup import list_letter_templates
from tutti.modules.ausschuss.letter_texts import PLACEHOLDERS
from tutti.modules.ausschuss.letter_views import letter_rows, open_point_texts, recipient_row
from tutti.modules.ausschuss.letters import (
    DRAFT,
    SENT,
    LetterSent,
    LetterValues,
    RecipientValues,
    SentLetterKept,
    as_entered,
    copy_letter,
    create_letter,
    delete_letter,
    list_letters,
    mark_sent,
    open_points,
    recipients,
    recipients_of,
    set_recipients,
    starting_values,
    update_letter,
    values_from,
)
from tutti.modules.ausschuss.loading import letter_in_group, letter_template_in_group
from tutti.modules.ausschuss.setup_forms import committee_path, parse_date, parse_uuid, refuse
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class NewLetterForm(BaseModel):
    """What a new letter starts with."""

    subject: str = ""
    template: str = ""
    project: str = ""


class LetterForm(BaseModel):
    """Texts and head of a letter, as text."""

    subject: str = ""
    salutation: str = ""
    body: str = ""
    closing: str = ""
    place: str = ""
    written_on: str = ""
    signer: str = ""
    signer_role: str = ""
    project_id: str = ""


class RecipientForm(BaseModel):
    """A recipient typed in; ``remember`` also adds it to the address book."""

    name: str = ""
    contact_person: str = ""
    address: str = ""
    email: str = ""
    salutation: str = ""
    remember: str = ""

    def contact(self) -> AddressValues:
        """Reads the typed data.

        :return: The values for the services.
        """
        return AddressValues(
            name=self.name,
            contact_person=self.contact_person,
            address=self.address,
            email=self.email,
            salutation=self.salutation,
        )


def letters_page(ctx: GroupContext, tail: str = "") -> str:
    """Builds a path below the page "Schreiben".

    :param ctx: Group context.
    :param tail: Path behind it, starting with a slash.
    :return: ``/g/<slug>/committee/letters<tail>``.
    """
    return committee_path(ctx, f"/letters{tail}")


def letter_page(ctx: GroupContext, letter: CommitteeLetter, tail: str = "") -> str:
    """Builds a path below the page of a letter.

    :param ctx: Group context.
    :param letter: The letter.
    :param tail: What follows.
    :return: ``/g/<slug>/committee/letters/<id><tail>``.
    """
    return letters_page(ctx, f"/{letter.id}{tail}")


def get_letter(letter_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> CommitteeLetter:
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
        raise not_found() from None


LetterByPath = Annotated[CommitteeLetter, Depends(get_letter)]


def _project_id(value: str, field: str) -> uuid.UUID | None:
    """Reads the chosen project.

    :param value: Id from the selection, empty for none.
    :param field: Form field for the message.
    :return: The id.
    :raises CommitteeError: for a text that is no id.
    """
    return parse_uuid(value, field, _("Dieses Projekt gibt es nicht."))


# --- List ------------------------------------------------------------------------------------


@router.get("/letters", response_class=HTMLResponse)
def list_letters_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=MAX_NAME)] = "",
    state: Annotated[str, Query(max_length=16)] = "",
    project: Annotated[str, Query(max_length=64)] = "",
) -> HTMLResponse:
    """Shows the letters of the committee, drafts first.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param q: Text in subject, letter or name of a recipient.
    :param state: ``draft`` or ``sent``; anything else shows both.
    :param project: Only letters of this project, for readers of the organisation.
    :return: The page.
    """
    state = state if state in (DRAFT, SENT) else ""
    projects = project_choices(db, ctx)
    chosen = next((each for each, _name in projects if str(each) == project), None)
    found = list_letters(db, ctx.group, state=state or None, project_id=chosen, query=q)
    rows = letter_rows(
        found,
        recipients_of(db, [letter.id for letter in found]),
        project_names(db, ctx.group, found, can_see_projects(ctx)),
    )
    return templates.TemplateResponse(
        request,
        "ausschuss/letters.html",
        {
            "ctx": ctx,
            "drafts": [row for row in rows if not row.sent],
            "sent": [row for row in rows if row.sent],
            "q": q,
            "state": state,
            "chosen": chosen,
            "filtered": bool(q.strip() or state or chosen),
            "projects": projects,
            "letter_templates": list_letter_templates(db, ctx.group),
            "max_name": MAX_NAME,
            "base": committee_path(ctx),
        },
    )


@router.post("/letters", response_model=None)
def create_letter_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[NewLetterForm, Form()],
) -> RedirectResponse:
    """Starts a letter from a template or empty and opens the form of its texts.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form; an empty subject takes the one of the template.
    :return: Redirect to the form, or back with a toast.
    """
    try:
        template_id = parse_uuid(form.template, "template", _("Diese Vorlage gibt es nicht."))
        template = None
        if template_id is not None:
            try:
                template = letter_template_in_group(db, ctx.group, template_id)
            except LookupError:
                raise CommitteeError(_("Diese Vorlage gibt es nicht."), "template") from None
        start = starting_values(db, ctx.group, ctx.user, template)
        values = LetterValues(
            **{
                **vars(start),
                "subject": form.subject.strip() or start.subject,
                "project_id": _project_id(form.project, "project"),
            }
        )
        letter = create_letter(
            db, ctx.group, ctx.user, values, may_link_project=can_see_projects(ctx)
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letters_page(ctx), {"project_id": "project"})
    db.commit()
    return redirect_to(letter_page(ctx, letter, "/edit"))


# --- One letter --------------------------------------------------------------------------------


@router.get("/letters/{letter_id}", response_class=HTMLResponse)
def show_letter(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    letter: LetterByPath,
    history: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Shows a letter with its recipients and what can be done with it.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param history: Whether to load the history below the page.
    :return: The page.
    """
    addressed = recipients(db, letter)
    sent = letter.sent_on is not None
    can_write = ctx.can(WRITE)
    listed = {row.address_id for row in addressed}
    names = project_names(db, ctx.group, [letter], can_see_projects(ctx))
    return templates.TemplateResponse(
        request,
        "ausschuss/letter.html",
        {
            "ctx": ctx,
            "letter": letter,
            "sent": sent,
            "project": names.get(letter.link_id) if letter.link_id else None,
            "recipients": [recipient_row(letter, row) for row in addressed],
            "open_points": [] if sent else open_point_texts(open_points(letter, addressed)),
            "addresses": [each for each in list_addresses(db, ctx.group) if each.id not in listed]
            if can_write and not sent
            else [],
            "can_write": can_write,
            "can_delete": can_write and (not sent or ctx.can(RELEASE)),
            "max_name": MAX_NAME,
            "max_address": MAX_ADDRESS,
            "max_email": MAX_EMAIL,
            "base": committee_path(ctx),
            "page": letter_page(ctx, letter),
            "history_url": letter_page(ctx, letter, "/history") if history else None,
        },
    )


def _form_page(
    request: Request,
    db: Session,
    ctx: GroupContext,
    letter: CommitteeLetter,
    form: LetterForm,
    error: CommitteeError | None = None,
) -> HTMLResponse:
    """Renders the form of the texts.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context.
    :param letter: The draft.
    :param form: Values of the fields.
    :param error: Why the entry was refused, ``None`` when the page is opened.
    :return: The page, 422 with an error.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/letter_form.html",
        {
            "ctx": ctx,
            "letter": letter,
            "form": form,
            "errors": errors_at(error),
            "projects": project_choices(db, ctx),
            "can_see_projects": can_see_projects(ctx),
            "placeholders": PLACEHOLDERS,
            "max_name": MAX_NAME,
            "max_text": MAX_TEXT,
            "page": letter_page(ctx, letter),
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT if error else status.HTTP_200_OK,
    )


@router.get("/letters/{letter_id}/edit", response_model=None)
def edit_letter(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> HTMLResponse | RedirectResponse:
    """Shows the form of the texts of a draft.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: The form; a sent letter leads to its page.
    """
    if letter.sent_on is not None:
        return refuse(request, LetterSent(), letter_page(ctx, letter))
    values = values_from(letter)
    form = LetterForm(
        **{name: str(value) for name, value in vars(values).items() if value is not None}
    )
    return _form_page(request, db, ctx, letter, form)


@router.post("/letters/{letter_id}/edit", response_model=None)
def update_letter_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    form: Annotated[LetterForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Saves the texts of a draft.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param form: The sent form; the project is kept for a writer who may not see projects.
    :return: Redirect to the letter, or the form with the message and what was typed.
    """
    sees = can_see_projects(ctx)
    try:
        written_on = parse_date(form.written_on, "written_on")
        if written_on is None:
            raise CommitteeError(_("Bitte das Datum angeben."), "written_on")
        update_letter(
            db,
            ctx.group,
            letter,
            LetterValues(
                subject=form.subject,
                written_on=written_on,
                salutation=form.salutation,
                body=form.body,
                place=form.place,
                closing=form.closing,
                signer=form.signer,
                signer_role=form.signer_role,
                project_id=_project_id(form.project_id, "project_id"),
            ),
            may_link_project=sees,
            keep_project=not sees,
        )
    except LetterSent as error:
        db.rollback()
        return refuse(request, error, letter_page(ctx, letter))
    except CommitteeError as error:
        db.rollback()
        return _form_page(request, db, ctx, letter, form, error)
    db.commit()
    flash(request, _("Schreiben gespeichert."))
    return redirect_to(letter_page(ctx, letter))


@router.get("/letters/{letter_id}/pdf", response_class=Response)
def letter_pdf_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    letter: LetterByPath,
    recipient: Annotated[uuid.UUID | None, Query()] = None,
) -> Response:
    """Prints a letter as a PDF: a draft as it is now, a sent letter as it was sent.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param recipient: Only the letter of this recipient, default all in one file.
    :return: The PDF, or back to the letter with a toast when it is too long.
    :raises HTTPException: 404 for a recipient the letter does not have or a file that is gone.
    """
    try:
        return letter_response(request, db, ctx, letter, recipient)
    except CommitteeError as error:
        return refuse(request, error, letter_page(ctx, letter))


@router.post("/letters/{letter_id}/mark-sent", response_model=None)
def mark_letter_sent(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> RedirectResponse:
    """Marks a letter as sent: files its PDF and closes it.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: Redirect to the letter, with a toast.
    :raises HTTPException: when the storage of the account is full.
    """
    try:
        mark_sent(db, request.app.state.settings, ctx.group, letter)
    except QuotaExceededError as quota:
        db.rollback()
        raise web_error(quota) from quota
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letter_page(ctx, letter))
    db.commit()
    flash(request, _("Als verschickt markiert, das PDF ist abgelegt."))
    return redirect_to(letter_page(ctx, letter))


@router.post("/letters/{letter_id}/copy", response_model=None)
def copy_letter_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> RedirectResponse:
    """Makes a new draft from a letter and opens it.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: Redirect to the new draft, with a toast.
    """
    try:
        copy = copy_letter(db, letter, ctx.user)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letter_page(ctx, letter))
    db.commit()
    flash(request, _("Kopie angelegt, du bearbeitest jetzt den neuen Entwurf."))
    return redirect_to(letter_page(ctx, copy))


@router.post("/letters/{letter_id}/delete", response_model=None)
def delete_letter_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, letter: LetterByPath
) -> RedirectResponse:
    """Deletes a letter, a sent one with its PDF.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :return: Redirect to the list, with a toast.
    :raises HTTPException: 403 for a sent letter without ``ausschuss.freigeben``.
    """
    try:
        delete_letter(db, request.app.state.settings, letter, may_delete_sent=ctx.can(RELEASE))
    except SentLetterKept:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN) from None
    db.commit()
    flash(request, _("Schreiben gelöscht."))
    return redirect_to(letters_page(ctx))


# --- Recipients --------------------------------------------------------------------------------
#
# The service takes the whole list. The routes change one entry of it, so they lock the letter
# before they read the list: two people adding a recipient at the same moment keep both.


def _change_recipients(
    request: Request,
    db: Session,
    ctx: GroupContext,
    letter: CommitteeLetter,
    entered: Sequence[RecipientValues],
    message: str,
    remember: AddressValues | None = None,
) -> RedirectResponse:
    """Writes a new list of recipients and goes back to the letter.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context.
    :param letter: The letter.
    :param entered: The whole new list.
    :param message: Text of the toast.
    :param remember: Also add this to the address book.
    :return: Redirect to the recipients, or back with what was refused.
    """
    page = letter_page(ctx, letter)
    try:
        if remember is not None:
            address = create_address(db, ctx.group, remember)
            entered = [*entered, RecipientValues(address_id=address.id)]
        set_recipients(db, letter, entered)
    except AddressError as error:
        db.rollback()
        return refuse(request, CommitteeError(str(error), error.field), page)
    except CommitteeError as error:
        db.rollback()
        # The service names a field by its place in the list, the dialog shows one recipient
        plain = error.field.rsplit(".", 1)[-1] if error.field else ""
        return refuse(request, error, page, {error.field: plain} if error.field else None)
    db.commit()
    flash(request, message)
    return redirect_to(f"{page}#recipients")


def _own_recipient(
    rows: Sequence[CommitteeLetterRecipient], recipient_id: uuid.UUID
) -> CommitteeLetterRecipient:
    """Finds the recipient of the path among those of the letter.

    :param rows: Recipients of the letter.
    :param recipient_id: Id from the path.
    :return: The recipient.
    :raises HTTPException: 404 for one of another letter.
    """
    for row in rows:
        if row.id == recipient_id:
            return row
    raise not_found()


@router.post("/letters/{letter_id}/recipients", response_model=None)
def add_recipient(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    form: Annotated[RecipientForm, Form()],
) -> RedirectResponse:
    """Adds a recipient typed in, on request to the address book as well.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param form: The sent form.
    :return: Redirect to the letter, with a toast.
    """
    lock_and_reread(db, letter)
    entered = [as_entered(row) for row in recipients(db, letter)]
    remember = form.contact() if form.remember == "1" else None
    if remember is None:
        entered.append(RecipientValues(contact=form.contact()))
    return _change_recipients(
        request, db, ctx, letter, entered, _("Empfänger hinzugefügt."), remember
    )


@router.post("/letters/{letter_id}/recipients/from-book", response_model=None)
def add_recipients_from_book(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    address: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> RedirectResponse:
    """Adds entries of the address book as recipients.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param address: Ids of the ticked entries.
    :return: Redirect to the letter, with a toast.
    """
    if not address:
        nothing = CommitteeError(_("Bitte mindestens einen Eintrag wählen."), "address")
        return refuse(request, nothing, letter_page(ctx, letter))
    lock_and_reread(db, letter)
    entered = [as_entered(row) for row in recipients(db, letter)]
    entered += [RecipientValues(address_id=each) for each in address]
    return _change_recipients(request, db, ctx, letter, entered, _("Empfänger hinzugefügt."))


@router.post("/letters/{letter_id}/recipients/{recipient_id}", response_model=None)
def update_recipient(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    recipient_id: uuid.UUID,
    form: Annotated[RecipientForm, Form()],
) -> RedirectResponse:
    """Changes a recipient of this letter only; from then on it no longer follows the address book.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param recipient_id: Recipient from the path.
    :param form: The sent form.
    :return: Redirect to the letter, with a toast.
    :raises HTTPException: 404 for a recipient of another letter.
    """
    lock_and_reread(db, letter)
    rows = recipients(db, letter)
    _own_recipient(rows, recipient_id)
    entered = [
        RecipientValues(id=row.id, contact=form.contact())
        if row.id == recipient_id
        else as_entered(row)
        for row in rows
    ]
    return _change_recipients(request, db, ctx, letter, entered, _("Empfänger geändert."))


@router.post("/letters/{letter_id}/recipients/{recipient_id}/delete", response_model=None)
def remove_recipient(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    recipient_id: uuid.UUID,
) -> RedirectResponse:
    """Takes a recipient out of the letter; the address book keeps its entry.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param recipient_id: Recipient from the path.
    :return: Redirect to the letter, with a toast.
    :raises HTTPException: 404 for a recipient of another letter.
    """
    lock_and_reread(db, letter)
    rows = recipients(db, letter)
    _own_recipient(rows, recipient_id)
    entered = [as_entered(row) for row in rows if row.id != recipient_id]
    return _change_recipients(request, db, ctx, letter, entered, _("Empfänger entfernt."))


# --- History -----------------------------------------------------------------------------------


@router.get("/letters/{letter_id}/history", response_class=HTMLResponse)
def letter_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    letter: LetterByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a letter, newest first.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, LETTER_KIND),
        letter.id,
        url=letter_page(ctx, letter, "/history"),
        page_url=letter_page(ctx, letter, "?history=1"),
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/letters/{letter_id}/history", response_model=None)
def add_letter_correction(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    letter: LetterByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a letter; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param letter: Letter from the path.
    :param note: Text of the correction.
    :return: Redirect to the history on the page.
    """
    kind = history_kind_for(ctx, LETTER_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, letter.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(letter_page(ctx, letter, "?history=1#verlauf"))
