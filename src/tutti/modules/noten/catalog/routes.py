# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the score archive: list with search, detail, form and comments."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupAccess, GroupContext, MemberAccess
from tutti.accounting_sources.service import state_of
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.i18n import _
from tutti.input_limits import InputLimitError
from tutti.links.service import link_for, link_url, may_create_links
from tutti.loans.service import last_return, open_loan, open_loans_for
from tutti.models import (
    Instrument,
    Piece,
    ScoreSet,
    ScoreSetComment,
    ScoreSetStatus,
)
from tutti.modules.noten.access import WRITE, WriteAccess
from tutti.modules.noten.catalog import saving
from tutti.modules.noten.catalog.columns import columns_of, store_score_columns
from tutti.modules.noten.catalog.comments import (
    EmptyCommentError,
    may_delete_comment,
    write_comment,
)
from tutti.modules.noten.catalog.saving import (
    ArchiveNumberTakenError,
    PurchaseEntry,
    ScoreSetChangedError,
    ScoreSetValues,
    TitleMissingError,
    score_set_version,
)
from tutti.modules.noten.catalog.service import (
    GAPS_FILTER,
    LOAN_FILTERS,
    PAGE_SIZES,
    SCORE_SET_KIND,
    SORTS,
    InvalidDurationError,
    InvalidMusicalFieldError,
    ScoreFilters,
    ScoreSetInUseError,
    distinct_piece_values,
    format_duration,
    page_size,
    piece_for_group,
    remove_score_set,
    search_score_sets,
    suggest_pieces,
)
from tutti.modules.noten.loans import LEND
from tutti.modules.noten.part_requests.routes import piece_context
from tutti.modules.noten.part_requests.service import own_parts, part_options
from tutti.modules.noten.scores.lineup import (
    LineupError,
    LineupInput,
    lineup_from_files,
    lineup_gaps,
    lock_lineup,
    parse_parts,
    parts_overview,
    refresh_status,
    set_lineup,
)
from tutti.modules.noten.scores.service import ScoreSetGoneError, select_visible_files
from tutti.musical_keys import MAJOR_KEY_CHOICES, MINOR_KEY_CHOICES, unlisted_key
from tutti.parts import MAX_TUNING_LENGTH, PartError, clean_tuning, short_number
from tutti.purchase import PurchaseError, format_cost
from tutti.shops_routes import shops_path
from tutti.templating import templates
from tutti.value_lists import shop_choice
from tutti.web_links import InvalidUrlError

router = APIRouter(prefix="/g/{slug}")

# What the form shows at the field, with the input kept
FORM_ERRORS = (
    TitleMissingError,
    InvalidDurationError,
    InvalidMusicalFieldError,
    ArchiveNumberTakenError,
    PurchaseError,
    InvalidUrlError,
    InputLimitError,
)


class ScoreSetForm(BaseModel):
    """Form fields of a score set together with its piece.

    ``piece_id`` is set when an existing piece was chosen, the piece fields are then
    ignored on creation. ``version`` is the ``score_set_version`` the form was filled from; it
    goes out again as it came unless the user is told of another save, so that none goes unnoticed.
    """

    piece_id: uuid.UUID | None = None
    version: str = ""
    title: str = ""
    composer: str = ""
    arranger: str = ""
    publisher: str = ""
    genre: str = ""
    gema_work_number: str = ""
    duration: str = ""
    difficulty: str = ""
    tags: str = ""
    tempo: str = ""
    time_signature: str = ""
    # Code of the key from the select (MusicalKey.code)
    musical_key: str = ""
    archive_number: str = ""
    storage_location: str = ""
    publisher_url: str = ""
    recording_url: str = ""
    status: ScoreSetStatus = ScoreSetStatus.COMPLETE
    # Purchase data, only taken from roles with noten.schreiben (the whole form needs it)
    purchase_date: str = ""
    purchase_shop: str = ""
    invoice_number: str = ""
    purchase_cost: str = ""

    def entered(self) -> ScoreSetValues:
        """Hands the texts of the form to the service, which reads them.

        :return: The values; the form knows every field, so none is kept as it is.
        """
        return ScoreSetValues(
            title=self.title,
            composer=self.composer,
            arranger=self.arranger,
            publisher=self.publisher,
            genre=self.genre,
            gema_work_number=self.gema_work_number,
            duration=self.duration,
            difficulty=self.difficulty,
            tags=self.tags.split(","),
            tempo=self.tempo,
            time_signature=self.time_signature,
            musical_key=self.musical_key,
            archive_number=self.archive_number,
            storage_location=self.storage_location,
            publisher_url=self.publisher_url,
            recording_url=self.recording_url,
            status=self.status,
            purchase=PurchaseEntry(
                self.purchase_date, self.purchase_shop, self.invoice_number, self.purchase_cost
            ),
        )


