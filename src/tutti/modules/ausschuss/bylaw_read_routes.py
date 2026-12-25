# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading pages of the regulations for members (#752, part 3), below ``/committee/satzung``.

The pages are the members' side of the regulations: ``/satzung`` lists what may be read (the
statute first), ``/satzung/{id}`` shows the version in force (``?at=YYYY-MM-DD`` the one that
applied on a day, for references from minutes), ``/satzung/{id}/versions/{vid}`` a named version
(an earlier one is marked as no longer valid), ``/satzung/{id}/compare`` compares two versions and
the ``.pdf`` routes (``versions/{vid}.pdf``, ``current.pdf`` for the version in force,
``compare.pdf``) draw the version or the comparison.
``?print=1`` shows the print view.

It is a personal router of the module (``ModuleSpec.load_personal_routers``): the registry checks
the module switch only, every route needs one of ``ausschuss.satzung``, ``ausschuss.lesen`` or
``ausschuss.vorlagen`` (403 without), so a member with ``ausschuss.satzung`` alone reads the
regulations and nothing else of the module. Which versions a reader sees is decided in
``bylaw_read``: drafts and adopted versions only with ``ausschuss.vorlagen``, for everybody else
they answer 404 like a regulation of another group. The link to the decision that adopted a version
shows with ``ausschuss.lesen`` and only for a decision the reader may see. The maintenance pages
stay under ``/committee/bylaws``.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
)
from tutti.modules.ausschuss import bylaw_read, bylaws
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, BylawReadAccess, can_maintain_bylaws
from tutti.modules.ausschuss.bylaw_pdf import draw_compare_answer, draw_version_answer
from tutti.modules.ausschuss.bylaw_routes import KIND_LABELS, STATUS_LABELS
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.loading import decision_in_group
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee/satzung", tags=["committee"])

# ``from`` is a Python keyword: the query parameter is read under its name, the argument is not
_FromQuery = Annotated[uuid.UUID | None, Query(alias="from")]
_ToQuery = Annotated[uuid.UUID | None, Query()]


def _base(ctx: BylawReadAccess) -> str:
    """Builds the path of the list of regulations.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/satzung``.
    """
    return f"/g/{ctx.group.slug}/committee/satzung"


def _load(db: Session, ctx: BylawReadAccess, bylaw_id: uuid.UUID) -> CommitteeBylaw:
    """Loads a regulation the caller may read.

    :param db: Database session.
    :param ctx: Group context.
    :param bylaw_id: Id from the path.
    :return: The regulation.
    :raises HTTPException: 404 for one of another group or one without a public version.
    """
    try:
        return bylaw_read.readable_bylaw(db, ctx, bylaw_id)
    except LookupError:
        raise not_found() from None


def _load_version(
    db: Session, ctx: BylawReadAccess, bylaw: CommitteeBylaw, version_id: uuid.UUID
) -> CommitteeBylawVersion:
    """Loads a version the caller may see.

    :param db: Database session.
    :param ctx: Group context.
    :param bylaw: The regulation.
    :param version_id: Id from the path or the query.
    :return: The version.
    :raises HTTPException: 404 for a version of another regulation, a draft or an adopted one
        without ``ausschuss.vorlagen``.
    """
    try:
        return bylaw_read.readable_version(db, ctx, bylaw, version_id)
    except LookupError:
        raise not_found() from None


@router.get("", response_class=HTMLResponse)
def list_regulations_page(request: Request, ctx: BylawReadAccess, db: DbSession) -> HTMLResponse:
    """Lists the regulations the member may read, the statute first.

    :param request: Current request.
    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :return: The page.
    """
    rows = []
    for bylaw in sorted(
        bylaw_read.readable_bylaws(db, ctx), key=lambda each: each.kind != BylawKind.STATUTE
    ):
        versions = bylaw_read.versions_for(db, ctx, bylaw)
        shown = bylaws.shown_statuses(versions, today())
        rows.append(
            (
                bylaw,
                bylaws.applying_version(versions, today()),
                bylaws.upcoming_version(versions, today()),
                next((each for each in versions if each.status == BylawStatus.DRAFT), None),
                [each for each in versions if shown[each.id] == BylawStatus.SUPERSEDED],
            )
        )
    return templates.TemplateResponse(
        request,
        "ausschuss/bylaw_read_list.html",
        {
            "ctx": ctx,
            "rows": rows,
            "kind_labels": KIND_LABELS,
            "base": _base(ctx),
            "maintainer": can_maintain_bylaws(ctx),
            "setup_url": f"/g/{ctx.group.slug}/committee/bylaws",
        },
    )


