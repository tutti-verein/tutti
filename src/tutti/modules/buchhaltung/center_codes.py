# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codes and names of cost centers (#693), shared by the services and the events."""

import re
from collections.abc import Collection

# What DATEV accepts as the code of a cost center
CODE_PATTERN = re.compile(r"[A-Za-z0-9$&%*+\-/]{1,36}")
UMLAUTS = str.maketrans({"Ä": "AE", "Ö": "OE", "Ü": "UE", "ẞ": "SS"})
# Longest name of a cost center, as the column holds it; the name of a group may be longer
NAME_LENGTH = 200
# Leaves room for a number at the end
MAX_BASE = 30


def free_code(taken: Collection[str], wanted: str) -> str:
    """Makes a code DATEV accepts out of a name or slug.

    :param taken: Codes of the club; capital and small letters count as the same.
    :param wanted: Name or slug.
    :return: A free code in capital letters, with a number at the end when needed.
    """
    replaced = wanted.upper().translate(UMLAUTS)
    taken = {code.upper() for code in taken}
    base = re.sub(r"[^A-Z0-9]+", "-", replaced)[:MAX_BASE].strip("-") or "KST"
    code, number = base, 1
    while code in taken:
        number += 1
        code = f"{base}-{number}"
    return code
