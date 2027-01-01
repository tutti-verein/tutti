# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of a second legal entity (#1390): the friends' association of the demo club.

It shares the account and the card index with the Stadtkapelle Beispielstadt and keeps books of
its own, led by a small group of its board that has nothing but the bookkeeping. They hold the
shipped chart of accounts, a bank account with its opening balance and the entries of the last
weeks: fees and donations come in, a grant to the club and the usual small costs go out, one
draft waits. All pages of the bookkeeping in the demo therefore name whose books they show.
Some members of the club support the association as well (#1391): it has a fee kind, a creditor
identifier and an account of its own, two of its payers gave it a mandate and one has not yet.

Names, numbers and amounts are invented. Running it again changes nothing.
"""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.demo.users import FRIENDS_SLUG
from tutti.groups.accounts import STANDARD_ACCOUNT
from tutti.groups.roles import create_standard_roles, set_standard_role, standard_role
from tutti.models import (
    AccountingCostCenter,
    AccountingLedgerAccount,
    EntryDirection,
    FeeRhythm,
    Group,
    Membership,
    MoneyAccountKind,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    Role,
    User,
    VatStatus,
)
from tutti.modules.buchhaltung.books_admin import create_books
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.entries import EntryValues, LineValues, book_entry, create_entry
from tutti.modules.buchhaltung.ledgers import load_chart
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.setup import set_vat_status
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance
from tutti.modules.mitglieder import fee_preview, fee_runs, fees, joining_form
from tutti.modules.mitglieder.access import FEES, READ

NAME = "Vorstand Förderverein"
LEGAL_ENTITY = "Förderverein Stadtkapelle Beispielstadt e.V."
IBAN = "DE21500500009876543210"
OPENING = Decimal("3180.40")
CREDITOR = "DE71ZZZ00000012345"
FEE_KIND = "Beitrag Förderverein"
# On its declaration of joining (#1429)
ADDRESS = "Musterweg 1\n12345 Beispielstadt"
# Who of the club runs the association as well, with the key of a further standard role
PEOPLE = (("Lena Beispiel", "board"), ("Paul Klang", "kassier"), ("Rita Zug", "kassenpruefer"))
# Days before today, whether it came in, amount, ledger account, text, counterparty and why there
# is no receipt. The oldest first, so the numbers follow the calendar
ENTRIES = (
    (
        54,
        True,
        "860.00",
        "40000",
        "Mitgliedsbeiträge Förderverein",
        "",
        "Steht auf dem Kontoauszug",
    ),
    (
        41,
        True,
        "250.00",
        "40500",
        "Spende beim Sommerfest",
        "Bäckerei Muster",
        "Barspende, gezählt",
    ),
    (33, False, "18.50", "68000", "Porto für die Einladung", "", "Automat ohne Beleg"),
    (
        20,
        False,
        "1200.00",
        "63930",
        "Zuschuss für neue Notenständer",
        "Stadtkapelle Beispielstadt e.V.",
        "Beschluss des Vorstands",
    ),
    (12, False, "7.90", "68550", "Kontoführung", "", "Steht auf dem Kontoauszug"),
)
DRAFT = (3, False, "64.30", "68150", "Druckerpapier und Umschläge", "Schreibwaren Muster", "")


def seed_friends(db: Session, settings: Settings, club: Group) -> Group | None:
    """Adds the friends' association of the demo club with books of its own.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the key for the IBAN.
    :param club: Group of the club, whose books are written already.
    :return: The new group, ``None`` when its slug is taken.
    """
    if db.scalar(select(Group.id).where(Group.slug == FRIENDS_SLUG)) is not None:
        return None
    group = Group(slug=FRIENDS_SLUG, name=NAME, account_id=club.account_id)
    # The board of the association needs neither music nor inventory
    group.enabled_modules = []
    db.add(group)
    db.flush()
    create_standard_roles(db, group)
    for name, role in PEOPLE:
        user = db.scalar(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.group_id == club.id, User.display_name == name)
        )
        if user is None:
            continue
        membership = Membership(user_id=user.id, group_id=group.id)
        set_standard_role(db, membership, Role.MEMBER)
        membership.roles.append(standard_role(db, group.id, role))
        db.add(membership)
    db.flush()
    # The books of the club are called like its account
    if club.account.name == STANDARD_ACCOUNT:
        club.account.name = club.name
    create_books(db, settings, club.account, LEGAL_ENTITY, group)
    _seed_books(db, settings, group)
    return group


def seed_friends_fees(db: Session, settings: Settings, club: Group, friends: Group) -> None:
    """Lets members of the club pay a fee to the association (#1391) and prepares its fee run.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the key for the IBAN.
    :param club: Group of the club; one of its members prepares the run.
    :param friends: The group that leads the books of the association.
    """
    account_id, books_id, base = club.account_id, friends.books_id, today()
    fees.set_creditor_id(db, account_id, CREDITOR, books_id)
    entity = joining_form.find_form_entity(db, account_id, books_id)
    joining_form.change_form(db, account_id, entity, {"address": ADDRESS, "as_of": "Januar 2027"})
    if data_crypto.available(settings):
        fees.set_club_account(db, settings, account_id, {"iban": IBAN}, books_id)
    kind = RegisterFeeKind(
        account_id=account_id,
        accounting_books_id=books_id,
        name=FEE_KIND,
        amount=Decimal("24.00"),
        rhythm=FeeRhythm.YEARLY,
        position=10,
    )
    db.add(kind)
    db.flush()
    payers = db.scalars(
        select(RegisterPerson)
        .join(RegisterBankAccount, RegisterBankAccount.person_id == RegisterPerson.id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterBankAccount.payment_method == PaymentMethod.DIRECT_DEBIT,
        )
        .order_by(RegisterPerson.member_number)
        .limit(3)
    ).all()
    for index, person in enumerate(payers):
        db.add(
            RegisterPersonFee(
                account_id=account_id,
                person_id=person.id,
                fee_kind_id=kind.id,
                valid_from=base.replace(month=1, day=1),
            )
        )
        if index < 2:
            db.add(
                RegisterMandate(
                    person_id=person.id,
                    books_id=books_id,
                    account_id=account_id,
                    mandate_reference=f"FV{person.member_number}",
                    mandate_date=base - timedelta(days=180 + index),
                )
            )
    db.flush()
    member = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == club.id)
        .order_by(User.display_name, Membership.id)
    ).first()
    if member is None:
        return
    membership, user = member
    fee_runs.create_run(
        db,
        GroupContext(club, user, membership, frozenset({READ, FEES})),
        fee_runs.RunFields(
            title=f"Förderverein {base.year}",
            due_to=base,
            collect_on=fee_preview.earliest_collection(),
            kind_ids=[kind.id],
        ),
    )


def _seed_books(db: Session, settings: Settings, group: Group) -> None:
    """Writes the books of the association.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the key for the IBAN.
    :param group: The group that leads them.
    """
    books_id, base = group.books_id, today()
    load_chart(db, books_id, SKR42)
    ledger = {
        row.number: row.id
        for row in db.scalars(
            select(AccountingLedgerAccount).where(AccountingLedgerAccount.books_id == books_id)
        )
    }
    oldest = (base - timedelta(days=ENTRIES[0][0])).year
    years = [create_fiscal_year(db, books_id, year) for year in sorted({oldest, base.year})]
    set_vat_status(db, books_id, VatStatus.SMALL_BUSINESS, years[0].starts_on)
    bank = create_money_account(
        db,
        settings,
        books_id,
        name="Girokonto Förderverein",
        kind=MoneyAccountKind.BANK,
        ledger_account_id=ledger["18000"],
        # Without a key the demo shows the bank account without its number
        iban=IBAN if data_crypto.available(settings) else "",
    )
    set_opening_balance(db, years[0], bank, OPENING)
    center = db.scalars(
        select(AccountingCostCenter).where(
            AccountingCostCenter.books_id == books_id, AccountingCostCenter.group_id == group.id
        )
    ).one()
    for row in (*ENTRIES, DRAFT):
        days, comes_in, amount, number, text, counterparty, reason = row
        entry = create_entry(
            db,
            group,
            EntryValues(
                booked_on=base - timedelta(days=days),
                direction=EntryDirection.IN if comes_in else EntryDirection.OUT,
                amount=Decimal(amount),
                money_account_id=bank.id,
                text=text,
                counterparty=counterparty,
                no_document_reason=reason,
                lines=(
                    LineValues(
                        ledger_account_id=ledger[number],
                        amount=Decimal(amount),
                        cost_center_id=center.id,
                    ),
                ),
            ),
        )
        if row is not DRAFT:
            book_entry(db, group, entry)
