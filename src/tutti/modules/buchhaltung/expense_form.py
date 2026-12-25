# SPDX-License-Identifier: AGPL-3.0-or-later
"""The form of an expense claim (#699), shared by the member and the treasurer.

A refused form is shown again with what was typed; only the receipt has to be chosen once more, no
browser fills a file field. ``static/js/expense-form.js`` checks the IBAN before, so this is rare.
"""

import uuid
from dataclasses import asdict, dataclass
from typing import Annotated

from fastapi import File, Form, UploadFile
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AccountingCostCenter,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingPayoutDetails,
    CostCenterKind,
    User,
)
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.expense_drafts import DraftValues
from tutti.modules.buchhaltung.reading import read_amount, read_day, read_id, read_number

Short = Annotated[str, Form(max_length=100)]


@dataclass(frozen=True)
class ExpenseForm:
    """The fields as text.

    :param user_id: The member, only from the treasurer.
    :param amount: Amount.
    :param spent_on: Day on the receipt.
    :param purpose: What it was for.
    :param cost_center_id: Group or project.
    :param iban: IBAN; empty keeps the stored one.
    :param account_holder: Whose bank account it is.
    :param donate: Not empty to do without the money.
    :param remember: Not empty to remember the bank data.
    :param answer: Answer to the question of the treasurer.
    :param version: Change number the page showed.
    """

    user_id: str = ""
    amount: str = ""
    spent_on: str = ""
    purpose: str = ""
    cost_center_id: str = ""
    iban: str = ""
    account_holder: str = ""
    donate: str = ""
    remember: str = ""
    answer: str = ""
    version: str = ""


def posted_form(
    user_id: Short = "",
    amount: Short = "",
    spent_on: Short = "",
    purpose: Annotated[str, Form(max_length=1000)] = "",
    cost_center_id: Short = "",
    iban: Short = "",
    account_holder: Annotated[str, Form(max_length=200)] = "",
    donate: Short = "",
    remember: Short = "",
    answer: Annotated[str, Form(max_length=2000)] = "",
    version: Short = "",
) -> ExpenseForm:
    """Collects the fields of the form; the services check them.

    :param user_id: See ``ExpenseForm``, like the others.
    :param amount: Amount.
    :param spent_on: Day.
    :param purpose: Purpose.
    :param cost_center_id: Group or project.
    :param iban: IBAN.
    :param account_holder: Account holder.
    :param donate: Donate instead.
    :param remember: Remember the bank data.
    :param answer: Answer.
    :param version: Change number.
    :return: The form.
    """
    return ExpenseForm(
        user_id,
        amount,
        spent_on,
        purpose,
        cost_center_id,
        iban,
        account_holder,
        donate,
        remember,
        answer,
        version,
    )


def posted_receipt(
    photo: Annotated[UploadFile | None, File()] = None,
    receipt: Annotated[UploadFile | None, File()] = None,
) -> expenses.Upload | None:
    """Finds the receipt in the two file fields, camera and file; an empty field sends no name.

    :param photo: Taken with the camera of a phone.
    :param receipt: Chosen from the device; it counts when both are there.
    :return: The upload, ``None`` for none.
    """
    chosen = next((each for each in (receipt, photo) if each and each.filename), None)
    return expenses.Upload(chosen.file, chosen.filename) if chosen else None


def read_form(form: ExpenseForm) -> expenses.ClaimValues:
    """Reads the form.

    :param form: The form.
    :return: The values, not checked yet.
    :raises AccountingError: When something is no number or no day.
    """
    return expenses.ClaimValues(
        amount=read_amount(form.amount, "amount"),
        spent_on=read_day(form.spent_on, "spent_on"),
        purpose=form.purpose,
        cost_center_id=(
            read_id(form.cost_center_id, "cost_center_id") if form.cost_center_id else None
        ),
        iban=form.iban,
        account_holder=form.account_holder,
        donate=bool(form.donate),
        remember=bool(form.remember),
    )


