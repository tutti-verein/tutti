# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route of the consents a keeper sets below ``/api/v1/g/{slug}/register/people/{id}/consents``
(#715).

A person gives their consents on their own sheet (``own_api.py``); on a paper consent the keeper
(``mitglieder.bearbeiten``) enters them in his own name, the change is recorded with his name and
writes an event to the history. Reading the consents is part of the master sheet. A person of
another club answers 404 like an unknown one.
"""

import uuid

from fastapi import APIRouter

from tutti.db import DbSession
from tutti.modules.mitglieder import people as people_service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.consent_models import ConsentChanges, ConsentOut, consents_out
from tutti.modules.mitglieder.consents import consent_rows, set_consents
from tutti.modules.mitglieder.people_api import refuse

router = APIRouter(prefix="/api/v1/g/{slug}/register/people", tags=["register"])


@router.put("/{person_id}/consents", response_model=list[ConsentOut])
def put_consents(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: ConsentChanges
) -> list[ConsentOut]:
    """Sets consents of a person, for example from a paper consent.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The consents to change.
    :return: All four consents after the change.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        person = people_service.find_person(db, account_scope(ctx), person_id)
    except people_service.RegisterPersonError as error:
        raise refuse(error) from error
    set_consents(db, ctx, person, body.as_changes(), by_member=False)
    db.commit()
    return consents_out(consent_rows(db, person))
