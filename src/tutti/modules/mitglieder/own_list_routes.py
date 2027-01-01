# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the lists a club makes for itself (#1439), below ``/g/{slug}/register/lists/own``.

``/new`` and ``/{id}/edit`` are the form (columns, filters, order, paper), ``/{id}`` the list with
the people of today, ``/{id}.csv`` and ``/{id}.pdf`` its downloads. The overview of all lists is in
``list_routes.py``. Opening needs ``mitglieder.lesen`` (the registry checks it with the module
switch), everything that changes a list ``mitglieder.bearbeiten``. A list of another club answers
404. What a list shows is decided in ``own_list_table.py``, the JSON routes are in
``own_lists_api.py``.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.filestore import content_disposition, file_store
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import Instrument, ListColumnKind, RegisterOwnList, ValueKind
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder import own_lists as service
from tutti.modules.mitglieder.access import WRITE, RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.list_pdf import load_sheet, render_list
from tutti.modules.mitglieder.own_list_table import build_table
from tutti.modules.mitglieder.own_lists import ColumnSpec, OwnListError
from tutti.modules.mitglieder.people_routes import choices, parse_id
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/lists/own", tags=["register"])

# What the select of a filter sends whose value is gone: the filter stays as it is
KEEP = "keep"
# Start of the value of a column that shows a custom field, followed by its id
FIELD_COLUMN = "field:"
# Columns a new list starts with
FIRST_COLUMNS = (ListColumnKind.NUMBER, ListColumnKind.NAME)


class OwnListForm(BaseModel):
    """The form of a list, as text; ``column`` and ``column_label`` have one entry per line."""

    name: str = ""
    description: str = ""
    query: str = ""
    status_id: str = ""
    area_id: str = ""
    function_id: str = ""
    instrument_id: str = ""
    field_id: str = ""
    field_value: str = ""
    unguarded: str = ""
    incomplete: str = ""
    former: str = ""
    age_from: str = ""
    age_to: str = ""
    birth_month: str = ""
    sort: str = "name"
    group_by: str = ""
    landscape: str = ""
    column: list[str] = []
    column_label: list[str] = []


@dataclass(frozen=True)
class ColumnLine:
    """A line of the columns in the form.

    :param choice: Value of the select, empty for a line nobody has filled in.
    :param label: Heading of an empty column.
    """

    choice: str = ""
    label: str = ""


def list_path(ctx: GroupContext, own: RegisterOwnList | None = None, tail: str = "") -> str:
    """Builds a path of the lists.

    :param ctx: Group context.
    :param own: A list, ``None`` for the overview of all lists.
    :param tail: What follows.
    :return: ``/g/<slug>/register/lists`` or ``…/own/<id><tail>``.
    """
    base = f"/g/{ctx.group.slug}/register/lists"
    return base if own is None else f"{base}/own/{own.id}{tail}"


