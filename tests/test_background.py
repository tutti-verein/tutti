# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the common base of the background workers (#1096)."""

import threading
import time
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tutti.background import BackgroundWorker, beat, stop_workers
from tutti.quotas.reconcile import seconds_until_night


class Rounds(BackgroundWorker):
    """Worker whose round is a function of the test."""

    name = "test-rounds"

    def __init__(self, work: Callable[[], bool], pause: float = 0.01) -> None:
        """Remembers what a round does.

        :param work: The round.
        :param pause: Seconds after a round without work.
        """
        super().__init__()
        self.work = work
        self.pause = pause

    def pause_seconds(self) -> float:
        """Returns the pause of the test.

        :return: Seconds.
        """
        return self.pause

    def run_round(self) -> bool:
        """Runs the function of the test.

        :return: Its result.
        """
        return self.work()


def test_a_failed_round_does_not_end_the_worker() -> None:
    """After an exception the next round comes."""
    again = threading.Event()
    calls: list[int] = []

    def work() -> bool:
        """Fails the first time."""
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database gone")
        again.set()
        return False

    worker = Rounds(work)
    worker.start()

    assert again.wait(5)
    assert stop_workers([worker], 5)


def test_a_silent_round_is_unhealthy_until_it_beats() -> None:
    """A round without a sign of life counts as stuck; ``beat`` from inside the job helps."""
    started, go_on, beaten, end = (threading.Event() for _ in range(4))

    def work() -> bool:
        """Stands still, then gives a sign of life."""
        started.set()
        go_on.wait(5)
        beat()
        beaten.set()
        end.wait(5)
        return False

    worker = Rounds(work)
    worker.max_silence_seconds = 1.0
    worker.start()
    assert started.wait(5) and worker.healthy
    time.sleep(1.1)
    stuck = not worker.healthy
    worker.max_silence_seconds = 60
    go_on.set()
    assert beaten.wait(5)

    assert stuck and worker.healthy
    end.set()
    assert stop_workers([worker], 5)
    assert not worker.healthy


def test_waiting_on_purpose_is_no_silence() -> None:
    """A worker with a long pause stays healthy, and stopping it does not wait for the pause."""
    waiting = threading.Event()
    worker = Rounds(lambda: waiting.set() or False, pause=600)
    worker.max_silence_seconds = 0.2
    worker.start()
    assert waiting.wait(5)
    time.sleep(0.3)

    assert worker.healthy
    assert stop_workers([worker], 5)


def test_beat_outside_a_worker_does_nothing() -> None:
    """The jobs also run without a worker, e.g. in tests."""
    beat()


@pytest.mark.parametrize(
    ("moment", "hours"),
    [
        (datetime(2026, 12, 23, 18, 0), 10),
        (datetime(2026, 12, 23, 1, 0), 3),
        (datetime(2026, 12, 23, 4, 0), 24),
        # The clocks go forward at 2 in the night to the 28th of March 2027, and back in October
        (datetime(2027, 3, 27, 18, 0), 9),
        (datetime(2027, 10, 30, 18, 0), 11),
    ],
)
def test_the_nightly_run_comes_at_four_local_time(
    monkeypatch: pytest.MonkeyPatch, moment: datetime, hours: int
) -> None:
    """Not 24 hours after the start, whenever that was.

    :param moment: Local time of the start.
    :param hours: Real hours until the run.
    """
    monkeypatch.setenv("TZ", "Europe/Vienna")
    time.tzset()
    try:
        seconds = seconds_until_night(moment.replace(tzinfo=ZoneInfo("Europe/Vienna")))
    finally:
        monkeypatch.undo()
        time.tzset()

    assert seconds == hours * 3600
