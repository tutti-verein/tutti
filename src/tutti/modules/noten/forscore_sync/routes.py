# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the comparison with forScore below ``/g/{slug}/admin/forscore`` (#391).

Step 1 uploads a backup (``.4sb``) or a setlist (``.4ss``), the page then shows the choice of
library and setlists with the report of the dry run. Changing the choice or a decision checks
again, confirming writes. The file is never stored: the source travels compressed in a hidden
field and is checked again at every step, like the table of the stock import. Another hidden field
says which values the page compared: one somebody changed before the confirmation stays (#1304).

Starlette reads at most 1000 form fields (the CSRF check reads the form first, with its defaults),
so only works that need a decision get a choice, as many as fit into ``FORM_FIELDS`` with the
setlist boxes and the "take" boxes of their differing fields; the others keep the defaults.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import FormData

from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm, errors_at
from tutti.i18n import N_, _, ngettext
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.forscore_sync.service import (
    Decision,
    Report,
    Selection,
    analyze,
    apply_sync,
    check_selection,
    default_selection,
    offered_setlists,
)
from tutti.modules.noten.forscore_sync.source import (
    Source,
    SyncFileError,
    decode_seen,
    encode_seen,
    read_source,
)
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, read_upload
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/forscore")

# Fields the review form may send: Starlette's limit of 1000 less the fixed fields (CSRF, source,
# library, prefer_forscore) with room to spare
FORM_FIELDS = 950
# Setlist indexes have at most this many digits (MAX_SETLISTS is 500)
MAX_INDEX_DIGITS = 4
# Works the message about changed values names, and characters of each title: the toast travels in
# the session cookie
MAX_NAMED = 5
MAX_NAMED_LENGTH = 80
# Value of the choice for "this work is none of the score sets"
NO_MATCH = "none"

NOTHING_TO_APPLY = N_("Es gibt nichts zu übernehmen. Wähle Setlists oder ordne Werke zu.")


def base_path(ctx: WriteAccess) -> str:
    """Builds the path of the pages.

    :param ctx: Group context.
    :return: ``/g/<slug>/admin/forscore``.
    """
    return f"/g/{ctx.group.slug}/admin/forscore"


def needs_choice(report: Report) -> list[str]:
    """Lists the works a user may want to decide: uncertain ones, then those with changes.

    :param report: The report.
    :return: Their keys in this order.
    """
    keys = [w.key for w in report.works if w.status == "uncertain"]
    keys += [w.key for w in report.works if w.status == "matched" and (w.changes or w.same_as)]
    return keys


def choice_keys(report: Report, setlists: int) -> set[str]:
    """Picks the works that get a choice on the page, as many as the form can send.

    Each costs its select and one box per differing field; the setlist boxes come first.

    :param report: The report.
    :param setlists: Number of setlist boxes on the page.
    :return: Their keys.
    """
    works = {work.key: work for work in report.works}
    budget = FORM_FIELDS - setlists
    chosen: set[str] = set()
    for key in needs_choice(report):
        cost = 1 + len(works[key].conflicts)
        if cost > budget:
            break
        budget -= cost
        chosen.add(key)
    return chosen


def render_upload(request: Request, ctx: WriteAccess, error: str | None = None) -> HTMLResponse:
    """Renders the upload form.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param error: Message about the last upload.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "forscore_sync/upload.html",
        {"ctx": ctx, "error": error, "base": base_path(ctx)},
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def render_review(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    source: Source,
    selection: Selection,
    decisions: dict[str, Decision] | None = None,
    prefer_forscore: bool = False,
    error: str | None = None,
) -> HTMLResponse:
    """Renders the choice of library and setlists with the report of the dry run.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param db: Database session of the request.
    :param source: The forScore file.
    :param selection: Library and setlists.
    :param decisions: Choices per work.
    :param prefer_forscore: Take forScore's value for every differing field.
    :param error: Message, e.g. when there is nothing to apply.
    :return: The page.
    """
    try:
        packed = source.encode()
    except SyncFileError as problem:
        return render_upload(request, ctx, str(problem))
    report, seen = None, ""
    try:
        report = analyze(db, ctx.group, source, selection, decisions, prefer_forscore)
        seen = encode_seen(report.seen)
    except SyncFileError as problem:
        report, error = None, str(problem)
    offered = [(i, source.setlists[i]) for i in offered_setlists(source, selection.library)]
    choices = choice_keys(report, len(offered)) if report else set()
    return templates.TemplateResponse(
        request,
        "forscore_sync/review.html",
        {
            "ctx": ctx,
            "base": base_path(ctx),
            "source": source,
            "packed": packed,
            "seen": seen,
            "libraries": [(name, source.library_size(name)) for name in source.libraries],
            "offered": offered,
            "selection": selection,
            "report": report,
            "choices": choices,
            # Works that would need a decision but got no choice, they keep the defaults
            "unchosen": len(needs_choice(report)) - len(choices) if report else 0,
            "prefer_forscore": prefer_forscore,
            "no_match": NO_MATCH,
            "errors": errors_at(error),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def upload_form(request: Request, ctx: WriteAccess) -> HTMLResponse:
    """Shows the upload form.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :return: The page.
    """
    return render_upload(request, ctx)


@router.post("", response_class=HTMLResponse)
def upload_file(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> HTMLResponse:
    """Reads the uploaded file and shows the choice with the report.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param db: Database session of the request.
    :param file: ``.4sb`` or ``.4ss``.
    :return: The review page, or the upload form with an error.
    :raises HTTPException: 429 when the user used up the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    limit = request.app.state.settings.max_upload_mb * 1024 * 1024
    try:
        source = read_source(file.filename or "", read_upload(request, file), limit)
    except (ImportFileError, SyncFileError) as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, db, source, default_selection(source, ctx.group.name))


