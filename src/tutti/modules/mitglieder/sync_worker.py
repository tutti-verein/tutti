# SPDX-License-Identifier: AGPL-3.0-or-later
"""Background round that keeps the memberships in step with the calendar (#713).

Changes made by hand are synced at once (``periods.py``, ``user_link.py``) and at every login. What
only the calendar changes is caught here: an area period that starts today, or whose last day has
passed. ``RegisterSyncWorker`` runs ``sync_account_due`` for every club with the module on, one club
per transaction, every ``POLL_SECONDS`` on a daemon thread; as the effect is by the day, an hour is
frequent enough. It follows ``ReminderWorker`` (``modules/ausschuss/reminders.py``): started by the
module in the web process when ``IMPORT_WORKER`` is on, else by ``python -m tutti.worker``.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

from tutti.background import BackgroundWorker
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Account
from tutti.modules.mitglieder.membership_sync import (
    SyncResult,
    register_account_ids,
    sync_account,
)

logger = logging.getLogger(__name__)

# Seconds between two rounds; a period that ends by date takes effect at most this late
POLL_SECONDS = 3600


def run_round(
    factory: Callable[[], AbstractContextManager[Session]], settings: Settings | None = None
) -> SyncResult:
    """Syncs every club with the module on, one transaction per club.

    A club that fails is logged and left for the next round; the others still run.
    A club being deleted is skipped; a read-only club only loses the memberships whose periods
    ended.

    :param factory: Session factory of the app.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: Counts of the changes of all clubs that succeeded.
    """
    total = SyncResult()
    with factory() as db:
        account_ids = register_account_ids(db)
    for account_id in account_ids:
        try:
            with factory() as db:
                account = db.get(Account, account_id)
                if account is None:
                    continue
                total += sync_account(db, account, today(), settings)
                db.commit()
        except Exception:  # noqa: BLE001 - one club must not stop the others
            logger.exception("Register sync failed for account %s", account_id)
    return total


class RegisterSyncWorker(BackgroundWorker):
    """Runs the module's ``run_round`` every ``POLL_SECONDS``."""

    name = "register-sync"

    def __init__(
        self, factory: Callable[[], AbstractContextManager[Session]], settings: Settings
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the process.
        :param settings: Settings passed on to the sync.
        """
        super().__init__()
        self.factory = factory
        self.settings = settings

    def pause_seconds(self) -> float:
        """Waits ``POLL_SECONDS`` between the rounds.

        :return: Seconds.
        """
        return POLL_SECONDS

    def run_round(self) -> bool:
        """Syncs the clubs.

        :return: ``False``, the next round comes after the pause.
        """
        run_round(self.factory, self.settings)
        return False
