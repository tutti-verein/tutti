# SPDX-License-Identifier: AGPL-3.0-or-later
"""Creating a group as the app admin, shared by the admin page and the API (#921).

The app admin opens every group anyway; the creation makes them a member of the new group with the
editor role, so it shows in their list and they can take the first members in.
"""

import uuid

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.groups.accounts import default_account
from tutti.groups.roles import create_standard_roles
from tutti.groups.service import SLUG_UNAVAILABLE, slug_is_taken, slugify
from tutti.i18n import _
from tutti.models import Account, Group, Membership, QuotaMetric, Role, User
from tutti.modules import default_enabled_modules
from tutti.quotas.usage import ensure_room


class GroupCreateError(Exception):
    """A group cannot be created for a reason the admin can fix; the message is German."""


def create_group_as_admin(
    db: Session,
    settings: Settings,
    admin: User,
    name: str,
    slug: str = "",
    account_id: uuid.UUID | None = None,
) -> Group:
    """Creates a group with the standard roles and makes the admin its first member.

    The caller commits.

    :param db: Database session.
    :param settings: Settings, the quota limits apply only when they are on.
    :param admin: The app admin who creates the group, becomes editor in it.
    :param name: Display name.
    :param slug: Desired slug, derived from the name when empty.
    :param account_id: Account of the new group, the default account when ``None``.
    :return: The new group.
    :raises GroupCreateError: for a slug that is empty or taken, or an unknown account.
    :raises QuotaExceededError: when the account may not have another group.
    """
    group_slug = slugify(slug or name)
    if not group_slug or slug_is_taken(db, group_slug):
        raise GroupCreateError(_(SLUG_UNAVAILABLE))
    chosen = db.get(Account, account_id) if account_id else default_account(db)
    if chosen is None:
        raise GroupCreateError(_("Das Konto gibt es nicht."))
    ensure_room(db, settings, chosen.id, QuotaMetric.GROUPS)
    group = Group(
        name=name.strip(),
        slug=group_slug,
        enabled_modules=default_enabled_modules(),
        account_id=chosen.id,
    )
    db.add(group)
    db.flush()
    roles = create_standard_roles(db, group)
    db.add(Membership(user_id=admin.id, group_id=group.id, roles=[roles[Role.EDITOR]]))
    return group
