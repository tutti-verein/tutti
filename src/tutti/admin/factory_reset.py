# SPDX-License-Identifier: AGPL-3.0-or-later
"""Factory reset of the whole instance by the app admin (#531).

Only on the website itself (decision of 05.12.2026): no route below ``/api/v1``, no MCP tool, and
the web routes in ``admin/app_routes.py`` refuse requests with Bearer tokens.

Two variants, both for the whole instance (a single group is deleted on its own page):

- ``CONTENT`` deletes every group with its data and stored files, every account with its catalog,
  owners, exports and counters, and the account-specific spellings of instruments. Kept are the
  users, the instrument list with its standard spellings, the reference catalog (pieces without
  an account) and the quota profiles, that is what an app admin set up for the instance. One
  empty account "Standard" takes the place of the old ones, as after the first migration. The
  rows go in the reverse order of the foreign keys of the models, so a table added later is
  emptied as well unless it is named in ``KEPT_TABLES`` or ``PARTLY_KEPT``. The deletes are
  Core statements on purpose, like the deletion of an account: the mapper events of history,
  quotas and sync would only book changes for rows that are about to disappear.
- ``EVERYTHING`` drops the schema and builds it again with the migrations
  (``schema.rebuild_schema``, as the demo reset does), and removes every stored file of groups,
  users and accounts. Afterwards the instance is a fresh installation.

Both end every session: ``CONTENT`` sets ``User.sessions_valid_from``, ``EVERYTHING`` removes the
users. The admin confirms by typing the name of the instance (``INSTANCE_NAME``). A line in the
application log (not in the database, which the reset empties) names variant, user and time.
While an account has to keep its books (``groups/retention.py``, #695) the reset is refused, the
app admin lifts that on the page of the account first. While an import or an account export is at
work it is refused as well, the job would write files for rows that are gone.
"""

import logging
import shutil
import uuid
from collections.abc import Callable
from contextlib import suppress
from enum import StrEnum

from sqlalchemy import ColumnElement, Engine, Table, delete, func, select, text, update
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import INSTANCE_CACHE, file_store
from tutti.groups.account_export import unfinished_exports
from tutti.groups.retention import allow_deletion, refusals
from tutti.i18n import N_, _
from tutti.models import (
    Account,
    AccountExport,
    AccountState,
    Group,
    ImportJob,
    ImportJobStatus,
    User,
)
from tutti.models.base import Base, utc_now
from tutti.schema import rebuild_schema

logger = logging.getLogger(__name__)

# Any fixed number; only the factory reset takes this advisory lock
LOCK_ID = 0x7475_7474_6972_7374
# Tables the variant CONTENT leaves alone: users and what the app admin set up for the instance
KEPT_TABLES = frozenset({"users", "instruments", "quota_profiles"})
# Tables the variant CONTENT empties only in part; the function names the rows that go
PARTLY_KEPT: dict[str, Callable[[Table], ColumnElement[bool]]] = {
    # Spellings of an account go with it, the standard ones belong to the instrument list
    "instrument_synonyms": lambda table: table.c.account_id.is_not(None),
    # Pieces of an account go with it, the reference catalog of the operator stays
    "pieces": lambda table: table.c.account_id.is_not(None),
}
# Stored files of users (pictures) and accounts (exports) live below these keys
USER_PREFIX = "users"
ACCOUNT_PREFIX = "accounts"
# Name of the account a fresh installation has (migration 0027)
STANDARD_ACCOUNT = "Standard"

# Marked with N_ and translated where raised: the texts are module constants
WRONG_CONFIRMATION = N_("Der eingegebene Name stimmt nicht mit dem Namen der Installation überein.")
BUSY = N_(
    "Gerade läuft noch ein Import oder ein Export eines Kontos. Bitte warte, bis er fertig ist, "
    "und setze Tutti dann zurück."
)
RUNNING = N_("Tutti wird gerade schon zurückgesetzt.")


class ResetVariant(StrEnum):
    """What the factory reset deletes."""

    CONTENT = "content"
    EVERYTHING = "everything"


