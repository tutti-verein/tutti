# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tile and start page block of "Meine Auslagen": where the member's claims stand (#705, #1365).

A member sees what happens with their own money and no figure of the club (decision of
22.12.2026). The entry of the menu is always a tile; this one takes its place while something is
open. The start page only lists what waits for the member: claims with a question and drafts that
were never handed in.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.i18n import _, _l, format_money_grouped, ngettext
from tutti.models import AccountingExpenseClaim, AccountingExpenseDraft, ExpenseStatus
from tutti.modules import OverviewTile
from tutti.modules.buchhaltung.access import EXPENSES
from tutti.modules.buchhaltung.expense_drafts import list_drafts
from tutti.modules.buchhaltung.expense_state import TO_PAY

OWN_EXPENSES_PATH = "/accounting/my-expenses"
# The same as the entry of the menu, so a member who hid or moved the tile finds it there
KEY = "accounting-my-expenses"
TO_APPROVE = (ExpenseStatus.SUBMITTED, ExpenseStatus.SECOND_APPROVAL)


def _open_entries(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists what the member still has to do about their claims (#1365).

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The claims with a question, the longest waiting first, then the drafts, the last
        changed first (nobody else reminds the member of them, #707), and their number.
    """
    claim = AccountingExpenseClaim
    where = (
        claim.account_id == ctx.group.account_id,
        claim.user_id == ctx.user.id,
        claim.status == ExpenseStatus.QUESTION,
    )
    asked = db.scalar(select(func.count()).select_from(claim).where(*where)) or 0
    rows = db.execute(
        select(claim.id, claim.purpose, claim.amount, claim.question)
        .where(*where)
        .order_by(claim.updated_at, claim.id)
        .limit(LIMIT)
    ).all()
    drafts = list_drafts(db, ctx.group.account_id, ctx.user.id)
    entries = [
        HomeEntry(
            label=purpose,
            path=f"{OWN_EXPENSES_PATH}/{claim_id}",
            module="buchhaltung",
            id=claim_id,
            detail=f"{format_money_grouped(amount)} · {question}",
        )
        for claim_id, purpose, amount, question in rows
    ]
    entries.extend(
        HomeEntry(
            label=draft.purpose or _("Ohne Zweck"),
            path=f"{OWN_EXPENSES_PATH}/drafts/{draft.id}",
            module="buchhaltung",
            id=draft.id,
            detail=_("Entwurf, noch nicht eingereicht"),
        )
        for draft in drafts
    )
    return entries, asked + len(drafts)


HOME_BLOCKS = (
    HomeBlock(
        key="expenses",
        label=_l("Meine Auslagen"),
        icon="wallet2",
        position=40,
        more_path=OWN_EXPENSES_PATH,
        build=_open_entries,
        permission=EXPENSES,
    ),
)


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
