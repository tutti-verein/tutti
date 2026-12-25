# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes for setlists and repertoire folders of a group, and for the share links below ``/s/``.

A repertoire folder (#408) is a setlist of the kind ``repertoire``: it has its own list below
``/g/{slug}/repertoire`` and shares every other page with the setlists.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import nulls_last, select
from sqlalchemy.orm import Session, object_session, selectinload

from tutti.access import GroupAccess, GroupContext
from tutti.api.errors import refusal
from tutti.clock import today
from tutti.db import DbSession
from tutti.errors import FieldError
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.form_limits import ManyFieldsRoute
from tutti.forms import errors_at
from tutti.groups.design import design_css
from tutti.groups.routes import heading_font_response, logo_response
from tutti.i18n import N_, _
from tutti.input_limits import InputLimitError
from tutti.loans.service import open_loans_for
from tutti.models import (
    Group,
    Loan,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistKind,
    SetlistSortMode,
)
from tutti.modules import module_enabled
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.catalog.service import (
    SCORE_SET_KIND,
    ScoreFilters,
    search_score_sets,
)
from tutti.modules.noten.setlists import saving
from tutti.modules.noten.setlists.export import CSV_MEDIA_TYPE, csv_filename, gema_csv_for
from tutti.modules.noten.setlists.print_options import (
    COLUMN_LABELS,
    PUBLIC_OPTIONS,
    VARIANT_LABELS,
    recordings_toggle_query,
    resolve_print_options,
)
from tutti.modules.noten.setlists.recordings import (
    MAX_RECORDINGS,
    RecordingError,
    pair_form_values,
    set_recordings,
)
from tutti.modules.noten.setlists.saving import (
    SetlistPlayedError,
    change_setlist,
    check_planned,
    event_type,
    remove_setlist,
    template_to_use,
)
from tutti.modules.noten.setlists.service import (
    EntryDraft,
    InvalidEntryError,
    KindChangeError,
    NotPlayableError,
    SetlistChangedError,
    SetlistDayError,
    SetlistDetails,
    SetlistGoneError,
    count_missing_durations,
    draft_rows,
    find_shared_setlist,
    grant_share,
    is_repertoire,
    lock_setlist,
    mark_played,
    parse_entry_drafts,
    reopen,
    revoke_share,
    section_durations,
    setlist_rows,
    setlist_version,
    total_duration,
)
from tutti.modules.noten.setlists.templates import TemplateError, list_templates
from tutti.modules.noten.setlists.toc import build_toc, render_toc
from tutti.modules.noten.setlists.types import SetlistTypeError, setlist_types
from tutti.ratelimit import enforce
from tutti.templating import templates

# Two form fields per line, a large folder has more than the default limit (#1083)
router = APIRouter(prefix="/g/{slug}/setlists", route_class=ManyFieldsRoute)
repertoire_router = APIRouter(prefix="/g/{slug}/repertoire")
share_router = APIRouter(prefix="/s/{token}")

CANDIDATE_LIMIT = 10
SHARE_INVALID = N_("Dieser Link ist nicht mehr gültig.")
# No caching, so that revoking takes effect at once; the token must not leak to other sites
SHARE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def setlist_path(ctx: GroupContext, setlist: Setlist) -> str:
    """Returns the path of a setlist.

    :param ctx: Group context of the request.
    :param setlist: The setlist.
    :return: Path of the detail page.
    """
    return f"/g/{ctx.group.slug}/setlists/{setlist.id}"


def list_path(ctx: GroupContext, setlist: Setlist | None) -> str:
    """Returns the list a setlist or folder belongs to.

    :param ctx: Group context of the request.
    :param setlist: The setlist, ``None`` for the setlist list.
    :return: Path of the folder list for a folder, otherwise of the setlist list.
    """
    if setlist is not None and is_repertoire(setlist):
        return f"/g/{ctx.group.slug}/repertoire"
    return f"/g/{ctx.group.slug}/setlists"


def nav_path(ctx: GroupContext, setlist: Setlist) -> str | None:
    """Names the path the menu marks for a page of a setlist.

    :param ctx: Group context of the request.
    :param setlist: The setlist of the page.
    :return: A path below the repertoire list for a folder, so "Repertoire" is marked instead
        of "Setlists"; ``None`` keeps the path of the request.
    """
    if is_repertoire(setlist):
        return f"/g/{ctx.group.slug}/repertoire/{setlist.id}"
    return None


def get_setlist(setlist_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> Setlist:
    """Loads the setlist of the path with its entries, restricted to the group.

    :param setlist_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Setlist with entries, score sets and pieces loaded.
    :raises HTTPException: 404 when it belongs to another group.
    """
    setlist = db.scalar(
        select(Setlist)
        .where(Setlist.id == setlist_id, Setlist.group_id == ctx.group.id)
        .options(
            selectinload(Setlist.entries)
            .selectinload(SetlistEntry.score_set)
            .selectinload(ScoreSet.piece)
        )
    )
    if setlist is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return setlist


GroupSetlist = Annotated[Setlist, Depends(get_setlist)]


def get_planned_setlist(setlist: GroupSetlist) -> Setlist:
    """Lets only planned setlists through, played ones are read-only.

    :param setlist: Setlist from the path, already checked against the group.
    :return: The setlist.
    :raises HTTPException: 409 when the setlist was played.
    """
    try:
        check_planned(setlist)
    except SetlistPlayedError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return setlist


PlannedSetlist = Annotated[Setlist, Depends(get_planned_setlist)]


def lock_for_change(
    db: Session, setlist: Setlist, version: str | None = None, *, planned: bool = True
) -> None:
    """Locks a setlist for a save and checks again what may have changed while waiting (#1083).

    :param db: Database session of the request.
    :param setlist: Setlist from the path, read anew.
    :param version: Version the client saw, ``None`` when it sent none.
    :param planned: Whether a played setlist is refused.
    :raises HTTPException: 404 when it was deleted meanwhile, 409 when it was played.
    :raises SetlistChangedError: When it no longer has this version.
    """
    try:
        lock_setlist(db, setlist, version)
    except SetlistGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    if planned:
        get_planned_setlist(setlist)


def rows_context(setlist: Setlist) -> dict[str, object]:
    """Builds the template values for the rows of a setlist.

    :param setlist: Setlist with entries loaded.
    :return: Rows, total duration, number of missing durations, the duration of each section by the
        position of its heading, open loans of the score sets on
        it and the ids of those not back before the date of the setlist.
    """
    rows = setlist_rows(setlist)
    db = object_session(setlist)
    ids = [row.score_set_id for row in rows if row.score_set_id]
    loans = open_loans_for(db, setlist.group_id, SCORE_SET_KIND, ids) if db is not None else {}
    return {
        "rows": rows,
        "total_duration": total_duration(rows),
        "missing_durations": count_missing_durations(rows),
        # By position of the heading in the rows, for the section heads (#995)
        "section_durations": {
            section.row_index: section
            for section in section_durations(rows)
            if section.row_index is not None
        },
        "loans": loans,
        "late_loans": late_loans(setlist, loans),
    }


def late_loans(setlist: Setlist, loans: Mapping[uuid.UUID, Loan]) -> set[uuid.UUID]:
    """Finds lent score sets that may not be back for the date of a setlist.

    :param setlist: The setlist; without a date nothing is late.
    :param loans: Open loans by score set.
    :return: Ids of score sets without return date or with one after the date of the setlist.
    """
    if setlist.event_date is None:
        return set()
    return {
        score_set_id
        for score_set_id, loan in loans.items()
        if loan.due_on is None or loan.due_on > setlist.event_date
    }


def flash_dropped(request: Request, titles: list[str]) -> None:
    """Warns that pieces of a template were left out because they no longer exist (#854).

    :param request: Current request, the message is queued in its session.
    :param titles: Titles of the pieces left out; nothing is shown for an empty list.
    """
    if titles:
        message = _("Diese Stücke gibt es nicht mehr und fehlen deshalb: %(titles)s") % {
            "titles": ", ".join(titles)
        }
        flash(request, message, "warning")


def render_setlist_form(
    request: Request, ctx: GroupContext, db: Session, *, repertoire: bool = False
) -> HTMLResponse:
    """Renders the form for a new setlist or folder; existing ones use the edit mode.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session; the default types of a new group are created and committed.
    :param repertoire: ``True`` for the form of a new repertoire folder.
    :return: Rendered form; a new setlist offers the types of the group, the first preselected.
    """
    types = [] if repertoire else setlist_types(db, ctx.group)
    db.commit()
    return templates.TemplateResponse(
        request,
        "setlists/form.html",
        {
            "ctx": ctx,
            "setlist": None,
            "repertoire": repertoire,
            "types": types,
            "setlist_templates": list_templates(
                db, ctx.group, SetlistKind.REPERTOIRE if repertoire else SetlistKind.EVENT
            ),
        },
    )


@router.get("", response_class=HTMLResponse)
def setlist_list(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the setlists of the group, newest event first; folders have their own list.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Rendered list.
    """
    setlists = db.scalars(
        select(Setlist)
        .where(Setlist.group_id == ctx.group.id, Setlist.kind != SetlistKind.REPERTOIRE)
        .order_by(
            nulls_last(Setlist.event_date.desc()), Setlist.created_at.desc(), Setlist.id.desc()
        )
    ).all()
    return templates.TemplateResponse(
        request, "setlists/list.html", {"ctx": ctx, "setlists": setlists}
    )


@repertoire_router.get("", response_class=HTMLResponse)
def repertoire_list(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the repertoire folders of the group by name, with the number of pieces.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Rendered list.
    """
    folders = db.scalars(
        select(Setlist)
        .where(Setlist.group_id == ctx.group.id, Setlist.kind == SetlistKind.REPERTOIRE)
        .order_by(Setlist.name, Setlist.created_at, Setlist.id)
        .options(selectinload(Setlist.entries))
    ).all()
    return templates.TemplateResponse(
        request, "setlists/repertoire_list.html", {"ctx": ctx, "folders": folders}
    )


@repertoire_router.get("/new", response_class=HTMLResponse)
def new_repertoire_form(request: Request, ctx: WriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the empty form of a repertoire folder.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :return: Rendered form.
    """
    return render_setlist_form(request, ctx, db, repertoire=True)


@router.get("/new", response_class=HTMLResponse)
def new_setlist_form(request: Request, ctx: WriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the empty setlist form.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :return: Rendered form.
    """
    return render_setlist_form(request, ctx, db)


@router.post("")
def create_setlist(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    name: Annotated[str, Form()],
    kind: Annotated[SetlistKind, Form()] = SetlistKind.EVENT,
    type_id: Annotated[uuid.UUID | None, Form()] = None,
    event_date: Annotated[date | None, Form()] = None,
    location: Annotated[str, Form()] = "",
    sort_mode: Annotated[SetlistSortMode, Form()] = SetlistSortMode.MANUAL,
    template_id: Annotated[uuid.UUID | None, Form()] = None,
) -> Response:
    """Creates a setlist or repertoire folder.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param name: Name of the setlist; only spaces are refused.
    :param kind: ``event``, or ``repertoire`` for a folder.
    :param type_id: Type of the event from the group; without one the first type is used.
    :param event_date: Date of the event, optional; ignored for a folder.
    :param location: Place of the event, optional; ignored for a folder.
    :param sort_mode: Order of the pieces of a folder.
    :param template_id: Template of the same kind whose entries the new setlist starts with (#854);
        pieces deleted since are left out and named in a notice.
    :return: Redirect to the edit mode of the new setlist.
    :raises HTTPException: 422 without a name, when ``type_id`` is not a type of this group, when
        the template is unknown or of the other kind, or when one of its pieces is being deleted.
    """
    try:
        setlist_type = event_type(db, ctx.group, kind, type_id)
        template = template_to_use(db, ctx.group, kind, template_id) if template_id else None
        details = SetlistDetails(
            name.strip(), kind, event_date, location.strip() or None, sort_mode, setlist_type
        )
        if not details.name:
            raise InvalidEntryError(_("Bitte einen Namen angeben."), "name")
        setlist, dropped = saving.create_setlist(db, ctx.group, details, template=template)
    except (SetlistTypeError, TemplateError, SetlistDayError, InvalidEntryError) as error:
        raise FieldError(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error), error.field) from error
    db.commit()
    flash_dropped(request, dropped)
    # A new setlist is empty, so it opens in edit mode to add the pieces
    flash(request, _("Mappe angelegt.") if is_repertoire(setlist) else _("Setlist angelegt."))
    return RedirectResponse(setlist_path(ctx, setlist) + "/edit", status.HTTP_303_SEE_OTHER)


@router.get("/{setlist_id}", response_class=HTMLResponse)
def setlist_detail(request: Request, ctx: GroupAccess, setlist: GroupSetlist) -> HTMLResponse:
    """Shows a setlist with its rows and total duration.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :return: Rendered detail page.
    """
    return templates.TemplateResponse(
        request,
        "setlists/detail.html",
        {
            "ctx": ctx,
            "setlist": setlist,
            "nav_path": nav_path(ctx, setlist),
            "max_recordings": MAX_RECORDINGS,
            # A folder has no recordings and may be long
            "version": None if is_repertoire(setlist) else setlist_version(setlist),
            **rows_context(setlist),
        },
    )


@router.get("/{setlist_id}/edit", response_class=HTMLResponse)
def edit_setlist_page(
    request: Request, ctx: WriteAccess, setlist: PlannedSetlist, db: DbSession
) -> HTMLResponse:
    """Shows the edit mode: details, entries to sort, add and remove, saved together.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param setlist: Planned setlist from the path.
    :param db: Database session of the request.
    :return: Rendered edit page.
    """
    return render_edit_page(request, ctx, setlist, db)


@dataclass(frozen=True)
class RefusedSave:
    """A save of the edit page that was not written, to show it again.

    :param details: Details of the form.
    :param drafts: Lines of the form.
    :param version: Version the form sent; it goes out again unless the user is told of another
        save, so that no save in between goes unnoticed.
    :param conflict: Whether somebody else had saved the setlist meanwhile.
    """

    details: SetlistDetails
    drafts: list[EntryDraft]
    version: str
    conflict: bool


def _entry_field(
    db: Session, ctx: GroupContext, error: Exception | None, refused: RefusedSave | None
) -> dict[str, str]:
    """Finds the line of the edit page a refused heading stands in.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param error: Why the save was refused, a heading as ``entries.2.text``.
    :param refused: What the save sent, ``None`` when its lines could not be read.
    :return: Name in the form by the name in the service, ``entry_value#2`` for the third line;
        empty for anything else.
    """
    field = getattr(error, "field", None) or ""
    match = re.fullmatch(r"entries\.(\d+)\.text", field)
    if match is None or refused is None:
        return {}
    # The page leaves out pieces that are gone
    before = draft_rows(db, ctx.group.id, refused.drafts[: int(match[1])])
    return {field: f"entry_value#{len(before)}"}


def render_edit_page(
    request: Request,
    ctx: GroupContext,
    setlist: Setlist,
    db: Session,
    error: Exception | None = None,
    refused: RefusedSave | None = None,
) -> HTMLResponse:
    """Renders the edit mode of a setlist, optionally with an error from the last save.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Planned setlist with entries loaded.
    :param db: Database session; supplies the types of the group.
    :param error: Why the last save was refused.
    :param refused: What the refused save sent; shown instead of the stored setlist, so that
        nothing the user entered is lost.
    :return: Rendered edit page; 400 with an error, 409 when somebody else saved meanwhile.
    """
    context = rows_context(setlist)
    known = setlist_version(setlist)
    code = status.HTTP_200_OK
    if error:
        code = status.HTTP_400_BAD_REQUEST
    if refused is not None:
        context["rows"] = draft_rows(db, ctx.group.id, refused.drafts)
        if refused.conflict:
            code = status.HTTP_409_CONFLICT
        else:
            known = refused.version
    types = [] if is_repertoire(setlist) else setlist_types(db, ctx.group)
    db.commit()
    return templates.TemplateResponse(
        request,
        "setlists/edit.html",
        {
            "ctx": ctx,
            "setlist": setlist,
            "errors": errors_at(error, _entry_field(db, ctx, error, refused)),
            "types": types,
            "nav_path": nav_path(ctx, setlist),
            # What the fields show: the refused save or the setlist as stored
            "values": refused.details if refused is not None else setlist,
            "conflict": refused is not None and refused.conflict,
            "unsaved": refused is not None,
            "version": known,
            **context,
        },
        status_code=code,
    )


@router.post("/{setlist_id}/edit", response_model=None)
def update_setlist(
    request: Request,
    ctx: WriteAccess,
    setlist: PlannedSetlist,
    db: DbSession,
    name: Annotated[str, Form()],
    kind: Annotated[SetlistKind, Form()] = SetlistKind.EVENT,
    type_id: Annotated[uuid.UUID | None, Form()] = None,
    event_date: Annotated[date | None, Form()] = None,
    location: Annotated[str, Form()] = "",
    sort_mode: Annotated[SetlistSortMode, Form()] = SetlistSortMode.MANUAL,
    entries: Annotated[str, Form()] = "",
    entry_kind: Annotated[list[str] | None, Form()] = None,
    entry_value: Annotated[list[str] | None, Form()] = None,
    version: Annotated[str, Form()] = "",
) -> Response:
    """Saves the whole setlist from the edit mode: details and all entries in one step.

    The entries are only replaced when the form says it carries them (field ``entries``), so an
    empty list means "no entries" and never "nothing was sent".

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param setlist: Planned setlist from the path.
    :param db: Database session of the request.
    :param name: Name of the setlist; only spaces are refused, with the other input kept.
    :param kind: ``event`` or ``repertoire``; a folder stays a folder and an event an event.
    :param type_id: New type of an event, a type of the group; the current one when left out.
    :param event_date: Date of the event, optional; ignored for a folder.
    :param location: Place of the event, optional; ignored for a folder.
    :param sort_mode: Order of the pieces of a folder.
    :param entries: ``1`` when the form carries the entries.
    :param entry_kind: ``piece`` or ``heading`` per line, in display order.
    :param entry_value: Score set id or heading text per line.
    :param version: ``setlist_version`` the page was made from. When somebody else saved since,
        the page comes back with the lines of this form and the new version (409); saving again
        then replaces the other save knowingly.
    :return: Redirect to the setlist, or the edit page with an error (400 or 409).
    """
    drafts: list[EntryDraft] | None = None
    details = None
    try:
        # Without a type in the form the setlist keeps its own
        setlist_type = setlist.type if type_id is None else event_type(db, ctx.group, kind, type_id)
        details = SetlistDetails(
            name.strip(), kind, event_date, location.strip() or None, sort_mode, setlist_type
        )
        if entries:
            drafts = parse_entry_drafts(entry_kind or [], entry_value or [])
        if not details.name:
            raise InvalidEntryError(_("Bitte einen Namen angeben."), "name")
        lock_for_change(db, setlist, version or None)
        change_setlist(db, setlist, details, drafts=drafts)
    except (
        SetlistTypeError,
        InvalidEntryError,
        KindChangeError,
        SetlistDayError,
        SetlistChangedError,
        InputLimitError,
    ) as error:
        conflict = isinstance(error, SetlistChangedError)
        db.rollback()
        refused = (
            RefusedSave(details, drafts, version, conflict)
            if details is not None and drafts is not None
            else None
        )
        return render_edit_page(request, ctx, setlist, db, error, refused)
    db.commit()
    flash(request, _("Mappe gespeichert.") if is_repertoire(setlist) else _("Setlist gespeichert."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


@router.post("/{setlist_id}/delete")
def delete_setlist(
    request: Request, ctx: WriteAccess, setlist: GroupSetlist, db: DbSession
) -> Response:
    """Deletes a setlist with all entries.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the list the setlist was on.
    """
    target = list_path(ctx, setlist)
    message = _("Mappe gelöscht.") if is_repertoire(setlist) else _("Setlist gelöscht.")
    try:
        remove_setlist(db, setlist)
    except SetlistGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    db.commit()
    flash(request, message)
    return RedirectResponse(target, status.HTTP_303_SEE_OTHER)


@router.get("/{setlist_id}/candidates", response_class=HTMLResponse)
def score_set_candidates(
    request: Request, ctx: WriteAccess, setlist: PlannedSetlist, db: DbSession, q: str = ""
) -> HTMLResponse:
    """Returns score sets matching the search, to add them to the setlist.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param setlist: Planned setlist from the path.
    :param db: Database session of the request.
    :param q: Search term.
    :return: Rendered candidate list with up to ``CANDIDATE_LIMIT`` entries.
    """
    score_sets, _ = search_score_sets(db, ctx.group.id, ScoreFilters(query=q.strip(), per_page=50))
    shown = score_sets[:CANDIDATE_LIMIT]
    loans = open_loans_for(db, ctx.group.id, SCORE_SET_KIND, [s.id for s in shown])
    return templates.TemplateResponse(
        request,
        "setlists/_candidates.html",
        {
            "ctx": ctx,
            "setlist": setlist,
            "score_sets": shown,
            "loans": loans,
            "late_loans": late_loans(setlist, loans),
        },
    )


@router.get("/{setlist_id}/print", response_class=HTMLResponse)
def print_view(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    variante: str | None = None,
    anpassen: str | None = None,
    spalten: Annotated[list[str] | None, Query()] = None,
    aufnahmen: str | None = None,
) -> HTMLResponse:
    """Shows the print view for members in the chosen variant.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param variante: ``musiker``, ``orga`` or ``gema``; unknown values give the default.
    :param anpassen: Set by the column form; then only ``spalten`` decides what is shown.
    :param spalten: Column keys ticked in the form.
    :param aufnahmen: ``1`` adds the recording link of each piece (#530) and the own
        recordings of the setlist (#778).
    :return: Rendered print view.
    """
    options = resolve_print_options(
        variante, anpassen is not None, spalten, recordings=aufnahmen == "1"
    )
    return templates.TemplateResponse(
        request,
        "setlists/print.html",
        {
            "setlist": setlist,
            "group": ctx.group,
            "options": options,
            "setlist_recordings": setlist.recordings if options.recordings else [],
            "recordings_toggle": recordings_toggle_query(options),
            "COLUMN_LABELS": COLUMN_LABELS,
            "VARIANT_LABELS": VARIANT_LABELS,
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
            "back_url": setlist_path(ctx, setlist),
            **rows_context(setlist),
        },
    )


def toc_response(request: Request, ctx: GroupContext, setlist: Setlist) -> Response:
    """Draws the table of contents of a repertoire folder and sends it as a PDF download.

    Only repertoire folders have one (decision of 01.12.2026, #408): it is the cover of the paper
    folder, a concert setlist has its print view. Drawing is not cached, so the limit "toc" keeps
    a user from loading the server.

    :param request: Current request, its app holds the settings of the storage.
    :param ctx: Group context; the group gives logo, heading font and colour.
    :param setlist: Setlist with entries loaded.
    :return: The PDF.
    :raises HTTPException: 404 for a setlist that is no repertoire folder, 429 above the limit
        "toc".
    """
    if setlist.kind != SetlistKind.REPERTOIRE:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    enforce(request, "toc", str(ctx.user.id))
    group = ctx.group
    toc = build_toc(file_store(request.app.state.settings), group, setlist, today())
    return Response(
        render_toc(toc),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(toc.file_name)}",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{setlist_id}/toc.pdf")
def toc_pdf(request: Request, ctx: GroupAccess, setlist: GroupSetlist) -> Response:
    """Sends the table of contents of a repertoire folder as A4 PDF (#408).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The PDF.
    :raises HTTPException: 404 for a setlist that is no repertoire folder.
    """
    return toc_response(request, ctx, setlist)


@router.get("/{setlist_id}/gema.csv")
def gema_export(ctx: WriteAccess, setlist: GroupSetlist) -> Response:
    """Sends the music sequence for the GEMA as CSV, from the snapshot once the setlist was played.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The CSV as download.
    """
    return Response(
        gema_csv_for(setlist),
        media_type=CSV_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(csv_filename(setlist))}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{setlist_id}/share")
def share_setlist(
    request: Request,
    ctx: WriteAccess,
    setlist: GroupSetlist,
    db: DbSession,
    expires_on: Annotated[date | None, Form()] = None,
    show_recordings: Annotated[str, Form()] = "",
) -> Response:
    """Creates a new share link, replacing any previous one.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param expires_on: Last day the link works, empty for no expiry.
    :param show_recordings: ``1`` when the public page also shows the recordings (#778), anything
        else keeps them off.
    :return: Redirect to the setlist.
    """
    try:
        grant_share(db, setlist, expires_on, show_recordings=show_recordings == "1")
    except SetlistDayError as error:
        raise FieldError(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error), error.field) from error
    flash(request, _("Öffentlicher Link erstellt."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


@router.post("/{setlist_id}/share/revoke")
def revoke_setlist_share(
    request: Request, ctx: WriteAccess, setlist: GroupSetlist, db: DbSession
) -> Response:
    """Revokes the share link.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the setlist.
    """
    revoke_share(db, setlist)
    flash(request, _("Öffentlicher Link widerrufen."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


@router.post("/{setlist_id}/recordings")
def update_recordings(
    request: Request,
    ctx: WriteAccess,
    setlist: GroupSetlist,
    db: DbSession,
    label: Annotated[list[str] | None, Form()] = None,
    url: Annotated[list[str] | None, Form()] = None,
    version: Annotated[str, Form()] = "",
) -> Response:
    """Replaces the recordings of a setlist with the lines of the form (#778).

    Works for a played setlist too: the recordings are the one thing that stays editable after the
    event. Setting, changing and deleting are all this one request; a line without label and
    address is dropped, so an emptied form removes the recordings.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, planned or played, already checked against the group.
    :param db: Database session of the request.
    :param label: Optional label per line.
    :param url: Web address per line.
    :param version: ``setlist_version`` the page was made from, as in the API. When somebody else
        saved since, nothing is saved and the dialog opens again with the lines of this form and the
        new version (``modal-retry.js``); saving again then replaces the other recordings knowingly
        (#1300).
    :return: Redirect to the setlist; on an invalid line a red message at that line's field
        (``url#1`` is the second address) and nothing saved.
    :raises HTTPException: 404 for a repertoire folder, which has no recordings, and for a setlist
        that was deleted meanwhile.
    """
    if is_repertoire(setlist):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        lock_for_change(db, setlist, version or None, planned=False)
        set_recordings(setlist, pair_form_values(label, url))
    except (RecordingError, SetlistChangedError) as error:
        db.rollback()
        if isinstance(error, RecordingError):
            flash(request, str(error), "danger", field=error.form_field)
        else:
            message = _(
                "Jemand hat inzwischen gespeichert. Deine Änderungen stehen noch hier, sind aber "
                "nicht gespeichert. „Speichern“ ersetzt den anderen Stand."
            )
            flash(request, message, "danger", field="version")
        return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)
    db.commit()
    flash(request, _("Aufnahmen gespeichert."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


@router.post("/{setlist_id}/played")
def mark_setlist_played(
    request: Request, ctx: WriteAccess, setlist: PlannedSetlist, db: DbSession
) -> Response:
    """Marks the setlist as played and freezes its rows.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Planned setlist from the path.
    :param db: Database session of the request.
    :return: Redirect to the setlist.
    :raises HTTPException: 409 for a repertoire folder, which is never played, and for a setlist
        that was played already.
    """
    lock_for_change(db, setlist)
    try:
        mark_played(db, setlist)
    except NotPlayableError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    flash(request, _("Als gespielt markiert."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


@router.post("/{setlist_id}/reopen")
def reopen_setlist(
    request: Request, ctx: WriteAccess, setlist: GroupSetlist, db: DbSession
) -> Response:
    """Makes a played setlist editable again.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the setlist.
    """
    reopen(db, setlist)
    flash(request, _("Setlist wieder geöffnet."))
    return RedirectResponse(setlist_path(ctx, setlist), status.HTTP_303_SEE_OTHER)


def get_shared_setlist(token: str, db: DbSession) -> Setlist:
    """Loads the setlist of a share token.

    :param token: Token from the path.
    :param db: Database session of the request.
    :return: The shared setlist.
    :raises HTTPException: 404 when the link is unknown or expired, or the group switched
        the module "noten" off.
    """
    # A group that switched the module off no longer shows its setlists, links included
    setlist = find_shared_setlist(db, token)
    if setlist is None or not module_enabled(db.get(Group, setlist.group_id), "noten"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(SHARE_INVALID))
    return setlist


SharedSetlist = Annotated[Setlist, Depends(get_shared_setlist)]


@share_router.get("", response_class=HTMLResponse)
def shared_setlist_page(
    request: Request, token: str, setlist: SharedSetlist, db: DbSession
) -> HTMLResponse:
    """Shows the public print view without internal details and without caching.

    :param request: Current request.
    :param token: Token from the path, used for the design and logo links.
    :param setlist: Setlist behind a valid share token.
    :param db: Database session of the request.
    :return: Rendered print view.
    """
    return templates.TemplateResponse(
        request,
        "setlists/print.html",
        {
            "setlist": setlist,
            "group": db.get(Group, setlist.group_id),
            "options": PUBLIC_OPTIONS,
            # Only when chosen for this link (#778), the video may be unlisted
            "setlist_recordings": setlist.recordings if setlist.share_show_recordings else [],
            "design_url": f"/s/{token}/design.css",
            "logo_url": f"/s/{token}/logo",
            "back_url": None,
            **rows_context(setlist),
        },
        headers=SHARE_HEADERS,
    )


@share_router.get("/design.css")
def shared_design(token: str, setlist: SharedSetlist, db: DbSession) -> Response:
    """Serves the print design of the shared setlist's group.

    :param token: Token from the path, used for the address of the heading font.
    :param setlist: Setlist behind a valid share token.
    :param db: Database session of the request.
    :return: CSS response.
    """
    group = db.get(Group, setlist.group_id)
    font_url = f"/s/{token}/heading-font" if group.print_heading_font_path else None
    return Response(design_css(group, font_url), media_type="text/css", headers=SHARE_HEADERS)


@share_router.get("/logo")
def shared_logo(request: Request, setlist: SharedSetlist, db: DbSession) -> Response:
    """Serves the logo of the shared setlist's group.

    :param request: Current request.
    :param setlist: Setlist behind a valid share token.
    :param db: Database session of the request.
    :return: The logo file.
    :raises HTTPException: 404 when the group has no logo.
    """
    return logo_response(request, db.get(Group, setlist.group_id))


@share_router.get("/heading-font")
def shared_heading_font(request: Request, setlist: SharedSetlist, db: DbSession) -> Response:
    """Serves the heading font of the shared setlist's group.

    :param request: Current request.
    :param setlist: Setlist behind a valid share token.
    :param db: Database session of the request.
    :return: The font as WOFF2.
    :raises HTTPException: 404 when the group has no heading font.
    """
    return heading_font_response(request, db.get(Group, setlist.group_id), SHARE_HEADERS)
