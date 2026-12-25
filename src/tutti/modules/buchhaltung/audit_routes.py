# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the audit of the books below ``/g/{slug}/accounting/audit`` (#704).

One page lists the audits and the questions that wait for an answer, one shows what an audit found
in its period, one lists the entries with the marks. An entry is looked at on its own page
(``entry_routes.entry_page``), whose forms come back here. Everybody who reads the books sees an
audit. Working on it needs ``buchhaltung.pruefen`` and being one of its auditors, answering a
question ``buchhaltung.buchen``. The API does the same things (``audits_api.py``).
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.error_codes import is_outdated
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import AccountingAudit, AuditAdvice, AuditMarkState
from tutti.modules.buchhaltung import audit_receipts, audit_report, audit_texts, audit_view, audits
from tutti.modules.buchhaltung.access import (
    AUDIT,
    AccountingWriteAccess,
    AuditorAccess,
    account_scope,
    may_audit,
)
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.donation_receipt_routes import send_pdf
from tutti.modules.buchhaltung.entry_routes import (
    books_path,
    choice,
    load_entry,
    render,
    render_entry,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.reading import (
    read_amount,
    read_choice,
    read_day,
    read_id,
    read_number,
)
from tutti.modules.buchhaltung.years import list_years
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting/audit", tags=["accounting"])

Short = Annotated[str, Form(max_length=100)]
Text = Annotated[str, Form(max_length=10_000)]

# Entries the form for a sample starts with
SUGGESTED_SIZE = 20


def _path(ctx: GroupContext, accounting_audit_id: uuid.UUID | None = None, page: str = "") -> str:
    """Builds the path of a page of the audits.

    :param ctx: Group context.
    :param accounting_audit_id: The audit, ``None`` for the list.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/audit…``.
    """
    audit = f"/{accounting_audit_id}{page}" if accounting_audit_id else ""
    return books_path(ctx, f"/audit{audit}")


def _load(db: DbSession, ctx: GroupContext, accounting_audit_id: uuid.UUID) -> AccountingAudit:
    """Loads the audit of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param accounting_audit_id: Id from the path.
    :return: The audit.
    :raises HTTPException: 404 for an audit of another club.
    """
    try:
        return audits.find_audit(db, account_scope(ctx), accounting_audit_id)
    except UnknownObjectError as error:
        raise not_found() from error


def _is_auditor(ctx: GroupContext, row: AccountingAudit) -> bool:
    """Tells whether the user of a request works on an audit.

    :param ctx: Group context.
    :param row: The audit.
    :return: ``False`` for a closed one as well.
    """
    return row.closed_at is None and may_audit(ctx) and ctx.user.id in row.auditor_ids


@router.get("", response_class=HTMLResponse)
def audits_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Lists the audits, the questions that wait for an answer and the answers to look at.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the read permission of the module.
    :param db: Database session of the request.
    :return: The page.
    """
    account_id = account_scope(ctx)
    can_audit = ctx.can(AUDIT)
    # A year that has not begun has nothing to audit
    years = [year for year in list_years(db, account_id) if year.starts_on <= today()]
    finished = next((year for year in years if year.ends_on < today()), None)
    return render(
        request,
        ctx,
        "audits.html",
        audits=audits.list_audits(db, account_id),
        label_of=audits.label_of,
        questions=audit_view.waiting_marks(db, account_id, AuditMarkState.QUESTION),
        # Only for whoever asked: the auditors of that audit go on from here
        answers=audit_view.waiting_marks(db, account_id, AuditMarkState.ANSWERED, ctx.user.id)
        if may_audit(ctx)
        else [],
        notes_of=audits.notes_of,
        years=years,
        # As a rule the last year that is over
        suggested=finished or (years[0] if years else None),
        candidates=audits.candidates(db, ctx.group) if can_audit else [],
        can_audit=can_audit,
        advice=audit_texts.ADVICE,
    )


@router.post("", response_model=None)
def start_audit(
    request: Request,
    ctx: AuditorAccess,
    db: DbSession,
    fiscal_year_id: Short = "",
    starts_on: Short = "",
    ends_on: Short = "",
    first_auditor_id: Short = "",
    second_auditor_id: Short = "",
) -> RedirectResponse:
    """Starts an audit.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session of the request.
    :param fiscal_year_id: The fiscal year.
    :param starts_on: First day, empty for the start of the year.
    :param ends_on: Last day, empty for the end of the year or today.
    :param first_auditor_id: Who audits.
    :param second_auditor_id: The second person, may be empty.
    :return: Redirect to the audit, or back to the list with what is wrong.
    """
    started: list[AccountingAudit] = []

    def change() -> None:
        """Reads the form and starts the audit."""
        ids = [read_id(first_auditor_id, "first_auditor_id")]
        if second_auditor_id:
            ids.append(read_id(second_auditor_id, "second_auditor_id"))
        values = audits.AuditValues(
            fiscal_year_id=read_id(fiscal_year_id, "fiscal_year_id"),
            auditor_ids=ids,
            starts_on=read_day(starts_on, "starts_on") if starts_on else None,
            ends_on=read_day(ends_on, "ends_on") if ends_on else None,
        )
        started.append(audits.start_audit(db, ctx.group, ctx.user, values))

    answer = page_change(request, db, _path(ctx), change, _("Kassenprüfung angelegt."))
    if started:
        answer.headers["Location"] = _path(ctx, started[0].id)
    return answer


@router.get("/{accounting_audit_id}", response_class=HTMLResponse)
def audit_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> HTMLResponse:
    """Shows an audit: what stands out in its period, samples, questions and objections.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :return: The page; a closed audit shows its result, the figures are in the report.
    """
    row = _load(db, ctx, accounting_audit_id)
    is_open = row.closed_at is None
    check = audit_view.check_period(db, row) if is_open else None
    return render(
        request,
        ctx,
        "audit.html",
        audit=row,
        label=audits.label_of(row),
        path=_path(ctx, row.id),
        check=check,
        lines=audit_texts.check_lines(row, check) if check else [],
        figures=audit_view.mark_figures(db, row),
        talked=audit_view.talked_about(db, row),
        notes_of=audits.notes_of,
        sample_text=audit_texts.sample_text,
        advice_text=audit_texts.advice_text,
        advice=audit_texts.ADVICE,
        states=audit_texts.MARK_STATES,
        note_kinds=audit_texts.NOTE_KINDS,
        is_auditor=_is_auditor(ctx, row),
        can_delete=is_open and ctx.can(AUDIT) and audits.may_delete(db, row, ctx.user),
        orphaned=is_open and not audits.able_auditors(db, row),
        suggested_size=SUGGESTED_SIZE,
        max_sample=audits.MAX_SAMPLE,
        max_findings=audit_report.MAX_FINDINGS,
    )


@router.get("/{accounting_audit_id}/entries", response_class=HTMLResponse)
def audit_entries_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    show: Annotated[str, Query(max_length=40)] = "",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
) -> HTMLResponse:
    """Lists the entries of the period by number with what the auditors noted.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :param show: Which entries, all for anything unknown.
    :param page: Page from 1.
    :return: The page.
    """
    row = _load(db, ctx, accounting_audit_id)
    chosen = choice(audit_view.AuditShow, show)
    shown = chosen if isinstance(chosen, audit_view.AuditShow) else audit_view.AuditShow.ALL
    return render(
        request,
        ctx,
        "audit_entries.html",
        audit=row,
        label=audits.label_of(row),
        path=_path(ctx, row.id),
        result=audit_view.list_rows(db, row, shown, page),
        show=shown,
        shown=audit_texts.SHOWN,
        states=audit_texts.MARK_STATES,
        numbers_text=audit_texts.numbers_text,
        query=urlencode({"show": shown.value}),
    )


@router.get("/{accounting_audit_id}/report", response_class=Response)
def audit_report_file(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> Response:
    """Downloads the report of a closed audit, or a preview of an open one.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :return: The PDF, or a redirect to the audit when the file is missing or was changed.
    :raises HTTPException: 404 for an audit of another club, 429 above the rate limit ``export``.
    """
    row = _load(db, ctx, accounting_audit_id)
    enforce(request, "export", str(ctx.user.id))
    try:
        content = audit_report.report_pdf(db, request.app.state.settings, ctx.group, row)
    except AccountingError as error:
        flash(request, str(error), "danger", refused=False)
        return redirect_to(_path(ctx, row.id))
    return send_pdf(audit_report.file_name(row), content)


def receipts_answer(
    request: Request, ctx: GroupContext, db: DbSession, row: AccountingAudit
) -> StreamingResponse:
    """Sends the receipts of the period of an audit, for page and API.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param row: The audit.
    :return: The ZIP file, written while it is sent.
    :raises HTTPException: 429 above the rate limit ``books_check``.
    """
    # Reads every receipt of the period like the check of the files
    enforce(request, "books_check", str(ctx.user.id))
    name = f"belege-{row.starts_on.isoformat()}_{row.ends_on.isoformat()}.zip"
    lines = audit_receipts.list_receipts(db, row)
    # The session of a request lives until the last byte is sent; a slow download must not keep a
    # connection to the database busy
    db.commit()
    content = audit_receipts.stream_zip(
        file_store(request.app.state.settings),
        lines,
        audit_receipts.list_header(),
        _("Die Datei fehlt."),
    )
    return StreamingResponse(
        content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{accounting_audit_id}/receipts", response_class=StreamingResponse)
def audit_receipts_file(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> StreamingResponse:
    """Downloads all receipts of the period as a ZIP file.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :return: The file.
    :raises HTTPException: 404 for an audit of another club, 429 above the rate limit.
    """
    return receipts_answer(request, ctx, db, _load(db, ctx, accounting_audit_id))


@router.post("/{accounting_audit_id}/samples", response_model=None)
def draw_sample(
    request: Request,
    ctx: AuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    kind: Short = "",
    size: Short = "",
    min_amount: Short = "",
) -> RedirectResponse:
    """Draws a sample.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :param kind: ``amount`` for all entries from an amount on, else random ones.
    :param size: Number of random entries.
    :param min_amount: The amount.
    :return: Redirect to the audit with a toast.
    """

    def change() -> None:
        """Reads the form and draws."""
        if kind == "amount":
            values = {"min_amount": read_amount(min_amount, "min_amount")}
        else:
            values = {"size": read_number(size, "size")}
        audits.draw_sample(db, account_scope(ctx), accounting_audit_id, ctx.user, **values)

    return page_change(
        request, db, _path(ctx, accounting_audit_id), change, _("Stichprobe gezogen.")
    )


@router.post("/{accounting_audit_id}/entries/{accounting_entry_id}/mark", response_model=None)
def mark_entry(
    request: Request,
    ctx: AuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    accounting_entry_id: uuid.UUID,
    state: Short = "",
    text: Text = "",
    version: Short = "",
    entry_digest: Short = "",
) -> HTMLResponse | RedirectResponse:
    """Notes what an auditor thinks of an entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :param accounting_entry_id: The entry.
    :param state: ``checked``, ``question``, ``finding`` or ``open``.
    :param text: Question, objection or remark.
    :param version: Number of notes the page showed.
    :param entry_digest: Checksum of the entry the page showed.
    :return: Redirect to the next drawn entry nobody has looked at, to the audit when all are done;
        back to the entry when the mark was taken back. The page of the entry when it was refused.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    target = f"/entries/{entry.id}"
    message = {
        AuditMarkState.CHECKED: _("Als geprüft vermerkt."),
        AuditMarkState.QUESTION: _("Rückfrage gestellt."),
        AuditMarkState.FINDING: _("Beanstandung vermerkt."),
    }

    with refusal_of(db) as refused:
        chosen = read_choice(AuditMarkState, state, "state")
        audits.mark_entry(
            db,
            account_scope(ctx),
            accounting_audit_id,
            entry.id,
            ctx.user,
            chosen,
            text,
            read_number(version, "version") if version else None,
            seen_digest=entry_digest or None,
        )
        if chosen != AuditMarkState.OPEN:
            row = audits.find_audit(db, account_scope(ctx), accounting_audit_id)
            following = audit_view.next_to_check(db, row, entry)
            target = f"/entries/{following.id}" if following else f"/audit/{accounting_audit_id}"
    if refused:
        seen = {"version": version, "entry_digest": entry_digest}
        return _refused_note(request, ctx, db, accounting_entry_id, refused[0], text, seen)
    flash(request, message.get(chosen, _("Vermerk zurückgenommen.")))
    return redirect_to(books_path(ctx, target))


def _refused_note(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    entry_id: uuid.UUID,
    error: AccountingError,
    text: str,
    seen: dict[str, str],
) -> HTMLResponse | RedirectResponse:
    """Answers a refused note or answer without losing what was typed (#1307).

    Both forms stand on the page of the entry and not in a dialog, so no browser code brings the
    text back. The page shows the notes of now. What is sent from it is added to them once the
    message has said that they are new; after any other refusal the form still names what the page
    showed before, so a change nobody was told about is refused as well.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session, rolled back.
    :param entry_id: The entry.
    :param error: Why it was refused.
    :param text: What was typed.
    :param seen: What the form named as the state it was made on.
    :return: The page of the entry with the text; without one a redirect to it with a toast.
    """
    if not text.strip():
        flash(request, str(error), "danger", refused=False)
        return redirect_to(books_path(ctx, f"/entries/{entry_id}"))
    kept = None if is_outdated(error) else seen
    return render_entry(request, ctx, db, load_entry(db, ctx, entry_id), error, text, kept)


@router.post("/{accounting_audit_id}/entries/{accounting_entry_id}/answer", response_model=None)
def answer_question(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    accounting_entry_id: uuid.UUID,
    text: Text = "",
    version: Short = "",
) -> HTMLResponse | RedirectResponse:
    """Answers a question of the auditors.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :param accounting_entry_id: The entry.
    :param text: The answer.
    :param version: Number of notes the page showed.
    :return: Redirect to the entry with a toast, or its page with the text when it was refused.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    with refusal_of(db) as refused:
        audits.answer_question(
            db,
            account_scope(ctx),
            accounting_audit_id,
            entry.id,
            ctx.user,
            text,
            read_number(version, "version") if version else None,
        )
    if refused:
        seen = {"version": version}
        return _refused_note(request, ctx, db, accounting_entry_id, refused[0], text, seen)
    flash(request, _("Antwort gespeichert."))
    return redirect_to(books_path(ctx, f"/entries/{accounting_entry_id}"))


@router.post("/{accounting_audit_id}/close", response_model=None)
def close_audit(
    request: Request,
    ctx: AuditorAccess,
    db: DbSession,
    accounting_audit_id: uuid.UUID,
    advice: Short = "",
    findings: Text = "",
    version: Short = "",
) -> RedirectResponse:
    """Closes an audit with its report.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :param advice: ``discharge`` or ``no_discharge``.
    :param findings: What the auditors write themselves.
    :param version: Number of notes in the whole audit the page showed.
    :return: Redirect to the audit with a toast.
    """

    def change() -> None:
        """Reads the form and closes the audit."""
        chosen = read_choice(AuditAdvice, advice, "advice")
        settings = request.app.state.settings
        try:
            audit_report.close_audit(
                db,
                settings,
                ctx.group,
                accounting_audit_id,
                ctx.user,
                chosen,
                findings,
                read_number(version, "version") if version else None,
            )
        except QuotaExceededError as error:
            raise AccountingError(error.message, 409) from error

    return page_change(
        request,
        db,
        _path(ctx, accounting_audit_id),
        change,
        _("Kassenprüfung abgeschlossen, der Bericht ist fertig."),
        keep_text=True,
    )


@router.post("/{accounting_audit_id}/delete", response_model=None)
def delete_audit(
    request: Request, ctx: AuditorAccess, db: DbSession, accounting_audit_id: uuid.UUID
) -> RedirectResponse:
    """Deletes an open audit with its marks.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.pruefen``.
    :param db: Database session of the request.
    :param accounting_audit_id: The audit.
    :return: Redirect to the list, or back to the audit when it was refused.
    """
    gone: list[bool] = []

    def change() -> None:
        """Deletes the audit."""
        audits.delete_audit(db, account_scope(ctx), accounting_audit_id, ctx.user)
        gone.append(True)

    answer = page_change(
        request, db, _path(ctx, accounting_audit_id), change, _("Kassenprüfung gelöscht.")
    )
    if gone:
        answer.headers["Location"] = _path(ctx)
    return answer
