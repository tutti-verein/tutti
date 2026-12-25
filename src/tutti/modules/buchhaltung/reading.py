# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading what people type into the forms of the books (#693).

Apart from the answers (``answers.py``), so the services can read an amount from a search field
without knowing the pages.
"""

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from tutti import forms
from tutti.amounts import plain_amount
from tutti.i18n import _
from tutti.modules.buchhaltung.errors import AccountingError


def read_choice[T: StrEnum](kind: type[T], text: str, field: str) -> T:
    """Reads a value of a select.

    :param kind: The enumeration.
    :param text: What the form sent.
    :param field: Name of the field.
    :return: The value.
    :raises AccountingError: For anything else.
    """
    try:
        return kind(text)
    except ValueError as error:
        raise AccountingError(_("Bitte wähle einen Eintrag aus der Liste."), field=field) from error


def read_optional[T: StrEnum](kind: type[T], text: str, field: str) -> T | None:
    """Reads a value of a select that may be empty.

    :param kind: The enumeration.
    :param text: What the form sent.
    :param field: Name of the field.
    :return: The value, ``None`` for an empty one.
    :raises AccountingError: For anything else.
    """
    return read_choice(kind, text, field) if text else None


def read_id(text: str, field: str) -> uuid.UUID:
    """Reads the id of an object chosen in a select.

    :param text: What the form sent.
    :param field: Name of the field.
    :return: The id.
    :raises AccountingError: When nothing was chosen.
    """
    try:
        return uuid.UUID(text)
    except ValueError as error:
        raise AccountingError(_("Bitte wähle einen Eintrag aus der Liste."), field=field) from error


def read_day(text: str, field: str) -> date:
    """Reads a day.

    :param text: What the date field sent.
    :param field: Name of the field.
    :return: The day.
    :raises AccountingError: For no or no real day.
    """
    return forms.read_day(
        text, AccountingError(_("Bitte ein gültiges Datum eingeben."), field=field)
    )


def read_number(text: str, field: str) -> int:
    """Reads a whole number.

    :param text: What the form sent.
    :param field: Name of the field.
    :return: The number.
    :raises AccountingError: For anything else.
    """
    if not (text.isascii() and text.isdigit()) or len(text) > 9:
        raise AccountingError(_("Bitte gib eine ganze Zahl ein."), field=field)
    return int(text)


def read_amount(text: str, field: str) -> Decimal:
    """Reads an amount in euros the way people type it.

    :param text: ``1.234,56``, ``1234,56``, ``1234.56`` or ``1.234``, a minus sign in front.
    :param field: Name of the field.
    :return: The amount; the service checks its size and sign.
    :raises AccountingError: When it is no number.
    """
    try:
        amount = Decimal(plain_amount(text))
    except InvalidOperation as error:
        raise AccountingError(
            _("Bitte gib einen Betrag in Euro und Cent ein."), field=field
        ) from error
    if not amount.is_finite():
        raise AccountingError(_("Bitte gib einen Betrag in Euro und Cent ein."), field=field)
    return amount
