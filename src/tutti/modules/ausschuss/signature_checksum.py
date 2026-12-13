# SPDX-License-Identifier: AGPL-3.0-or-later
"""The checksum over the fields of one signature under the minutes (#756).

Kept apart from ``signing`` so the import of an archive (``transfer``) can use it without pulling in
the whole signing service. ``signing.verify`` compares the value stored with a signature with the
one computed from its fields now, so a change of the drawing, the person or the time shows.
"""

import hashlib
import json
from datetime import UTC

from tutti.models import CommitteeSignature


def signature_fields_checksum(signature: CommitteeSignature) -> str:
    """Computes the checksum over the fields of one signature.

    The fields are role, label of the line, person (member or name), accounts (own and device),
    kind, drawing, time and the checksum of the snapshot. A change of any of them, in the
    database by hand or by a fault, gives another value.

    :param signature: The signature, with ``signed_at`` set.
    :return: SHA-256 as hex.
    """
    signed_at = signature.signed_at.astimezone(UTC).isoformat() if signature.signed_at else None
    fields = {
        "role": signature.role.value,
        "role_label": signature.role_label,
        "membership_id": str(signature.membership_id) if signature.membership_id else None,
        "name": signature.name,
        "signed_by_id": str(signature.signed_by_id) if signature.signed_by_id else None,
        "on_device_of_id": str(signature.on_device_of_id) if signature.on_device_of_id else None,
        "on_device_name": signature.on_device_name,
        "kind": signature.kind.value,
        "drawing": signature.drawing,
        "signed_at": signed_at,
        "snapshot_sha256": signature.snapshot_sha256,
    }
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
