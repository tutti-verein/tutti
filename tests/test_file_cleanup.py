# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ``tutti.file_cleanup``: files go only when the database agrees (#203).

The session is a real one on its own connection, so ``commit()``, ``rollback()``,
``begin_nested()`` and ``close()`` behave as in operation. The tests write no rows and
therefore leave nothing behind in the database. The files live in the store of the
``settings`` fixture, a temporary directory per test.
"""

import hashlib
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_inventory_item, make_user
from tests.test_accounts import exported_archive
from tests.test_inventar_attachments import (
    PHOTO,
    image_bytes,
    import_group_items,
    rows,
    stored,
)
from tutti.config import Settings
from tutti.file_cleanup import PENDING, delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore, file_store
from tutti.groups.accounts import create_account
from tutti.models import InventoryItem
from tutti.modules.inventar import attachments as att
from tutti.modules.inventar.attachment_storage import file_key


@pytest.fixture
def store(settings: Settings) -> FileStore:
    """Gives the file store of the test settings.

    :param settings: Settings with a temporary data directory.
    :return: The store.
    """
    return file_store(settings)


@pytest.fixture
def db(migrated_engine: Engine) -> Iterator[Session]:
    """Opens a session of its own that commits for real, like ``get_db`` does.

    :param migrated_engine: Engine of the migrated test database.
    :return: Iterator yielding the session, closed afterwards.
    """
    with Session(migrated_engine, expire_on_commit=False) as session:
        yield session


def put(store: FileStore, key: str) -> str:
    """Writes a small file and returns its key.

    :param store: The store.
    :param key: Key of the file.
    :return: The key.
    """
    store.write_bytes(key, b"test content")
    return key


def present(store: FileStore, key: str) -> bool:
    """Tells whether a key exists in the store.

    :param store: The store.
    :param key: The key.
    :return: ``True`` when the file exists.
    """
    return store.size(key) is not None


# --- outermost transaction


def test_new_file_goes_when_the_transaction_rolls_back(db: Session, store: FileStore) -> None:
    """A file noted with delete_after_rollback is removed by rollback()."""
    key = put(store, "cleanup/new-1.bin")
    delete_after_rollback(db, store, [key])

    db.rollback()

    assert not present(store, key)


def test_new_file_stays_when_the_transaction_commits(db: Session, store: FileStore) -> None:
    """A file noted with delete_after_rollback is kept by commit()."""
    key = put(store, "cleanup/new-2.bin")
    delete_after_rollback(db, store, [key])

    db.commit()

    assert present(store, key)


def test_deleted_row_file_goes_after_commit(db: Session, store: FileStore) -> None:
    """A file noted with delete_after_commit is removed by commit(), not before."""
    key = put(store, "cleanup/old-1.bin")
    delete_after_commit(db, store, [key])
    assert present(store, key)

    db.commit()

    assert not present(store, key)


def test_deleted_row_file_stays_after_rollback(db: Session, store: FileStore) -> None:
    """A file noted with delete_after_commit survives rollback()."""
    key = put(store, "cleanup/old-2.bin")
    delete_after_commit(db, store, [key])

    db.rollback()

    assert present(store, key)


def test_empty_keys_are_skipped(db: Session, store: FileStore) -> None:
    """Empty and missing keys are ignored without error."""
    delete_after_commit(db, store, ["", None])  # type: ignore[list-item]
    delete_after_rollback(db, store, [])

    assert not db.info.get(PENDING)
    db.commit()
    db.rollback()


# --- savepoints


def test_rolled_back_savepoint_keeps_outer_new_file_and_drops_inner_one(
    db: Session, store: FileStore
) -> None:
    """A savepoint rollback removes only files written inside it, the outer one survives commit."""
    outer = put(store, "cleanup/sp-outer.bin")
    inner = put(store, "cleanup/sp-inner.bin")
    delete_after_rollback(db, store, [outer])

    savepoint = db.begin_nested()
    delete_after_rollback(db, store, [inner])
    savepoint.rollback()

    assert present(store, outer)
    assert not present(store, inner)
    db.commit()
    assert present(store, outer)


def test_savepoint_context_manager_with_exception_behaves_like_rollback(
    db: Session, store: FileStore
) -> None:
    """An exception inside ``with db.begin_nested()`` removes the inner file at once."""
    outer = put(store, "cleanup/ctx-outer.bin")
    inner = put(store, "cleanup/ctx-inner.bin")
    delete_after_rollback(db, store, [outer])

    with pytest.raises(RuntimeError), db.begin_nested():
        delete_after_rollback(db, store, [inner])
        raise RuntimeError("entry failed")

    assert not present(store, inner)
    assert present(store, outer)
    db.commit()
    assert present(store, outer)


def test_deletion_from_a_rolled_back_savepoint_is_forgotten(db: Session, store: FileStore) -> None:
    """A delete_after_commit noted in a rolled back savepoint removes nothing at the commit."""
    key = put(store, "cleanup/sp-del.bin")
    savepoint = db.begin_nested()
    delete_after_commit(db, store, [key])
    savepoint.rollback()

    db.commit()

    assert present(store, key)


def test_released_savepoint_hands_deletion_to_the_outer_commit(
    db: Session, store: FileStore
) -> None:
    """After sp.commit() the file is still there, the outer commit removes it."""
    key = put(store, "cleanup/rel-del.bin")
    savepoint = db.begin_nested()
    delete_after_commit(db, store, [key])
    savepoint.commit()
    assert present(store, key)

    db.commit()

    assert not present(store, key)


def test_released_savepoint_deletion_stays_after_outer_rollback(
    db: Session, store: FileStore
) -> None:
    """A deletion noted in a released savepoint is dropped when the outer transaction rolls back."""
    key = put(store, "cleanup/rel-del-rb.bin")
    savepoint = db.begin_nested()
    delete_after_commit(db, store, [key])
    savepoint.commit()

    db.rollback()

    assert present(store, key)


def test_released_savepoint_new_file_goes_with_the_outer_rollback(
    db: Session, store: FileStore
) -> None:
    """A new file of a released savepoint stays until the outer rollback removes it."""
    key = put(store, "cleanup/rel-new.bin")
    savepoint = db.begin_nested()
    delete_after_rollback(db, store, [key])
    savepoint.commit()
    assert present(store, key)

    db.rollback()

    assert not present(store, key)


def test_released_savepoint_new_file_stays_after_outer_commit(
    db: Session, store: FileStore
) -> None:
    """A new file of a released savepoint is kept when the outer transaction commits."""
    key = put(store, "cleanup/rel-new-ok.bin")
    with db.begin_nested():
        delete_after_rollback(db, store, [key])

    db.commit()

    assert present(store, key)


def test_nested_savepoints_hand_notes_outwards_step_by_step(db: Session, store: FileStore) -> None:
    """A deletion passes two released savepoints and acts only at the outer commit."""
    key = put(store, "cleanup/deep.bin")
    with db.begin_nested():
        with db.begin_nested():
            delete_after_commit(db, store, [key])
        assert present(store, key)
    assert present(store, key)

    db.commit()

    assert not present(store, key)


# --- close without commit


def test_close_without_commit_removes_new_files_and_keeps_deletions(
    db: Session, store: FileStore
) -> None:
    """close() acts like a rollback, as get_db does after an exception."""
    new = put(store, "cleanup/close-new.bin")
    old = put(store, "cleanup/close-old.bin")
    delete_after_rollback(db, store, [new])
    delete_after_commit(db, store, [old])

    db.close()

    assert not present(store, new)
    assert present(store, old)


# --- notes in a savepoint that is still open


def test_rollback_with_an_open_savepoint_removes_the_new_file(
    db: Session, store: FileStore
) -> None:
    """rollback() while a savepoint is open still removes a file noted for rollback."""
    key = put(store, "cleanup/open-sp-rollback.bin")
    db.begin_nested()
    delete_after_rollback(db, store, [key])

    db.rollback()

    assert not present(store, key)


def test_commit_with_an_open_savepoint_removes_the_deleted_file(
    db: Session, store: FileStore
) -> None:
    """commit() while a savepoint is open still removes a file noted for commit."""
    key = put(store, "cleanup/open-sp-commit.bin")
    db.begin_nested()
    delete_after_commit(db, store, [key])

    db.commit()

    assert not present(store, key)


def test_close_with_an_open_savepoint_removes_the_new_file(db: Session, store: FileStore) -> None:
    """close() while a savepoint is open acts as rollback and removes the new file."""
    key = put(store, "cleanup/open-sp-close.bin")
    db.begin_nested()
    delete_after_rollback(db, store, [key])

    db.close()

    assert not present(store, key)


# --- flush


def test_flush_in_between_changes_nothing(db: Session, store: FileStore) -> None:
    """A flush does not fire the notes, the outer commit still acts on them."""
    new = put(store, "cleanup/flush-new.bin")
    old = put(store, "cleanup/flush-old.bin")
    delete_after_rollback(db, store, [new])
    db.flush()
    delete_after_commit(db, store, [old])
    db.flush()
    assert present(store, new)
    assert present(store, old)

    db.commit()

    assert present(store, new)
    assert not present(store, old)


def test_flush_in_between_keeps_notes_for_rollback(db: Session, store: FileStore) -> None:
    """Notes made before and after a flush are all honoured by the rollback."""
    first = put(store, "cleanup/flush-rb-1.bin")
    second = put(store, "cleanup/flush-rb-2.bin")
    delete_after_rollback(db, store, [first])
    db.flush()
    delete_after_rollback(db, store, [second])

    db.rollback()

    assert not present(store, first)
    assert not present(store, second)


# --- integration: account import


def test_import_keeps_the_file_of_the_good_attachment_next_to_a_broken_one(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A broken photo is skipped in its savepoint, the good photo of the same item stays stored."""
    owner = make_user(db_session, "Besitzerin")
    account = create_account(db_session, "Stadtkapelle Beispielstadt", [owner])
    db_session.commit()
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    item = make_inventory_item(db_session, group, "Tenorposaune", number="IN-0100")
    att.add_attachment(db_session, settings, item, PHOTO, image_bytes(), "gut.jpg")
    att.add_attachment(db_session, settings, item, PHOTO, image_bytes(), "kaputt.jpg")
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    broken = b"this is not a picture"
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(tampered, "w") as target:
        document = json.loads(source.read("export.json"))
        entries = document["groups"][0]["modules"]["inventar"]["attachments"]
        bad = next(e for e in entries if e["filename"] == "kaputt.jpg")
        bad["sha256"] = hashlib.sha256(broken).hexdigest()
        for key in ("size", "bytes"):
            if key in bad:
                bad[key] = len(broken)
        for info in source.infolist():
            if info.filename == "export.json":
                target.writestr(info.filename, json.dumps(document).encode())
            elif info.filename == bad["path"]:
                target.writestr(info.filename, broken)
            else:
                target.writestr(info.filename, source.read(info.filename))

    _account, new_group, notes = import_group_items(db_session, settings, tampered)

    new_item = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == new_group.id)
    ).one()
    names = {a.filename: a for a in rows(db_session, new_item)}
    assert set(names) == {"gut.jpg"}
    assert any("übersprungen" in note for note in notes)
    assert stored(settings, file_key(names["gut.jpg"]))
