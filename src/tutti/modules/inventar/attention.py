# SPDX-License-Identifier: AGPL-3.0-or-later
"""What needs attention in the inventory, for its start page (#736).

Two blocks from data that exists anyway: overdue loans (only for those who may issue, because
they show the recipient) and items whose inspection is due or that are in repair (only for those
who may write, like the figures of the same names). ``maintenance.due_entries`` works on the items
the page loaded already and uses one query per kind of data, not one per item.
"""

from collections.abc import Callable

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _
from tutti.models import InventoryItem
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.loans import label_of, path_of
from tutti.modules.inventar.maintenance import due_entries
from tutti.modules.inventar.sharing import VisibleItem
from tutti.modules.inventar.stats import MAINTENANCE_PATH
from tutti.stats.attention import LIMIT, AttentionBlock, AttentionEntry, overdue_loans


def attention_blocks(
    db: Session,
    ctx: GroupContext,
    everything: list[VisibleItem],
    may: Callable[[str], bool],
) -> list[AttentionBlock]:
    """Builds the blocks of the start page that the member may see.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :param everything: Everything the group sees, retired items included (``visible_items``), as
        the page loaded it for its figures.
    :param may: Check of a permission (``stats.overview.may_see``).
    :return: Overdue loans and inspections or repairs, as far as the member may see them; also
        blocks without entries, the template draws only those that have some.
    """
    blocks: list[AttentionBlock] = []
    # Names recipients, so the right itself is needed, also for the board (#736)
    if ctx.can(ISSUE):
        blocks.append(
            overdue_loans(db, ctx, "inventar", _("Überfällige Ausgaben"), "clock-history")
        )
    if may(WRITE):
        own = [v.item for v in everything if not v.shared and v.item.retired_on is None]
        blocks.append(due_checks(db, own))
    return blocks


def due_checks(db: Session, own: list[InventoryItem]) -> AttentionBlock:
    """Lists the items with an overdue or due inspection or an open repair.

    :param db: Database session.
    :param own: Own items in use of the group.
    :return: Up to five entries, overdue first; the total counts all.
    """
    found = due_entries(db, own)
    entries = []
    for entry in found[:LIMIT]:
        if entry.urgency == "overdue":
            reason = _("Prüfung überfällig")
        elif entry.urgency == "due":
            reason = _("Prüfung fällig")
        else:
            reason = _("in Reparatur")
        entries.append(
            AttentionEntry(
                label=label_of(entry.item),
                path=path_of(entry.item),
                detail=reason,
                on=entry.state.next_check_on if entry.urgency else None,
                on_label=_("am"),
                overdue=entry.urgency == "overdue",
            )
        )
    return AttentionBlock(
        key="inventar-checks",
        title=_("Prüfungen und Reparaturen"),
        icon="wrench-adjustable",
        entries=entries,
        total=len(found),
        more_path=MAINTENANCE_PATH,
    )
