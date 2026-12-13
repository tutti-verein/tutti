# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web forms to link agenda items and decisions to projects of the organisation (#772).

Below ``/g/{slug}/committee``. The dialog "Projekt verknüpfen" of the pages of a meeting and the
decision book searches the projects (``GET /meetings/{id}/project-search``, an htmx fragment) and
posts the chosen one: ``POST …/items/{id}/projects`` and ``POST …/decisions/{id}/projects`` link,
``…/projects/{link}/delete`` unlinks and ``…/items/{id}/projects/{link}/adopt`` takes the state of
the project over into the result of the item. ``GET …/items/{id}/projects/{link}/stand`` is the
box "Stand des Projekts": it loads the state when it is opened (htmx), so the page itself reads no
project. Every route that changes something needs ``ausschuss.schreiben`` (403
without); choosing, linking, unlinking and taking over need ``organisation.lesen`` as well (403
without, 404 while the organisation is off). An item or decision of another group, and one
of a confidential item without ``ausschuss.vertraulich``, answers 404, so does a project of
another group. Closed minutes refuse with a toast. A refused entry comes back as a toast on the
page the form came from (``return_to``), like the other forms of the module.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import CommitteeDecision, CommitteeSection
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.decision_routes import DecisionByPath
from tutti.modules.ausschuss.loading import decision_in_group, item_in_group
from tutti.modules.ausschuss.meeting_routes import ItemByPath, MeetingByPath, meeting_path
from tutti.modules.ausschuss.project_link_views import LINK_STATUSES, part_labels
from tutti.modules.ausschuss.project_links import (
    ADOPT_STATUSES,
    ProjectLinksForbidden,
    ProjectLinksUnavailable,
    adopt_stand,
    decision_links,
    item_links,
    item_stand,
    link_decision,
    link_item,
    link_of_decision,
    link_of_item,
    search_projects,
    unlink_decision,
    unlink_item,
)
from tutti.modules.ausschuss.setup_forms import committee_path, parse_uuid, refuse
from tutti.project_links.kinds import PARTS
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Kinds of objects the dialog links, as the search names them
TARGET_ITEM = "item"
TARGET_DECISION = "decision"


class LinkForm(BaseModel):
    """The project to link and where to return to."""

    project: str = ""
    return_to: str = ""


class ReturnForm(BaseModel):
    """Where to return to after an action."""

    return_to: str = ""


class AdoptForm(BaseModel):
    """The parts of the state to take over and where to return to."""

    part: list[str] = []
    return_to: str = ""


def _unavailable(error: Exception) -> HTTPException:
    """Turns "organisation off" or "no permission" into the answer.

    :param error: ``ProjectLinksUnavailable`` or ``ProjectLinksForbidden``.
    :return: 404 for the first, 403 for the second.
    """
    if isinstance(error, ProjectLinksUnavailable):
        return not_found()
    return HTTPException(status.HTTP_403_FORBIDDEN)


def _project_id(value: str) -> uuid.UUID:
    """Reads the project of a form.

    :param value: The sent id.
    :return: The id.
    :raises CommitteeError: when none was chosen or it is no id.
    """
    project_id = parse_uuid(value, "project", _("Dieses Projekt gibt es nicht."))
    if project_id is None:
        raise CommitteeError(_("Bitte ein Projekt wählen."), "project")
    return project_id


def _decision_target(ctx, decision: CommitteeDecision, return_to: str) -> str:
    """Chooses where a form on a decision returns to.

    :param ctx: Group context.
    :param decision: The decision.
    :param return_to: Path sent by the form.
    :return: The path sent when it is local, else the page of the meeting of the decision.
    """
    return back_to(ctx, return_to, f"{committee_path(ctx)}/meetings/{decision.meeting_id}")


@router.get("/meetings/{meeting_id}/project-search", response_class=HTMLResponse)
def search_projects_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    target: Annotated[str, Query(max_length=16)] = TARGET_ITEM,
    target_id: Annotated[str, Query(alias="id", max_length=40)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
    return_to: Annotated[str, Query(max_length=500)] = "",
) -> HTMLResponse:
    """Lists the projects to choose from in the dialog, running ones first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param target: ``item`` or ``decision``, what is linked.
    :param target_id: Id of that item or decision.
    :param q: Part of the name, empty for the most likely ones.
    :param return_to: Local path the posted form returns to.
    :return: The fragment with one form per project; those already linked are marked.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 while the organisation is off,
        for an item or decision of another group, of another meeting than the one of the path, or
        one the caller may not see.
    """
    try:
        found = search_projects(db, ctx, q)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        raise _unavailable(error) from None
    try:
        wanted = uuid.UUID(target_id)
    except ValueError:
        raise not_found() from None
    if target not in (TARGET_ITEM, TARGET_DECISION):
        raise not_found()
    committee = committee_path(ctx)
    if target == TARGET_ITEM:
        try:
            item = item_in_group(db, ctx.group, wanted, can_confidential=ctx.can(CONFIDENTIAL))
        except LookupError:
            raise not_found() from None
        section = db.get(CommitteeSection, item.section_id)
        if section is None or section.meeting_id != meeting.id:
            raise not_found()
        linked = {link.ref_id for link in item_links(db, [item]).get(item.id, [])}
        action = f"{meeting_path(ctx, meeting)}/items/{item.id}/projects"
    else:
        try:
            decision = decision_in_group(
                db, ctx.group, wanted, can_confidential=ctx.can(CONFIDENTIAL)
            )
        except LookupError:
            raise not_found() from None
        if decision.meeting_id != meeting.id:
            raise not_found()
        linked = {link.ref_id for link in decision_links(db, [decision]).get(decision.id, [])}
        action = f"{committee}/decisions/{decision.id}/projects"
    return templates.TemplateResponse(
        request,
        "ausschuss/_project_results.html",
        {
            "ctx": ctx,
            "projects": found,
            "linked": linked,
            "action": action,
            "return_to": back_to(ctx, return_to, meeting_path(ctx, meeting)),
            "searched": bool(q.strip()),
        },
    )


