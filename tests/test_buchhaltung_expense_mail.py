# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the mails about expense claims (#699): once a day to who decides, and to the member.

Nothing leaves the test: ``send_mail`` is replaced by a list. No mail holds an IBAN. Names are
invented.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books
from tests.bank_helpers import MEMBER_IBAN
from tests.expense_helpers import (
    TODAY,
    approve,
    approved,
    ask_twice_from,
    hand_in,
    join,
    make_expense_books,
)
from tests.factories import make_user
from tests.helpers import without_ids
from tests.test_mail import relay
from tutti.config import Settings
from tutti.mail import MailError
from tutti.models import AccountingExpenseClaim, AccountState, ExpenseStatus, User
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import expense_mail, expense_payments, expenses

# 10 a.m. in Germany on the day of the tests, and before the first mail of a day
MORNING = datetime(TODAY.year, TODAY.month, TODAY.day, 8, tzinfo=UTC)
NIGHT = MORNING - timedelta(hours=5)
DAY = timedelta(days=1)


class Outbox:
    """Takes the mails instead of a relay.

    :ivar mails: Address, subject and text of each.
    :ivar broken: Whether the relay refuses everything.
    """

    def __init__(self) -> None:
        self.mails: list[tuple[str, str, str]] = []
        self.broken = False

    def send(self, settings: Settings, to: str, subject: str, text: str) -> None:
        """Takes a mail.

        :param settings: Settings of the app.
        :param to: Address.
        :param subject: Subject.
        :param text: Text.
        :raises MailError: While the relay is broken.
        """
        if self.broken:
            raise MailError("Verbindung abgelehnt")
        # Whatever a mail says, never the bank data
        assert MEMBER_IBAN not in text and MEMBER_IBAN[-4:] not in without_ids(text)
        self.mails.append((to, subject, text))

    def take(self) -> list[tuple[str, str, str]]:
        """Empties the outbox.

        :return: What was in it.
        """
        taken, self.mails = self.mails, []
        return taken


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    """Replaces the relay.

    :param monkeypatch: Pytest monkeypatch.
    :return: Where the mails end up.
    """
    outbox = Outbox()
    monkeypatch.setattr(expense_mail, "send_mail", outbox.send)
    return outbox


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books that can pay, on 20 May.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_expense_books(db_session, settings, monkeypatch)


