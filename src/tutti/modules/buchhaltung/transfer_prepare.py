# SPDX-License-Identifier: AGPL-3.0-or-later
"""What is special about some tables when the books are imported (#706), see ``transfer_import.py``.

Each function gets the rows of its table as they are in the export and answers with those that are
written: with the bank data encrypted anew, the files in the file store and without anything that
would make this installation send a mail or show a page it cannot.
"""

import hashlib
import io
import uuid
from datetime import datetime
from typing import Any

from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingDocument,
    AccountingDonationReceipt,
    AccountingDonationSettings,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingMoneyAccount,
    AccountingProposal,
    AccountingSettings,
    AuditMarkState,
    ReceiptMail,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung.audit import BOOKS_KIND
from tutti.modules.buchhaltung.bank_csv import CsvMapping
from tutti.modules.buchhaltung.donation_setup import signature_png
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, ENTRY_KIND
from tutti.modules.buchhaltung.transfer_rows import BooksImport, Row, media_type
from tutti.modules.buchhaltung.transfer_tables import FOLDERS, SIGNATURE
from tutti.purchase import clean_filename
from tutti.storage import accounting_signature_key


def _prepare_settings(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Checks that there is one row of settings.

    :param run: The import.
    :param rows: The rows.
    :return: The rows.
    :raises ValueError: For none or several.
    """
    if len(rows) != 1:
        raise ValueError("settings")
    return rows


def _prepare_money(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over bank data and drops a column mapping that is none.

    :param run: The import.
    :param rows: The money accounts.
    :return: The rows.
    """
    for row in rows:
        run.bank_data(AccountingMoneyAccount, row)
        mapping = row.get("csv_mapping")
        if mapping is not None:
            read = CsvMapping.from_json(mapping)
            texts = [*vars(read).values()] if read else []
            flat = [
                text for value in texts for text in ([value] if isinstance(value, str) else value)
            ]
            words = [word for text in flat for word in ([text] if isinstance(text, str) else text)]
            if not all(isinstance(word, str) for word in words):
                raise ValueError("csv_mapping")
            row["csv_mapping"] = read.to_json() if read else None
    return rows


def _prepare_transactions(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Encrypts the bank data of the other side.

    :param run: The import.
    :param rows: The transactions.
    :return: The rows.
    """
    for row in rows:
        run.bank_data(AccountingBankTransaction, row)
    return rows


def _prepare_rules(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Drops the rules that only knew an IBAN this installation cannot keep.

    :param run: The import.
    :param rows: The rules.
    :return: Those that still have a condition.
    """
    for row in rows:
        run.bank_data(AccountingBankRule, row)
    return [row for row in rows if row["iban_token"] or row["search_text"]]


def _prepare_claims(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over the receipts of the claims; nobody gets a mail about them again.

    :param run: The import.
    :param rows: The claims.
    :return: The rows.
    """
    for row in rows:
        run.bank_data(AccountingExpenseClaim, row)
        row["notice"], row["notice_tries"] = "", 0
        run.file(AccountingExpenseClaim, row, row["spent_on"])
        run.claim_keys[str(row["id"])] = row["storage_key"]
    return rows


def _prepare_payments(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Encrypts the IBAN the payment files were made with.

    :param run: The import.
    :param rows: The payment files; an older export has neither IBAN nor name of the debtor.
    :return: The rows.
    """
    for row in rows:
        run.bank_data(AccountingExpensePayment, row)
    return rows


def _sources(run: BooksImport) -> dict[uuid.UUID, tuple[str, str]]:
    """Finds out which receipts lie in another module, by their proposals.

    :param run: The import.
    :return: Kind of the source and its id in the export, by id of the receipt.
    """
    table = run.data["tables"]["accounting_proposals"]
    places = [table["columns"].index(name) for name in ("document_id", "source_kind", "source_id")]
    return {
        uuid.UUID(document): (str(kind), str(source))
        for document, kind, source in ([row[place] for place in places] for row in table["rows"])
        if document is not None
    }


def _shared_file(run: BooksImport, source: tuple[str, str]) -> tuple[str, str, bytes] | None:
    """Finds the file of a purchase in the module it belongs to.

    :param run: The import.
    :param source: Kind and id in the export of the purchase.
    :return: Key, checksum and first bytes, ``None`` when the purchase was not taken over.
    """
    # Here, because it reads the module registry
    from tutti.accounting_sources.service import source_of

    kind, old = source
    if kind == EXPENSE_KIND:
        key = run.claim_keys.get(old)
    else:
        new, known = run.objects.get((kind, old)), source_of(kind)
        facts = known.load(run.db, [new]).get(new) if new and known else None
        key = facts.file.key if facts is not None and facts.file is not None else None
    if key is None:
        return None
    try:
        with file_store(run.settings).local_path(key) as path:
            content = path.read_bytes()
    except FileNotFoundError:
        return None
    return key, hashlib.sha256(content).hexdigest(), content[:16]


def _prepare_documents(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over the receipts: a file of another module stays there, all else is the books' own.

    :param run: The import.
    :param rows: The receipts.
    :return: The rows.
    """
    sources, files = _sources(run), run.data["files"].get(FOLDERS[AccountingDocument], {})
    for row in rows:
        row["source_storage_key"], row["file_error_at"] = None, None
        shared = (files.get(str(row["id"])) or {}).get("shared") is True
        source = sources.get(row["id"]) if shared else None
        if source is not None and source not in run.shared:
            run.shared[source] = _shared_file(run, source)
        found = run.shared[source] if source is not None else None
        if found is not None and found[1] == row["sha256"]:
            row["storage_key"], row["source_storage_key"] = None, found[0]
            row["content_type"], suffix = media_type(found[2], "")
            row["filename"] = clean_filename(row["filename"], suffix)
            continue
        size = row["size"]
        if not run.file(AccountingDocument, row, row["document_date"] or row["created_at"].date()):
            row["size"], row["file_error_at"] = size, utc_now()
    return rows


def _prepare_proposals(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Ties the proposals to the purchases the import created.

    :param run: The import.
    :param rows: The proposals.
    :return: The rows. One whose purchase was not taken over gets an id nothing has.
    """
    for row in rows:
        if row["source_kind"] != EXPENSE_KIND:
            old = (row["source_kind"], str(row["source_id"]))
            row["source_id"] = run.objects.get(old) or uuid.uuid4()
        elif row["source_id"] not in run.ids["accounting_expense_claims"]:
            row["source_id"] = uuid.uuid4()
    return rows


def _prepare_receipts(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over the duplicates of the donation receipts; none is sent by this installation.

    :param run: The import.
    :param rows: The donation receipts.
    :return: The rows.
    """
    for row in rows:
        if row["mail_state"] == ReceiptMail.QUEUED:
            row["mail_state"] = ReceiptMail.NONE
        run.file(AccountingDonationReceipt, row, row["issued_on"])
    return rows


def _prepare_donation_settings(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over the signature.

    :param run: The import.
    :param rows: At most one row.
    :return: The rows.
    """
    path = str((run.data["files"].get(SIGNATURE) or {}).get("path") or "")
    content = run.reader.read(path) if path else None
    for row in rows:
        row["signature_key"] = None
        if content is None:
            continue
        try:
            # Like an upload of the page: a small PNG, whatever the archive holds
            picture = signature_png(io.BytesIO(content))
        except AccountingError:
            run.notes.append(_("Die Unterschrift für Zuwendungsbestätigungen ist kein Bild."))
            continue
        key = accounting_signature_key(run.group.account_id, f"{uuid.uuid4()}.png")
        run.store(key, picture)
        row["signature_key"] = key
    return rows


def _prepare_audits(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Takes over the reports of finished audits.

    :param run: The import.
    :param rows: The audits.
    :return: The rows.
    """
    for row in rows:
        row["storage_key"] = None
        if row["closed_at"] is not None:
            run.file(AccountingAudit, row, row["closed_at"].date())
    return rows


def _prepare_marks(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Checks the notes of the auditors, the pages rely on their form.

    :param run: The import.
    :param rows: The marks.
    :return: The rows; who wrote a note stays by name.
    """
    for row in rows:
        row["notes"] = [
            {
                "kind": AuditMarkState(note["kind"]).value,
                "at": datetime.fromisoformat(note["at"]).isoformat(),
                "by_id": None,
                "by_name": str(note["by_name"])[:200],
                "text": str(note["text"]),
            }
            for note in row["notes"]
        ]
    return rows


# What ``audit_log.html`` shows of the details of an action
LOG_DETAILS: dict[str, dict[str, type | tuple[type, ...]]] = {
    "reversed": {"number": str, "reason": str},
    "period_locked": {"starts_on": str, "ends_on": str, "entries": int},
    "year_closed": {"balances": dict},
    "year_deleted": {"entries": int, "documents": int},
    "second_approval_changed": {"old": (str, type(None)), "new": (str, type(None))},
    "vat_status_changed": {
        "valid_from": str,
        "old": (str, type(None)),
        "new": (str, type(None)),
    },
}


def _fits(action: str, object_kind: str, data: Any) -> bool:
    """Tells whether the page of the log can show the details of a row.

    :param action: The action.
    :param object_kind: Kind of the object.
    :param data: The details.
    :return: Whether they have the form the books write.
    """
    if not isinstance(data, dict):
        return False
    changes = data.get("changes")
    if changes:
        return (
            object_kind in (ENTRY_KIND, DOCUMENT_KIND, BOOKS_KIND)
            and isinstance(changes, dict)
            and all(isinstance(pair, list) and len(pair) == 2 for pair in changes.values())
        )
    return all(
        name in data and isinstance(data[name], kind)
        for name, kind in LOG_DETAILS.get(action, {}).items()
    )


def _prepare_log(run: BooksImport, rows: list[Row]) -> list[Row]:
    """Checks the details of the log: its page relies on their form, and no row can be deleted.

    :param run: The import.
    :param rows: The rows of the log.
    :return: The rows.
    :raises ValueError: When one has details the books never write.
    """
    if not all(_fits(row["action"], row["object_kind"], row["data"]) for row in rows):
        raise ValueError("data")
    return rows


PREPARE = {
    AccountingSettings: _prepare_settings,
    AccountingMoneyAccount: _prepare_money,
    AccountingBankTransaction: _prepare_transactions,
    AccountingBankRule: _prepare_rules,
    AccountingExpenseClaim: _prepare_claims,
    AccountingExpensePayment: _prepare_payments,
    AccountingDocument: _prepare_documents,
    AccountingProposal: _prepare_proposals,
    AccountingDonationReceipt: _prepare_receipts,
    AccountingDonationSettings: _prepare_donation_settings,
    AccountingAudit: _prepare_audits,
    AccountingAuditMark: _prepare_marks,
    AccountingAuditLog: _prepare_log,
}
