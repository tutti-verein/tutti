# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drafts of expense claims (#707): what a member has begun but not handed in.

An assistant cannot photograph a receipt, and at the till there is not always time for the whole
form. So a claim may start as a draft that misses anything, also the receipt. **Only the member sees
it**, the treasurer, exports and figures of the club do not know drafts at all, which is why they
are a table of their own. ``submit_draft`` makes a claim (``expenses.submit``) of it, never without
a receipt (decision of 22.12.2026). It keeps the id of the draft as ``client_id``, so an app that
sends it twice gets the same claim.

Bank data are never part of a draft: they are typed when it is handed in, or those kept for the
member count. A draft nobody touched for a year goes at night (``delete_old_drafts``).

The functions flush but never commit.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import any_day, check_days
from tutti.file_cleanup import delete_after_commit
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import AccountingExpenseClaim, AccountingExpenseDraft, User
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.setup import clean_amount, lock_books

# More than anybody needs; it bounds the list, which has no pages
MAX_DRAFTS = 50
DELETE_AFTER = timedelta(days=365)

Draft = AccountingExpenseDraft


@dataclass(frozen=True)
class DraftValues:
    """What is known so far; the names are those of ``AccountingExpenseDraft``."""

    amount: Decimal | None = None
    spent_on: date | None = None
    purpose: str = ""
    cost_center_id: uuid.UUID | None = None
    donate: bool = False


@dataclass(frozen=True)
class BankData:
    """Where the money goes, typed when the draft is handed in; see ``ClaimValues``."""

    iban: str = ""
    account_holder: str = ""
    remember: bool = False


def list_drafts(db: Session, account_id: uuid.UUID, user_id: uuid.UUID) -> Sequence[Draft]:
    """Lists the drafts of a member.

    :param db: Database session.
    :param account_id: The account.
    :param user_id: The member.
    :return: At most ``MAX_DRAFTS``, the last changed first.
    """
    return db.scalars(
        select(Draft)
        .where(Draft.account_id == account_id, Draft.user_id == user_id)
        .options(joinedload(Draft.cost_center))
        .order_by(Draft.updated_at.desc(), Draft.id)
    ).all()


def own_draft(db: Session, account_id: uuid.UUID, draft_id: uuid.UUID, user_id: uuid.UUID) -> Draft:
    """Loads a draft of a member.

    :param db: Database session.
    :param account_id: The account.
    :param draft_id: Its id.
    :param user_id: The member.
    :return: The draft, freshly read.
    :raises UnknownObjectError: For the draft of somebody else, as if it did not exist.
    """
    draft = db.scalar(
        select(Draft)
        .where(Draft.id == draft_id, Draft.account_id == account_id, Draft.user_id == user_id)
        .options(joinedload(Draft.cost_center))
        .execution_options(populate_existing=True)
    )
    if draft is None:
        raise UnknownObjectError
    return draft


