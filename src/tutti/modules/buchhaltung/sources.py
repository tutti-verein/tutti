# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns purchases, repairs and cash registers of other modules into proposals for entries (#697,
#698).

The bookkeeping side of ``tutti.accounting_sources``: the core calls ``keep`` and ``sync`` right
before a transaction commits that changed a source. Which rules apply:

- A new proposal needs an amount, a day in a fiscal year that is not closed and the module switched
  on in the leading group. Older purchases come only when the treasurer asks for them (``catch_up``,
  decision of 22.12.2026).
- An open proposal follows its source, one that was booked is marked as changed and the entry stays
  (``proposals.propose``). Without an amount or without a source there is nothing left to propose.
- The receipt is not copied. When its file goes, ``keep`` saves a copy for the entries that need it,
  also while the module is switched off. Every receipt that still refers to a file of a source has
  the proposal of that source, which is how it is found.

Nothing here commits.
"""

import logging
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.accounting_sources.kinds import (
    AccountingSource,
    AccountingTarget,
    BookingChoices,
    IncomingPayment,
    KeyChoice,
    LedgerChoice,
    MoneyChoice,
    SourceFacts,
    SourceLine,
    SourceState,
    SourceStatus,
)
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.db import settings_of
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountingBankTransaction,
    AccountingBooks,
    AccountingCostCenter,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingProposal,
    AccountModuleGroup,
    AccountState,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    Group,
    LedgerKind,
    PlanningCashRegister,
    ProposalStatus,
    ProposalTopic,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import documents, expense_state, labels, ledgers, proposals
from tutti.modules.buchhaltung.access import MODULE_KEY, READ
from tutti.modules.buchhaltung.errors import AccountingError, field_error
from tutti.modules.buchhaltung.setup import lock_books, lock_several, vat_status_on
from tutti.modules.buchhaltung.tax import RULES, keys_for

logger = logging.getLogger(__name__)

MAX_COUNTERPARTY = 200
MAX_REFERENCE = 100
MAX_FILENAME = 255
# New proposals of one ``catch_up``: it reads their receipts while the books are locked
MAX_CAUGHT_UP = 500


def keeping(db: Session, books_ids: Collection[uuid.UUID]) -> Collection[uuid.UUID]:
    """Finds the books somebody keeps; called while a flush runs, so on its connection.

    :param db: Database session.
    :param books_ids: The books.
    :return: Those that ever kept books, the others have nothing to do with purchases.
    """
    return (
        db.connection()
        .scalars(
            select(AccountingBooks.id)
            .join(Account, Account.id == AccountingBooks.account_id)
            .where(AccountingBooks.id.in_(books_ids), Account.accounting_change_seq > 0)
        )
        .all()
    )


def lock(db: Session, books_ids: Collection[uuid.UUID]) -> None:
    """Locks some books, always in the same order.

    :param db: Database session.
    :param books_ids: The books.
    """
    lock_several(db, books_ids)


def leader_of(db: Session, books_id: uuid.UUID) -> Group | None:
    """Finds the group that leads the books and has them switched on.

    :param db: Database session.
    :param books_id: The books.
    :return: The group, ``None`` while nobody keeps books or the account is not active.
    """
    lead = AccountModuleGroup
    group = db.scalar(
        select(Group)
        .join(lead, lead.group_id == Group.id)
        .join(Account, Account.id == Group.account_id)
        .where(
            lead.books_id == books_id,
            lead.module_key == MODULE_KEY,
            Account.state == AccountState.ACTIVE,
        )
    )
    return group if group is not None and MODULE_KEY in group.enabled_modules else None


def _of_sources(
    db: Session, kind: str, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, AccountingProposal]:
    """Loads the proposals of some sources.

    :param db: Database session.
    :param kind: Kind of the sources.
    :param ids: Their ids.
    :return: Proposal by id of the source.
    """
    return {
        proposal.source_id: proposal
        for proposal in db.scalars(
            select(AccountingProposal).where(
                AccountingProposal.source_kind == kind, AccountingProposal.source_id.in_(ids)
            )
        )
    }


def keep(
    db: Session,
    settings: Settings,
    source: AccountingSource,
    ids: Collection[uuid.UUID],
    facts: Mapping[uuid.UUID, SourceFacts],
) -> None:
    """Saves the receipts whose file goes with this transaction and follows those that move.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store.
    :param source: Kind of the sources.
    :param ids: Sources that changed.
    :param facts: What they are now; one that is gone is missing.
    """
    gone: list[str] = []
    moved: dict[str, str] = {}
    for source_id, key in db.execute(
        select(AccountingProposal.source_id, AccountingDocument.source_storage_key)
        .join(AccountingDocument, AccountingDocument.id == AccountingProposal.document_id)
        .where(
            AccountingProposal.source_kind == source.kind,
            AccountingProposal.source_id.in_(ids),
            AccountingDocument.source_storage_key.is_not(None),
        )
    ).tuples():
        assert key is not None
        file = facts[source_id].file if source_id in facts else None
        if file is not None and file.key == key:
            continue
        # A stored name is unique, so the same one elsewhere is the same file
        if file is not None and PurePosixPath(file.key).name == PurePosixPath(key).name:
            moved[key] = file.key
        else:
            gone.append(key)
    documents.keep_sources(db, settings, gone)
    if moved:
        documents.move_sources(db, moved)


class _Books:
    """What proposals of the same books need to know, looked up once."""

    def __init__(self, db: Session, books_id: uuid.UUID) -> None:
        """Reads leading group, usual ledger accounts and cost centers.

        :param db: Database session.
        :param books_id: The books.
        """
        self.db, self.books_id = db, books_id
        self.leader = leader_of(db, books_id)
        self.ledgers = ledgers.proposal_accounts(db, books_id)
        self.years = db.execute(
            select(AccountingFiscalYear.starts_on, AccountingFiscalYear.ends_on).where(
                AccountingFiscalYear.books_id == books_id,
                AccountingFiscalYear.status == FiscalYearStatus.OPEN,
            )
        ).all()
        self.centers = {
            group_id: center_id
            for group_id, center_id in db.execute(
                select(AccountingCostCenter.group_id, AccountingCostCenter.id).where(
                    AccountingCostCenter.books_id == books_id,
                    AccountingCostCenter.group_id.is_not(None),
                    AccountingCostCenter.archived.is_(False),
                )
            ).tuples()
        }

        self.projects = {
            project_id: center_id
            for project_id, center_id in db.execute(
                select(AccountingCostCenter.planning_project_id, AccountingCostCenter.id).where(
                    AccountingCostCenter.books_id == books_id,
                    AccountingCostCenter.planning_project_id.is_not(None),
                    AccountingCostCenter.archived.is_(False),
                )
            ).tuples()
        }

    def center_of(self, fact: SourceFacts) -> uuid.UUID | None:
        """Finds the cost center of a source.

        :param fact: The source.
        :return: The one it names, else that of its project, else that of its group.
        """
        if fact.cost_center_id is not None:
            center = self.db.get(AccountingCostCenter, fact.cost_center_id)
            if center is not None and center.books_id == self.books_id and not center.archived:
                return center.id
        return self.projects.get(fact.project_id) or self.centers.get(fact.group_id)

    def money_of(self, fact: SourceFacts) -> uuid.UUID | None:
        """Checks the money account a source names.

        :param fact: The source.
        :return: The money account, ``None`` without one or when it is not in use here: the group
            may have come from another club.
        """
        if fact.money_account_id is None:
            return None
        money = self.db.get(AccountingMoneyAccount, fact.money_account_id)
        known = money is not None and money.books_id == self.books_id and not money.archived
        return money.id if known else None

    def line_of(self, fact: SourceFacts, line: SourceLine, topic: str) -> proposals.ProposalLine:
        """Turns a part of a source into a line of the proposal.

        :param fact: The source.
        :param line: The part.
        :param topic: What the source is for the bookkeeping.
        :return: The line. The usual ledger account of the topic stands in for a missing one, but
            not for a part that runs against the source, like what a cash register paid out.
        """
        ledger = None
        if line.ledger_account_id is not None:
            ledger = self.db.get(AccountingLedgerAccount, line.ledger_account_id)
            if ledger is not None and (ledger.books_id != self.books_id or ledger.archived):
                ledger = None
        usual = self.ledgers[ProposalTopic(topic)] if line.usual else None
        if ledger is None and usual is not None:
            ledger = self.db.get(AccountingLedgerAccount, usual)
        tax = TaxKey(line.tax_key) if ledger is not None and line.tax_key else None
        if tax is not None:
            assert fact.occurred_on is not None and ledger is not None
            status = vat_status_on(self.db, self.books_id, fact.occurred_on)
            # The status of the club may have changed since the key was chosen
            tax = tax if tax in keys_for(ledger.kind, status) else None
        return proposals.ProposalLine(
            amount=line.amount,
            text=line.text,
            ledger_account_id=ledger.id if ledger is not None else None,
            cost_center_id=self.center_of(fact),
            sphere=Sphere(line.sphere) if line.sphere else None,
            tax_key=tax,
        )

    def takes(self, fact: SourceFacts) -> bool:
        """Tells whether a source gets a new proposal.

        :param fact: The source.
        :return: Whether it can be booked: the books are on and its day is in no closed year.
        """
        if self.leader is None or not has_amount(fact) or fact.occurred_on is None:
            return False
        return any(first <= fact.occurred_on <= last for first, last in self.years)


def has_amount(fact: SourceFacts | None) -> bool:
    """Tells whether a source cost or brought anything.

    :param fact: The source, ``None`` when it is gone.
    :return: Whether there is something to book.
    """
    return fact is not None and fact.amount is not None and fact.amount > 0


def _receipt(
    db: Session,
    settings: Settings,
    books: _Books,
    group: Group,
    source: AccountingSource,
    fact: SourceFacts,
) -> AccountingDocument | None:
    """Takes the receipt of a source into the books, by reference.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param books: What is known about the books.
    :param group: Group of the source, has the history of the receipt while nobody leads the books.
    :param source: Kind of the source.
    :param fact: The source.
    :return: The receipt, ``None`` without one or when its file is missing.
    """
    if fact.file is None:
        return None
    values = documents.DocumentValues(
        AccountingDocumentKind.CASH_COUNT
        if source.topic == ProposalTopic.CASH_DESK
        else AccountingDocumentKind.INVOICE,
        fact.document_date or fact.occurred_on,
        fact.amount,
        fact.counterparty[:MAX_COUNTERPARTY],
    )
    try:
        document = documents.refer_to_document(
            db,
            settings,
            books.leader or group,
            fact.file.key,
            fact.file.filename[:MAX_FILENAME],
            values,
            fact.file.content_type,
            books_id=books.books_id,
        )
    except AccountingError:
        logger.warning("File of the source %s is missing", fact.id)
        return None
    used = db.scalar(
        select(AccountingEntryDocument.entry_id)
        .where(AccountingEntryDocument.document_id == document.id)
        .limit(1)
    )
    if used is None:
        # Nobody relies on it yet, so it follows the source like the proposal does
        document.document_date, document.amount = values.document_date, values.amount
        document.issuer = values.issuer
    return document


def _propose(
    db: Session, settings: Settings, books: _Books, source: AccountingSource, fact: SourceFacts
) -> None:
    """Creates or updates the proposal of a source.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param books: What is known about the books.
    :param source: Kind of the source.
    :param fact: What it is now, with an amount.
    """
    group = db.get_one(Group, fact.group_id)
    assert fact.amount is not None
    proposals.propose(
        db,
        group,
        source.kind,
        fact.id,
        proposals.ProposalValues(
            direction=EntryDirection.IN if fact.income else EntryDirection.OUT,
            amount=fact.amount,
            occurred_on=fact.occurred_on,
            text=fact.title,
            counterparty=fact.counterparty[:MAX_COUNTERPARTY],
            external_reference=fact.reference[:MAX_REFERENCE],
            document=_receipt(db, settings, books, group, source, fact),
            money_account_id=books.money_of(fact),
            lines=[
                books.line_of(fact, line, source.topic)
                for line in fact.lines or [SourceLine(fact.amount, usual=True)]
            ],
        ),
        books.books_id,
        # A group with other books only collects the money for these
        names_group=not source.of_account or group.books_id == books.books_id,
    )


def _untouched(proposal: AccountingProposal) -> bool:
    """Tells whether nobody has done anything with a proposal yet.

    :param proposal: The proposal.
    :return: ``False`` also for one whose entry was reversed: the correction looks for it there.
    """
    return proposal.status == ProposalStatus.OPEN and proposal.entry_id is None


def _withdraw(db: Session, settings: Settings, proposal: AccountingProposal) -> None:
    """Takes back the proposal of a source that costs nothing any more or is gone.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param proposal: The proposal.
    """
    if proposal.status not in proposals.DONE and proposal.document_id is not None:
        document = db.get_one(AccountingDocument, proposal.document_id)
        # Without the proposal nobody would notice later that the file goes
        documents.keep_sources(db, settings, [document.source_storage_key or ""])
    proposals.withdraw(db, proposal.books_id, proposal.source_kind, proposal.source_id)


def sync(
    db: Session,
    settings: Settings,
    source: AccountingSource,
    ids: Collection[uuid.UUID],
    facts: Mapping[uuid.UUID, SourceFacts],
) -> int:
    """Brings the proposals of changed sources up to date.

    Each on its own: one that fails is logged and stays as it was, the others go on.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store.
    :param source: Kind of the sources.
    :param ids: Sources that changed.
    :param facts: What they are now; one that is gone is missing.
    :return: How many failed.
    """
    present, failed = _of_sources(db, source.kind, ids), 0
    of_groups = {
        group_id: books_id
        for group_id, books_id in db.execute(
            select(Group.id, Group.books_id).where(
                Group.id.in_({fact.group_id for fact in facts.values()})
            )
        ).tuples()
    }
    # What somebody decided stays in its books, also when the group has got other ones since
    wanted = {
        fact.id: present[fact.id].books_id
        if fact.id in present and (source.of_account or not _untouched(present[fact.id]))
        else fact.books_id or of_groups[fact.group_id]
        for fact in facts.values()
    }
    books = {books_id: _Books(db, books_id) for books_id in set(wanted.values())}
    for source_id in sorted(ids):
        fact, proposal = facts.get(source_id), present.get(source_id)
        known = books[wanted[source_id]] if fact else None
        try:
            with db.begin_nested():
                _sync_one(db, settings, source, fact, proposal, known)
        except Exception:  # noqa: BLE001  (a file store that is down, for example)
            logger.exception("No proposal for the source %s of kind %s", source_id, source.kind)
            failed += 1
    return failed


def _sync_one(
    db: Session,
    settings: Settings,
    source: AccountingSource,
    fact: SourceFacts | None,
    proposal: AccountingProposal | None,
    books: _Books | None,
) -> None:
    """Brings the proposal of one source up to date.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param source: Kind of the source.
    :param fact: What it is now, ``None`` once it is gone.
    :param proposal: Its proposal.
    :param books: What is known about its books, ``None`` without the source.
    """
    if not has_amount(fact):
        books = None
    # In other books: the source has moved to a group of another legal entity
    if proposal is not None and (books is None or proposal.books_id != books.books_id):
        _withdraw(db, settings, proposal)
        proposal = None
    if fact is None or books is None:
        return
    if proposal is not None or books.takes(fact):
        _propose(db, settings, books, source, fact)


def release(db: Session, entry: AccountingEntry, *, forget: bool = False) -> None:
    """Opens the proposals of an entry again that does not count any more.

    They get the values their sources have now. One whose source is gone goes too, nobody could
    book it.

    :param db: Database session, it names the file store.
    :param entry: The reversed entry or the draft about to be deleted.
    :param forget: Take the entry out of them. Otherwise it stays named, so the correction of a
        reversed entry finds them.
    """
    # Here, because it reads the module registry, which imports this file
    from tutti.accounting_sources.service import source_of

    by_kind: dict[str, set[uuid.UUID]] = {}
    for row in db.scalars(
        select(AccountingProposal).where(AccountingProposal.entry_id == entry.id)
    ).all():
        row.status = ProposalStatus.OPEN
        if forget:
            row.entry_id = None
        by_kind.setdefault(row.source_kind, set()).add(row.source_id)
        expense_state.follow(db, row)
    db.flush()
    for kind, ids in by_kind.items():
        if (source := source_of(kind)) is not None:
            sync(db, settings_of(db), source, ids, source.load(db, ids))


def leave(
    db: Session, books_id: uuid.UUID, group_id: uuid.UUID, *, keep_done: bool = False
) -> dict[str, set[uuid.UUID]]:
    """Separates some books from a group that gets other ones or moves to another club.

    The entries stay with copies of their receipts; the proposals go, their sources belong to
    somebody else from now on. Expense claims and fee runs belong to the books, so their proposals
    stay and no longer name the group. The cash registers of the group forget the accounts of these
    books.

    :param db: Database session, it names the file store.
    :param books_id: The former books.
    :param group_id: The group.
    :param keep_done: Keep the proposals somebody has booked or rejected, for a group that stays in
        the account: they go on following their source, and nobody books it a second time. Their
        cash registers keep the accounts they were booked on.
    :return: Ids of the sources whose proposals went, by kind.
    """
    # Here, because it reads the module registry, which imports this file
    from tutti.accounting_sources.service import all_sources

    lock_books(db, books_id)
    rows = db.scalars(
        select(AccountingProposal).where(
            AccountingProposal.books_id == books_id, AccountingProposal.group_id == group_id
        )
    ).all()
    staying = {source.kind for source in all_sources() if source.of_account}
    for row in rows:
        if row.source_kind in staying:
            row.group_id = None
    done = {row.source_id for row in rows if keep_done and row.status != ProposalStatus.OPEN}
    rows = [row for row in rows if row.source_kind not in staying and row.source_id not in done]
    files = select(AccountingDocument.source_storage_key).where(
        AccountingDocument.id.in_({row.document_id for row in rows if row.document_id}),
        AccountingDocument.source_storage_key.is_not(None),
    )
    if keys := [key for key in db.scalars(files) if key]:
        documents.keep_sources(db, settings_of(db), keys)
    gone: dict[str, set[uuid.UUID]] = {}
    for row in rows:
        gone.setdefault(row.source_kind, set()).add(row.source_id)
        db.delete(row)
    for register in db.scalars(
        select(PlanningCashRegister)
        .where(PlanningCashRegister.group_id == group_id, PlanningCashRegister.id.not_in(done))
        .options(selectinload(PlanningCashRegister.lines))
    ):
        register.money_account_id = None
        for line in register.lines:
            line.ledger_account_id = None
    db.flush()
    return gone


def states(
    db: Session, books_id: uuid.UUID | None, kind: str, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, SourceState]:
    """Tells what became of sources.

    :param db: Database session.
    :param books_id: The books, ``None`` for whichever a source was booked in.
    :param kind: Kind of the sources.
    :param ids: Their ids.
    :return: State by id; one without a proposal is left out. A draft is still open, nothing is
        booked yet.
    """
    proposal, found = AccountingProposal, {}
    for row, entry in db.execute(
        select(proposal, AccountingEntry)
        .outerjoin(AccountingEntry, AccountingEntry.id == proposal.entry_id)
        .where(
            proposal.books_id == books_id if books_id is not None else True,
            proposal.source_kind == kind,
            proposal.source_id.in_(ids),
        )
        .options(joinedload(AccountingEntry.fiscal_year))
    ).tuples():
        if row.status == ProposalStatus.REJECTED:
            state = SourceState(SourceStatus.REJECTED, proposal_id=row.id, reason=row.reason)
        elif row.status in proposals.DONE and entry and entry.status == EntryStatus.BOOKED:
            state = SourceState(
                SourceStatus.BOOKED, entry.booked_on, entry.display_number, entry.id, row.id
            )
        else:
            state = SourceState(SourceStatus.OPEN, proposal_id=row.id)
        found[row.source_id] = state
    return found


@dataclass(frozen=True)
class CaughtUp:
    """What catching up on a period did.

    :param created: New proposals.
    :param skipped: Purchases without one because their day is in no open fiscal year.
    :param left: Purchases for another call, there were too many at once.
    :param failed: Purchases whose proposal could not be made or brought up to date; see the log.
    """

    created: int = 0
    skipped: int = 0
    left: int = 0
    failed: int = 0


def _proposed_between(
    db: Session, books_id: uuid.UUID, kind: str, first: date, last: date
) -> set[uuid.UUID]:
    """Finds the sources that have a proposal for a day of a period, also those that are gone.

    :param db: Database session.
    :param books_id: The books.
    :param kind: Kind of the sources.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    return set(
        db.scalars(
            select(AccountingProposal.source_id).where(
                AccountingProposal.books_id == books_id,
                AccountingProposal.source_kind == kind,
                AccountingProposal.occurred_on.between(first, last),
            )
        )
    )


