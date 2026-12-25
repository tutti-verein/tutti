# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fingerprint of the content of an object, used as its version (#1083, #1111).

It needs no column and changes only with the content it is made of, so a client notices that
somebody else saved. The API compares it in ``tutti.api.versions``.
"""

import hashlib
import json
from typing import Any


def fingerprint(content: Any) -> str:
    """Condenses content into an opaque version.

    :param content: Lists, dicts and plain values; anything else counts with its ``str()``.
    :return: 16 hex characters, equal for equal content.
    """
    text = json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]
