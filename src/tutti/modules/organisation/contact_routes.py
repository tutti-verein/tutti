# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the contacts of a group and their links to projects (#449).

``/organisation/contacts`` lists the contacts of the group with a search, the page of a contact
shows the projects it is linked to with its role there. Phone, email and note appear only with
``organisation.helfer`` (``contacts.may_see_details``), whoever may read the plans sees name and
company. Creating, changing and deleting contacts need ``organisation.helfer``; deleting keeps
the links anonymised. Linking a contact to a project, changing its role there and removing the
link need ``organisation.schreiben`` and lead back to the section "Kontakte" of the project page.
Reading needs the read permission of the module (checked by the registry). A contact, link or
project of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningContact, PlanningContactLink
from tutti.modules.organisation.access import (
    HELPERS,
    OrganisationHelpersAccess,
    OrganisationWriteAccess,
)
from tutti.modules.organisation.contacts import (
    ContactValues,
    contact_in_group,
    contacts,
    create_contact,
    delete_contact,
    link_contact,
    link_counts,
    link_in_group,
    may_see_details,
    projects_of_contact,
    unlink,
    update_contact,
    update_link,
)
from tutti.modules.organisation.routes import ProjectByPath
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.task_routes import _uuid
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


class ContactForm(SeenForm):
    """Fields of the form of a contact, as text."""

    name: str = ""
    company: str = ""
    phone: str = ""
    email: str = ""
    note: str = ""


class LinkForm(BaseModel):
    """A contact linked to a project with its role."""

    contact_id: str = ""
    role: str = ""


class RoleForm(BaseModel):
    """The changed role of a contact in a project."""

    role: str = ""


def contact_values(form: ContactForm) -> ContactValues:
    """Turns the sent form of a contact into values for the service.

    :param form: The sent form.
    :return: The values.
    """
    return ContactValues(
        name=form.name, company=form.company, phone=form.phone, email=form.email, note=form.note
    )


