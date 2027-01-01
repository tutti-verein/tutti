# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the factory reset of the instance (#531): both variants, rules, sessions, log, page."""

import logging
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import alembic.util
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, event, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.conftest import recreate_migrated_database
from tests.factories import make_group, make_user
from tests.helpers import iter_routes, log_in, sent_to_login
from tests.test_account_deletion import add_export, add_import_job, fill_account, make_account
from tutti.admin import app_routes, factory_reset
from tutti.admin.factory_reset import (
    BUSY,
    KEPT_TABLES,
    LOCK_ID,
    PARTLY_KEPT,
    RUNNING,
    STANDARD_ACCOUNT,
    WRONG_CONFIRMATION,
    ResetError,
    _remove_group_files,
    reset_content,
    reset_everything,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.main import ALL_ROUTERS, create_app
from tutti.mcp_server.gateway import GatewayError, check_path
from tutti.models import (
    Account,
    AccountingBooks,
    ExportState,
    Group,
    ImportJobStatus,
    Instrument,
    InstrumentSynonym,
    Piece,
    QuotaProfile,
    User,
)
from tutti.models.base import Base
from tutti.schema import expected_heads, upgrade_to_head

INSTANCE = "Tutti"

# One worker for the tests with a database of their own: they copy the same template (#891)
OWN_DATABASE = pytest.mark.xdist_group("factory_reset_own_database")
# Newest revision of the shipped migrations, the one the failing rebuild breaks
HEAD = next(iter(expected_heads() or {"none"}))
# Postgres before version 19 has room for about 14,900 locks with its default settings (measured
# with 18.6 for #1393), later versions for more. The rebuild needs them all at once
LOCK_LIMIT = 14_000


def count(db: Session, model: type, *conditions: Any) -> int:
    """Counts the rows of a table that match all conditions.

    :param db: Database session.
    :param model: Mapped class.
    :param conditions: Where clauses.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def fill_instance(db: Session, settings: Settings) -> list[Group]:
    """Gives the instance two accounts with groups, files and setup of the app admin.

    :param db: Database session of the test, committed here.
    :param settings: Settings naming the file store.
    :return: The groups of both accounts.
    """
    groups = fill_account(db, settings, make_account(db, "Konto Eins"), "eins")
    groups += fill_account(db, settings, make_account(db, "Konto Zwei"), "zwei")
    instrument = db.scalars(select(Instrument)).first()
    assert instrument is not None
    account = db.scalars(select(Account)).first()
    assert account is not None
    db.add(
        InstrumentSynonym(
            instrument_id=instrument.id, synonym="Konto-Schreibweise", account_id=account.id
        )
    )
    db.add(Piece(account_id=None, title="Referenzstück"))
    db.add(QuotaProfile(name="Klein"))
    db.commit()
    file_store(settings).write_bytes("users/someone/avatar.png", b"png")
    return groups


def test_content_reset_empties_groups_and_accounts_and_keeps_the_setup(
    db_session: Session, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Every table outside the kept ones is empty afterwards, files of groups and accounts go."""
    admin = make_user(db_session, "Admin", is_admin=True)
    groups = fill_instance(db_session, settings)
    admin.default_group_id = groups[0].id
    db_session.commit()
    users_before = count(db_session, User)
    instruments_before = count(db_session, Instrument)
    standard_synonyms = count(db_session, InstrumentSynonym, InstrumentSynonym.account_id.is_(None))

    with caplog.at_level(logging.WARNING, logger="tutti.admin.factory_reset"):
        deleted = reset_content(db_session, settings, admin, f"  {INSTANCE} ")

    assert deleted == len(groups)
    # The standard account is created anew and has its main books at once
    anew = {"accounts", "accounting_books"}
    for table in Base.metadata.sorted_tables:
        if table.name in KEPT_TABLES or table.name in PARTLY_KEPT or table.name in anew:
            continue
        rows = db_session.scalar(select(func.count()).select_from(table))
        assert rows == 0, table.name
    assert db_session.scalars(select(Account.name)).all() == [STANDARD_ACCOUNT]
    books = db_session.scalars(select(AccountingBooks.id)).all()
    assert books == db_session.scalars(select(Account.id)).all()
    assert count(db_session, User) == users_before
    assert count(db_session, Instrument) == instruments_before
    assert count(db_session, InstrumentSynonym) == standard_synonyms
    assert db_session.scalars(select(Piece.title)).all() == ["Referenzstück"]
    assert count(db_session, QuotaProfile) == 1
    kept_admin = db_session.get(User, admin.id)
    assert kept_admin is not None
    assert kept_admin.default_group_id is None
    assert kept_admin.sessions_valid_from is not None
    store = file_store(settings)
    for group in groups:
        assert store.size(f"{group.id}/logo.png") is None
        assert not (settings.data_dir / str(group.id)).exists()
    assert store.size("users/someone/avatar.png") == 3
    assert not list((settings.data_dir / "accounts").rglob("*.zip"))
    messages = [record.getMessage() for record in caplog.records]
    assert any(f"finished (content) by user {admin.id}" in message for message in messages)
    assert not any("Admin" in message for message in messages)


def test_reset_refuses_a_wrong_name(db_session: Session, settings: Settings) -> None:
    """A typo changes nothing."""
    admin = make_user(db_session, is_admin=True)
    group = make_group(db_session, "bleibt")

    with pytest.raises(ResetError, match=WRONG_CONFIRMATION):
        reset_content(db_session, settings, admin, "Tuti")

    assert db_session.get(Group, group.id) is not None


@pytest.mark.parametrize("busy", ["import", "export"])
def test_reset_waits_for_running_jobs(db_session: Session, settings: Settings, busy: str) -> None:
    """A running import or a waiting export would write files for rows that are gone."""
    admin = make_user(db_session, is_admin=True)
    group = make_group(db_session, "arbeitet")
    if busy == "import":
        add_import_job(db_session, group, ImportJobStatus.RUNNING)
    else:
        add_export(db_session, db_session.get(Account, group.account_id), ExportState.QUEUED)

    with pytest.raises(ResetError, match=BUSY):
        reset_content(db_session, settings, admin, INSTANCE)

    assert db_session.get(Group, group.id) is not None


def test_page_offers_the_export_of_every_account(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The backup comes first: a link to every account, then variant and confirmation."""
    account = make_account(db_session, "Konto Drei")
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/reset")

    assert page.status_code == 200
    assert f'href="/admin/accounts/{account.id}"' in page.text
    assert 'name="confirmation"' in page.text
    assert f"<strong>{INSTANCE}</strong>" in page.text
    assert 'href="/admin/reset"' in client.get("/admin/general").text


def test_route_resets_the_content_and_ends_every_session(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The own session ends at once, another user's session counts as logged out."""
    admin = make_user(db_session, is_admin=True)
    other = make_user(db_session, "Zweiter Admin", is_admin=True)
    group = make_group(db_session, "weg")
    other_client = TestClient(app)
    log_in(other_client, other, settings, login_age_seconds=5)
    assert other_client.get("/admin/general").status_code == 200
    log_in(client, admin, settings, login_age_seconds=5)

    done = client.post("/admin/reset", data={"variant": "content", "confirmation": INSTANCE})

    assert done.status_code == 200
    assert "Tutti wurde zurückgesetzt" in done.text
    assert db_session.get(Group, group.id) is None
    assert sent_to_login(client.get("/admin/reset", follow_redirects=False))
    login = other_client.get("/admin/general", follow_redirects=False)
    assert sent_to_login(login)


def test_a_login_after_the_reset_counts(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Only sessions from before the reset end, a login in the very same second counts too."""
    admin = make_user(db_session, is_admin=True)
    reset_content(db_session, settings, admin, INSTANCE)
    log_in(client, admin, settings)

    assert client.get("/admin/reset").status_code == 200


def test_route_shows_the_reason_and_keeps_the_data(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A wrong name answers 400 with the form, for both variants."""
    group = make_group(db_session, "bleibt")
    log_in(client, make_user(db_session, is_admin=True), settings)

    for variant in ("content", "everything"):
        page = client.post("/admin/reset", data={"variant": variant, "confirmation": "falsch"})

        assert page.status_code == 400
        assert WRONG_CONFIRMATION in page.text
    assert db_session.get(Group, group.id) is not None


def test_route_hands_everything_to_the_schema_rebuild(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The variant everything runs on the engine of the app and clears the own session."""
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(app_routes, "reset_everything", lambda *arguments: calls.append(arguments))
    admin = make_user(db_session, is_admin=True)
    log_in(client, admin, settings)

    done = client.post("/admin/reset", data={"variant": "everything", "confirmation": INSTANCE})

    assert done.status_code == 200
    assert len(calls) == 1
    assert calls[0][2:] == (admin.id, admin.oidc_subject, INSTANCE)
    assert sent_to_login(client.get("/admin/reset", follow_redirects=False))


def test_reset_is_missing_in_the_demo(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The nightly demo reset needs its marker, a factory reset would remove it."""
    app.state.settings = settings.model_copy(update={"demo_mode": True})
    log_in(client, make_user(db_session, is_admin=True), settings)

    assert client.get("/admin/reset").status_code == 404
    reset = client.post("/admin/reset", data={"variant": "content", "confirmation": INSTANCE})
    assert reset.status_code == 404


@pytest.fixture
def own_database(database_url: str) -> Iterator[str]:
    """Creates a database of its own for the variant everything, which drops the whole schema.

    It starts as a copy of a migrated template, so ``upgrade_to_head`` in the tests finds nothing
    to do (#891). The tests using it share one worker (``OWN_DATABASE``) and so the template.

    :param database_url: URL of the test database; the own database gets a suffix.
    :return: Iterator yielding the URL, the database is dropped afterwards.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_reset").render_as_string(hide_password=False)
    recreate_migrated_database(database_url, own)
    yield own
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{make_url(own).database}" WITH (FORCE)'))
    maintenance.dispose()


@OWN_DATABASE
def test_everything_leaves_a_fresh_installation(settings: Settings, own_database: str) -> None:
    """Users, groups and files go; the migrations bring the account and the instruments back."""
    own_settings = Settings(
        **{**settings.model_dump(), "database_url": own_database, "_env_file": None}
    )
    upgrade_to_head(own_database)
    engine: Engine = create_engine(own_database)
    try:
        with Session(engine) as db:
            fresh_instruments = count(db, Instrument)
            fresh_accounts = db.scalars(select(Account.name)).all()
            admin = make_user(db, "Admin", is_admin=True)
            groups = fill_instance(db, own_settings)
            admin_id, subject = admin.id, admin.oidc_subject
            group_ids = [group.id for group in groups]
        held: list[int] = []

        def count_locks(connection: Connection) -> None:
            """Notes how many locks the transaction holds that is about to commit.

            :param connection: The connection of the transaction.
            """
            own = "SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid()"
            # Through the driver, a statement of SQLAlchemy would begin the next transaction
            held.append(connection.exec_driver_sql(own).scalar_one())

        event.listen(engine, "commit", count_locks)
        reset_everything(engine, own_settings, admin_id, subject, INSTANCE)
        event.remove(engine, "commit", count_locks)

        # Too many: docs/betrieb.md names the setting of the server, a smaller rebuild is due
        assert max(held) < LOCK_LIMIT, f"The rebuild holds {max(held)} locks (#1393)"
        with Session(engine) as db:
            assert count(db, User) == 0
            assert count(db, Group) == 0
            assert count(db, QuotaProfile) == 0
            assert count(db, Instrument) == fresh_instruments
            assert db.scalars(select(Account.name)).all() == fresh_accounts
        store = file_store(own_settings)
        for group_id in group_ids:
            assert store.size(f"{group_id}/logo.png") is None
        assert store.size("users/someone/avatar.png") is None
    finally:
        engine.dispose()


@OWN_DATABASE
def test_everything_refuses_a_wrong_name(settings: Settings, own_database: str) -> None:
    """The schema stays when the name does not match."""
    own_settings = Settings(
        **{**settings.model_dump(), "database_url": own_database, "_env_file": None}
    )
    upgrade_to_head(own_database)
    engine = create_engine(own_database)
    try:
        with Session(engine) as db:
            make_user(db)
        with pytest.raises(ResetError):
            reset_everything(engine, own_settings, uuid.uuid4(), "sub", "falsch")
        with Session(engine) as db:
            assert count(db, User) == 1
    finally:
        engine.dispose()


def own_settings_for(settings: Settings, database_url: str) -> Settings:
    """Copies the test settings onto the database of its own.

    :param settings: Settings of the test.
    :param database_url: URL of the own database.
    :return: The settings.
    """
    return Settings(**{**settings.model_dump(), "database_url": database_url, "_env_file": None})


@OWN_DATABASE
def test_route_resets_everything_on_a_real_engine(settings: Settings, own_database: str) -> None:
    """The route closes its session, rebuilds the schema and leaves the admin logged out."""
    own_settings = own_settings_for(settings, own_database)
    upgrade_to_head(own_database)
    engine = create_engine(own_database)
    try:
        with Session(engine, expire_on_commit=False) as db:
            admin = make_user(db, "Admin", is_admin=True)
            make_group(db, "weg")
        with TestClient(create_app(own_settings)) as client:
            log_in(client, admin, own_settings, login_age_seconds=5)

            done = client.post(
                "/admin/reset", data={"variant": "everything", "confirmation": INSTANCE}
            )

            assert done.status_code == 200
            assert "Tutti wurde zurückgesetzt" in done.text
            assert sent_to_login(client.get("/admin/reset", follow_redirects=False))
        with Session(engine) as db:
            assert count(db, User) == 0
            assert count(db, Group) == 0
    finally:
        engine.dispose()


@OWN_DATABASE
def test_failed_rebuild_keeps_data_and_files(
    settings: Settings,
    own_database: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A late migration fails: tables, rows, revision and files are as before."""
    own_settings = own_settings_for(settings, own_database)
    upgrade_to_head(own_database)
    engine = create_engine(own_database)
    load = alembic.util.load_python_file

    def load_with_broken_head(directory: str, filename: str) -> ModuleType:
        """Loads a migration file and lets the newest revision fail.

        :param directory: Directory of the file.
        :param filename: Name of the file.
        :return: The module, with a failing ``upgrade`` for the head revision.
        """
        module = load(directory, filename)
        if getattr(module, "revision", None) == HEAD:

            def broken_upgrade() -> None:
                """Fails after the earlier migrations ran.

                :raises RuntimeError: Always.
                """
                raise RuntimeError("migration failed")

            module.upgrade = broken_upgrade
        return module

    try:
        with Session(engine) as db:
            make_user(db)
            group = make_group(db, "bleibt")
            group_id = group.id
        with engine.connect() as connection:
            tables_before = set(inspect(connection).get_table_names())
        file_store(own_settings).write_bytes(f"{group_id}/logo.png", b"png")
        monkeypatch.setattr(alembic.util, "load_python_file", load_with_broken_head)

        with (
            caplog.at_level(logging.WARNING, logger="tutti.admin.factory_reset"),
            pytest.raises(RuntimeError, match="migration failed"),
        ):
            reset_everything(engine, own_settings, uuid.uuid4(), "sub", INSTANCE)

        assert any("failed (everything)" in record.getMessage() for record in caplog.records)
        with engine.connect() as connection:
            assert set(inspect(connection).get_table_names()) == tables_before
            revisions = connection.scalars(text("SELECT version_num FROM alembic_version")).all()
            assert revisions == [HEAD]
        with Session(engine) as db:
            assert count(db, User) == 1
            assert db.get(Group, group_id) is not None
        assert file_store(own_settings).size(f"{group_id}/logo.png") == 3
    finally:
        engine.dispose()


@OWN_DATABASE
def test_a_running_reset_refuses_a_second_one(
    db_session: Session, settings: Settings, own_database: str
) -> None:
    """Both variants answer RUNNING while another connection holds the lock."""
    upgrade_to_head(own_database)
    own_settings = own_settings_for(settings, own_database)
    admin = make_user(db_session, is_admin=True)
    group = make_group(db_session, "bleibt")
    own_engine = create_engine(own_database)
    cases = (
        (settings.database_url, lambda: reset_content(db_session, settings, admin, INSTANCE)),
        (own_database, lambda: reset_everything(own_engine, own_settings, admin.id, "s", INSTANCE)),
    )
    try:
        for url, run in cases:
            holder = create_engine(url)
            with holder.connect() as connection:
                connection.execute(text(f"SELECT pg_advisory_lock({LOCK_ID})"))
                with pytest.raises(ResetError, match=RUNNING):
                    run()
                connection.execute(text(f"SELECT pg_advisory_unlock({LOCK_ID})"))
            holder.dispose()
    finally:
        own_engine.dispose()
    assert db_session.get(Group, group.id) is not None


def test_a_bearer_token_never_reaches_the_reset(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Only the website resets (decision of 05.12.2026): tokens of apps and MCP get nowhere."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    token = idp.token(groups=["tutti-admins"])
    group = make_group(db_session, "bleibt")

    page = client.get("/admin/reset", headers=bearer(token), follow_redirects=False)
    reset = client.post(
        "/admin/reset",
        data={"variant": "content", "confirmation": INSTANCE},
        headers=bearer(token),
        follow_redirects=False,
    )

    assert page.status_code == 404
    # A form post without the cookie meets the CSRF check of the app before the route
    assert reset.status_code == 403
    assert db_session.get(Group, group.id) is not None


def test_a_bearer_token_beside_the_cookie_gets_404(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A client of the API with an admin cookie as well is still turned away."""
    log_in(client, make_user(db_session, is_admin=True), settings)
    group = make_group(db_session, "bleibt")

    assert client.get("/admin/reset", headers=bearer("x")).status_code == 404
    reset = client.post(
        "/admin/reset",
        data={"variant": "content", "confirmation": INSTANCE},
        headers=bearer("x"),
    )
    assert reset.status_code == 404
    assert db_session.get(Group, group.id) is not None


def test_no_api_route_and_no_mcp_path_resets() -> None:
    """The reset has its web routes only; the MCP gateway refuses every way to them."""
    routes = [route for router in ALL_ROUTERS for route in iter_routes(router)]
    reset_routes = sorted(
        route.path
        for route in routes
        if route.endpoint in (app_routes.factory_reset, app_routes.reset_page)
    )
    assert reset_routes == ["/admin/reset", "/admin/reset"]
    # Nothing else calls the reset, neither the API, the MCP server nor a module
    source = Path(app_routes.__file__).parents[1]
    callers = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if re.search(r"reset_(content|everything)\(", path.read_text(encoding="utf-8"))
    }
    assert callers == {"admin/app_routes.py", "admin/factory_reset.py"}
    for path in ("/admin/reset", "/api/v1/g/beispielstadt/../../../admin/reset"):
        with pytest.raises(GatewayError):
            check_path(path)


def test_basic_auth_of_a_proxy_does_not_block_the_page(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Only Bearer tokens are refused; a proxy with Basic auth in front of the website is fine."""
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/reset", headers={"Authorization": "Basic dXNlcjpwdw=="})

    assert page.status_code == 200


def test_local_caches_go_and_an_empty_group_directory_with_them(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With S3 only the caches lie locally: they go, the empty directory too, other files stay."""

    class RemoteStore:
        """Stands in for S3, whose deletes never touch the local disk."""

        def delete_prefix(self, prefix: str) -> None:
            """Removes nothing locally.

            :param prefix: Ignored.
            """

    monkeypatch.setattr(factory_reset, "file_store", lambda _settings: RemoteStore())
    empty, busy = uuid.uuid4(), uuid.uuid4()
    for group_id in (empty, busy):
        cache = settings.data_dir / str(group_id) / "cache" / "folders"
        cache.mkdir(parents=True)
        (cache / "mappe.zip").write_bytes(b"zip")
    (settings.data_dir / str(busy) / "fremd.txt").write_bytes(b"x")

    _remove_group_files(settings, [empty, busy], ())

    assert not (settings.data_dir / str(empty)).exists()
    assert not (settings.data_dir / str(busy) / "cache").exists()
    assert (settings.data_dir / str(busy) / "fremd.txt").exists()
