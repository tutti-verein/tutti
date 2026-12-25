# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the custom fields (#716): the admin page "Eigene Felder" and the values on a sheet.

``/g/{slug}/register/fields`` lists the fields of the club with their kind, visibility and number
of values and, for whoever may set the module up (``mitglieder.einrichten``, 403 without), has the
modals to create, change, move and delete a field (deleting removes its values and asks first). The
page is part of the administration (``admin_nav`` of the module). ``POST
/g/{slug}/register/people/{id}/fields`` saves the values of a sheet from its modal "Eigene Felder",
for ``mitglieder.bearbeiten``. A refused entry comes back as a red toast and opens the modal again
(``modal-retry.js``). The rules live in ``fields.py``; a field or person of another club
answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import FieldKind, FieldVisibility, RegisterField
from tutti.modules.mitglieder import fields as service
from tutti.modules.mitglieder.access import RegisterSetupAccess, RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/fields", tags=["register"])
values_router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/fields", tags=["register"])

KIND_LABELS = {
    FieldKind.TEXT: _l("Text"),
    FieldKind.NUMBER: _l("Zahl"),
    FieldKind.DATE: _l("Datum"),
    FieldKind.BOOL: _l("Ja oder nein"),
    FieldKind.CHOICE: _l("Auswahl"),
}
VISIBILITY_LABELS = {
    FieldVisibility.READ: _l("Alle, die die Kartei lesen"),
    FieldVisibility.EDIT: _l("Nur wer Mitglieder bearbeiten darf"),
}


def base_path(ctx: RegisterSetupAccess) -> str:
    """Builds the path of the page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/fields``.
    """
    return f"/g/{ctx.group.slug}/register/fields"


def get_field(field_id: uuid.UUID, ctx: RegisterSetupAccess, db: DbSession) -> RegisterField:
    """Loads the field of the path from the club of the group.

    :param field_id: Id from the path.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The field.
    :raises HTTPException: 404 for a field of another club.
    """
    try:
        return service.find_field(db, account_scope(ctx), field_id)
    except service.RegisterFieldError as error:
        raise not_found() from error


FieldByPath = Annotated[RegisterField, Depends(get_field)]


def choice_lines(text: str) -> list[str]:
    """Splits the options of a choice field, one per line.

    :param text: Content of the textarea.
    :return: The lines, without blank ones.
    """
    return [line for line in text.splitlines() if line.strip()]


def refuse(
    request: Request, error: service.RegisterFieldError, target: str, field: str | None = None
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path to go back to.
    :param field: Form field to show the message at; the error's own field when ``None``.
    :return: Redirect with 303.
    """
    flash(
        request,
        str(error) or _("Diese Auswahl gibt es nicht."),
        "danger",
        # A choice names its line, the form has one field for all of them
        field=field or (error.field or "").partition(".")[0] or None,
    )
    return redirect_to(target)


@router.get("", response_class=HTMLResponse)
def list_fields_page(request: Request, ctx: RegisterSetupAccess, db: DbSession) -> HTMLResponse:
    """Shows the custom fields of the club with their usage.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/fields.html",
        {
            "ctx": ctx,
            "rows": service.field_rows(db, account_scope(ctx)),
            "base": base_path(ctx),
            "kind_labels": KIND_LABELS,
            "visibility_labels": VISIBILITY_LABELS,
        },
    )


