# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quota profiles and the limits of an account, shared by the admin pages and the API (#921).

A profile names the limits (storage, members, groups, import pages and vision pages per month)
and the modules it includes; an empty limit means unlimited. An account gets a profile and may
override single limits. Storage is kept in bytes, the admin page shows and takes gigabytes.
"""

import math
from collections.abc import Mapping, Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import Account, QuotaMetric, QuotaProfile
from tutti.modules import MODULES
from tutti.quotas.entitlements import PROFILE_FIELDS

GIB = 1024**3
MAX_COUNT = 2**31 - 1
MAX_STORAGE_GIB = 2**62 // GIB
# Marked with N_ and translated where shown, the texts are module constants
NAME_REQUIRED = N_("Der Name des Profils fehlt.")
NAME_TAKEN = N_("Es gibt schon ein Profil mit diesem Namen.")


class InvalidLimitError(ValueError):
    """A limit holds something that is no usable number; the message is German."""


class QuotaProfileError(Exception):
    """A profile cannot be saved; the message is German."""


def _ceiling(metric: QuotaMetric) -> int:
    """Gives the highest limit a counter takes.

    :param metric: The counter.
    :return: Bytes for storage, a count for the others.
    """
    return MAX_STORAGE_GIB * GIB if metric == QuotaMetric.STORAGE else MAX_COUNT


def check_limit(value: int, metric: QuotaMetric) -> int:
    """Checks a limit that comes as a number (the API).

    :param value: The limit as stored (bytes for storage).
    :param metric: The counter the limit is for.
    :return: The same value.
    :raises InvalidLimitError: for a negative number or one that does not fit the column.
    """
    if value < 0 or value > _ceiling(metric):
        raise InvalidLimitError(_("„{text}“ ist als Grenze nicht zulässig.").format(text=value))
    return value


def parse_limit(text: str, metric: QuotaMetric) -> int | None:
    """Reads a limit from a form field.

    :param text: Field value; empty means unlimited. Storage is entered in GB (decimals allowed).
    :param metric: The counter the field is for.
    :return: The limit as stored (bytes for storage), ``None`` for unlimited (empty field).
    :raises InvalidLimitError: for text that is no number, a negative or non-finite number or one
        that does not fit the column; a typo must not switch a limit off.
    """
    text = text.strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError as error:
        raise InvalidLimitError(_("„{text}“ ist keine Zahl.").format(text=text)) from error
    ceiling = MAX_STORAGE_GIB if metric == QuotaMetric.STORAGE else MAX_COUNT
    if not math.isfinite(value) or value < 0 or value > ceiling:
        raise InvalidLimitError(_("„{text}“ ist als Grenze nicht zulässig.").format(text=text))
    return int(value * GIB) if metric == QuotaMetric.STORAGE else int(value)


def save_profile(
    db: Session,
    profile: QuotaProfile,
    name: str,
    limits: Mapping[QuotaMetric, int | None],
    modules: Sequence[str],
) -> None:
    """Writes name, limits and modules onto a profile and stores it; the caller commits.

    Accounts that use the profile get the new limits at once. A bad value leaves the profile
    unchanged.

    :param db: Database session.
    :param profile: New or existing profile.
    :param name: Name as entered.
    :param limits: Limit per counter as stored, ``None`` for unlimited; a missing counter is
        unlimited.
    :param modules: Module keys the profile includes, empty for all modules; unknown keys drop.
    :raises QuotaProfileError: for an empty name or one that another profile has (the session is
        rolled back then).
    """
    clean = " ".join(name.split())
    if not clean:
        raise QuotaProfileError(_(NAME_REQUIRED))
    values = {
        field: check_limit(limit, metric) if (limit := limits.get(metric)) is not None else None
        for metric, field in PROFILE_FIELDS.items()
    }
    known = {module.key for module in MODULES}
    chosen = [key for key in modules if key in known]
    profile.name = clean
    for field, value in values.items():
        setattr(profile, field, value)
    profile.modules = chosen or None
    db.add(profile)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise QuotaProfileError(_(NAME_TAKEN)) from error


def delete_profile(db: Session, profile: QuotaProfile) -> None:
    """Deletes a profile; accounts that used it are unlimited afterwards. The caller commits.

    :param db: Database session.
    :param profile: Profile to delete.
    """
    db.delete(profile)


def set_account_quota(
    db: Session,
    account: Account,
    profile: QuotaProfile | None,
    overrides: Mapping[QuotaMetric, int],
) -> None:
    """Assigns a profile to an account and sets its own limits; the caller commits.

    :param db: Database session.
    :param account: Account to change.
    :param profile: Profile of the account, ``None`` for none.
    :param overrides: Limits of the account that win over the profile.
    :raises InvalidLimitError: for a limit that is not allowed; the account stays unchanged.
    """
    checked = {metric.value: check_limit(value, metric) for metric, value in overrides.items()}
    account.quota_profile_id = profile.id if profile else None
    account.quota_overrides = checked or None