def get_contact(contact_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningContact:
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
        raise not_found() from None


def get_link(contact_link_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningContactLink:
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
        raise not_found() from None


ContactByPath = Annotated[PlanningContact, Depends(get_contact)]
LinkByPath = Annotated[PlanningContactLink, Depends(get_link)]


def contacts_path(ctx: GroupContext) -> str:
    """Builds the path of the list of contacts.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation/contacts``.
    """
    return f"/g/{ctx.group.slug}/organisation/contacts"


def project_contacts_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the contact section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#kontakte``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#kontakte"


@router.get("/contacts", response_class=HTMLResponse)
def list_contacts(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
) -> HTMLResponse:
    """Lists the contacts of the group, searched by name and company.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param q: Search text.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "organisation/contacts.html",
        {
            "ctx": ctx,
            "contacts": contacts(db, ctx.group, q),
            "counts": link_counts(db, ctx.group),
            "query": q,
            "show_details": may_see_details(ctx.permissions),
            "can_manage": ctx.can(HELPERS),
            "base": contacts_path(ctx),
        },
    )


def render_contact_form(
    request: Request,
    ctx: GroupContext,
    form: ContactForm,
    contact: PlanningContact | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a contact.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param form: Values to show.
    :param contact: The contact being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = contacts_path(ctx)
    return templates.TemplateResponse(
        request,
        "organisation/contact_form.html",
        {
            "ctx": ctx,
            "contact": contact,
            "values": form,
            "errors": errors or {},
            "action": f"{base}/{contact.id}" if contact else base,
            "back": f"{base}/{contact.id}" if contact else base,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/contacts/new", response_class=HTMLResponse)
def new_contact(request: Request, ctx: OrganisationHelpersAccess) -> HTMLResponse:
    """Shows the empty form for a new contact.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :return: The page.
    """
    return render_contact_form(request, ctx, ContactForm())


@router.post("/contacts", response_model=None)
def create_contact_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    form: Annotated[ContactForm, Form()],
) -> Response:
    """Adds a contact to the group.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: The sent form.
    :return: Redirect to the new contact, or the form with the error.
    """
    try:
        contact = create_contact(db, ctx.group, contact_values(form))
    except PlanningError as error:
        db.rollback()
        return render_contact_form(request, ctx, form, errors={error.field or "name": str(error)})
    db.commit()
    flash(request, _("Kontakt „{name}“ angelegt.").format(name=contact.name))
    return redirect_to(f"{contacts_path(ctx)}/{contact.id}")


@router.get("/contacts/{contact_id}", response_class=HTMLResponse)
def show_contact(
    request: Request, ctx: GroupAccess, db: DbSession, contact: ContactByPath
) -> HTMLResponse:
    """Shows a contact with the projects it is linked to and its role there.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param contact: Contact from the path.
    :return: The page; phone, email and note only with ``organisation.helfer``.
    """
    return templates.TemplateResponse(
        request,
        "organisation/contact.html",
        {
            "ctx": ctx,
            "contact": contact,
            "projects": projects_of_contact(db, contact),
            "show_details": may_see_details(ctx.permissions),
            "can_manage": ctx.can(HELPERS),
            "base": contacts_path(ctx),
        },
    )


def contact_form_of(contact: PlanningContact) -> ContactForm:
    """Fills the form with the values of a contact.

    :param contact: The object.
    :return: The form.
    """
    return ContactForm(
        name=contact.name,
        company=contact.company or "",
        phone=contact.phone or "",
        email=contact.email or "",
        note=contact.note or "",
    )


@router.get("/contacts/{contact_id}/edit", response_class=HTMLResponse)
def edit_contact(
    request: Request, ctx: OrganisationHelpersAccess, contact: ContactByPath
) -> HTMLResponse:
    """Shows the form of a contact with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param contact: Contact from the path.
    :return: The page.
    """
    form = contact_form_of(contact).stamped()
    return render_contact_form(request, ctx, form, contact)


@router.post("/contacts/{contact_id}", response_model=None)
def update_contact_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    contact: ContactByPath,
    form: Annotated[ContactForm, Form()],
) -> Response:
    """Saves the changed form of a contact.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param contact: Contact from the path.
    :param form: The sent form.
    :return: Redirect to the contact, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: contact_form_of(contact))
        update_contact(db, contact, contact_values(form))
    except PlanningError as error:
        db.rollback()
        contact = get_contact(contact.id, ctx, db)
        return render_contact_form(
            request, ctx, form, contact, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Kontakt gespeichert."))
    return redirect_to(f"{contacts_path(ctx)}/{contact.id}")


@router.post("/contacts/{contact_id}/delete", response_model=None)
def delete_contact_route(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, contact: ContactByPath
) -> Response:
    """Deletes a contact; its roles stay in the projects without it. The page asks before.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param contact: Contact from the path.
    :return: Redirect to the list of contacts.
    """
    name = contact.name
    delete_contact(db, contact)
    db.commit()
    flash(request, _("Kontakt „{name}“ gelöscht.").format(name=name))
    return redirect_to(contacts_path(ctx))


# --- Links in projects ----------------------------------------------------------------------


@router.post("/projects/{project_id}/contacts", response_model=None)
def link_contact_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[LinkForm, Form()],
) -> Response:
    """Links a contact of the group to the project with its role.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: Contact and role.
    :return: Redirect to the contacts of the project; an error comes as a message.
    """
    back = project_contacts_anchor(ctx, project.id)
    try:
        contact_id = _uuid(
            form.contact_id, "contact_id", _("Bitte einen Kontakt der Liste wählen.")
        )
        link_contact(db, ctx.group, project, contact_id, form.role)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(back)
    db.commit()
    flash(request, _("Kontakt verknüpft."))
    return redirect_to(back)


@router.post("/contact-links/{contact_link_id}", response_model=None)
def update_link_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    link: LinkByPath,
    form: Annotated[RoleForm, Form()],
) -> Response:
    """Changes the role of a contact in a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param link: Link from the path.
    :param form: The new role.
    :return: Redirect to the contacts of the project; an error comes as a message.
    """
    back = project_contacts_anchor(ctx, link.project_id)
    try:
        update_link(db, link, form.role)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(back)
    db.commit()
    flash(request, _("Rolle gespeichert."))
    return redirect_to(back)


@router.post("/contact-links/{contact_link_id}/delete", response_model=None)
def unlink_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, link: LinkByPath
) -> Response:
    """Removes a contact from a project; the contact stays in the group.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param link: Link from the path.
    :return: Redirect to the contacts of the project.
    """
    back = project_contacts_anchor(ctx, link.project_id)
    unlink(db, link)
    db.commit()
    flash(request, _("Kontakt aus dem Projekt entfernt."))
    return redirect_to(back)
