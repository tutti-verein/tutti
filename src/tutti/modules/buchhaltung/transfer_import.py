# SPDX-License-Identifier: AGPL-3.0-or-later
"""Restores the books of an account from an export (#706), see ``transfer.py``.

The rows keep their ids. The audit log and the checksums of the locked entries name them, so
numbers, locks and the hash chain stay what they were and ``audit.check_books`` can prove it
afterwards. The price: books that are on this installation already cannot come a second time.

The archive is untrusted. Every value is read by the type of its column, every reference has to lead
to a row of the same file, and what refers to another module is looked up in what the import
created: nothing can point into another club. Users are not taken over, the names stay where the
books keep them. It is all or nothing, half a set of books would be wrong: whatever does not fit
leaves the books out with a note, the rest of the account is imported.

Rows are written with bulk statements, so neither the history nor the change numbers nor the
proposals of other modules react. The triggers that guard locked books are not switched off: what is
locked, closed or finished is written open and gets its lock last. Only the log needs help, its
trigger would number and hash the rows anew (migration 0149).
"""

import logging
import traceback
import uuid
from collections.abc import Collection
from decimal import InvalidOperation

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import (
    DataError,
    IntegrityError,
    InternalError,
    ProgrammingError,
    StatementError,
)
from sqlalchemy.orm import Session

from tutti.groups.transfer_kinds import ImportedGroup, Objects
from tutti.groups.transfer_rows import batches
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountingAudit,
    AccountingAuditLog,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingSettings,
    FiscalYearStatus,
    Group,
    PlanningCashLine,
    PlanningCashRegister,
)
from tutti.modules import module_enabled, module_of
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.cost_centers import ensure_group_centers
from tutti.modules.buchhaltung.events import NUMBERED
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, DONATION_KIND, ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.transfer_prepare import PREPARE
from tutti.modules.buchhaltung.transfer_rows import (
    BooksImport,
    KnownBooksError,
    NewerBooksError,
    Row,
)
from tutti.modules.buchhaltung.transfer_tables import models
from tutti.modules.leading import ModuleTakenError, claim

logger = logging.getLogger(__name__)

# Kinds the organisation gives its cash registers and their kinds of income in ``objects``
CASH_KIND = "organisation.cash_register"
LINE_KIND = "organisation.cash_line"
# What a broken file or value raises while it is read or written
BROKEN = (
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    OverflowError,
    RecursionError,
    InvalidOperation,
    DataError,
    IntegrityError,
    InternalError,
    ProgrammingError,
    StatementError,
)
# What makes a row final and what it is until everything that belongs to it is there
STAGED: dict[type, Row] = {
    AccountingSettings: {"locked_until": None},
    AccountingFiscalYear: {"status": FiscalYearStatus.OPEN, "closed_at": None},
    AccountingEntry: {"locked_at": None},
    AccountingAudit: {"closed_at": None, "storage_key": None, "advice": None},
}
# Kind in the history by table, the import of the history follows ``objects``
HISTORY_KINDS = {
    "accounting_entries": ENTRY_KIND,
    "accounting_documents": DOCUMENT_KIND,
    "accounting_donations": DONATION_KIND,
    "accounting_expense_claims": EXPENSE_KIND,
}


def lead(db: Session, group: Group) -> None:
    """Makes a group lead the books, whether or not it has them switched on.

    :param db: Database session.
    :param group: The new group.
    """
    module = module_of(MODULE_KEY)
    assert module is not None
    try:
        claim(db, group, module)
    except ModuleTakenError:
        # Only a file somebody changed names two groups; the first one stays
        logger.warning("The import names two groups that lead the books")


def _clear_prepared(db: Session, books_id: uuid.UUID) -> None:
    """Removes what switching the module on prepared in the new account.

    :param db: Database session.
    :param books_id: The books.
    """
    db.flush()
    for model in reversed(models()):
        db.execute(
            delete(model)
            .where(model.books_id == books_id)  # type: ignore[attr-defined]
            .execution_options(synchronize_session=False)
        )
        for row in [each for each in db.identity_map.values() if isinstance(each, model)]:
            if row.books_id == books_id:  # type: ignore[attr-defined]
                db.expunge(row)


