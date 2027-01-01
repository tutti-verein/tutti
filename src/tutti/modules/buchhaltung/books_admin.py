# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps the books of further legal entities, e.g. of a friends' association (#1390).

An account starts with the books of the club. An owner of the account or the app admin adds those
of another legal entity with the group that leads them, assigns more groups to them (#1389),
renames them and deletes them again while nothing is booked in them. The member register and the
storage stay common to the account.

Page and API (``books_admin_routes.py``, ``books_admin_api.py``) check who may do this. Every
function raises ``AccountingError`` for a refusal, flushes and never commits.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, delete, exists, false, or_, select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.db import read_again
from tutti.file_cleanup import delete_after_commit
from tutti.filestore import file_store
from tutti.groups.account_lock import lock_for_move
from tutti.groups.accounts import AccountError, groups_of
from tutti.groups.retention import allow_deletion, forbid_deletion
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountingAudit,
    AccountingAuditLog,
    AccountingBankImport,
    AccountingBooks,
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationSettings,
    AccountingDonor,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingExpensePayment,
    AccountingProposal,
    AccountingRecurringEntry,
    AccountModuleGroup,
    AccountState,
    Group,
    ObjectEvent,
    ProposalStatus,
    RegisterCreditor,
    RegisterFeeCharge,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterMandate,
)
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.assignment import assign_group, lock_assignment
from tutti.modules.buchhaltung.books import books_of, legal_name
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.history import DOCUMENT_KIND
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.start import books_set_up

MAX_NAME_LENGTH = 200
# More legal entities than any club has; keeps an account from growing without end
MAX_BOOKS = 20
# What somebody has worked on: books with one of these stay, likewise with an uploaded receipt
CONTENT = (
    AccountingEntry,
    AccountingBankImport,
    AccountingRecurringEntry,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingExpensePayment,
    AccountingDonor,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingAudit,
)
# What the card index collects for a legal entity (#1391), its books stay with it
FEES = (RegisterFeeKind, RegisterFeeRun, RegisterFeeCharge, RegisterMandate, RegisterCreditor)
# Rows of the audit log that only tell of the setup
SETUP_ACTIONS = (
    "books_renamed",
    "vat_status_changed",
    "second_approval_changed",
    "donation_setup_changed",
    "donation_signature_stored",
    "donation_signature_removed",
    # The app admin lifts the retention for the whole account, nobody worked in these books
    "retention_lifted",
    "retention_restored",
)


@dataclass(frozen=True)
class BooksView:
    """The books of one legal entity as page and API show them.

    :param id: Id of the books.
    :param name: The legal entity.
    :param main: They are those of the club itself: called like the account, never deleted.
    :param groups: Groups that share the books, by name.
    :param leader: The group that leads them, ``None`` while there is none.
    :param enabled: The leading group has the module switched on.
    :param deletable: Further books nobody has worked in.
    """

    id: uuid.UUID
    name: str
    main: bool
    groups: tuple[Group, ...]
    leader: Group | None
    enabled: bool
    deletable: bool


def _worked_in(books_id: uuid.UUID) -> ColumnElement[bool]:
    """Builds the condition that somebody has worked in some books, beyond their setup.

    Purchases that are only proposed do not count, they follow their group to other books.

    :param books_id: The books.
    :return: The condition.
    """
    found: ColumnElement[bool] = false()
    for table in CONTENT:
        found = found | exists().where(table.books_id == books_id)
    log, proposal, document = AccountingAuditLog, AccountingProposal, AccountingDocument
    return (
        found
        # The receipt of a proposed purchase is the file of another module and goes with it
        | exists().where(document.books_id == books_id, document.storage_key.is_not(None))
        | exists().where(log.books_id == books_id, log.action.not_in(SETUP_ACTIONS))
        | exists().where(
            proposal.books_id == books_id,
            (proposal.status != ProposalStatus.OPEN)
            | proposal.entry_id.is_not(None)
            # Of the books themselves, e.g. the fees of a year: no group takes it along
            | proposal.group_id.is_(None),
        )
    )


