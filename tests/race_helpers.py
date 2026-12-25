# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runs two requests at the very same moment, on two real connections (#1107).

The usual test session never commits, so a second connection sees nothing of it. The tests with
``race`` therefore work on a database of their own (fixture ``factory`` in ``tests/test_races.py``).
"""

import threading
import time
import uuid
from collections.abc import Callable, Collection
from typing import Any

import pytest
from sqlalchemy import Connection, delete, event, text
from sqlalchemy.orm import Session, sessionmaker

from tutti.change_seq import lock_groups
from tutti.models.base import Base
from tutti.modules.ausschuss import common

# How long the second request may take until it waits for the first one, or until it is through
PATIENCE = 30

# What one request does in its session
Request = Callable[[Session], Any]


def race(
    factory: sessionmaker,
    first: Request,
    second: Request,
    during: str | tuple[str, ...] | None = None,
    then: Request | None = None,
) -> tuple[Any, Any]:
    """Lets a request come in while another one has done its work but not committed yet.

    The second one has to run into a lock of the first one. Only then the first one commits, so
    the second one goes on with what it read before or reads again. Without a lock it is through
    at once and the test fails: nothing would have kept the two apart.

    With ``during`` the second one comes in while the first one is still writing. That shows two
    requests that take the same locks in a different order: each waits for the other, and the
    database ends one of them with an error.

    With ``then`` the first one goes on while the second one waits. When the second one holds a
    row by then that ``then`` needs, the two wait for each other and Postgres ends one of them:
    the order of the locks is wrong.

    :param factory: Sessions that really commit.
    :param first: The request that is a moment earlier; it must not commit.
    :param second: The request that has to wait; its error is an outcome like its answer.
    :param during: Begin of the statement of the first one right after which the second one comes
        in, or several of them, whichever is first; ``None`` for the end of the first one.
    :param then: The rest of the first request, once the second one waits; its answer is not kept.
    :return: What the first one returned, and what the second one returned or raised.
    :raises AssertionError: When the second one never waited, or ``during`` was never sent.
    """
    outcome: list[Any] = []

    def run_second() -> None:
        """Runs the second request in a session of its own and keeps how it ended."""
        try:
            with factory() as db:
                answer = second(db)
                db.commit()
            outcome.append(answer)
        except Exception as error:  # noqa: BLE001 - the test looks at it
            outcome.append(error)

    thread = threading.Thread(target=run_second, daemon=True)
    with factory() as db:
        pid = db.scalar(text("SELECT pg_backend_pid()"))

        def let_in() -> None:
            """Starts the second request and waits until it runs into the first one."""
            thread.start()
            _wait_until_blocked(factory, pid, thread, outcome)

        if during is not None:

            def sent(conn, cursor, statement, parameters, context, many) -> None:  # noqa: ANN001
                """Lets the second request in after the statement looked for.

                :param conn: Connection of the first request.
                :param cursor: Cursor of the statement.
                :param statement: The statement just sent.
                :param parameters: Its parameters.
                :param context: Context of the statement.
                :param many: Whether it was sent for several rows at once.
                """
                if thread.ident is None and statement.startswith(during):
                    let_in()

            def watch(session: Session, transaction: Any, connection: Connection) -> None:
                """Watches the connection of a transaction that begins later.

                Loading the group context may commit, the request then goes on with a new one.

                :param session: Session of the first request.
                :param transaction: The transaction.
                :param connection: Its connection.
                """
                event.listen(connection, "after_cursor_execute", sent)

            watch(db, None, db.connection())
            event.listen(db, "after_begin", watch)
        try:
            answer = first(db)
            db.flush()
            if during is None:
                let_in()
            assert thread.ident is not None, f"the first request never sent: {during}"
            if then is not None:
                then(db)
            db.commit()
        finally:
            # Also after a failure: free the lock and leave no thread behind for the next test
            db.rollback()
            if thread.ident is not None:
                thread.join(timeout=PATIENCE)
    assert outcome, "the second request never came to an end"
    return answer, outcome[0]


def _wait_until_blocked(
    factory: sessionmaker, pid: int, thread: threading.Thread, outcome: list[Any]
) -> None:
    """Waits until another connection waits for a lock of this one.

    :param factory: Sessions for looking.
    :param pid: Backend that holds the lock.
    :param thread: The thread that has to wait.
    :param outcome: How it ended, for the message when it did not wait.
    :raises AssertionError: When it is through without waiting or does not get there.
    """
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    until = time.monotonic() + PATIENCE
    with factory() as watcher:
        while time.monotonic() < until:
            if watcher.scalar(waiting, {"pid": pid}):
                return
            assert thread.is_alive(), f"the second request did not wait: {outcome}"
            watcher.rollback()
            time.sleep(0.02)
    raise AssertionError("the second request never got to the lock")


def wait_for_locks(factory: sessionmaker, *threads: threading.Thread) -> None:
    """Waits until every one of the threads waits for a lock of the database.

    For tests that hold the lock themselves. A fixed time would prove nothing on a busy machine:
    a thread that has not reached its lock yet looks like one that waits. The threads may also wait
    for each other, so their waits are counted, not who holds the lock; each test worker has a
    database of its own.

    :param factory: Sessions for looking.
    :param threads: Threads that have to wait, each with one connection.
    :raises AssertionError: When one is through without waiting or does not get there.
    """
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
        " AND backend_type = 'client backend' AND wait_event_type = 'Lock'"
    )
    until = time.monotonic() + PATIENCE
    with factory() as watcher:
        while time.monotonic() < until:
            if watcher.scalar(waiting) >= len(threads):
                return
            assert all(thread.is_alive() for thread in threads), "a thread did not wait"
            watcher.rollback()
            time.sleep(0.02)
    raise AssertionError("not every thread got to its lock")


def delete_while_waiting(monkeypatch: pytest.MonkeyPatch, row: Base) -> None:
    """Lets a row of the committee vanish while a request of the test client waits for the lock.

    The client works in the session of the test, so a second connection is no use here: the row
    goes the moment the request asks for the lock, after it has loaded it.

    :param monkeypatch: Replaces the lock of the committee.
    :param row: The row, committed.
    """
    table, row_id = type(row).__table__, row.id

    def lock(db: Session, group_ids: Collection[uuid.UUID]) -> None:
        """Deletes the row past the session, then locks.

        :param db: Session of the request.
        :param group_ids: The groups.
        """
        db.connection().execute(delete(table).where(table.c.id == row_id))
        lock_groups(db, group_ids)

    monkeypatch.setattr(common, "lock_groups", lock)
