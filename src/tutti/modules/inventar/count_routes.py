# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of stocktaking ("Inventur", #241) below ``/g/{slug}/inventory/counts``.

The list shows open and finished counts and starts a new one for an area and/or location. The page
of a count is the checklist: an input for scanned or typed inventory numbers, the entries with
quick buttons (found, missing) or the counted quantity, condition and remark, filters by state and,
once finished, the deviations with the choice to retire missing items. Everything needs
``inventar.schreiben``; a count of another group answers 404. The router comes before the item
routes, whose ``/{type_path}`` would catch ``/counts`` otherwise.
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.history.anonymous import shown_recipient
from tutti.i18n import _, ngettext
from tutti.models import InventoryCount, InventoryCountEntry, InventoryItem, ItemCondition, User
from tutti.modules.inventar.access import ISSUE, InventoryWriteAccess
from tutti.modules.inventar.counts import (
    ENTRIES_PER_PAGE,
    ENTRY_FILTERS,
    SCAN_ADDED,
    SCAN_ALREADY,
    SCAN_FOUND,
    SCAN_QUANTITY,
    EntryValues,
    check_entry,
    count_in_group,
    counts_of,
    delete_count,
    deviation,
    entry_in_count,
    entry_state,
    finish_count,
    finished_on,
    is_open,
    list_entries,
    lock_count,
    missing_entries,
    page_of_entry,
    retire_missing,
    scan,
    scope_label,
    start_count,
    summaries,
    summary,
    target,
)
from tutti.modules.inventar.item_routes import item_path
from tutti.modules.inventar.loans import issued_units, open_item_loans
from tutti.modules.inventar.service import CONDITION_LABELS, InventoryError
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY
from tutti.parts import short_number
from tutti.templating import templates
from tutti.value_lists import LOCATION, read_list, select_options, selected_value

router = APIRouter(prefix="/g/{slug}/inventory/counts", tags=["inventar"])


class StartForm(BaseModel):
    """Fields of the form that starts a count."""

    area: str = ""
    location: str = ""
    note: str = ""


class EntryForm(BaseModel):
    """Fields of one entry of the checklist.

    ``action`` is the button pressed: ``found`` and ``missing`` check off at once (a stock is found
    with the quantity entered, else its target), ``reset`` undoes the check, ``save`` takes the
    quantity as entered (empty means unchecked). ``show`` keeps the filter of the list. The quick
    buttons send neither condition nor remark, so both stay as entered before (``None``).
    ``return_to`` is the page the dialog "Zustand und Bemerkung" was opened on (#763), where a
    refused entry leads back to so that the dialog opens again (see ``_refusal_path``).
    """

    action: str = "save"
    counted: str = ""
    condition: str | None = None
    note: str | None = None
    show: str = "all"
    return_to: str = ""


class ScanForm(BaseModel):
    """The inventory number scanned or typed, and the filter of the list."""

    number: str = ""
    show: str = "all"


def count_path(ctx: InventoryWriteAccess, count: InventoryCount) -> str:
    """Builds the path of the page of a count.

    :param ctx: Group context.
    :param count: The count.
    :return: ``/g/<slug>/inventory/counts/<id>``.
    """
    return f"/g/{ctx.group.slug}/inventory/counts/{count.id}"


def get_count(count_id: uuid.UUID, ctx: InventoryWriteAccess, db: DbSession) -> InventoryCount:
    """Loads the count of the path from the group.

    :param count_id: Id from the path.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The count.
    :raises HTTPException: 404 for a count of another group.
    """
    try:
        return count_in_group(db, ctx.group, count_id)
    except LookupError:
        raise not_found() from None


CountByPath = Annotated[InventoryCount, Depends(get_count)]


def _shown(value: str) -> str:
    """Keeps the filter of the list to the known ones.

    :param value: Filter from the request.
    :return: The filter, ``all`` for an unknown one.
    """
    return value if value in ENTRY_FILTERS else "all"


def _back(
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: InventoryCount,
    shown: str,
    entry: InventoryCountEntry | None = None,
) -> str:
    """Builds the address of the checklist with its filter.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param count: The count.
    :param shown: Filter of the list.
    :param entry: Entry to jump to, on its page of the list; the scan input then does not take the
        focus, which would scroll the page back to the top (and open the keyboard on a phone).
    :return: The path.
    """
    query: dict[str, str | int] = {"show": shown} if shown != "all" else {}
    if entry is not None:
        page = page_of_entry(db, entry, shown)
        if page > 1:
            query["page"] = page
        query["at"] = "entry"
    text = f"?{urlencode(query)}" if query else ""
    return f"{count_path(ctx, count)}{text}{f'#e-{entry.id}' if entry else ''}"