def list_books(db: Session, account: Account) -> list[BooksView]:
    """Lists the books of an account with their groups.

    :param db: Database session.
    :param account: The account.
    :return: The books of the club first, the others by name.
    """
    groups = groups_of(db, account)
    leaders = {
        books_id: group_id
        for books_id, group_id in db.execute(
            select(AccountModuleGroup.books_id, AccountModuleGroup.group_id).where(
                AccountModuleGroup.account_id == account.id,
                AccountModuleGroup.module_key == MODULE_KEY,
            )
        )
    }
    views = []
    for books in books_of(db, account.id):
        sharing = tuple(group for group in groups if group.books_id == books.id)
        leader = next((group for group in sharing if group.id == leaders.get(books.id)), None)
        views.append(
            BooksView(
                id=books.id,
                name=books.name or account.name,
                main=books.id == account.id,
                groups=sharing,
                leader=leader,
                enabled=leader is not None and MODULE_KEY in leader.enabled_modules,
                deletable=books.id != account.id and not _must_stay(db, books.id, sharing),
            )
        )
    return views


def books_in_account(db: Session, account: Account, books_id: uuid.UUID) -> AccountingBooks:
    """Loads books of an account.

    :param db: Database session.
    :param account: The account.
    :param books_id: Id from the path.
    :return: The books.
    :raises UnknownObjectError: When the account has no such books.
    """
    books = db.get(AccountingBooks, books_id)
    if books is None or books.account_id != account.id:
        raise UnknownObjectError
    return books


def group_in_account(db: Session, account: Account, slug: str) -> Group:
    """Loads a group of an account.

    :param db: Database session.
    :param account: The account.
    :param slug: Slug as sent.
    :return: The group.
    :raises UnknownObjectError: When the account has no such group.
    """
    group = db.scalar(select(Group).where(Group.account_id == account.id, Group.slug == slug))
    if group is None:
        raise UnknownObjectError
    return group


def _start_change(db: Session, account: Account, *rows: AccountingBooks | Group) -> None:
    """Lets only one request at a time change the books of an account and their groups.

    :param db: Database session.
    :param account: The account.
    :param rows: Books and groups the request has loaded; they are read again, because somebody
        else may have changed them until the lock was free.
    :raises AccountingError: When the account is read-only or about to be deleted.
    :raises ObjectDeletedError: When one of the rows is gone meanwhile; a request answers 404.
    """
    # Before any row, like the move of a group (``groups/account_lock.py``)
    lock_for_move(db, account.id)
    for row in (account, *rows):
        read_again(db, row)
    if account.state != AccountState.ACTIVE:
        raise AccountingError(
            _("Das Konto ist nur lesbar oder zur Löschung vorgemerkt."), 409, api_code="closed"
        )


def _clean_name(db: Session, account: Account, name: str, books_id: uuid.UUID | None = None) -> str:
    """Trims the name of a legal entity and checks it.

    :param db: Database session with the account locked.
    :param account: The account.
    :param name: Name as entered.
    :param books_id: The books that get the name, ``None`` for new ones.
    :return: The trimmed name.
    :raises AccountingError: When it is empty, too long or taken.
    """
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME_LENGTH:
        raise field_error(_("Der Name des Rechtsträgers fehlt oder ist zu lang."), "name")
    taken = {
        (books.name or account.name).casefold()
        for books in books_of(db, account.id)
        if books.id != books_id
    }
    if name.casefold() in taken:
        raise field_error(_("Diesen Rechtsträger gibt es im Konto schon."), "name")
    return name


def create_books(
    db: Session, settings: Settings, account: Account, name: str, group: Group
) -> AccountingBooks:
    """Creates the books of a further legal entity, led by a group of the account.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account: The account.
    :param name: The legal entity.
    :param group: Group that belongs to the books and leads them from now on.
    :return: The books.
    :raises AccountingError: For a bad name, too many books, a group that leads other books that
        are in use, or an account without the module.
    """
    _start_change(db, account, group)
    name = _clean_name(db, account, name)
    if len(books_of(db, account.id)) >= MAX_BOOKS:
        raise AccountingError(
            _("Ein Konto führt höchstens %(max)s Rechtsträger.") % {"max": MAX_BOOKS},
            409,
            api_code="limit_reached",
        )
    books = AccountingBooks(id=uuid.uuid4(), account_id=account.id, name=name)
    db.add(books)
    db.flush()
    _assign(db, settings, books, group)
    lead_books(db, settings, account, books, group)
    return books


