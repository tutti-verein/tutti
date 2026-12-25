# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the contacts of a group and their links to projects (#449).

Below ``/api/v1/g/{slug}/organisation``: ``GET|POST …/contacts`` list (search ``q``) and add
contacts, ``GET|PATCH|DELETE …/contacts/{contact_id}`` read, change and delete one (deleting
anonymises its links). ``GET|POST …/projects/{project_id}/contacts`` list and add the contacts
of a project with their role, ``PATCH|DELETE …/contact-links/{contact_link_id}`` change the role
and remove a contact from a project.

Reading needs the read permission of the module (checked by the registry); ``phone``, ``email``
and ``note`` are ``null`` and ``details`` is ``false`` without ``organisation.helfer``, which
also creates, changes and deletes contacts. Links need ``organisation.schreiben``. A contact,
link or project of another group answers 404, a value that breaks a rule 422.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import PlanningContact, PlanningContactLink
from tutti.modules.organisation.access import (
    ApiOrganisationHelpersAccess,
    ApiOrganisationWriteAccess,
)
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.contacts import (
    MAX_EMAIL,
    MAX_PHONE,
    ContactValues,
    LinkRow,
    contact_in_group,
    contacts,
    create_contact,
    delete_contact,
    link_contact,
    link_in_group,
    may_see_details,
    project_links,
    unlink,
    update_contact,
    update_link,
)
from tutti.modules.organisation.service import MAX_DESCRIPTION, MAX_NAME, PlanningError

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ContactOut(ResponseModel):
    """A contact of the group; phone, email and note only with ``organisation.helfer``."""

    id: uuid.UUID
    name: str
    company: str | None
    details: bool = Field(description="Whether phone, email and note are shown to the caller")
    phone: str | None = Field(description="Phone, `null` without the right or when empty")
    email: str | None = Field(description="Email, `null` without the right or when empty")
    note: str | None = Field(description="Note, plain text, `null` without the right or empty")
    created_at: datetime
    updated_at: datetime


class ContactPage(PageOut[ContactOut]):
    """One page of the contacts."""


class ContactInput(RequestModel):
    """A new contact."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    company: str | None = Field(None, max_length=MAX_NAME)
    phone: str | None = Field(None, max_length=MAX_PHONE)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)


class ContactPatch(RequestModel):
    """Changes to a contact; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    company: str | None = Field(None, max_length=MAX_NAME)
    phone: str | None = Field(None, max_length=MAX_PHONE)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)


class ContactLinkOut(ResponseModel):
    """A contact in a project with its role there."""

    id: uuid.UUID
    project_id: uuid.UUID
    contact_id: uuid.UUID | None = Field(description="The contact, `null` once it was deleted")
    role: str | None = Field(description="Role in the project, e.g. `Liefert Getränke`")
    contact: ContactOut | None = Field(description="The contact, `null` once it was deleted")


class ContactLinkInput(RequestModel):
    """A contact linked to a project."""

    contact_id: uuid.UUID
    role: str | None = Field(None, max_length=MAX_NAME)


class ContactLinkPatch(RequestModel):
    """The changed role of a contact in a project."""

    role: str | None = Field(None, max_length=MAX_NAME)


def contact_out(contact: PlanningContact, details: bool) -> ContactOut:
    """Converts a contact, hiding phone, email and note without the right.

    :param contact: The contact.
    :param details: Whether the caller may see them (``may_see_details``).
    :return: The answer.
    """
    return ContactOut(
        id=contact.id,
        name=contact.name,
        company=contact.company,
        details=details,
        phone=contact.phone if details else None,
        email=contact.email if details else None,
        note=contact.note if details else None,
        created_at=contact.created_at,
        updated_at=contact.updated_at,
    )


def link_out(row: LinkRow, details: bool) -> ContactLinkOut:
    """Converts a contact link with its contact.

    :param row: The link and its contact.
    :param details: Whether the caller sees phone, email and note.
    :return: The answer.
    """
    return ContactLinkOut(
        id=row.link.id,
        project_id=row.link.project_id,
        contact_id=row.link.contact_id,
        role=row.link.role,
        contact=contact_out(row.contact, details) if row.contact is not None else None,
    )


def _details(ctx: GroupContext) -> bool:
    """Tells whether the caller sees phone, email and note.

    :param ctx: Group context of the request.
    :return: ``True`` with ``organisation.helfer``.
    """
    return may_see_details(ctx.permissions)