def read_draft(form: ExpenseForm) -> DraftValues:
    """Reads the form of a draft, where everything may be missing.

    :param form: The form.
    :return: The values, not checked yet; bank data are not part of a draft.
    :raises AccountingError: When something is no number or no day.
    """
    return DraftValues(
        amount=read_amount(form.amount, "amount") if form.amount.strip() else None,
        spent_on=read_day(form.spent_on, "spent_on") if form.spent_on.strip() else None,
        purpose=form.purpose,
        cost_center_id=(
            read_id(form.cost_center_id, "cost_center_id") if form.cost_center_id else None
        ),
        donate=bool(form.donate),
    )


def read_version(text: str) -> int | None:
    """Reads the change number a page showed.

    :param text: What the form sent.
    :return: The number, ``None`` without one.
    :raises AccountingError: When it is no number.
    """
    return read_number(text, "version") if text else None


def form_of(claim: AccountingExpenseClaim) -> ExpenseForm:
    """Fills the form with a claim; the IBAN stays empty and only its hint is shown.

    :param claim: The claim.
    :return: The form.
    """
    values = asdict(expenses.values_of(claim))
    return ExpenseForm(
        user_id=str(claim.user_id or ""),
        amount=str(values["amount"]).replace(".", ","),
        spent_on=claim.spent_on.isoformat(),
        purpose=claim.purpose,
        cost_center_id=str(claim.cost_center_id or ""),
        account_holder=claim.account_holder,
        donate="1" if claim.donate else "",
        answer=claim.answer,
        version=str(claim.change_seq),
    )


def new_form(
    member: User, kept: AccountingPayoutDetails | None, draft: AccountingExpenseDraft | None = None
) -> ExpenseForm:
    """Fills the form of a claim that is not handed in yet.

    :param member: Whose claim it will be.
    :param kept: Their remembered bank data, only the account holder is shown.
    :param draft: The draft it is made from, ``None`` for an empty form with the day of today.
    :return: The form.
    """
    bank = {
        "account_holder": kept.account_holder if kept else member.display_name,
        "remember": "1" if kept else "",
    }
    if draft is None:
        return ExpenseForm(spent_on=today().isoformat(), **bank)
    return ExpenseForm(
        amount=str(draft.amount).replace(".", ",") if draft.amount is not None else "",
        spent_on=draft.spent_on.isoformat() if draft.spent_on else "",
        purpose=draft.purpose,
        cost_center_id=str(draft.cost_center_id or ""),
        donate="1" if draft.donate else "",
        version=str(draft.version),
        **bank,
    )


def center_groups(
    db: Session,
    account_id: uuid.UUID,
    member: User | None,
    claim: AccountingExpenseClaim | AccountingExpenseDraft | None = None,
) -> dict[CostCenterKind, list[AccountingCostCenter]]:
    """Lists the cost centers of the select by their kind.

    :param db: Database session.
    :param account_id: The account.
    :param member: Who chooses, see ``expenses.center_choices``.
    :param claim: The claim or draft that is changed; its own cost center is always there.
    :return: Kinds with at least one cost center.
    """
    rows = expenses.center_choices(db, account_id, member)
    if (
        claim is not None
        and claim.cost_center
        and claim.cost_center_id not in {row.id for row in rows}
    ):
        rows = [*rows, claim.cost_center]
    return {
        kind: found
        for kind in CostCenterKind
        if (found := [row for row in rows if row.kind == kind])
    }


def shown_iban(settings: Settings, claim: AccountingExpenseClaim) -> str:
    """Writes the full IBAN in blocks of four, for who pays and who handed it in.

    :param settings: Settings of the app with the key for the bank data.
    :param claim: The claim.
    :return: The IBAN, empty when there is none or it cannot be read.
    """
    plain = expenses.iban_of(settings, claim)
    return " ".join(plain[start : start + 4] for start in range(0, len(plain), 4))
