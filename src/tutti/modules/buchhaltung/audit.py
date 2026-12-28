# SPDX-License-Identifier: AGPL-3.0-or-later
"""The audit log of the books and the check that nobody changed them behind it (#695).

``log`` adds a row for everything that happens to what is booked. The database numbers the rows of
an account and chains them by hash (migration 0138), refuses to change or delete one, and refuses
to change a locked entry. Whoever gets around the triggers, with the rights of the owner of the
database, still leaves traces, and ``check_books`` finds them:

- a changed or missing row breaks the chain,
- a locked entry has its digest in the log (``entry_digest``); an entry that differs from it, has
  none or is gone was changed after locking.

Rows cut off at the very end leave no trace unless an entry was locked in them; comparing with a
backup shows that.

The files of the receipts are compared with their checksums on their own (``locking.py``), because
reading them takes long. The names in the log stay when a user is deleted, the law wants the books
kept (Art. 17 Abs. 3 lit. b DSGVO). No bank data goes in here.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, insert, or_, select
from sqlalchemy.orm import Session, selectinload

from tutti.history.actor import ACTOR_KEY
from tutti.history.service import jsonable
from tutti.i18n import _l
from tutti.models import (
    AccountingAuditLog,
    AccountingEntry,
    AccountingSettings,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books

logger = logging.getLogger(__name__)

PAGE_SIZE = 50
# Entries the check reads at once
BATCH = 500
# Numbers of changed entries a finding names; the rest is only counted
MAX_NAMED = 20

# Kinds of objects besides the entry and the receipt of ``history.py``
YEAR_KIND = "buchhaltung.fiscal_year"
BOOKS_KIND = "buchhaltung.books"
RECEIPT_KIND = "buchhaltung.donation_receipt"
AUDIT_KIND = "buchhaltung.audit"

ACTIONS = {
    "booked": _l("Gebucht"),
    "updated": _l("Geändert"),
    "reversed": _l("Storniert"),
    "locked": _l("Festgeschrieben"),
    "bank_matched": _l("Kontoumsatz zugeordnet"),
    "bank_released": _l("Zuordnung zum Kontoumsatz gelöst"),
    "period_locked": _l("Zeitraum festgeschrieben"),
    "year_closed": _l("Geschäftsjahr abgeschlossen"),
    "year_deleted": _l("Geschäftsjahr nach Ablauf der Frist gelöscht"),
    "retention_lifted": _l("Löschsperre aufgehoben"),
    "retention_restored": _l("Löschsperre wieder eingesetzt"),
    "second_approval_changed": _l("Betrag für die zweite Freigabe geändert"),
    "vat_status_changed": _l("Umsatzsteuerstatus geändert"),
    "donation_setup_changed": _l("Angaben für Zuwendungsbestätigungen geändert"),
    "donation_signature_stored": _l("Unterschrift für Zuwendungsbestätigungen hinterlegt"),
    "donation_signature_removed": _l("Unterschrift für Zuwendungsbestätigungen gelöscht"),
    "receipt_issued": _l("Zuwendungsbestätigung ausgestellt"),
    "receipt_cancelled": _l("Zuwendungsbestätigung storniert"),
    "audit_started": _l("Kassenprüfung angelegt"),
    "audit_deleted": _l("Kassenprüfung gelöscht"),
    "audit_closed": _l("Kassenprüfung abgeschlossen"),
    "imported": _l("Aus einem Kontoexport übernommen"),
    "books_imported": _l("Buchungen eines anderen Programms übernommen"),
}


# ---- writing -------------------------------------------------------------------------------


@dataclass(frozen=True)
class LogRow:
    """What a row of the log tells; actor, time and place in the chain are added.

    :param action: Key of ``ACTIONS``.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param label: What people know it by, e.g. the number of an entry.
    :param data: Details.
    """

    action: str
    kind: str
    object_id: uuid.UUID | None
    label: str
    data: Mapping[str, Any]


def log_rows(db: Session, account_id: uuid.UUID, rows: Sequence[LogRow]) -> None:
    """Adds rows to the audit log in their order.

    :param db: Database session with the books locked, so the chain has one end.
    :param account_id: The account.
    :param rows: The rows.
    """
    if not rows:
        return
    actor_id, actor_name = db.info.get(ACTOR_KEY, (None, ""))
    now = utc_now()
    db.execute(
        insert(AccountingAuditLog),
        [
            {
                "id": uuid.uuid4(),
                "account_id": account_id,
                "occurred_at": now,
                "actor_id": actor_id,
                "actor_name": actor_name or "",
                "action": row.action,
                "object_kind": row.kind,
                "object_id": row.object_id,
                "label": row.label[:300],
                "data": jsonable(dict(row.data)),
            }
            for row in rows
        ],
    )


def log(
    db: Session,
    account_id: uuid.UUID,
    action: str,
    kind: str,
    object_id: uuid.UUID | None,
    label: str,
    data: Mapping[str, Any],
) -> None:
    """Adds one row to the audit log.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param action: Key of ``ACTIONS``.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param label: What people know it by.
    :param data: Details.
    """
    log_rows(db, account_id, [LogRow(action, kind, object_id, label, data)])


# Columns of an entry its digest covers: everything the books say, not who worked on it when
DIGEST_FIELDS = (
    "id",
    "fiscal_year_id",
    "number",
    "booked_on",
    "document_date",
    "service_date",
    "document_number",
    "external_reference",
    "counterparty",
    "text",
    "no_document_reason",
    "direction",
    "amount",
    "money_account_id",
    "transfer_money_account_id",
)
LINE_FIELDS = (
    "position",
    "ledger_account_id",
    "cost_center_id",
    "sphere",
    "tax_key",
    "tax_rate",
    "amount",
    "net_amount",
    "tax_amount",
    "text",
)


def entry_digest(entry: AccountingEntry) -> str:
    """Computes the checksum of what an entry says, with its lines and receipts.

    :param entry: The entry as it is in the database.
    :return: SHA-256 as hex.
    """
    content = {
        **{name: jsonable(getattr(entry, name)) for name in DIGEST_FIELDS},
        "lines": [
            [jsonable(getattr(line, name)) for name in LINE_FIELDS]
            for line in sorted(entry.lines, key=lambda line: line.position)
        ],
        "documents": sorted(row.sha256 for row in entry.documents),
    }
    text = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


# ---- checking ------------------------------------------------------------------------------


def chain_error(db: Session, account_id: uuid.UUID) -> int | None:
    """Finds the first row of the log that does not fit the one before it or its own hash.

    The first row left follows on nothing, or on the rows that went with an expired fiscal year:
    the row about that deletion names the hash it has to follow on.

    :param db: Database session.
    :param account_id: The account.
    :return: Number of the row, ``None`` while the chain is whole.
    """
    row = AccountingAuditLog
    order = {"order_by": row.seq}
    expected = func.accounting_audit_hash(
        row.prev_hash,
        # Rows that came with an import were written in another account (#706)
        func.coalesce(row.origin_account_id, row.account_id),
        row.seq,
        row.occurred_at,
        row.actor_id,
        row.actor_name,
        row.action,
        row.object_kind,
        row.object_id,
        row.label,
        row.data,
    )
    rows = (
        select(
            row.seq,
            row.prev_hash,
            (row.hash == expected).label("intact"),
            func.lag(row.seq).over(**order).label("seq_before"),
            func.lag(row.hash).over(**order).label("hash_before"),
        )
        .where(row.account_id == account_id)
        .subquery()
    )
    anchors = select(row.data["anchor"].astext).where(
        row.account_id == account_id,
        row.action == "year_deleted",
        # A deletion that took no rows names none, and ``NOT IN`` with a NULL is never true
        row.data.has_key("anchor"),
    )
    # Without a row before it: the very first one, or the first one left
    starts = rows.c.seq_before.is_(None)
    return db.scalar(
        select(rows.c.seq)
        .where(
            or_(
                ~rows.c.intact,
                ~starts
                & (
                    (rows.c.prev_hash != rows.c.hash_before) | (rows.c.seq != rows.c.seq_before + 1)
                ),
                starts & (rows.c.seq == 1) & (rows.c.prev_hash != ""),
                starts & (rows.c.seq != 1) & rows.c.prev_hash.not_in(anchors),
            )
        )
        .order_by(rows.c.seq)
        .limit(1)
    )


def _locked_entries(db: Session, account_id: uuid.UUID) -> Iterator[AccountingEntry]:
    """Reads the locked entries of the club in batches.

    :param db: Database session.
    :param account_id: The account.
    :return: Entries with lines, receipts and fiscal year, freshly read.
    """
    entry, last = AccountingEntry, None
    while True:
        batch = db.scalars(
            select(entry)
            .where(
                entry.account_id == account_id,
                entry.locked_at.is_not(None),
                *([entry.id > last] if last else []),
            )
            .options(
                selectinload(entry.lines),
                selectinload(entry.documents),
                selectinload(entry.fiscal_year),
            )
            .order_by(entry.id)
            .limit(BATCH)
            .execution_options(populate_existing=True)
        ).all()
        yield from batch
        if len(batch) < BATCH:
            return
        last = batch[-1].id


def changed_entries(db: Session, account_id: uuid.UUID) -> list[str]:
    """Finds the entries that are not what was locked.

    :param db: Database session.
    :param account_id: The account.
    :return: Their numbers in order: changed, locked without a row in the log, or gone although
        their fiscal year was not deleted as expired.
    """
    row = AccountingAuditLog
    logged = {
        object_id: (label, digest, year_id)
        for object_id, label, digest, year_id in db.execute(
            select(
                row.object_id,
                row.label,
                row.data["digest"].astext,
                row.data["fiscal_year_id"].astext,
            )
            .where(
                row.account_id == account_id,
                row.object_kind == ENTRY_KIND,
                row.action == "locked",
            )
            .order_by(row.seq)
        )
    }
    found = []
    for entry in _locked_entries(db, account_id):
        _label, digest, _year = logged.pop(entry.id, ("", None, None))
        if digest != entry_digest(entry):
            found.append(entry.display_number)
    expired = {
        str(year_id)
        for year_id in db.scalars(
            select(row.object_id).where(row.account_id == account_id, row.action == "year_deleted")
        )
    }
    found += [label for label, _digest, year_id in logged.values() if year_id not in expired]
    return sorted(found)


def check_books(db: Session, account_id: uuid.UUID) -> dict[str, Any] | None:
    """Checks chain and locked entries and remembers the result for the start page.

    :param db: Database session, the caller commits.
    :param account_id: The account; one without settings has no books.
    :return: ``None`` when everything is right, else ``chain`` (number of the first bad row or
        ``None``), ``entries`` (numbers of the first changed entries) and ``count`` (all of them).
    """
    # Nobody locks an entry between reading the log and reading the entries
    lock_books(db, account_id)
    settings = db.get(AccountingSettings, account_id)
    if settings is None:
        return None
    # An entry changed in memory only would hide what the database holds
    db.flush()
    chain, entries = chain_error(db, account_id), changed_entries(db, account_id)
    findings = None
    if chain is not None or entries:
        findings = {"chain": chain, "entries": entries[:MAX_NAMED], "count": len(entries)}
        logger.error(
            "The books of account %s were changed: log row %s, %s locked entries",
            account_id,
            chain,
            len(entries),
        )
    settings.integrity_checked_at = utc_now()
    settings.integrity_findings = findings
    db.flush()
    return findings


# ---- reading -------------------------------------------------------------------------------


@dataclass(frozen=True)
class LogPage:
    """One page of the audit log.

    :param rows: Rows, the newest first.
    :param total: Number of rows.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[AccountingAuditLog]
    total: int
    page: int
    pages: int


def list_log(
    db: Session,
    account_id: uuid.UUID,
    *,
    object_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> LogPage:
    """Lists the audit log of the club.

    :param db: Database session.
    :param account_id: The account.
    :param object_id: Only rows about this object.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Rows per page.
    :return: The page.
    """
    row = AccountingAuditLog
    conditions = [row.account_id == account_id]
    if object_id is not None:
        conditions.append(row.object_id == object_id)
    total = db.scalar(select(func.count()).select_from(row).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(row)
        .where(*conditions)
        .order_by(row.seq.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return LogPage(rows, total, page, pages)
