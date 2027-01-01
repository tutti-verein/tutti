# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the declaration of joining on paper (#1429).

``GET …/register/joining-forms`` lists the form of every legal entity with its texts, the PDF is
``…/{books_id}/form.pdf`` (both ``mitglieder.lesen``: the form is blank and handed to anybody).
``PATCH …/{books_id}`` changes texts and needs ``mitglieder.einrichten``. Books of another club
answer 404. The page is in ``joining_form_routes.py``.
"""

import uuid
from enum import StrEnum

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.answers import file_answer
from tutti.api.errors import refusal
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.modules.mitglieder import joining_form
from tutti.modules.mitglieder.access import ApiRegisterSetupAccess, account_scope
from tutti.modules.mitglieder.joining_form import BY_KEY, MANDATE, JoiningForm, JoiningFormError
from tutti.modules.mitglieder.joining_form_routes import pdf_answer

router = APIRouter(prefix="/api/v1/g/{slug}/register/joining-forms", tags=["register"])


class JoiningFormOut(ResponseModel):
    """The declaration of joining of a legal entity; the texts hold their placeholders."""

    books_id: uuid.UUID = Field(
        description="Books of the legal entity, for the club itself the id of the account"
    )
    legal_entity: str
    main: bool = Field(description="It is the club itself")
    mandate: bool = Field(description="The second page with the SEPA mandate belongs to it")
    intro: OptionalText = Field(description="Above the fields to fill in")
    note: OptionalText = Field(description="Below the signature")
    privacy: OptionalText = Field(description="What happens with the data")
    link: OptionalText = Field(description="Address behind the QR code beside `privacy`")
    fee: OptionalText = Field(
        description="On the page with the mandate; `{beitrag}` stands for the fee kinds of the "
        "legal entity"
    )
    mandate_note: OptionalText = Field(description="Below the mandate")
    address: OptionalText = Field(description="Address of the legal entity as the payee")
    footer: OptionalText = Field(
        description="At the bottom of every page, a blank line starts the next of three columns"
    )
    as_of: OptionalText = Field(description="Which version of the form it is")
    own: list[str] = Field(description="Names of the fields that differ from the built-in form")


# The fields of a form, as ``use_built_in`` names them
FormField = StrEnum("FormField", {key.upper(): key for key in (*BY_KEY, MANDATE)})


class JoiningFormPatch(RequestModel):
    """Changes of a form; what is left out stays, an emptied text leaves its part out.

    Texts may hold the placeholders `{verein}` and `{beitrag}`.
    """

    mandate: Omittable[bool] = None
    intro: BlankText = Field(None, max_length=BY_KEY["intro"].limit)
    note: BlankText = Field(None, max_length=BY_KEY["note"].limit)
    privacy: BlankText = Field(None, max_length=BY_KEY["privacy"].limit)
    link: BlankText = Field(None, max_length=BY_KEY["link"].limit)
    fee: BlankText = Field(None, max_length=BY_KEY["fee"].limit)
    mandate_note: BlankText = Field(None, max_length=BY_KEY["mandate_note"].limit)
    address: BlankText = Field(None, max_length=BY_KEY["address"].limit)
    footer: BlankText = Field(None, max_length=BY_KEY["footer"].limit)
    as_of: BlankText = Field(None, max_length=BY_KEY["as_of"].limit)
    use_built_in: Omittable[list[FormField]] = Field(
        None,
        max_length=len(FormField),
        description="Fields that get their built-in value back, whatever else is sent",
    )


def form_out(form: JoiningForm) -> JoiningFormOut:
    """Builds the answer for a form.

    :param form: The form.
    :return: The answer.
    """
    return JoiningFormOut(
        books_id=form.entity.id,
        legal_entity=form.entity.name,
        main=form.entity.main,
        mandate=form.mandate,
        own=sorted(form.own),
        **form.texts,
    )


def refuse(error: JoiningFormError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise.
    """
    return refusal(error.status, error)


@router.get("", response_model=list[JoiningFormOut])
def list_joining_forms(ctx: ApiGroupAccess, db: DbSession) -> list[JoiningFormOut]:
    """Lists the declaration of joining of every legal entity of the club.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :return: That of the club first, the others by name.
    """
    return [form_out(form) for form in joining_form.read_forms(db, account_scope(ctx))]


@router.patch("/{books_id}", response_model=JoiningFormOut)
def patch_joining_form(
    ctx: ApiRegisterSetupAccess, db: DbSession, books_id: uuid.UUID, body: JoiningFormPatch
) -> JoiningFormOut:
    """Changes the declaration of joining of a legal entity.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param books_id: Books of the legal entity.
    :param body: The changes.
    :return: The form.
    """
    account_id = account_scope(ctx)
    try:
        entity = joining_form.find_form_entity(db, account_id, books_id)
        changes = body.model_dump(exclude_unset=True, exclude={"use_built_in"})
        changes |= dict.fromkeys(field.value for field in body.use_built_in or [])
        form = joining_form.change_form(db, account_id, entity, changes)
    except JoiningFormError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return form_out(form)


@router.get(
    "/{books_id}/form.pdf",
    response_class=Response,
    responses=file_answer("application/pdf"),
)
def get_joining_form_pdf(
    request: Request, ctx: ApiGroupAccess, db: DbSession, books_id: uuid.UUID
) -> Response:
    """Draws the blank form to print, in the print design of the group.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :param books_id: Books of the legal entity.
    :return: The PDF.
    """
    return pdf_answer(request, ctx, db, books_id)
