# SPDX-License-Identifier: AGPL-3.0-or-later
"""The clubs whose books are in use, for the mails that go out in the background (#699, #700).

A file of its own, because it asks which modules are on, and the description of this module is
imported before that is known.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.models import Account, AccountModuleGroup, AccountState, Group
from tutti.modules import module_enabled
from tutti.modules.buchhaltung.access import MODULE_KEY


def active_clubs(db: Session) -> list[Group]:
    """Finds the groups that lead the books of their club at the moment.

    :param db: Database session.
    :return: Groups with the module on, in accounts that are in use.
    """
    lead = AccountModuleGroup
    groups = db.scalars(
        select(Group)
        .join(lead, (lead.group_id == Group.id) & (lead.module_key == MODULE_KEY))
        .join(Account, Account.id == lead.account_id)
        .where(Account.state == AccountState.ACTIVE)
        .order_by(Group.slug)
    )
    return [group for group in groups if module_enabled(group, MODULE_KEY)]