def _refusal_path(
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: InventoryCount,
    shown: str,
    entry: InventoryCountEntry,
    return_to: str,
) -> str:
    """Builds the address a refused entry leads back to.

    modal-retry.js (#790) reopens the dialog only on the page it was sent from (same path and
    query), so the page the dialog reported as ``return_to`` is used, if it is a page of this
    count. Anything else (empty, another path) falls back to the checklist with the filter.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param count: The count.
    :param shown: Filter of the list.
    :param entry: Entry to jump to.
    :param return_to: Path and query sent by the dialog, untrusted.
    :return: The path with the anchor of the entry.
    """
    base = count_path(ctx, count)
    own_page = return_to == base or return_to.startswith(base + "?")
    if not own_page or any(char in return_to for char in "#\\\r\n"):
        return _back(ctx, db, count, shown, entry)
    return f"{return_to}#e-{entry.id}"


def _names(db: DbSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """Looks up the display names of the people who started, checked and finished.

    :param db: Database session.
    :param ids: User ids, empty ones are skipped.
    :return: Name by id.
    """
    wanted = [user_id for user_id in ids if user_id is not None]
    if not wanted:
        return {}
    return {
        user.id: user.display_name for user in db.scalars(select(User).where(User.id.in_(wanted)))
    }


def render_list(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    values: StartForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the list of counts with the form to start one.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param values: Values of the start form to show again.
    :param errors: Message by field of the start form.
    :return: The page, status 400 with errors.
    """
    counts = counts_of(db, ctx.group)
    form_values = values or StartForm()
    locations = read_list(db, ctx.group.id, LOCATION)
    return templates.TemplateResponse(
        request,
        "inventory/counts.html",
        {
            "ctx": ctx,
            "counts": counts,
            "summaries": summaries(db, counts),
            "scopes": {count.id: scope_label(count) for count in counts},
            "names": _names(db, {count.started_by_id for count in counts}),
            "paths": {count.id: count_path(ctx, count) for count in counts},
            "finished_on": {count.id: finished_on(count) for count in counts},
            "areas": ITEM_TYPES,
            # The location filter chooses from the list of the group (#490)
            "locations": locations,
            # A value outside the list stays selectable after a form error, spelled by the list
            "location_options": select_options(locations, form_values.location),
            "location_selected": selected_value(locations, form_values.location),
            "values": form_values,
            "errors": errors or {},
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


def render_count(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: InventoryCount,
    shown: str,
    error: str | None = None,
    focus_scan: bool = True,
    page: int = 1,
) -> HTMLResponse:
    """Renders the checklist of a count.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: The count.
    :param shown: Filter of the list.
    :param error: Message about the last step, shown above the list with status 400.
    :param focus_scan: Whether the scan input takes the focus when the page opens.
    :param page: Page of the list; beyond the last the last one is shown.
    :return: The page.
    """
    entries, total = list_entries(db, count, shown, offset=(page - 1) * ENTRIES_PER_PAGE)
    pages = max(1, -(-total // ENTRIES_PER_PAGE))
    if page > pages:
        # Checking off empties the filter "Offen", its last page may be gone
        page = pages
        entries, total = list_entries(db, count, shown, offset=(page - 1) * ENTRIES_PER_PAGE)
    names = _names(
        db,
        {count.started_by_id, count.finished_by_id} | {entry.checked_by_id for entry in entries},
    )
    return templates.TemplateResponse(
        request,
        "inventory/count.html",
        {
            "ctx": ctx,
            "count": count,
            "open": is_open(count),
            "scope": scope_label(count),
            "summary": summary(db, count),
            "entries": entries,
            "page": page,
            "pages": pages,
            "states": {entry.id: entry_state(entry) for entry in entries},
            "deviations": {entry.id: deviation(entry) for entry in entries},
            "targets": {entry.id: target(entry) for entry in entries},
            "item_paths": _item_links(ctx, db, entries),
            "issued_out": issued_out(ctx, db, entries),
            "missing": missing_entries(db, count) if not is_open(count) else [],
            "focus_scan": focus_scan,
            "names": names,
            "finished_on": finished_on(count),
            "filters": ENTRY_FILTERS,
            "shown": shown,
            "condition_labels": CONDITION_LABELS,
            "base": count_path(ctx, count),
            "list_path": f"/g/{ctx.group.slug}/inventory/counts",
            "error": error,
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def issued_out(
    ctx: InventoryWriteAccess, db: DbSession, entries: list[InventoryCountEntry]
) -> dict[uuid.UUID, str]:
    """Says beside each stock how many units are out and with whom, as now (#483).

    The target of a stock is what should lie in the store; the units out are shown beside it.
    Recipients only with ``inventar.ausgeben`` and only for loans of this group, as in the lists.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param entries: The entries shown.
    :return: Text by entry id (``3 ausgegeben: Anna Beispiel 2, Ben Muster 1``), only for stocks
        with units out.
    """
    by_item = {
        entry.item_id: entry.id
        for entry in entries
        if entry.item_id is not None and not entry.single
    }
    names = ctx.can(ISSUE)
    found: dict[uuid.UUID, str] = {}
    for item_id, loans in open_item_loans(db, list(by_item)).items():
        text = _("{count} ausgegeben").format(count=issued_units(loans))
        shown = [
            f"{shown_recipient(loan.recipient_name)} {loan.quantity}"
            for loan in loans
            if names and loan.group_id == ctx.group.id
        ]
        found[by_item[item_id]] = f"{text}: {', '.join(shown)}" if shown else text
    return found


def _item_links(
    ctx: InventoryWriteAccess, db: DbSession, entries: list[InventoryCountEntry]
) -> dict[uuid.UUID, str]:
    """Links the entries to the pages of their items, as long as the items belong to the group.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param entries: The entries shown.
    :return: Path by entry id; entries of deleted or moved items have none.
    """
    by_item = {entry.item_id: entry.id for entry in entries if entry.item_id is not None}
    if not by_item:
        return {}
    items = db.scalars(
        select(InventoryItem).where(
            InventoryItem.id.in_(list(by_item)), InventoryItem.group_id == ctx.group.id
        )
    )
    return {by_item[item.id]: item_path(ctx, TYPES_BY_KEY[item.area], item.id) for item in items}


@router.get("", response_class=HTMLResponse)
def list_counts(request: Request, ctx: InventoryWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows open and finished counts and the form to start one.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The page.
    """
    return render_list(request, ctx, db)


@router.post("", response_model=None)
def start_count_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    form: Annotated[StartForm, Form()],
) -> Response:
    """Starts a count and opens its checklist.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: Area, location and remark.
    :return: Redirect to the checklist, or the list with the error at its field.
    """
    try:
        count = start_count(db, ctx.group, ctx.user.id, form.area or None, form.location, form.note)
    except InventoryError as error:
        db.rollback()
        return render_list(request, ctx, db, form, errors_at(error))
    total = len(count.entries)
    db.commit()
    flash(
        request,
        ngettext(
            "Inventur begonnen: {count} Gegenstand.",
            "Inventur begonnen: {count} Gegenstände.",
            total,
        ).format(count=total),
    )
    return redirect_to(count_path(ctx, count))


@router.get("/{count_id}", response_class=HTMLResponse)
def show_count(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    show: str = "all",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    at: str = "",
) -> HTMLResponse:
    """Shows the checklist of a count.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param show: Filter of the list (``all``, ``open``, ``found``, ``missing``, ``deviation``).
    :param page: Page of the list, from 1.
    :param at: ``entry`` after changing an entry: the page jumps there, the scan input stays
        without focus.
    :return: The page.
    """
    return render_count(request, ctx, db, count, _shown(show), focus_scan=at != "entry", page=page)


@router.post("/{count_id}/scan", response_model=None)
def scan_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    form: Annotated[ScanForm, Form()],
) -> Response:
    """Checks off an entry by a scanned or typed inventory number.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param form: The number and the filter of the list.
    :return: Redirect to the scan input (to the entry for a stock); a refused number leads back
        to the checklist with a red toast (Post/Redirect/Get, #763).
    """
    shown = _shown(form.show)
    try:
        entry, outcome = scan(db, count, form.number, ctx.user.id)
    except InventoryError as error:
        db.rollback()
        # The scan form is no modal, so a refused number must not reopen a dialog (refused=False)
        flash(request, str(error), "danger", refused=False)
        return redirect_to(_back(ctx, db, count, shown))
    db.commit()
    messages = {
        SCAN_FOUND: _("{number} gefunden.").format(number=entry.number),
        SCAN_ADDED: _("{number} war nicht auf der Liste und ist jetzt dabei.").format(
            number=entry.number
        ),
        SCAN_ALREADY: _("{number} ist schon geprüft.").format(number=entry.number),
    }
    flash(
        request,
        messages.get(
            outcome, _("{number}: Bitte die gezählte Menge eintragen.").format(number=entry.number)
        ),
    )
    # The next scan goes into the focused input; only a stock still needs its quantity
    return redirect_to(_back(ctx, db, count, shown, entry if outcome == SCAN_QUANTITY else None))


def _entry_values(form: EntryForm, entry: InventoryCountEntry) -> EntryValues:
    """Turns the form of an entry into the values for the service.

    :param form: The sent form.
    :param entry: The entry.
    :return: The values.
    :raises InventoryError: for a quantity or condition that cannot be read.
    """
    keep = {"keep_condition": form.condition is None, "keep_note": form.note is None}
    condition = None
    if form.condition:
        try:
            condition = ItemCondition(form.condition)
        except ValueError:
            raise InventoryError(_("Diesen Zustand gibt es nicht."), field="condition") from None
    text = form.counted.strip()
    quantity = None
    if text:
        quantity = short_number(text, 9)
        if quantity is None:
            raise InventoryError(_("Die Menge bitte als ganze Zahl angeben."), field="counted")
    if form.action == "found":
        quantity = 1 if entry.single else (quantity or target(entry) or None)
        if quantity is None:
            raise InventoryError(_("Bitte die gezählte Menge eintragen."), field="counted")
    elif form.action == "missing":
        quantity = 0
    elif form.action == "reset":
        return EntryValues(None)
    # The dialog for condition and remark sends the stored quantity along, nobody counted then
    return EntryValues(quantity, condition, form.note, recounted=form.note is None, **keep)


@router.post("/{count_id}/entries/{count_entry_id}", response_model=None)
def check_entry_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    count_entry_id: uuid.UUID,
    form: Annotated[EntryForm, Form()],
) -> Response:
    """Writes the result of one entry of the checklist.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param count_entry_id: Entry from the path, of this count.
    :param form: Button, quantity, condition, remark and filter.
    :return: Redirect to the entry; a refused entry leads back to the checklist with a red toast.
    :raises HTTPException: 404 for an entry of another count.
    """
    lock_count(db, count)
    try:
        entry = entry_in_count(db, count, count_entry_id)
    except LookupError:
        raise not_found() from None
    shown = _shown(form.show)
    try:
        check_entry(db, entry, _entry_values(form, entry), ctx.user.id)
    except InventoryError as error:
        db.rollback()
        # Redirect with a refusal toast, so the dialog "Zustand und Bemerkung" opens again with the
        # entry (modal-retry.js, #790). The toast always names the entry by its number, as the
        # dialog title may not be in view any more.
        flash(request, f"{entry.number}: {error}", "danger", field=error.field)
        return redirect_to(_refusal_path(ctx, db, count, shown, entry, form.return_to))
    db.commit()
    return redirect_to(_back(ctx, db, count, shown, entry))


