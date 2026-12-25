# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes that change the histories of a person and the bulk action of the list (#712).

The master sheet shows status, areas, functions and instruments as tables; their dialogs post to
the routes below, all only with ``mitglieder.bearbeiten`` (``RegisterWriteAccess``): add a period,
switch to a new value ("Wechsel"), change a period, delete one, and, from the list, give many
people a status or an area or end it. The rules live in ``periods.py``; here the form is read, the
service called and the answer turned into a redirect with a toast. A refused entry comes back as a
red toast at its field and opens the dialog again (``modal-retry.js``); an overlap of two periods
of the same value is saved and shown as a warning. A person or period of another club answers 404
like an unknown one.
"""

import uuid
from collections import Counter
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import read_optional_day
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.modules.mitglieder import periods as service
from tutti.modules.mitglieder.access import FEES, RegisterWriteAccess
from tutti.modules.mitglieder.fees import EndedFee
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.people_routes import refuse, writable_person

router = APIRouter(prefix="/g/{slug}/register", tags=["register"])

# Skipped people named in a toast, grouped by reason; the cookie that carries it is small
MAX_REASONS = 4


def parse_day(raw: str, field: str) -> date | None:
    """Reads a date field of a dialog.

    :param raw: Text of the field.
    :param field: Name of the field, for the refusal.
    :return: The day, ``None`` for an empty field.
    :raises RegisterPersonError: 422 for text that is no ISO date.
    """
    return read_optional_day(
        raw, RegisterPersonError(_("Bitte ein gültiges Datum eingeben."), 422, field=field)
    )


def parse_ref(raw: str, field: str) -> uuid.UUID | None:
    """Reads the id of a value or instrument select.

    :param raw: Text of the field.
    :param field: Name of the field, for the refusal.
    :return: The id, ``None`` for an empty field (the service refuses it with its own text).
    :raises RegisterPersonError: 404 for text that is no id.
    """
    text = raw.strip()
    if not text:
        return None
    try:
        return uuid.UUID(text)
    except ValueError:
        raise RegisterPersonError("", 404, field=field) from None


def parse_rank(raw: str) -> int | None:
    """Reads the rank field of an instrument.

    :param raw: Text of the field.
    :return: The rank, ``None`` for an empty field.
    :raises RegisterPersonError: 422 for text that is no number.
    """
    text = raw.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise RegisterPersonError(
            _("Der Rang muss zwischen 1 und %(max)d liegen.") % {"max": service.MAX_RANK},
            422,
            field="rank",
        ) from None


def check_kind(kind: str) -> str:
    """Checks the history named in the path.

    :param kind: ``status``, ``areas``, ``functions`` or ``instruments``.
    :return: The same text.
    :raises HTTPException: 404 for any other text.
    """
    if kind not in service.KINDS:
        raise not_found()
    return kind


def sheet_path(ctx: RegisterWriteAccess, person_id: uuid.UUID) -> str:
    """Builds the path of the master sheet.

    :param ctx: Group context.
    :param person_id: The person.
    :return: ``/g/<slug>/register/people/<id>``.
    """
    return f"/g/{ctx.group.slug}/register/people/{person_id}"


def warn(request: Request, warnings: list[str]) -> None:
    """Queues the overlap warnings of a saved period as toasts.

    :param request: Current request.
    :param warnings: German texts from the service.
    """
    for text in warnings:
        flash(request, text, "warning")


def tell_ended_fees(request: Request, ctx: GroupContext, ended: list[EndedFee]) -> None:
    """Queues a toast about the fees that ended with a leaving (#1224).

    :param request: Current request.
    :param ctx: Group context; without the fees right the text only counts.
    :param ended: The fees, of one or of many people. The text names nobody, it travels in the
        session cookie.
    """
    if not ended:
        return
    others = sum(1 for each in ended if each.paid_for_other) if ctx.can(FEES) else 0
    text = ngettext("%(num)s Beitrag beendet", "%(num)s Beiträge beendet", len(ended)) % {
        "num": len(ended)
    }
    if others:
        text += ngettext(
            ", davon %(num)s für eine andere Person", ", davon %(num)s für andere Personen", others
        ) % {"num": others}
    flash(request, f"{text}.", "info")


def tell_kept_fees(request: Request, count: int) -> None:
    """Queues a toast about fees that stay ended although their leaving moved or went (#1224).

    :param request: Current request.
    :param count: How many.
    """
    if count:
        text = ngettext(
            "%(num)s Beitrag, der mit dem Austritt geendet hat, bleibt beendet.",
            "%(num)s Beiträge, die mit dem Austritt geendet haben, bleiben beendet.",
            count,
        )
        flash(request, text % {"num": count}, "warning")


def ref_field(kind: str) -> str:
    """Names the form field with the value of a history.

    :param kind: One of ``periods.KINDS``.
    :return: ``instrument_id`` for the instruments, else ``value_id``.
    """
    return "instrument_id" if kind == "instruments" else "value_id"


@router.post("/people/{person_id}/periods/{period_kind}", response_model=None)
def add_period_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: str,
    value_id: Annotated[str, Form(max_length=40)] = "",
    instrument_id: Annotated[str, Form(max_length=40)] = "",
    valid_from: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    counts_for_honours: Annotated[str, Form(max_length=10)] = "",
    rank: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Adds a period to a history of a person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param period_kind: ``status``, ``areas``, ``functions`` or ``instruments``.
    :param value_id: The status, area or function (not for instruments).
    :param instrument_id: The catalog instrument (only for instruments).
    :param valid_from: Start day (ISO), empty when nobody knows it; the dialog proposes today.
    :param valid_to: End day, empty for a period that runs on.
    :param remark: Free text.
    :param counts_for_honours: Not empty when the time counts for the honours (status).
    :param rank: Rank of an instrument, the next free one when empty.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club or an unknown history.
    """
    check_kind(period_kind)
    person = writable_person(ctx, db, person_id)
    try:
        result = service.add_period(
            db,
            ctx,
            person,
            period_kind,
            ref_id=parse_ref(
                instrument_id if period_kind == "instruments" else value_id,
                ref_field(period_kind),
            ),
            valid_from=parse_day(valid_from, "valid_from"),
            valid_to=parse_day(valid_to, "valid_to"),
            remark=remark,
            counts_for_honours=bool(counts_for_honours),
            rank=parse_rank(rank),
        )
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, sheet_path(ctx, person.id))
    db.commit()
    flash(request, _("Eintrag hinzugefügt."))
    warn(request, result.warnings)
    tell_ended_fees(request, ctx, result.ended_fees)
    return redirect_to(f"{sheet_path(ctx, person.id)}#{period_kind}")


@router.post("/people/{person_id}/periods/{period_kind}/switch", response_model=None)
def switch_period_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: str,
    value_id: Annotated[str, Form(max_length=40)] = "",
    instrument_id: Annotated[str, Form(max_length=40)] = "",
    on: Annotated[str, Form(max_length=20)] = "",
    period_id: Annotated[str, Form(max_length=40)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    counts_for_honours: Annotated[str, Form(max_length=10)] = "",
    rank: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Switches to a new value: ends the running period the day before, starts the new one.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param period_kind: ``status``, ``areas``, ``functions`` or ``instruments``.
    :param value_id: The new status, area or function.
    :param instrument_id: The new catalog instrument (only for instruments).
    :param on: Cut-off day (ISO), today when empty.
    :param period_id: The period to end, empty for the one that runs.
    :param remark: Remark of the new period.
    :param counts_for_honours: Not empty when the new status counts for the honours.
    :param rank: Rank of the new instrument, the one of the ended one when empty.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club or an unknown history.
    """
    check_kind(period_kind)
    person = writable_person(ctx, db, person_id)
    try:
        result = service.switch_period(
            db,
            ctx,
            person,
            period_kind,
            ref_id=parse_ref(
                instrument_id if period_kind == "instruments" else value_id,
                ref_field(period_kind),
            ),
            on=parse_day(on, "on"),
            period_id=parse_ref(period_id, "period_id"),
            remark=remark,
            counts_for_honours=bool(counts_for_honours),
            rank=parse_rank(rank),
        )
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, sheet_path(ctx, person.id))
    db.commit()
    flash(request, _("Wechsel eingetragen."))
    warn(request, result.warnings)
    tell_ended_fees(request, ctx, result.ended_fees)
    return redirect_to(f"{sheet_path(ctx, person.id)}#{period_kind}")


@router.post("/people/{person_id}/periods/{period_kind}/{period_id}/edit", response_model=None)
def edit_period_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: str,
    period_id: uuid.UUID,
    value_id: Annotated[str, Form(max_length=40)] = "",
    instrument_id: Annotated[str, Form(max_length=40)] = "",
    valid_from: Annotated[str, Form(max_length=20)] = "",
    valid_to: Annotated[str, Form(max_length=20)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    counts_for_honours: Annotated[str, Form(max_length=10)] = "",
    rank: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Changes a period; the dialog always sends all its fields.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param period_kind: ``status``, ``areas``, ``functions`` or ``instruments``.
    :param period_id: The period.
    :param value_id: The status, area or function; empty keeps it.
    :param instrument_id: The catalog instrument; empty keeps it.
    :param valid_from: Start day, empty when nobody knows it.
    :param valid_to: End day, empty for a period that runs on.
    :param remark: Free text.
    :param counts_for_honours: Not empty when the time counts for the honours (status).
    :param rank: Rank of an instrument, empty keeps it.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person or period of another club or an unknown history.
    """
    check_kind(period_kind)
    person = writable_person(ctx, db, person_id)
    try:
        row = service.find_period(db, person, period_kind, period_id)
    except RegisterPersonError as error:
        raise not_found() from error
    try:
        changes: dict = {
            "valid_from": parse_day(valid_from, "valid_from"),
            "valid_to": parse_day(valid_to, "valid_to"),
            "remark": remark,
        }
        ref = parse_ref(
            instrument_id if period_kind == "instruments" else value_id, ref_field(period_kind)
        )
        if ref is not None:
            changes["ref_id"] = ref
        if period_kind == "status":
            changes["counts_for_honours"] = bool(counts_for_honours)
        if period_kind == "instruments":
            changes["rank"] = parse_rank(rank)
        result = service.update_period(db, ctx, person, period_kind, row, changes)
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, sheet_path(ctx, person.id))
    db.commit()
    flash(request, _("Gespeichert."))
    warn(request, result.warnings)
    tell_ended_fees(request, ctx, result.ended_fees)
    tell_kept_fees(request, result.kept_ended_fees)
    return redirect_to(f"{sheet_path(ctx, person.id)}#{period_kind}")


@router.post("/people/{person_id}/periods/{period_kind}/{period_id}/delete", response_model=None)
def delete_period_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    period_kind: str,
    period_id: uuid.UUID,
) -> RedirectResponse:
    """Deletes a period.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param period_kind: ``status``, ``areas``, ``functions`` or ``instruments``.
    :param period_id: The period.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person or period of another club or an unknown history.
    """
    check_kind(period_kind)
    person = writable_person(ctx, db, person_id)
    try:
        row = service.find_period(db, person, period_kind, period_id)
    except RegisterPersonError as error:
        raise not_found() from error
    kept = service.delete_period(db, ctx, person, period_kind, row)
    db.commit()
    flash(request, _("Eintrag gelöscht."))
    tell_kept_fees(request, kept)
    return redirect_to(f"{sheet_path(ctx, person.id)}#{period_kind}")


