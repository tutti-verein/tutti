# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for accounts: administration, owners, states, export and import."""

import hashlib
import io
import json
import zipfile
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_setlist, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.account_export import export_directory, run_export
from tutti.groups.account_import import AccountImportError, import_archive
from tutti.groups.accounts import (
    AccountError,
    accounts_visible,
    create_account,
    default_account,
    remove_owner,
)
from tutti.groups.roles import standard_role
from tutti.models import (
    Account,
    AccountExport,
    AccountState,
    ExportState,
    Group,
    Instrument,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetLineupEntry,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    User,
)
from tutti.models.base import utc_now
from tutti.storage import score_set_directory


def pdf_bytes() -> bytes:
    """Builds a one-page PDF without content.

    :return: File content.
    """
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def add_file(db: Session, settings: Settings, score_set: ScoreSet, content: bytes) -> ScoreFile:
    """Stores a PDF for a score set on disk and in the database.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param score_set: Score set that owns the file.
    :param content: PDF bytes.
    :return: The file record.
    """
    directory = score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = "datei.pdf"
    (directory / stored_name).write_bytes(content)
    instrument = db.scalars(select(Instrument).where(Instrument.name == "Posaune")).one()
    file = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.PART,
        instrument_id=instrument.id,
        part="1",
        stored_name=stored_name,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        page_count=1,
    )
    db.add(file)
    db.commit()
    return file


def second_account(db: Session, owner: User, name: str = "Zweites Konto") -> Account:
    """Creates another account, so the interface shows accounts.

    :param db: Database session of the test.
    :param owner: Its owner.
    :param name: Name of the account.
    :return: The account.
    """
    account = create_account(db, name, [owner])
    db.commit()
    return account


@pytest.fixture
def background_session(app: FastAPI, db_session: Session) -> None:
    """Lets background jobs of the app use the session of the test.

    :param app: App under test.
    :param db_session: Test session inside the rolled-back transaction.
    """
    app.state.session_factory = lambda: nullcontext(db_session)


# --- model and rules


def test_groups_hang_on_the_default_account_and_accounts_stay_hidden(db_session: Session) -> None:
    group = make_group(db_session)

    assert group.account_id == default_account(db_session).id
    assert default_account(db_session).name == "Standard"
    assert not accounts_visible(db_session)


def test_second_account_makes_accounts_visible(db_session: Session) -> None:
    second_account(db_session, make_user(db_session))

    assert accounts_visible(db_session)


def test_account_needs_an_owner_and_keeps_the_last_one(db_session: Session) -> None:
    owner = make_user(db_session)
    with pytest.raises(AccountError):
        create_account(db_session, "Leer", [])
    account = create_account(db_session, "Verein", [owner])

    with pytest.raises(AccountError):
        remove_owner(db_session, account, owner)


# --- administration


