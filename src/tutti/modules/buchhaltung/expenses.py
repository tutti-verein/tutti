# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expense claims (#699): members hand in what they paid for the club, the treasurer decides.

A claim goes submitted → approved → handed over (in a payment file) → reimbursed; a question sends
it back to the member, from an amount set in the setup on a second person approves it as well, and
who does without the money ends with a donation instead (#700). Paying is in
``expense_payments.py``, the connection to the books in ``expense_state.py``.

Every function takes the account the books belong to or their leading group, the routes have checked
the rights: members only reach their own claims (``own_claim``). **Bank data** are stored encrypted;
history, logs and messages never contain them. They are forgotten when a claim is rejected or
donated and some time after it was reimbursed (``forget_bank_data``).

The functions flush but never commit.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import BinaryIO

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from tutti import data_crypto
from tutti.access import may_in_group
from tutti.clock import to_local, today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    AccountingCostCenter,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingLedgerAccount,
    AccountingPayoutDetails,
    AccountingProposal,
    AccountingSettings,
    CostCenterKind,
    ExpenseStatus,
    Group,
    LedgerKind,
    Membership,
    PlanningProject,
    QuotaMetric,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.donors import hold_member
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.expense_state import (
    EXPENSE_KIND,
    TO_PAY,
    finish,
    group_of_books,
    record,
)
from tutti.modules.buchhaltung.setup import clean_amount, lock_books, settings_of
from tutti.modules.organisation.access import READ as ORGANISATION_READ
from tutti.purchase import PurchaseError, store_receipt
from tutti.quotas.usage import ensure_room
from tutti.storage import accounting_document_key, accounting_document_prefix

MAX_PURPOSE = 200
MAX_HOLDER = 70
MAX_TEXT = 500
# A receipt older than this gets a hint, it is never refused (decision of 22.12.2026)
OLD_AFTER_MONTHS = 3
# Bank data of a reimbursed claim, long enough for a transfer that comes back
FORGET_AFTER = timedelta(days=90)
PAGE_SIZE = 50

Status = ExpenseStatus
# The member may still change or delete it
OPEN = (Status.SUBMITTED, Status.QUESTION)
# Somebody of the club has to do something
WAITING = (Status.SUBMITTED, Status.SECOND_APPROVAL)
DONE = (Status.REIMBURSED, Status.REJECTED, Status.DONATED)
# What the list of the treasurer can show, by the key of its tab
TABS: dict[str, tuple[ExpenseStatus, ...]] = {
    "open": (Status.SUBMITTED, Status.QUESTION, Status.SECOND_APPROVAL),
    "pay": TO_PAY,
    "done": DONE,
    "all": tuple(Status),
}

# Mails that wait for the member (``expense_mail.py``)
NOTICE_QUESTION, NOTICE_REJECTED = "question", "rejected"


@dataclass(frozen=True)
class ClaimValues:
    """What is entered for a claim; the names are those of ``AccountingExpenseClaim``.

    :param iban: IBAN as typed; empty keeps the stored one when a claim is changed.
    :param remember: Whether to suggest IBAN and account holder next time.
    """

    amount: Decimal
    spent_on: date
    purpose: str
    cost_center_id: uuid.UUID | None = None
    iban: str = ""
    account_holder: str = ""
    donate: bool = False
    remember: bool = False


@dataclass(frozen=True)
class Upload:
    """A receipt as it was sent."""

    stream: BinaryIO
    filename: str | None


@dataclass(frozen=True)
class KeptFile:
    """A receipt that is in the file store already, of a draft (``expense_drafts.py``)."""

    storage_key: str
    filename: str
    content_type: str
    size: int


# ---- checks --------------------------------------------------------------------------------


def clean_text(value: str, limit: int, field: str, missing: str = "") -> str:
    """Checks a text.

    :param value: Text as entered.
    :param limit: Longest text.
    :param field: Name of the form field.
    :param missing: Message when it is empty; without one it may be.
    :return: The text without blanks around it.
    :raises AccountingError: When it is missing or too long.
    """
    value = value.strip()
    if not value and missing:
        raise AccountingError(missing, field=field)
    if len(value) > limit:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit}, field=field
        )
    return value


def is_old(claim: AccountingExpenseClaim) -> bool:
    """Tells whether the receipt was already old when it was handed in.

    :param claim: The claim.
    :return: Whether it was older than ``OLD_AFTER_MONTHS``.
    """
    created = to_local(claim.created_at).date()
    months = created.year * 12 + created.month - 1 - OLD_AFTER_MONTHS
    return (claim.spent_on.year * 12 + claim.spent_on.month - 1, claim.spent_on.day) < (
        months,
        created.day,
    )


