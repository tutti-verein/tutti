# SPDX-License-Identifier: AGPL-3.0-or-later
"""Threads that work in the background: one loop, one way to stop and one sign of life (#1096).

Modules name their workers in ``ModuleSpec.workers``. With ``IMPORT_WORKER`` they run inside the web
process (``main.py``), otherwise in a process of their own (``worker.py``). A subclass only says
what one round does and how long to wait afterwards.
"""

import logging
import threading
import time
from collections.abc import Sequence

logger = logging.getLogger(__name__)

# The worker whose loop runs on this thread, so ``beat`` finds it from deep inside a job
_running = threading.local()


class BackgroundWorker:
    """Runs ``run_round`` on a daemon thread until stopped.

    A failed round is logged and tried again after the pause; it never ends the thread.
    """

    # Name of the thread, also used in the log
    name = "worker"
    # Longest time a round may take without a sign of life before the worker counts as stuck
    max_silence_seconds = 3600.0

    def __init__(self) -> None:
        """Prepares the thread; ``start`` begins the loop."""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        self._alive_until = 0.0

    def run_round(self) -> bool:
        """Does the work of one round.

        :return: ``True`` when there may be more to do at once, ``False`` to wait first.
        """
        raise NotImplementedError

    def pause_seconds(self) -> float:
        """Returns how long to wait after a round without work.

        :return: Seconds.
        """
        raise NotImplementedError

    @property
    def stopping(self) -> bool:
        """Whether the loop was asked to end; a long round looks at it between its steps."""
        return self._stop.is_set()

    @property
    def healthy(self) -> bool:
        """Whether the thread runs and gave a sign of life in time."""
        return self._thread.is_alive() and time.monotonic() < self._alive_until

    def start(self) -> None:
        """Starts the thread."""
        self.beat()
        self._thread.start()

    def beat(self, pause: float = 0.0) -> None:
        """Records a sign of life.

        :param pause: Seconds the worker is going to wait on purpose.
        """
        self._alive_until = time.monotonic() + pause + self.max_silence_seconds

    def request_stop(self) -> None:
        """Lets the loop end without waiting; the round in progress runs on."""
        self._stop.set()

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end.

        :param timeout: Seconds to wait at most, a negative value does not wait.
        :return: ``True`` when the loop has ended, ``False`` when a round is still running.
        """
        self._thread.join(timeout=max(timeout, 0))
        return not self._thread.is_alive()

    def _loop(self) -> None:
        """Runs rounds as long as there is work, then waits."""
        _running.worker = self
        while not self._stop.is_set():
            self.beat()
            try:
                worked = self.run_round()
            except Exception:  # noqa: BLE001 - a database hiccup must not kill the thread
                logger.exception("Round of the worker %s failed", self.name)
                worked = False
            if not worked:
                pause = self.pause_seconds()
                self.beat(pause)
                self._stop.wait(pause)


def beat() -> None:
    """Records a sign of life of the worker on this thread; does nothing on any other thread."""
    worker = getattr(_running, "worker", None)
    if worker is not None:
        worker.beat()


def stop_workers(workers: Sequence[BackgroundWorker], timeout: float) -> bool:
    """Stops workers together and lets their rounds in progress finish (#371).

    All of them stop taking work at once and share one deadline, so several threads do not add up
    their waits. A job still running at the deadline ends with the process; its queue restarts it
    after some minutes without progress, like after a crash.

    :param workers: The workers of this process.
    :param timeout: Seconds to wait at most for all of them.
    :return: ``True`` when every loop has ended in time.
    """
    for worker in workers:
        worker.request_stop()
    deadline = time.monotonic() + timeout
    late = [worker.name for worker in workers if not worker.wait(deadline - time.monotonic())]
    if late:
        logger.warning(
            "Stopped after %s s with work still running (%s); queued jobs start again later",
            timeout,
            ", ".join(late),
        )
    return not late