def get_own_list(own_list_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> RegisterOwnList:
    """Loads the list of the path.

    :param own_list_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The list.
    :raises HTTPException: 404 for a list of another club.
    """
    try:
        return service.find_list(db, account_scope(ctx), own_list_id)
    except OwnListError:
        raise not_found() from None


OwnListByPath = Annotated[RegisterOwnList, Depends(get_own_list)]


def _number(text: str, field: str) -> int | None:
    """Reads a number of the form.

    :param text: What was typed.
    :param field: Name of the field.
    :return: The number, ``None`` for an empty field.
    :raises OwnListError: 422 for something else.
    """
    if not text.strip():
        return None
    try:
        return int(text)
    except ValueError as error:
        raise OwnListError(_("Bitte eine ganze Zahl eingeben."), 422, field) from error


def _lines(form: OwnListForm) -> list[ColumnLine]:
    """Reads the lines of the columns.

    :param form: The sent form.
    :return: The lines in order, those nobody filled in too.
    """
    labels = form.column_label + [""] * len(form.column)
    return [ColumnLine(choice, labels[place]) for place, choice in enumerate(form.column)]


def _spec(line: ColumnLine, place: int) -> ColumnSpec:
    """Reads one line of the columns.

    :param line: The line, filled in.
    :param place: Its place among the lines that are filled in.
    :return: The column.
    :raises OwnListError: 422 for a column that does not exist.
    """
    if line.choice.startswith(FIELD_COLUMN):
        return ColumnSpec(ListColumnKind.FIELD, parse_id(line.choice.removeprefix(FIELD_COLUMN)))
    try:
        return ColumnSpec(ListColumnKind(line.choice), label=line.label)
    except ValueError as error:
        raise OwnListError(
            _("Diese Auswahl gibt es nicht."), 422, f"columns.{place}.kind"
        ) from error


def _changes(form: OwnListForm, own: RegisterOwnList | None) -> dict:
    """Turns the form into the values the service takes.

    :param form: The sent form.
    :param own: The stored list, ``None`` for a new one.
    :return: The changes; a filter whose value is gone and that nobody touched is left out.
    :raises OwnListError: 422 for a number that is none or an unknown column.
    """
    changes: dict = {
        "name": form.name,
        "description": form.description,
        "query": form.query,
        "unguarded": bool(form.unguarded),
        "former": bool(form.former),
        "landscape": bool(form.landscape),
        "incomplete": form.incomplete,
        "age_from": _number(form.age_from, "age_from"),
        "age_to": _number(form.age_to, "age_to"),
        "birth_month": _number(form.birth_month, "birth_month"),
        "sort": form.sort,
        "group_by": form.group_by,
        "columns": [
            _spec(line, place)
            for place, line in enumerate([each for each in _lines(form) if each.choice])
        ],
    }
    for key in ("status_id", "area_id", "function_id", "instrument_id"):
        if getattr(form, key) != KEEP:
            changes[key] = parse_id(getattr(form, key))
    field_id = parse_id(form.field_id)
    # An option the field no longer has would be refused, so only a changed filter is sent on
    same = own is not None and (own.field_id, own.field_value) == (field_id, form.field_value)
    if form.field_id != KEEP and not same:
        changes["field_id"] = field_id
        if field_id is not None:
            changes["field_value"] = form.field_value
    return changes


def _placed(error: OwnListError, form: OwnListForm) -> OwnListError:
    """Moves a refused column to its line in the form, where lines nobody filled in count too.

    :param error: The refusal of the service.
    :param form: The sent form.
    :return: The refusal at the line of the form.
    """
    parts = (error.field or "").split(".")
    if len(parts) != 3 or parts[0] != "columns":
        return error
    filled = [place for place, line in enumerate(_lines(form)) if line.choice]
    place = filled[int(parts[1])]
    return OwnListError(str(error), error.status, f"columns.{place}.{parts[2]}")


def _stored_form(own: RegisterOwnList) -> OwnListForm:
    """Fills the form with a stored list.

    :param own: The list.
    :return: The form; columns whose field is gone are left out.
    """

    def filter_value(key: str) -> str:
        """Writes the value of the select of a filter.

        :param key: Key of ``service.FILTERS``.
        :return: The id, ``KEEP`` for a value that is gone, empty for no filter.
        """
        chosen = getattr(own, f"{key}_id")
        return str(chosen) if chosen else KEEP if getattr(own, f"{key}_name") else ""

    shown = [each for each in own.columns if each.kind != ListColumnKind.FIELD or each.field_id]
    return OwnListForm(
        name=own.name,
        description=own.description,
        query=own.query,
        status_id=filter_value("status"),
        area_id=filter_value("area"),
        function_id=filter_value("function"),
        instrument_id=filter_value("instrument"),
        field_id=filter_value("field"),
        field_value=own.field_value,
        unguarded="1" if own.unguarded else "",
        incomplete=own.incomplete,
        former="1" if own.former else "",
        age_from="" if own.age_from is None else str(own.age_from),
        age_to="" if own.age_to is None else str(own.age_to),
        birth_month="" if own.birth_month is None else str(own.birth_month),
        sort=own.sort,
        group_by=own.group_by or "",
        landscape="1" if own.landscape else "",
        column=[
            f"{FIELD_COLUMN}{each.field_id}" if each.kind == ListColumnKind.FIELD else each.kind
            for each in shown
        ],
        column_label=[each.label if each.kind == ListColumnKind.BLANK else "" for each in shown],
    )


def _form_page(
    request: Request,
    db: DbSession,
    ctx: GroupContext,
    own: RegisterOwnList | None,
    form: OwnListForm,
    error: OwnListError | None = None,
) -> HTMLResponse:
    """Renders the form of a list.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context.
    :param own: The stored list, ``None`` for a new one.
    :param form: What stands in the fields.
    :param error: Why the entry was refused, ``None`` when the page is opened.
    :return: The page, with the status of the error.
    """
    viewer = service.viewer_of(ctx)
    lines = _lines(form)
    if not lines or lines[-1].choice:
        # So a column can be added without the script too
        lines.append(ColumnLine())
    return templates.TemplateResponse(
        request,
        "mitglieder/own_list_form.html",
        {
            "ctx": ctx,
            "own": own,
            "form": form,
            "lines": lines,
            "errors": errors_at(_placed(error, form) if error else None),
            "missing": service.findings(db, own, viewer).texts if own else (),
            "keep": KEEP,
            "field_column": FIELD_COLUMN,
            "column_labels": {
                kind.value: label
                for kind, label in service.COLUMN_LABELS.items()
                if kind != ListColumnKind.FIELD
            },
            "custom_fields": custom_fields.list_fields(
                db, account_scope(ctx), include_restricted=viewer.restricted
            ),
            "options": {
                "status": choices(db, ctx, ValueKind.STATUS, parse_id(form.status_id)),
                "area": choices(db, ctx, ValueKind.AREA, parse_id(form.area_id)),
                "function": choices(db, ctx, ValueKind.FUNCTION, parse_id(form.function_id)),
                "instrument": db.scalars(select(Instrument).order_by(Instrument.sort_order)).all(),
            },
            "filters": service.FILTERS,
            "incomplete_labels": {
                key.value: label
                for key, label in service.INCOMPLETE_LABELS.items()
                if viewer.fees or key == service.Incomplete.CONTACTS or key == form.incomplete
            },
            "months": service.month_names(),
            "sorts": service.SORTS,
            "groupings": {key.value: label for key, label in service.GROUPING_LABELS.items()},
            "limits": {
                "name": service.MAX_NAME,
                "description": service.MAX_DESCRIPTION,
                "query": service.MAX_QUERY,
                "label": service.MAX_LABEL,
                "columns": service.MAX_COLUMNS,
                "age": service.MAX_AGE,
            },
            "action": list_path(ctx, own, "/edit") if own else f"{list_path(ctx)}/own",
            "back": list_path(ctx, own),
        },
        status_code=error.status if error else status.HTTP_200_OK,
    )


@router.get("/new", response_class=HTMLResponse)
def new_own_list(request: Request, ctx: RegisterWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the form of a new list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :return: The form, with number and name as its first columns.
    """
    form = OwnListForm(column=[kind.value for kind in FIRST_COLUMNS])
    return _form_page(request, db, ctx, None, form)


@router.post("", response_model=None)
def create_own_list(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    form: Annotated[OwnListForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Makes a list and opens it.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the list, or the form with the message and what was typed.
    """
    try:
        own = service.create_list(
            db, account_scope(ctx), _changes(form, None), service.viewer_of(ctx)
        )
    except OwnListError as error:
        db.rollback()
        return _form_page(request, db, ctx, None, form, error)
    db.commit()
    flash(request, _("Liste gespeichert."))
    return redirect_to(list_path(ctx, own))


@router.get("/{own_list_id}.csv", response_class=Response)
def own_list_csv(ctx: GroupAccess, db: DbSession, own: OwnListByPath) -> Response:
    """Sends a list as CSV for spreadsheets and mail merge.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: The CSV (semicolon, UTF-8 with byte order mark), a grouping as its first column.
    """
    table = build_table(db, own, service.viewer_of(ctx))
    return Response(
        lists.to_csv(table).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition("attachment", f"{own.name}.csv")},
    )


@router.get("/{own_list_id}.pdf", response_class=Response)
def own_list_pdf(request: Request, ctx: GroupAccess, db: DbSession, own: OwnListByPath) -> Response:
    """Sends a list as PDF in the print design of the group.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: The PDF, upright or across as the list says.
    """
    table = build_table(db, own, service.viewer_of(ctx))
    sheet = load_sheet(ctx.group, file_store(request.app.state.settings), table)
    return Response(
        render_list(sheet),
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition("attachment", f"{own.name}.pdf")},
    )


