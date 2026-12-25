# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the relations of a master sheet (#716): add and remove.

They lie below ``/g/{slug}/register/people/{id}/relations``.

The section "Beziehungen" of the sheet is drawn by ``people_routes.person_page``; these routes only
change data and need ``mitglieder.bearbeiten`` (the registry checks the module and the read right
first). The dialog adds a relation to a person found by name (the search is a plain GET of the
sheet, ``rel_q``) or creates a person outside the club with the status "Extern" on the spot. A
refused entry opens the dialog again (``modal-retry.js``). A person or relation of another club
answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.mitglieder import relations as service
from tutti.modules.mitglieder.access import RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person

router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/relations", tags=["register"])


def parse_choice(raw: str) -> tuple[uuid.UUID, service.Side]:
    """Reads the option of the kind select, ``<kind id>:<side>``.

    :param raw: Form value.
    :return: The kind id and the side.
    :raises RelationError: 422 for text that is neither.
    """
    kind_text, _sep, side = raw.partition(":")
    try:
        kind_id = uuid.UUID(kind_text)
    except ValueError as error:
        raise service.RelationError(
            _("Bitte wähle eine Beziehungsart."), 422, field="kind"
        ) from error
    if side not in service.SIDES:
        raise service.RelationError(_("Bitte wähle eine Beziehungsart."), 422, field="kind")
    return kind_id, side  # type: ignore[return-value]


@router.post("", response_model=None)
def add_relation_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    kind: Annotated[str, Form(max_length=80)] = "",
    other_id: Annotated[str, Form(max_length=40)] = "",
    new_first_name: Annotated[str, Form(max_length=120)] = "",
    new_last_name: Annotated[str, Form(max_length=120)] = "",
    new_contact_kind: Annotated[str, Form(max_length=20)] = "",
    new_contact_value: Annotated[str, Form(max_length=255)] = "",
) -> RedirectResponse:
    """Adds a relation to a person that was found, or to a new external person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param kind: Option of the select, ``<kind id>:<name|reverse>``.
    :param other_id: Id of the person found by the search, empty to create a new one.
    :param new_first_name: First name of the new external person.
    :param new_last_name: Last name of the new external person.
    :param new_contact_kind: Kind of the one contact of the new person.
    :param new_contact_value: The number or address of that contact.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = f"/g/{ctx.group.slug}/register/people/{person.id}"
    try:
        kind_id, side = parse_choice(kind)
        if other_id.strip():
            try:
                other_uuid = uuid.UUID(other_id.strip())
            except ValueError as error:
                raise service.RelationError(
                    _("Bitte wähle eine Person."), 422, field="other_id"
                ) from error
            # RelationError is a ValueError too, so the lookup stays outside the try above
            other = service.find_other(db, ctx, other_uuid)
        elif new_first_name.strip() or new_last_name.strip():
            other = service.create_external(
                db,
                ctx,
                person,
                new_first_name,
                new_last_name,
                contact_kind=new_contact_kind.strip(),
                contact_value=new_contact_value,
            )
        else:
            raise service.RelationError(
                _("Wähle eine Person oder lege eine neue an."), 422, field="other_id"
            )
        service.add_relation(db, ctx, person, other, kind_id, side)
    except service.RelationError as error:
        db.rollback()
        if error.status == 404:
            # A person, kind or relation of another club looks like one that does not exist
            raise not_found() from error
        # One select of the form holds both, the kind and its side
        field = "kind" if error.field in ("kind_id", "label") else error.field
        flash(request, str(error) or _("Diese Auswahl gibt es nicht."), "danger", field=field)
        return redirect_to(f"{target}#beziehungen")
    except RegisterPersonError as error:
        # The new external person was refused, for example a bad contact
        db.rollback()
        field = f"new_{error.field}" if error.field else None
        flash(request, str(error) or _("Diese Auswahl gibt es nicht."), "danger", field=field)
        return redirect_to(f"{target}#beziehungen")
    db.commit()
    flash(request, _("Beziehung hinzugefügt."))
    return redirect_to(f"{target}#beziehungen")


@router.post("/{relation_id}/delete", response_model=None)
def remove_relation_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    relation_id: uuid.UUID,
) -> RedirectResponse:
    """Removes a relation; the other person stays in the card index.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person of the sheet.
    :param relation_id: Id of the relation.
    :return: Redirect to the section on the sheet, with a toast.
    :raises HTTPException: 404 for a person or relation of another club or not of this person.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        service.remove_relation(db, ctx, person, relation_id)
    except (RegisterPersonError, service.RelationError) as error:
        db.rollback()
        raise not_found() from error
    db.commit()
    flash(request, _("Beziehung entfernt."))
    return redirect_to(f"/g/{ctx.group.slug}/register/people/{person.id}#beziehungen")