def _decision_for(
    db: Session, ctx: BylawReadAccess, version: CommitteeBylawVersion
) -> CommitteeDecision | None:
    """Finds the decision that adopted a version, if the caller may see it.

    :param db: Database session.
    :param ctx: Group context.
    :param version: The version.
    :return: The decision for a reader of the minutes who may see it, else ``None``.
    """
    if version.decision_id is None or not ctx.can(READ):
        return None
    try:
        return decision_in_group(
            db, ctx.group, version.decision_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        return None


def _read_page(
    request: Request,
    db: Session,
    ctx: BylawReadAccess,
    bylaw: CommitteeBylaw,
    version: CommitteeBylawVersion,
    at: date | None,
    print_view: bool,
) -> HTMLResponse:
    """Renders a version for reading or printing.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context.
    :param bylaw: The regulation.
    :param version: The version to show, one the caller may see.
    :param at: The day asked for with ``?at=``, ``None`` without.
    :param print_view: Whether to render the print view.
    :return: The page.
    """
    base = f"{_base(ctx)}/{bylaw.id}"
    versions = bylaw_read.versions_for(db, ctx, bylaw)
    in_force = bylaws.applying_version(versions, today())
    decision = _decision_for(db, ctx, version)
    pair = bylaw_read.default_pair(db, ctx, bylaw)
    context = {
        "ctx": ctx,
        "group": ctx.group,
        "bylaw": bylaw,
        "version": version,
        "sections": bylaw_read.read_outline(bylaws.outline_of(db, version)),
        "versions": versions,
        "statuses": bylaws.shown_statuses(versions, today()),
        "in_force": in_force,
        "at": at,
        "decision": decision,
        "decision_number": decision_number(decision) if decision else None,
        "decisions_url": f"/g/{ctx.group.slug}/committee/decisions",
        "kind_labels": KIND_LABELS,
        "status_labels": STATUS_LABELS,
        "base": _base(ctx),
        "bylaw_url": base,
        "version_url": f"{base}/versions/{version.id}",
        "pdf_url": f"{base}/versions/{version.id}.pdf",
        "current_pdf_url": f"{base}/current.pdf" if in_force else None,
        "print_url": f"{base}/versions/{version.id}?print=1",
        "compare_url": f"{base}/compare" if pair else None,
        "compare_with_url": (
            f"{base}/compare?from={pair[0].id}&to={version.id}"
            if pair and version.id != pair[0].id
            else None
        ),
        "design_url": f"/g/{ctx.group.slug}/design.css",
        "logo_url": f"/g/{ctx.group.slug}/logo",
        "back_url": f"{base}/versions/{version.id}",
        "maintainer": can_maintain_bylaws(ctx),
    }
    template = "ausschuss/bylaw_read_print.html" if print_view else "ausschuss/bylaw_read.html"
    return templates.TemplateResponse(request, template, context)


@router.get("/{bylaw_id}/versions/{version_id}.pdf", response_class=Response)
def version_pdf_page(
    request: Request,
    ctx: BylawReadAccess,
    db: DbSession,
    bylaw_id: uuid.UUID,
    version_id: uuid.UUID,
) -> Response:
    """Draws a version as a PDF in the design of the group.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :param version_id: Id of the version from the path.
    :return: The PDF; 404 for a version the caller may not see.
    """
    bylaw = _load(db, ctx, bylaw_id)
    return draw_version_answer(request, db, ctx, bylaw, _load_version(db, ctx, bylaw, version_id))


@router.get("/{bylaw_id}/current.pdf", response_class=Response)
def current_pdf_page(
    request: Request, ctx: BylawReadAccess, db: DbSession, bylaw_id: uuid.UUID
) -> Response:
    """Draws the version in force as a PDF, a stable address for "Aktuelle Fassung".

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :return: The PDF; 404 while no version is in force.
    """
    bylaw = _load(db, ctx, bylaw_id)
    try:
        version = bylaw_read.version_in_force(db, bylaw)
    except LookupError:
        raise not_found() from None
    return draw_version_answer(request, db, ctx, bylaw, version)


@router.get("/{bylaw_id}/compare.pdf", response_class=Response)
def compare_pdf_page(
    request: Request,
    ctx: BylawReadAccess,
    db: DbSession,
    bylaw_id: uuid.UUID,
    from_id: _FromQuery = None,
    to: _ToQuery = None,
) -> Response:
    """Draws the comparison of two versions as a PDF, e.g. as an attachment of an invitation.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :param from_id: The earlier version (``from``), default: the one before the one in force.
    :param to: The later version, default: the one in force (for ``ausschuss.vorlagen`` a draft).
    :return: The PDF; 404 for a version the caller may not see or when none can be compared.
    """
    bylaw = _load(db, ctx, bylaw_id)
    earlier, later = _pair(db, ctx, bylaw, from_id, to)
    return draw_compare_answer(request, db, ctx, bylaw, earlier, later)


def _pair(
    db: Session,
    ctx: BylawReadAccess,
    bylaw: CommitteeBylaw,
    from_id: uuid.UUID | None,
    to: uuid.UUID | None,
) -> tuple[CommitteeBylawVersion, CommitteeBylawVersion]:
    """Resolves the two versions of a comparison.

    :param db: Database session.
    :param ctx: Group context.
    :param bylaw: The regulation.
    :param from_id: Earlier version from the query, ``None`` for the default.
    :param to: Later version from the query, ``None`` for the default.
    :return: Earlier and later version.
    :raises HTTPException: 404 when one is not visible or when none is given and the default
        does not exist.
    """
    if from_id is None and to is None:
        pair = bylaw_read.default_pair(db, ctx, bylaw)
        if pair is None:
            raise not_found()
        return pair
    if from_id is None or to is None:
        raise not_found()
    return _load_version(db, ctx, bylaw, from_id), _load_version(db, ctx, bylaw, to)


@router.get("/{bylaw_id}/compare", response_class=HTMLResponse)
def compare_page(
    request: Request,
    ctx: BylawReadAccess,
    db: DbSession,
    bylaw_id: uuid.UUID,
    from_id: _FromQuery = None,
    to: _ToQuery = None,
    show_all: Annotated[bool, Query(alias="all")] = False,
) -> HTMLResponse:
    """Compares two versions per section and paragraph, words marked inside changed paragraphs.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :param from_id: The earlier version (``from``), default: the one before the one in force.
    :param to: The later version, default: the one in force (for ``ausschuss.vorlagen`` a draft).
    :param show_all: Show unchanged sections and paragraphs as well.
    :return: The page; with fewer than two versions it says so instead of comparing.
    """
    bylaw = _load(db, ctx, bylaw_id)
    versions = bylaw_read.versions_for(db, ctx, bylaw)
    explicit = from_id is not None or to is not None
    pair = (
        _pair(db, ctx, bylaw, from_id, to) if explicit else bylaw_read.default_pair(db, ctx, bylaw)
    )
    sections = None
    if pair is not None:
        changes = bylaws.compare(bylaws.outline_of(db, pair[0]), bylaws.outline_of(db, pair[1]))
        sections = bylaw_read.compare_view(changes, only_changes=not show_all)
    base = f"{_base(ctx)}/{bylaw.id}"
    query = f"from={pair[0].id}&to={pair[1].id}" if pair else ""
    return templates.TemplateResponse(
        request,
        "ausschuss/bylaw_compare.html",
        {
            "ctx": ctx,
            "bylaw": bylaw,
            "versions": versions,
            "statuses": bylaws.shown_statuses(versions, today()),
            "earlier": pair[0] if pair else None,
            "later": pair[1] if pair else None,
            "sections": sections,
            "only_changes": not show_all,
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "change_labels": bylaw_read.CHANGE_LABELS,
            "base": _base(ctx),
            "bylaw_url": base,
            "compare_url": f"{base}/compare",
            "query": query,
            "pdf_url": f"{base}/compare.pdf?{query}" if pair else None,
            "later_url": f"{base}/versions/{pair[1].id}" if pair else None,
            "earlier_url": f"{base}/versions/{pair[0].id}" if pair else None,
        },
    )


@router.get("/{bylaw_id}/versions/{version_id}", response_class=HTMLResponse)
def show_version_page(
    request: Request,
    ctx: BylawReadAccess,
    db: DbSession,
    bylaw_id: uuid.UUID,
    version_id: uuid.UUID,
    print_view: Annotated[bool, Query(alias="print")] = False,
) -> HTMLResponse:
    """Shows a named version; one that was superseded says that it is no longer valid.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :param version_id: Id of the version from the path.
    :param print_view: ``?print=1`` shows the print view.
    :return: The page; 404 for a version the caller may not see.
    """
    bylaw = _load(db, ctx, bylaw_id)
    version = _load_version(db, ctx, bylaw, version_id)
    return _read_page(request, db, ctx, bylaw, version, None, print_view)


@router.get("/{bylaw_id}", response_class=HTMLResponse)
def show_regulation_page(
    request: Request,
    ctx: BylawReadAccess,
    db: DbSession,
    bylaw_id: uuid.UUID,
    at: Annotated[date | None, Query(description="Day, YYYY-MM-DD")] = None,
    print_view: Annotated[bool, Query(alias="print")] = False,
) -> HTMLResponse:
    """Shows the version in force, or with ``?at=`` the one that applied on that day.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bylaw_id: Id of the regulation from the path.
    :param at: A day; the version that applied then.
    :param print_view: ``?print=1`` shows the print view.
    :return: The page; 404 when no version applied on that day.
    """
    bylaw = _load(db, ctx, bylaw_id)
    try:
        version = bylaw_read.default_version(db, ctx, bylaw, at)
    except LookupError:
        raise not_found() from None
    return _read_page(request, db, ctx, bylaw, version, at, print_view)
