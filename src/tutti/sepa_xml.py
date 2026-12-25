# SPDX-License-Identifier: AGPL-3.0-or-later
"""What every SEPA file for the bank has in common: credit transfers and direct debits (#699, #720).

The rules are those of the Deutsche Kreditwirtschaft (Anlage 3 of the DFÜ-Abkommen): names have at
most 70 characters, the purpose 140, and only the characters of ``clean`` are allowed. A file is
named by a reference of our own, the bank gives it back on the statement.
"""

import re
import secrets
import unicodedata
from xml.etree import ElementTree

from tutti.clock import today

NAME_LENGTH = 70
PURPOSE_LENGTH = 140
# How the reference of every file starts, so the statement of the bank gives it away
REFERENCE_PREFIX = "TUTTI-"
# Letters and digits nobody mixes up on a printed statement
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# Everything but the umlauts banks may convert, which the check of the payee's name copes with
_FORBIDDEN = re.compile(r"[^A-Za-z0-9ÄÖÜäöüß':?,\-(+.)/&* ]")


def new_reference() -> str:
    """Makes the reference of a file.

    :return: Such as ``TUTTI-270115-7KQ2M9XA``; the day is that of today.
    """
    code = "".join(secrets.choice(_ALPHABET) for _index in range(8))
    return f"{REFERENCE_PREFIX}{today():%y%m%d}-{code}"


def clean(text: str, limit: int) -> str:
    """Reduces a text to the characters a bank has to take.

    :param text: The text.
    :param limit: Longest text.
    :return: Accents gone, everything else unknown as a blank, never empty.
    """
    kept = []
    # An umlaut may come as a letter and its dots, which would be two characters
    for char in unicodedata.normalize("NFC", text):
        if not _FORBIDDEN.match(char):
            kept.append(char)
            continue
        plain = "".join(
            part for part in unicodedata.normalize("NFKD", char) if not unicodedata.combining(part)
        )
        kept.append(_FORBIDDEN.sub(" ", plain) or " ")
    return " ".join("".join(kept).split())[:limit].strip() or "-"


def add(parent: ElementTree.Element, path: str, text: str) -> ElementTree.Element:
    """Adds an element below others that are made on the way.

    :param parent: Where to start.
    :param path: Names from there, ``/`` between them.
    :param text: Content of the last one.
    :return: The last one.
    """
    for name in path.split("/"):
        parent = ElementTree.SubElement(parent, name)
    parent.text = text
    return parent
