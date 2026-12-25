# SPDX-License-Identifier: AGPL-3.0-or-later
"""The checksum over the fields of one signature under the minutes (#756, #1086).

Kept apart from ``signing`` so the import of an archive (``transfer``) can use it without pulling in
the whole signing service. ``signing.verify`` asks ``is_unchanged``, so a change of the drawing, the
person or the time shows.

A signature refers to a membership and to accounts, and both go when somebody leaves the club. The
checksum is therefore not made of these links but of what ``seal`` writes beside them once: the
name and the ids as plain text. A link that is still there has to fit that text.
"""

import hashlib
import json
from datetime import UTC

from tutti.models import CommitteeSignature

# Longest name the tables take
MAX_NAME = 200


def signature_fields_checksum(signature: CommitteeSignature) -> str:
    """Computes the checksum over the fields of one signature that never change.

    The fields are role, label of the line, person (name and membership), accounts (own and
    device), kind, drawing, time and the checksum of the snapshot. A change of any of them, in the
    database by hand or by a fault, gives another value.

    :param signature: The signature, sealed and with ``signed_at`` set.
    :return: SHA-256 as hex.
    """
    signed_at = signature.signed_at.astimezone(UTC).isoformat() if signature.signed_at else None
    fields = {
        "role": signature.role.value,
        "role_label": signature.role_label,
        "signer_name": signature.signer_name,
        "signer_membership_ref": signature.signer_membership_ref,
        "signer_account_ref": signature.signer_account_ref,
        "device_account_ref": signature.device_account_ref,
        "on_device_name": signature.on_device_name,
        "kind": signature.kind.value,
        "drawing": signature.drawing,
        "signed_at": signed_at,
        "snapshot_sha256": signature.snapshot_sha256,
    }
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def seal(signature: CommitteeSignature, signer_name: str) -> None:
    """Writes down who signed, independent of membership and account, and the checksum over it.

    :param signature: The new signature with everything else set.
    :param signer_name: Name of the person who signs, as shown now.
    """
    signature.signer_name = signer_name[:MAX_NAME]
    signature.signer_membership_ref = _text(signature.membership_id)
    signature.signer_account_ref = _text(signature.signed_by_id)
    signature.device_account_ref = _text(signature.on_device_of_id)
    signature.fields_sha256 = signature_fields_checksum(signature)


def shown_name(signature: CommitteeSignature) -> str | None:
    """Names the person of a line without a membership.

    :param signature: The signature.
    :return: The free text, else the name it was signed with; ``None`` when neither is known.
    """
    return signature.name or signature.signer_name or None


def is_unchanged(signature: CommitteeSignature) -> bool:
    """Tells whether a signature is still the one that was given.

    :param signature: The signature as stored now.
    :return: ``False`` when a sealed field changed, or when a link or the shown name leads to
        somebody else. A link that is gone is no change: the person left or the account was deleted.
    """
    links = (
        (signature.membership_id, signature.signer_membership_ref),
        (signature.signed_by_id, signature.signer_account_ref),
        (signature.on_device_of_id, signature.device_account_ref),
    )
    if any(link is not None and str(link) != sealed for link, sealed in links):
        return False
    if signature.membership_id is None and signature.name not in (None, signature.signer_name):
        return False
    return signature.fields_sha256 == signature_fields_checksum(signature)


def _text(value: object | None) -> str | None:
    """Turns an id into text.

    :param value: The id.
    :return: The text, ``None`` without an id.
    """
    return None if value is None else str(value)