def _lock_draft(
    db: Session, account_id: uuid.UUID, draft_id: uuid.UUID, member: User, version: int | None
) -> Draft:
    """Locks the books and loads a draft for a change.

    :param db: Database session.
    :param account_id: The account.
    :param draft_id: Its id.
    :param member: Whose draft it is.
    :param version: ``version`` the page showed, ``None`` for none.
    :return: The draft, freshly read.
    :raises UnknownObjectError: When the member has none with this id.
    :raises AccountingError: 409 when it was changed meanwhile.
    """
    lock_books(db, account_id)
    draft = own_draft(db, account_id, draft_id, member.id)
    if version is not None and version != draft.version:
        raise AccountingError(
            _("Der Entwurf hat sich inzwischen geändert. Bitte sieh ihn dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    return draft


def _write(db: Session, draft: Draft, values: DraftValues, member: User) -> None:
    """Checks what is there and writes it into a draft; missing values are fine.

    :param db: Database session with the books locked.
    :param draft: The draft, new or loaded.
    :param values: The values.
    :param member: Whose draft it is.
    :raises AccountingError: For a bad value; it names the field.
    """
    amount = values.amount
    if amount is not None:
        try:
            amount = clean_amount(amount)
        except AccountingError as error:
            raise AccountingError(str(error), field="amount") from error
    if values.spent_on is not None and values.spent_on > today():
        raise AccountingError(_("Das Datum liegt in der Zukunft."), field="spent_on")
    check_days(field_error, draft, spent_on=values.spent_on)
    purpose = expenses.clean_text(values.purpose, expenses.MAX_PURPOSE, "purpose")
    if values.cost_center_id != draft.cost_center_id:
        expenses.check_center(db, draft.account_id, values.cost_center_id, member)
    draft.amount, draft.spent_on, draft.purpose = amount, values.spent_on, purpose
    draft.cost_center_id, draft.donate = values.cost_center_id, values.donate


def _set_receipt(db: Session, settings: Settings, draft: Draft, upload: expenses.Upload) -> None:
    """Stores the receipt of a draft; a former one goes with the commit.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store and the quotas.
    :param draft: The draft.
    :param upload: The file.
    """
    expenses.keep_receipt(db, settings, draft, upload, (draft.spent_on or today()).year)


def create_draft(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    member: User,
    values: DraftValues,
    upload: expenses.Upload | None = None,
) -> Draft:
    """Keeps the beginning of a claim.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param member: Whose draft it is.
    :param values: What is known so far.
    :param upload: The receipt, if it is there already.
    :return: The draft, flushed.
    :raises AccountingError: For a bad value or file, 409 with ``MAX_DRAFTS`` drafts already.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    lock_books(db, account_id)
    count = db.scalar(
        select(func.count())
        .select_from(Draft)
        .where(Draft.account_id == account_id, Draft.user_id == member.id)
    )
    if (count or 0) >= MAX_DRAFTS:
        raise AccountingError(
            _("Du hast schon %(count)s Entwürfe. Reiche einen ein oder lösche einen.")
            % {"count": MAX_DRAFTS},
            409,
            api_code="limit_reached",
        )
    draft = Draft(account_id=account_id, user_id=member.id, version=1)
    _write(db, draft, values, member)
    if upload is not None:
        _set_receipt(db, settings, draft, upload)
    db.add(draft)
    db.flush()
    return draft


def change_draft(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    draft_id: uuid.UUID,
    member: User,
    values: DraftValues | None,
    *,
    upload: expenses.Upload | None = None,
    version: int | None = None,
) -> Draft:
    """Changes a draft.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param draft_id: Its id.
    :param member: Whose draft it is.
    :param values: All values, also the unchanged ones; ``None`` keeps them.
    :param upload: The receipt or another one, ``None`` keeps what is there.
    :param version: ``version`` the page showed.
    :return: The draft, flushed.
    :raises UnknownObjectError: When the member has none with this id.
    :raises AccountingError: For a bad value or file, 409 when it was changed meanwhile.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    draft = _lock_draft(db, account_id, draft_id, member, version)
    if values is not None:
        _write(db, draft, values, member)
    if upload is not None:
        _set_receipt(db, settings, draft, upload)
    draft.version += 1
    # Also when nothing differs: whoever saves it still needs it
    draft.updated_at = utc_now()
    db.flush()
    db.refresh(draft, ["cost_center"])
    return draft


def delete_draft(
    db: Session, settings: Settings, account_id: uuid.UUID, draft_id: uuid.UUID, member: User
) -> None:
    """Deletes a draft with its receipt.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param draft_id: Its id.
    :param member: Whose draft it is.
    :raises UnknownObjectError: When the member has none with this id.
    """
    draft = _lock_draft(db, account_id, draft_id, member, None)
    if draft.storage_key:
        delete_after_commit(db, file_store(settings), [draft.storage_key])
    db.delete(draft)
    db.flush()


def missing(draft: Draft) -> list[str]:
    """Tells what a draft still needs before it can be handed in.

    :param draft: The draft.
    :return: Names of the fields, ``receipt`` for the file; empty when all is there.
    """
    there = {
        "receipt": draft.storage_key,
        "amount": draft.amount is not None,
        "spent_on": draft.spent_on is not None,
        "purpose": draft.purpose,
    }
    return [name for name, value in there.items() if not value]


def handed_in(
    db: Session, account_id: uuid.UUID, draft_id: uuid.UUID, member: User
) -> AccountingExpenseClaim | None:
    """Looks for the claim a draft became, when it is handed in a second time.

    :param db: Database session.
    :param account_id: The account.
    :param draft_id: Id of the draft.
    :param member: Whose draft it was.
    :return: The claim, ``None`` while there is none.
    """
    claim = AccountingExpenseClaim
    return db.scalar(
        select(claim).where(
            claim.account_id == account_id,
            claim.client_id == draft_id,
            claim.user_id == member.id,
        )
    )


def submit_draft(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    draft_id: uuid.UUID,
    member: User,
    bank: BankData,
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Makes a claim of a draft; its receipt moves along and the draft goes.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param draft_id: Its id.
    :param member: Whose draft it is.
    :param bank: Bank data; without an IBAN the one kept for the member counts.
    :param version: ``version`` the page showed.
    :return: The claim, flushed; that of the first time when the draft was handed in already.
    :raises UnknownObjectError: When the member has neither draft nor claim with this id.
    :raises AccountingError: When something is missing, first of all the receipt, or wrong, 409
        when it was changed meanwhile.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    """
    lock_books(db, account_id)
    before = handed_in(db, account_id, draft_id, member)
    if before is not None:
        return before
    draft = _lock_draft(db, account_id, draft_id, member, version)
    if not draft.storage_key:
        raise AccountingError(
            _("Zum Einreichen fehlt noch der Beleg. Lade ihn hoch, der Entwurf bleibt solange."),
            field="receipt",
        )
    if draft.amount is None:
        raise AccountingError(_("Bitte gib den Betrag ein."), field="amount")
    if draft.spent_on is None:
        raise AccountingError(_("Bitte gib das Datum des Belegs ein."), field="spent_on")
    # The draft holds the day already, nobody enters it here
    with any_day():
        claim = expenses.submit(
            db,
            settings,
            account_id,
            member,
            expenses.ClaimValues(
                amount=draft.amount,
                spent_on=draft.spent_on,
                purpose=draft.purpose,
                cost_center_id=draft.cost_center_id,
                iban=bank.iban,
                account_holder=bank.account_holder,
                donate=draft.donate,
                remember=bank.remember,
            ),
            expenses.KeptFile(draft.storage_key, draft.filename, draft.content_type, draft.size),
            member,
            draft.id,
        )
    # Its file belongs to the claim now
    db.delete(draft)
    db.flush()
    return claim


def delete_old_drafts(db: Session, settings: Settings) -> int:
    """Deletes drafts nobody has touched for a year; part of the nightly work.

    :param db: Database session, committed after every club so its books are free again.
    :param settings: Settings naming the file store.
    :return: How many went.
    """
    is_old, gone = Draft.updated_at < utc_now() - DELETE_AFTER, 0
    for account_id in db.scalars(select(Draft.account_id).where(is_old).distinct()).all():
        # First the books, then the drafts, as everywhere else
        lock_books(db, account_id)
        old = db.scalars(select(Draft).where(Draft.account_id == account_id, is_old)).all()
        delete_after_commit(
            db, file_store(settings), [row.storage_key for row in old if row.storage_key]
        )
        for row in old:
            db.delete(row)
        db.commit()
        gone += len(old)
    return gone
