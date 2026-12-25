# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers the module table exports share (#728): small converters, name lookup and file paths.

``organisation/table_export.py`` and ``ausschuss/table_export.py`` describe their tables the same
way, so what both need lives here once: times and enums as text, JSON cells, the two clocks of a
row, the names of people and users, the strict per-group query, the defaults of a missing
settings row and the path of an uploaded file in the archive. The XLSX limit for the length of a
cell is handled by the writer in ``table_export.py``, not here.
"""

import json
import re
import uuid
from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from tutti.models import Group, Membership, User


def hm_text(value: time | None) -> str:
    """Writes a time of day as ``HH:MM``.

    :param value: Time or ``None``.
    :return: The text, empty for ``None``.
    """
    return value.strftime("%H:%M") if value else ""


def enum_text(value: Any) -> str:
    """Returns the stored value of an enum, empty for ``None``.

    :param value: A ``StrEnum`` member or ``None``.
    :return: Its value as text.
    """
    return "" if value is None else str(getattr(value, "value", value))


def json_text(value: Any) -> str:
    """Writes structured data as JSON for a cell.

    :param value: JSON-compatible data or ``None``.
    :return: The JSON text, empty for ``None`` or an empty value.
    """
    if not value:
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def stamps(row: Any) -> dict[str, Any]:
    """Reads the two clocks every row has.

    :param row: Row with ``created_at`` and ``updated_at``.
    :return: Both values by their column key.
    """
    return {"created_at": row.created_at, "updated_at": row.updated_at}


def column_default(model: Any, name: str) -> Any:
    """Reads the default of a model column, for a settings row that does not exist yet.

    :param model: ORM class.
    :param name: Name of the column.
    :return: The Python default (a callable default is called), ``None`` when there is none.
    """
    default = model.__table__.c[name].default
    if default is None:
        return None
    return default.arg(None) if default.is_callable else default.arg


def file_name(name: str) -> str:
    """Makes the name of an uploaded file safe for a path in the archive.

    :param name: Name of the upload.
    :return: Name without separators and control characters, at most 80 characters.
    """
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name)
    return " ".join(cleaned.split()).strip(". ")[:80] or "file"


def stored_file_path(module_key: str, kind: str, row_id: Any, name: str) -> str:
    """Builds the path of a stored file below ``files/<group folder>/``.

    The table cell and the account export of the module (``export_files``) use this one path, so a
    file is in the archive once and the cell points to it.

    :param module_key: Key of the module (``organisation``).
    :param kind: Folder for the kind of file (``documents``).
    :param row_id: Id of the row the file belongs to; keeps the path unique.
    :param name: Name of the upload.
    :return: ``<module_key>/<kind>/<id>-<name>``.
    """
    return f"{module_key}/{kind}/{row_id}-{file_name(name)}"


def group_rows(db: Session, model: Any, group: Group, *order: Any) -> list[Any]:
    """Reads every row of a model that belongs to the group, in a fixed order.

    :param db: Database session.
    :param model: ORM class with a ``group_id``.
    :param group: The group (the strict filter of the export).
    :param order: Columns to sort by, ending in a unique one so the order is stable.
    :return: The rows.
    """
    # With every column, also those a list leaves out: an export writes them all
    query = select(model).where(model.group_id == group.id).options(undefer("*"))
    return list(db.scalars(query.order_by(*order)))


class Names:
    """Resolves the names of people and users for the rows of one export.

    Memberships come from one query for the group, users from one query for the ids the rows name.
    """

    def __init__(self, db: Session, group: Group, user_ids: set[uuid.UUID]) -> None:
        """Loads the names.

        :param db: Database session.
        :param group: The group.
        :param user_ids: Ids of the users the rows refer to.
        """
        self._members = {
            membership_id: name
            for membership_id, name in db.execute(
                select(Membership.id, User.display_name)
                .join(User, User.id == Membership.user_id)
                .where(Membership.group_id == group.id)
            )
        }
        self._users = (
            dict(db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids))).all())
            if user_ids
            else {}
        )

    def person(self, membership_id: uuid.UUID | None, name: str | None) -> str:
        """Names a person that is a membership or a typed name.

        :param membership_id: Membership or ``None``.
        :param name: Name typed in or ``None``.
        :return: The display name of the membership, else the typed name, else empty.
        """
        return self._members.get(membership_id, "") or name or ""

    def user(self, user_id: uuid.UUID | None) -> str:
        """Names a user.

        :param user_id: User or ``None``.
        :return: The display name, empty when unknown.
        """
        return self._users.get(user_id, "")
