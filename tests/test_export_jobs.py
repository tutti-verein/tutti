# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the job behind the exports of accounts and modules (#1044).

What the archives contain is tested in ``test_accounts.py`` and ``test_module_export.py``; here it
is about failing, interrupted, expired and simultaneous jobs and about read-only accounts.
"""

import threading
import zipfile
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_accounts import background_session  # noqa: F401  (fixture)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups import account_export
from tutti.groups.account_export import (
    ExportRunningError,
    archive_key,
    create_export,
    export_directory_key,
    fail_stale_exports,
    purge_expired,
    run_export,
)
from tutti.groups.accounts import AccountError, remove_owner
from tutti.models import (
    Account,
    AccountExport,
    AccountState,
    ExportState,
    GroupSlugAlias,
    Role,
    User,
)
from tutti.models.account import EXPORT_INTERRUPTED, EXPORT_SILENCE
from tutti.models.base import utc_now
from tutti.quotas.reconcile import ReconcileWorker


@pytest.fixture
def account(db_session: Session) -> Account:
    """Creates an account with one owner.

    :param db_session: Database session of the test.
    :return: The account.
    """
    account = Account(name="Stadtkapelle Beispielstadt")
    account.owners.append(make_user(db_session, name="Ina Besitz"))
    db_session.add(account)
    db_session.commit()
    return account


def running(db: Session, account: Account, silent_for: timedelta) -> AccountExport:
    """Stores a running export whose last sign of life is some time ago.

    :param db: Database session.
    :param account: Account of the export.
    :param silent_for: Time since the sign of life.
    :return: The export.
    """
    export = AccountExport(
        account_id=account.id,
        state=ExportState.RUNNING,
        created_at=utc_now() - timedelta(hours=2),
        heartbeat_at=utc_now() - silent_for,
    )
    db.add(export)
    db.commit()
    return export


def test_a_database_error_ends_the_export(
    db_session: Session, settings: Settings, account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure is recorded although the session refuses everything after the error."""
    export = create_export(db_session, account, account.owners[0])
    db_session.commit()
    monkeypatch.setattr(
        account_export, "build_archive", lambda db, *_: db.execute(text("SELECT nothing_there"))
    )

    run_export(lambda: nullcontext(db_session), settings, export.id)

    db_session.refresh(export)
    assert export.state == ExportState.FAILED and export.error and export.finished_at


def test_only_silent_exports_count_as_interrupted(
    db_session: Session, settings: Settings, account: Account
) -> None:
    """The restart of one instance leaves the export of another one alone."""
    alive = running(db_session, account, timedelta(minutes=1))
    silent = running(db_session, account, EXPORT_SILENCE + timedelta(seconds=1))

    before = [(e.current_state, e.current_error) for e in (alive, silent)]
    store = file_store(settings)
    for export in (alive, silent):
        archive = settings.data_dir / "x.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(b"ZIP")
        store.save(archive_key(export), archive)
    fail_stale_exports(db_session, settings)
    db_session.commit()

    assert before == [(ExportState.RUNNING, None), (ExportState.FAILED, EXPORT_INTERRUPTED)]
    assert (alive.state, silent.state) == (ExportState.RUNNING, ExportState.FAILED)
    assert silent.error == EXPORT_INTERRUPTED
    assert [store.size(archive_key(e)) for e in (alive, silent)] == [3, None]


