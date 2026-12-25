# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the expense claims (#699): what members of the demo club paid for it.

One claim for each state: two wait for the treasurer (one with an answer to a question), one waits
for the answer of the member, one is so high that a second person has to approve it, two are to be
paid, one of them without an IBAN, one is in a payment file, one is reimbursed and in the books,
one is rejected and one was donated. A member also has a draft without a receipt (#707). Without a
``DATA_ENCRYPTION_KEY`` nobody has an IBAN and there is no payment file. Names, numbers and amounts
are invented.
"""

import io
import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AccountingCostCenter,
    AccountingExpenseClaim,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    CostCenterKind,
    Group,
    Membership,
    MoneyAccountKind,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import expense_drafts, expense_payments, expenses
from tutti.modules.buchhaltung.setup import update_settings
from tutti.seed.members import SUBJECT_PREFIX
from tutti.seed.samples import photo_jpeg, receipt_pdf

# Example IBAN of the documentation of the standard, belongs to nobody
IBANS = ("DE02120300000000202051", "DE75512108001245126199", "DE02500105170137075030")
SECOND_APPROVAL_FROM = Decimal("250.00")
# Day the reimbursed claim was transferred, before the first transaction of the statement
PAID_BEFORE = 35


class _Writer:
    """Hands claims in and decides on them as the pages do."""

    def __init__(self, db: Session, settings: Settings, group: Group) -> None:
        """Loads who hands in and what the claims are booked on.

        :param db: Database session.
        :param settings: Settings of the app.
        :param group: Leading group.
        """
        self.db, self.settings, self.group = db, settings, group
        self.account_id: uuid.UUID = group.account_id
        self.members = db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.group_id == group.id, User.oidc_subject.startswith(SUBJECT_PREFIX))
            .order_by(User.oidc_subject)
        ).all()
        self.centers = {
            row.kind: row.id
            for row in db.scalars(
                select(AccountingCostCenter).where(
                    AccountingCostCenter.account_id == self.account_id,
                    AccountingCostCenter.archived.is_(False),
                )
            )
        }

    def claim(
        self,
        member: int,
        days: int,
        amount: str,
        purpose: str,
        *,
        shop: str = "",
        iban: bool = True,
        age: int = 2,
        kind: CostCenterKind = CostCenterKind.GROUP,
        donate: bool = False,
    ) -> AccountingExpenseClaim:
        """Hands a claim in.

        :param member: Position of the member.
        :param days: Days ago it was handed in.
        :param amount: Amount.
        :param purpose: What it was for.
        :param shop: Shop of a PDF invoice, without one the receipt is a photo.
        :param iban: Whether the member gives an IBAN.
        :param age: Days between the receipt and handing it in.
        :param kind: Kind of the cost center.
        :param donate: Whether the member does without the money.
        :return: The claim.
        """
        user, given = self.members[member % len(self.members)], utc_now() - timedelta(days=days)
        content, name = (
            (
                receipt_pdf(shop, "R-1048", [(purpose, amount.replace(".", ",") + " €")]),
                "Rechnung.pdf",
            )
            if shop
            else (photo_jpeg("Kassenbon", (120, 130, 140)), "Kassenbon.jpg")
        )
        row = expenses.submit(
            self.db,
            self.settings,
            self.account_id,
            user,
            expenses.ClaimValues(
                amount=Decimal(amount),
                spent_on=today() - timedelta(days=days + age),
                purpose=purpose,
                cost_center_id=self.centers.get(kind) if kind == CostCenterKind.GROUP else None,
                iban=IBANS[member % len(IBANS)]
                if iban and data_crypto.available(self.settings)
                else "",
                donate=donate,
            ),
            expenses.Upload(io.BytesIO(content), name),
            user,
        )
        # The mails of the demo would only tell of invented claims
        row.created_at, row.told_at = given, given
        if kind != CostCenterKind.GROUP:
            row.cost_center_id = self.centers.get(kind)
        self.db.flush()
        return row

    def approve(self, row: AccountingExpenseClaim, number: str) -> None:
        """Approves a claim as the member who keeps the demo group running.

        :param row: The claim.
        :param number: Ledger account.
        """
        ledger = self.db.scalars(
            select(AccountingLedgerAccount.id).where(
                AccountingLedgerAccount.account_id == self.account_id,
                AccountingLedgerAccount.number == number,
            )
        ).one()
        expenses.approve(
            self.db, self.account_id, row.id, ledger, row.cost_center_id, self.members[0]
        )


def seed_expenses(db: Session, settings: Settings, group: Group) -> Decimal:
    """Writes the expense claims of the demo club.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the key for the bank data.
    :param group: Leading group with its books.
    :return: What was paid from the bank account before its statement starts.
    """
    write = _Writer(db, settings, group)
    if not write.members:
        return Decimal(0)
    update_settings(db, group.account_id, {"second_approval_from": SECOND_APPROVAL_FROM})
    bank = db.scalars(
        select(AccountingMoneyAccount.id).where(
            AccountingMoneyAccount.account_id == group.account_id,
            AccountingMoneyAccount.kind == MoneyAccountKind.BANK,
        )
    ).one()

    paid = write.claim(2, 41, "38.90", "Notenständer für die Probe", shop="Musikhaus Muster")
    write.approve(paid, "68150")
    day: date = today() - timedelta(days=PAID_BEFORE)
    expense_payments.book_by_hand(db, settings, group, paid.id, bank, day, None)

    rejected = write.claim(4, 30, "64.00", "Stiefel zur Uniform")
    expenses.reject(
        db,
        group.account_id,
        rejected.id,
        "Schuhe zahlt jeder selbst, das steht in der Kleiderordnung.",
        expenses.OPEN,
    )
    donated = write.claim(5, 24, "27.50", "Kuchen für das Helferfest", donate=True)
    write.approve(donated, "66400")

    waits = write.claim(1, 9, "46.80", "Getränke für den Probentag")
    write.approve(waits, "66400")
    if data_crypto.available(settings):
        expense_payments.create_payment(db, settings, group, [waits.id], bank, today())
    reeds = write.claim(
        3, 8, "18.45", "Klarinettenblätter für die Jugend", kind=CostCenterKind.CUSTOM
    )
    write.approve(reeds, "64700")
    write.approve(write.claim(6, 7, "12.00", "Porto für die Einladungen", iban=False), "68000")

    write.approve(
        write.claim(7, 6, "289.00", "Leihgebühr Pauken", shop="Schlagwerk Muster"), "68501"
    )
    asked = write.claim(8, 5, "52.30", "Einkauf", age=120)
    expenses.ask(db, group.account_id, asked.id, "Wofür war der Einkauf genau?", None)
    answered = write.claim(2, 4, "33.60", "Fahrkarten zum Wertungsspiel")
    expenses.ask(db, group.account_id, answered.id, "Für wie viele Personen?", None)
    expenses.change(
        db,
        settings,
        group.account_id,
        answered.id,
        expenses.values_of(answered),
        member=write.members[2 % len(write.members)],
        answer="Für vier, Hin- und Rückfahrt.",
    )
    write.claim(1, 1, "21.75", "Druckerpapier für die Noten", shop="Papeterie Muster")
    for row in (rejected, asked):
        # Nobody reads the mails of invented members
        row.notice = ""
    answered.told_at = utc_now()
    expense_drafts.create_draft(
        db,
        settings,
        group.account_id,
        write.members[2 % len(write.members)],
        expense_drafts.DraftValues(Decimal("14.20"), today() - timedelta(days=1), "Ventilöl"),
    )
    db.flush()
    return paid.amount