def rename_books(db: Session, account: Account, books: AccountingBooks, name: str) -> None:
    """Changes the name of a further legal entity; the audit log keeps the former one.

    :param db: Database session.
    :param account: The account.
    :param books: Its books.
    :param name: The new name.
    :raises AccountingError: For a bad name or the books of the club, which are called like the
        account.
    """
    _start_change(db, account, books)
    if books.id == account.id:
        raise AccountingError(
            _("Die Buchhaltung des Vereins heißt wie das Konto."), 409, "name", api_code="conflict"
        )
    name = _clean_name(db, account, name, books.id)
    if name == books.name:
        return
    lock_books(db, books.id)
    former, books.name = books.name, name
    db.flush()
    audit.log(
        db,
        books.id,
        "books_renamed",
        audit.BOOKS_KIND,
        None,
        name,
        {"before": former, "after": name},
    )


def add_group(
    db: Session, settings: Settings, account: Account, books: AccountingBooks, group: Group
) -> None:
    """Assigns a group of the account to some books.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account: The account.
    :param books: The books the group belongs to from now on.
    :param group: The group.
    :raises AccountingError: When the group leads its former books and they are in use.
    """
    _start_change(db, account, books, group)
    _assign(db, settings, books, group)


def _assign(db: Session, settings: Settings, books: AccountingBooks, group: Group) -> None:
    """Assigns a group and turns the refusals of the core into those of the module.

    A group that leads books in use stays: its members would lose sight of them and of their own
    expense claims from one moment to the next. An owner names another leading group first.

    :param db: Database session with the account locked.
    :param settings: Settings of the app.
    :param books: The books.
    :param group: The group.
    :raises AccountingError: When the group cannot leave its former books.
    """
    former_id = group.books_id
    if former_id == books.id:
        return
    entry = AccountModuleGroup
    leads = exists().where(
        entry.books_id == former_id, entry.module_key == MODULE_KEY, entry.group_id == group.id
    )
    in_use = books_set_up(db, former_id) or db.scalar(select(_worked_in(former_id)))
    if in_use and db.scalar(select(leads)):
        raise AccountingError(
            _(
                "„%(group)s“ führt die Buchhaltung von „%(name)s“. Wähle dort zuerst eine andere "
                "führende Gruppe."
            )
            % {"group": group.name, "name": legal_name(db, former_id)},
            409,
            "group",
            api_code="in_use",
        )
    try:
        assign_group(db, settings, group, books)
    except AccountError as error:
        raise AccountingError(
            str(error), 409, "group", api_code=getattr(error, "api_code", "") or "conflict"
        ) from error


def lead_books(
    db: Session, settings: Settings, account: Account, books: AccountingBooks, group: Group
) -> None:
    """Makes a group the leading one of the books it belongs to.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account: The account.
    :param books: The books.
    :param group: Group that has the module from now on.
    :raises AccountingError: For a group of other books or an account without the module.
    """
    # Here, because it reads the module registry, which imports the description of this module
    from tutti.modules.leading import LeadingGroupError, set_leading_group

    _start_change(db, account, books, group)
    if group.books_id != books.id:
        raise field_error(_("Diese Gruppe gehört zu einem anderen Rechtsträger."), "group")
    try:
        set_leading_group(db, settings, account, MODULE_KEY, group)
    except LeadingGroupError as error:
        raise AccountingError(
            str(error), 409, error.field or "", api_code=getattr(error, "api_code", "")
        ) from error


