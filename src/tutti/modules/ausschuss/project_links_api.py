# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the projects linked to agenda items and decisions (#772).

Below ``/api/v1/g/{slug}/committee``:

- ``GET /linkable-projects`` the projects of the organisation to choose from, running ones first.
- ``GET|POST /items/{committee_item_id}/links`` the projects of an agenda item and linking one,
  ``DELETE /items/{committee_item_id}/links/{committee_item_link_id}``, ``GET
  …/links/{committee_item_link_id}/status`` the state of the project now (checklists, tasks,
  milestones, notes, and what is new since the previous meeting that linked it) and ``POST
  …/links/{committee_item_link_id}/status/adopt`` taking it over into the result of the item.
- ``GET|POST /decisions/{decision_id}/links`` and ``DELETE
  /decisions/{decision_id}/links/{committee_decision_link_id}`` the same for a decision (no state
  to take over).

The organisation is reached only through its ``ModuleSpec``. Reading a link needs the read
permission of the module; without ``organisation.lesen`` (or with the organisation off) a link shows
only "Verknüpftes Projekt", no title and no content, and no error. Choosing, linking, unlinking,
reading the state and taking it over need ``organisation.lesen`` as well: 403 without it, 404 while
the organisation is off. Linking, unlinking and taking over need ``ausschuss.schreiben`` and open
minutes (409 once they are closed). An item or decision of another group, and a confidential one
without ``ausschuss.vertraulich``, answers 404, so does a project of another group.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.models import CommitteeDecisionLink, CommitteeItemLink
from tutti.modules.ausschuss.access import ApiCommitteeWriteAccess
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.decisions_api import DecisionByPath
from tutti.modules.ausschuss.meetings_api import CommitteeItemOut, ItemByPath, item_out_of
from tutti.modules.ausschuss.project_links import (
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
    views,
)
from tutti.modules.ausschuss.project_links_out import (
    CommitteeProjectLinkOut,
    LinkableProjectOut,
    ProjectStandOut,
    link_out,
)
from tutti.project_links.kinds import PARTS

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers and inputs ---------------------------------------------------------------------


class CommitteeProjectLinkInput(RequestModel):
    """The project to link."""

    project_id: uuid.UUID = Field(description="Project of the organisation in the group")


class CommitteeProjectStatusOut(ResponseModel):
    """The state of a linked project now, to look at before taking it over."""

    link_id: uuid.UUID
    gone: bool = Field(description="The project was deleted; `stand` is `null`")
    since: datetime | None = Field(
        description="Moment of the previous meeting of the group that linked the project"
    )
    stand: ProjectStandOut | None


PartName = Annotated[str, Shown(one_of=lambda: PARTS)]


class CommitteeProjectAdoptInput(RequestModel):
    """What to take over from the state of a project."""

    parts: Annotated[list[PartName], Shown(max_items=len(PARTS))] | None = Field(
        None,
        description=f"Parts to write down: {', '.join(PARTS)}; left out, all of them",
    )
    version: SeenNumber | None = Field(
        None, description="Version of the item the caller saw; another one answers 409"
    )


class CommitteeProjectAdoptOut(ResponseModel):
    """The item with the text taken over and the link with the kept state."""

    item: CommitteeItemOut
    link: CommitteeProjectLinkOut


def _unavailable(error: Exception) -> HTTPException:
    """Turns "organisation off" or "no permission" into the answer.

    :param error: ``ProjectLinksUnavailable`` or ``ProjectLinksForbidden``.
    :return: 404 for the first, 403 for the second.
    """
    if isinstance(error, ProjectLinksUnavailable):
        return not_found()
    return HTTPException(status.HTTP_403_FORBIDDEN)


# --- Projects to choose from -------------------------------------------------------------------


@router.get("/linkable-projects")
def linkable_projects_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=100, description="Part of the name")] = "",
) -> list[LinkableProjectOut]:
    """Lists the projects of the organisation to link, running ones first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param q: Part of the name; empty for the most likely ones.
    :return: At most 20 projects.
    :raises HTTPException: 403 without `organisation.lesen`, 404 while the organisation is off.
    """
    try:
        found = search_projects(db, ctx, q)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        raise _unavailable(error) from None
    return [LinkableProjectOut(**vars(project)) for project in found]


# --- Agenda items ------------------------------------------------------------------------------


@router.get("/items/{committee_item_id}/links")
def list_item_links_api(
    ctx: ApiGroupAccess, db: DbSession, item: ItemByPath
) -> list[CommitteeProjectLinkOut]:
    """Lists the projects an agenda item is linked to.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item: Item from the path; 404 when confidential for a caller without the right.
    :return: The links in the order they were made; without `organisation.lesen` (or with the
        organisation off) they carry no title and no content.
    """
    links = item_links(db, [item]).get(item.id, [])
    return [link_out(view) for view in views(db, ctx, links)]


@router.post("/items/{committee_item_id}/links", status_code=status.HTTP_201_CREATED)
def create_item_link_api(
    body: CommitteeProjectLinkInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    item: ItemByPath,
) -> CommitteeProjectLinkOut:
    """Links an agenda item to a project of the organisation (several per item are possible).

    :param body: The project.
    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param item: Item from the path.
    :return: The new link.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a project of another group or
        while the organisation is off, 409 when the minutes are closed, 422 for a project that is
        linked already or more than ten.
    """
    try:
        link = link_item(db, ctx, item, body.project_id)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return link_out(views(db, ctx, [link])[0])