def form_values(ctx: GroupContext, score_set: ScoreSet) -> ScoreSetForm:
    """Fills the form with the current values for editing.

    :param ctx: Group context of the request.
    :param score_set: Score set to edit, with its piece.
    :return: Form with all fields as text.
    """
    piece = score_set.piece
    return ScoreSetForm(
        version=score_set_version(score_set, ctx),
        title=piece.title,
        composer=piece.composer or "",
        arranger=piece.arranger or "",
        publisher=piece.publisher or "",
        genre=piece.genre or "",
        gema_work_number=piece.gema_work_number or "",
        duration=format_duration(piece.duration_seconds),
        difficulty=piece.difficulty or "",
        tags=", ".join(piece.tags),
        tempo=str(piece.tempo_bpm) if piece.tempo_bpm else "",
        time_signature=piece.time_signature or "",
        musical_key=piece.musical_key or "",
        archive_number=score_set.archive_number or "",
        storage_location=score_set.storage_location or "",
        publisher_url=score_set.publisher_url or "",
        recording_url=score_set.recording_url or "",
        status=score_set.status,
        purchase_date=score_set.purchase_date.isoformat() if score_set.purchase_date else "",
        purchase_shop=score_set.purchase_shop or "",
        invoice_number=score_set.invoice_number or "",
        purchase_cost=format_cost(score_set.purchase_cost),
    )


def render_form(
    request: Request,
    ctx: GroupContext,
    db: Session,
    values: ScoreSetForm,
    *,
    score_set: ScoreSet | None = None,
    chosen_piece: Piece | None = None,
    errors: dict[str, str] | None = None,
    conflict: bool = False,
) -> HTMLResponse:
    """Renders the score set form, optionally after a save that was refused.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session, for the shop list (#490).
    :param values: Values to show in the form.
    :param score_set: Score set being edited, ``None`` for a new one.
    :param chosen_piece: Existing piece the new score set refers to.
    :param errors: Messages by field (``errors_at``).
    :param conflict: Whether somebody else had saved the score set meanwhile.
    :return: Rendered form; 400 with errors, 409 when somebody else saved meanwhile.
    """
    if score_set is not None and "status" not in values.model_fields_set:
        # With a lineup the form sends none. When that is gone by now, the list must not offer the
        # default of the form as if somebody had chosen it
        values.status = score_set.status
    code = status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK
    return templates.TemplateResponse(
        request,
        "scores/form.html",
        {
            "ctx": ctx,
            "values": values,
            "score_set": score_set,
            "chosen_piece": chosen_piece,
            "errors": errors,
            "conflict": conflict,
            "major_keys": MAJOR_KEY_CHOICES,
            "minor_keys": MINOR_KEY_CHOICES,
            "unlisted_key": unlisted_key(values.musical_key),
            "shop": shop_choice(db, ctx.group.id, values.purchase_shop, manage_url=shops_path(ctx)),
        },
        status_code=status.HTTP_409_CONFLICT if conflict else code,
    )


