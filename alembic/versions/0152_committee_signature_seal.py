# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep who signed the minutes apart from membership and account

Refs #1086

The checksum of a signature was made of the ids of the membership and the accounts. Leaving the
group empties these links, so every signature of somebody who left counted as changed. The person
now stands beside the links as plain text, and the checksum is made of that text.

Existing signatures get the new checksum only when the old one still fits. For somebody who left
already the id of the membership is looked for in the attendance of the signed snapshot, the only
place that kept it, together with the name. What still does not fit keeps its old checksum and
stays marked as changed, because nobody can tell any more whether it was.

Revision ID: 0152
Revises: 0151
"""

import hashlib
import json
from collections.abc import Iterator, Sequence
from datetime import UTC
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0152"
down_revision: str | None = "0151"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "committee_signatures"
SIGNATURES = sa.text(
    """
    SELECT s.*, u.display_name AS member_name,
           coalesce(v.snapshot, m.snapshot) -> 'attendance' AS attendance
    FROM committee_signatures s
    JOIN committee_meetings m ON m.id = s.meeting_id
    LEFT JOIN committee_meeting_versions v ON v.id = s.meeting_version_id
    LEFT JOIN memberships ms ON ms.id = s.membership_id
    LEFT JOIN users u ON u.id = ms.user_id
    """
)


def _text(value: Any) -> str | None:
    """Turns an id into text.

    :param value: The id.
    :return: The text, ``None`` without an id.
    """
    return None if value is None else str(value)


def _checksum(row: Any, person: dict[str, str | None]) -> str:
    """Computes the checksum over a signature, the way of the app at this revision and before.

    :param row: The row.
    :param person: The fields that name the person and the accounts.
    :return: SHA-256 as hex.
    """
    fields = {
        "role": row.role,
        "role_label": row.role_label,
        "on_device_name": row.on_device_name,
        "kind": row.kind,
        "drawing": row.drawing,
        "signed_at": row.signed_at.astimezone(UTC).isoformat(),
        "snapshot_sha256": row.snapshot_sha256,
        **person,
    }
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _old_person(row: Any, membership: str | None, name: str | None) -> dict[str, str | None]:
    """Names the person and the accounts as the old checksum did.

    :param row: The row.
    :param membership: Id of the membership when it was signed.
    :param name: The free-text name when it was signed.
    :return: The fields.
    """
    return {
        "membership_id": membership,
        "name": name,
        "signed_by_id": _text(row.signed_by_id),
        "on_device_of_id": _text(row.on_device_of_id),
    }


def _candidates(row: Any) -> Iterator[tuple[str | None, str | None, str]]:
    """Lists who may have signed: the person as stored, then members who left since.

    :param row: The row.
    :return: Membership and free-text name as the old checksum had them, and the name to seal. For
        somebody who left it is the one of the snapshot, the name in the row is not proven.
    """
    yield _text(row.membership_id), row.name, row.member_name or row.name or ""
    if row.membership_id is None:
        for entry in row.attendance if isinstance(row.attendance, list) else ():
            if isinstance(entry, dict) and entry.get("membership_id") and entry.get("name"):
                yield str(entry["membership_id"]), None, str(entry["name"])


def _links_fit(row: Any) -> bool:
    """Tells whether links and name still lead to the sealed person; a link may be gone.

    :param row: The row at this revision.
    :return: ``False`` when one leads to somebody else.
    """
    links = (
        (row.membership_id, row.signer_membership_ref),
        (row.signed_by_id, row.signer_account_ref),
        (row.on_device_of_id, row.device_account_ref),
    )
    return all(link is None or str(link) == sealed for link, sealed in links) and (
        row.membership_id is not None or row.name in (None, row.signer_name)
    )


def upgrade() -> None:
    """Applies the migration."""
    op.add_column(
        TABLE, sa.Column("signer_name", sa.String(length=200), server_default="", nullable=False)
    )
    for name in ("signer_membership_ref", "signer_account_ref", "device_account_ref"):
        op.add_column(TABLE, sa.Column(name, sa.String(length=36), nullable=True))
    connection = op.get_bind()
    for row in connection.execute(SIGNATURES).all():
        found = next(
            (
                (membership, signed_as)
                for membership, name, signed_as in _candidates(row)
                if _checksum(row, _old_person(row, membership, name)) == row.fields_sha256
            ),
            None,
        )
        if found is None:
            continue
        membership, signed_as = found
        sealed = {
            "signer_name": signed_as[:200],
            "signer_membership_ref": membership,
            "signer_account_ref": _text(row.signed_by_id),
            "device_account_ref": _text(row.on_device_of_id),
        }
        connection.execute(
            sa.text(
                "UPDATE committee_signatures SET signer_name = :signer_name, "
                "signer_membership_ref = :signer_membership_ref, "
                "signer_account_ref = :signer_account_ref, "
                "device_account_ref = :device_account_ref, fields_sha256 = :checksum "
                "WHERE id = :id"
            ),
            {**sealed, "checksum": _checksum(row, sealed), "id": row.id},
        )


def downgrade() -> None:
    """Reverts the migration; the checksum is made of the links again where it still fits."""
    connection = op.get_bind()
    for row in connection.execute(SIGNATURES).all():
        sealed = {
            "signer_name": row.signer_name,
            "signer_membership_ref": row.signer_membership_ref,
            "signer_account_ref": row.signer_account_ref,
            "device_account_ref": row.device_account_ref,
        }
        if _links_fit(row) and _checksum(row, sealed) == row.fields_sha256:
            # Whoever left stays valid when the upgrade runs again
            membership = row.signer_membership_ref
            old = _old_person(row, membership, None if membership else row.name)
            connection.execute(
                sa.text("UPDATE committee_signatures SET fields_sha256 = :checksum WHERE id = :id"),
                {"checksum": _checksum(row, old), "id": row.id},
            )
    for name in (
        "device_account_ref",
        "signer_account_ref",
        "signer_membership_ref",
        "signer_name",
    ):
        op.drop_column(TABLE, name)