def delete_books(db: Session, settings: Settings, account: Account, books: AccountingBooks) -> None:
    """Deletes books nobody has worked in, with their setup; their groups go to those of the club.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account: The account.
    :param books: The books.
    :raises AccountingError: For the books of the club, or when something is booked in them.
    """
    # Here, because that module imports the core around the accounts
    from tutti.groups.account_deletion import ACCOUNTING_MODELS

    _start_change(db, account, books)
    if books.id == account.id:
        raise AccountingError(
            _("Die Buchhaltung des Vereins gehört zum Konto und lässt sich nicht löschen."), 409
        )
    kept = AccountingError(
        _("In der Buchhaltung von „%(name)s“ wurde schon gearbeitet, sie bleibt erhalten.")
        % {"name": books.name},
        409,
        api_code="in_use",
    )
    groups = db.scalars(
        select(Group).where(Group.accounting_books_id == books.id).order_by(Group.id)
    ).all()
    # Rows first, then the books, like the assignment of a single group
    lock_assignment(db, account.id, [group.id for group in groups])
    lock_books(db, books.id)
    # Whoever enters a fee for the legal entity holds this row, too (``fee_entities.find_entity``)
    db.execute(select(AccountingBooks.id).where(AccountingBooks.id == books.id).with_for_update())
    if _has_fees(db, books.id):
        raise AccountingError(
            _("Für „%(name)s“ gibt es Beiträge oder Mandate in der Mitgliederkartei.")
            % {"name": books.name},
            409,
            api_code="in_use",
        )
    if _must_stay(db, books.id, groups):
        raise kept
    # That of the receipts is only about files other modules hold, and nobody could take it over
    db.execute(
        delete(ObjectEvent).where(
            ObjectEvent.group_id.in_([group.id for group in groups]),
            ObjectEvent.kind == DOCUMENT_KIND,
        ),
        execution_options={"synchronize_session": False},
    )
    main = db.get_one(AccountingBooks, account.id)
    for group in groups:
        assign_group(db, settings, group, main, deleting=True)
    signature = db.scalar(
        select(AccountingDonationSettings.signature_key).where(
            AccountingDonationSettings.books_id == books.id
        )
    )
    if signature:
        delete_after_commit(db, file_store(settings), [signature])
    books_id = books.id
    db.expunge(books)
    allow_deletion(db)
    for model in ACCOUNTING_MODELS:
        key = AccountingBooks.id if model is AccountingBooks else model.books_id
        db.execute(
            delete(model).where(key == books_id), execution_options={"synchronize_session": False}
        )
    forbid_deletion(db)
    # Whatever the session still knows of the books is gone
    db.expire_all()


def _must_stay(db: Session, books_id: uuid.UUID, groups: Sequence[Group]) -> bool:
    """Tells whether books hold more than their setup, so nobody may delete them.

    :param db: Database session.
    :param books_id: The books.
    :param groups: Groups that share them.
    :return: Whether somebody has worked in them.
    """
    return (
        bool(db.scalar(select(_worked_in(books_id))))
        or _has_fees(db, books_id)
        or _has_history(db, groups)
    )


def _has_fees(db: Session, books_id: uuid.UUID) -> bool:
    """Tells whether the card index has fees, mandates or creditor data of a legal entity.

    :param db: Database session.
    :param books_id: Its books.
    :return: Whether there is any.
    """
    found: ColumnElement[bool] = false()
    for table in FEES:
        # The column, not ``books_id`` of a fee: only that one has an index
        key = getattr(table, "accounting_books_id", None)
        rows = exists().where((table.books_id if key is None else key) == books_id)
        if table is RegisterCreditor:
            # A row stays when its last entry is taken back, e.g. the texts of its form (#1429)
            rows = rows.where(
                or_(
                    RegisterCreditor.creditor_id != "",
                    RegisterCreditor.account_holder != "",
                    RegisterCreditor.iban_token != "",
                    RegisterCreditor.honorary_exempt,
                    RegisterCreditor.joining_form != {},
                )
            )
        found = found | rows
    return bool(db.scalar(select(found)))


def _has_history(db: Session, groups: Sequence[Group]) -> bool:
    """Tells whether the history of some groups names something of their books, e.g. a draft.

    Receipts do not count: those of proposed purchases get there by themselves, and an uploaded
    one keeps the books on its own (``_worked_in``).

    :param db: Database session.
    :param groups: Groups that share books; what they brought along stayed in the former ones.
    :return: Whether there is such an event.
    """
    from tutti.modules.leading import account_history_kinds

    kinds = set(account_history_kinds()[MODULE_KEY]) - {DOCUMENT_KIND}
    return bool(
        db.scalar(
            select(
                exists().where(
                    ObjectEvent.group_id.in_([group.id for group in groups]),
                    ObjectEvent.kind.in_(kinds),
                )
            )
        )
    )
