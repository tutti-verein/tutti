# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the books in the account export and import (#706).

How the full books of the demo club travel is tested in ``tests/test_seed.py``. Here a small club
moves, and what may be missing or wrong in an archive does not reach the books.
"""

import hashlib
import json
import zipfile
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books, move_clock
from tests.bank_helpers import OWN_IBAN
from tests.expense_helpers import MEMBER_IBAN, TODAY, approve, hand_in, join, make_expense_books
from tests.factories import make_project, make_score_set, make_user
from tests.transfer_helpers import (
    books_of,
    changed,
    differences,
    export_and_forget,
    forget_books,
    set_value,
    values_of,
)
from tutti import data_crypto
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import create_account
from tutti.models import (
    Account,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingCostCenter,
    AccountingDocument,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingMoneyAccount,
    AccountingProposal,
    AccountingSettings,
    AccountModuleGroup,
    AuditMarkState,
    Group,
    ObjectEvent,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import audit, audits, donation_setup
from tutti.modules.buchhaltung.documents import document_file_key
from tutti.modules.buchhaltung.entries import book_entry, create_entry
from tutti.modules.buchhaltung.expense_payments import create_payment
from tutti.modules.buchhaltung.locking import lock_until
from tutti.modules.buchhaltung.sources import leader_of
from tutti.modules.buchhaltung.transfer_export import books_data
from tutti.modules.buchhaltung.years import set_opening_balance
from tutti.purchase import is_shown
from tutti.quotas.reconcile import storage_total

PAGE = b"<script>alert(1)</script>"
UNKNOWN = "11111111-2222-3333-4444-555555555555"
BROKEN = "Die Buchhaltung im Export ist beschädigt und wurde nicht übernommen."
# Values no row of the books can have
BROKEN_VALUES = [
    ("accounting_entries", "money_account_id", UNKNOWN),
    ("accounting_entries", "money_account_id", "keine-id"),
    ("accounting_entries", "text", "a\0b"),
    ("accounting_entries", "text", "\ud800"),
    ("accounting_entries", "text", 7),
    ("accounting_entries", "text", "x" * 100_000),
    ("accounting_entries", "amount", "NaN"),
    ("accounting_entries", "amount", "1.001"),
    ("accounting_entries", "amount", "1e30"),
    ("accounting_entries", "status", "erfunden"),
    ("accounting_entries", "booked_on", "gestern"),
    ("accounting_entries", "created_at", "2026-01-01T00:00:00"),
    ("accounting_entry_lines", "entry_id", None),
    ("accounting_money_accounts", "csv_mapping", {"booked_on": 5}),
    ("accounting_money_accounts", "csv_mapping", [1]),
    ("accounting_audit_log", "data", {"a": "\0"}),
    ("accounting_audit_log", "data", []),
    ("accounting_audit_log", "data", {"changes": "Text"}),
    ("accounting_audit_log", "data", {"changes": {"text": "a"}}),
    ("accounting_audit_log", "action", "year_closed"),
    ("accounting_audit_log", "seq", True),
    # The row about the import would get a number too large for the column
    ("accounting_audit_log", "seq", 2**31 - 1),
    ("accounting_entries", "booked_on", "9999-12-31"),
]
# Files that are no books
BROKEN_FILES = [
    lambda data: data.pop("tables"),
    lambda data: data.pop("files"),
    lambda data: data.update(version="1"),
    lambda data: data.update(cash_registers=[]),
    lambda data: data.update(exported_at="2026-01-01\0"),
    lambda data: data["tables"]["accounting_settings"].update(rows=[]),
    lambda data: data["tables"]["accounting_entries"]["rows"].append([]),
    lambda data: data["tables"]["accounting_entries"]["rows"].append(
        data["tables"]["accounting_entries"]["rows"][0]
    ),
    lambda data: data["tables"]["accounting_entries"].update(columns=["id", "id"]),
]


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """A small club: a locked entry with a receipt, a claim that was approved and one that waits.

    :param db_session: Database session of the test.
    :param settings: Settings of the test, they get a key for the bank data.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    books = make_expense_books(db_session, settings, monkeypatch)
    member, treasurer = join(books, "Mia Muster"), join(books, "Tom Beispiel", "kassier")
    entry = books.booked("25.00", document_ids=(books.document().id,))
    assert entry.number
    set_opening_balance(db_session, books.year, books.cash, Decimal("50.00"))
    db_session.commit()
    claim = approve(books, hand_in(books, member, "12.00"), treasurer)
    create_payment(db_session, settings, books.group, [claim.id], books.bank.id, TODAY)
    hand_in(books, member, "8.00")
    move_clock(monkeypatch, date(YEAR, 6, 20))
    lock_until(db_session, settings, books.group, date(YEAR, 5, 31))
    # The log holds changes of these settings too, not only of entries
    donation_setup.update(db_session, books.group.account_id, {"city": "Beispielstadt"})
    db_session.commit()
    return books


