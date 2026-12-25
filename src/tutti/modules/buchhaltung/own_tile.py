# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tile "Meine Auslagen" on the start page of the group, with where the claims stand (#705).

A member sees what happens with their own money and no figure of the club (decision of
22.12.2026). The entry of the menu is always a tile; this one takes its place while something is
open.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _, ngettext
from tutti.models import AccountingExpenseClaim, AccountingExpenseDraft, ExpenseStatus
from tutti.modules import OverviewTile
from tutti.modules.buchhaltung.access import EXPENSES
from tutti.modules.buchhaltung.expense_state import TO_PAY

OWN_EXPENSES_PATH = "/accounting/my-expenses"
# The same as the entry of the menu, so a member who hid or moved the tile finds it there
KEY = "accounting-my-expenses"
TO_APPROVE = (ExpenseStatus.SUBMITTED, ExpenseStatus.SECOND_APPROVAL)


def personal_tiles(db: Session, ctx: GroupContext) -> list[OverviewTile]:
    """Builds the tile while a claim of the member is not finished.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tile, else nothing: the plain one of the menu stays.
    """
    if not ctx.is_member or not ctx.can(EXPENSES):
        return []
    claim = AccountingExpenseClaim
    counts = dict(
        db.execute(
            select(claim.status, func.count())
            .where(claim.account_id == ctx.group.account_id, claim.user_id == ctx.user.id)
            .group_by(claim.status)
        )
        .tuples()
        .all()
    )

    def total(*states: ExpenseStatus) -> int:
        """Adds up the claims in some states.

        :param states: The states.
        :return: Their number.
        """
        return sum(counts.get(state, 0) for state in states)

    asked, waiting, paying = total(ExpenseStatus.QUESTION), total(*TO_APPROVE), total(*TO_PAY)
    parts = []
    # What the member has to do comes first
    if asked:
        text = ngettext("%(num)s Rückfrage an dich", "%(num)s Rückfragen an dich", asked)
        parts.append(text % {"num": asked})
    if waiting:
        text = ngettext("%(num)s wartet auf Freigabe", "%(num)s warten auf Freigabe", waiting)
        parts.append(text % {"num": waiting})
    if paying:
        text = ngettext("%(num)s wird ausgezahlt", "%(num)s werden ausgezahlt", paying)
        parts.append(text % {"num": paying})
    drafts = db.scalar(
        select(func.count())
        .select_from(AccountingExpenseDraft)
        .where(
            AccountingExpenseDraft.account_id == ctx.group.account_id,
            AccountingExpenseDraft.user_id == ctx.user.id,
        )
    )
    if drafts:
        # Nobody else reminds the member of them (#707)
        parts.append(ngettext("%(num)s Entwurf", "%(num)s Entwürfe", drafts) % {"num": drafts})
    if not parts:
        return []
    return [
        OverviewTile(
            _("Meine Auslagen ({count})").format(count=asked + waiting + paying + (drafts or 0)),
            OWN_EXPENSES_PATH,
            permission=EXPENSES,
            icon="wallet2",
            description=" · ".join(parts),
            key=KEY,
        )
    ]
