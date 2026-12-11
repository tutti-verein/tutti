# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blocks "needs attention" and "coming up" for the start page of a module (#736).

A start page is for information, so next to the figures it lists the few things worth a look:
overdue loans, score sets without parts, inspections that are due, the next setlists. Each block
holds at most ``LIMIT`` entries that link to the object itself, plus the number of all matches and
a link to the filtered list. A module builds its blocks from queries it already has (counts and
``LIMIT 5``, never one query per entry); this file only holds the shape and the one block that
two modules share, the overdue loans.
"""

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _
from tutti.loans.service import group_loans

# Entries shown per block, the rest is behind the link to the list
LIMIT = 5


@dataclass(frozen=True)
class AttentionEntry:
    """One line of a block.

    :param label: Name of the object (``A-12 Böhmischer Traum``).
    :param path: Path of its page below ``/g/{slug}``, starting with a slash.
    :param detail: Short text after the name (recipient, reason), already translated.
    :param on: A day to show after the detail (due or event day), formatted by the template.
    :param on_label: Translated word before the day (``fällig seit``).
    :param overdue: Whether to mark the line as overdue.
    """

    label: str
    path: str
    detail: str = ""
    on: date | None = None
    on_label: str = ""
    overdue: bool = False


@dataclass(frozen=True)
class AttentionBlock:
    """A titled list on the start page of a module.

    :param key: Stable key of the block, also used as HTML id.
    :param title: Translated heading.
    :param icon: Bootstrap icon name without the prefix.
    :param entries: The first entries, at most ``LIMIT``.
    :param total: Number of all matching entries.
    :param more_path: Path below ``/g/{slug}`` of the full list, ``None`` without one.
    :param soon: ``True`` for "coming up" blocks, ``False`` for "needs attention".
    """

    key: str
    title: str
    icon: str
    entries: list[AttentionEntry] = field(default_factory=list)
    total: int = 0
    more_path: str | None = None
    soon: bool = False

    @property
    def more(self) -> int:
        """Counts the entries that are not shown.

        :return: Matches minus shown entries, never negative.
        """
        return max(self.total - len(self.entries), 0)


def overdue_loans(
    db: Session, ctx: GroupContext, module: str, title: str, icon: str
) -> AttentionBlock:
    """Builds the block of the overdue loans of one module.

    The caller checks the right to see loans before it asks; ``group_loans`` limits the kinds
    once more by the right of the member.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :param module: Key of the module whose loans count.
    :param title: Translated heading.
    :param icon: Bootstrap icon name.
    :return: The block, empty when nothing is overdue.
    """
    rows, total = group_loans(db, ctx, module=module, overdue=True, limit=LIMIT)
    entries = [
        AttentionEntry(
            label=row.target.label if row.target else _("Gelöschter Eintrag"),
            path=row.target.path if row.target else f"/loans?module={module}&overdue=true",
            detail=row.loan.recipient_name,
            on=row.loan.due_on,
            on_label=_("fällig seit"),
            overdue=True,
        )
        for row in rows
    ]
    return AttentionBlock(
        key=f"{module}-overdue-loans",
        title=title,
        icon=icon,
        entries=entries,
        total=total,
        more_path=f"/loans?module={module}&overdue=true",
    )