def get_score_set(score_set_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> ScoreSet:
    """Loads the score set of the path, restricted to the group of the context.

    :param score_set_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Score set with its piece.
    :raises HTTPException: 404 when it does not exist in this group.
    """
    score_set = db.scalar(
        select(ScoreSet)
        .where(ScoreSet.id == score_set_id, ScoreSet.group_id == ctx.group.id)
        .options(selectinload(ScoreSet.piece))
    )
    if score_set is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return score_set


GroupScoreSet = Annotated[ScoreSet, Depends(get_score_set)]


def get_comment(comment_id: uuid.UUID, score_set: GroupScoreSet, db: DbSession) -> ScoreSetComment:
    """Loads the comment of the path, restricted to the score set of the path.

    :param comment_id: Id from the path.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The comment.
    :raises HTTPException: 404 when it does not belong to the score set.
    """
    comment = db.get(ScoreSetComment, comment_id)
    if comment is None or comment.score_set_id != score_set.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return comment


GroupComment = Annotated[ScoreSetComment, Depends(get_comment)]


@router.get("/scores", response_class=HTMLResponse)
def score_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: str = "",
    composer: str = "",
    genre: str = "",
    status_filter: Annotated[str, Query(alias="status")] = "",
    loan: str = "",
    sort: str = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: str = "",
) -> HTMLResponse:
    """Shows the score list; htmx requests for the results only get the result table.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param q: Search term.
    :param composer: Composer filter.
    :param genre: Genre filter.
    :param status_filter: Status filter or ``gaps`` (missing and incomplete), others are ignored.
    :param loan: ``lent`` or ``overdue``, other values are ignored.
    :param sort: ``purchase_date`` for roles with ``noten.schreiben``, otherwise by title.
    :param page: Page number, starting at 1.
    :param per_page: Entries per page, one of ``PAGE_SIZES``; other values give the default.
    :return: Full page or result table.
    """
    filters = ScoreFilters(
        query=q.strip(),
        composer=composer,
        genre=genre,
        status=ScoreSetStatus(status_filter) if status_filter in ScoreSetStatus else None,
        gaps=status_filter == GAPS_FILTER,
        loan=loan if loan in LOAN_FILTERS else None,
        sort=sort if sort in SORTS and ctx.can(WRITE) else "title",
        page=page,
        per_page=page_size(short_number(per_page)),
    )
    score_sets, total = search_score_sets(db, ctx.group.id, filters)
    page_count = max(1, -(-total // filters.per_page))
    context = {
        "ctx": ctx,
        "score_sets": score_sets,
        "total": total,
        "filters": filters,
        "has_next_page": page < page_count,
        "page_count": page_count,
        "page_sizes": PAGE_SIZES,
        "columns": columns_of(ctx.user),
        "loans": open_loans_for(
            db, ctx.group.id, SCORE_SET_KIND, [score_set.id for score_set in score_sets]
        ),
        "can_lend": ctx.can(LEND),
    }
    if request.headers.get("hx-target") == "score-results":
        return templates.TemplateResponse(request, "scores/_results.html", context)

    context["composers"] = distinct_piece_values(db, ctx.group.id, Piece.composer)
    context["genres"] = distinct_piece_values(db, ctx.group.id, Piece.genre)
    return templates.TemplateResponse(request, "scores/list.html", context)


@router.get("/scores/new", response_class=HTMLResponse)
def new_score_set_form(
    request: Request, ctx: WriteAccess, db: DbSession, piece_id: uuid.UUID | None = None
) -> HTMLResponse:
    """Shows the empty form for a new score set.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param piece_id: Existing piece to preselect, from the suggestions.
    :return: Rendered form.
    """
    chosen_piece = piece_for_group(db, ctx.group, piece_id)
    return render_form(request, ctx, db, ScoreSetForm(), chosen_piece=chosen_piece)


@router.post("/scores", response_model=None)
def create_score_set(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    form: Annotated[ScoreSetForm, Form()],
) -> Response:
    """Creates a score set, with a new piece or an existing one.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param form: Submitted form.
    :return: Redirect to the new score set, or the form with an error.
    :raises HTTPException: 404 when the chosen piece does not exist.
    """
    chosen_piece = piece_for_group(db, ctx.group, form.piece_id)
    if form.piece_id and chosen_piece is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        score_set = saving.create_score_set(db, ctx.group, form.entered(), chosen_piece)
    except FORM_ERRORS as error:
        db.rollback()
        return render_form(
            request, ctx, db, form, chosen_piece=chosen_piece, errors=errors_at(error)
        )
    db.commit()
    flash(request, _("Notensatz angelegt."))
    return RedirectResponse(f"/g/{ctx.group.slug}/scores/{score_set.id}", status.HTTP_303_SEE_OTHER)


@router.get("/scores/{score_set_id}", response_class=HTMLResponse)
def score_set_detail(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    voices: Literal["all", "mine"] | None = None,
    open_file: Annotated[uuid.UUID | None, Query(alias="open")] = None,
) -> HTMLResponse:
    """Shows a score set with its files; members see their own parts first.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param voices: ``mine`` or ``all``; without it members get ``mine``, editors ``all``.
    :param open_file: ``open=<file id>``: unfold the group of this file (redirect after editing it).
    :return: Rendered detail page.
    """
    own_instruments = ctx.membership.instruments
    only_own = voices == "mine" if voices else not ctx.can(WRITE)
    visible = select_visible_files(score_set.files, own_instruments, only_own=only_own)
    # The short link is created on the first visit and stays for good (#216); a read-only
    # account shows only codes that already exist
    code = link_for(
        db, ctx.group.id, SCORE_SET_KIND, score_set.id, create=may_create_links(ctx.group)
    )
    db.commit()
    loan = open_loan(db, ctx.group.id, SCORE_SET_KIND, score_set.id)
    return templates.TemplateResponse(
        request,
        "scores/detail.html",
        {
            "ctx": ctx,
            "score_set": score_set,
            "own_instruments": own_instruments,
            "visible": visible,
            # Lineup and files merged into one group per instrument (#731)
            "overview": parts_overview(
                score_set,
                visible.files,
                own_instruments,
                only_own=visible.is_filtered,
                open_file=open_file,
            ),
            "instruments": db.scalars(select(Instrument).order_by(Instrument.sort_order)).all(),
            "loan": loan,
            # What became of the purchase in the books of the club (#697)
            "accounting": state_of(db, ctx, "noten.score_set", score_set.id),
            # The receipt of the last return (#423), for who may lend while nothing is out
            "last_return": last_return(db, ctx.group.id, SCORE_SET_KIND, score_set.id)
            if loan is None and ctx.can(LEND)
            else None,
            "can_lend": ctx.can(LEND),
            "loan_kind": SCORE_SET_KIND,
            "today": today(),
            "short_code": code,
            "short_url": link_url(request.app.state.settings, code) if code else None,
            # Printed parts (#1467): the Notenwart types whose they are, so only the parts count
            "request_options": part_options(
                score_set, own_parts(ctx.membership) if ctx.is_member and not ctx.can(WRITE) else []
            ),
            **piece_context(ctx, db, [score_set.id]),
        },
    )


@router.get("/scores/{score_set_id}/edit", response_class=HTMLResponse)
def edit_score_set_form(
    request: Request, ctx: WriteAccess, score_set: GroupScoreSet, db: DbSession
) -> HTMLResponse:
    """Shows the form filled with the current values.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :return: Rendered form.
    """
    return render_form(request, ctx, db, form_values(ctx, score_set), score_set=score_set)


@router.post("/scores/{score_set_id}/edit", response_model=None)
def update_score_set(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    form: Annotated[ScoreSetForm, Form()],
) -> Response:
    """Saves the changes to a score set and its piece.

    When somebody else saved one of them since the form was opened, it comes back with the input
    and the new version (409); saving again then replaces the other save knowingly.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param form: Submitted form; without a version (a page from before an update) it is saved
        unchecked.
    :return: Redirect to the score set, or the form with an error (400 or 409).
    :raises HTTPException: 404 when the score set was deleted meanwhile.
    """
    try:
        # As in the API, only a missing title is told before the other save
        saving.check_title(form.title)
        saving.lock_for_change(db, ctx, score_set, form.version or None)
        saving.change_score_set(db, ctx.group, score_set, form.entered())
    except FORM_ERRORS as error:
        db.rollback()
        return render_form(request, ctx, db, form, score_set=score_set, errors=errors_at(error))
    except ScoreSetGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except ScoreSetChangedError:
        db.rollback()
        form.version = score_set_version(score_set, ctx)
        return render_form(request, ctx, db, form, score_set=score_set, conflict=True)
    db.commit()
    refresh_status(db, score_set)
    flash(request, _("Änderungen gespeichert."))
    return RedirectResponse(f"/g/{ctx.group.slug}/scores/{score_set.id}", status.HTTP_303_SEE_OTHER)


@router.post("/scores/{score_set_id}/delete")
def delete_score_set_route(
    request: Request, ctx: WriteAccess, score_set: GroupScoreSet, db: DbSession
) -> Response:
    """Deletes a score set with its files, unless a setlist still uses it.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the score list.
    :raises HTTPException: 409 naming the setlists that still contain the score set, 409 while
        the score set is lent.
    """
    try:
        remove_score_set(db, request.app.state.settings, ctx.group, score_set)
    except ScoreSetInUseError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    flash(request, _("Notensatz gelöscht."))
    return RedirectResponse(f"/g/{ctx.group.slug}/scores", status.HTTP_303_SEE_OTHER)


@router.post("/scores/{score_set_id}/comments")
def add_comment(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    body: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a comment to a score set, blank comments are ignored.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param body: Comment text.
    :return: Redirect to the score set.
    """
    try:
        write_comment(db, score_set, ctx.user, body)
    except EmptyCommentError:
        pass
    else:
        db.commit()
        flash(request, _("Kommentar gespeichert."))
    return RedirectResponse(f"/g/{ctx.group.slug}/scores/{score_set.id}", status.HTTP_303_SEE_OTHER)


@router.post("/scores/{score_set_id}/comments/{comment_id}/delete")
def delete_comment(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    comment: GroupComment,
    db: DbSession,
) -> Response:
    """Deletes a comment; authors may delete their own, editors any.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param comment: Comment from the path.
    :param db: Database session of the request.
    :return: Redirect to the score set.
    :raises HTTPException: 403 for other members.
    """
    if not may_delete_comment(comment, ctx.user, can_write=ctx.can(WRITE)):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    db.delete(comment)
    db.commit()
    flash(request, _("Kommentar gelöscht."))
    return RedirectResponse(f"/g/{ctx.group.slug}/scores/{score_set.id}", status.HTTP_303_SEE_OTHER)


@router.get("/pieces/suggest", response_class=HTMLResponse)
def piece_suggestions(
    request: Request, ctx: WriteAccess, db: DbSession, title: str = ""
) -> HTMLResponse:
    """Returns the list of matching pieces for the title field.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param title: Title typed so far.
    :return: Rendered suggestion list.
    """
    return templates.TemplateResponse(
        request,
        "scores/_suggestions.html",
        {"ctx": ctx, "pieces": suggest_pieces(db, title, ctx.group.account_id)},
    )


@router.post("/profile/columns")
def set_score_columns(
    request: Request,
    ctx: MemberAccess,
    db: DbSession,
    columns: Annotated[list[str] | None, Form()] = None,
    reset: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Stores the fields the user wants in the score list, valid in all groups.

    Unknown keys are dropped. Ticking nothing is a choice (title only); the reset button goes
    back to the default.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request, only the user is changed. It needs a membership
        although the setting is the user's: the redirect leads to the own profile.
    :param db: Database session of the request.
    :param columns: Keys of the ticked fields.
    :param reset: Set by the reset button.
    :return: Redirect to the profile page.
    """
    store_score_columns(ctx.user, None if reset else columns or [])
    db.commit()
    flash(request, _("Spalten gespeichert."))
    return RedirectResponse(f"/g/{ctx.group.slug}/profile", status_code=status.HTTP_303_SEE_OTHER)


# --- Lineup ----------------------------------------------------------------------------------


def lineup_lines(score_set: ScoreSet) -> list[LineupInput]:
    """Reads the lineup of a score set as input lines.

    :param score_set: Score set with its lineup loaded.
    :return: The lines in the order of a score.
    """
    return [
        LineupInput(g.entry.instrument_id, g.entry.tuning, g.entry.parts)
        for g in lineup_gaps(score_set)
    ]


def save_lineup(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    score_set: ScoreSet,
    lines: list[LineupInput],
) -> Response:
    """Stores a lineup and answers with a redirect to the score set; errors become a message.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param score_set: Score set of the group.
    :param lines: The new lineup.
    :return: Redirect to the score set.
    """
    try:
        set_lineup(db, score_set, lines)
    except LineupError as error:
        db.rollback()
        # The dialog adds its line as the last one; a message about another line stands on top
        field = error.field.removeprefix(f"lines.{len(lines) - 1}.")
        flash(request, str(error), "danger", field=None if "." in field else field)
    else:
        flash(request, _("Besetzung gespeichert."))
    return lineup_redirect(ctx, score_set)


# Form value of the delete button for a line without tuning; an empty value would arrive as missing
NO_TUNING = "-"


def lineup_redirect(ctx: WriteAccess, score_set: ScoreSet) -> Response:
    """Answers a change of the lineup with the parts overview of the score set.

    :param ctx: Group context of the request.
    :param score_set: Score set of the group.
    :return: Redirect to the score set, all parts shown.
    """
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}?voices=all#parts-heading",
        status.HTTP_303_SEE_OTHER,
    )


@router.post("/scores/{score_set_id}/lineup")
def save_lineup_line(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    instrument_id: Annotated[uuid.UUID, Form()],
    tuning: Annotated[str | None, Form(max_length=MAX_TUNING_LENGTH)] = None,
    parts: Annotated[str, Form(max_length=1000)] = "",
    part_count: Annotated[int | None, Form(ge=1, le=99)] = None,
) -> Response:
    """Adds an instrument in a tuning to the lineup or changes its parts.

    An existing line of the same instrument and tuning is replaced, other tunings stay.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param instrument_id: The instrument.
    :param tuning: Its tuning, empty for none.
    :param parts: Part designations separated by commas ("1, 2, 3, Solo"); a plain number
        means that many numbered parts.
    :param part_count: Number of parts of older forms, used when ``parts`` is empty.
    :return: Redirect to the score set.
    """
    try:
        wanted_tuning = clean_tuning(tuning)
    except PartError as error:
        flash(request, str(error), "danger", field="tuning")
        return lineup_redirect(ctx, score_set)
    key = (wanted_tuning or "").lower()
    lock_lineup(db, score_set)
    lines = [
        line
        for line in lineup_lines(score_set)
        if not (line.instrument_id == instrument_id and (line.tuning or "").lower() == key)
    ]
    lines.append(LineupInput(instrument_id, wanted_tuning, parse_parts(parts, part_count)))
    return save_lineup(request, ctx, db, score_set, lines)


@router.post("/scores/{score_set_id}/lineup/from-files")
def lineup_from_existing_files(
    request: Request, ctx: WriteAccess, score_set: GroupScoreSet, db: DbSession
) -> Response:
    """Makes the parts the score set has now its lineup.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the score set.
    """
    lock_lineup(db, score_set)
    return save_lineup(request, ctx, db, score_set, lineup_from_files(score_set))


@router.post("/scores/{score_set_id}/lineup/{instrument_id}/delete")
def delete_lineup_line(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    instrument_id: uuid.UUID,
    tuning: Annotated[str | None, Form()] = None,
) -> Response:
    """Removes an instrument from the lineup; without any line the status is set by hand again.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param instrument_id: The instrument to remove.
    :param tuning: Only the line of this tuning, ``NO_TUNING`` for the line without tuning (an
        empty form value arrives as missing); without the field every line of the instrument goes.
    :return: Redirect to the score set.
    """
    wanted = None if tuning is None else "" if tuning == NO_TUNING else tuning.strip().lower()

    def removed(line: LineupInput) -> bool:
        """Tells whether a line is the one to remove.

        :param line: A line of the lineup.
        :return: ``True`` for the instrument in the wanted tuning, or in any without one.
        """
        if line.instrument_id != instrument_id:
            return False
        return wanted is None or (line.tuning or "").lower() == wanted

    lock_lineup(db, score_set)
    lines = [line for line in lineup_lines(score_set) if not removed(line)]
    return save_lineup(request, ctx, db, score_set, lines)