@router.get("/{own_list_id}", response_class=HTMLResponse)
def own_list_page(
    request: Request, ctx: GroupAccess, db: DbSession, own: OwnListByPath
) -> HTMLResponse:
    """Shows a list with the people of today.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: The page.
    """
    viewer = service.viewer_of(ctx)
    found = service.findings(db, own, viewer)
    return templates.TemplateResponse(
        request,
        "mitglieder/own_list.html",
        {
            "ctx": ctx,
            "own": own,
            "table": build_table(db, own, viewer),
            "filter_texts": service.filter_texts(db, own, found),
            "blocked": found.blocked,
            "can_write": ctx.can(WRITE),
            "base": list_path(ctx),
            "page": list_path(ctx, own),
        },
    )


@router.get("/{own_list_id}/edit", response_class=HTMLResponse)
def edit_own_list(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, own: OwnListByPath
) -> HTMLResponse:
    """Shows the form of a stored list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: The form.
    """
    return _form_page(request, db, ctx, own, _stored_form(own))


@router.post("/{own_list_id}/edit", response_model=None)
def update_own_list(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    own: OwnListByPath,
    form: Annotated[OwnListForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Saves a list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param own: List from the path.
    :param form: The sent form.
    :return: Redirect to the list, or the form with the message and what was typed.
    :raises HTTPException: 404 when somebody has just deleted the list.
    """
    try:
        service.update_list(db, own, _changes(form, own), service.viewer_of(ctx))
    except OwnListError as error:
        db.rollback()
        if error.status == 404:
            # Deleted by somebody else in the meantime
            raise not_found() from error
        return _form_page(request, db, ctx, own, form, error)
    db.commit()
    flash(request, _("Liste gespeichert."))
    return redirect_to(list_path(ctx, own))


@router.post("/{own_list_id}/copy", response_model=None)
def copy_own_list(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, own: OwnListByPath
) -> RedirectResponse:
    """Copies a list and opens the form of the copy.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: Redirect to the form, or back to the list with a toast.
    """
    try:
        copy = service.copy_list(db, own, service.viewer_of(ctx))
    except OwnListError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(list_path(ctx, own))
    db.commit()
    flash(request, _("Liste kopiert."))
    return redirect_to(list_path(ctx, copy, "/edit"))


@router.post("/{own_list_id}/delete", response_model=None)
def delete_own_list(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, own: OwnListByPath
) -> RedirectResponse:
    """Deletes a list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param own: List from the path.
    :return: Redirect to the overview of the lists, with a toast.
    """
    service.delete_list(db, own)
    db.commit()
    flash(request, _("Liste gelöscht."))
    return redirect_to(list_path(ctx))
