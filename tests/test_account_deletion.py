# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for deleting an account for good (#356): rules, rows, files, route and page."""

import logging
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    add_piece_entry,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_inventory_item,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.config import Settings
from tutti.filestore import S3FileStore, file_store, forget_stores
from tutti.groups.account_deletion import (
    BUSY,
    LAST_ACCOUNT,
    NOT_MARKED,
    WRONG_NAME,
    AccountGoneError,
    account_directory_key,
    delete_account,
)
from tutti.groups.account_export import archive_key, export_directory_key
from tutti.groups.accounts import AccountError, create_account
from tutti.history.service import record_event
from tutti.models import (
    Account,
    AccountExport,
    AccountState,
    AccountUsage,
    AttachmentKind,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeTopic,
    ExportState,
    Group,
    ImportJob,
    ImportJobStatus,
    Instrument,
    InstrumentSynonym,
    InventoryAttachment,
    InventoryCategory,
    InventoryItem,
    Loan,
    LoanTerms,
    Membership,
    ObjectEvent,
    ObjectLink,
    Piece,
    RecipientKind,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ScoreSet,
    Setlist,
    UsageDaily,
    UsageEvent,
    User,
    ValueKind,
    account_owners,
)
from tutti.modules.inventar.service import ensure_default_categories

NAME = "Musikverein Musterhausen"


def make_account(db: Session, name: str, state: AccountState = AccountState.ACTIVE) -> Account:
    """Creates an account with a fresh owner in the given state.

    :param db: Database session of the test, committed here.
    :param name: Name of the account.
    :param state: Lifecycle state to set.
    :return: The account.
    """
    account = create_account(db, name, [make_user(db, f"Besitzer {name}")])
    account.state = state
    db.commit()
    return account


def add_import_job(db: Session, group: Group, status: ImportJobStatus) -> ImportJob:
    """Adds an import job row to a group.

    :param db: Database session of the test, committed here.
    :param group: Group owning the job.
    :param status: Status of the job.
    :return: The job.
    """
    job = ImportJob(
        group_id=group.id,
        filename="noten.pdf",
        stored_name="noten.pdf",
        sha256="0" * 64,
        size_bytes=10,
        page_count=1,
        status=status,
    )
    db.add(job)
    db.commit()
    return job


def add_export(db: Session, account: Account, state: ExportState) -> AccountExport:
    """Adds an export row to an account.

    :param db: Database session of the test, committed here.
    :param account: Account owning the export.
    :param state: State of the export.
    :return: The export.
    """
    export = AccountExport(account_id=account.id, state=state)
    db.add(export)
    db.commit()
    return export


def fill_account(db: Session, settings: Settings, account: Account, tag: str) -> list[Group]:
    """Gives an account two groups with rows and stored files of many kinds.

    :param db: Database session of the test, committed here.
    :param settings: Settings naming the file store.
    :param account: Account to fill.
    :param tag: Short text that keeps the slugs unique.
    :return: The two groups.
    """
    store = file_store(settings)
    groups = []
    for number in (1, 2):
        group = make_group(db, f"{tag}-gruppe{number}", f"Gruppe {tag} {number}", account)
        member = make_user(db, f"Mitglied {tag} {number}")
        add_member(db, group, member, Role.EDITOR)
        score_set = make_score_set(db, group, f"Marsch {tag} {number}")
        setlist = make_setlist(db, group, f"Konzert {tag} {number}")
        add_piece_entry(db, setlist, score_set)
        item = make_inventory_item(db, group, f"Tuba {tag} {number}")
        # A category: inventory_items.category_id has no cascade and must not block the delete
        ensure_default_categories(db, group)
        item.category_id = db.scalars(
            select(InventoryCategory.id).where(InventoryCategory.group_id == group.id)
        ).first()
        db.flush()
        record_event(
            db,
            group_id=group.id,
            kind="noten.score_set",
            object_id=score_set.id,
            event="note",
            note="Hinweis",
        )
        add_import_job(db, group, ImportJobStatus.DONE)
        # The minutes of the committee (#592): meetings, items and decisions all cascade
        meeting = make_committee_meeting(db, group)
        make_committee_item(db, group, make_committee_section(db, group, meeting))
        make_committee_topic(db, group)
        # Loan terms (#419) go with the group through ON DELETE CASCADE
        db.add(
            LoanTerms(group_id=group.id, scope="noten", text="Bedingungen", updated_by_id=member.id)
        )
        db.add(UsageEvent(account_id=account.id, group_id=group.id, metric="storage", delta=5))
        db.add(
            UsageDaily(account_id=account.id, group_id=group.id, day=date(2026, 1, 1), metric="x")
        )
        db.commit()
        store.write_bytes(f"{group.id}/scores/{score_set.id}/datei.pdf", b"%PDF")
        store.write_bytes(f"{group.id}/logo.png", b"png")
        (settings.data_dir / str(group.id) / "cache").mkdir(parents=True, exist_ok=True)
        (settings.data_dir / str(group.id) / "cache" / "ordner.zip").write_bytes(b"zip")
        groups.append(group)
    # Member records (#709) belong to the account and go with it through ON DELETE CASCADE
    status = RegisterValue(account_id=account.id, kind=ValueKind.STATUS, name=f"Aktiv {tag}")
    person = RegisterPerson(account_id=account.id, member_number="1", last_name="Muster")
    db.add_all([status, person])
    db.flush()
    db.add(
        RegisterStatusPeriod(person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1))
    )
    db.add(Piece(account_id=account.id, title=f"Katalogstück {tag}"))
    db.add(
        AccountUsage(account_id=account.id, metric="vision_pages", period=date(1970, 1, 1), value=9)
    )
    db.commit()
    add_export(db, account, ExportState.DONE)
    store.write_bytes(f"{export_directory_key(account.id)}/x.zip", b"zip")
    return groups


