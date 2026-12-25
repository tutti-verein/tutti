# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the committee export leaves out for a reader without confidential rights (#728).

The account export holds everything (it is for the owners of the account, who are told so). The
export of the module from the administration (``/admin/export/ausschuss``) opens for whoever
maintains the committee setup (``ausschuss.vorlagen``), which does not include
``ausschuss.vertraulich``. Without that right the archive therefore misses, exactly like the pages
and the API (``visibility.py``): confidential topics, confidential agenda items with their
decisions, tasks and links, confidential documents and the files of all of them, and the
confidential entries of the minutes snapshots. A visible row never names a hidden object: a
visible item of a hidden topic loses ``topic_id`` and ``topic_title``, a bylaw version or decision
that points to a hidden decision loses that id. The checksums of the
snapshots (``snapshot_sha256``) stay as stored and then no longer match the shortened snapshot;
``docs/export.md`` says so.
"""

import json
import uuid
from collections.abc import Callable, Collection
from typing import Any

from tutti.groups.table_export import ExportTable, ModuleTables
from tutti.modules.ausschuss.access import CONFIDENTIAL
from tutti.modules.ausschuss.visibility import visible_snapshot


def _rows(tables: ModuleTables, name: str) -> list[dict[str, Any]]:
    """Returns the rows of a table of the export.

    :param tables: The module's tables.
    :param name: Name of the table.
    :return: Its rows, empty when the table is missing.
    """
    return next((table.rows for table in tables.tables if table.name == name), [])


def _snapshot_text(text: str, hidden: Collection[uuid.UUID]) -> str:
    """Takes the confidential entries out of a snapshot cell.

    :param text: JSON text of a snapshot as the export writes it, may be empty.
    :param hidden: Ids of the topics, items, decisions and tasks that are confidential today.
    :return: The JSON text of the snapshot without confidential entries; unreadable text becomes
        empty, as nothing can be said about what it holds.
    """
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    return json.dumps(
        visible_snapshot(data, False, hidden), ensure_ascii=False, sort_keys=True, default=str
    )


def restrict_committee(tables: ModuleTables, may: Callable[[str | None], bool]) -> ModuleTables:
    """Leaves out the confidential rows and files when the reader lacks the right (#728).

    :param tables: The module's tables, already filtered by ``table_export.restrict``; not changed.
    :param may: Tells whether the reader holds a permission.
    :return: The tables unchanged for a reader who holds ``ausschuss.vertraulich``, else a copy
        without confidential topics, items, their decisions, tasks, links, documents and files.
    """
    if may(CONFIDENTIAL):
        return tables
    topics = {row["id"] for row in _rows(tables, "committee_topics") if row["confidential"]}
    items = {row["id"] for row in _rows(tables, "committee_items") if row["confidential"]}
    decisions = {
        row["id"] for row in _rows(tables, "committee_decisions") if row["item_id"] in items
    }
    hidden_decisions = decisions
    task_ids = {row["id"] for row in _rows(tables, "committee_tasks") if row["item_id"] in items}
    hidden = topics | items | decisions | task_ids | tables.hidden_ids
    documents = {
        row["id"]
        for row in _rows(tables, "committee_documents")
        if row["confidential"] or row["item_id"] in items
    }
    dropped_files = {
        row["file"]
        for row in _rows(tables, "committee_documents")
        if row["id"] in documents and row["file"]
    }

    def keep(table: str, row: dict[str, Any]) -> bool:
        """Decides whether a row stays in the export.

        :param table: Name of its table.
        :param row: The row.
        :return: ``False`` for a row of a confidential object.
        """
        match table:
            case "committee_topics":
                return row["id"] not in topics
            case "committee_items":
                return row["id"] not in items
            case "committee_decisions":
                return row["id"] not in decisions
            case "committee_decision_links":
                return row["decision_id"] not in decisions
            case "committee_item_links":
                return row["item_id"] not in items
            case "committee_tasks":
                return row["id"] not in task_ids
            case "committee_task_assignees":
                return row["task_id"] not in task_ids
            case "committee_documents":
                return row["id"] not in documents
        return True

    result = ModuleTables(files=[file for file in tables.files if file.path not in dropped_files])
    for table in tables.tables:
        rows = [dict(row) for row in table.rows if keep(table.name, row)]
        for row in rows:
            if table.name == "committee_items" and row["topic_id"] in topics:
                row["topic_id"], row["topic_title"] = "", ""
            if table.name == "committee_bylaw_versions" and row["decision_id"] in hidden_decisions:
                row["decision_id"] = ""
            if (
                table.name == "committee_decisions"
                and row.get("replaced_by_id") in hidden_decisions
            ):
                row["replaced_by_id"] = ""
            if table.name in ("committee_meetings", "committee_meeting_versions"):
                row["snapshot"] = _snapshot_text(row["snapshot"], hidden)
        result.tables.append(
            ExportTable(table.name, table.title, table.columns, rows, table.requires)
        )
    return result
