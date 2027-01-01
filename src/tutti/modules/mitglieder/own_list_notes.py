# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tells the lists of a club what a value or custom field was called that is about to go (#1439).

A list keeps the name of what it filters by next to the id. The id is emptied by the database when
the value goes, the name stays, so the list can say what is missing. Values and fields may have
been renamed since the list was saved, so the name is written once more right before they are
deleted. In a file of its own because the value lists and the fields call it, and ``own_lists.py``
needs both.
"""

from sqlalchemy import update
from sqlalchemy.orm import Session

from tutti.groups.account_lock import stay_in_account
from tutti.i18n import _
from tutti.models import (
    FieldVisibility,
    RegisterField,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterValue,
)


def note_value(db: Session, value: RegisterValue) -> None:
    """Writes the last name of a status, area or function into the lists that filter by it.

    :param db: Database session.
    :param value: The value about to be deleted.
    """
    stay_in_account(db, value.account_id)
    for own_id, name in (
        (RegisterOwnList.status_id, "status_name"),
        (RegisterOwnList.area_id, "area_name"),
        (RegisterOwnList.function_id, "function_name"),
    ):
        db.execute(update(RegisterOwnList).where(own_id == value.id).values({name: value.name}))


def note_field(db: Session, field: RegisterField) -> None:
    """Writes the last name of a custom field into the lists that filter by it or show it.

    A field only editors see does not exist for readers, who open the same lists, so its name is
    not written down, and the value the list looks for goes with it.

    :param db: Database session.
    :param field: The field about to be deleted.
    """
    stay_in_account(db, field.account_id)
    hidden = field.visibility == FieldVisibility.EDIT
    name = _("Feld nur für Bearbeiter") if hidden else field.name
    noted = {"field_name": name} | ({"field_value": ""} if hidden else {})
    db.execute(update(RegisterOwnList).where(RegisterOwnList.field_id == field.id).values(noted))
    db.execute(
        update(RegisterOwnListColumn)
        .where(RegisterOwnListColumn.field_id == field.id)
        .values(label=name)
    )