def _check(values: ClaimValues, claim: AccountingExpenseClaim | None = None) -> ClaimValues:
    """Checks what does not depend on the club.

    :param values: The values as entered.
    :param claim: The claim being changed, ``None`` for a new one.
    :return: The cleaned values.
    :raises AccountingError: For a bad value; it names the field.
    """
    try:
        amount = clean_amount(values.amount)
    except AccountingError as error:
        raise AccountingError(str(error), field="amount") from error
    if values.spent_on > today():
        raise AccountingError(_("Das Datum liegt in der Zukunft."), field="spent_on")
    check_days(field_error, claim, spent_on=values.spent_on)
    purpose = clean_text(
        values.purpose,
        MAX_PURPOSE,
        "purpose",
        _("Bitte gib an, wofür du das Geld ausgegeben hast."),
    )
    iban = "" if values.donate else normalize_iban(values.iban)
    if iban and not valid_iban(iban):
        raise AccountingError(_("Die IBAN ist ungültig. Bitte prüfe sie."), field="iban")
    holder = "" if values.donate else values.account_holder
    return ClaimValues(
        amount=amount,
        spent_on=values.spent_on,
        purpose=purpose,
        cost_center_id=values.cost_center_id,
        iban=iban,
        account_holder=clean_text(holder, MAX_HOLDER, "account_holder"),
        donate=values.donate,
        remember=values.remember,
    )


# ---- choices -------------------------------------------------------------------------------


def center_choices(
    db: Session, account_id: uuid.UUID, member: User | None
) -> list[AccountingCostCenter]:
    """Lists the cost centers a claim can be for.

    :param db: Database session.
    :param account_id: The account.
    :param member: The member who chooses, ``None`` for somebody who keeps the books.
    :return: Cost centers in use; for a member those of the groups and of the projects they may
        see, the names of the others are none of their business.
    """
    centers = [row.center for row in list_cost_centers(db, account_id) if not row.center.archived]
    return centers if member is None else _visible_centers(db, member, centers)


def hidden_centers(
    db: Session,
    member: User,
    claims: Collection[AccountingExpenseClaim | AccountingExpenseDraft],
) -> set[uuid.UUID]:
    """Finds cost centers of own claims the member may not know: the treasurer chose them.

    :param db: Database session.
    :param member: Whose claims they are.
    :param claims: The claims or drafts, with their cost centers.
    :return: Ids of the cost centers whose name stays hidden.
    """
    centers = {row.cost_center.id: row.cost_center for row in claims if row.cost_center}
    if not centers:
        return set()
    return set(centers) - {row.id for row in _visible_centers(db, member, list(centers.values()))}


def _visible_centers(
    db: Session, member: User, centers: Sequence[AccountingCostCenter]
) -> list[AccountingCostCenter]:
    """Keeps the groups and the projects a member may see.

    :param db: Database session.
    :param member: The member.
    :param centers: Cost centers of the club.
    :return: Those they may know by name.
    """
    owners = {
        project.id: project.group_id
        for project in db.scalars(
            select(PlanningProject).where(
                PlanningProject.id.in_(
                    [row.planning_project_id for row in centers if row.planning_project_id]
                )
            )
        )
    }
    readable = {
        group.id
        for group in db.scalars(select(Group).where(Group.id.in_(set(owners.values()))))
        if may_in_group(db, member, group, ORGANISATION_READ)
    }
    return [
        row
        for row in centers
        if row.kind == CostCenterKind.GROUP or owners.get(row.planning_project_id) in readable
    ]


def check_center(
    db: Session, account_id: uuid.UUID, center_id: uuid.UUID | None, member: User | None
) -> None:
    """Checks the cost center of a claim.

    :param db: Database session.
    :param account_id: The account.
    :param center_id: Its id, ``None`` leaves it to the treasurer.
    :param member: As in ``center_choices``.
    :raises AccountingError: When it cannot be chosen.
    """
    if center_id is not None and center_id not in {
        row.id for row in center_choices(db, account_id, member)
    }:
        raise AccountingError(
            _("Bitte wähle eine Gruppe oder ein Projekt aus der Liste."), field="cost_center_id"
        )


def members(db: Session, account_id: uuid.UUID) -> Sequence[User]:
    """Lists who a claim can be entered for: the members of all groups of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Users by name.
    """
    inside = (
        select(Membership.user_id)
        .join(Group, Group.id == Membership.group_id)
        .where(Group.account_id == account_id)
    )
    return db.scalars(
        select(User).where(User.id.in_(inside)).order_by(User.display_name, User.id)
    ).all()