def rows_of(db: Session, account_id: uuid.UUID, group_ids: list[uuid.UUID]) -> dict[str, int]:
    """Counts the rows that belong to an account and its groups, per table.

    :param db: Database session of the test.
    :param account_id: The account.
    :param group_ids: Ids of its groups.
    :return: Row count per table name.
    """

    def count(model: type, *conditions: object) -> int:
        """Counts the rows of one table that match all conditions.

        :param model: Mapped class of the table.
        :param conditions: Where clauses, all must hold.
        :return: Number of rows.
        """
        return db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0

    return {
        "accounts": count(Account, Account.id == account_id),
        "owners": db.scalar(
            select(func.count())
            .select_from(account_owners)
            .where(account_owners.c.account_id == account_id)
        )
        or 0,
        "groups": count(Group, Group.account_id == account_id),
        "pieces": count(Piece, Piece.account_id == account_id),
        "exports": count(AccountExport, AccountExport.account_id == account_id),
        "usage": count(AccountUsage, AccountUsage.account_id == account_id),
        "usage_events": count(UsageEvent, UsageEvent.account_id == account_id),
        "usage_daily": count(UsageDaily, UsageDaily.account_id == account_id),
        "score_sets": count(ScoreSet, ScoreSet.group_id.in_(group_ids)),
        "setlists": count(Setlist, Setlist.group_id.in_(group_ids)),
        "memberships": count(Membership, Membership.group_id.in_(group_ids)),
        "import_jobs": count(ImportJob, ImportJob.group_id.in_(group_ids)),
        "inventory": count(InventoryItem, InventoryItem.group_id.in_(group_ids)),
        "events": count(ObjectEvent, ObjectEvent.group_id.in_(group_ids)),
        "loan_terms": count(LoanTerms, LoanTerms.group_id.in_(group_ids)),
        "committee_meetings": count(CommitteeMeeting, CommitteeMeeting.group_id.in_(group_ids)),
        "committee_items": count(CommitteeItem, CommitteeItem.group_id.in_(group_ids)),
        "committee_topics": count(CommitteeTopic, CommitteeTopic.group_id.in_(group_ids)),
        "register_people": count(RegisterPerson, RegisterPerson.account_id == account_id),
        "register_values": count(RegisterValue, RegisterValue.account_id == account_id),
        "register_status_periods": db.scalar(
            select(func.count())
            .select_from(RegisterStatusPeriod)
            .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
            .where(RegisterPerson.account_id == account_id)
        )
        or 0,
    }


def stored(settings: Settings, key: str) -> bool:
    """Tells whether a file exists in the store.

    :param settings: Settings naming the file store.
    :param key: Key of the file.
    :return: True when the file exists.
    """
    return file_store(settings).size(key) is not None


@pytest.fixture
def two_accounts(db_session: Session) -> tuple[Account, Account]:
    """Creates a kept account and one marked for deletion, besides the default account.

    :param db_session: Test session.
    :return: The kept account and the account in state "deletion".
    """
    keep = make_account(db_session, "Behaltenes Konto")
    doomed = make_account(db_session, NAME, AccountState.DELETION)
    return keep, doomed