@router.post("/{count_id}/finish", response_model=None)
def finish_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    adopt_quantities: Annotated[bool, Form()] = False,
) -> Response:
    """Finishes a count and writes the results to the items.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param adopt_quantities: Whether counted quantities of stocks replace the stored ones.
    :return: Redirect to the deviations, or the checklist with the error.
    """
    try:
        finish_count(db, count, ctx.user.id, adopt_quantities)
    except InventoryError as error:
        db.rollback()
        return render_count(request, ctx, db, count, "all", str(error))
    db.commit()
    flash(request, _("Inventur abgeschlossen."))
    return redirect_to(_back(ctx, db, count, "deviation"))


@router.post("/{count_id}/retire", response_model=None)
def retire_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    entry: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> Response:
    """Retires the missing items picked on the page of a finished count.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param entry: Ids of the picked entries.
    :return: Redirect to the deviations, or the page with the error.
    """
    if not entry:
        return render_count(
            request, ctx, db, count, "deviation", _("Bitte mindestens einen Gegenstand auswählen.")
        )
    try:
        retired, problems = retire_missing(db, count, set(entry))
    except InventoryError as error:
        db.rollback()
        return render_count(request, ctx, db, count, "deviation", str(error))
    db.commit()
    message = _("{count} ausgesondert.").format(count=len(retired))
    if problems:
        message += _(" Nicht ausgesondert: {reasons}").format(
            reasons="; ".join(f"{problem.entry.number} ({problem.message})" for problem in problems)
        )
    flash(request, message)
    return redirect_to(_back(ctx, db, count, "deviation"))


@router.post("/{count_id}/delete", response_model=None)
def delete_route(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, count: CountByPath
) -> Response:
    """Deletes an open count started by mistake.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :return: Redirect to the list, or the checklist with the error.
    """
    try:
        delete_count(db, count)
    except InventoryError as error:
        db.rollback()
        return render_count(request, ctx, db, count, "all", str(error))
    db.commit()
    flash(request, _("Inventur gelöscht."))
    return redirect_to(f"/g/{ctx.group.slug}/inventory/counts")