def moved(books: Books, path: Path | None = None) -> tuple[Account, list[str]]:
    """Imports the export of the books, by default right after writing it.

    :param books: The books.
    :param path: Path of the ZIP.
    :return: The new account and the notes.
    """
    path = path or export_and_forget(books.db, books.settings, books.group.account_id)
    result = import_archive(books.db, books.settings, path, [make_user(books.db)])
    books.db.commit()
    books.db.expire_all()
    return result


def rows(db: Session, model: Any, account: Account) -> list[Any]:
    """Loads the rows of an account.

    :param db: Database session.
    :param model: The model.
    :param account: The account.
    :return: The rows.
    """
    return list(db.scalars(select(model).where(model.account_id == account.id)))


def test_books_keep_ids_numbers_locks_and_bank_data(books: Books) -> None:
    db, old_key = books.db, books.settings.data_encryption_key
    before = books_data(db, books.settings, books.group.account_id)
    path = export_and_forget(db, books.settings, books.group.account_id)
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    assert old_key != books.settings.data_encryption_key

    account, notes = moved(books, path)

    assert notes == []
    after = books_data(db, books.settings, account.id)
    assert differences(before, after) == {
        # Members stay with their club, the books keep the names
        "accounting_expense_claims.approved_by_id",
        "accounting_expense_claims.created_by_id",
        "accounting_expense_claims.user_id",
        # The old club still has the slug, so the new group got another one
        "accounting_cost_centers.group_id",
        "accounting_proposals.group_id",
        # The import checked the books and noted the result there
        "accounting_settings.updated_at",
    }
    assert audit.check_books(db, account.id) is None
    bank = next(row for row in rows(db, AccountingMoneyAccount, account) if row.iban_token)
    assert data_crypto.decrypt(books.settings, bank.iban_token) == OWN_IBAN
    # The file for the bank stays the same after the move
    [payment] = rows(db, AccountingExpensePayment, account)
    assert data_crypto.decrypt(books.settings, payment.iban_token) == OWN_IBAN
    claims = rows(db, AccountingExpenseClaim, account)
    assert {data_crypto.decrypt(books.settings, row.iban_token) for row in claims} == {MEMBER_IBAN}
    assert {row.user_id for row in claims} == {None}
    assert {row.member_name for row in claims} == {"Mia Muster"}
    assert db.get_one(AccountingSettings, account.id).locked_until == date(YEAR, 5, 31)
    last = max(rows(db, AccountingAuditLog, account), key=lambda row: row.seq)
    assert (last.action, last.origin_account_id) == ("imported", None)
    assert last.data["origin_account_id"] == before["account_id"]