def list_target(ctx: RegisterWriteAccess, return_to: str) -> str:
    """Chooses where the bulk action leads back to: the list as the user had it.

    :param ctx: Group context.
    :param return_to: Path and query of the list the dialog was opened on.
    :return: ``return_to`` when it is the list of this group (nothing else, no other site), else
        the plain list.
    """
    base = f"/g/{ctx.group.slug}/register/people"
    if return_to == base or return_to.startswith(f"{base}?"):
        return return_to
    return base


def summary(results: list[service.BulkResult]) -> tuple[int, int, str]:
    """Counts what a bulk action did and why people were skipped.

    :param results: One result per person.
    :return: Number done, number skipped and the reasons with their counts (no names, the text
        travels in the session cookie).
    """
    done = sum(1 for item in results if item.ok)
    reasons = Counter(item.reason or "" for item in results if not item.ok)
    parts = [f"{count}× {reason}" for reason, count in reasons.most_common(MAX_REASONS)]
    return done, len(results) - done, "; ".join(parts)


@router.post("/bulk", response_model=None)
def bulk_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    action: Annotated[str, Form(max_length=10)] = "",
    kind: Annotated[str, Form(max_length=12)] = "",
    status_value: Annotated[str, Form(max_length=40)] = "",
    areas_value: Annotated[str, Form(max_length=40)] = "",
    day: Annotated[str, Form(max_length=20)] = "",
    person_id: Annotated[list[str] | None, Form()] = None,
    return_to: Annotated[str, Form(max_length=2000)] = "",
) -> RedirectResponse:
    """Gives the chosen people of the list a status or an area, or ends it, on a day.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param action: ``assign`` or ``end``.
    :param kind: ``status`` or ``areas``.
    :param status_value: The status (when ``kind`` is ``status``).
    :param areas_value: The area (when ``kind`` is ``areas``).
    :param day: Start day when assigning, last day when ending (ISO), today when empty.
    :param person_id: Ids of the chosen people, repeated.
    :param return_to: Path and query of the list, to lead back to it.
    :return: Redirect to the list, with a toast for what was done and one for what was skipped.
    """
    target = list_target(ctx, return_to)
    try:
        if action not in ("assign", "end"):
            raise RegisterPersonError(_("Wähle, was geschehen soll."), 422, field="action")
        if kind not in service.BULK_KINDS:
            raise RegisterPersonError(_("Wähle Status oder Bereich."), 422, field="kind")
        value = parse_ref(status_value if kind == "status" else areas_value, f"{kind}_value")
        if value is None:
            raise RegisterPersonError(_("Es fehlt der Wert."), 422, field=f"{kind}_value")
        ids = []
        for raw in person_id or []:
            try:
                ids.append(uuid.UUID(raw))
            except ValueError:
                continue
        if not ids:
            raise RegisterPersonError(_("Wähle mindestens eine Person."), 422)
        when = parse_day(day, "day")
        if action == "assign":
            results = service.bulk_assign(db, ctx, ids, kind, value, when)
        else:
            results = service.bulk_end(db, ctx, ids, kind, value, when)
    except RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, target, {"valid_from": "day", "valid_to": "day"})
    db.commit()
    done, skipped, reasons = summary(results)
    # Nobody done and some skipped: the warning below says it all, "0 erledigt" would only repeat it
    if done or not skipped:
        flash(
            request,
            ngettext("%(num)s Person erledigt.", "%(num)s Personen erledigt.", done)
            % {"num": done},
            "success" if done else "info",
        )
    if skipped:
        text = ngettext("%(num)s Person übersprungen", "%(num)s Personen übersprungen", skipped) % {
            "num": skipped
        }
        flash(request, f"{text}: {reasons}", "warning")
    tell_ended_fees(request, ctx, [each for item in results for each in item.ended_fees])
    for item in results:
        if item.warnings:
            flash(
                request,
                _("Bei mindestens einer Person überschneidet sich der Zeitraum."),
                "warning",
            )
            break
    return redirect_to(target)