def catch_up(db: Session, settings: Settings, group: Group, first: date, last: date) -> CaughtUp:
    """Proposes the purchases of a period that have no proposal yet, for all groups of the books.

    Proposals that are there already are compared with their sources again, in case an error kept
    one from following a change. One that waits in former books of its group comes over, also after
    its entry was reversed there; what is booked or rejected there stays.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param first: First day.
    :param last: Last day.
    :return: How many were made, at most ``MAX_CAUGHT_UP``, the oldest purchases first.
    :raises AccountingError: When the period ends before it starts.
    """
    # Here, because it reads the module registry, which imports this file
    from tutti.modules import MODULES, module_enabled

    if last < first:
        raise AccountingError(_("Das Ende liegt vor dem Anfang."), field="last")
    check_days(field_error, first=first, last=last)
    books_id = group.books_id
    lock_books(db, books_id)
    account = db.scalars(select(Group).where(Group.account_id == group.account_id)).all()
    groups = [each for each in account if each.books_id == books_id]
    ours = {each.id for each in groups}
    books, created, skipped, left, failed = _Books(db, books_id), 0, 0, 0, 0
    for module in MODULES:
        for source in module.accounting_sources:
            # What belongs to the club may be for these books although its group has other ones
            asked = account if source.of_account else groups
            group_ids = [each.id for each in asked if module_enabled(each, module.key)]
            ids = set(source.find(db, group_ids, first, last))
            present = _of_sources(db, source.kind, ids)
            known = _proposed_between(db, books_id, source.kind, first, last)
            known |= {key for key, row in present.items() if row.books_id == books_id}
            ids -= {
                key
                for key, row in present.items()
                if key not in known and (source.of_account or row.status != ProposalStatus.OPEN)
            }
            facts = source.load(db, ids | known)
            # A source may find those of the whole club
            new = [
                fact
                for fact in facts.values()
                if fact.id not in known
                and (fact.books_id == books_id if fact.books_id else fact.group_id in ours)
            ]
            bookable = sorted(
                (fact for fact in new if books.takes(fact)),
                key=lambda each: (each.occurred_on, each.id),
            )
            chosen = {fact.id for fact in bookable[: MAX_CAUGHT_UP - created]}
            for source_id in chosen & present.keys():
                present[source_id].entry_id = None
            facts = {key: fact for key, fact in facts.items() if key in known | chosen}
            failed += sync(db, settings, source, known | chosen, facts)
            created += len(_of_sources(db, source.kind, chosen))
            skipped += len(new) - len(bookable)
            left += len(bookable) - len(chosen)
    return CaughtUp(created, skipped, left, failed)


