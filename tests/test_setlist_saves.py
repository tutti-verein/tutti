# SPDX-License-Identifier: AGPL-3.0-or-later
"""Saving a setlist (#1083): two saves at once or in between, large folders, all or nothing."""

import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from html import unescape
from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import ObjectDeletedError

from tests.api_helpers import FakeIdp, api_member, bearer, seen, use_fake_idp
from tests.factories import (
    add_member,
    add_piece_entry,
    forget_usage,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_score_files import instrument_named
from tutti.change_seq import lock_groups
from tutti.config import Settings
from tutti.groups.accounts import move_group
from tutti.models import (
    Account,
    Group,
    ImportJob,
    Piece,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistType,
)
from tutti.modules.importer.confirm import complete_lineup
from tutti.modules.importer.service import lock_job
from tutti.modules.noten import api as noten_api
from tutti.modules.noten.api import delete_setlist
from tutti.modules.noten.catalog.routes import (
    delete_lineup_line,
    form_values,
    lineup_from_existing_files,
    save_lineup_line,
    update_score_set,
)
from tutti.modules.noten.catalog.saving import (
    ScoreSetChangedError,
    lock_for_change,
    score_set_version,
)
from tutti.modules.noten.catalog.service import lock_score_set, remove_score_set
from tutti.modules.noten.scores.lineup import LineupInput, set_lineup
from tutti.modules.noten.scores.receipt import replace_receipt
from tutti.modules.noten.scores.service import ScoreSetGoneError
from tutti.modules.noten.setlists.routes import update_recordings
from tutti.modules.noten.setlists.service import (
    EntryDraft,
    SetlistChangedError,
    grant_share,
    lock_setlist,
    reopen,
    replace_entries,
    setlist_version,
)

API = "/api/v1/g/beispiel/setlists"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Gives the group ``beispiel``."""
    return make_group(db_session, "beispiel")


@pytest.fixture
def headers(app: FastAPI, settings: Settings, db_session: Session, group: Group) -> dict[str, str]:
    """Gives the headers of an editor of the group for the API."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


@pytest.fixture
def editor(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Gives a browser with an editor of the group logged in."""
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return client


def make_folder(db: Session, group: Group, *titles: str) -> tuple[Setlist, list[ScoreSet]]:
    """Creates a repertoire folder with a piece per title.

    :param db: Database session.
    :param group: The group.
    :param titles: Titles of the pieces.
    :return: The folder and the score sets in its order.
    """
    folder = Setlist(group_id=group.id, name="Mappe", kind=SetlistKind.REPERTOIRE)
    db.add(folder)
    db.commit()
    score_sets = [make_score_set(db, group, title) for title in titles]
    for score_set in score_sets:
        add_piece_entry(db, folder, score_set)
    db.expire_all()
    return folder, score_sets


def titles_of(db: Session, setlist: Setlist) -> list[str]:
    """Reads the titles and headings of a setlist from the database.

    :param db: Database session.
    :param setlist: The setlist.
    :return: One text per line, in order.
    """
    db.expire_all()
    return [e.text or e.score_set.piece.title for e in setlist.entries]


# The account a test moves its group to, removed again with everything else
NEW_ACCOUNT = "Neues Konto"


@pytest.fixture
def committed(migrated_engine: Engine) -> Iterator[sessionmaker]:
    """Gives sessions that really commit, and removes what the test left behind."""
    factory = sessionmaker(migrated_engine, expire_on_commit=False)
    yield factory
    with factory() as db:
        group = db.scalar(select(Group).where(Group.slug == "gleichzeitig"))
        if group is not None:
            account = group.account
            for setlist in db.scalars(select(Setlist).where(Setlist.group_id == group.id)).all():
                db.delete(setlist)
            db.commit()
            db.delete(group)
            db.commit()
            for piece in db.scalars(select(Piece).where(Piece.account_id == account.id)).all():
                db.delete(piece)
            forget_usage(db)
            if account.name == NEW_ACCOUNT:
                # A second account would change what later tests of this worker see (#1238)
                db.delete(account)
                db.commit()


def test_two_saves_at_the_same_time_do_not_mix(committed: sessionmaker) -> None:
    """The second save waits for the first and replaces its lines."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        folder, _ = make_folder(db, group, "A", "B")
        ids = [e.score_set_id for e in folder.entries]
        ids += [make_score_set(db, group, title).id for title in ("C", "D")]
        folder_id = folder.id
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def save(order: tuple[int, ...]) -> None:
        """Saves the folder with these pieces, having read it before the other save.

        :param order: Indexes into ``ids``.
        """
        with committed() as db:
            folder = db.get_one(Setlist, folder_id)
            assert len(folder.entries) == 2
            barrier.wait(timeout=20)
            try:
                lock_setlist(db, folder)
                drafts = [EntryDraft(SetlistEntryKind.PIECE, ids[index]) for index in order]
                replace_entries(db, folder, drafts)
                db.commit()
            except Exception as error:  # noqa: BLE001
                errors.append(error)

    orders = ((0, 1, 2), (1, 0, 3))
    threads = [threading.Thread(target=save, args=(order,)) for order in orders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    with committed() as db:
        found = db.scalars(
            select(SetlistEntry)
            .where(SetlistEntry.setlist_id == folder_id)
            .order_by(SetlistEntry.position)
        ).all()
    assert errors == []
    assert tuple(ids.index(entry.score_set_id) for entry in found) in orders
    assert [entry.position for entry in found] == [0, 1, 2]


def run_crosswise(
    committed: sessionmaker,
    first: Session,
    second: Callable[[Session], None],
    finish: Callable[[], None],
) -> None:
    """Runs a change that has to wait for an open transaction, then finishes both.

    :param committed: Sessions that really commit.
    :param first: Session whose open transaction holds a lock.
    :param second: The change that waits; gets a session of its own and commits it.
    :param finish: The rest of the first transaction, run once the other waits; then committed.
    """
    errors: list[Exception] = []
    pid = first.scalar(text("SELECT pg_backend_pid()"))

    def run_second() -> None:
        """Runs the change and keeps its error for the assertion."""
        try:
            with committed() as db:
                second(db)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=run_second)
    thread.start()
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    with committed() as watcher:
        for _attempt in range(200):
            if watcher.scalar(waiting, {"pid": pid}) or errors:
                break
            watcher.rollback()
            time.sleep(0.05)
    try:
        finish()
        first.commit()
    finally:
        first.rollback()
        thread.join(timeout=60)
    assert errors == []


@pytest.mark.parametrize("change", ["reopen", "share", "delete", "score_set"])
def test_other_changes_wait_for_a_save(committed: sessionmaker, change: str) -> None:
    """They lock the group before the rows too, else the two would block each other for good."""
    with committed() as db:
        folder, score_sets = make_folder(db, make_group(db, "gleichzeitig"), "A", "B")
        folder_id, gone, kept = folder.id, score_sets[0].id, score_sets[1].id
        if change == "reopen":
            folder.status = SetlistStatus.PLAYED
            db.commit()

    def other(db: Session) -> None:
        """Changes the folder while the save is open.

        :param db: Session of the change.
        """
        folder = db.get_one(Setlist, folder_id)
        if change == "reopen":
            reopen(db, folder)
        elif change == "share":
            grant_share(db, folder, None)
        else:
            db.delete(folder if change == "delete" else db.get_one(ScoreSet, gone))
            db.commit()

    with committed() as db:
        folder = db.get_one(Setlist, folder_id)
        lock_setlist(db, folder)

        def finish() -> None:
            """Writes the rows the other change wants as well."""
            folder.name = "Gespeichert"
            replace_entries(db, folder, [EntryDraft(SetlistEntryKind.PIECE, kept)])

        run_crosswise(committed, db, other, finish)
    with committed() as db:
        left = db.get(Setlist, folder_id)
        assert (left is None) == (change == "delete")
        if left is not None:
            assert left.name == "Gespeichert"
            assert [entry.score_set_id for entry in left.entries] == [kept]


def test_the_later_of_two_saves_of_a_score_set_notices_the_first(committed: sessionmaker) -> None:
    """It waits for the group and compares what the first one stored by then (#1297)."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        score_set_id = make_score_set(db, group, "A").id
        # Only the group and the right to see the purchase data matter here
        ctx = SimpleNamespace(group=group, can=lambda _permission: True)
    refused = []

    def later(db: Session) -> None:
        """Saves with the version from before the first save.

        :param db: Session of the save.
        """
        score_set = db.get_one(ScoreSet, score_set_id)
        before = score_set_version(score_set, ctx)
        try:
            lock_for_change(db, ctx, score_set, before)
        except ScoreSetChangedError:
            refused.append(score_set.piece.title)

    with committed() as db:
        score_set = db.get_one(ScoreSet, score_set_id)
        lock_for_change(db, ctx, score_set, score_set_version(score_set, ctx))

        def finish() -> None:
            """Changes the piece only."""
            score_set.piece.title = "B"

        run_crosswise(committed, db, later, finish)
    assert refused == ["B"]


def test_a_score_set_deleted_before_its_save_is_not_found(committed: sessionmaker) -> None:
    """Who saves the form while somebody deletes the score set gets 404, not an error page."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        score_set_id = make_score_set(db, group, "A").id
        ctx = SimpleNamespace(group=group, can=lambda _permission: True)
    refused = []

    def later(db: Session) -> None:
        """Sends the form, having found the score set before the deletion.

        :param db: Session of the save.
        """
        score_set = db.get_one(ScoreSet, score_set_id)
        form = form_values(ctx, score_set)
        with pytest.raises(HTTPException) as error:
            update_score_set(None, ctx, score_set, db, form)
        refused.append((error.value.status_code, type(error.value.__cause__)))

    with committed() as db:
        assert lock_score_set(db, score_set_id)
        run_crosswise(committed, db, later, lambda: db.delete(db.get_one(ScoreSet, score_set_id)))
    assert refused == [(404, ScoreSetGoneError)]


def part_file(score_set_id: uuid.UUID, instrument_id: uuid.UUID) -> ScoreFile:
    """Builds the row of a part; nothing is stored for it.

    :param score_set_id: The score set.
    :param instrument_id: Instrument of the part.
    :return: The row, not added yet.
    """
    return ScoreFile(
        score_set_id=score_set_id,
        role=ScoreFileRole.PART,
        instrument_id=instrument_id,
        stored_name="part.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )


def lineup_change(action: str, score_set_id: uuid.UUID, group: Group) -> Callable[[Session], None]:
    """Builds a change of the lineup as the page of the score set sends it.

    :param action: ``add`` a tuba, ``remove`` the trombone or take the lineup from the ``files``,
        with ``api`` over the API.
    :param score_set_id: The score set.
    :param group: Its group.
    :return: The change, for ``run_crosswise``.
    """
    ctx = SimpleNamespace(
        group=group, can=lambda _permission: True, membership=SimpleNamespace(instruments=[])
    )

    def change(db: Session) -> None:
        """Calls the route, which finds the score set as it is before the wait.

        :param db: Session of the request.
        """
        request = SimpleNamespace(session={})
        score_set = db.get_one(ScoreSet, score_set_id)
        if action == "add":
            save_lineup_line(request, ctx, score_set, db, instrument_named(db, "Tuba").id)
        elif action == "remove":
            delete_lineup_line(request, ctx, score_set, db, instrument_named(db, "Posaune").id)
        elif action == "api":
            noten_api.lineup_from_existing_files(ctx, score_set, db)
        else:
            lineup_from_existing_files(request, ctx, score_set, db)

    return change


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("add", {"Horn", "Posaune", "Tuba"}),
        ("remove", {"Horn"}),
        ("files", {"Horn"}),
        ("api", {"Horn"}),
    ],
)
def test_two_changes_of_a_lineup_at_once_both_stay(
    committed: sessionmaker, action: str, expected: set[str]
) -> None:
    """Each changes its own line, or takes the files there are by then (#1300)."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        score_set = make_score_set(db, group, "A")
        trombone = LineupInput(instrument_named(db, "Posaune").id, None, [])
        set_lineup(db, score_set, [trombone])
        score_set_id = score_set.id

    with committed() as db:
        score_set = db.get_one(ScoreSet, score_set_id)
        horn = instrument_named(db, "Horn")
        lock_groups(db, [score_set.group_id])

        def finish() -> None:
            """Adds the horn, to the files or to the lineup."""
            if action not in ("files", "api"):
                set_lineup(db, score_set, [trombone, LineupInput(horn.id, None, [])])
                return
            db.add(part_file(score_set_id, horn.id))

        run_crosswise(committed, db, lineup_change(action, score_set_id, group), finish)
        db.expire_all()
        assert {line.instrument.name for line in score_set.lineup} == expected


@pytest.mark.parametrize("is_new", [False, True])
def test_a_confirmed_import_keeps_the_lineup_changed_meanwhile(
    committed: sessionmaker, is_new: bool
) -> None:
    """The parts of the import are added to the lineup as it is once the import may change it."""
    with committed() as db:
        score_set = make_score_set(db, make_group(db, "gleichzeitig"), "A")
        trombone = LineupInput(instrument_named(db, "Posaune").id, None, [])
        horn = LineupInput(instrument_named(db, "Horn").id, None, [])
        if not is_new:
            set_lineup(db, score_set, [trombone])
        part = part_file(score_set.id, instrument_named(db, "Tuba").id)
        db.add(part)
        db.commit()
        score_set_id, part_id = score_set.id, part.id

    def finish_import(db: Session) -> None:
        """Completes the lineup after the import was saved, as the confirmation does.

        :param db: Session of the import.
        """
        complete_lineup(db, db.get_one(ScoreSet, score_set_id), [part_id], is_new=is_new)

    with committed() as db:
        score_set = db.get_one(ScoreSet, score_set_id)
        lock_groups(db, [score_set.group_id])
        run_crosswise(
            committed, db, finish_import, lambda: set_lineup(db, score_set, [trombone, horn])
        )
        db.expire_all()
        assert {line.instrument.name for line in score_set.lineup} == {"Horn", "Posaune", "Tuba"}


@pytest.mark.parametrize("action", ["add", "remove", "files", "api"])
def test_the_lineup_of_a_score_set_deleted_meanwhile_is_not_found(
    committed: sessionmaker, action: str
) -> None:
    """Whoever waited for the deletion gets 404, which this error becomes, and no error page."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        score_set_id = make_score_set(db, group, "A").id
    change = lineup_change(action, score_set_id, group)

    def later(db: Session) -> None:
        """Changes the lineup, having found the score set before the deletion.

        :param db: Session of the request.
        """
        with pytest.raises(ObjectDeletedError):
            change(db)

    with committed() as db:
        assert lock_score_set(db, score_set_id)
        run_crosswise(committed, db, later, lambda: db.delete(db.get_one(ScoreSet, score_set_id)))


def test_recordings_saved_at_once_are_not_replaced_unnoticed(committed: sessionmaker) -> None:
    """The later save waits for the first one and compares what is stored by then (#1300)."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        setlist_id = make_setlist(db, group, "Konzert").id
    ctx = SimpleNamespace(group=group)
    request = SimpleNamespace(session={})

    def later(db: Session) -> None:
        """Sends the dialog with the version from before the first save.

        :param db: Session of the save.
        """
        setlist = db.get_one(Setlist, setlist_id)
        seen_before = setlist_version(setlist)
        update_recordings(request, ctx, setlist, db, [""], ["https://b.example"], seen_before)

    with committed() as db:
        setlist = db.get_one(Setlist, setlist_id)
        lock_setlist(db, setlist)
        first = [{"label": None, "url": "https://a.example"}]

        def finish() -> None:
            """Saves the first recording."""
            setlist.recordings = first

        run_crosswise(committed, db, later, finish)
        db.expire_all()
        assert setlist.recordings == first
    assert request.session["flash"][0]["field"] == "version"


@pytest.mark.parametrize("change", ["file", "piece", "type", "receipt"])
def test_changes_around_a_setlist_lock_the_group_first(
    committed: sessionmaker, settings: Settings, change: str
) -> None:
    """A file, another piece, the name of a type and a receipt wait for the group as well."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        folder, score_sets = make_folder(db, group, "A")
        kind = SetlistType(group_id=group.id, name="Probelauf", position=90)
        file = ScoreFile(
            score_set_id=score_sets[0].id,
            role=ScoreFileRole.OTHER,
            stored_name="stimme.pdf",
            sha256="0" * 64,
            size_bytes=1,
            page_count=1,
        )
        db.add_all([kind, file])
        db.commit()
        account_id, folder_id, score_set_id = group.account_id, folder.id, score_sets[0].id
        kind_id, file_id = kind.id, file.id

    def other(db: Session) -> None:
        """Changes the row next to the setlist while the first transaction is open.

        :param db: Session of the change.
        """
        score_set = db.get_one(ScoreSet, score_set_id)
        if change == "receipt":
            upload = BytesIO(b"%PDF-1.4 Beleg")
            replace_receipt(db, settings, account_id, score_set, upload, "beleg.pdf")
            return
        if change == "file":
            db.get_one(ScoreFile, file_id).page_count = 2
        elif change == "type":
            db.get_one(SetlistType, kind_id).name = "Festumzug"
        else:
            score_set.piece = Piece(account_id=account_id, title="B")
        db.commit()

    with committed() as db:
        folder = db.get_one(Setlist, folder_id)
        lock_setlist(db, folder)

        def finish() -> None:
            """Writes the row the other change wants as well."""
            if change == "file":
                db.get_one(ScoreFile, file_id).page_count = 3
            elif change == "type":
                folder.kind, folder.type_id = SetlistKind.EVENT, kind_id
            else:
                db.get_one(ScoreSet, score_set_id).storage_location = "Schrank 2"

        run_crosswise(committed, db, other, finish)
    with committed() as db:
        score_set = db.get_one(ScoreSet, score_set_id)
        assert {
            "file": lambda: db.get_one(ScoreFile, file_id).page_count == 2,
            "type": lambda: db.get_one(Setlist, folder_id).type.name == "Festumzug",
            "piece": lambda: score_set.piece.title == "B",
            "receipt": lambda: score_set.receipt_filename == "beleg.pdf",
        }[change]()


def test_a_move_to_another_account_waits_for_a_loan(
    committed: sessionmaker, settings: Settings
) -> None:
    """The loan holds the group and then takes the score set, which the move must not hold yet."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        _folder, score_sets = make_folder(db, group, "A")
        target = Account(name=NEW_ACCOUNT)
        db.add(target)
        db.commit()
        group_id, target_id, score_set_id = group.id, target.id, score_sets[0].id

    def move(db: Session) -> None:
        """Moves the group.

        :param db: Session of the change.
        """
        move_group(db, db.get_one(Group, group_id), db.get_one(Account, target_id))
        db.commit()

    with committed() as db:
        lock_groups(db, [group_id])
        run_crosswise(committed, db, move, lambda: lock_score_set(db, score_set_id))
    with committed() as db:
        assert db.get_one(Group, group_id).account_id == target_id


@pytest.mark.parametrize("what", ["setlist", "score_set"])
def test_a_deletion_waits_for_the_import_that_names_it(
    committed: sessionmaker, settings: Settings, what: str
) -> None:
    """Who confirms an import holds it and then takes the group, a deletion does the same."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        setlist, score_set = make_setlist(db, group), make_score_set(db, group)
        job = ImportJob(
            group_id=group.id,
            filename="marsch.pdf",
            stored_name="marsch.pdf",
            sha256="0" * 64,
            size_bytes=1,
            page_count=1,
            setlist_id=setlist.id,
            target_score_set_id=score_set.id,
        )
        db.add(job)
        db.commit()
        group_id, setlist_id, score_set_id = group.id, setlist.id, score_set.id
        job_id = job.id

    def delete(db: Session) -> None:
        """Deletes the setlist or the score set.

        :param db: Session of the change.
        """
        if what == "setlist":
            delete_setlist(None, db.get_one(Setlist, setlist_id), db)
            return
        score_set = db.get_one(ScoreSet, score_set_id)
        remove_score_set(db, settings, db.get_one(Group, group_id), score_set)

    with committed() as db:
        lock_job(db, db.get_one(ImportJob, job_id))
        run_crosswise(committed, db, delete, lambda: lock_groups(db, [group_id]))
    with committed() as db:
        job = db.get_one(ImportJob, job_id)
        left = {"setlist": job.setlist_id, "score_set": job.target_score_set_id}
        assert left[what] is None


def test_two_renames_at_the_same_time_keep_the_order(committed: sessionmaker) -> None:
    """The second sorts the folder with the title and the places of the first."""
    with committed() as db:
        folder, score_sets = make_folder(db, make_group(db, "gleichzeitig"), "A", "B", "C")
        folder.sort_mode = SetlistSortMode.ALPHABETICAL
        db.commit()
        folder_id = folder.id
        first_piece, last_piece = score_sets[0].piece_id, score_sets[2].piece_id

    def rename_last(db: Session) -> None:
        """Moves the last piece to the front.

        :param db: Session of the change.
        """
        db.get_one(Piece, last_piece).title = "0"
        db.commit()

    with committed() as db:
        db.get_one(Piece, first_piece).title = "D"
        db.flush()
        run_crosswise(committed, db, rename_last, lambda: None)
    with committed() as db:
        entries = db.get_one(Setlist, folder_id).entries
        assert [entry.score_set.piece.title for entry in entries] == ["0", "B", "D"]
        assert [entry.position for entry in entries] == [0, 1, 2]


def test_a_position_is_taken_only_once(db_session: Session, group: Group) -> None:
    """The database refuses a second line at the same place."""
    setlist = make_setlist(db_session, group)
    for heading in ("Pause", "Zugabe"):
        db_session.add(
            SetlistEntry(
                group_id=group.id,
                setlist_id=setlist.id,
                position=0,
                kind=SetlistEntryKind.HEADING,
                text=heading,
            )
        )
    db_session.flush()
    with pytest.raises(IntegrityError, match="uq_setlist_entries_setlist_id_position"):
        db_session.connection().exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")


def test_version_follows_saves_but_not_the_catalog(db_session: Session, group: Group) -> None:
    """A renamed piece is no save of the setlist, everything a save replaces is."""
    folder, (first, _) = make_folder(db_session, group, "A", "B")
    known = setlist_version(folder)
    first.piece.title = "Anders"
    db_session.commit()
    assert setlist_version(folder) == known

    # Not even in alphabetical order, where the new title moves the piece
    folder.sort_mode = SetlistSortMode.ALPHABETICAL
    db_session.commit()
    known = setlist_version(folder)
    first.piece.title = "Zuletzt"
    db_session.commit()
    assert titles_of(db_session, folder) == ["B", "Zuletzt"]
    assert setlist_version(folder) == known

    versions = {known}
    folder.name = "Neue Mappe"
    versions.add(setlist_version(folder))
    replace_entries(db_session, folder, [EntryDraft(SetlistEntryKind.PIECE, first.id)])
    versions.add(setlist_version(folder))
    folder.status = SetlistStatus.PLAYED
    versions.add(setlist_version(folder))
    assert len(versions) == 4

    with pytest.raises(SetlistChangedError):
        lock_setlist(db_session, folder, known)


def test_api_refuses_an_outdated_version(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    """A save in between is a 409, a save without ``version`` a 422."""
    folder, _ = make_folder(db_session, group, "A", "B")
    url = f"{API}/{folder.id}"
    known = client.get(url, headers=headers).json()["version"]
    body = {"name": "Von A", "kind": "repertoire", "version": known}
    saved = client.put(url, headers=headers, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] != known

    refused = client.put(url, headers=headers, json={**body, "name": "Von B", "entries": []})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "version_conflict"
    assert client.get(url, headers=headers).json() == saved.json()

    again = {**body, "name": "Von B", "version": saved.json()["version"]}
    assert client.put(url, headers=headers, json=again).status_code == 200
    del again["version"]
    assert client.put(url, headers=headers, json=again).status_code == 422


def test_api_saves_all_or_nothing(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    """A refused recording or entry leaves name and entries as they were."""
    folder, (first, _) = make_folder(db_session, group, "A", "B")
    body = {
        "name": "Nachher",
        "kind": "repertoire",
        "entries": [{"kind": "piece", "score_set_id": str(first.id)}],
        **seen(client, f"{API}/{folder.id}", headers),
    }
    recording = {"label": "x", "url": "https://example.org/a"}
    answer = client.put(
        f"{API}/{folder.id}", headers=headers, json={**body, "recordings": [recording]}
    )
    assert answer.status_code == 422, answer.text
    broken = {**body, "entries": [*body["entries"], {"kind": "heading", "text": " "}]}
    assert client.put(f"{API}/{folder.id}", headers=headers, json=broken).status_code == 422
    assert titles_of(db_session, folder) == ["A", "B"]
    assert folder.name == "Mappe"


def test_api_creates_nothing_with_an_invalid_entry(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    """A piece of nowhere leaves no empty setlist behind."""
    entry = {"kind": "piece", "score_set_id": str(uuid.uuid4())}
    body = {"name": "Konzert", "kind": "event", "entries": [entry]}
    assert client.post(API, headers=headers, json=body).status_code == 422
    assert db_session.scalars(select(Setlist)).all() == []


def test_blank_names_are_refused(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    """Spaces are no name, and spaces around a name go."""
    body = {"name": "  ", "kind": "event"}
    assert client.post(API, headers=headers, json=body).status_code == 422
    created = client.post(API, headers=headers, json={**body, "name": " Konzert "})
    assert created.json()["name"] == "Konzert"
    url = f"{API}/{created.json()['id']}"
    known = {"version": created.json()["version"]}
    assert client.put(url, headers=headers, json={**body, **known}).status_code == 422


def test_blank_name_in_the_form_is_refused(
    editor: TestClient, db_session: Session, group: Group
) -> None:
    """The form follows the same rule; the page of the form shows the message at the field."""
    refused = editor.post("/g/beispiel/setlists", data={"name": "  "}, follow_redirects=False)
    assert refused.status_code == 422
    message = "Bitte einen Namen angeben."
    assert f'data-nw-form-error="{message}" data-field="name"' in refused.text
    assert db_session.scalars(select(Setlist)).all() == []


def test_blank_name_on_the_edit_page_keeps_the_lines(
    editor: TestClient, db_session: Session, group: Group
) -> None:
    """The page comes back with what was entered, and nothing is saved."""
    folder, _ = make_folder(db_session, group, "A")
    refused = editor.post(
        f"/g/beispiel/setlists/{folder.id}/edit",
        data={
            "name": "  ",
            "kind": "repertoire",
            "entries": "1",
            "entry_kind": ["heading"],
            "entry_value": ["Eröffnung"],
        },
    )
    assert refused.status_code == 400
    assert "Bitte einen Namen angeben." in refused.text
    assert 'value="Eröffnung"' in unescape(refused.text)
    assert titles_of(db_session, folder) == ["A"]


def test_folder_of_600_pieces_can_be_saved(
    editor: TestClient, db_session: Session, group: Group
) -> None:
    """Two form fields per line stay below the limit of the route."""
    folder, _ = make_folder(db_session, group)
    pieces = [Piece(account_id=group.account_id, title=f"Stück {n}") for n in range(600)]
    score_sets = [
        ScoreSet(group_id=group.id, piece=piece, status=ScoreSetStatus.COMPLETE) for piece in pieces
    ]
    db_session.add_all(score_sets)
    db_session.commit()
    answer = editor.post(
        f"/g/beispiel/setlists/{folder.id}/edit",
        data={
            "name": "Mappe",
            "kind": "repertoire",
            "entries": "1",
            "entry_kind": ["piece"] * 600,
            "entry_value": [str(score_set.id) for score_set in score_sets],
        },
        follow_redirects=False,
    )
    assert answer.status_code == 303, answer.text[:300]
    assert len(titles_of(db_session, folder)) == 600


def version_in(page: str) -> str:
    """Reads the version the edit page sends along.

    :param page: HTML of the page.
    :return: The version.
    """
    return re.search(r'name="version" value="(\w+)"', page)[1]


def test_edit_page_keeps_the_input_when_somebody_else_saved(
    editor: TestClient, db_session: Session, group: Group
) -> None:
    """The page comes back with the own lines; saving again then replaces the other save."""
    folder, (first, second) = make_folder(db_session, group, "Alpenmarsch", "Bergwalzer")
    url = f"/g/beispiel/setlists/{folder.id}/edit"
    mine = {
        "name": "Meine Fassung",
        "kind": "repertoire",
        "sort_mode": "manual",
        "entries": "1",
        "entry_kind": ["heading", "piece"],
        "entry_value": ["Eröffnung", str(second.id)],
        "version": version_in(editor.get(url).text),
    }
    replace_entries(db_session, folder, [EntryDraft(SetlistEntryKind.PIECE, first.id)])
    db_session.commit()

    conflict = editor.post(url, data=mine, follow_redirects=False)
    page = unescape(conflict.text)
    assert conflict.status_code == 409
    assert "Jemand hat inzwischen gespeichert" in page
    assert 'value="Meine Fassung"' in page
    assert 'value="Eröffnung"' in page
    assert str(second.id) in page
    assert str(first.id) not in page
    assert "data-unsaved>" in page
    assert titles_of(db_session, folder) == ["Alpenmarsch"]

    mine["version"] = version_in(conflict.text)
    assert editor.post(url, data=mine, follow_redirects=False).status_code == 303
    assert titles_of(db_session, folder) == ["Eröffnung", "Bergwalzer"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"name": " "}, "name"),
        ({"entry_value": ["Eröffnung", "PIECE", "x" * 501]}, "entry_value"),
    ],
    ids=["name", "heading"],
)
def test_a_refused_setlist_marks_the_field(
    editor: TestClient,
    db_session: Session,
    group: Group,
    changes: dict[str, Any],
    field: str,
) -> None:
    """The name or the one line whose heading is too long, not the headings before it (#1264)."""
    folder, (first, _) = make_folder(db_session, group, "Alpenmarsch", "Bergwalzer")
    url = f"/g/beispiel/setlists/{folder.id}/edit"
    form = {
        "name": "Mappe",
        "kind": "repertoire",
        "sort_mode": "manual",
        "entries": "1",
        "entry_kind": ["heading", "piece", "heading"],
        "entry_value": ["Eröffnung", "PIECE", "Zugabe"],
        "version": version_in(editor.get(url).text),
    } | changes
    form["entry_value"] = [
        str(first.id) if value == "PIECE" else value for value in form["entry_value"]
    ]

    page = editor.post(url, data=form, follow_redirects=False)

    assert page.status_code in (400, 409, 422)
    assert list(refused_fields(page.text)) == [field]
    assert page.text.count('aria-invalid="true"') == 1
    assert "Nichts wurde gespeichert." in page.text


def test_refused_lines_come_back_with_the_known_version(
    editor: TestClient, db_session: Session, group: Group
) -> None:
    """Another error must not hide that somebody else saved as well."""
    folder, (first, _) = make_folder(db_session, group, "Alpenmarsch", "Bergwalzer")
    url = f"/g/beispiel/setlists/{folder.id}/edit"
    known = version_in(editor.get(url).text)
    twice = {
        "name": "Doppelt",
        "kind": "repertoire",
        "entries": "1",
        "entry_kind": ["piece", "piece"],
        "entry_value": [str(first.id), str(first.id)],
        "version": known,
    }
    refused = editor.post(url, data=twice, follow_redirects=False)
    assert refused.status_code == 400
    assert "nur einmal in einer Mappe" in refused.text
    assert 'value="Doppelt"' in refused.text
    assert version_in(refused.text) == known
    assert titles_of(db_session, folder) == ["Alpenmarsch", "Bergwalzer"]