def test_the_leading_group_and_the_files_come_along(books: Books) -> None:
    db = books.db
    account, _ = moved(books)

    group = db.scalars(select(Group).where(Group.account_id == account.id)).one()
    leader = leader_of(db, account.id)
    assert leader is not None and leader.id == group.id
    store = file_store(books.settings)
    documents, claims = (
        rows(db, model, account) for model in (AccountingDocument, AccountingExpenseClaim)
    )
    assert len(documents) == 2
    for document in documents:
        assert store.size(document_file_key(document)) == document.size
    # The receipt of the claim lies in the store once, the books read it there
    shared = next(row for row in documents if row.storage_key is None)
    assert shared.source_storage_key in {claim.storage_key for claim in claims}
    assert all(str(account.id) in claim.storage_key for claim in claims)
    assert storage_total(db, store, account.id) >= sum(claim.size for claim in claims)
    assert db.scalar(select(func.count()).select_from(AccountingProposal)) == 1


def test_booking_goes_on_after_the_import(books: Books) -> None:
    db = books.db
    account, _ = moved(books)
    group = leader_of(db, account.id)
    old = max(row.number for row in rows(db, AccountingEntry, account) if row.number)
    here = Books(**{**vars(books), "group": group})

    entry = book_entry(db, group, create_entry(db, group, here.values(booked_on=date(YEAR, 6, 3))))
    db.commit()

    assert entry.number == old + 1
    lock_until(db, books.settings, group, date(YEAR, 6, 10))
    db.commit()
    assert audit.check_books(db, account.id) is None
    # The next move has rows of three installations in one log
    account, notes = moved(books, export_and_forget(db, books.settings, account.id))
    assert notes == [] and audit.check_books(db, account.id) is None
    assert len({row.origin_account_id for row in rows(db, AccountingAuditLog, account)}) == 3


def test_the_same_books_are_not_taken_twice(books: Books) -> None:
    db, account_id = books.db, books.group.account_id
    path = export_and_forget(db, books.settings, account_id)
    first, _ = moved(books, path)

    second, notes = moved(books, path)

    assert any("gibt es auf dieser Installation schon" in note for note in notes)
    assert rows(db, AccountingEntry, second) == []
    assert rows(db, AccountingEntry, first)


def test_without_a_key_the_bank_data_stay_behind(books: Books) -> None:
    path = export_and_forget(books.db, books.settings, books.group.account_id)
    books.settings.data_encryption_key = SecretStr("")

    account, notes = moved(books, path)

    assert len(notes) == 1 and "DATA_ENCRYPTION_KEY" in notes[0]
    for model in (AccountingMoneyAccount, AccountingExpenseClaim, AccountingExpensePayment):
        assert {row.iban_token for row in rows(books.db, model, account)} == {""}
    for model in (AccountingMoneyAccount, AccountingExpensePayment):
        assert {row.iban_hint for row in rows(books.db, model, account)} == {""}
    assert audit.check_books(books.db, account.id) is None


def test_a_missing_file_keeps_the_receipt_and_says_so(books: Books) -> None:
    path = export_and_forget(books.db, books.settings, books.group.account_id)
    files = books_of(path)["files"]["documents"]
    own = next(entry for entry in files.values() if not entry["shared"])

    account, notes = moved(books, changed(path, lambda data: None, without=own["path"]))

    assert notes == [f"Datei fehlt im Archiv: {own['path']}"]
    broken = [row for row in rows(books.db, AccountingDocument, account) if row.file_error_at]
    assert len(broken) == 1 and broken[0].size > 0


def with_page(path: Path, name: str, edit: Any) -> Path:
    """Copies an export with a web page among its files.

    :param path: Path of the ZIP.
    :param name: Path of the page in the archive.
    :param edit: Changes the content of ``buchhaltung.json``.
    :return: Path of the copy.
    """
    archive = changed(path, edit)
    with zipfile.ZipFile(archive, "a") as opened:
        opened.writestr(name, PAGE)
    return archive