class ResetError(Exception):
    """The reset was refused; the message is German and for people. Nothing has changed.

    :param message: Text for the user, translated.
    :param field: Name of the form field it belongs to, ``None`` for the reset as a whole.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def check_confirmation(settings: Settings, confirmation: str) -> None:
    """Checks the name the admin typed against the name of the instance.

    :param settings: Settings naming the instance.
    :param confirmation: Name as typed, compared after trimming spaces.
    :raises ResetError: When the name does not match.
    """
    if confirmation.strip() != settings.instance_name.strip():
        raise ResetError(_(WRONG_CONFIRMATION), "confirmation")


def check_idle(db: Session) -> None:
    """Checks that no import and no account export is at work.

    The check is not a lock: a job that starts right after it meets missing rows and fails like
    a job whose group was deleted. The window is short and accepted on purpose, locking every
    job queue for the reset would cost more than such a failed job.

    :param db: Database session.
    :raises ResetError: When one is running or waiting.
    """
    busy_import = db.scalar(
        select(ImportJob.id).where(ImportJob.status == ImportJobStatus.RUNNING).limit(1)
    )
    busy_export = db.scalar(select(AccountExport.id).where(*unfinished_exports()).limit(1))
    if busy_import is not None or busy_export is not None:
        raise ResetError(_(BUSY))


def check_retention(db: Session) -> None:
    """Checks that no account has data the law wants kept.

    :param db: Database session.
    :raises ResetError: When one has; names the accounts and how long.
    """
    if kept := refusals(db):
        raise ResetError(
            " ".join(
                [*kept, _("Die Löschsperre hebst du in der Verwaltung des jeweiligen Kontos auf.")]
            )
        )


def _log(step: str, variant: ResetVariant, user_id: uuid.UUID, subject: str) -> None:
    """Writes the line of the application log that outlasts the reset.

    Names the user by id and IdP subject, never by name or email; the time is the one of the log
    record.

    :param step: ``started``, ``finished`` or ``failed``.
    :param variant: Variant of the reset.
    :param user_id: Id of the app admin who started it.
    :param subject: IdP subject of that admin, still valid after a reset that removed the user.
    """
    logger.warning(
        "Factory reset %s (%s) by user %s, subject %s", step, variant.value, user_id, subject
    )


def _remove_group_files(
    settings: Settings, group_ids: list[uuid.UUID], prefixes: tuple[str, ...]
) -> None:
    """Removes the stored files of the groups and further prefixes; failures are only logged.

    Stored files go through ``file_store`` and so through every backend (local or S3). The caches
    of this instance (``INSTANCE_CACHE`` below ``DATA_DIR/<group_id>``) are no stored files: with
    S3 they lie only on the local disk of this instance, so they are removed there, as the
    deletion of an account does.

    :param settings: Settings naming the file store and the data directory.
    :param group_ids: Groups whose prefixes and local caches go.
    :param prefixes: Further key prefixes to remove.
    """
    store = file_store(settings)
    for prefix in [*(str(group_id) for group_id in group_ids), *prefixes]:
        try:
            store.delete_prefix(prefix)
        except Exception:  # noqa: BLE001 - the rows are gone, a stray file is no reason to fail
            logger.exception("Files below %s could not be removed", prefix)
    for group_id in group_ids:
        directory = settings.data_dir / str(group_id)
        shutil.rmtree(directory / INSTANCE_CACHE, ignore_errors=True)
        # An empty directory of the group is left over; anything still in it stays untouched
        with suppress(OSError):
            directory.rmdir()


def reset_content(db: Session, settings: Settings, user: User, confirmation: str) -> int:
    """Deletes every group and account with their data and files; users and setup stay.

    :param db: Database session, committed here; it holds no objects of deleted rows afterwards.
    :param settings: Settings naming the instance, the file store and the data directory.
    :param user: App admin who started the reset.
    :param confirmation: Name of the instance as typed by the admin.
    :return: Number of deleted groups.
    :raises ResetError: When the name does not match, a job is at work, books have to be kept or
        another reset runs; nothing has changed then.
    """
    check_confirmation(settings, confirmation)
    # Held until the commit: a second reset waits for nothing, it is refused
    if not db.scalar(select(func.pg_try_advisory_xact_lock(LOCK_ID))):
        raise ResetError(_(RUNNING))
    check_idle(db)
    check_retention(db)
    user_id, subject = user.id, user.oidc_subject
    _log("started", ResetVariant.CONTENT, user_id, subject)
    group_ids = list(db.scalars(select(Group.id)))
    allow_deletion(db)
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in KEPT_TABLES:
            continue
        rows = PARTLY_KEPT.get(table.name)
        db.execute(delete(table).where(rows(table)) if rows else delete(table))
    db.add(Account(name=STANDARD_ACCOUNT, state=AccountState.ACTIVE))
    # Sessions are cookies: every login before this moment counts as logged out
    db.execute(update(User).values(sessions_valid_from=utc_now()))
    db.commit()
    db.expunge_all()
    _remove_group_files(settings, group_ids, (ACCOUNT_PREFIX,))
    _log("finished", ResetVariant.CONTENT, user_id, subject)
    return len(group_ids)


def reset_everything(
    engine: Engine, settings: Settings, user_id: uuid.UUID, subject: str, confirmation: str
) -> None:
    """Drops all data, users and settings and builds an empty database like a fresh install.

    :param engine: Engine of the database; no connection of it may hold a transaction, the
        caller closes the session of its request first.
    :param settings: Settings naming the instance, the database, the file store and the data
        directory.
    :param user_id: Id of the app admin who started the reset, for the log.
    :param subject: IdP subject of that admin, for the log.
    :param confirmation: Name of the instance as typed by the admin.
    :raises ResetError: When the name does not match, a job is at work, books have to be kept or
        another reset runs; nothing has changed then.
    :raises Exception: Whatever dropping or migrating raised, after the line ``failed`` in the
        log; the transaction is rolled back and the files are kept.
    """
    check_confirmation(settings, confirmation)
    with engine.connect() as lock:
        if not lock.scalar(select(func.pg_try_advisory_lock(LOCK_ID))):
            raise ResetError(_(RUNNING))
        try:
            with Session(bind=lock) as db:
                check_idle(db)
                check_retention(db)
                group_ids = list(db.scalars(select(Group.id)))
            lock.commit()
            _log("started", ResetVariant.EVERYTHING, user_id, subject)
            try:
                rebuild_schema(engine, settings.database_url)
            except Exception:
                # Drop and migrations share one transaction: the old schema and its files stay
                _log("failed", ResetVariant.EVERYTHING, user_id, subject)
                raise
        finally:
            # The schema is new, the lock belongs to the session and goes with it as well
            lock.execute(text(f"SELECT pg_advisory_unlock({LOCK_ID})"))
            lock.commit()
    # Files only once the new schema stands, a failed rebuild keeps the data whole
    _remove_group_files(settings, group_ids, (USER_PREFIX, ACCOUNT_PREFIX))
    _log("finished", ResetVariant.EVERYTHING, user_id, subject)
