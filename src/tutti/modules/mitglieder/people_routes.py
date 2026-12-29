# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the people of the card index (#711): the list and the master sheet.

``/g/{slug}/register/people`` lists the people of the club with search, filters that hold on a
day, sorting, paging and a choice of columns; ``/people/{id}`` shows the master sheet. Both only
look; creating, changing and deleting are modals on those two pages (POST routes below, only with
``mitglieder.bearbeiten``, a refused entry opens the modal again, ``modal-retry.js``). Reading
needs ``mitglieder.lesen`` (checked
by the registry, so a plain member gets 403 and a group with the module off 404). The memo is part
of the sheet only for whoever may edit. A person of another club answers 404 like an unknown one.
The history part of the sheet is loaded by htmx from ``/people/{id}/history`` and needs the right
to edit, like the history kind itself (``history.py``).
"""

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import day_or_none, read_optional_day
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction
from tutti.history.views import render_history
from tutti.i18n import _, _l
from tutti.loans.people import Recipient, person_loans
from tutti.models import (
    ConsentKind,
    ContactKind,
    ContactScope,
    Group,
    GroupRole,
    Instrument,
    RegisterPerson,
    RegisterValue,
    Sharing,
    StatusMeaning,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import (
    access_links,
    bank_log,
    honours,
    periods,
    relations,
    user_link,
    values,
)
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder import qualifications as qualification_service
from tutti.modules.mitglieder.access import (
    FEES,
    READ,
    WRITE,
    RegisterWriteAccess,
    account_group_ids,
    account_scope,
)
from tutti.modules.mitglieder.consents import CONSENT_LABELS, consent_rows, set_consents
from tutti.modules.mitglieder.elsewhere import look
from tutti.modules.mitglieder.fee_routes import fee_context
from tutti.modules.mitglieder.fees import fees_ending_with
from tutti.modules.mitglieder.field_routes import KIND_LABELS as FIELD_KIND_LABELS
from tutti.modules.mitglieder.history import person_history_kind
from tutti.modules.mitglieder.honour_routes import STATE_LABELS
from tutti.modules.mitglieder.membership_sync import kept_roles
from tutti.modules.mitglieder.photos import photo_view
from tutti.modules.mitglieder.qualification_routes import STATE_LABELS as QUALIFICATION_STATE_LABELS
from tutti.modules.mitglieder.register import LEFT, NON_MEMBER, next_member_number
from tutti.modules.mitglieder.timeline import build_timeline
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/people", tags=["register"])
# Boxes of the dialog (``_erasure_dialog.html``): keys of findings to delete altogether
RemoveField = Annotated[list[str], Form(max_length=20)]

# Optional columns of the list next to number and name, in display order
COLUMNS = {
    "status": _l("Status"),
    "areas": _l("Bereiche"),
    "city": _l("Ort"),
    "age": _l("Alter"),
    # Only filled for people with the consent "Geburtstag in Listen" (#715)
    "birthday": _l("Geburtstag"),
}
CONTACT_LABELS = {
    ContactKind.PHONE: _l("Telefon"),
    ContactKind.MOBILE: _l("Mobil"),
    ContactKind.FAX: _l("Fax"),
    ContactKind.EMAIL: _l("E-Mail"),
}
SHARING_LABELS = {
    Sharing.INTERN: _l("Nur Vorstand"),
    Sharing.CLUB: _l("Eigener Verein"),
    Sharing.ASSOCIATION: _l("Verband"),
}


SCOPE_LABELS = {
    ContactScope.PRIVATE: _l("privat"),
    ContactScope.BUSINESS: _l("geschäftlich"),
}
# Session key of the possible duplicates a refused "create" hands to the next list page
DUPLICATES_KEY = "register_duplicates"
# Master data fields of the dialogs: text columns, then the two dates
FORM_TEXT = service.TEXT_FIELDS
FORM_DATES = service.DATE_FIELDS


def parse_id(raw: str) -> uuid.UUID | None:
    """Reads the id of a filter select; anything else counts as "no filter".

    :param raw: Text of the query parameter.
    :return: The id, ``None`` for empty or invalid text.
    """
    try:
        return uuid.UUID(raw.strip()) if raw.strip() else None
    except ValueError:
        return None


def parse_day(raw: str) -> date | None:
    """Reads the reference day of the list.

    :param raw: ISO date from the query.
    :return: The day, ``None`` for empty or invalid text (then today applies).
    """
    return day_or_none(raw.strip())


def choices(
    db: DbSession,
    ctx: GroupAccess,
    kind: ValueKind,
    chosen: uuid.UUID | None,
    include_archived: bool = False,
) -> list:
    """Lists the values of a list for a select: active ones, plus the chosen one.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The list.
    :param chosen: Value chosen now; stays listed even when archived.
    :param include_archived: List archived values too (the forms mark them and offer them only
        where an archived value is allowed: editing or ending a period).
    :return: ``RegisterValue`` objects in list order.
    """
    return [
        row.value
        for row in values.list_values(db, account_scope(ctx), kind)
        if include_archived or not row.value.archived or row.value.id == chosen
    ]


def parse_incomplete(text: str, *, sees_fees: bool) -> service.Incomplete | None:
    """Reads the filter for incomplete people of the page.

    :param text: Value of the select.
    :param sees_fees: Whether the viewer holds ``mitglieder.beitraege``.
    :return: The filter; ``None`` for anything the viewer cannot choose on the page.
    """
    try:
        return service.incomplete_filter(service.Incomplete(text), sees_fees=sees_fees)
    except (ValueError, service.RegisterPersonError):
        return None


@router.get("", response_class=HTMLResponse)
def people_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    status: Annotated[str, Query(max_length=40)] = "",
    area: Annotated[str, Query(max_length=40)] = "",
    function: Annotated[str, Query(max_length=40)] = "",
    instrument: Annotated[str, Query(max_length=40)] = "",
    field: Annotated[str, Query(max_length=40)] = "",
    field_value: Annotated[str, Query(max_length=500)] = "",
    unguarded: Annotated[str, Query(max_length=1)] = "",
    incomplete: Annotated[str, Query(max_length=10)] = "",
    former: Annotated[str, Query(max_length=1)] = "",
    on: Annotated[str, Query(max_length=10)] = "",
    sort: Annotated[str, Query(max_length=12)] = "number",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    per_page: Annotated[int, Query()] = 25,
    cols: Annotated[list[str] | None, Query(max_length=12)] = None,
) -> HTMLResponse:
    """Shows the list of the people of the club.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param q: Words that must all match name, number, city or a contact value.
    :param status: Id of a status; only people with it on the day.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param field: Id of a custom field (#716); only fields the viewer may see are offered.
    :param field_value: The wanted value of that field.
    :param unguarded: ``1`` to list only minors without a guardian (#716).
    :param incomplete: One of ``people.Incomplete``: only people who lack something (#722).
    :param former: ``1`` to list people who left or died as well (#724).
    :param on: Reference day (ISO), today when empty or invalid.
    :param sort: Sort key of ``people.SORTS``, ``-`` in front reverses; unknown keys sort by number.
    :param page: Page from 1.
    :param per_page: One of ``people.PAGE_SIZES``; others give 25.
    :param cols: Optional columns to show; all when none is named.
    :return: Rendered page.
    """
    ids = {
        "status": parse_id(status),
        "area": parse_id(area),
        "function": parse_id(function),
        "instrument": parse_id(instrument),
    }
    day = parse_day(on)
    can_write = ctx.can(WRITE)
    visible_fields = custom_fields.list_fields(db, account_scope(ctx), include_restricted=can_write)
    field_id = parse_id(field)
    chosen_field = next((f for f in visible_fields if f.id == field_id), None)
    # A field the viewer cannot see is no filter: the page shows the unfiltered list
    if chosen_field is None or not field_value.strip():
        chosen_field = None
        field_id = None
        field_value = ""
    lacking = parse_incomplete(incomplete, sees_fees=ctx.can(FEES))
    if sort.removeprefix("-") not in service.SORTS:
        sort = "number"
    if per_page not in service.PAGE_SIZES:
        per_page = 25
    shown = [key for key in COLUMNS if key in (cols or [])] or list(COLUMNS)
    try:
        result = service.list_people(
            db,
            account_scope(ctx),
            service.PeopleFilter(
                query=q.strip(),
                status_id=ids["status"],
                area_id=ids["area"],
                function_id=ids["function"],
                instrument_id=ids["instrument"],
                field_id=field_id,
                field_value=field_value.strip(),
                unguarded=unguarded == "1",
                incomplete=lacking,
                former=former == "1",
                on=day,
                sort=sort,
                page=page,
                per_page=per_page,
            ),
            can_edit=can_write,
        )
    except service.RegisterPersonError as error:
        # A value that does not fit the field: say so and show the unfiltered list
        flash(request, str(error), "danger", refused=False)
        return redirect_to(f"/g/{ctx.group.slug}/register/people")
    base = f"/g/{ctx.group.slug}/register/people"
    params: dict[str, object] = {
        "q": q.strip(),
        "status": str(ids["status"] or ""),
        "area": str(ids["area"] or ""),
        "function": str(ids["function"] or ""),
        "instrument": str(ids["instrument"] or ""),
        "field": str(field_id or ""),
        "field_value": field_value.strip() if field_id else "",
        "unguarded": "1" if unguarded == "1" else "",
        "incomplete": lacking.value if lacking else "",
        "former": "1" if former == "1" else "",
        "on": day.isoformat() if day else "",
        "sort": sort,
        "per_page": per_page,
    }

    def url(**changes: object) -> str:
        """Builds a link to the list with the current filters and some parameters changed.

        :param changes: Parameters to set; ``page`` defaults to 1 when something else changes.
        :return: Path with query string.
        """
        merged = {**params, **changes}
        pairs = [(key, str(value)) for key, value in merged.items() if value not in ("", None)]
        if set(shown) != set(COLUMNS):
            pairs += [("cols", key) for key in shown]
        if merged.get("page", 1) != 1:
            pairs.append(("page", str(merged["page"])))
        return f"{base}?{urlencode(pairs)}" if pairs else base

    def sort_url(key: str) -> str:
        """Builds the link of a column header: first click ascending, second descending.

        :param key: Sort key of the column.
        :return: Link to the list.
        """
        return url(sort=f"-{key}" if sort == key else key)

    active = any(
        [
            q.strip(),
            *ids.values(),
            field_id,
            unguarded == "1",
            lacking,
            former == "1",
            day and day != today(),
        ]
    )
    status_choices = choices(db, ctx, ValueKind.STATUS, None) if can_write else []
    return templates.TemplateResponse(
        request,
        "mitglieder/people.html",
        {
            "ctx": ctx,
            "result": result,
            "pages": max(1, -(-result.total // result.per_page)),
            "base": base,
            "url": url,
            "sort_url": sort_url,
            "sort": sort,
            "query": q.strip(),
            "chosen": ids,
            "on": result.on,
            "active": bool(active),
            "columns": COLUMNS,
            "shown": shown,
            "page_sizes": service.PAGE_SIZES,
            "can_write": can_write,
            "next_number": next_member_number(db, account_scope(ctx)) if can_write else "",
            "status_choices": status_choices,
            # Start status proposed in the dialog: the first that means an active member (#1066)
            "default_status": next(
                (v.id for v in status_choices if v.meaning == StatusMeaning.ACTIVE), None
            ),
            "today": today(),
            # Bulk action (#712): the values to give or end, and the list as the user has it
            "bulk_statuses": choices(db, ctx, ValueKind.STATUS, None, True) if can_write else [],
            "bulk_areas": choices(db, ctx, ValueKind.AREA, None, True) if can_write else [],
            "leaving": LEFT,
            "return_to": url(page=result.page),
            "duplicates": take_duplicates(request, db, ctx) if can_write else [],
            "statuses": choices(db, ctx, ValueKind.STATUS, ids["status"]),
            "areas": choices(db, ctx, ValueKind.AREA, ids["area"]),
            "functions": choices(db, ctx, ValueKind.FUNCTION, ids["function"]),
            "instruments": list(db.scalars(select(Instrument).order_by(Instrument.sort_order))),
            # Custom fields (#716): the ones the viewer may see, the chosen one and its value
            "custom_fields": visible_fields,
            "field_choice": chosen_field,
            "field_value": field_value.strip() if chosen_field else "",
            "field_kind_labels": FIELD_KIND_LABELS,
            "unguarded": unguarded == "1",
            "incomplete": lacking.value if lacking else "",
            "can_fees": ctx.can(FEES),
            "former": former == "1",
        },
    )


def function_role_notes(
    db: DbSession, value_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, str]]]:
    """Names the role each function value gives, for the note under it on the person sheet (#714).

    :param db: Database session of the request.
    :param value_ids: Ids of the function values shown.
    :return: ``(role name, group name)`` by value id; a value without a role is missing.
    """
    if not value_ids:
        return {}
    rows = db.execute(
        select(RegisterValue.id, GroupRole.name, Group.name)
        .join(GroupRole, GroupRole.id == RegisterValue.role_id)
        .join(Group, Group.id == GroupRole.group_id)
        .where(RegisterValue.id.in_(value_ids))
    )
    return {value_id: [(role, group)] for value_id, role, group in rows}


@router.get("/{person_id}", response_class=HTMLResponse)
def person_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    user_q: Annotated[str, Query(max_length=100)] = "",
    rel_q: Annotated[str, Query(max_length=100)] = "",
) -> HTMLResponse:
    """Shows the master sheet of a person.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param user_q: Search text of the candidates in the dialog "Benutzer verbinden" (name only).
    :param rel_q: Search text of the people in the dialog "Beziehung hinzufügen" (#716).
    :param person_id: Id from the path.
    :return: Rendered page; the memo only with ``mitglieder.bearbeiten``.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        sheet = service.person_sheet(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise not_found() from error
    base = f"/g/{ctx.group.slug}/register/people"
    can_write = ctx.can(WRITE)
    histories = {
        "status": sheet.statuses,
        "areas": sheet.areas,
        "functions": sheet.functions,
        "instruments": sheet.instruments,
    }
    linked_user = db.get(User, sheet.person.user_id) if sheet.person.user_id else None
    open_link = access_links.open_link(db, sheet.person) if can_write else None
    user_q = user_q.strip()
    candidates = (
        user_link.candidate_users(db, ctx, user_q) if can_write and linked_user is None else []
    )
    rel_q = rel_q.strip()
    options: dict[str, list] = {}
    if can_write:
        options = {
            "status": choices(db, ctx, ValueKind.STATUS, None, True),
            "areas": choices(db, ctx, ValueKind.AREA, None, True),
            "functions": choices(db, ctx, ValueKind.FUNCTION, None, True),
            "instruments": list(db.scalars(select(Instrument).order_by(Instrument.sort_order))),
        }
    return templates.TemplateResponse(
        request,
        "mitglieder/person.html",
        {
            "timeline": build_timeline(histories, sheet.on),
            "options": options,
            "running": {key: [r for r in rows if r.current] for key, rows in histories.items()},
            "today": today(),
            "non_member": NON_MEMBER,
            # What a leaving ends besides the histories (#1224), for the hint of the status dialog
            "leaving": LEFT,
            "ending_fees": fees_ending_with(db, sheet.person) if can_write else [],
            # Fees that stay ended when a leaving is moved or deleted, by id of the status
            "ended_fees": periods.ended_fee_counts(db, [sheet.person.id]) if can_write else {},
            "ctx": ctx,
            "sheet": sheet,
            "person": sheet.person,
            "name": service.display_name(sheet.person),
            "base": base,
            "linked_user": linked_user,
            "open_link": open_link,
            "candidates": candidates,
            "waiting_hidden": user_link.waiting_hidden(db, ctx),
            "user_q": user_q,
            "can_write": can_write,
            # Which role a function gives, only for readers of the card index (#714)
            "function_roles": (
                function_role_notes(db, [row.value_id for row in sheet.functions])
                if ctx.can(READ)
                else {}
            ),
            # Roles a function gave that stay although it ended, because of the last owner (#714)
            "kept_roles": kept_roles(db, sheet.person, sheet.on) if can_write else [],
            "history_url": f"{base}/{sheet.person.id}/history" if can_write else None,
            "contact_labels": CONTACT_LABELS,
            "sharing_labels": SHARING_LABELS,
            "scope_labels": SCOPE_LABELS,
            "contact_rows": [*sheet.contacts, None] if can_write else [],
            # Dated consents (#715), seen by every reader, set by the keeper on a paper consent
            "consents": consent_rows(db, sheet.person),
            "consent_labels": CONSENT_LABELS,
            # Photo and custom fields (#716): what this viewer may see; restricted fields only
            # for the keeper
            "photo": photo_view(db, sheet.person, sees_all=can_write, user=linked_user),
            "field_rows": custom_fields.sheet_values(
                db, sheet.person, include_restricted=can_write
            ),
            "field_kind_labels": FIELD_KIND_LABELS,
            # Relations (#716): seen by every reader, changed by the keeper in the dialog
            "relations": relations.list_relations(db, sheet.person),
            "relation_options": relations.relation_options(db, account_scope(ctx))
            if can_write
            else [],
            # Honours (#717): every reader sees them, the keeper picks from the catalogue
            "honours": honours.person_honours(db, sheet.person),
            "honour_choices": honours.list_honours(db, account_scope(ctx), include_archived=False)
            if can_write
            else [],
            "honour_state_labels": STATE_LABELS,
            # Qualifications and teacher data (#718): every reader sees them, the keeper edits; the
            # hourly rate only with the fees right
            "qualifications": qualification_service.person_qualifications(db, sheet.person),
            "qualification_choices": [
                row.value
                for row in values.list_values(db, account_scope(ctx), ValueKind.QUALIFICATION)
                if not row.value.archived
            ]
            if can_write
            else [],
            "qualification_state_labels": QUALIFICATION_STATE_LABELS,
            "teacher": qualification_service.get_teacher(db, sheet.person),
            # Open loans of this person in the kinds the user may lend (#721)
            "loan_sections": person_loans(
                db,
                ctx,
                Recipient.of_register_person(sheet.person.id, service.display_name(sheet.person)),
            )[0],
            "can_fees": ctx.can(FEES),
            **_fee_values(db, request, ctx, sheet.person),
            "rel_q": rel_q,
            "rel_hits": relations.search_people(db, account_scope(ctx), rel_q, sheet.person.id)
            if can_write
            else [],
        },
    )


@router.get("/{person_id}/history", response_class=HTMLResponse)
def person_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a person, newest first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part, with the events of every group of the club (a person belongs to the
        club, the group of the request only decides who made the change).
    :raises HTTPException: 404 for a person of another club, 403 without ``mitglieder.bearbeiten``.
    """
    kind = person_history_kind(ctx)
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise not_found() from error
    return render_history(
        request,
        db,
        ctx,
        kind,
        person.id,
        url=f"/g/{ctx.group.slug}/register/people/{person.id}/history",
        event=event,
        page=page,
        per_page=per_page,
        group_ids=account_group_ids(db, account_scope(ctx)),
    )


@router.post("/{person_id}/history")
def add_person_correction(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a person; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param note: Text of the correction.
    :return: Redirect to the sheet.
    :raises HTTPException: 404 for a person of another club, 403 without ``mitglieder.bearbeiten``.
    """
    kind = person_history_kind(ctx, write=True)
    try:
        person = service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise not_found() from error
    if note.strip():
        add_correction(db, ctx, kind, person.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/register/people/{person.id}#verlauf", status.HTTP_303_SEE_OTHER
    )


def take_duplicates(request: Request, db: DbSession, ctx: GroupAccess) -> list[RegisterPerson]:
    """Takes the people a refused "create" named as possible duplicates out of the session.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context; only people of its club are returned.
    :return: The people by member number, empty when none were noted.
    """
    raw = request.session.pop(DUPLICATES_KEY, None) or []
    ids = []
    for item in raw:
        try:
            ids.append(uuid.UUID(item))
        except (ValueError, TypeError, AttributeError):
            continue
    if not ids:
        return []
    return list(
        db.scalars(
            select(RegisterPerson)
            .where(RegisterPerson.account_id == account_scope(ctx), RegisterPerson.id.in_(ids))
            .order_by(RegisterPerson.member_number)
        )
    )


def person_form(
    member_number: Annotated[str, Form(max_length=100)] = "",
    salutation: Annotated[str, Form(max_length=2000)] = "",
    first_name: Annotated[str, Form(max_length=2000)] = "",
    last_name: Annotated[str, Form(max_length=2000)] = "",
    birth_name: Annotated[str, Form(max_length=2000)] = "",
    birth_date: Annotated[str, Form(max_length=20)] = "",
    birth_place: Annotated[str, Form(max_length=2000)] = "",
    marital_status: Annotated[str, Form(max_length=2000)] = "",
    wedding_date: Annotated[str, Form(max_length=20)] = "",
    occupation: Annotated[str, Form(max_length=2000)] = "",
    street: Annotated[str, Form(max_length=2000)] = "",
    postal_code: Annotated[str, Form(max_length=2000)] = "",
    city: Annotated[str, Form(max_length=2000)] = "",
    district: Annotated[str, Form(max_length=2000)] = "",
    country: Annotated[str, Form(max_length=2000)] = "",
    remark: Annotated[str, Form(max_length=2000)] = "",
    memo: Annotated[str, Form(max_length=30000)] = "",
    gema_free: Annotated[str, Form(max_length=10)] = "",
    no_honours: Annotated[str, Form(max_length=10)] = "",
) -> dict[str, str]:
    """Collects the master data fields of the "create" and "edit" dialogs as sent.

    :return: The raw texts by field name; ``gema_free`` and ``no_honours`` are the texts of the
        check boxes (empty = off).
    """
    return {key: value for key, value in locals().items()}


PersonFields = Annotated[dict[str, str], Depends(person_form)]


def parse_values(raw: dict[str, str]) -> dict:
    """Turns the texts of a dialog into the values the service takes.

    :param raw: Output of ``person_form``.
    :return: Text fields as sent, dates as ``date`` or ``None``, the check boxes as bools.
    :raises service.RegisterPersonError: 422 for a date that is no ISO date.
    """
    values: dict = {key: raw[key] for key in FORM_TEXT if key in raw}
    for key in FORM_DATES:
        wrong = service.RegisterPersonError(_("Bitte ein gültiges Datum eingeben."), 422, field=key)
        values[key] = read_optional_day(raw.get(key, ""), wrong)
    for key in service.FLAGS:
        values[key] = bool(raw.get(key))
    return values


def parse_contacts(
    kinds: list[str], scopes: list[str], rows: list[str], remarks: list[str], sharings: list[str]
) -> list[dict]:
    """Zips the repeated contact fields into entries; lines without a value are dropped.

    :param kinds: Kind of each line.
    :param scopes: ``private`` or ``business`` of each line.
    :param rows: Value of each line.
    :param remarks: Remark of each line.
    :param sharings: Sharing level of each line.
    :return: Entries in the order of the lines, ready for ``clean_contacts``.
    """
    entries = []
    for index, value in enumerate(rows):
        if not value.strip():
            continue
        entries.append(
            {
                "kind": kinds[index] if index < len(kinds) else "",
                "scope": scopes[index] if index < len(scopes) else "",
                "value": value,
                "remark": remarks[index] if index < len(remarks) else "",
                "sharing": sharings[index] if index < len(sharings) else "",
            }
        )
    return entries


def refuse(
    request: Request,
    error: service.RegisterPersonError,
    target: str,
    names: Mapping[str, str] | None = None,
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast at its field, back to the page.

    :param request: Current request; the message is queued in its session.
    :param error: What the service refused.
    :param target: Path of the page with the dialog (the page the form was sent from).
    :param names: Name in the form by the name the service gives a field, where they differ.
    :return: Redirect with 303. Possible duplicates are noted in the session for the list page.
    """
    message = str(error) or _("Diese Auswahl gibt es nicht.")
    field = (names or {}).get(error.field, error.field)
    if error.duplicates:
        request.session[DUPLICATES_KEY] = [str(p.id) for p in error.duplicates]
        field = "confirm_duplicate"
    flash(request, message, "danger", field=field)
    return redirect_to(target)


@router.post("", response_model=None)
def create_person_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    fields: PersonFields,
    status_id: Annotated[str, Form(max_length=40)] = "",
    status_from: Annotated[str, Form(max_length=20)] = "",
    confirm_duplicate: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Adds a person from the dialog on the list, with an optional start status.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param fields: Master data as sent (``member_number`` empty = the next free one).
    :param status_id: Id of the start status, empty for none.
    :param status_from: Start of that status (ISO), today when empty.
    :param confirm_duplicate: Not empty to create although the same name and birth date exist.
    :return: Redirect to the new sheet; on a refusal back to the list with a toast.
    """
    target = f"/g/{ctx.group.slug}/register/people"
    try:
        values = parse_values(fields)
        wrong = service.RegisterPersonError(
            _("Bitte ein gültiges Datum eingeben."), 422, field="status_from"
        )
        status_day = read_optional_day(status_from, wrong)
        chosen = None
        if status_id.strip():
            chosen = parse_id(status_id)
            if chosen is None:
                raise service.RegisterPersonError("", 404, field="status_id")
        person = service.create_person(
            db,
            ctx,
            values,
            member_number=fields["member_number"],
            initial_status_id=chosen,
            initial_status_from=status_day,
            confirm_duplicate=bool(confirm_duplicate),
        )
    except service.RegisterPersonError as error:
        db.rollback()
        names = {"initial_status_id": "status_id", "initial_status_from": "status_from"}
        return refuse(request, error, target, names)
    db.commit()
    flash(request, _("Mitglied angelegt."))
    return redirect_to(f"{target}/{person.id}")


def writable_person(
    ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> RegisterPerson:
    """Loads the person of the path from the club of the group.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id from the path.
    :return: The person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        return service.find_person(db, account_scope(ctx), person_id)
    except service.RegisterPersonError as error:
        raise not_found() from error


@router.post("/{person_id}/edit", response_model=None)
def edit_person_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    fields: PersonFields,
) -> RedirectResponse:
    """Saves the master data of the dialog "Bearbeiten" (the contacts have their own dialog).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param fields: All master data fields as sent.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    try:
        changes = parse_values(fields)
        changes["member_number"] = fields["member_number"]
        service.update_person(db, ctx, person, changes)
    except service.RegisterPersonError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/{person_id}/contacts", response_model=None)
def edit_contacts_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    contact_kind: Annotated[list[str] | None, Form()] = None,
    contact_scope: Annotated[list[str] | None, Form()] = None,
    contact_value: Annotated[list[str] | None, Form()] = None,
    contact_remark: Annotated[list[str] | None, Form()] = None,
    contact_sharing: Annotated[list[str] | None, Form()] = None,
) -> RedirectResponse:
    """Replaces the contacts of a person by the lines of the dialog "Kontakte".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param contact_kind: Kind of each line.
    :param contact_scope: Private or business of each line.
    :param contact_value: Value of each line; lines without one are dropped.
    :param contact_remark: Remark of each line.
    :param contact_sharing: Sharing level of each line.
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    entries = parse_contacts(
        contact_kind or [],
        contact_scope or [],
        contact_value or [],
        contact_remark or [],
        contact_sharing or [],
    )
    try:
        service.update_person(db, ctx, person, {"contacts": entries})
    except service.RegisterPersonError as error:
        db.rollback()
        # The service counts the entries, the dialog its lines, also the empty ones
        lines = [line for line, value in enumerate(contact_value or []) if value.strip()]
        names = {
            f"contacts.{entry}.{part}": f"contact_{part}#{line}"
            for entry, line in enumerate(lines)
            for part in ("kind", "scope", "value", "remark", "sharing")
        }
        return refuse(request, error, target, names)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#kontakt")


@router.post("/{person_id}/consents", response_model=None)
def edit_consents_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    consent: Annotated[list[str] | None, Form()] = None,
) -> RedirectResponse:
    """Sets the consents of a person from a paper consent; the change is recorded with the keeper.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param consent: Keys of the consents that are checked; the rest are set to "not given".
    :return: Redirect to the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    checked = set(consent or [])
    set_consents(
        db, ctx, person, {kind: kind.value in checked for kind in ConsentKind}, by_member=False
    )
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"/g/{ctx.group.slug}/register/people/{person.id}#einwilligungen")


@router.get("/{person_id}/erasure", response_class=HTMLResponse)
def delete_check(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> HTMLResponse:
    """Tells the dialog what other modules hold about the person (#1152), loaded when it opens.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: Text, findings and buttons of the dialog.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    return templates.TemplateResponse(
        request,
        "mitglieder/_erasure_dialog.html",
        {
            "ctx": ctx,
            "erasing": False,
            "person": person,
            "name": service.display_name(person),
            "findings": look(db, ctx, person),
        },
    )


@router.post("/{person_id}/delete", response_model=None)
def delete_person_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    remove: RemoveField = [],  # noqa: B006 - FastAPI copies the default
) -> RedirectResponse:
    """Deletes a person who has nothing on loan; otherwise points to ending the membership.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param remove: What to delete altogether in other modules.
    :return: Redirect to the list; on a refusal back to the sheet with a red toast.
    :raises HTTPException: 404 for a person of another club.
    """
    person = writable_person(ctx, db, person_id)
    base = f"/g/{ctx.group.slug}/register/people"
    try:
        service.delete_person(db, ctx, person, request.app.state.settings, remove)
    except service.RegisterPersonError as error:
        db.rollback()
        # Not a refused entry of a form with values: the dialog has nothing to bring back
        flash(request, str(error), "danger", refused=False)
        return redirect_to(f"{base}/{person.id}")
    db.commit()
    flash(request, _("Mitglied gelöscht."))
    return redirect_to(base)


def _fee_values(db: DbSession, request: Request, ctx: GroupAccess, person: RegisterPerson) -> dict:
    """Builds the fee section of the sheet for who may see it and logs a look at bank data.

    :param db: Database session of the request.
    :param request: Current request.
    :param ctx: Group context.
    :param person: The person of the sheet.
    :return: The template values, empty without ``mitglieder.beitraege``.
    """
    if not ctx.can(FEES):
        return {}
    values = fee_context(db, request.app.state.settings, person)
    if values.get("bank") is not None:
        bank_log.record(db, ctx, bank_log.VIEW, person)
        db.commit()
    return values
