# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup page of the rubrics of the committee agenda (#593), below ``/g/{slug}/committee/rubrics``.

Lists the rubrics with their use and lets the club create, rename, sort (up and down buttons, no
dragging), archive, restore and delete them, and add the usual rubrics. Everything here needs
``ausschuss.vorlagen`` (403 without), the page is part of the administration (``admin_nav``). A
rubric of another group answers 404. The forms are modals, a refused entry comes back as a toast.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.models import CommitteeRubric
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.history import RUBRIC_KIND, rubric_history_kind
from tutti.modules.ausschuss.loading import rubric_in_group
from tutti.modules.ausschuss.responsibles import rubric_responsibles_of, set_rubric_responsibles
from tutti.modules.ausschuss.rubrics import (
    create_default_rubrics,
    create_rubric,
    delete_rubric,
    order_rubrics,
    rename_rubric,
    rubric_rows,
    rubrics_of,
    set_rubric_archived,
)
from tutti.modules.ausschuss.seat_routes import member_options
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    moved,
    parse_membership_ids,
    refuse,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class NameForm(BaseModel):
    """The name of a rubric, as text."""

    name: str = ""


class ResponsiblesForm(BaseModel):
    """The members responsible for a rubric, one `membership_id` per member (#842)."""

    membership_id: list[str] = []


class ArchiveForm(BaseModel):
    """Whether to archive (``1``) or to restore a rubric."""

    archived: str = "1"


class MoveForm(BaseModel):
    """The direction to move an entry: ``up`` or ``down``."""

    direction: str = ""


def get_rubric(
    rubric_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession
) -> CommitteeRubric:
    """Loads the rubric of the path from the group.

    :param rubric_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The rubric.
    :raises HTTPException: 404 for a rubric of another group.
    """
    try:
        return rubric_in_group(db, ctx.group, rubric_id)
    except LookupError:
        raise not_found() from None


RubricByPath = Annotated[CommitteeRubric, Depends(get_rubric)]


def rubrics_page(ctx: CommitteeTemplatesAccess) -> str:
    """Builds the path of the page of the rubrics.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/rubrics``.
    """
    return committee_path(ctx, "/rubrics")


@router.get("/rubrics", response_class=HTMLResponse)
def list_rubrics(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    history: Annotated[uuid.UUID | None, Query()] = None,
) -> HTMLResponse:
    """Shows the rubrics with their use and, on request, the history of one rubric.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param history: A rubric whose history is shown below the list; an unknown one is ignored.
    :return: The page.
    """
    history_url = None
    if history is not None:
        try:
            history_url = (
                f"{rubrics_page(ctx)}/{rubric_in_group(db, ctx.group, history).id}/history"
            )
        except LookupError:
            history_url = None
    rows = rubric_rows(db, ctx.group)
    return templates.TemplateResponse(
        request,
        "ausschuss/rubrics.html",
        {
            "ctx": ctx,
            "rows": rows,
            "responsibles": rubric_responsibles_of(db, [row.rubric for row in rows]),
            "members": member_options(db, ctx.group),
            "base": rubrics_page(ctx),
            "history_url": history_url,
        },
    )


@router.post("/rubrics", response_model=None)
def create_rubric_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[NameForm, Form()],
) -> RedirectResponse:
    """Adds a rubric at the end of the order.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent name.
    :return: Redirect to the page, with a toast.
    """
    try:
        rubric = create_rubric(db, ctx.group, form.name)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, rubrics_page(ctx))
    db.commit()
    flash(request, _("Rubrik „{name}“ angelegt.").format(name=rubric.name))
    return redirect_to(rubrics_page(ctx))


@router.post("/rubrics/defaults", response_model=None)
def create_default_rubrics_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession
) -> RedirectResponse:
    """Adds the usual rubrics of a club that the group does not have yet.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Redirect to the page, with a toast.
    """
    created = create_default_rubrics(db, ctx.group)
    db.commit()
    if created:
        flash(
            request,
            ngettext("{num} Rubrik angelegt.", "{num} Rubriken angelegt.", len(created)).format(
                num=len(created)
            ),
        )
    else:
        flash(request, _("Alle üblichen Rubriken gibt es schon."), "info")
    return redirect_to(rubrics_page(ctx))