def selection_from_form(form: FormData, source: Source) -> Selection:
    """Reads library and setlists of the review form, ignoring what does not fit.

    :param form: Submitted form.
    :param source: The forScore file.
    :return: The selection; a library the file lacks counts as all PDFs.
    """
    library = str(form.get("library") or "") or None
    if library not in source.libraries:
        library = None
    offered = set(offered_setlists(source, library))
    chosen = {
        int(value)
        for value in form.getlist("setlist")
        if isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= MAX_INDEX_DIGITS
    }
    return Selection(library, tuple(sorted(chosen & offered)))


def decisions_from_form(form: FormData) -> dict[str, Decision]:
    """Reads the choice and the taken fields per work.

    :param form: Submitted form with ``match_<key>`` and ``take_<key>``.
    :return: Decisions by work key; a work without ``match_<key>`` keeps the default hit.
    :raises SyncFileError: When a choice is no score set id.
    """
    decisions: dict[str, Decision] = {}
    for name, value in form.multi_items():
        if not isinstance(value, str) or not name.startswith("match_"):
            continue
        key = name.removeprefix("match_")
        take = frozenset(str(v) for v in form.getlist(f"take_{key}"))
        if value == NO_MATCH:
            decisions[key] = Decision(chosen=True, score_set_id=None, take=take)
            continue
        try:
            decisions[key] = Decision(chosen=True, score_set_id=uuid.UUID(value), take=take)
        except ValueError as error:
            raise SyncFileError(_("Die Zuordnung ist nicht lesbar."), name) from error
    return decisions


def read_step(form: FormData) -> tuple[Source, Selection, dict[str, Decision], bool]:
    """Reads what the review page sends on to the next step.

    :param form: The review form.
    :return: Source, selection, decisions and whether to take every forScore value.
    :raises SyncFileError: When the hidden source or a choice is broken.
    """
    source = Source.decode(str(form.get("source") or ""))
    return (
        source,
        selection_from_form(form, source),
        decisions_from_form(form),
        form.get("prefer_forscore") == "1",
    )


@router.post("/check", response_class=HTMLResponse)
def check(request: Request, ctx: WriteAccess, db: DbSession, form: SubmittedForm) -> HTMLResponse:
    """Checks again with the choice and decisions of the review page.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param db: Database session of the request.
    :param form: The review form.
    :return: The review page with the new report.
    :raises HTTPException: 429 when the user used up the limit ``upload``.
    """
    # Unpacking and comparing again costs as much as an upload
    enforce(request, "upload", str(ctx.user.id))
    try:
        source, selection, decisions, prefer = read_step(form)
    except SyncFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, db, source, selection, decisions, prefer)


@router.post("/confirm", response_model=None)
def confirm(request: Request, ctx: WriteAccess, db: DbSession, form: SubmittedForm) -> Response:
    """Writes the values and creates the draft setlists, in one transaction.

    :param request: Current request.
    :param ctx: Group context, ``noten.schreiben``.
    :param db: Database session of the request.
    :param form: The review form.
    :return: Redirect to the setlists or score sets, or the review page with an error.
    :raises HTTPException: 429 when the user used up the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        source, selection, decisions, prefer = read_step(form)
        selection = check_selection(source, selection)
        # A page from before the field existed sends none; an empty one is broken
        seen = decode_seen(str(form["seen"])) if "seen" in form else None
        report = analyze(
            db, ctx.group, source, selection, decisions, prefer, for_writing=True, seen=seen
        )
    except SyncFileError as error:
        return render_upload(request, ctx, str(error))
    kept = changed_message(report)
    if not report.has_effect:
        problem = kept or _(NOTHING_TO_APPLY)
        return render_review(request, ctx, db, source, selection, decisions, prefer, problem)
    result = apply_sync(db, ctx.group, report)
    db.commit()
    flash(request, result_message(result.fields, result.pieces, len(result.setlists)))
    if kept:
        flash(request, kept, "warning")
    target = "setlists" if result.setlists else "scores"
    return RedirectResponse(f"/g/{ctx.group.slug}/{target}", status.HTTP_303_SEE_OTHER)


def changed_message(report: Report) -> str:
    """Names the values that stayed because somebody changed them after the review.

    :param report: The report of the confirmation.
    :return: Text with the pieces and their fields, empty when there are none.
    """
    fields: dict[str, list[str]] = {}
    for work, change in report.changed_since:
        fields.setdefault(work.title[:MAX_NAMED_LENGTH], []).append(change.label)
    if not fields:
        return ""
    named = [f"{title} ({', '.join(labels)})" for title, labels in fields.items()]
    pieces = "; ".join(named[:MAX_NAMED])
    more = len(named) - MAX_NAMED
    if more > 0:
        others = ngettext("%(num)s weiteres Stück", "%(num)s weitere Stücke", more) % {"num": more}
        pieces = f"{pieces}; {others}"
    return _("Seit der Prüfung hat jemand Werte geändert, sie bleiben stehen: {pieces}.").format(
        pieces=pieces
    )


def result_message(fields: int, pieces: int, setlists: int) -> str:
    """Says what confirming wrote.

    :param fields: Values written.
    :param pieces: Pieces that got values.
    :param setlists: Draft setlists created.
    :return: German text for the toast.
    """
    parts: list[str] = []
    if fields:
        parts.append(
            _("{fields} Angaben in {pieces} Stücken ergänzt").format(fields=fields, pieces=pieces)
        )
    if setlists:
        parts.append(_("{setlists} Setlist(s) als Entwurf angelegt").format(setlists=setlists))
    return ", ".join(parts) + "."