def test_a_web_page_is_no_receipt(books: Books) -> None:
    """Neither a receipt of the books nor one a claim shares with them, whatever type it names."""
    path = export_and_forget(books.db, books.settings, books.group.account_id)
    name = "files/seite.html"

    def edit(data: dict[str, Any]) -> None:
        for table, folder in (
            ("accounting_documents", "documents"),
            ("accounting_expense_claims", "expenses"),
        ):
            for row, values in enumerate(values_of(data, table)):
                set_value(data, table, "content_type", "text/html", row)
                set_value(data, table, "filename", "../../seite.html", row)
                if "sha256" in values:
                    digest = hashlib.sha256(PAGE).hexdigest()
                    set_value(data, table, "sha256", digest, row)
                else:
                    # What the bank sends may be XML, a claim never is
                    set_value(data, table, "content_type", "application/xml", row)
                data["files"][folder].setdefault(values["id"], {})["path"] = name

    account, notes = moved(books, with_page(path, name, edit))

    # The locked entry had another receipt, the check notices that
    assert len(notes) == 1 and "Prüfsummen" in notes[0]
    documents = rows(books.db, AccountingDocument, account)
    assert sorted(row.storage_key is None for row in documents) == [False, True]
    for row in [*documents, *rows(books.db, AccountingExpenseClaim, account)]:
        assert row.content_type == "application/octet-stream"
        assert not is_shown(row.content_type)
        assert "/" not in row.filename and "html" not in f"{row.filename}{row.storage_key}"


def test_nothing_leads_into_another_club(books: Books) -> None:
    """The ids are real, only not of this export."""
    db = books.db
    account = create_account(db, "Brassband", [make_user(db)])
    other = make_books(db, books.settings, "musterhausen", account)
    project = make_project(db, other.group)
    db.commit()
    path = export_and_forget(db, books.settings, books.group.account_id)

    foreign = partial(
        set_value, table="accounting_entries", column="money_account_id", value=str(other.bank.id)
    )
    account, notes = moved(books, changed(path, foreign))
    assert notes == [BROKEN] and rows(db, AccountingEntry, account) == []

    def edit(data: dict[str, Any]) -> None:
        for row, values in enumerate(values_of(data, "accounting_cost_centers")):
            if values["group_id"]:
                set_value(data, "accounting_cost_centers", "group_id", other.group.slug, row)
        table = data["tables"]["accounting_cost_centers"]
        extra = dict(zip(table["columns"], table["rows"][0], strict=True))
        extra |= {"id": UNKNOWN, "code": "P-9", "name": "Fremd", "group_id": None}
        extra |= {"kind": "project", "planning_project_id": str(project.id)}
        table["rows"].append([extra[name] for name in table["columns"]])
        set_value(data, "accounting_proposals", "source_kind", "organisation.project")
        set_value(data, "accounting_proposals", "source_id", str(project.id))

    account, _notes = moved(books, changed(path, edit))
    centers = rows(db, AccountingCostCenter, account)
    assert centers and not {row.group_id for row in centers} & {other.group.id}
    assert {row.planning_project_id for row in centers} == {None}
    assert project.id not in {row.source_id for row in rows(db, AccountingProposal, account)}


def test_purchases_without_their_books_get_a_note(books: Books) -> None:
    """The proposals come with the books, so somebody has to know when they did not."""
    db = books.db
    switch_modules(db, books.group, [*books.group.enabled_modules, "noten"])
    bought = make_score_set(db, books.group, "Festmarsch")
    bought.purchase_cost, bought.purchase_date = Decimal("89.00"), TODAY
    db.commit()
    path = export_and_forget(db, books.settings, books.group.account_id)

    _account, notes = moved(books, changed(path, lambda data: data.pop("tables")))

    assert notes[0] == BROKEN and len(notes) == 2 and "Käufe nachholen" in notes[1]


def test_a_broken_archive_leaves_the_books_out(books: Books) -> None:
    """One export for all cases, only the import runs again."""
    path = export_and_forget(books.db, books.settings, books.group.account_id)
    edits: dict[str, Any] = {
        f"{table}.{column} = {str(value)[:20]!r}": partial(
            set_value, table=table, column=column, value=value
        )
        for table, column, value in BROKEN_VALUES
    }
    edits |= {f"file {place}": edit for place, edit in enumerate(BROKEN_FILES)}
    for case, edit in edits.items():
        account, notes = moved(books, changed(path, edit))
        assert notes == [BROKEN], case
        assert rows(books.db, AccountingEntry, account) == [], case
        assert rows(books.db, AccountingDocument, account) == [], case


