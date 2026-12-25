# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks of entered values that the money pages of an event share (#698, #1005).

Apart from ``cash.py`` and ``drinks.py``, because the module spec loads the copies of the drinks
(``drink_copies.py``) and must not import anything that needs the module registry.
"""

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import Group
from tutti.modules.organisation.service import PlanningError

# More euros than any festival takes in; a larger amount is a typing error
MAX_AMOUNT = Decimal("9999999.99")
CENTS = Decimal("0.01")


def lock_group(db: Session, group_id: uuid.UUID) -> None:
    """Locks the group before anything else, like every upload does.

    :param db: Database session.
    :param group_id: The group.
    """
    db.execute(select(Group.id).where(Group.id == group_id).with_for_update(key_share=True))


def required_text(value: str, field_name: str, label: str, limit: int) -> str:
    """Trims a text that must not be empty.

    :param value: The text.
    :param field_name: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text.
    :raises PlanningError: When it is empty or too long.
    """
    value = value.strip()
    if not value:
        raise PlanningError(_("{label} fehlt.").format(label=label), field_name)
    return short_text(value, field_name, label, limit)


def short_text(value: str, field_name: str, label: str, limit: int) -> str:
    """Trims a text and checks its length.

    :param value: The text.
    :param field_name: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text, may be empty.
    :raises PlanningError: When it is too long.
    """
    value = value.strip()
    if len(value) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field_name,
        )
    return value


def checked_amount(value: Decimal, field_name: str, *, positive: bool = False) -> Decimal:
    """Checks an amount.

    :param value: Euros.
    :param field_name: Form field for the message.
    :param positive: Whether zero is refused as well.
    :return: The amount with cents.
    :raises PlanningError: For a negative one, too many decimals or a sum no register holds.
    """
    if not value.is_finite() or value < 0 or value > MAX_AMOUNT:
        raise PlanningError(_("Bitte einen gültigen Betrag angeben."), field_name)
    if value != value.quantize(CENTS):
        raise PlanningError(_("Beträge haben höchstens zwei Nachkommastellen."), field_name)
    if positive and not value:
        raise PlanningError(_("Der Betrag muss größer als 0 sein."), field_name)
    return value.quantize(CENTS)
