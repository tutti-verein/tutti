# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group logic: slugs and the groups a user sees.

Memberships and roles are kept in the app only; the IdP decides nothing but who is app admin
(``OIDC_ADMIN_GROUPS``, see ``auth.oidc.apply_claims``).
"""

import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.i18n import N_, _
from tutti.input_limits import check_text
from tutti.models import Account, AccountState, Group, GroupSlugAlias, Membership, User

# Marked with N_ and translated where shown, the text is a module constant
SLUG_UNAVAILABLE = N_("Dieser Kurzname ist nicht verfügbar.")
# Longest slug; it is part of every address of the group
MAX_SLUG_LENGTH = 100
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


class SlugError(Exception):
    """A slug cannot be used; the message is meant for the user (German via ``_()``)."""

    field = "slug"

    def __init__(self, message: str) -> None:
        """Keeps the message for the form.

        :param message: Translated text for the user.
        """
        super().__init__(message)
        self.message = message


def slug_is_taken(db: Session, slug: str, *, except_group: Group | None = None) -> bool:
    """Tells whether a slug is the slug or a former slug of a group (#830).

    Former slugs stay blocked, so an old link never opens another club's group.

    :param db: Database session.
    :param slug: Normalised slug to check.
    :param except_group: Group whose own slug and aliases do not count.
    :return: ``True`` when another group has the slug as slug or alias.
    """
    own_id = except_group.id if except_group is not None else None
    holder = db.scalar(select(Group.id).where(Group.slug == slug))
    if holder is not None and holder != own_id:
        return True
    alias_holder = db.scalar(select(GroupSlugAlias.group_id).where(GroupSlugAlias.slug == slug))
    return alias_holder is not None and alias_holder != own_id


def rename_group_slug(db: Session, group: Group, raw_slug: str) -> str:
    """Gives a group a new slug and keeps the old one as an alias (#830).

    The slug is normalised like at creation. Renaming back to an own former slug is allowed and
    removes that alias. The caller commits.

    :param db: Database session.
    :param group: Group to rename.
    :param raw_slug: Slug as entered.
    :return: The slug the group has afterwards.
    :raises SlugError: When nothing usable is left or another group has the slug or an alias.
    :raises InputLimitError: When it is too long.
    """
    new_slug = slugify(raw_slug)
    check_text("slug", _("Kurzname"), new_slug, MAX_SLUG_LENGTH, stored=group.slug)
    if not new_slug:
        raise SlugError(_("Bitte einen Kurznamen mit Buchstaben oder Ziffern eingeben."))
    if new_slug == group.slug:
        return new_slug
    if slug_is_taken(db, new_slug, except_group=group):
        raise coded(SlugError(_(SLUG_UNAVAILABLE)), "already_exists")
    own_alias = next((alias for alias in group.slug_aliases if alias.slug == new_slug), None)
    if own_alias is not None:
        group.slug_aliases.remove(own_alias)
        # The alias must be gone before the old slug is stored, both are unique
        db.flush()
    group.slug_aliases.append(GroupSlugAlias(slug=group.slug))
    group.slug = new_slug
    try:
        db.flush()
    except IntegrityError as error:
        # Lost a race for the slug. groups.slug and the aliases are separate tables, so the
        # database only guards each on its own; the cross-table check is ``slug_is_taken`` (app).
        db.rollback()
        raise coded(SlugError(_(SLUG_UNAVAILABLE)), "already_exists") from error
    return new_slug