@router.get(
    "/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/stand",
    response_class=HTMLResponse,
)
def project_stand_route(
    request: Request,
    committee_item_link_id: uuid.UUID,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    return_to: Annotated[str, Query(max_length=500)] = "",
) -> HTMLResponse:
    """Shows the state of a linked project now, the content of the box below the item.

    :param request: Current request.
    :param committee_item_link_id: Link from the path.
    :param ctx: Group context of the reader.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path (404 when confidential for a reader without the right).
    :param return_to: Local path the form "Stand übernehmen" returns to.
    :return: The fragment with the state; with the form to take it over for a writer while the
        meeting runs or is in review.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 while the organisation is off,
        for a link of another item and for closed minutes (they show the state taken over).
    """
    if meeting.status not in LINK_STATUSES:
        raise not_found()
    try:
        link = link_of_item(db, item, committee_item_link_id)
        viewed = item_stand(db, ctx, item, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        raise _unavailable(error) from None
    except LookupError:
        raise not_found() from None
    return templates.TemplateResponse(
        request,
        "ausschuss/_project_stand.html",
        {
            "ctx": ctx,
            "viewed": viewed,
            "link": link,
            "can_adopt": ctx.can(WRITE) and meeting.status in ADOPT_STATUSES,
            "parts": PARTS,
            "part_labels": part_labels(),
            "action": f"{meeting_path(ctx, meeting)}/items/{item.id}/projects/{link.id}/adopt",
            "return_to": back_to(
                ctx, return_to, meeting_path(ctx, meeting, f"/minutes#item-{item.id}")
            ),
        },
    )


@router.post("/meetings/{meeting_id}/items/{committee_item_id}/projects", response_model=None)
def link_item_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[LinkForm, Form()],
) -> RedirectResponse:
    """Links an agenda item to a project.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: The project and where to return to.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 while the organisation is off
        or for a project of another group.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, f"/minutes#item-{item.id}"))
    try:
        link = link_item(db, ctx, item, _project_id(form.project))
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Projekt „{name}“ verknüpft.").format(name=link.label))
    return redirect_to(target)


@router.post(
    "/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/delete",
    response_model=None,
)
def unlink_item_route(
    request: Request,
    committee_item_link_id: uuid.UUID,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Removes the link of an agenda item to a project; the project stays untouched.

    :param request: Current request.
    :param committee_item_link_id: Link from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: Where to return to.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 for a link of another item or
        while the organisation is off.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, f"/minutes#item-{item.id}"))
    try:
        link = link_of_item(db, item, committee_item_link_id)
        unlink_item(db, ctx, item, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Verknüpfung gelöst."))
    return redirect_to(target)


@router.post(
    "/meetings/{meeting_id}/items/{committee_item_id}/projects/{committee_item_link_id}/adopt",
    response_model=None,
)
def adopt_stand_route(
    request: Request,
    committee_item_link_id: uuid.UUID,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[AdoptForm, Form()],
) -> RedirectResponse:
    """Takes the chosen parts of the state of the project over into the result of the item.

    :param request: Current request.
    :param committee_item_link_id: Link from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: The parts (none ticked is refused) and where to return to.
    :return: Redirect back to the item with a toast.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 while the organisation is off
        or for a link of another item.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, f"/minutes#item-{item.id}"))
    try:
        link = link_of_item(db, item, committee_item_link_id)
        adopt_stand(db, ctx, item, link, form.part or [], None)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Stand übernommen. Der Text steht im Ergebnis und lässt sich bearbeiten."))
    return redirect_to(target)


@router.post("/decisions/{decision_id}/projects", response_model=None)
def link_decision_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
    form: Annotated[LinkForm, Form()],
) -> RedirectResponse:
    """Links a decision to a project.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :param form: The project and where to return to.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 while the organisation is off
        or for a project of another group.
    """
    target = _decision_target(ctx, decision, form.return_to)
    try:
        link = link_decision(db, ctx, decision, _project_id(form.project))
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Projekt „{name}“ verknüpft.").format(name=link.label))
    return redirect_to(target)


@router.post(
    "/decisions/{decision_id}/projects/{committee_decision_link_id}/delete", response_model=None
)
def unlink_decision_route(
    request: Request,
    committee_decision_link_id: uuid.UUID,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Removes the link of a decision to a project.

    :param request: Current request.
    :param committee_decision_link_id: Link from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :param form: Where to return to.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 without ``organisation.lesen``, 404 for a link of another decision
        or while the organisation is off.
    """
    target = _decision_target(ctx, decision, form.return_to)
    try:
        link = link_of_decision(db, decision, committee_decision_link_id)
        unlink_decision(db, ctx, decision, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Verknüpfung gelöst."))
    return redirect_to(target)