@router.post("/rubrics/{rubric_id}/rename", response_model=None)
def rename_rubric_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    form: Annotated[NameForm, Form()],
) -> RedirectResponse:
    """Renames a rubric; past meetings keep the name they copied.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param form: The sent name.
    :return: Redirect to the page, with a toast.
    """
    try:
        rename_rubric(db, ctx.group, rubric, form.name)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, rubrics_page(ctx))
    db.commit()
    flash(request, _("Rubrik umbenannt."))
    return redirect_to(rubrics_page(ctx))


@router.post("/rubrics/{rubric_id}/archive", response_model=None)
def archive_rubric_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    form: Annotated[ArchiveForm, Form()],
) -> RedirectResponse:
    """Archives a rubric or takes it out of the archive.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param form: ``archived`` is ``1`` to archive, anything else restores.
    :return: Redirect to the page, with a toast.
    """
    archive = form.archived == "1"
    set_rubric_archived(db, rubric, archive)
    db.commit()
    flash(request, _("Rubrik archiviert.") if archive else _("Rubrik wiederhergestellt."))
    return redirect_to(rubrics_page(ctx))


@router.post("/rubrics/{rubric_id}/move", response_model=None)
def move_rubric_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    form: Annotated[MoveForm, Form()],
) -> RedirectResponse:
    """Moves a rubric one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param form: The direction.
    :return: Redirect to the page.
    """
    ids = [each.id for each in rubrics_of(db, ctx.group)]
    order_rubrics(db, ctx.group, moved(ids, rubric.id, form.direction))
    db.commit()
    return redirect_to(f"{rubrics_page(ctx)}#rubric-{rubric.id}")


@router.post("/rubrics/{rubric_id}/delete", response_model=None)
def delete_rubric_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, rubric: RubricByPath
) -> RedirectResponse:
    """Deletes a rubric that no meeting and no template uses.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :return: Redirect to the page, with a toast; a used rubric is refused and stays.
    """
    name = rubric.name
    try:
        delete_rubric(db, rubric)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, rubrics_page(ctx))
    db.commit()
    flash(request, _("Rubrik „{name}“ gelöscht.").format(name=name))
    return redirect_to(rubrics_page(ctx))


@router.get("/rubrics/{rubric_id}/history", response_class=HTMLResponse)
def rubric_history(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a rubric, newest first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        rubric_history_kind(db, ctx),
        rubric.id,
        url=f"{rubrics_page(ctx)}/{rubric.id}/history",
        page_url=f"{rubrics_page(ctx)}?history={rubric.id}",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/rubrics/{rubric_id}/history", response_model=None)
def add_rubric_correction(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a rubric; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param note: Text of the correction.
    :return: Redirect to the history of the rubric on the page.
    """
    kind = history_kind_for(ctx, RUBRIC_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, rubric.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{rubrics_page(ctx)}?history={rubric.id}#verlauf")


@router.post("/rubrics/{rubric_id}/responsibles", response_model=None)
def set_rubric_responsibles_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    rubric: RubricByPath,
    form: Annotated[ResponsiblesForm, Form()],
) -> RedirectResponse:
    """Sets the members responsible for a rubric and with it for all its topics (#842).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :param form: The members, the field ``membership_id`` once per member; none empties the list.
    :return: Redirect to the page, with a toast; a member of another group is refused.
    """
    try:
        set_rubric_responsibles(db, ctx.group, rubric, parse_membership_ids(form.membership_id))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, rubrics_page(ctx))
    db.commit()
    flash(request, _("Zuständige gespeichert."))
    return redirect_to(f"{rubrics_page(ctx)}#rubric-{rubric.id}")