@pytest.fixture
def anna(books: Books) -> User:
    """Creates a member.

    :param books: The books.
    :return: The member.
    """
    return reachable(books, join(books, "Anna Beispiel"), "anna")


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer.

    :param books: The books.
    :return: The treasurer.
    """
    return reachable(books, join(books, "Kim Kasse", "kassier"), "kim")


def reachable(books: Books, user: User, name: str) -> User:
    """Gives a user an address.

    :param books: The books.
    :param user: The user.
    :param name: First part of the address.
    :return: The user.
    """
    user.email = f"{name}@example.org"
    books.db.commit()
    return user


def tick(books: Books, now: datetime = MORNING) -> int:
    """Runs one round of the worker.

    :param books: The books.
    :param now: The moment.
    :return: Number of mails sent.
    """
    return expense_mail.send_expense_mails(books.db, relay(books.settings), now)


def ask(books: Books, claim: AccountingExpenseClaim, question: str = "Wofür war das?") -> None:
    """Asks about a claim and commits.

    :param books: The books.
    :param claim: The claim.
    :param question: The question.
    """
    expenses.ask(books.db, books.group.account_id, claim.id, question, None)
    books.db.commit()
    books.db.refresh(claim)


# ---- to who decides ------------------------------------------------------------------------


def test_the_treasurer_hears_once_a_day(
    books: Books, anna: User, kim: User, outbox: Outbox
) -> None:
    """Only a new claim sets a mail off, it names all that wait, and never who handed in what."""
    hand_in(books, anna)
    assert tick(books, NIGHT) == 0
    assert tick(books) == 1
    ((to, subject, text),) = outbox.take()
    assert (to, subject) == ("kim@example.org", f"{books.group.name}: Auslagen prüfen")
    assert "1 Auslage wartet auf eine Entscheidung." in text and "/accounting/expenses" in text
    assert "Anna" not in text and "Kaffee" not in text

    # A second one on the same day waits until tomorrow, then both are counted
    hand_in(books, anna, "12.00")
    assert tick(books, MORNING + timedelta(hours=3)) == 0
    assert tick(books, MORNING + DAY) == 1
    assert "2 Auslagen warten auf eine Entscheidung." in outbox.take()[0][2]
    # Nothing new, no mail, although both still wait
    assert tick(books, MORNING + 2 * DAY) == 0


def test_the_second_person_hears_of_theirs(
    books: Books, anna: User, kim: User, outbox: Outbox
) -> None:
    """Whoever approved first or gets the money is not asked for the second approval."""
    ask_twice_from(books, "20.00")
    lea = reachable(books, join(books, "Lea Zweite", "kassier"), "lea")
    claim = hand_in(books, anna)
    tick(books)
    assert {mail[0] for mail in outbox.take()} == {"kim@example.org", "lea@example.org"}

    approve(books, claim, kim)
    assert tick(books, MORNING + DAY) == 1
    ((to, _subject, text),) = outbox.take()
    assert to == lea.email and "1 Auslage wartet auf die zweite Freigabe." in text


def test_a_broken_relay_is_tried_again_the_next_day(
    books: Books, anna: User, kim: User, outbox: Outbox
) -> None:
    """Whoever could not be told is told tomorrow."""
    hand_in(books, anna)
    outbox.broken = True
    assert tick(books) == 0
    outbox.broken = False
    assert tick(books, MORNING + timedelta(hours=1)) == 0
    assert tick(books, MORNING + DAY) == 1


def test_an_admin_does_not_keep_every_book(
    books: Books, anna: User, kim: User, outbox: Outbox
) -> None:
    """An app admin without a role in the club gets nothing, neither does who has no address."""
    admin = make_user(books.db, "Ada Admin", is_admin=True)
    reachable(books, admin, "ada")
    join(books, "Ohne Adresse", "kassier").email = None
    books.db.commit()
    hand_in(books, anna)
    tick(books)
    assert [mail[0] for mail in outbox.mails] == ["kim@example.org"]


# ---- to the member -------------------------------------------------------------------------


def test_the_member_hears_what_became_of_it(
    books: Books, anna: User, kim: User, outbox: Outbox
) -> None:
    """A question, a rejection and the money: one mail each, with the words of the treasurer."""
    asked, refused, paid = (hand_in(books, anna, each) for each in ("10.00", "20.00", "30.00"))
    tick(books)
    outbox.take()

    ask(books, asked)
    expenses.reject(books.db, books.group.account_id, refused.id, "Schon erstattet", expenses.OPEN)
    books.db.commit()
    approve(books, paid, kim)
    expense_payments.book_by_hand(
        books.db, books.settings, books.group, paid.id, books.bank.id, TODAY, kim
    )
    books.db.commit()

    assert tick(books) == 3
    mails = outbox.take()
    assert {mail[0] for mail in mails} == {"anna@example.org"}
    question, rejection, money = mails
    assert question[1].endswith(f"Rückfrage zur Auslage {asked.label}")
    assert "Wofür war das?" in question[2] and f"/my-expenses/{asked.id}" in question[2]
    assert rejection[1].endswith("abgelehnt") and "Schon erstattet" in rejection[2]
    assert money[1].endswith("erstattet") and "das Geld ist unterwegs" in money[2]
    # Each only once, and an open form is still valid
    seen = asked.change_seq
    assert tick(books) == 0
    books.db.refresh(asked)
    assert asked.change_seq == seen


def test_a_mail_to_the_member_is_tried_three_times(
    books: Books, anna: User, outbox: Outbox
) -> None:
    """After that it is given up; the page shows the question anyway."""
    claim = hand_in(books, anna)
    ask(books, claim)
    outbox.broken = True
    for tries in (1, 2):
        assert tick(books) == 0
        books.db.refresh(claim)
        assert (claim.notice != "", claim.notice_tries) == (True, tries)
    assert tick(books) == 0
    books.db.refresh(claim)
    assert claim.notice == ""

    # The next question starts anew
    outbox.broken = False
    expenses.change(
        books.db,
        books.settings,
        books.group.account_id,
        claim.id,
        expenses.values_of(claim),
        member=anna,
        answer="Für die Probe",
    )
    ask(books, claim, "Welche Probe?")
    assert tick(books) == 1


def test_old_news_are_not_sent(books: Books, anna: User, outbox: Outbox) -> None:
    """A relay set up weeks later does not start with old questions."""
    claim = hand_in(books, anna)
    ask(books, claim)
    claim.updated_at = MORNING - timedelta(days=8)
    books.db.commit()
    assert tick(books) == 0
    books.db.refresh(claim)
    assert claim.notice == "" and claim.status == ExpenseStatus.QUESTION


def test_an_answered_question_is_not_asked_again(books: Books, anna: User, outbox: Outbox) -> None:
    """Whoever answers before the mail is out needs none."""
    claim = hand_in(books, anna)
    ask(books, claim)
    expenses.change(
        books.db,
        books.settings,
        books.group.account_id,
        claim.id,
        expenses.values_of(claim),
        member=anna,
        answer="Für die Probe",
    )
    books.db.commit()
    tick(books)
    assert not [mail for mail in outbox.mails if mail[0] == anna.email]


# ---- nothing at all ------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["no relay", "module off", "read only"])
def test_nothing_is_sent(books: Books, anna: User, kim: User, outbox: Outbox, why: str) -> None:
    """Without a relay, with the module switched off or in a club that only reads."""
    approved(books, anna, kim, "5.00")
    ask(books, hand_in(books, anna))
    settings = relay(books.settings)
    if why == "no relay":
        settings = books.settings
    elif why == "module off":
        switch_modules(books.db, books.group, [])
    else:
        books.group.account.state = AccountState.READ_ONLY
    books.db.commit()
    assert expense_mail.send_expense_mails(books.db, settings, MORNING) == 0
    assert outbox.mails == []