def get_contact(contact_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningContact:
    """Loads the contact of the path from the group.

    :param contact_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The contact.
    :raises HTTPException: 404 for a contact of another group.
    """
    try:
        return contact_in_group(db, ctx.group, contact_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_link(contact_link_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningContactLink:
    """Loads the contact link of the path from the group.

    :param contact_link_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The link.
    :raises HTTPException: 404 for a link of another group.
    """
    try:
        return link_in_group(db, ctx.group, contact_link_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ContactByPath = Annotated[PlanningContact, Depends(get_contact)]
LinkByPath = Annotated[PlanningContactLink, Depends(get_link)]


def _single_link(db: DbSession, ctx: GroupContext, link: PlanningContactLink) -> ContactLinkOut:
    """Converts one link, loading its contact.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param link: The link.
    :return: The answer.
    """
    contact = db.get(PlanningContact, link.contact_id) if link.contact_id else None
    return link_out(LinkRow(link, contact), _details(ctx))


# --- Contacts -------------------------------------------------------------------------------


@router.get("/contacts")
def list_contacts(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[str, Query(max_length=200, description="Search in name and company")] = "",
) -> ContactPage:
    """Lists the contacts of the group by name.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param q: Search text.
    :return: The contacts.
    """
    details = _details(ctx)
    return ContactPage(
        **paging.cut(contacts(db, ctx.group, q), lambda contact: contact_out(contact, details))
    )


@router.post("/contacts", status_code=status.HTTP_201_CREATED)
def create_contact_api(
    body: ContactInput, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> ContactOut:
    """Adds a contact to the group.

    :param body: The contact.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The new contact.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    try:
        contact = create_contact(db, ctx.group, ContactValues(**body.model_dump()))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return contact_out(contact, True)


@router.get("/contacts/{contact_id}")
def get_contact_api(ctx: ApiGroupAccess, contact: ContactByPath) -> ContactOut:
    """Reads one contact.

    :param ctx: Group context of the request.
    :param contact: Contact from the path.
    :return: The contact.
    """
    return contact_out(contact, _details(ctx))


@router.patch("/contacts/{contact_id}")
def update_contact_api(
    body: ContactPatch, ctx: ApiOrganisationHelpersAccess, db: DbSession, contact: ContactByPath
) -> ContactOut:
    """Changes a contact; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param contact: Contact from the path.
    :return: The changed contact.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied name.
    """
    sent = body.model_fields_set
    fields = ("name", "company", "phone", "email", "note")
    values = ContactValues(
        **{name: getattr(body if name in sent else contact, name) for name in fields}
    )
    try:
        update_contact(db, contact, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return contact_out(contact, True)


@router.delete("/contacts/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contact_api(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, contact: ContactByPath
) -> Response:
    """Deletes a contact; its links stay in the projects without it.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param contact: Contact from the path.
    :return: Empty answer.
    """
    delete_contact(db, contact)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Links ----------------------------------------------------------------------------------


@router.get("/projects/{project_id}/contacts")
def list_project_contacts(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> list[ContactLinkOut]:
    """Lists the contacts of a project with their roles; deleted contacts last.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The links.
    """
    details = _details(ctx)
    return [link_out(row, details) for row in project_links(db, project)]


@router.post("/projects/{project_id}/contacts", status_code=status.HTTP_201_CREATED)
def link_contact_api(
    body: ContactLinkInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ContactLinkOut:
    """Links a contact of the group to a project with its role.

    :param body: Contact and role.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new link.
    :raises HTTPException: 422 for a contact of another group or a role that is too long.
    """
    try:
        link = link_contact(db, ctx.group, project, body.contact_id, body.role)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_link(db, ctx, link)


@router.patch("/contact-links/{contact_link_id}")
def update_link_api(
    body: ContactLinkPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, link: LinkByPath
) -> ContactLinkOut:
    """Changes the role of a contact in a project.

    :param body: The new role, empty for none.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param link: Link from the path.
    :return: The changed link.
    :raises HTTPException: 422 for a role that is too long.
    """
    try:
        update_link(db, link, body.role)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_link(db, ctx, link)


@router.delete("/contact-links/{contact_link_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_api(ctx: ApiOrganisationWriteAccess, db: DbSession, link: LinkByPath) -> Response:
    """Removes a contact from a project; the contact stays in the group.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param link: Link from the path.
    :return: Empty answer.
    """
    unlink(db, link)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