def _link_of_item(db: DbSession, item: ItemByPath, link_id: uuid.UUID) -> CommitteeItemLink:
    """Loads a link of the item of the path.

    :param db: Database session.
    :param item: The item.
    :param link_id: Id from the path.
    :return: The link.
    :raises HTTPException: 404 for a link of another item.
    """
    try:
        return link_of_item(db, item, link_id)
    except LookupError:
        raise not_found() from None


@router.delete(
    "/items/{committee_item_id}/links/{committee_item_link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_item_link_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, item: ItemByPath, committee_item_link_id: uuid.UUID
) -> Response:
    """Unlinks a project from an agenda item. Text already taken over stays in the result.

    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param item: Item from the path.
    :param committee_item_link_id: Link from the path.
    :return: Empty answer.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a link of another item or while
        the organisation is off, 409 when the minutes are closed.
    """
    link = _link_of_item(db, item, committee_item_link_id)
    try:
        unlink_item(db, ctx, item, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/items/{committee_item_id}/links/{committee_item_link_id}/status")
def item_link_status_api(
    ctx: ApiGroupAccess, db: DbSession, item: ItemByPath, committee_item_link_id: uuid.UUID
) -> CommitteeProjectStatusOut:
    """Reads the state of a linked project now, to take over.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param item: Item from the path.
    :param committee_item_link_id: Link from the path.
    :return: Checklists with progress, tasks, milestones and notes, and with a previous meeting
        what is new since then. A deleted project answers `gone` with an empty state, no error.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a link of another item or
        while the organisation is off.
    """
    link = _link_of_item(db, item, committee_item_link_id)
    try:
        viewed = item_stand(db, ctx, item, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        raise _unavailable(error) from None
    return CommitteeProjectStatusOut(
        link_id=link.id,
        gone=viewed.gone,
        since=viewed.since,
        stand=ProjectStandOut.model_validate(viewed.stand.to_json()) if viewed.stand else None,
    )


@router.post("/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt")
def adopt_item_link_status_api(
    body: CommitteeProjectAdoptInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    item: ItemByPath,
    committee_item_link_id: uuid.UUID,
) -> CommitteeProjectAdoptOut:
    """Takes the state of a linked project over into the minutes.

    The chosen parts are appended as text to the result of the item (below what is there, editable
    afterwards) and the structured state is kept with the link, so the closed minutes hold it
    whatever happens to the project later. Taking over again appends a new block.

    :param body: The parts to take over (all by default) and the version of the item.
    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param item: Item from the path.
    :param committee_item_link_id: Link from the path.
    :return: The item with its new result and version, and the link with the kept state.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a link of another item or
        while the organisation is off, 409 for closed minutes or another version of the item, 422
        for a deleted project, unknown parts or nothing to take over.
    """
    link = _link_of_item(db, item, committee_item_link_id)
    try:
        adopt_stand(db, ctx, item, link, body.parts, body.version)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return CommitteeProjectAdoptOut(
        item=item_out_of(db, ctx, item), link=link_out(views(db, ctx, [link])[0])
    )


# --- Decisions ---------------------------------------------------------------------------------


@router.get("/decisions/{decision_id}/links")
def list_decision_links_api(
    ctx: ApiGroupAccess, db: DbSession, decision: DecisionByPath
) -> list[CommitteeProjectLinkOut]:
    """Lists the projects a decision is linked to.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param decision: Decision from the path; 404 for one of a confidential item without the right.
    :return: The links in the order they were made, hidden like those of an item without
        `organisation.lesen`.
    """
    links = decision_links(db, [decision]).get(decision.id, [])
    return [link_out(view) for view in views(db, ctx, links)]


@router.post("/decisions/{decision_id}/links", status_code=status.HTTP_201_CREATED)
def create_decision_link_api(
    body: CommitteeProjectLinkInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
) -> CommitteeProjectLinkOut:
    """Links a decision to a project; it then shows in "Besprochen im Ausschuss" of the project.

    :param body: The project.
    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :return: The new link.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a project of another group or
        while the organisation is off, 409 when the minutes are closed, 422 for a project that is
        linked already or more than ten.
    """
    try:
        link = link_decision(db, ctx, decision, body.project_id)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return link_out(views(db, ctx, [link])[0])


@router.delete(
    "/decisions/{decision_id}/links/{committee_decision_link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_decision_link_api(
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
    committee_decision_link_id: uuid.UUID,
) -> Response:
    """Unlinks a project from a decision.

    :param ctx: Group context with `ausschuss.schreiben`.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :param committee_decision_link_id: Link from the path.
    :return: Empty answer.
    :raises HTTPException: 403 without `organisation.lesen`, 404 for a link of another decision or
        while the organisation is off, 409 when the minutes are closed.
    """
    try:
        link: CommitteeDecisionLink = link_of_decision(db, decision, committee_decision_link_id)
    except LookupError:
        raise not_found() from None
    try:
        unlink_decision(db, ctx, decision, link)
    except (ProjectLinksUnavailable, ProjectLinksForbidden) as error:
        db.rollback()
        raise _unavailable(error) from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
