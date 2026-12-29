# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the fee runs of the card index (#720).

``/g/{slug}/register/fee-runs`` lists the runs and prepares a new one. The page of a draft shows
what it would charge and collect: the direct debits, what stays open and why, who was taken out and
which fees are left out. Closing it sends the fingerprint of the preview along, so nothing else
is collected than what was shown. The page of a closed run has the file for the bank and the
direct debits, each of which can be written down as returned.

All of it needs ``mitglieder.beitraege``. No page shows an IBAN, not even masked; only the file
holds them, and getting it is logged (``bank_log.py``). A refused entry goes back with a red
toast and reopens its dialog (``modal-retry.js``).
"""

import uuid
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.access import GroupAccess
from tutti.accounting_sources.service import state_of
from tutti.bank_days import next_bank_day
from tutti.clock import to_local, today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _, _l
from tutti.models import DebitSequence, FeeRunStatus, RegisterFeeRun
from tutti.modules.mitglieder import fee_charges, fee_runs, fees
from tutti.modules.mitglieder.access import SETUP, RegisterFeesAccess, account_scope
from tutti.modules.mitglieder.fee_accounting import FEE_RUN_KIND
from tutti.modules.mitglieder.fee_entities import shown_names
from tutti.modules.mitglieder.fee_periods import period_label
from tutti.modules.mitglieder.fee_preview import (
    MAX_DAYS_AHEAD,
    NOTICE_DAYS,
    Caution,
    Preview,
    Problem,
    Skipped,
    build,
    earliest_collection,
)
from tutti.modules.mitglieder.fee_routes import METHOD_LABELS, form_day, refuse
from tutti.modules.mitglieder.fee_runs_api import send_file
from tutti.modules.mitglieder.fees import RegisterFeeError
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/fee-runs", tags=["register"])

PER_PAGE = 25
STATUS_LABELS = {
    FeeRunStatus.DRAFT: _l("Entwurf"),
    FeeRunStatus.CLOSED: _l("abgeschlossen"),
    FeeRunStatus.CANCELLED: _l("zurückgenommen"),
}
STATUS_BADGES = {
    FeeRunStatus.DRAFT: "warn",
    FeeRunStatus.CLOSED: "ok",
    FeeRunStatus.CANCELLED: "muted",
}
SEQUENCE_LABELS = {
    DebitSequence.FIRST: _l("Erstlastschrift"),
    DebitSequence.RECURRING: _l("Folgelastschrift"),
}
PROBLEM_LABELS = {
    Problem.NO_IBAN: _l("IBAN fehlt"),
    Problem.IBAN_ABROAD: _l("Konto außerhalb des Europäischen Wirtschaftsraums"),
    Problem.NO_MANDATE: _l("Mandat fehlt"),
    Problem.MANDATE_EXPIRED: _l("Mandat verfallen"),
    Problem.IBAN_CHANGED: _l("IBAN geändert, neues Mandat nötig"),
    Problem.PAYER_DECEASED: _l("verstorben"),
    Problem.NO_DIRECT_DEBIT: _l("zahlt nicht mehr per Lastschrift"),
}
SKIPPED_LABELS = {
    Skipped.LEFT: _l("am Fälligkeitstag nicht mehr Mitglied"),
}


def runs_path(ctx: GroupAccess) -> str:
    """Builds the path of the list of runs.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/fee-runs``.
    """
    return f"/g/{ctx.group.slug}/register/fee-runs"


def run_fields(
    title: str, due_from: str, due_to: str, collect_on: str, kind_ids: list[uuid.UUID]
) -> fee_runs.RunFields:
    """Reads the form of a run.

    :param title: Name.
    :param due_from: First due day, empty for 1 January.
    :param due_to: Last due day.
    :param collect_on: Day of the debit.
    :param kind_ids: Fee kinds.
    :return: The fields.
    :raises RegisterFeeError: 422 for something that is no day.
    """
    return fee_runs.RunFields(
        title=title,
        due_from=form_day(due_from, "due_from") if due_from.strip() else None,
        due_to=form_day(due_to, "due_to"),
        collect_on=form_day(collect_on, "collect_on"),
        kind_ids=kind_ids,
    )


def _form_context(ctx: GroupAccess, db: DbSession, run: RegisterFeeRun | None) -> dict:
    """Builds the values of the dialog for a run.

    A new run takes in what falls due until the day it collects, and that day leaves the time to
    tell the members before.

    :param ctx: Group context.
    :param db: Database session.
    :param run: The draft, ``None`` for a new one.
    :return: Values for ``run_fields`` in ``_fee_run_macros.html``.
    """
    collect_on = next_bank_day(today() + timedelta(days=NOTICE_DAYS))
    chosen = {kind.id for kind in fee_runs.run_kinds(db, [run.id])[run.id]} if run else None
    names = shown_names(db, account_scope(ctx))
    order = list(names)
    # A run collects for one legal entity, so their kinds stand together, those of the club first
    kinds = sorted(
        (
            kind
            for kind in fees.list_kinds(db, account_scope(ctx))
            if not kind.archived or (chosen and kind.id in chosen)
        ),
        key=lambda kind: order.index(kind.books_id) if order else 0,
    )
    return {
        "kinds": kinds,
        "chosen": {kind.id for kind in kinds if kind.books_id == kinds[0].books_id}
        if chosen is None
        else chosen,
        "entity_names": names,
        "values": {
            "title": run.title if run else _("Beiträge {year}").format(year=collect_on.year),
            "due_from": run.due_from if run else date(collect_on.year, 1, 1),
            "due_to": run.due_to if run else collect_on,
            "collect_on": run.collect_on if run else collect_on,
        },
        "earliest": earliest_collection(),
        "latest": today() + timedelta(days=MAX_DAYS_AHEAD),
        "notice_days": NOTICE_DAYS,
        "title_length": fee_runs.MAX_TITLE,
    }


@router.get("", response_class=HTMLResponse)
def runs_page(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the fee runs of the club.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param page: Page of the list.
    :return: The page.
    """
    rows, total = fee_runs.list_runs(db, account_scope(ctx), PER_PAGE, (page - 1) * PER_PAGE)
    return templates.TemplateResponse(
        request,
        "mitglieder/fee_runs.html",
        {
            "ctx": ctx,
            "runs": rows,
            "page": page,
            "pages": max(1, -(-total // PER_PAGE)),
            "path": runs_path(ctx),
            "status_labels": STATUS_LABELS,
            "status_badges": STATUS_BADGES,
            "can_setup": ctx.can(SETUP),
            **_form_context(ctx, db, None),
        },
    )


@router.post("", response_model=None)
def create_run_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    title: Annotated[str, Form(max_length=300)] = "",
    due_from: Annotated[str, Form(max_length=20)] = "",
    due_to: Annotated[str, Form(max_length=20)] = "",
    collect_on: Annotated[str, Form(max_length=20)] = "",
    fee_kind_id: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> RedirectResponse:
    """Prepares a run.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param title: Name.
    :param due_from: First due day.
    :param due_to: Last due day.
    :param collect_on: Day of the debit.
    :param fee_kind_id: The ticked fee kinds.
    :return: Redirect to the draft, or back with a toast.
    """
    try:
        run = fee_runs.create_run(
            db, ctx, run_fields(title, due_from, due_to, collect_on, fee_kind_id or [])
        )
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, runs_path(ctx))
    db.commit()
    return redirect_to(f"{runs_path(ctx)}/{run.id}")


def _draft_context(ctx: GroupAccess, db: DbSession, run: RegisterFeeRun, preview: Preview) -> dict:
    """Builds the values of the page of a draft.

    :param ctx: Group context.
    :param db: Database session.
    :param run: The draft.
    :param preview: What it would do now.
    :return: The positions in their sections and the reasons against closing it.
    """
    included = [each for each in preview.positions if not each.excluded]
    return {
        "preview": preview,
        "debited": [each for each in included if each.debited],
        "undebited": [each for each in included if not each.debited],
        "excluded": [each for each in preview.positions if each.excluded],
        "creditor_changed": Caution.CREDITOR_ID_CHANGED in preview.warnings,
        "blockers": [fee_runs.blocker_text(each) for each in preview.blockers],
        "sequence_labels": SEQUENCE_LABELS,
        "problem_labels": PROBLEM_LABELS,
        "skipped_labels": SKIPPED_LABELS,
        "skipped_reasons": {each.reason.value for each in preview.skipped},
        "method_labels": METHOD_LABELS,
        "short_notice": run.collect_on < today() + timedelta(days=NOTICE_DAYS),
        **_form_context(ctx, db, run),
    }


def _load(ctx: GroupAccess, db: DbSession, run_id: uuid.UUID) -> RegisterFeeRun:
    """Loads a run of the club for a page.

    :param ctx: Group context.
    :param db: Database session.
    :param run_id: Id from the path.
    :return: The run.
    :raises RegisterFeeError: 404 for one of another club.
    """
    return fee_runs.find_run(db, account_scope(ctx), run_id)


@router.get("/{fee_run_id}", response_model=None)
def run_page(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> HTMLResponse | RedirectResponse:
    """Shows a run: the preview of a draft, the direct debits of a closed one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :return: The page.
    """
    try:
        run = _load(ctx, db, fee_run_id)
    except RegisterFeeError as error:
        return refuse(request, error, runs_path(ctx))
    values = {
        "ctx": ctx,
        "run": run,
        "path": f"{runs_path(ctx)}/{run.id}",
        "runs_url": runs_path(ctx),
        "charges_url": f"/g/{ctx.group.slug}/register/fee-charges",
        "people_url": f"/g/{ctx.group.slug}/register/people",
        "status_labels": STATUS_LABELS,
        "status_badges": STATUS_BADGES,
        "period_label": period_label,
        "can_setup": ctx.can(SETUP),
        "entity_names": shown_names(db, run.account_id),
    }
    if run.status == FeeRunStatus.DRAFT:
        preview = build(db, request.app.state.settings, run)
        values |= _draft_context(ctx, db, run, preview)
        return templates.TemplateResponse(request, "mitglieder/fee_run_draft.html", values)
    values |= {
        "kinds": fee_runs.run_kinds(db, [run.id])[run.id],
        "debits": fee_runs.run_debits(db, run),
        "has_file": bool(fee_runs.runs_with_file(db, [run.id])),
        "sequence_labels": SEQUENCE_LABELS,
        "accounting": state_of(db, ctx, FEE_RUN_KIND, run.id),
        "today": today(),
        "closed_on": to_local(run.closed_at).date() if run.closed_at else run.collect_on,
        "collection_due": fee_runs.collection_due(run),
        "collection_ahead": fee_charges.collection_ahead(run),
    }
    return templates.TemplateResponse(request, "mitglieder/fee_run.html", values)


@router.post("/{fee_run_id}", response_model=None)
def update_run_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    title: Annotated[str, Form(max_length=300)] = "",
    due_from: Annotated[str, Form(max_length=20)] = "",
    due_to: Annotated[str, Form(max_length=20)] = "",
    collect_on: Annotated[str, Form(max_length=20)] = "",
    fee_kind_id: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> RedirectResponse:
    """Changes a draft.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :param title: Name.
    :param due_from: First due day.
    :param due_to: Last due day.
    :param collect_on: Day of the debit.
    :param fee_kind_id: The ticked fee kinds.
    :return: Redirect to the run with a toast.
    """
    target = f"{runs_path(ctx)}/{fee_run_id}"
    try:
        fields = run_fields(title, due_from, due_to, collect_on, fee_kind_id or [])
        fee_runs.update_run(db, account_scope(ctx), fee_run_id, fields)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/{fee_run_id}/delete", response_model=None)
def delete_run_route(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a draft.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :return: Redirect to the list with a toast.
    """
    try:
        fee_runs.delete_run(db, account_scope(ctx), fee_run_id)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, f"{runs_path(ctx)}/{fee_run_id}")
    db.commit()
    flash(request, _("Entwurf gelöscht."))
    return redirect_to(runs_path(ctx))


@router.post("/{fee_run_id}/exclusions/{person_id}", response_model=None)
def exclude_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    person_id: uuid.UUID,
    excluded: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Takes a payer out of a draft or back into it.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :param person_id: The payer.
    :param excluded: Set to take them out.
    :return: Redirect to the payer on the page of the run.
    """
    target = f"{runs_path(ctx)}/{fee_run_id}"
    try:
        fee_runs.set_excluded(db, account_scope(ctx), fee_run_id, person_id, bool(excluded))
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    return redirect_to(f"{target}#payer-{person_id}")


@router.post("/{fee_run_id}/close", response_model=None)
def close_run_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    fingerprint: Annotated[str, Form(max_length=64)] = "",
    confirm_creditor_id: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Closes a run for good.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :param fingerprint: The preview on the page.
    :param confirm_creditor_id: Set when the mandates hold for the new creditor as well.
    :return: Redirect to the run with a toast.
    """
    target = f"{runs_path(ctx)}/{fee_run_id}"
    try:
        run = fee_runs.close_run(
            db,
            request.app.state.settings,
            ctx,
            fee_run_id,
            fingerprint,
            confirm_creditor_id=bool(confirm_creditor_id),
        )
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        _("Beitragslauf abgeschlossen. Lade die Datei jetzt im Onlinebanking hoch.")
        if run.debit_count
        else _("Beitragslauf abgeschlossen."),
    )
    return redirect_to(target)


@router.post("/{fee_run_id}/cancel", response_model=None)
def cancel_run_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    confirm_not_collected: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Takes back a run whose file the bank did not carry out.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :param confirm_not_collected: Set when the bank collected nothing.
    :return: Redirect to the run with a toast.
    """
    target = f"{runs_path(ctx)}/{fee_run_id}"
    try:
        fee_runs.cancel_run(db, ctx, fee_run_id, confirm_not_collected=bool(confirm_not_collected))
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Beitragslauf zurückgenommen."))
    return redirect_to(target)


@router.get("/{fee_run_id}/file", response_model=None)
def run_file_route(
    request: Request, ctx: RegisterFeesAccess, db: DbSession, fee_run_id: uuid.UUID
) -> Response:
    """Sends the file for the bank and logs the look at the bank data.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :return: The download, or back to the run with a toast.
    """
    try:
        name, content = fee_runs.run_file(db, request.app.state.settings, ctx, fee_run_id)
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, f"{runs_path(ctx)}/{fee_run_id}")
    db.commit()
    return send_file(name, content)


@router.post("/{fee_run_id}/debits/{fee_debit_id}/return", response_model=None)
def return_debit_route(
    request: Request,
    ctx: RegisterFeesAccess,
    db: DbSession,
    fee_run_id: uuid.UUID,
    fee_debit_id: uuid.UUID,
    returned_on: Annotated[str, Form(max_length=20)] = "",
    reason: Annotated[str, Form(max_length=1000)] = "",
    fee: Annotated[str, Form(max_length=20)] = "",
    charge_fee: Annotated[str, Form(max_length=4)] = "",
    collect_again: Annotated[str, Form(max_length=4)] = "",
    confirm_refused: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Writes down that the bank gave a direct debit back.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session of the request.
    :param fee_run_id: Id of the run.
    :param fee_debit_id: Id of the debit.
    :param returned_on: Day it came back.
    :param reason: What the bank says.
    :param fee: What the bank charged, may be empty.
    :param charge_fee: Set when the payer owes that fee.
    :param collect_again: Set when the next run tries again.
    :param confirm_refused: Set when the bank refused it before the day of the debit.
    :return: Redirect to the run with a toast.
    """
    target = f"{runs_path(ctx)}/{fee_run_id}"
    try:
        fee_charges.return_debit(
            db,
            ctx,
            _load(ctx, db, fee_run_id),
            fee_debit_id,
            fee_charges.ReturnedDebit(
                returned_on=form_day(returned_on, "returned_on"),
                reason=reason,
                fee=fees.parse_amount(fee, "fee") if fee.strip() else None,
                charge_fee=bool(charge_fee),
                collect_again=bool(collect_again),
                confirm_refused=bool(confirm_refused),
            ),
        )
    except RegisterFeeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Rücklastschrift eingetragen."))
    return redirect_to(f"{target}#debit-{fee_debit_id}")
