# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data the law wants kept, and the switch that allows deleting it anyway (#695).

A module names what an account has to keep through ``ModuleSpec.retention``, so far the books of the
club (§ 147 AO). While there is a reason, neither the account nor the whole instance can be deleted.
The app admin may lift this for one account, e.g. when a club is dissolved and keeps its papers
elsewhere (decided on 22.12.2026); it takes the typed name of the account and the module
writes it down. Only the demo is reset without asking (``demo/reset.py`` builds the schema anew).

The books are also guarded by triggers of the database (migration 0138). ``allow_deletion`` opens
them for the current transaction, call it only after the check.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.groups.accounts import AccountError
from tutti.i18n import N_, _, format_day
from tutti.models import Account
from tutti.models.base import utc_now

WRONG_NAME = N_("Der eingegebene Name stimmt nicht mit dem Namen des Kontos überein.")
# Setting of the database session the triggers ask for
SETTING = "tutti.retention_lifted"


@dataclass(frozen=True)
class Retention:
    """What an account has to keep.

    :param reason: What it is, translated, e.g. ``Buchhaltung, Geschäftsjahr 2026``.
    :param until: Last day.
    """

    reason: str
    until: date


@dataclass(frozen=True)
class RetentionSource:
    """How a module takes part, see ``ModuleSpec.retention``.

    :param find: Finds what an account has to keep, ``None`` for nothing.
    :param note: Writes down that the app admin lifted (``True``) or restored the retention.
    """

    find: Callable[[Session, uuid.UUID], Retention | None]
    note: Callable[[Session, uuid.UUID, bool], None]


def _sources() -> list[RetentionSource]:
    """Collects the modules that keep something.

    :return: Their sources in registry order.
    """
    # Imported here: the registry imports this file
    from tutti.modules import MODULES

    return [module.retention for module in MODULES if module.retention is not None]


def retentions(db: Session, account: Account) -> list[Retention]:
    """Lists what an account has to keep, whether or not the app admin lifted it.

    :param db: Database session.
    :param account: The account.
    :return: The reasons, empty when it may be deleted.
    """
    found = (source.find(db, account.id) for source in _sources())
    return [retention for retention in found if retention is not None]


def refusal(db: Session, account: Account) -> str | None:
    """Tells why an account cannot be deleted.

    :param db: Database session.
    :param account: The account.
    :return: Text for the app admin, ``None`` when nothing is kept or the retention is lifted.
    """
    if account.retention_lifted_at is not None:
        return None
    kept = retentions(db, account)
    if not kept:
        return None
    return _("„%(account)s“ muss noch aufbewahrt werden: %(reasons)s.") % {
        "account": account.name,
        "reasons": "; ".join(
            _("%(reason)s, bis %(day)s")
            % {"reason": retention.reason, "day": format_day(retention.until)}
            for retention in kept
        ),
    }


def refusals(db: Session) -> list[str]:
    """Tells which accounts keep the whole instance from being reset.

    :param db: Database session.
    :return: One text per account that has to be kept.
    """
    accounts = db.scalars(select(Account).order_by(Account.name))
    return [text for account in accounts if (text := refusal(db, account))]


def set_lifted(db: Session, account: Account, lifted: bool, confirm_name: str = "") -> None:
    """Lifts the retention of an account or puts it back.

    :param db: Database session, the caller commits.
    :param account: The account.
    :param lifted: Whether deleting is allowed from now on.
    :param confirm_name: Name of the account as typed, only checked for lifting.
    :raises AccountError: When the name does not match.
    """
    if lifted and confirm_name.strip() != account.name:
        raise AccountError(_(WRONG_NAME), "confirm_name")
    if lifted == (account.retention_lifted_at is not None):
        return
    account.retention_lifted_at = utc_now() if lifted else None
    db.flush()
    for source in _sources():
        source.note(db, account.id, lifted)


def allow_deletion(db: Session) -> None:
    """Lets the current transaction delete what the triggers guard; only after the check.

    :param db: Database session.
    """
    db.execute(select(func.set_config(SETTING, "on", True)))


def forbid_deletion(db: Session) -> None:
    """Guards it again before the end of the transaction.

    :param db: Database session.
    """
    db.execute(select(func.set_config(SETTING, "off", True)))