# --- the deletion itself


def test_delete_removes_all_rows_and_files_of_the_account_only(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """Rows and files of the deleted account vanish, those of another account stay."""
    keep, doomed = two_accounts
    keep_groups = fill_account(db_session, settings, keep, "a")
    doomed_groups = fill_account(db_session, settings, doomed, "b")
    keep_ids = [group.id for group in keep_groups]
    doomed_ids = [group.id for group in doomed_groups]
    keep_before = rows_of(db_session, keep.id, keep_ids)
    doomed_id, users_before = doomed.id, db_session.scalar(select(func.count()).select_from(User))
    assert all(count > 0 for count in rows_of(db_session, doomed_id, doomed_ids).values())

    result = delete_account(db_session, settings, doomed, NAME)

    assert (result.name, result.groups) == (NAME, 2)
    assert set(rows_of(db_session, doomed_id, doomed_ids).values()) == {0}
    assert rows_of(db_session, keep.id, keep_ids) == keep_before
    assert db_session.scalar(select(func.count()).select_from(User)) == users_before
    for group_id in doomed_ids:
        assert not stored(settings, f"{group_id}/logo.png")
        assert not (settings.data_dir / str(group_id)).exists()
    assert not stored(settings, f"{export_directory_key(doomed_id)}/x.zip")
    for group_id in keep_ids:
        assert stored(settings, f"{group_id}/logo.png")
        assert (settings.data_dir / str(group_id) / "cache" / "ordner.zip").exists()
    assert stored(settings, f"{export_directory_key(keep.id)}/x.zip")


def test_the_archive_a_moved_group_left_behind_goes_too(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """Its row goes with the group, so nobody would ever remove the file of the other account."""
    keep, doomed = two_accounts
    group = make_group(db_session, "umgezogen", account=doomed)
    left, other = (
        add_export(db_session, keep, ExportState.DONE),
        add_export(db_session, keep, ExportState.DONE),
    )
    left.group_id, left.module_key, left.file_name = group.id, "noten", f"export-{left.id}.zip"
    db_session.commit()
    keys = [archive_key(export) for export in (left, other)]
    for key in keys:
        file_store(settings).write_bytes(key, b"zip")

    delete_account(db_session, settings, doomed, NAME)

    assert [stored(settings, key) for key in keys] == [False, True]


def test_name_with_surrounding_spaces_is_accepted(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """The confirmation name is trimmed before it is compared."""
    _, doomed = two_accounts
    doomed_id = doomed.id

    result = delete_account(db_session, settings, doomed, f"  {NAME}  ")

    assert result.name == NAME
    assert db_session.get(Account, doomed_id) is None


@pytest.mark.parametrize("state", [AccountState.ACTIVE, AccountState.READ_ONLY])
def test_account_not_marked_for_deletion_is_refused(
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
    state: AccountState,
) -> None:
    """An active or read-only account is refused with NOT_MARKED and stays whole."""
    _, doomed = two_accounts
    doomed.state = state
    group = make_group(db_session, "bleibt", "Bleibt", doomed)
    group_id = group.id

    with pytest.raises(AccountError, match=NOT_MARKED):
        delete_account(db_session, settings, doomed, NAME)

    assert db_session.get(Group, group_id) is not None
    assert db_session.get(Account, doomed.id) is not None


def test_last_account_is_refused(db_session: Session, settings: Settings) -> None:
    """The only account of the installation cannot be deleted."""
    doomed = make_account(db_session, NAME, AccountState.DELETION)
    db_session.execute(delete(Account).where(Account.id != doomed.id))
    db_session.commit()
    doomed_id = doomed.id

    with pytest.raises(AccountError, match=LAST_ACCOUNT):
        delete_account(db_session, settings, doomed, NAME)

    assert db_session.get(Account, doomed_id) is not None


def test_wrong_name_is_refused(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A name that differs from the account name deletes nothing."""
    _, doomed = two_accounts
    group = make_group(db_session, "bleibt", "Bleibt", doomed)
    group_id = group.id

    with pytest.raises(AccountError, match=WRONG_NAME):
        delete_account(db_session, settings, doomed, "Anderer Name")

    assert db_session.get(Group, group_id) is not None


def test_running_import_blocks_the_deletion(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A running import job of one of the groups makes the deletion wait (BUSY)."""
    _, doomed = two_accounts
    group = make_group(db_session, "bleibt", "Bleibt", doomed)
    add_import_job(db_session, group, ImportJobStatus.RUNNING)
    group_id = group.id

    with pytest.raises(AccountError, match=BUSY):
        delete_account(db_session, settings, doomed, NAME)

    assert db_session.get(Group, group_id) is not None


def test_queued_export_blocks_the_deletion(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A queued export of the account makes the deletion wait (BUSY)."""
    _, doomed = two_accounts
    add_export(db_session, doomed, ExportState.QUEUED)
    doomed_id = doomed.id

    with pytest.raises(AccountError, match=BUSY):
        delete_account(db_session, settings, doomed, NAME)

    assert db_session.get(Account, doomed_id) is not None


# --- the route


def test_admin_deletes_the_account_and_is_sent_to_the_list(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
) -> None:
    """The app admin deletes with the right name: 303 to the list, the account is gone."""
    _, doomed = two_accounts
    doomed_id = doomed.id
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    response = client.post(
        f"/admin/accounts/{doomed_id}/delete",
        data={"confirm_name": NAME},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin/accounts"
    assert db_session.get(Account, doomed_id) is None
    assert "endgültig gelöscht" in client.get("/admin/accounts").text


def test_admin_with_wrong_name_gets_the_reason_and_nothing_is_deleted(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
) -> None:
    """A wrong name answers 400 with the German message and keeps the account."""
    _, doomed = two_accounts
    doomed_id = doomed.id
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    response = client.post(f"/admin/accounts/{doomed_id}/delete", data={"confirm_name": "Falsch"})

    assert response.status_code == 400
    assert WRONG_NAME in response.text
    assert db_session.get(Account, doomed_id) is not None


def test_normal_user_cannot_delete_an_account(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
) -> None:
    """A logged-in user who is no app admin gets 403 and nothing is deleted."""
    _, doomed = two_accounts
    doomed_id = doomed.id
    log_in(client, make_user(db_session, "Mitglied"), settings)

    response = client.post(f"/admin/accounts/{doomed_id}/delete", data={"confirm_name": NAME})

    assert response.status_code == 403
    assert db_session.get(Account, doomed_id) is not None


def test_account_owner_cannot_delete_their_own_account(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
) -> None:
    """An owner of the account is no app admin and cannot delete it."""
    _, doomed = two_accounts
    doomed_id, owner = doomed.id, doomed.owners[0]
    log_in(client, owner, settings)

    response = client.post(f"/admin/accounts/{doomed_id}/delete", data={"confirm_name": NAME})

    assert response.status_code == 403
    assert db_session.get(Account, doomed_id) is not None


def test_anonymous_cannot_delete_an_account(
    client: TestClient, db_session: Session, two_accounts: tuple[Account, Account]
) -> None:
    """Without a login the request is refused and nothing is deleted."""
    _, doomed = two_accounts
    doomed_id = doomed.id

    response = client.post(
        f"/admin/accounts/{doomed_id}/delete",
        data={"confirm_name": NAME},
        follow_redirects=False,
    )

    assert response.status_code in (302, 303, 307, 401, 403)
    assert db_session.get(Account, doomed_id) is not None


# --- the page


@pytest.mark.parametrize(
    ("state", "visible"),
    [
        (AccountState.DELETION, True),
        (AccountState.ACTIVE, False),
        (AccountState.READ_ONLY, False),
    ],
)
def test_page_offers_the_deletion_only_for_accounts_marked_for_it(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
    state: AccountState,
    visible: bool,
) -> None:
    """The section "Konto endgültig löschen" shows only in state "deletion"."""
    _, account = two_accounts
    account.state = state
    db_session.commit()
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    page = client.get(f"/admin/accounts/{account.id}").text

    assert ("Konto endgültig löschen" in page) is visible


def test_page_hides_the_deletion_for_the_only_account(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """With a single account in the installation the section is not offered."""
    account = make_account(db_session, NAME, AccountState.DELETION)
    db_session.execute(delete(Account).where(Account.id != account.id))
    db_session.commit()
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    page = client.get(f"/admin/accounts/{account.id}").text

    assert "Konto endgültig löschen" not in page


# --- more rows, other accounts and failures


BUCKET = "tutti-test"


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """Starts a simulated S3 with an empty bucket, as in ``test_scaling``.

    :param monkeypatch: Sets dummy credentials, so boto3 never looks for real ones.
    :return: Iterator yielding a client of the simulated S3.
    """
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "eu-central-1",
    }.items():
        monkeypatch.setenv(name, value)
    forget_stores()
    with mock_aws():
        client = boto3.client("s3", region_name="eu-central-1")
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-central-1"}
        )
        yield client
    forget_stores()


def test_delete_on_s3_removes_only_the_objects_of_the_deleted_account(
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
    s3: object,
    tmp_path: Path,
) -> None:
    """With the S3 backend the groups' and the account's prefixes go, those of the other stay."""
    s3_conf = settings.model_copy(
        update={
            "storage_backend": "s3",
            "s3_bucket": BUCKET,
            "s3_prefix": "tutti",
            "s3_region": "eu-central-1",
            "data_dir": tmp_path / "data",
        }
    )
    assert isinstance(file_store(s3_conf), S3FileStore)
    keep, doomed = two_accounts
    keep_groups = fill_account(db_session, s3_conf, keep, "a")
    doomed_groups = fill_account(db_session, s3_conf, doomed, "b")
    doomed_id = doomed.id
    doomed_keys = [f"{group.id}/logo.png" for group in doomed_groups] + [
        f"{account_directory_key(doomed_id)}/exports/extra.zip",
        f"{export_directory_key(doomed_id)}/x.zip",
    ]
    file_store(s3_conf).write_bytes(doomed_keys[-2], b"zip")
    keep_keys = [f"{group.id}/logo.png" for group in keep_groups] + [
        f"{export_directory_key(keep.id)}/x.zip"
    ]
    assert all(stored(s3_conf, key) for key in doomed_keys + keep_keys)

    delete_account(db_session, s3_conf, doomed, NAME)

    assert not any(stored(s3_conf, key) for key in doomed_keys)
    for group in doomed_groups:
        assert not stored(s3_conf, f"{group.id}/scores/anything")
    assert all(stored(s3_conf, key) for key in keep_keys)
    assert db_session.get(Account, doomed_id) is None


def test_job_of_another_account_loses_the_hint_to_a_deleted_piece(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A job of another account that suggests a piece of the deleted account stays, hint removed."""
    keep, doomed = two_accounts
    keep_group = make_group(db_session, "a-gruppe", "Gruppe a", keep)
    piece = Piece(account_id=doomed.id, title="Fremdes Stück")
    db_session.add(piece)
    db_session.commit()
    job = add_import_job(db_session, keep_group, ImportJobStatus.DONE)
    job.suggested_piece_id = piece.id
    db_session.commit()
    job_id, piece_id = job.id, piece.id

    delete_account(db_session, settings, doomed, NAME)

    kept = db_session.get(ImportJob, job_id)
    assert kept is not None
    assert kept.suggested_piece_id is None
    assert db_session.get(Piece, piece_id) is None


def test_daily_usage_of_a_moved_group_is_removed_but_other_rows_of_the_kept_account_stay(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A daily row with the group of the deleted account goes, even under another account_id."""
    keep, doomed = two_accounts
    doomed_group = make_group(db_session, "b-gruppe", "Gruppe b", doomed)
    keep_group = make_group(db_session, "a-gruppe", "Gruppe a", keep)
    db_session.add_all(
        [
            # Left behind by a group that moved from the kept account to the doomed one
            UsageDaily(
                account_id=keep.id, group_id=doomed_group.id, day=date(2026, 1, 1), metric="moved"
            ),
            UsageDaily(
                account_id=keep.id, group_id=keep_group.id, day=date(2026, 1, 1), metric="own"
            ),
        ]
    )
    db_session.commit()
    keep_id = keep.id

    delete_account(db_session, settings, doomed, NAME)

    metrics = set(
        db_session.scalars(select(UsageDaily.metric).where(UsageDaily.account_id == keep_id))
    )
    assert metrics == {"own"}


def test_queued_import_job_does_not_block_and_is_deleted(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """Only a running import blocks; a queued one is removed with its group."""
    _, doomed = two_accounts
    group = make_group(db_session, "b-gruppe", "Gruppe b", doomed)
    job = add_import_job(db_session, group, ImportJobStatus.QUEUED)
    job_id = job.id

    result = delete_account(db_session, settings, doomed, NAME)

    assert result.groups == 1
    assert db_session.get(ImportJob, job_id) is None


def test_synonyms_loans_links_and_attachments_go_with_the_account(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """Account synonyms, loans, short codes and attachment rows of the account cascade away."""
    keep, doomed = two_accounts
    group = make_group(db_session, "b-gruppe", "Gruppe b", doomed)
    item = make_inventory_item(db_session, group, "Tuba B")
    instrument = Instrument(name="Testinstrument 356", sort_order=999)
    db_session.add(instrument)
    db_session.flush()
    db_session.add_all(
        [
            InstrumentSynonym(instrument_id=instrument.id, account_id=doomed.id, synonym="tst-b"),
            InstrumentSynonym(instrument_id=instrument.id, account_id=keep.id, synonym="tst-a"),
            InstrumentSynonym(instrument_id=instrument.id, account_id=None, synonym="tst-std"),
            Loan(
                group_id=group.id,
                kind="inventar.item",
                object_id=item.id,
                recipient_kind=RecipientKind.TEXT,
                recipient_name="Erika Beispiel",
                issued_on=date(2026, 1, 1),
            ),
            ObjectLink(
                code="B356B356B3",
                group_id=group.id,
                kind="inventar.item",
                object_id=item.id,
            ),
            InventoryAttachment(
                group_id=group.id,
                item_id=item.id,
                kind=AttachmentKind.DOCUMENT,
                filename="anleitung.pdf",
                stored_name="x.pdf",
                content_type="application/pdf",
                size_bytes=4,
                sha256="0" * 64,
            ),
        ]
    )
    db_session.commit()
    group_id, doomed_id, keep_id = group.id, doomed.id, keep.id

    delete_account(db_session, settings, doomed, NAME)

    def count(model: type, *conditions: object) -> int:
        """Counts rows of one table.

        :param model: Mapped class of the table.
        :param conditions: Where clauses.
        :return: Number of rows.
        """
        return db_session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0

    assert count(InstrumentSynonym, InstrumentSynonym.account_id == doomed_id) == 0
    assert count(Loan, Loan.group_id == group_id) == 0
    assert count(ObjectLink, ObjectLink.group_id == group_id) == 0
    assert count(InventoryAttachment, InventoryAttachment.group_id == group_id) == 0
    assert count(InstrumentSynonym, InstrumentSynonym.account_id == keep_id) == 1
    assert count(InstrumentSynonym, InstrumentSynonym.account_id.is_(None)) >= 1


def test_deleting_an_account_that_is_already_gone_raises_account_gone(
    db_session: Session, settings: Settings, two_accounts: tuple[Account, Account]
) -> None:
    """A second call for the same account, whose row is gone, raises AccountGoneError."""
    _, doomed = two_accounts
    stale = Account(id=doomed.id, name=NAME, state=AccountState.DELETION)
    delete_account(db_session, settings, doomed, NAME)

    with pytest.raises(AccountGoneError):
        delete_account(db_session, settings, stale, NAME)


def test_failing_file_removal_is_only_logged(
    db_session: Session,
    settings: Settings,
    two_accounts: tuple[Account, Account],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When one prefix cannot be removed the deletion still returns, logs, and tries the rest."""
    _, doomed = two_accounts
    groups = fill_account(db_session, settings, doomed, "b")
    doomed_id, first, second = doomed.id, groups[0].id, groups[1].id
    store = file_store(settings)
    real_delete_prefix = store.delete_prefix
    seen: list[str] = []

    def failing(prefix: str) -> None:
        """Fails for the first group and removes everything else.

        :param prefix: Prefix to remove.
        :raises OSError: For the prefix of the first group.
        """
        seen.append(prefix)
        if prefix == str(first):
            raise OSError("storage down")
        real_delete_prefix(prefix)

    monkeypatch.setattr(store, "delete_prefix", failing)
    monkeypatch.setattr("tutti.groups.account_deletion.file_store", lambda _settings: store)

    with caplog.at_level(logging.ERROR, logger="tutti.groups.account_deletion"):
        result = delete_account(db_session, settings, doomed, NAME)

    assert (result.name, result.groups) == (NAME, 2)
    assert db_session.get(Account, doomed_id) is None
    assert f"Files below {first} could not be removed" in caplog.text
    assert sorted(seen) == sorted([str(first), str(second), account_directory_key(doomed_id)])
    assert not stored(settings, f"{second}/logo.png")
    assert not stored(settings, f"{export_directory_key(doomed_id)}/x.zip")