def _write(run: BooksImport, model: type) -> None:
    """Writes the rows of a table, open ones for now.

    :param run: The import.
    :param model: The model.
    """
    staged = STAGED.get(model, {})
    rows = [{**row, **staged} for row in run.rows[model]]
    if model is AccountingEntry:
        for row in rows:
            # The reversal of an entry that is gone may only be negative once it is locked
            if row["amount"] < 0 and row["reversal_of_id"] is None:
                row["amount"] = -row["amount"]
    if model in NUMBERED:
        for row in rows:
            run.seq += 1
            row["change_seq"] = run.seq
    for part in batches(rows):
        run.db.execute(insert(model), part)


def _finish(run: BooksImport, model: type) -> None:
    """Locks, closes and finishes what was.

    :param run: The import.
    :param model: A model of ``STAGED``.
    """
    names = [*STAGED[model], *(["amount"] if model is AccountingEntry else [])]
    key = "books_id" if model is AccountingSettings else "id"
    rows = [
        # The time of the last change stays the one of the export
        {name: row[name] for name in (key, *names, "updated_at")}
        for row in run.rows[model]
        if any(row[name] != open_value for name, open_value in STAGED[model].items())
    ]
    for part in batches(rows):
        run.db.execute(update(model), part)


def _write_log(run: BooksImport) -> None:
    """Writes the audit log with its numbers and hashes.

    :param run: The import.
    """
    switch = "tutti.books_import"
    run.db.execute(select(func.set_config(switch, "on", True)))
    _write(run, AccountingAuditLog)
    run.db.execute(select(func.set_config(switch, "off", True)))


def _link_registers(run: BooksImport) -> None:
    """Gives the cash registers of the projects their money and ledger accounts back (#698).

    :param run: The import.
    """
    links = run.data["cash_registers"]
    for kind, model, name, table, column in (
        (
            CASH_KIND,
            PlanningCashRegister,
            "money_accounts",
            "accounting_money_accounts",
            "money_account_id",
        ),
        (
            LINE_KIND,
            PlanningCashLine,
            "ledger_accounts",
            "accounting_ledger_accounts",
            "ledger_account_id",
        ),
    ):
        for old, target in links[name].items():
            new, found = run.objects.get((kind, old)), uuid.UUID(target)
            if new is not None and found in run.ids[table]:
                setattr(run.db.get_one(model, new), column, found)
    run.db.flush()


def _restore(run: BooksImport) -> None:
    """Writes the books and checks them.

    :param run: The import.
    """
    db, books_id = run.db, run.books_id
    order = models()
    for model in order:
        run.rows[model] = run.read(model)
        run.check_new(model)
    lock_books(db, books_id)
    # All books of an account share its counter, further ones go on where the others ended (#1389)
    run.seq = db.scalars(
        select(Account.accounting_change_seq).where(Account.id == run.group.account_id)
    ).one()
    _clear_prepared(db, books_id)
    for model in order:
        if model in PREPARE:
            run.rows[model] = PREPARE[model](run, run.rows[model])
        if model is AccountingAuditLog:
            _write_log(run)
        else:
            _write(run, model)
    # The books are locked last: a locked year takes no opening balance, a locked entry no line
    for model in (AccountingAudit, AccountingEntry, AccountingFiscalYear, AccountingSettings):
        _finish(run, model)
    db.execute(
        update(Account)
        .where(Account.id == run.group.account_id)
        .values(accounting_change_seq=run.seq)
    )
    _link_registers(run)
    if module_enabled(run.group, MODULE_KEY):
        ensure_group_centers(db, books_id)
    audit.log(
        db,
        books_id,
        "imported",
        audit.BOOKS_KIND,
        None,
        "",
        {
            "exported_at": run.exported_at.isoformat(),
            "origin_account_id": str(run.origin),
            "entries": len(run.rows[AccountingEntry]),
        },
    )
    db.flush()
    run.intact = audit.check_books(db, books_id) is None