@router.post("", response_model=None)
def create_field_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    name: Annotated[str, Form(max_length=2000)] = "",
    kind: Annotated[str, Form(max_length=20)] = "text",
    choices: Annotated[str, Form(max_length=20000)] = "",
    visibility: Annotated[str, Form(max_length=20)] = "lesen",
) -> RedirectResponse:
    """Adds a field at the end of the list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param name: Name as entered.
    :param kind: Kind of the values.
    :param choices: Options of a choice field, one per line.
    :param visibility: ``lesen`` or ``bearbeiten``.
    :return: Redirect to the list with a toast.
    """
    target = base_path(ctx)
    try:
        try:
            parsed = FieldKind(kind), FieldVisibility(visibility)
        except ValueError:
            raise service.RegisterFieldError(_("Unbekannte Art oder Sichtbarkeit."), 422) from None
        field = service.create_field(
            db,
            account_scope(ctx),
            name,
            parsed[0],
            choices=choice_lines(choices),
            visibility=parsed[1],
        )
    except service.RegisterFieldError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("„%(name)s“ angelegt.") % {"name": field.name})
    return redirect_to(f"{target}#field-{field.id}")


@router.post("/{field_id}", response_model=None)
def update_field_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    field: FieldByPath,
    name: Annotated[str, Form(max_length=2000)] = "",
    choices: Annotated[str, Form(max_length=20000)] = "",
    visibility: Annotated[str, Form(max_length=20)] = "lesen",
) -> RedirectResponse:
    """Renames a field and changes its options or visibility.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param field: Field from the path.
    :param name: New name.
    :param choices: Options of a choice field, one per line.
    :param visibility: ``lesen`` or ``bearbeiten``.
    :return: Redirect to the list with a toast.
    """
    target = base_path(ctx)
    try:
        try:
            wanted = FieldVisibility(visibility)
        except ValueError:
            raise service.RegisterFieldError(_("Unbekannte Sichtbarkeit."), 422) from None
        changes: dict = {"name": name, "visibility": wanted}
        if field.kind == FieldKind.CHOICE:
            changes["choices"] = choice_lines(choices)
        service.update_field(db, field, changes)
    except service.RegisterFieldError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#field-{field.id}")


@router.post("/{field_id}/move", response_model=None)
def move_field_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    field: FieldByPath,
    direction: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Moves a field one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param field: Field from the path.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the list.
    """
    target = base_path(ctx)
    ids = [row.field.id for row in service.field_rows(db, field.account_id)]
    index = ids.index(field.id)
    other = index - 1 if direction == "up" else index + 1
    if direction not in ("up", "down") or not 0 <= other < len(ids):
        flash(request, _("Dort geht es nicht weiter."), "danger", refused=False)
        return redirect_to(target)
    ids[index], ids[other] = ids[other], ids[index]
    service.reorder_fields(db, field.account_id, ids)
    db.commit()
    return redirect_to(f"{target}#field-{field.id}")


@router.post("/{field_id}/delete", response_model=None)
def delete_field_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, field: FieldByPath
) -> RedirectResponse:
    """Deletes a field with all its values.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param field: Field from the path.
    :return: Redirect to the list with a toast.
    """
    name = field.name
    service.delete_field(db, field)
    db.commit()
    flash(request, _("„%(name)s“ gelöscht.") % {"name": name})
    return redirect_to(base_path(ctx))


@values_router.post("", response_model=None)
def save_values_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    form: SubmittedForm,
) -> RedirectResponse:
    """Saves the values of the modal "Eigene Felder" of a sheet.

    The form has one entry ``field_<id>`` per field the keeper may see; a field not named stays as
    it is, an empty entry removes the value.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :param form: The form as sent, because the fields differ per club.
    :return: Redirect to the sheet with a toast; a refused value opens the modal again.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    values: dict[uuid.UUID, str | None] = {}
    for key, raw in form.multi_items():
        if not key.startswith("field_") or not isinstance(raw, str):
            continue
        try:
            values[uuid.UUID(key.removeprefix("field_"))] = raw
        except ValueError:
            continue
    # A yes/no field is a select with an empty choice, so every field arrives as text
    try:
        service.set_values(db, ctx, person, values)
    except service.RegisterFieldError as error:
        db.rollback()
        # The form names its fields differently from the API
        name = (error.field or "").replace(service.VALUES_KEY, "field_")
        return refuse(request, error, f"{target}#eigene-felder", name)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#eigene-felder")