def find_member(db: Session, account_id: uuid.UUID, user_id: uuid.UUID) -> User:
    """Finds the member a claim is entered for.

    :param db: Database session.
    :param account_id: The account.
    :param user_id: Their id.
    :return: The user.
    :raises AccountingError: When they are in no group of the club.
    """
    member = next((row for row in members(db, account_id) if row.id == user_id), None)
    if member is None:
        raise AccountingError(_("Bitte wähle ein Mitglied aus der Liste."), field="user_id")
    return member


# ---- bank data -----------------------------------------------------------------------------


def payout_details(
    db: Session, account_id: uuid.UUID, user_id: uuid.UUID
) -> AccountingPayoutDetails | None:
    """Reads the bank data a member keeps for the next claim.

    :param db: Database session.
    :param account_id: The account.
    :param user_id: The member.
    :return: The data, ``None`` for none.
    """
    return db.get(AccountingPayoutDetails, (account_id, user_id), populate_existing=True)


def forget_payout_details(db: Session, account_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Deletes the bank data a member keeps for the next claim; the claims keep theirs.

    :param db: Database session.
    :param account_id: The account.
    :param user_id: The member.
    """
    row = payout_details(db, account_id, user_id)
    if row is not None:
        db.delete(row)
        db.flush()


def _set_bank_data(
    db: Session, settings: Settings, claim: AccountingExpenseClaim, values: ClaimValues
) -> None:
    """Writes the bank data of a claim and remembers them on request.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param claim: The claim, new or loaded.
    :param values: The checked values. Without an IBAN the claim keeps its own, a new one gets the
        remembered one.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    """
    if values.donate:
        claim.iban_token, claim.iban_hint, claim.account_holder = "", "", ""
        return
    kept = payout_details(db, claim.account_id, claim.user_id) if claim.user_id else None
    holder = values.account_holder
    if values.iban:
        claim.iban_token = data_crypto.encrypt(settings, values.iban)
        claim.iban_hint = iban_hint(values.iban)
    elif not claim.iban_token and kept is not None:
        claim.iban_token = data_crypto.renew(settings, kept.iban_token)
        claim.iban_hint = kept.iban_hint
        # The account may belong to somebody else, a parent for example
        holder = holder or kept.account_holder
    claim.account_holder = holder or claim.member_name[:MAX_HOLDER]
    if not values.remember or not claim.iban_token or claim.user_id is None:
        return
    if kept is None:
        kept = AccountingPayoutDetails(account_id=claim.account_id, user_id=claim.user_id)
        db.add(kept)
    kept.iban_token = data_crypto.renew(settings, claim.iban_token)
    kept.iban_hint = claim.iban_hint
    kept.account_holder = claim.account_holder


def iban_of(settings: Settings, claim: AccountingExpenseClaim) -> str:
    """Reads the full IBAN of a claim, only for who pays and who handed it in.

    :param settings: Settings of the app with the key for the bank data.
    :param claim: The claim.
    :return: The IBAN without spaces, empty when there is none or no key fits.
    """
    if not claim.iban_token:
        return ""
    try:
        return data_crypto.decrypt(settings, claim.iban_token)
    except data_crypto.DataLockedError:
        return ""


def forget_bank_data(db: Session) -> int:
    """Deletes the IBAN of claims that were settled some time ago; part of the nightly work.

    :param db: Database session, the caller commits.
    :return: How many claims lost theirs.
    """
    claim = AccountingExpenseClaim
    result = db.execute(
        # The app does not keep the IBAN offline, so the change needs no new number
        update(claim)
        .where(
            claim.iban_token != "",
            claim.status.in_(DONE),
            claim.done_at < utc_now() - FORGET_AFTER,
        )
        .values(iban_token="")
    )
    return result.rowcount  # type: ignore[attr-defined]


# ---- find and list -------------------------------------------------------------------------

_LOADED = (
    joinedload(AccountingExpenseClaim.cost_center),
    joinedload(AccountingExpenseClaim.ledger_account),
    joinedload(AccountingExpenseClaim.user),
    joinedload(AccountingExpenseClaim.created_by),
    joinedload(AccountingExpenseClaim.approved_by),
    joinedload(AccountingExpenseClaim.second_approved_by),
    joinedload(AccountingExpenseClaim.payment),
)


@dataclass(frozen=True)
class ClaimRow:
    """A claim with what became of it in the books.

    :param claim: The claim.
    :param entry: Its entry, also a draft.
    :param proposal_id: Its open proposal, to book it by hand.
    """

    claim: AccountingExpenseClaim
    entry: AccountingEntry | None = None
    proposal_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ClaimPage:
    """One page of claims.

    :param rows: The claims.
    :param total: Number of matching claims.
    :param amount: What all matching ones add up to.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[ClaimRow]
    total: int
    amount: Decimal
    page: int
    pages: int


def with_entries(db: Session, claims: Sequence[AccountingExpenseClaim]) -> list[ClaimRow]:
    """Adds the entries to claims with one query.

    :param db: Database session.
    :param claims: The claims.
    :return: Rows in the same order.
    """
    proposal = AccountingProposal
    found = {
        source_id: (proposal_id, entry)
        for source_id, proposal_id, entry in db.execute(
            select(proposal.source_id, proposal.id, AccountingEntry)
            .outerjoin(AccountingEntry, AccountingEntry.id == proposal.entry_id)
            .where(
                proposal.source_kind == EXPENSE_KIND,
                proposal.source_id.in_([claim.id for claim in claims]),
            )
            .options(joinedload(AccountingEntry.fiscal_year))
        ).tuples()
    }
    rows = []
    for claim in claims:
        proposal_id, entry = found.get(claim.id, (None, None))
        paid = claim.status == Status.REIMBURSED
        rows.append(ClaimRow(claim, entry if paid else None, proposal_id if not paid else None))
    return rows


def _matching(text: str) -> ColumnElement[bool]:
    """Builds the search of the list.

    :param text: What was typed: part of purpose or name, or a number.
    :return: Condition on ``AccountingExpenseClaim``.
    """
    claim = AccountingExpenseClaim
    digits = text.upper().removeprefix("AL-").lstrip("0")
    found = [
        claim.purpose.icontains(text, autoescape=True),
        claim.member_name.icontains(text, autoescape=True),
    ]
    if digits.isascii() and digits.isdigit() and len(digits) < 9:
        found.append(claim.number == int(digits))
    return or_(*found)


def list_claims(
    db: Session,
    account_id: uuid.UUID,
    *,
    states: Collection[ExpenseStatus] | None = None,
    user_id: uuid.UUID | None = None,
    text: str = "",
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> ClaimPage:
    """Lists claims.

    :param db: Database session.
    :param account_id: The account.
    :param states: Only claims in one of these states.
    :param user_id: Only those of this member.
    :param text: Part of purpose or name, or a number.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Claims per page.
    :return: The page, the newest claims first, those that wait for something the other way round.
    """
    claim = AccountingExpenseClaim
    conditions = [claim.account_id == account_id]
    if states is not None:
        conditions.append(claim.status.in_(states))
    if user_id is not None:
        conditions.append(claim.user_id == user_id)
    if text := text.strip():
        conditions.append(_matching(text))
    total, amount = db.execute(
        select(func.count(), func.coalesce(func.sum(claim.amount), Decimal("0.00")))
        .select_from(claim)
        .where(*conditions)
    ).one()
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    waiting = states is not None and user_id is None and not set(states) & set(DONE)
    rows = db.scalars(
        select(claim)
        .where(*conditions)
        .options(*_LOADED)
        .order_by(claim.number if waiting else claim.number.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ClaimPage(with_entries(db, rows), total, Decimal(amount), page, pages)


def count_by_status(db: Session, account_id: uuid.UUID) -> dict[ExpenseStatus, int]:
    """Counts the claims of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Their number by state, a missing one means none.
    """
    claim = AccountingExpenseClaim
    return dict(
        db.execute(
            select(claim.status, func.count())
            .where(claim.account_id == account_id)
            .group_by(claim.status)
        )
        .tuples()
        .all()
    )


def find_claim(
    db: Session,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    states: Collection[ExpenseStatus] | None = None,
) -> ClaimRow:
    """Loads a claim of the club.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param states: States the caller may see, ``None`` for all.
    :return: The claim.
    :raises UnknownObjectError: When the club has none with this id or it is in another state.
    """
    claim = db.scalar(
        select(AccountingExpenseClaim)
        .where(
            AccountingExpenseClaim.id == claim_id, AccountingExpenseClaim.account_id == account_id
        )
        .options(*_LOADED)
        .execution_options(populate_existing=True)
    )
    if claim is None or (states is not None and claim.status not in states):
        raise UnknownObjectError
    return with_entries(db, [claim])[0]


def own_claim(
    db: Session, account_id: uuid.UUID, claim_id: uuid.UUID, user_id: uuid.UUID
) -> ClaimRow:
    """Loads a claim of a member.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param user_id: The member.
    :return: The claim.
    :raises UnknownObjectError: For the claim of somebody else, as if it did not exist.
    """
    row = find_claim(db, account_id, claim_id)
    if row.claim.user_id != user_id:
        raise UnknownObjectError
    return row


def lock_claim(
    db: Session,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    states: Collection[ExpenseStatus],
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Locks the books and loads a claim for a change.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param states: States the change is possible in.
    :param version: Change number the page showed.
    :return: The claim, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is in another state or was changed meanwhile.
    """
    lock_books(db, account_id)
    claim = db.scalar(
        select(AccountingExpenseClaim)
        .where(
            AccountingExpenseClaim.id == claim_id, AccountingExpenseClaim.account_id == account_id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if claim is None:
        raise UnknownObjectError
    if claim.status not in states or (version is not None and version != claim.change_seq):
        raise AccountingError(
            _("Die Auslage hat sich inzwischen geändert. Bitte sieh sie dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    return claim


# ---- hand in, change, delete ---------------------------------------------------------------


def keep_receipt(
    db: Session,
    settings: Settings,
    claim: AccountingExpenseClaim | AccountingExpenseDraft,
    upload: Upload | KeptFile,
    year: int,
) -> None:
    """Stores the receipt of a claim or draft; a former one goes with the commit.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store and the quotas.
    :param claim: The claim or draft.
    :param upload: The file; one that is kept already is only taken over.
    :param year: Year it is filed under.
    :raises QuotaExceededError: When the storage of the account is full.
    :raises AccountingError: When it is empty, too large or no PDF, JPEG or PNG.
    """
    if isinstance(upload, KeptFile):
        claim.storage_key, claim.size = upload.storage_key, upload.size
        claim.filename, claim.content_type = upload.filename, upload.content_type
        return
    ensure_room(db, settings, claim.account_id, QuotaMetric.STORAGE)
    account_id = claim.account_id
    try:
        stored = store_receipt(
            upload.stream, upload.filename, settings, accounting_document_prefix(account_id, year)
        )
    except PurchaseError as error:
        raise AccountingError(str(error), field="receipt") from error
    key = accounting_document_key(account_id, year, stored.stored_name)
    delete_after_rollback(db, file_store(settings), [key])
    if claim.storage_key:
        delete_after_commit(db, file_store(settings), [claim.storage_key])
    claim.storage_key, claim.size = key, stored.size_bytes
    claim.filename, claim.content_type = stored.filename, stored.content_type


class ClientIdTakenError(AccountingError):
    """The ``client_id`` of a new claim names one of somebody else."""

    api_code = "client_id_taken"


def sent_before(
    db: Session, account_id: uuid.UUID, member: User, client_id: uuid.UUID | None
) -> AccountingExpenseClaim | None:
    """Looks for a claim an app has sent already but got no answer for (#706).

    Locks the books until the transaction ends, so two requests cannot both hand it in.

    :param db: Database session.
    :param account_id: The account.
    :param member: The member asking.
    :param client_id: Id the app chose, ``None`` for a request without one.
    :return: The claim handed in the first time.
    :raises ClientIdTakenError: When it is of somebody else.
    """
    if client_id is None:
        return None
    lock_books(db, account_id)
    claim = db.scalar(
        select(AccountingExpenseClaim).where(
            AccountingExpenseClaim.account_id == account_id,
            AccountingExpenseClaim.client_id == client_id,
        )
    )
    if claim is not None and claim.user_id != member.id:
        raise ClientIdTakenError(_("Diese Kennung gehört schon zu einer anderen Auslage."), 409)
    return claim


def _next_number(db: Session, account_id: uuid.UUID) -> int:
    """Takes the next number of a claim; that of a deleted one is never given again.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :return: The number.
    """
    books = settings_of(db, account_id)
    db.refresh(books, ["last_claim_number"])
    # Books from an older export bring claims but no counter
    highest = db.scalar(
        select(func.max(AccountingExpenseClaim.number)).where(
            AccountingExpenseClaim.account_id == account_id
        )
    )
    books.last_claim_number = max(books.last_claim_number, highest or 0) + 1
    return books.last_claim_number


def submit(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    member: User,
    values: ClaimValues,
    upload: Upload | KeptFile,
    by: User,
    client_id: uuid.UUID | None = None,
) -> AccountingExpenseClaim:
    """Hands in a claim.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param member: Who gets the money.
    :param values: What was entered.
    :param upload: The receipt.
    :param by: Who enters it: the member, or the treasurer for them.
    :param client_id: Id an app chose, checked with ``sent_before``.
    :return: The claim, flushed.
    :raises AccountingError: For a bad value, a bad file or a member of another club.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    values, own = _check(values), member.id == by.id
    lock_books(db, account_id)
    if not own:
        find_member(db, account_id, member.id)
    check_center(db, account_id, values.cost_center_id, member if own else None)
    claim = AccountingExpenseClaim(
        account_id=account_id,
        client_id=client_id,
        number=_next_number(db, account_id),
        user_id=member.id,
        member_name=member.display_name[:200],
        status=Status.SUBMITTED,
        amount=values.amount,
        spent_on=values.spent_on,
        purpose=values.purpose,
        cost_center_id=values.cost_center_id,
        donate=values.donate,
        iban_token="",
        created_by_id=by.id,
    )
    keep_receipt(db, settings, claim, upload, claim.spent_on.year)
    _set_bank_data(db, settings, claim, values)
    if not own:
        # Whoever enters it knows of it already
        claim.told_at = utc_now()
    db.add(claim)
    db.flush()
    record(db, claim, "created", {"amount": claim.amount, "for": "" if own else claim.member_name})
    db.flush()
    return claim


def _shown(claim: AccountingExpenseClaim) -> dict[str, object]:
    """Reads what the history compares; never bank data.

    :param claim: The claim.
    :return: Values by name.
    """
    return {
        "amount": claim.amount,
        "spent_on": claim.spent_on,
        "purpose": claim.purpose,
        "cost_center": claim.cost_center.name if claim.cost_center else None,
        "donate": claim.donate,
        "filename": claim.filename,
    }


def _record_changes(
    db: Session,
    claim: AccountingExpenseClaim,
    before: dict[str, object],
    *,
    bank_data: bool = False,
) -> None:
    """Writes what a change did into the history.

    :param db: Database session, the claim is flushed.
    :param claim: The claim.
    :param before: ``_shown`` before the change.
    :param bank_data: Whether IBAN or account holder changed; only that is said, not the value.
    """
    db.refresh(claim, ["cost_center"])
    after = _shown(claim)
    changes = {name: [before[name], after[name]] for name in after if before[name] != after[name]}
    if changes or bank_data:
        record(db, claim, "updated", {"changes": changes, "bank_data": bank_data})
        db.flush()


def change(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    values: ClaimValues,
    *,
    member: User | None,
    upload: Upload | None = None,
    answer: str = "",
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Changes a claim nobody has approved yet; the member answers a question that way.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param claim_id: Its id.
    :param values: All values, also the unchanged ones; without an IBAN the stored one stays.
    :param member: The member whose claim it is, ``None`` when the treasurer changes it.
    :param upload: Another receipt.
    :param answer: Answer to the question; needed from the member while there is one.
    :param version: Change number the page showed.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id or it is not the member's.
    :raises AccountingError: For a bad value or when it is approved or was changed meanwhile.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    if member is not None:
        own_claim(db, account_id, claim_id, member.id)
    claim = lock_claim(db, account_id, claim_id, OPEN, version)
    values = _check(values, claim)
    if values.cost_center_id != claim.cost_center_id:
        check_center(db, account_id, values.cost_center_id, member)
    before, bank_before = _shown(claim), (claim.iban_token, claim.account_holder)
    answers = member is not None and claim.status == Status.QUESTION
    if answers:
        claim.answer = clean_text(answer, MAX_TEXT, "answer", _("Bitte beantworte die Rückfrage."))
        # The treasurer hears of it again
        claim.status, claim.told_at, claim.notice = Status.SUBMITTED, None, ""
    claim.amount, claim.spent_on, claim.purpose = values.amount, values.spent_on, values.purpose
    claim.cost_center_id, claim.donate = values.cost_center_id, values.donate
    if upload is not None:
        keep_receipt(db, settings, claim, upload, claim.spent_on.year)
    _set_bank_data(db, settings, claim, values)
    changed = (claim.iban_token, claim.account_holder) != bank_before
    db.flush()
    _record_changes(db, claim, before, bank_data=changed)
    if answers:
        record(db, claim, "answered", {"answer": claim.answer})
        db.flush()
    return claim


def values_of(claim: AccountingExpenseClaim) -> ClaimValues:
    """Reads the values of a claim, to change only some of them.

    :param claim: The claim.
    :return: Its values; the IBAN stays empty, which keeps the stored one.
    """
    return ClaimValues(
        amount=claim.amount,
        spent_on=claim.spent_on,
        purpose=claim.purpose,
        cost_center_id=claim.cost_center_id,
        account_holder=claim.account_holder,
        donate=claim.donate,
    )


def replace_receipt(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    upload: Upload,
    member: User | None,
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Gives a claim nobody has approved yet another receipt, for the API.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param claim_id: Its id.
    :param upload: The file.
    :param member: The member whose claim it is, ``None`` when the treasurer changes it.
    :param version: Change number the app has seen.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id or it is not the member's.
    :raises AccountingError: For a bad file or when it is approved or was changed meanwhile.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    if member is not None:
        own_claim(db, account_id, claim_id, member.id)
    claim = lock_claim(db, account_id, claim_id, OPEN, version)
    before = _shown(claim)
    keep_receipt(db, settings, claim, upload, claim.spent_on.year)
    db.flush()
    _record_changes(db, claim, before)
    return claim


def delete_claim(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    member: User,
) -> None:
    """Deletes a claim the club does not need: not approved yet, or rejected.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param claim_id: Its id.
    :param member: The member whose claim it is.
    :raises UnknownObjectError: When it is not theirs.
    :raises AccountingError: When it was approved meanwhile.
    """
    own_claim(db, account_id, claim_id, member.id)
    claim = lock_claim(db, account_id, claim_id, (*OPEN, Status.REJECTED))
    record(db, claim, "deleted", {"amount": claim.amount})
    delete_after_commit(db, file_store(settings), [claim.storage_key])
    db.delete(claim)
    db.flush()


# ---- decide --------------------------------------------------------------------------------


def ask(
    db: Session, account_id: uuid.UUID, claim_id: uuid.UUID, question: str, version: int | None
) -> AccountingExpenseClaim:
    """Sends a claim back to the member with a question.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param question: What the treasurer wants to know.
    :param version: Change number the page showed.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: Without a question or when it is decided already.
    """
    question = clean_text(question, MAX_TEXT, "question", _("Bitte gib deine Frage ein."))
    claim = lock_claim(db, account_id, claim_id, OPEN, version)
    claim.status, claim.question, claim.answer = Status.QUESTION, question, ""
    claim.notice, claim.notice_tries = NOTICE_QUESTION, 0
    db.flush()
    record(db, claim, "asked", {"question": question})
    db.flush()
    return claim


def second_approval_from(db: Session, account_id: uuid.UUID) -> Decimal | None:
    """Reads the amount from which a second person has to approve.

    :param db: Database session.
    :param account_id: The account.
    :return: The amount, ``None`` while one approval is enough.
    """
    return db.scalar(
        select(AccountingSettings.second_approval_from).where(
            AccountingSettings.account_id == account_id
        )
    )


def _check_ledger(
    db: Session, account_id: uuid.UUID, ledger_id: uuid.UUID | None
) -> AccountingLedgerAccount:
    """Checks what a claim is booked on.

    :param db: Database session.
    :param account_id: The account.
    :param ledger_id: Ledger account.
    :return: The ledger account.
    :raises AccountingError: When it is none for what the club buys.
    """
    ledger = db.get(AccountingLedgerAccount, ledger_id) if ledger_id else None
    if (
        ledger is None
        or ledger.account_id != account_id
        or ledger.archived
        or ledger.kind not in (LedgerKind.EXPENSE, LedgerKind.ASSET)
    ):
        raise AccountingError(
            _("Bitte wähle, auf welches Sachkonto die Auslage gebucht wird."),
            field="ledger_account_id",
        )
    return ledger


def _check_donor(claim: AccountingExpenseClaim) -> None:
    """Refuses to approve a donation nobody can be named for.

    :param claim: The claim.
    :raises AccountingError: When the member does without the money and their user is deleted.
    """
    if claim.donate and claim.user_id is None:
        raise AccountingError(
            _(
                "Zu %(name)s gibt es kein Benutzerkonto, deshalb entsteht aus dem Verzicht keine "
                "Spende. Lehne die Auslage ab und trage die Spende von Hand ein."
            )
            % {"name": claim.member_name},
            409,
        )


def _approved(db: Session, claim: AccountingExpenseClaim, user: User) -> None:
    """Puts a claim with all approvals into the state that follows.

    :param db: Database session with the member (``donors.hold_member``) and the books locked.
    :param claim: The claim; one whose member does without the money becomes a donation (#700).
    :param user: Who approved it last.
    """
    if claim.donate:
        # Imported here because the donations read the claims
        from tutti.modules.buchhaltung.donations import donate_claim

        finish(claim, Status.DONATED)
        group_id = group_of_books(db, claim.account_id)
        group = db.get(Group, group_id) if group_id else None
        if group is not None:
            donate_claim(db, group, claim, user)
    else:
        claim.status = Status.APPROVED


def approve(
    db: Session,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    ledger_account_id: uuid.UUID | None,
    cost_center_id: uuid.UUID | None,
    user: User,
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Approves a claim; its proposal for an entry follows with the commit.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param ledger_account_id: What it is booked on.
    :param cost_center_id: What it is for, the member may have chosen something else.
    :param user: Who approves it.
    :param version: Change number the page showed.
    :return: The claim, flushed; from the amount of the setup on it waits for a second person.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad ledger account or cost center, when it is decided already or
        when it is donated and the user of the member is deleted.
    """
    hold_member(db, account_id, claim_id)
    claim = lock_claim(db, account_id, claim_id, OPEN, version)
    _check_donor(claim)
    ledger = _check_ledger(db, account_id, ledger_account_id)
    if cost_center_id != claim.cost_center_id:
        check_center(db, account_id, cost_center_id, None)
    before = _shown(claim)
    claim.ledger_account_id, claim.cost_center_id = ledger.id, cost_center_id
    claim.approved_at, claim.approved_by_id = utc_now(), user.id
    claim.notice = ""
    limit = second_approval_from(db, account_id)
    if limit is not None and claim.amount >= limit:
        claim.status, claim.told_at = Status.SECOND_APPROVAL, None
    else:
        _approved(db, claim, user)
    db.flush()
    _record_changes(db, claim, before)
    record(db, claim, "approved", {"amount": claim.amount, "ledger": ledger.name})
    db.flush()
    return claim


def may_approve_second(claim: AccountingExpenseClaim, user: User) -> bool:
    """Tells whether somebody can be the second person.

    :param claim: A claim that waits for one.
    :param user: The user.
    :return: ``False`` for who approved it first and for who gets the money.
    """
    return user.id not in (claim.approved_by_id, claim.user_id)


def approve_second(
    db: Session,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    user: User,
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Approves a claim as the second person.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param user: Who approves it.
    :param version: Change number the page showed.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it does not wait for one, the user approved it first or gets the
        money, or it is donated and the user of the member is deleted.
    """
    hold_member(db, account_id, claim_id)
    claim = lock_claim(db, account_id, claim_id, (Status.SECOND_APPROVAL,), version)
    if not may_approve_second(claim, user):
        raise AccountingError(
            _(
                "Die zweite Freigabe gibt jemand anderes: nicht wer zuerst freigegeben hat und "
                "nicht wer das Geld bekommt."
            ),
            409,
        )
    _check_donor(claim)
    claim.second_approved_at, claim.second_approved_by_id = utc_now(), user.id
    _approved(db, claim, user)
    db.flush()
    record(db, claim, "approved_second", {"amount": claim.amount})
    db.flush()
    return claim


def take_back(
    db: Session, account_id: uuid.UUID, claim_id: uuid.UUID, version: int | None = None
) -> AccountingExpenseClaim:
    """Takes the approval of a claim back; its proposal goes with the commit.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param version: Change number the page showed.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is in a payment file or paid already.
    """
    claim = lock_claim(db, account_id, claim_id, (Status.APPROVED, Status.SECOND_APPROVAL), version)
    claim.status = Status.SUBMITTED
    claim.approved_at = claim.approved_by_id = None
    claim.second_approved_at = claim.second_approved_by_id = None
    db.flush()
    record(db, claim, "approval_taken_back")
    db.flush()
    return claim


def reject(
    db: Session,
    account_id: uuid.UUID,
    claim_id: uuid.UUID,
    reason: str,
    states: Collection[ExpenseStatus],
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Rejects a claim; the member gets the reason and the bank data go.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Its id.
    :param reason: Why.
    :param states: States the user may reject in, a second person only what waits for them.
    :param version: Change number the page showed.
    :return: The claim, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: Without a reason or when it is decided already.
    """
    reason = clean_text(reason, MAX_TEXT, "reason", _("Bitte gib an, warum du ablehnst."))
    claim = lock_claim(db, account_id, claim_id, states, version)
    claim.reason = reason
    claim.iban_token, claim.iban_hint, claim.account_holder = "", "", ""
    claim.notice, claim.notice_tries = NOTICE_REJECTED, 0
    finish(claim, Status.REJECTED)
    db.flush()
    record(db, claim, "rejected", {"reason": reason})
    db.flush()
    return claim
