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
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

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


class RegisterSyncWorker:
    """Runs ``run_round`` every ``POLL_SECONDS`` on a daemon thread until stopped."""

    def __init__(
        self, factory: Callable[[], AbstractContextManager[Session]], settings: Settings
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the app.
        :param settings: Settings, for the time to wait when stopping.
        """
        self.factory = factory
        self.settings = settings
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="register-sync", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """Ends the loop after the round in progress."""
        self._stop.set()
        self._thread.join(timeout=self.settings.import_stop_timeout_seconds)

    def request_stop(self) -> None:
        """Lets the loop end without waiting; the round in progress runs on."""
        self._stop.set()

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end, so ``stop_workers`` can stop it with the import threads.

        :param timeout: Seconds to wait at most.
        :return: ``True`` when the loop has ended.
        """
        self._thread.join(timeout=max(timeout, 0))
        return not self._thread.is_alive()

    def _loop(self) -> None:
        """Syncs the clubs, then waits; a failed round is logged and tried again."""
        while not self._stop.is_set():
            try:
                run_round(self.factory, self.settings)
            except Exception:  # noqa: BLE001 - a database hiccup must not kill the thread
                logger.exception("Register sync round failed")
            self._stop.wait(POLL_SECONDS)