def _note_purchases(
    db: Session, groups: Collection[Group], objects: Objects, notes: list[str]
) -> None:
    """Tells that purchases came without their proposals, because the books did not come.

    :param db: Database session.
    :param groups: The groups that share the books.
    :param objects: New ids of what other modules created.
    :param notes: Gets the note, when there is such a purchase and somebody keeps books here.
    """
    if not any(module_enabled(group, MODULE_KEY) for group in groups):
        return
    # Here, because it reads the module registry
    from tutti.accounting_sources.service import all_sources

    group_ids = {group.id for group in groups}
    for source in all_sources():
        ids = [new for (kind, _old), new in objects.items() if kind == source.kind]
        found = source.load(db, ids).values()
        if any(facts.amount and facts.group_id in group_ids for facts in found):
            notes.append(
                _(
                    "Käufe aus dem Export stehen noch nicht als Vorschlag in der Buchhaltung. "
                    "Der Kassier holt sie dort mit „Käufe nachholen“ dazu."
                )
            )
            return


def import_books(
    db: Session,
    entry: ImportedGroup | None,
    imported: list[ImportedGroup],
    objects: Objects,
    notes: list[str],
) -> None:
    """Restores the books of an account, or tells what is missing when they stay out.

    :param db: Database session.
    :param entry: The group they were exported with, ``None`` when the export has none.
    :param imported: All groups of the account.
    :param objects: New ids of what other modules created; gets the objects of the books.
    :param notes: Collects what could not be taken over.
    """
    # An account without books had no proposals either, so nothing is missing there
    if entry is not None and not _import_books(db, entry, imported, objects, notes):
        books_id = entry.group.books_id
        sharing = [each.group for each in imported if each.group.books_id == books_id]
        _note_purchases(db, sharing, objects, notes)


def _import_books(
    db: Session,
    entry: ImportedGroup,
    imported: list[ImportedGroup],
    objects: Objects,
    notes: list[str],
) -> bool:
    """Restores the books of an account, or leaves them out with a note.

    :param db: Database session.
    :param entry: The group they were exported with.
    :param imported: All groups of the account.
    :param objects: New ids of what other modules created; gets the objects of the books.
    :param notes: Collects what could not be taken over.
    :return: Whether they came along.
    """
    try:
        with db.begin_nested():
            run = BooksImport(db, entry, imported, objects, notes)
            _restore(run)
    except KnownBooksError:
        notes.append(
            _(
                "Die Buchhaltung gibt es auf dieser Installation schon, sie wurde nicht noch "
                "einmal übernommen."
            )
        )
        return False
    except NewerBooksError:
        notes.append(
            _(
                "Die Buchhaltung stammt aus einer neueren Version von Tutti und wurde nicht "
                "übernommen. Bitte aktualisiere Tutti und importiere den Export noch einmal."
            )
        )
        return False
    except BROKEN as error:
        # The message may hold values of the books, so only kind and place of the error are logged
        place = traceback.extract_tb(error.__traceback__)[-1]
        logger.warning(
            "The books of an import do not fit: %s in %s, line %s",
            type(error).__name__,
            place.name,
            place.lineno,
        )
        notes.append(_("Die Buchhaltung im Export ist beschädigt und wurde nicht übernommen."))
        return False
    for table, kind in HISTORY_KINDS.items():
        objects.update({(kind, str(row_id)): row_id for row_id in run.ids[table]})
    if run.locked_banks:
        notes.append(
            _(
                "Die Bankverbindungen der Buchhaltung wurden nicht übernommen, weil auf dieser "
                "Installation DATA_ENCRYPTION_KEY fehlt."
            )
        )
    if not run.intact:
        notes.append(
            _(
                "Die Prüfung der Buchhaltung hat etwas gefunden: Das Protokoll oder "
                "festgeschriebene Buchungen passen nicht zu ihren Prüfsummen. Einzelheiten stehen "
                "in der Buchhaltung unter „Festschreiben“."
            )
        )
    return True
