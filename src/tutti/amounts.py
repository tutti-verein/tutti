# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading amounts in euros the way people type them.

One place for all modules (#1013), so "1.000" means a thousand euros in every form. Each module
keeps its own checks (sign, size, decimals) and messages; here only the notation is unified. Only
text from people belongs here: a number that already is a ``Decimal`` (from the API) must not be
turned into text first, its "1.000" is one euro.
"""

import re

# A whole amount with dots between the thousands ("1.000", "12.500"). Without a leading zero, so
# "0.500" stays half a euro.
THOUSANDS = re.compile(r"[-+]?[1-9]\d{0,2}(\.\d{3})+")

# What may stand in or around an amount without changing it: the currency sign, spaces, and the
# no-break spaces that spreadsheets and PDFs put between groups of digits
_IGNORED = str.maketrans({"€": None, " ": None, "\u00a0": None, "\u202f": None, "\u2212": "-"})


def plain_amount(text: str) -> str:
    """Rewrites a typed amount in the notation ``Decimal`` reads.

    :param text: ``1.234,50``, ``1234,50``, ``1234.50``, ``1.000`` or ``12,50 €``.
    :return: The amount with a point for the decimals and without separators, empty for no text.
        Text that is no amount comes back as something ``Decimal`` refuses; that includes the
        English ``1,234.50``, which would otherwise be read as 1.23.
    """
    plain = text.strip().translate(_IGNORED)
    if "," in plain:
        whole, decimals = plain.split(",", 1)
        # A dot behind the comma is no German amount: left as it is, Decimal refuses the comma
        return plain if "." in decimals else f"{whole.replace('.', '')}.{decimals}"
    if THOUSANDS.fullmatch(plain):
        return plain.replace(".", "")
    return plain