def test_app_admin_manages_accounts(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    admin = make_user(db_session, "Admin", is_admin=True)
    owner = make_user(db_session, "Besitzer")
    group = make_group(db_session, "orchester")
    log_in(client, admin, settings)

    created = client.post(
        "/admin/accounts",
        data={"name": "Musikverein", "owner_email": owner.email.upper()},
        follow_redirects=False,
    )
    account = db_session.scalar(select(Account).where(Account.name == "Musikverein"))
    client.post(f"/admin/accounts/{account.id}/rename", data={"name": "MV Beispielstadt"})
    client.post(f"/admin/accounts/{account.id}/groups", data={"group_id": str(group.id)})
    client.post(f"/admin/accounts/{account.id}/state", data={"state": "read_only"})
    page = client.get(f"/admin/accounts/{account.id}").text
    db_session.refresh(account)
    db_session.refresh(group)

    assert created.status_code == 303
    assert (account.name, account.state) == ("MV Beispielstadt", AccountState.READ_ONLY)
    assert group.account_id == account.id
    assert "orchester" in page and "Besitzer" in page


def test_admin_pages_are_for_app_admins_only(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    user = make_user(db_session)
    log_in(client, user, settings)

    assert client.get("/admin/accounts").status_code == 403
    assert (
        client.post("/admin/accounts", data={"name": "X", "owner_email": "a@b.c"}).status_code
        == 403
    )


def test_unknown_owner_email_is_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(
        "/admin/accounts", data={"name": "X", "owner_email": "niemand@example.org"}
    )

    assert response.status_code == 400 and "keinen Benutzer" in response.text


def test_last_owner_cannot_be_removed_in_the_web(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    owner = make_user(db_session)
    account = second_account(db_session, owner)
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(f"/admin/accounts/{account.id}/owners/{owner.id}/remove")

    assert response.status_code == 400 and "mindestens einen Besitzer" in response.text


def test_group_form_offers_accounts_only_with_several(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    admin = make_user(db_session, is_admin=True)
    log_in(client, admin, settings)
    assert 'name="account"' not in client.get("/admin/groups/new").text

    account = second_account(db_session, admin)
    page = client.get("/admin/groups/new").text
    client.post("/admin/groups", data={"name": "Jugend", "account": str(account.id)})

    assert 'name="account"' in page
    assert db_session.scalar(select(Group).where(Group.slug == "jugend")).account_id == account.id


def test_owner_sees_only_their_own_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    owner = make_user(db_session, "Besitzer")
    other = make_user(db_session, "Anderer")
    mine = second_account(db_session, owner, "Mein Verein")
    theirs = second_account(db_session, other, "Ihr Verein")
    log_in(client, owner, settings)

    assert client.get(f"/accounts/{mine.id}").status_code == 200
    assert client.get(f"/accounts/{theirs.id}").status_code == 404
    assert client.post(f"/accounts/{theirs.id}/exports").status_code == 404
    assert "Mein Verein" in client.get("/").text and "Ihr Verein" not in client.get("/").text


# --- states


def test_read_only_account_blocks_writing_but_not_reading(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)

    read = client.get("/g/beispiel/scores")
    write = client.post("/g/beispiel/admin/roles", data={"name": "Neu"})
    setlist = client.post("/g/beispiel/setlists", data={"name": "X", "kind": "concert"})

    assert read.status_code == 200
    assert write.status_code == setlist.status_code == 403
    assert "nur lesbar" in write.text


def test_read_only_account_blocks_the_api_too(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))

    assert client.get("/api/v1/g/beispiel/scores", headers=headers).status_code == 200
    blocked = client.post(
        "/api/v1/g/beispiel/roles", headers=headers, json={"name": "Neu", "permissions": []}
    )
    assert blocked.status_code == 403


def test_member_may_still_leave_a_read_only_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, user, settings)

    response = client.post("/g/beispiel/leave", follow_redirects=False)

    assert response.headers["location"] == "/"


def test_account_marked_for_deletion_hides_its_groups(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    setlist = make_setlist(db_session, group, share_token="geheim", share_expires_at=None)
    log_in(client, user, settings)
    assert client.get("/g/beispiel").status_code == 200
    assert client.get("/s/geheim").status_code == 200

    group.account.state = AccountState.DELETION
    db_session.commit()

    assert client.get("/g/beispiel").status_code == 404
    assert client.get("/s/geheim").status_code == 404
    assert "beispiel" not in client.get("/").text.lower().replace("beispielstadt", "")
    assert setlist is not None


# --- export and import


def build_world(db: Session, settings: Settings) -> tuple[Account, Group, User]:
    """Creates an account with a group, a score set with a file, a setlist and two members.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :return: The account, its group and its owner.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Musikverein Beispielstadt")
    group = make_group(db, "orchester", "Orchester", account)
    add_member(db, group, owner, Role.EDITOR)
    score_set = make_score_set(
        db, group, "Böhmischer Traum", composer="Komponist", archive_number="A/1"
    )
    score_set.status = ScoreSetStatus.COMPLETE
    add_file(db, settings, score_set, pdf_bytes()).tuning = "B"
    db.add(
        ScoreSetLineupEntry(
            score_set_id=score_set.id,
            instrument_id=db.scalars(select(Instrument).where(Instrument.name == "Posaune"))
            .one()
            .id,
            tuning="B",
            parts=["1", "2"],
        )
    )
    setlist = make_setlist(db, group, "Frühjahrskonzert")
    db.add(
        SetlistEntry(
            group_id=group.id,
            setlist_id=setlist.id,
            position=0,
            kind=SetlistEntryKind.PIECE,
            score_set_id=score_set.id,
        )
    )
    db.commit()
    return account, group, owner


def test_owner_exports_and_downloads_the_account(
    client: TestClient, settings: Settings, db_session: Session, background_session: None
) -> None:
    account, _, owner = build_world(db_session, settings)
    log_in(client, owner, settings)

    started = client.post(f"/accounts/{account.id}/exports", follow_redirects=False)
    export = db_session.scalar(select(AccountExport))
    db_session.refresh(export)
    page = client.get(f"/accounts/{account.id}").text
    download = client.get(f"/accounts/{account.id}/exports/{export.id}/download")

    assert started.status_code == 303 and export.state == ExportState.DONE
    assert "Herunterladen" in page
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    names = archive.namelist()
    assert "export.json" in names and "metadata/noten.csv" in names
    pdfs = [name for name in names if name.endswith(".pdf")]
    assert len(pdfs) == 1 and "A_1" not in pdfs[0] and "Böhmischer Traum" in pdfs[0]
    text = archive.read("export.json").decode()
    assert owner.email not in text and owner.oidc_subject not in text
    assert json.loads(text)["format"] == "tutti-account-export"


def test_export_of_another_account_cannot_be_downloaded(
    client: TestClient, settings: Settings, db_session: Session, background_session: None
) -> None:
    account, _, owner = build_world(db_session, settings)
    other = make_user(db_session)
    mine = second_account(db_session, other, "Anderes Konto")
    log_in(client, owner, settings)
    client.post(f"/accounts/{account.id}/exports")
    export = db_session.scalar(select(AccountExport))
    log_in(client, other, settings)

    assert client.get(f"/accounts/{mine.id}/exports/{export.id}/download").status_code == 404
    assert client.get(f"/accounts/{account.id}/exports/{export.id}/download").status_code == 404


def test_expired_export_is_not_served(
    client: TestClient, settings: Settings, db_session: Session, background_session: None
) -> None:
    account, _, owner = build_world(db_session, settings)
    log_in(client, owner, settings)
    client.post(f"/accounts/{account.id}/exports")
    export = db_session.scalar(select(AccountExport))
    export.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    assert client.get(f"/accounts/{account.id}/exports/{export.id}/download").status_code == 404


def test_failed_export_is_recorded(db_session: Session, settings: Settings) -> None:
    account, _, owner = build_world(db_session, settings)
    export = AccountExport(account_id=account.id, requested_by=owner.id)
    db_session.add(export)
    db_session.commit()
    # A directory where the export lands makes storing the finished file fail
    (export_directory(settings.data_dir, account.id) / f"export-{export.id}.zip").mkdir(
        parents=True
    )

    run_export(lambda: nullcontext(db_session), settings, export.id)

    assert export.state == ExportState.FAILED and export.error


def exported_archive(db: Session, settings: Settings, account: Account) -> Path:
    """Runs an export and returns the ZIP file.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param account: Account to export.
    :return: Path of the ZIP.
    """
    owner = account.owners[0]
    export = AccountExport(account_id=account.id, requested_by=owner.id)
    db.add(export)
    db.commit()
    run_export(lambda: nullcontext(db), settings, export.id)
    return export_directory(settings.data_dir, account.id) / export.file_name


def test_export_imports_into_a_new_account(db_session: Session, settings: Settings) -> None:
    account, group, owner = build_world(db_session, settings)
    archive = exported_archive(db_session, settings, account)
    importer = make_user(db_session, "Importeur")

    new_account, notes = import_archive(db_session, settings, archive, [importer])
    db_session.commit()

    new_group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    score_set = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == new_group.id)).one()
    file = score_set.files[0]
    setlist = db_session.scalars(select(Setlist).where(Setlist.group_id == new_group.id)).one()
    assert notes == [] and new_account.id != account.id
    assert new_group.slug == "orchester-2" and new_group.id != group.id
    assert (score_set.piece.title, score_set.archive_number) == ("Böhmischer Traum", "A/1")
    assert (
        score_set_directory(settings.data_dir, new_group.id, score_set.id) / file.stored_name
    ).read_bytes() == pdf_bytes()
    assert [e.score_set_id for e in setlist.entries] == [score_set.id]
    assert (file.tuning, file.part) == ("B", "1")
    assert [(e.tuning, e.parts) for e in score_set.lineup] == [("B", ["1", "2"])]
    assert new_account.owners == [importer]
    # The new group has its standard roles, so it is usable
    assert standard_role(db_session, new_group.id, Role.EDITOR).key == "editor"


@pytest.mark.parametrize(
    "content",
    [b"kein zip", None],
)
def test_import_refuses_files_that_are_no_export(
    db_session: Session, settings: Settings, tmp_path: Path, content: bytes | None
) -> None:
    source = tmp_path / "x.zip"
    if content is None:
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("export.json", json.dumps({"format": "etwas-anderes"}))
    else:
        source.write_bytes(content)

    with pytest.raises(AccountImportError):
        import_archive(db_session, settings, source, [make_user(db_session)])


def test_import_accepts_exports_from_before_the_rename(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An export written while the project was called Notenwart still imports."""
    source = tmp_path / "alt.zip"
    document = {
        "format": "notenwart-account-export",
        "version": 1,
        "account": {"name": "Alt"},
        "groups": [{"slug": "alt", "name": "Alte Gruppe"}],
    }
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))

    account, _problems = import_archive(db_session, settings, source, [make_user(db_session)])

    assert account.name == "Alt"


def test_import_skips_damaged_and_suspicious_files(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    good = pdf_bytes()
    document = {
        "format": "tutti-account-export",
        "version": 1,
        "account": {"name": "Import"},
        "groups": [
            {
                "slug": "gruppe",
                "name": "Gruppe",
                "score_sets": [
                    {
                        "id": "1",
                        "piece": {"title": "Stück"},
                        "status": "complete",
                        "files": [
                            {
                                "path": "files/g/ok.pdf",
                                "sha256": hashlib.sha256(good).hexdigest(),
                                "role": "part",
                            },
                            {"path": "files/g/kaputt.pdf", "sha256": "0" * 64, "role": "part"},
                            {"path": "../../etc/passwd", "sha256": "1" * 64, "role": "part"},
                            {"path": "files/g/fehlt.pdf", "sha256": "2" * 64, "role": "part"},
                        ],
                    }
                ],
            }
        ],
    }
    source = tmp_path / "x.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
        archive.writestr("files/g/ok.pdf", good)
        archive.writestr("files/g/kaputt.pdf", b"%PDF-anderer inhalt")

    account, notes = import_archive(db_session, settings, source, [make_user(db_session)])

    stored = db_session.scalars(select(ScoreFile)).all()
    assert len(stored) == 1 and len(notes) == 3
    assert any("Prüfsumme" in note for note in notes) and any("passwd" in note for note in notes)
    assert account.name == "Import"


def test_failed_import_removes_the_files_it_wrote(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    good = pdf_bytes()
    document = {
        "format": "tutti-account-export",
        "version": 1,
        "account": {"name": "Import"},
        "groups": [
            {
                "slug": "gruppe",
                "name": "Gruppe",
                "score_sets": [
                    {
                        "id": "1",
                        "piece": {"title": "Stück"},
                        "status": "kein-status",
                        "files": [],
                    }
                ],
            }
        ],
    }
    source = tmp_path / "x.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
        archive.writestr("files/g/ok.pdf", good)

    with pytest.raises(AccountImportError, match="ungültige Angaben"):
        import_archive(db_session, settings, source, [make_user(db_session)])

    data_dir = settings.data_dir
    assert not data_dir.exists() or [p for p in data_dir.iterdir() if p.name != "accounts"] == []


def test_admin_imports_through_the_web(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account, _, _ = build_world(db_session, settings)
    archive = exported_archive(db_session, settings, account)
    admin = make_user(db_session, "Admin", is_admin=True)
    log_in(client, admin, settings)

    response = client.post(
        "/admin/accounts/import",
        files={"file": ("export.zip", archive.read_bytes(), "application/zip")},
        follow_redirects=False,
    )
    broken = client.post(
        "/admin/accounts/import", files={"file": ("x.zip", b"nope", "application/zip")}
    )

    assert response.status_code == 303
    assert db_session.scalar(select(Group).where(Group.slug == "orchester-2")) is not None
    assert broken.status_code == 400 and "kein ZIP" in broken.text


# --- API


def api_headers(client: TestClient, settings: Settings, user: User) -> dict[str, str]:
    """Connects the app to a fake IdP and builds the Bearer header of a user.

    :param client: Test client of the app.
    :param settings: Settings of the app.
    :param user: User the token is for.
    :return: Header for the test client.
    """
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))


def test_api_owner_lists_accounts_and_runs_an_export(
    client: TestClient, settings: Settings, db_session: Session, background_session: None
) -> None:
    account, _, owner = build_world(db_session, settings)
    headers = api_headers(client, settings, owner)

    accounts = client.get("/api/v1/accounts", headers=headers).json()
    started = client.post(f"/api/v1/accounts/{account.id}/exports", headers=headers)
    exports = client.get(f"/api/v1/accounts/{account.id}/exports", headers=headers).json()
    download = client.get(
        f"/api/v1/accounts/{account.id}/exports/{exports[0]['id']}/download", headers=headers
    )

    assert [(a["name"], [g["slug"] for g in a["groups"]]) for a in accounts] == [
        ("Musikverein Beispielstadt", ["orchester"])
    ]
    assert started.status_code == 202 and started.json()["state"] == "queued"
    assert exports[0]["state"] == "done" and exports[0]["size_bytes"] > 0
    assert zipfile.is_zipfile(io.BytesIO(download.content))


def test_api_stranger_sees_no_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account, _, _ = build_world(db_session, settings)
    stranger = make_user(db_session)
    headers = api_headers(client, settings, stranger)

    assert client.get("/api/v1/accounts", headers=headers).json() == []
    assert client.get(f"/api/v1/accounts/{account.id}/exports", headers=headers).status_code == 404
    assert client.post(f"/api/v1/accounts/{account.id}/exports", headers=headers).status_code == 404


def test_me_reports_a_read_only_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    headers = api_headers(client, settings, user)
    before = client.get("/api/v1/me", headers=headers).json()["groups"][0]["read_only"]
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    after = client.get("/api/v1/me", headers=headers).json()["groups"][0]["read_only"]

    assert (before, after) == (False, True)


# --- review findings


def write_export(path: Path, files: dict[str, bytes], file_entries: list[dict]) -> None:
    """Writes a minimal export with one group and one score set.

    :param path: ZIP file to write.
    :param files: Archive entries by name.
    :param file_entries: The ``files`` list of the score set.
    """
    document = {
        "format": "tutti-account-export",
        "version": 1,
        "account": {"name": "Import"},
        "groups": [
            {
                "slug": "gruppe",
                "name": "Gruppe",
                "score_sets": [
                    {
                        "id": "1",
                        "piece": {"title": "Stück"},
                        "status": "complete",
                        "files": file_entries,
                    }
                ],
            }
        ],
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
        for name, content in files.items():
            archive.writestr(name, content)


def entry(path: str, content: bytes) -> dict:
    """Describes a file entry of an export.

    :param path: Path inside the archive.
    :param content: File content, the checksum is taken from it.
    :return: Entry for the score set.
    """
    return {"path": path, "sha256": hashlib.sha256(content).hexdigest(), "role": "other"}


def test_import_refuses_an_archive_that_unpacks_too_large(
    db_session: Session, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tutti.groups.account_import.MAX_TOTAL_BYTES", 1000)
    content = b"%PDF-" + b"0" * 2000
    source = tmp_path / "x.zip"
    write_export(source, {"files/g/a.pdf": content}, [entry("files/g/a.pdf", content)])

    with pytest.raises(AccountImportError, match="zu groß"):
        import_archive(db_session, settings, source, [make_user(db_session)])


def test_import_limits_the_number_of_entries(
    db_session: Session, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tutti.groups.account_import.MAX_ENTRIES", 2)
    source = tmp_path / "x.zip"
    write_export(source, {"files/a": b"1", "files/b": b"2"}, [])

    with pytest.raises(AccountImportError, match="zu viele"):
        import_archive(db_session, settings, source, [make_user(db_session)])


def test_import_skips_files_that_are_no_pdf(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    content = b"MZ ausfuehrbar"
    source = tmp_path / "x.zip"
    write_export(source, {"files/g/a.pdf": content}, [entry("files/g/a.pdf", content)])

    _, notes = import_archive(db_session, settings, source, [make_user(db_session)])

    assert db_session.scalars(select(ScoreFile)).all() == [] and "Kein PDF" in notes[0]


def test_import_makes_the_owners_members_so_the_groups_are_reachable(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    source = tmp_path / "x.zip"
    write_export(source, {}, [])
    importer = make_user(db_session, "Importeur")

    account, _ = import_archive(db_session, settings, source, [importer])
    db_session.commit()

    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    from tutti.access import load_group_context

    assert load_group_context(group.slug, importer, db_session).role == Role.EDITOR


def test_export_keeps_sets_with_equal_numbers_and_titles_apart(
    db_session: Session, settings: Settings
) -> None:
    owner = make_user(db_session)
    account = second_account(db_session, owner)
    group = make_group(db_session, "orchester", account=account)
    for _ in range(2):
        score_set = make_score_set(db_session, group, "Gleich")
        add_file(db_session, settings, score_set, pdf_bytes())

    archive = zipfile.ZipFile(exported_archive(db_session, settings, account))
    pdfs = [name for name in archive.namelist() if name.endswith(".pdf")]

    assert len(pdfs) == len(set(pdfs)) == 2


def test_csv_cells_cannot_run_as_formulas(db_session: Session, settings: Settings) -> None:
    owner = make_user(db_session)
    account = second_account(db_session, owner)
    group = make_group(db_session, "orchester", account=account)
    make_score_set(db_session, group, '=HYPERLINK("http://x")')

    archive = zipfile.ZipFile(exported_archive(db_session, settings, account))
    text = archive.read("metadata/noten.csv").decode()

    assert "'=HYPERLINK" in text and ";=HYPERLINK" not in text


def test_only_one_export_per_account_at_a_time(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account, _, owner = build_world(db_session, settings)
    db_session.add(AccountExport(account_id=account.id, state=ExportState.RUNNING))
    db_session.commit()
    headers = api_headers(client, settings, owner)

    response = client.post(f"/api/v1/accounts/{account.id}/exports", headers=headers)

    assert response.status_code == 409


def test_interrupted_exports_fail_at_start(db_session: Session, settings: Settings) -> None:
    from tutti.groups.account_export import fail_stale_exports

    account, _, _ = build_world(db_session, settings)
    export = AccountExport(account_id=account.id, state=ExportState.RUNNING)
    db_session.add(export)
    db_session.commit()

    fail_stale_exports(db_session)

    assert export.state == ExportState.FAILED and "neu gestartet" in export.error


def test_import_worker_leaves_jobs_of_locked_accounts_queued(
    db_session: Session,
) -> None:
    from tutti.models import ImportJob, ImportJobStatus
    from tutti.modules.importer.service import claim_next

    group = make_group(db_session, "beispiel")
    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )
    db_session.add(job)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    assert claim_next(db_session) is None
    group.account.state = AccountState.ACTIVE
    db_session.commit()
    assert claim_next(db_session) is not None
    assert job.status == ImportJobStatus.RUNNING


# --- tuning per part, export version 2 and import of version 1 (#282) ----------------------


def import_document(
    db: Session, settings: Settings, tmp_path: Path, score_set: dict, content: bytes | None = None
) -> tuple[ScoreSet, list[str]]:
    """Imports a version 1 export that holds one score set.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param tmp_path: Directory for the ZIP.
    :param score_set: The score set entry of the export (without id, piece and status).
    :param content: PDF the entry of its first file points to, if any.
    :return: The imported score set and the notes of the import.
    """
    document = {
        "format": "tutti-account-export",
        "version": 1,
        "account": {"name": "Alt"},
        "groups": [
            {
                "slug": "alt",
                "name": "Alt",
                "score_sets": [
                    {"id": "1", "piece": {"title": "Stück"}, "status": "complete", **score_set}
                ],
            }
        ],
    }
    source = tmp_path / "v1.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
        if content is not None:
            archive.writestr("files/g/a.pdf", content)
    _, notes = import_archive(db, settings, source, [make_user(db, "Importeur")])
    return db.scalars(select(ScoreSet).where(ScoreSet.piece.has(title="Stück"))).one(), notes


def test_export_writes_tuning_and_parts(db_session: Session, settings: Settings) -> None:
    """The export writes tuning and part of a file and tuning and parts of a lineup line."""
    account, _group, _owner = build_world(db_session, settings)
    archive = exported_archive(db_session, settings, account)

    with zipfile.ZipFile(archive) as opened:
        document = json.loads(opened.read("export.json"))

    exported = document["groups"][0]["score_sets"][0]
    assert document["version"] == 3
    assert (exported["files"][0]["tuning"], exported["files"][0]["part"]) == ("B", "1")
    assert exported["lineup"] == [{"instrument": "Posaune", "tuning": "B", "parts": ["1", "2"]}]


def test_import_of_version_1_splits_tuned_names_and_part_number(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """ "Klarinette in B" with part_number 2 becomes Klarinette, tuning B, part "2"."""
    content = pdf_bytes()
    file_entry = {
        "path": "files/g/a.pdf",
        "sha256": hashlib.sha256(content).hexdigest(),
        "role": "part",
        "instrument": "Klarinette in B",
        "part_number": 2,
    }

    score_set, notes = import_document(
        db_session, settings, tmp_path, {"files": [file_entry]}, content
    )

    stored = score_set.files[0]
    assert notes == []
    assert (stored.instrument.name, stored.tuning, stored.part) == ("Klarinette", "B", "2")
    assert stored.label == "Klarinette in B 2"


def test_import_of_version_1_maps_horn_in_es_to_althorn(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """ "Horn in Es" is the Althorn in tuning Es, "Horn in F" stays the Horn."""
    lineup = [
        {"instrument": "Horn in Es", "part_count": 1},
        {"instrument": "Horn in F", "part_count": 2},
    ]

    score_set, _notes = import_document(db_session, settings, tmp_path, {"lineup": lineup})

    lines = {(e.instrument.name, e.tuning): e.parts for e in score_set.lineup}
    assert lines == {("Althorn", "Es"): [], ("Horn", "F"): ["1", "2"]}


def test_import_of_version_1_merges_lines_of_one_instrument_and_tuning(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """ "Trompete in B" and "Trompete in Bb" become one line, named parts win over none."""
    lineup = [
        {"instrument": "Trompete in B", "part_count": 1},
        {"instrument": "Trompete in Bb", "part_count": 3},
        {"instrument": "Klarinette in B", "part_count": 2},
        {"instrument": "Klarinette in Es", "part_count": 1},
    ]

    score_set, _notes = import_document(db_session, settings, tmp_path, {"lineup": lineup})

    lines = {(e.instrument.name, e.tuning): e.parts for e in score_set.lineup}
    assert lines == {
        ("Trompete", "B"): ["1", "2", "3"],
        ("Klarinette", "B"): ["1", "2"],
        ("Klarinette", "Es"): [],
    }


def test_import_of_version_1_survives_hostile_counts_and_types(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A huge or odd part_count is capped or read as 1, odd tuning and part values are dropped."""
    content = pdf_bytes()
    file_entry = {
        "path": "files/g/a.pdf",
        "sha256": hashlib.sha256(content).hexdigest(),
        "role": "part",
        "instrument": "Posaune",
        "tuning": ["B"],
        "part": {"x": 1},
    }
    lineup = [
        {"instrument": "Tuba", "part_count": 10**9},
        {"instrument": "Fagott", "part_count": "viele"},
    ]

    score_set, _notes = import_document(
        db_session, settings, tmp_path, {"files": [file_entry], "lineup": lineup}, content
    )

    lines = {e.instrument.name: e.parts for e in score_set.lineup}
    assert len(lines["Tuba"]) == 99 and lines["Fagott"] == []
    assert (score_set.files[0].tuning, score_set.files[0].part) == (None, None)


def test_import_of_version_2_takes_tuning_and_parts(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Version 2 documents carry tuning and parts directly and are cleaned on the way in."""
    content = pdf_bytes()
    file_entry = {
        "path": "files/g/a.pdf",
        "sha256": hashlib.sha256(content).hexdigest(),
        "role": "part",
        "instrument": "Klarinette",
        "tuning": "Bb",
        "part": "02",
    }
    document = {
        "format": "tutti-account-export",
        "version": 2,
        "account": {"name": "Neu"},
        "groups": [
            {
                "slug": "neu",
                "name": "Neu",
                "score_sets": [
                    {
                        "id": "1",
                        "piece": {"title": "Stück"},
                        "status": "complete",
                        "files": [file_entry],
                        "lineup": [
                            {"instrument": "Klarinette", "tuning": "Es", "parts": ["Solo", "1"]}
                        ],
                    }
                ],
            }
        ],
    }
    source = tmp_path / "v2.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
        archive.writestr("files/g/a.pdf", content)

    import_archive(db_session, settings, source, [make_user(db_session, "Importeur")])

    score_set = db_session.scalars(select(ScoreSet).where(ScoreSet.piece.has(title="Stück"))).one()
    assert (score_set.files[0].tuning, score_set.files[0].part) == ("B", "2")
    assert [(e.tuning, e.parts) for e in score_set.lineup] == [("Es", ["1", "Solo"])]
