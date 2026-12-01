# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group logic: slugs and the groups a user sees.

Memberships and roles are kept in the app only; the IdP decides nothing but who is app admin
(``OIDC_ADMIN_GROUPS``, see ``auth.oidc.apply_claims``).
"""

import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.models import Account, AccountState, Group, Membership, User

GERMAN_TRANSLITERATION = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def slugify(name: str) -> str:
    """Turns a group name into a URL slug, transliterating German umlauts.

    :param name: Name or slug as entered.
    :return: Lower case ASCII slug with hyphens, empty when nothing usable is left.
    """
    transliterated = name.lower().translate(GERMAN_TRANSLITERATION)
    ascii_name = unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")


def visible_groups(db: Session, user: User) -> Sequence[Group]:
    """Lists the groups a user belongs to, in German sort order; for the app admin every group.

    :param db: Database session.
    :param user: User whose groups are listed.
    :return: Groups of the user, never those of an account marked for deletion.
    """
    query = (
        select(Group)
        .join(Account, Account.id == Group.account_id)
        .where(Account.state != AccountState.DELETION)
        .order_by(Group.name.collate("german"))
    )
    if not user.is_admin:
        query = query.where(
            Group.id.in_(select(Membership.group_id).where(Membership.user_id == user.id))
        )
    return db.scalars(query).all()
