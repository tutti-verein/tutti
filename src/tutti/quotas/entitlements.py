# SPDX-License-Identifier: AGPL-3.0-or-later
"""What an account may do: the limits of its quota profile with its own overrides.

The core knows only this interface. ``UnlimitedEntitlements`` is used without
``QUOTAS_ENABLED``, ``ProfileEntitlements`` reads the profile and the overrides of the account
from the database. The app admin decides which profile an account has. A demo installation
(``DEMO_MODE``) uses the fixed ``DemoEntitlements``; ``limits_enforced`` says whether any limits
apply at all.
"""

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.models import Account, QuotaMetric, QuotaProfile

WARN_AT_PERCENT = 80


@dataclass(frozen=True)
class Limits:
    """Limits of one account, a missing value means unlimited.

    :param values: Limit per metric.
    :param modules: Module keys the account may use, ``None`` for all.
    """

    values: dict[QuotaMetric, int]
    modules: frozenset[str] | None = None

    def limit(self, metric: QuotaMetric) -> int | None:
        """Returns the limit of a metric.

        :param metric: The counter.
        :return: The limit, ``None`` for unlimited.
        """
        return self.values.get(metric)


class Entitlements(Protocol):
    """Answers what an account may do."""

    def limits_for(self, db: Session, account_id: uuid.UUID) -> Limits:
        """Returns the limits that apply to an account.

        :param db: Database session.
        :param account_id: The account.
        :return: Its limits.
        """
        ...


class UnlimitedEntitlements:
    """No limits at all: the answer without ``QUOTAS_ENABLED``."""

    def limits_for(self, db: Session, account_id: uuid.UUID) -> Limits:
        """Returns no limits.

        :param db: Database session, unused.
        :param account_id: The account, unused.
        :return: Limits without any value.
        """
        return Limits({})


PROFILE_FIELDS = {
    QuotaMetric.STORAGE: "max_storage_bytes",
    QuotaMetric.MEMBERS: "max_members",
    QuotaMetric.GROUPS: "max_groups",
    QuotaMetric.IMPORT_PAGES: "max_import_pages_month",
    QuotaMetric.VISION_PAGES: "max_vision_pages_month",
}


class ProfileEntitlements:
    """Limits from the quota profile of the account, overridden by limits set on the account."""

    def limits_for(self, db: Session, account_id: uuid.UUID) -> Limits:
        """Reads profile and overrides of an account.

        :param db: Database session.
        :param account_id: The account.
        :return: Its limits; an account without a profile is unlimited except for its overrides.
        """
        account = db.get(Account, account_id)
        if account is None:
            return Limits({})
        profile = (
            db.get(QuotaProfile, account.quota_profile_id) if account.quota_profile_id else None
        )
        values: dict[QuotaMetric, int] = {}
        if profile is not None:
            for metric, field in PROFILE_FIELDS.items():
                value = getattr(profile, field)
                if value is not None:
                    values[metric] = value
        for key, value in (account.quota_overrides or {}).items():
            if key in QuotaMetric._value2member_map_:
                values[QuotaMetric(key)] = int(value)
        modules = frozenset(profile.modules) if profile and profile.modules else None
        return Limits(values, modules)


@dataclass(frozen=True)
class DemoEntitlements:
    """Fixed small limits of the demo (``DEMO_MODE``), whatever the profiles say.

    Anybody may sign in to the demo, so storage and the costly import are limited for every
    account; the data is deleted every night anyway.

    :param storage_bytes: Storage of one account (``DEMO_STORAGE_MB``).
    """

    storage_bytes: int

    def limits_for(self, db: Session, account_id: uuid.UUID) -> Limits:
        """Returns the demo limits.

        :param db: Database session, unused.
        :param account_id: The account, unused.
        :return: Storage, a few import pages, no AI recognition and no new groups.
        """
        return Limits(
            {
                QuotaMetric.STORAGE: self.storage_bytes,
                QuotaMetric.IMPORT_PAGES: DEMO_IMPORT_PAGES,
                QuotaMetric.VISION_PAGES: 0,
                QuotaMetric.GROUPS: DEMO_GROUPS,
            }
        )


# Import pages per month in the demo: enough to try the import a few times
DEMO_IMPORT_PAGES = 200
# The two seeded groups; nobody in the demo creates more
DEMO_GROUPS = 2


def limits_enforced(settings: Settings) -> bool:
    """Tells whether limits apply: with ``QUOTAS_ENABLED`` and always in the demo.

    :param settings: App settings.
    :return: ``True`` when ``ensure_room`` has to check.
    """
    return settings.quotas_enabled or settings.demo_mode


def entitlements_for(settings: Settings) -> Entitlements:
    """Chooses the implementation for the installation.

    :param settings: App settings.
    :return: ``DemoEntitlements`` with ``DEMO_MODE``, ``ProfileEntitlements`` with
        ``QUOTAS_ENABLED``, else ``UnlimitedEntitlements``.
    """
    if settings.demo_mode:
        return DemoEntitlements(settings.demo_storage_mb * 1024 * 1024)
    return ProfileEntitlements() if settings.quotas_enabled else UnlimitedEntitlements()