def test_an_archive_that_could_not_be_recorded_is_deleted(
    db_session: Session, settings: Settings, account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is stored, then the database fails: nobody would ever find the file again."""
    export = create_export(db_session, account, account.owners[0])
    db_session.commit()
    real, stored = account_export._finish, []

    def finish(db: Session, export_id: object, **result: object) -> bool:
        """Fails the first time."""
        stored.append(file_store(settings).size(archive_key(export)))
        if len(stored) == 1:
            db.execute(text("SELECT nothing_there"))
        return real(db, export_id, **result)

    monkeypatch.setattr(account_export, "_finish", finish)

    run_export(lambda: nullcontext(db_session), settings, export.id)

    assert stored[0] and export.state == ExportState.FAILED
    assert file_store(settings).size(archive_key(export)) is None


def test_an_interrupted_export_does_not_block_the_next(
    db_session: Session, account: Account
) -> None:
    owner = account.owners[0]
    silent = running(db_session, account, EXPORT_SILENCE + timedelta(seconds=1))
    assert create_export(db_session, account, owner).state == ExportState.QUEUED

    silent.heartbeat_at = utc_now()
    db_session.commit()
    with pytest.raises(ExportRunningError):
        create_export(db_session, account, owner)


def test_a_given_up_export_leaves_no_file(
    db_session: Session, settings: Settings, account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that was only slow does not turn a failed export into a finished one."""
    export = create_export(db_session, account, account.owners[0])
    db_session.commit()

    def slow(db: Session, conf: Settings, of: Account, target: Path, beat: object) -> None:
        """Builds the archive while the export is given up."""
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("export.json", "{}")
        export.state = ExportState.FAILED
        db.commit()

    monkeypatch.setattr(account_export, "build_archive", slow)

    run_export(lambda: nullcontext(db_session), settings, export.id)

    assert export.state == ExportState.FAILED and export.file_name is None
    assert file_store(settings).size(archive_key(export)) is None


def test_building_gives_signs_of_life(
    db_session: Session, settings: Settings, account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long export is not taken for an interrupted one."""
    monkeypatch.setattr(account_export, "BEAT_SECONDS", 0.0)
    export = create_export(db_session, account, account.owners[0])
    db_session.commit()
    began = utc_now() - timedelta(hours=1)
    seen: list[bool] = []
    real = account_export.LiveArchive.open

    def look(archive: zipfile.ZipFile, *args: object, **options: object) -> object:
        """Sets the sign of life back and looks for a new one after the entry was opened."""
        export.heartbeat_at = began
        db_session.commit()
        entry = real(archive, *args, **options)
        db_session.refresh(export)
        seen.append(export.heartbeat_at > began)
        return entry

    monkeypatch.setattr(account_export.LiveArchive, "open", look)

    run_export(lambda: nullcontext(db_session), settings, export.id)

    assert export.state == ExportState.DONE
    assert len(seen) > 3 and all(seen)


def test_expired_archives_go_in_the_night(
    db_session: Session, settings: Settings, account: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They hold personal data and must not wait for the next export."""
    export = create_export(db_session, account, account.owners[0])
    db_session.commit()
    run_export(lambda: nullcontext(db_session), settings, export.id)
    key = f"{export_directory_key(account.id)}/{export.file_name}"
    purge_expired(db_session, settings)
    kept = file_store(settings).size(key)
    export.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    ReconcileWorker(lambda: nullcontext(db_session), settings)._purge_exports()

    assert kept and file_store(settings).size(key) is None
    assert export.file_name is None and export.state == ExportState.DONE


def test_a_module_of_a_read_only_account_can_be_exported(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    background_session: None,  # noqa: F811
) -> None:
    """``AccountState.READ_ONLY`` promises that the export goes on working, on the web and API."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))

    page = client.post("/g/beispiel/admin/export/noten", follow_redirects=False)
    answer = client.post("/api/v1/g/beispiel/export/noten", headers=headers)

    assert (page.status_code, answer.status_code) == (303, 202)
    states = db_session.scalars(select(AccountExport.state)).all()
    assert states == [ExportState.DONE] * 2


def test_read_only_keeps_every_other_rule(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without the right 403, in an account marked for deletion 404, an old short name leads on."""
    group = make_group(db_session, "beispiel")
    editor, member = make_user(db_session, "Notenwart"), make_user(db_session, "Mitglied")
    add_member(db_session, group, editor, Role.EDITOR)
    add_member(db_session, group, member)
    db_session.add(GroupSlugAlias(slug="frueher", group_id=group.id))
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    path = "/g/{}/admin/export/noten"

    log_in(client, member, settings)
    refused = client.post(path.format("beispiel"))
    log_in(client, editor, settings)
    old = client.get(path.format("frueher"), follow_redirects=False)
    group.account.state = AccountState.DELETION
    db_session.commit()
    gone = client.post(path.format("beispiel"))

    assert (refused.status_code, gone.status_code) == (403, 404)
    assert old.headers["location"] == path.format("beispiel")
    assert db_session.scalars(select(AccountExport)).all() == []


# --- two requests at the same time


@pytest.fixture
def shared_account(migrated_engine: Engine) -> Iterator[tuple[sessionmaker[Session], Account]]:
    """Commits an account with two owners, visible to several connections, and removes it again.

    :param migrated_engine: Engine of the test database.
    :return: Iterator yielding a session factory and the account.
    """
    factory = sessionmaker(migrated_engine, expire_on_commit=False)
    with factory() as db:
        owners = [make_user(db, name=name) for name in ("Ada Eins", "Bea Zwei")]
        account = Account(name="Gleichzeitig", owners=owners)
        db.add(account)
        db.commit()
    yield factory, account
    with factory() as db:
        db.execute(delete(Account).where(Account.id == account.id))
        db.execute(delete(User).where(User.id.in_([owner.id for owner in owners])))
        db.commit()


def at_once(
    factory: sessionmaker[Session], steps: list[Callable[[Session], object]]
) -> list[Exception]:
    """Runs steps in transactions of their own, all of them open before the first one commits.

    :param factory: Session factory of the test database.
    :param steps: What each transaction does.
    :return: The errors of the steps.
    """
    ready = threading.Barrier(len(steps))
    errors: list[Exception] = []

    def work(step: Callable[[Session], object]) -> None:
        """Runs one step.

        :param step: The step.
        """
        with factory() as db:
            db.execute(text("SELECT 1"))
            ready.wait(5)
            try:
                step(db)
                # Long enough for the other one to look before this one commits
                db.execute(text("SELECT pg_sleep(0.3)"))
                db.commit()
            except (AccountError, ExportRunningError) as error:
                errors.append(error)

    threads = [threading.Thread(target=work, args=(step,)) for step in steps]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    return errors


def test_a_double_click_starts_one_export(
    shared_account: tuple[sessionmaker[Session], Account],
) -> None:
    factory, account = shared_account

    errors = at_once(
        factory, [lambda db: create_export(db, account, account.owners[0]) for _ in range(2)]
    )

    with factory() as db:
        exports = db.scalars(select(AccountExport).where(AccountExport.account_id == account.id))
        assert len(exports.all()) == 1
    assert [type(error) for error in errors] == [ExportRunningError]


def test_two_admins_cannot_take_both_owners_away(
    shared_account: tuple[sessionmaker[Session], Account],
) -> None:
    factory, account = shared_account

    def remove(user_id: object) -> Callable[[Session], None]:
        """Builds the step that takes one owner away.

        :param user_id: The owner.
        :return: The step.
        """

        def step(db: Session) -> None:
            """Loads the owners as a page does and removes one."""
            loaded = db.get_one(Account, account.id)
            owner = next(user for user in loaded.owners if user.id == user_id)
            remove_owner(db, loaded, owner)

        return step

    errors = at_once(factory, [remove(owner.id) for owner in account.owners])

    with factory() as db:
        assert len(db.get_one(Account, account.id).owners) == 1
    assert [type(error) for error in errors] == [AccountError]


def test_the_archive_of_a_failed_export_is_deleted_later(
    db_session: Session, settings: Settings, account: Account
) -> None:
    """The file store may have been away when the export failed; the night tries again."""
    export = create_export(db_session, account, account.owners[0])
    export.state, export.finished_at = ExportState.FAILED, utc_now() - timedelta(days=1)
    db_session.commit()
    store = file_store(settings)
    store.write_bytes(archive_key(export), b"ZIP")

    purge_expired(db_session, settings)

    assert store.size(archive_key(export)) is None