@pytest.mark.parametrize(
    "edit",
    [
        lambda data: data.update(version=2),
        lambda data: data["tables"].update(accounting_new={"columns": [], "rows": []}),
        lambda data: data["tables"]["accounting_entries"]["columns"].__setitem__(-1, "neues_feld"),
    ],
)
def test_books_of_a_newer_tutti_are_left_out(books: Books, edit: Any) -> None:
    path = export_and_forget(books.db, books.settings, books.group.account_id)

    account, notes = moved(books, changed(path, edit))

    assert len(notes) == 1 and "neueren Version" in notes[0]
    assert rows(books.db, AccountingEntry, account) == []


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("accounting_entries", "text", "Nachträglich geändert"),
        ("accounting_audit_log", "actor_name", "Jemand anders"),
    ],
)
def test_changed_books_are_noticed(books: Books, table: str, column: str, value: str) -> None:
    path = export_and_forget(books.db, books.settings, books.group.account_id)

    def edit(data: dict[str, Any]) -> None:
        # The first locked entry, the first row of the log
        row = next(
            place
            for place, values in enumerate(values_of(data, table))
            if values.get("locked_at", "always")
        )
        set_value(data, table, column, value, row)

    account, notes = moved(books, changed(path, edit))

    assert len(notes) == 1 and "passen nicht zu ihren Prüfsummen" in notes[0]
    assert rows(books.db, AccountingEntry, account)


def test_a_switched_off_module_keeps_books_and_leader(books: Books) -> None:
    db = books.db
    switch_modules(
        db, books.group, [key for key in books.group.enabled_modules if key != "buchhaltung"]
    )
    db.commit()

    account, notes = moved(books)

    assert notes == [] and rows(db, AccountingEntry, account)
    group = db.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert "buchhaltung" not in group.enabled_modules
    taken = rows(db, AccountModuleGroup, account)
    assert [(row.module_key, row.group_id) for row in taken] == [("buchhaltung", group.id)]


def test_an_account_without_books_has_no_file(books: Books) -> None:
    db, account_id = books.db, books.group.account_id
    forget_books(db, account_id)
    path = export_and_forget(db, books.settings, account_id)

    with zipfile.ZipFile(path) as archive:
        assert not any(name.endswith("buchhaltung.json") for name in archive.namelist())
        assert (
            "books"
            not in json.loads(archive.read("export.json"))["groups"][0]["modules"]["buchhaltung"]
        )
    _account, notes = moved(books, path)
    assert notes == []


def test_history_and_running_audit_follow(books: Books) -> None:
    db = books.db
    auditor = join(books, "Rita Prüferin", "kassenpruefer")
    values = audits.AuditValues(books.year.id, [auditor.id])
    running = audits.start_audit(db, books.group, auditor, values)
    locked = next(row for row in rows(db, AccountingEntry, books.group.account) if row.locked_at)
    state = AuditMarkState.QUESTION
    audits.mark_entry(
        db, books.group.account_id, running.id, locked.id, auditor, state, "Wofür?", 0
    )
    db.commit()

    account, notes = moved(books)

    assert notes == []
    group = leader_of(db, account.id)
    known = {row.id for row in rows(db, AccountingEntry, account)}
    events = db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.group_id == group.id, ObjectEvent.kind == "buchhaltung.entry"
        )
    ).all()
    assert events and {event.object_id for event in events} <= known
    marks = rows(db, AccountingAuditMark, account)
    assert [[(note.by_name, note.text) for note in audits.notes_of(mark)] for mark in marks] == [
        [("Rita Prüferin", "Wofür?")]
    ]