def choices(db: Session, books_id: uuid.UUID) -> BookingChoices:
    """Lists what a source of income may suggest (#698).

    :param db: Database session.
    :param books_id: The books.
    :return: Ledger accounts for income, money accounts, tax areas and the tax keys of any VAT
        status: whether one fits on the day is only known when the money comes in.
    """
    keys = {key for status in VatStatus for key in keys_for(LedgerKind.INCOME, status)}
    ledger, money = AccountingLedgerAccount, AccountingMoneyAccount
    return BookingChoices(
        ledgers=tuple(
            LedgerChoice(row.id, f"{row.number} {row.name}")
            for row in db.scalars(
                select(ledger)
                .where(
                    ledger.books_id == books_id,
                    ledger.kind == LedgerKind.INCOME,
                    ledger.archived.is_(False),
                )
                .order_by(ledger.number)
            )
        ),
        money_accounts=tuple(
            MoneyChoice(row.id, row.name)
            for row in db.scalars(
                select(money)
                .where(money.books_id == books_id, money.archived.is_(False))
                .order_by(money.name)
            )
        ),
        spheres=tuple(KeyChoice(key.value, str(label)) for key, label in labels.SPHERES.items()),
        tax_keys=tuple(KeyChoice(key.value, _(RULES[key].label)) for key in RULES if key in keys),
    )


def incoming(
    db: Session, books_id: uuid.UUID, since: date | None = None
) -> Sequence[IncomingPayment]:
    """Lists the money that came to the bank accounts of a club (#720).

    Whether it is in the books already does not matter: the entry and what a member owes are two
    different things.

    :param db: Database session.
    :param books_id: The books.
    :param since: First day, all when left out.
    :return: Transactions without bank data of the other side.
    """
    row = AccountingBankTransaction
    query = select(row.id, row.booked_on, row.amount, row.counterparty, row.purpose).where(
        row.books_id == books_id, row.amount > 0
    )
    if since is not None:
        query = query.where(row.booked_on >= since)
    return [IncomingPayment(*each) for each in db.execute(query).tuples()]


TARGET = AccountingTarget(
    permission=READ,
    keeping=keeping,
    lock=lock,
    keep=keep,
    sync=sync,
    leave=leave,
    states=states,
    choices=choices,
    incoming=incoming,
)
