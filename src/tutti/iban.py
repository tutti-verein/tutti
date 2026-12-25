# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks and masks an IBAN, for every module that keeps bank data.

An IBAN is only stored encrypted (``data_crypto``), next to it the masked hint of ``iban_hint``.
Nothing here logs or stores anything.
"""

import re

# Lengths of an IBAN by country for the usual ones; others are only held to 15 to 34 characters
IBAN_LENGTHS = {
    "DE": 22,
    "AT": 20,
    "CH": 21,
    "LI": 21,
    "NL": 18,
    "BE": 16,
    "FR": 27,
    "IT": 27,
    "ES": 24,
    "LU": 20,
    "DK": 18,
    "PL": 28,
}
_IBAN_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")


def normalize_iban(text: str) -> str:
    """Removes spaces and writes an IBAN in capitals.

    :param text: What the user typed.
    :return: The IBAN without spaces.
    """
    return re.sub(r"\s+", "", text or "").upper()


def valid_iban(iban: str) -> bool:
    """Checks the shape, the length of the country and the check digits of an IBAN.

    :param iban: A normalized IBAN.
    :return: ``True`` when it is a plausible IBAN with correct check digits.
    """
    if not _IBAN_SHAPE.match(iban) or len(iban) < 15 or len(iban) > 34:
        return False
    expected = IBAN_LENGTHS.get(iban[:2])
    if expected is not None and len(iban) != expected:
        return False
    moved = iban[4:] + iban[:4]
    digits = "".join(str(int(char, 36)) for char in moved)
    return int(digits) % 97 == 1


def iban_hint(iban: str) -> str:
    """Builds the masked display of an IBAN: country, check digits hidden, last four digits.

    :param iban: A normalized IBAN.
    :return: For example ``DE•• •••• 3000``.
    """
    return f"{iban[:2]}•• •••• {iban[-4:]}"
