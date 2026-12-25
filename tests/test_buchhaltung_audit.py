# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the services of the audit of the books (#704).

Who can audit, samples that can be repeated, marks with question and answer, what the checks of a
period find, the report with its PDF and that a closed audit stays as it is. Pages, API and rights
are in ``test_buchhaltung_audit_pages.py``. The clock stands in February 2027. Names are invented.
"""

import hashlib
import io
import re
import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_lockable_books, move_clock
from tests.factories import add_member, make_user
from tests.test_buchhaltung_bank import FEE, camt, load
from tests.test_buchhaltung_locking_api import tampered
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_deletion import delete_account
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingBankImport,
    AccountingEntry,
    AccountState,
    AuditAdvice,
    AuditMarkState,
    EntryDirection,
    GroupRole,
    Membership,
    QuotaMetric,
    Role,
    User,
)
from tutti.modules.buchhaltung import (
    audit,
    audit_receipts,
    audit_report,
    audit_view,
    audits,
    locking,
)
from tutti.modules.buchhaltung.audit_texts import Tone, check_lines
from tutti.modules.buchhaltung.audit_view import AuditShow
from tutti.modules.buchhaltung.documents import link_document
from tutti.modules.buchhaltung.entries import update_entry, values_of
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expiry import delete_expired_year
from tutti.modules.buchhaltung.money_accounts import update_money_account
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.quotas.reconcile import reconcile_all
from tutti.quotas.usage import usage_of

CHECKED, QUESTION = AuditMarkState.CHECKED, AuditMarkState.QUESTION
FINDING, OPEN = AuditMarkState.FINDING, AuditMarkState.OPEN


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with opening balances and moves the clock to February 2027.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    return make_lockable_books(db_session, settings, monkeypatch)


def member(books: Books, name: str, *roles: str) -> User:
    """Adds a member to the leading group.

    :param books: The books.
    :param name: Display name.
    :param roles: Keys of further roles.
    :return: The user.
    """
    user = make_user(books.db, name)
    add_member(books.db, books.group, user, Role.MEMBER, extra_roles=roles)
    return user


@pytest.fixture
def auditor(books: Books) -> User:
    """Adds an auditor.

    :param books: The books.
    :return: The user.
    """
    return member(books, "Alex Prüfer", "kassenpruefer")


def start(books: Books, *auditors: User, **days: date) -> AccountingAudit:
    """Starts an audit of the fiscal year.

    :param books: The books.
    :param auditors: Who audits; the first one starts it.
    :param days: ``starts_on`` and ``ends_on``.
    :return: The audit.
    """
    values = audits.AuditValues(books.year.id, [user.id for user in auditors], **days)
    return audits.start_audit(books.db, books.group, auditors[0], values)


def change(books: Books, entry: AccountingEntry) -> None:
    """Changes the text of a booked entry.

    :param books: The books.
    :param entry: The entry.
    """
    values = replace(values_of(entry), text="Neu")
    update_entry(books.db, books.group, entry, values, entry.version)


def mark(
    books: Books,
    row: AccountingAudit,
    entry: AccountingEntry,
    user: User,
    state: AuditMarkState,
    text: str = "",
    version: int | None = None,
) -> AccountingAuditMark | None:
    """Marks an entry.

    :param books: The books.
    :param row: The audit.
    :param entry: The entry.
    :param user: Who does it.
    :param state: The state.
    :param text: Question, objection or remark.
    :param version: Number of notes the page showed.
    :return: The mark.
    """
    return audits.mark_entry(books.db, row.account_id, row.id, entry.id, user, state, text, version)


# ---- auditors ------------------------------------------------------------------------------


def test_only_auditors_who_do_not_enter_bookings_can_audit(books: Books, auditor: User) -> None:
    """Holding both roles is not enough, neither is a member of nothing."""
    books.booked()
    both = member(books, "Bo Beides", "kassenpruefer", "kassier")
    member(books, "Kim Kassier", "kassier")
    plain = member(books, "Max Mitglied")
    assert audits.candidates(books.db, books.group) == [auditor]
    for user in (both, plain):
        with pytest.raises(AccountingError) as caught:
            start(books, auditor, user)
        assert caught.value.field == "first_auditor_id"
    with pytest.raises(AccountingError):
        start(books, auditor, auditor)
    with pytest.raises(AccountingError):
        audits.start_audit(books.db, books.group, auditor, audits.AuditValues(books.year.id, []))


def test_the_period_has_to_be_over_and_hold_entries(books: Books, auditor: User) -> None:
    """In the fiscal year, not in the future, with entries, and only one open audit at a time."""
    refused = (
        {"starts_on": date(YEAR - 1, 12, 1)},
        {"ends_on": date(YEAR + 1, 1, 31)},
        {"starts_on": date(YEAR, 6, 1), "ends_on": date(YEAR, 5, 1)},
        {},
    )
    for days in refused:
        with pytest.raises(AccountingError):
            start(books, auditor, **days)
    books.booked()
    first = start(books, auditor, ends_on=date(YEAR, 6, 30))
    assert audits.label_of(first) == f"01.01.{YEAR} – 30.06.{YEAR}"
    with pytest.raises(AccountingError) as caught:
        start(books, auditor)
    assert caught.value.status == 409
    books.booked(booked_on=date(YEAR, 8, 1))
    assert start(books, auditor, starts_on=date(YEAR, 7, 1)).ends_on == date(YEAR, 12, 31)


def test_a_running_year_is_audited_until_today(
    books: Books, auditor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without days the audit ends today, and tomorrow cannot be audited."""
    books.booked()
    monkeypatch.setattr(audits, "today", lambda: date(YEAR, 9, 9))
    with pytest.raises(AccountingError) as caught:
        start(books, auditor, ends_on=date(YEAR, 9, 10))
    assert caught.value.field == "ends_on"
    assert start(books, auditor).ends_on == date(YEAR, 9, 9)


def test_an_audit_of_another_club_does_not_exist(
    books: Books, auditor: User, settings: Settings
) -> None:
    """Neither for reading nor for working on it."""
    books.booked()
    row = start(books, auditor)
    other = create_account(books.db, "Musterhausen", [make_user(books.db, "Fremd")]).id
    for call in (
        lambda: audits.find_audit(books.db, other, row.id),
        lambda: audits.draw_sample(books.db, other, row.id, auditor, size=1),
        lambda: audits.delete_audit(books.db, other, row.id, auditor),
    ):
        with pytest.raises(UnknownObjectError):
            call()


# ---- samples -------------------------------------------------------------------------------


def test_a_random_sample_can_be_repeated_with_its_seed(books: Books, auditor: User) -> None:
    """The smallest hashes of seed and number were drawn; a second sample adds to the first."""
    entries = [books.booked(f"{number}.00") for number in range(1, 13)]
    row = start(books, auditor)
    sample = audits.draw_sample(books.db, row.account_id, row.id, auditor, size=4)
    assert (sample.population, sample.drawn, sample.min_amount) == (12, 4, None)
    order = sorted(
        entries, key=lambda each: hashlib.sha256(f"{sample.seed}:{each.number}".encode()).digest()
    )
    drawn = {each.entry.id for each in audit_view.list_rows(books.db, row, AuditShow.SAMPLE).rows}
    assert drawn == {entry.id for entry in order[:4]}
    large = audits.draw_sample(
        books.db, row.account_id, row.id, auditor, min_amount=Decimal("11.00")
    )
    assert (large.drawn, large.seed) == (2, None)
    figures = audit_view.mark_figures(books.db, row)
    assert figures.sampled == len(drawn | {entries[10].id, entries[11].id}) == figures.to_check
    everything = audits.draw_sample(books.db, row.account_id, row.id, auditor, size=500)
    assert everything.drawn == 12


def test_a_sample_needs_one_sensible_value(books: Books, auditor: User) -> None:
    """A number or an amount, and the amount has to find something."""
    books.booked("25.00")
    row = start(books, auditor)
    for values in (
        {},
        {"size": 5, "min_amount": Decimal(5)},
        {"size": 0},
        {"size": 501},
        {"min_amount": Decimal(0)},
        {"min_amount": Decimal("25.01")},
    ):
        with pytest.raises(AccountingError):
            audits.draw_sample(books.db, row.account_id, row.id, auditor, **values)
    assert not row.samples


# ---- marks ---------------------------------------------------------------------------------


def test_question_answer_and_objection(books: Books, auditor: User) -> None:
    """Everything that was said stays, in its order, and the next one waits each time."""
    treasurer = member(books, "Kim Kassier", "kassier")
    entry = books.booked("120.00", text="Notenständer")
    row = start(books, auditor)
    asked = mark(books, row, entry, auditor, QUESTION, " Wofür war das? ")
    assert asked is not None and asked.state == QUESTION
    assert [each.id for each in audit_view.waiting_marks(books.db, row.account_id, QUESTION)] == [
        asked.id
    ]
    with pytest.raises(AccountingError) as caught:
        audits.answer_question(
            books.db, row.account_id, row.id, entry.id, treasurer, "Alt", version=0
        )
    assert caught.value.status == 409
    audits.answer_question(
        books.db, row.account_id, row.id, entry.id, treasurer, "Für das Konzert", version=1
    )
    waiting = audit_view.waiting_marks
    assert not waiting(books.db, row.account_id, QUESTION)
    assert len(waiting(books.db, row.account_id, AuditMarkState.ANSWERED, auditor.id)) == 1
    assert not waiting(books.db, row.account_id, AuditMarkState.ANSWERED, treasurer.id)
    with pytest.raises(AccountingError):
        audits.answer_question(books.db, row.account_id, row.id, entry.id, treasurer, "Noch was")
    mark(books, row, entry, auditor, FINDING, "Beleg fehlt")
    notes = audits.notes_of(asked)
    assert [(note.kind, note.by_name, note.text) for note in notes] == [
        (QUESTION, "Alex Prüfer", "Wofür war das?"),
        (AuditMarkState.ANSWERED, "Kim Kassier", "Für das Konzert"),
        (FINDING, "Alex Prüfer", "Beleg fehlt"),
    ]


def test_what_a_mark_refuses(books: Books, auditor: User) -> None:
    """Texts that are missing, entries outside the period, drafts and other people."""
    entry, draft = books.booked(), books.draft()
    later = books.booked(booked_on=date(YEAR, 9, 1))
    row = start(books, auditor, ends_on=date(YEAR, 6, 30))
    other = member(books, "Chris Zweite", "kassenpruefer")
    for values in (
        (entry, auditor, QUESTION, " "),
        (entry, auditor, FINDING, ""),
        (entry, auditor, AuditMarkState.ANSWERED, "Antwort"),
        (entry, auditor, CHECKED, "x" * 1001),
        (draft, auditor, CHECKED, ""),
        (later, auditor, CHECKED, ""),
        (entry, other, CHECKED, ""),
    ):
        with pytest.raises(AccountingError):
            mark(books, row, *values)
    assert not books.db.scalars(select(AccountingAuditMark)).all()


def test_taking_a_mark_back(books: Books, auditor: User) -> None:
    """A tick vanishes, a drawn entry is open again, a question stays readable."""
    first, second = books.booked(), books.booked()
    row = start(books, auditor)
    mark(books, row, first, auditor, CHECKED)
    assert mark(books, row, first, auditor, OPEN) is None
    assert audit_view.mark_figures(books.db, row).checked == 0
    mark(books, row, second, auditor, QUESTION, "Was ist das?")
    back = mark(books, row, second, auditor, OPEN)
    assert back is not None and [note.kind for note in audits.notes_of(back)] == [QUESTION, OPEN]
    assert audit_view.talked_about(books.db, row) == [back]


def test_a_change_after_the_tick_shows(books: Books, auditor: User) -> None:
    """The entry counts as not checked until an auditor looks again."""
    entry = books.booked("25.00")
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    figures = audit_view.mark_figures(books.db, row)
    assert (figures.checked, figures.checked_amount, figures.to_check) == (1, Decimal("25.00"), 0)
    change(books, entry)
    figures = audit_view.mark_figures(books.db, row)
    assert (figures.checked, figures.to_check, figures.stale) == (0, 1, {entry.id})
    assert [
        each.stale for each in audit_view.list_rows(books.db, row, AuditShow.TO_CHECK).rows
    ] == [True]
    mark(books, row, entry, auditor, CHECKED)
    assert audit_view.mark_figures(books.db, row).checked == 1


def test_a_tick_belongs_to_what_the_page_showed(books: Books, auditor: User) -> None:
    """The treasurer changes the entry while the auditor looks at it."""
    entry = books.booked("25.00")
    row = start(books, auditor)
    seen = audit.entry_digest(entry)
    change(books, entry)
    books.db.commit()

    def tick(digest: str) -> AccountingAuditMark | None:
        """Ticks the entry off.

        :param digest: What the page showed.
        :return: The mark.
        """
        return audits.mark_entry(
            books.db, row.account_id, row.id, entry.id, auditor, CHECKED, seen_digest=digest
        )

    with pytest.raises(AccountingError, match="inzwischen geändert") as caught:
        tick(seen)
    assert caught.value.status == 409
    assert tick(audit.entry_digest(entry)) is not None


def test_the_next_entry_starts_over_at_the_end(books: Books, auditor: User) -> None:
    """After the last drawn one comes the first that is still open, then nothing."""
    entries = [books.booked() for _number in range(3)]
    row = start(books, auditor)
    audits.draw_sample(books.db, row.account_id, row.id, auditor, size=3)
    mark(books, row, entries[1], auditor, CHECKED)
    assert audit_view.next_to_check(books.db, row, entries[1]) == entries[2]
    mark(books, row, entries[2], auditor, CHECKED)
    assert audit_view.next_to_check(books.db, row, entries[2]) == entries[0]
    mark(books, row, entries[0], auditor, CHECKED)
    assert audit_view.next_to_check(books.db, row, entries[0]) is None


# ---- checks of the period ------------------------------------------------------------------


def tones(books: Books, row: AccountingAudit) -> dict[str, tuple[Tone, str]]:
    """Reads the lines about the books.

    :param books: The books.
    :param row: The audit.
    :return: Tone and text by title.
    """
    books.db.expire_all()
    check = audit_view.check_period(books.db, row)
    return {line.title: (line.tone, line.text) for line in check_lines(row, check)}


def test_a_gap_in_the_numbers_shows(books: Books, auditor: User) -> None:
    """Between two entries and at the end; the list names it where it is."""
    entries = [books.booked() for _number in range(4)]
    row = start(books, auditor)
    assert tones(books, row)["Belegnummern"][0] == Tone.OK
    books.db.commit()
    books.db.execute(text("SET LOCAL session_replication_role = replica"))
    for entry in (entries[1], entries[3]):
        for table, column in (("entry_lines", "entry_id"), ("entries", "id")):
            books.db.execute(
                text(f"DELETE FROM accounting_{table} WHERE {column} = :id"), {"id": entry.id}
            )
    books.db.execute(text("SET LOCAL session_replication_role = origin"))
    books.db.commit()
    tone, said = tones(books, row)["Belegnummern"]
    assert tone == Tone.DANGER
    assert f"{YEAR}-0002, {YEAR}-0004" in said
    rows = audit_view.list_rows(books.db, row).rows
    assert [list(each.missing_before) for each in rows] == [[], [2]]


def test_a_broken_chain_shows(books: Books, auditor: User, settings: Settings) -> None:
    """A locked entry somebody changed past Tutti, and a changed row of the log."""
    entry = books.booked()
    row = start(books, auditor)
    assert tones(books, row)["Festschreibung"][0] == Tone.WARN
    locking.lock_until(books.db, settings, books.group, date(YEAR, 12, 31))
    locking.check_integrity(books.db, settings, row.account_id)
    said = tones(books, row)
    assert (said["Festschreibung"][0], said["Protokoll"][0]) == (Tone.OK, Tone.OK)
    tampered(books, entry)
    books.db.execute(text("SET LOCAL session_replication_role = replica"))
    books.db.execute(
        update(AccountingAuditLog).values(label="x").where(AccountingAuditLog.seq == 1)
    )
    books.db.execute(text("SET LOCAL session_replication_role = origin"))
    locking.check_integrity(books.db, settings, row.account_id)
    tone, text_ = tones(books, row)["Protokoll"]
    assert tone == Tone.DANGER
    assert "Zeile" in text_ and entry.display_number in text_


def test_what_else_stands_out(books: Books, auditor: User) -> None:
    """Receipts, reversals, changes, drafts, and the money accounts beside the bank."""
    entry = books.booked("25.00")
    link_document(books.db, books.group, books.booked("5.00"), books.document())
    change(books, entry)
    reverse_entry(books.db, books.group, entry, DAY, "doppelt")
    # What happens before booking is no change, a receipt that comes later is one
    change(books, books.draft())
    load(books, camt([FEE]))
    row = start(books, auditor)
    check = audit_view.check_period(books.db, row)
    assert (check.entries, check.reversals, check.changed, check.drafts) == (3, 1, 2, 1)
    assert check.without_document == 2
    said = tones(books, row)
    assert said["Entwürfe"][0] == Tone.WARN and said["Stornos"][0] == Tone.INFO
    bank = next(each for each in check.money if each.money.id == books.bank.id)
    assert bank.balance == Decimal("995.00")
    assert bank.check is not None and bank.check.balance_on is not None
    cash = next(each for each in check.money if each.money.id == books.cash.id)
    assert cash.check is None and cash.balance == Decimal("50.00")
    for show, count in (
        (AuditShow.WITHOUT_DOCUMENT, 2),
        (AuditShow.REVERSALS, 1),
        (AuditShow.CHANGED, 2),
        (AuditShow.ALL, 3),
        (AuditShow.FINDINGS, 0),
    ):
        assert audit_view.list_rows(books.db, row, show).total == count


def test_an_archived_bank_account_is_compared_too(books: Books, auditor: User) -> None:
    """It moved in the period, so auditors look at its statement like at any other."""
    books.booked("5.00")
    load(books, camt([FEE]))
    changes = {"archived": True}
    update_money_account(books.db, books.settings, books.group.account_id, books.bank.id, changes)
    row = start(books, auditor)
    money = {each.money.id: each for each in audit_view.check_period(books.db, row).money}
    bank = money[books.bank.id]
    assert bank.check is not None and bank.check.balance_on is not None and not bank.unproven
    assert not money[books.cash.id].unproven
    books.db.execute(update(AccountingBankImport).values(closing_balance=None))
    bank = next(
        each
        for each in audit_view.check_period(books.db, row).money
        if each.money.id == books.bank.id
    )
    assert bank.unproven


def test_an_entry_moved_out_of_the_period_stays_with_the_audit(books: Books, auditor: User) -> None:
    """The treasurer cannot take a drawn entry away by giving it another day."""
    entry, _other = books.booked("25.00"), books.booked("5.00")
    row = start(books, auditor, ends_on=date(YEAR, 6, 30))
    audits.draw_sample(books.db, row.account_id, row.id, auditor, size=2)
    values = replace(values_of(entry), booked_on=date(YEAR, 9, 1))
    update_entry(books.db, books.group, entry, values, entry.version)
    books.db.commit()
    assert entry.display_number in tones(books, row)["Verschobene Buchungen"][1]
    assert audit_view.list_rows(books.db, row, AuditShow.TO_CHECK).total == 2
    assert audit_view.open_audit_of(books.db, entry) == row
    assert mark(books, row, entry, auditor, FINDING, "Verschoben") is not None
    closed = close(books, row, auditor, AuditAdvice.DISCHARGE)
    said = words(audit_report.report_pdf(books.db, books.settings, books.group, closed))
    assert "nicht mehr im Zeitraum" in said


# ---- report --------------------------------------------------------------------------------


def words(content: bytes) -> str:
    """Reads the text of a PDF.

    :param content: The file.
    :return: Its text in one line.
    """
    with pymupdf.open(stream=content) as document:
        return re.sub(r"\s+", " ", " ".join(page.get_text() for page in document))


def close(
    books: Books, row: AccountingAudit, user: User, advice: AuditAdvice, findings: str = ""
) -> AccountingAudit:
    """Closes an audit.

    :param books: The books.
    :param row: The audit.
    :param user: The auditor.
    :param advice: The recommendation.
    :param findings: Their own text.
    :return: The closed audit.
    """
    return audit_report.close_audit(
        books.db, books.settings, books.group, row.id, user, advice, findings
    )


def test_the_report_names_what_was_asked(books: Books, auditor: User) -> None:
    """Auditors, period, sample, question with its answer, recommendation and lines to sign."""
    treasurer = member(books, "Kim Kassier", "kassier")
    second = member(books, "Bea Beispiel", "kassenpruefer")
    entries = [books.booked("30.00", text=f"Kauf {number}") for number in range(5)]
    row = start(books, auditor, second)
    sample = audits.draw_sample(books.db, row.account_id, row.id, auditor, size=2)
    preview = words(audit_report.report_pdf(books.db, books.settings, books.group, row))
    assert "Vorschau" in preview and "Noch keine, die Prüfung läuft." in preview
    with pytest.raises(AccountingError) as caught:
        close(books, row, auditor, AuditAdvice.DISCHARGE)
    assert caught.value.status == 409
    mark(books, row, entries[0], auditor, QUESTION, "Wo ist die Quittung?")
    audits.answer_question(
        books.db, row.account_id, row.id, entries[0].id, treasurer, "Liegt im Ordner"
    )
    mark(books, row, entries[0], second, CHECKED, "Gesehen")
    mark(books, row, entries[1], second, FINDING, "Betrag stimmt nicht")
    with pytest.raises(AccountingError) as caught:
        close(books, row, auditor, AuditAdvice.NO_DISCHARGE)
    assert caught.value.field == "findings"
    closed = close(books, row, second, AuditAdvice.DISCHARGE, "Ordentlich geführt.\nWeiter so.")
    books.db.commit()
    content = audit_report.report_pdf(books.db, books.settings, books.group, closed)
    assert hashlib.sha256(content).hexdigest() == closed.sha256 and closed.size == len(content)
    said = words(content)
    for part in (
        f"Kassenprüfung {YEAR}",
        "Alex Prüfer",
        "Bea Beispiel",
        f"Startwert {sample.seed}",
        "Wo ist die Quittung?",
        "Liegt im Ordner",
        "Ergebnis: geklärt",
        "Betrag stimmt nicht",
        "Ergebnis: beanstandet",
        "Ordentlich geführt.",
        "den Vorstand zu entlasten",
        "Unterschrift Bea Beispiel",
        "Vereinskonto",
    ):
        assert part in said, part
    assert "Vorschau" not in said
    actions = books.db.scalars(
        select(AccountingAuditLog.action).order_by(AccountingAuditLog.seq)
    ).all()
    assert actions[-1] == "audit_closed" and "audit_started" in actions


def test_a_closed_audit_stays_as_it_is(books: Books, auditor: User) -> None:
    """Neither the services nor the database change it, a new one is possible."""
    entry, other = books.booked(), books.booked()
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    row = close(books, row, auditor, AuditAdvice.DISCHARGE)
    books.db.commit()
    for call in (
        lambda: mark(books, row, other, auditor, CHECKED),
        lambda: audits.draw_sample(books.db, row.account_id, row.id, auditor, size=1),
        lambda: audits.delete_audit(books.db, row.account_id, row.id, auditor),
        lambda: close(books, row, auditor, AuditAdvice.NO_DISCHARGE, "Doch nicht"),
    ):
        with pytest.raises(AccountingError) as caught:
            call()
        assert caught.value.status == 409
        books.db.rollback()
    for statement in (
        "UPDATE accounting_audits SET findings = 'x'",
        "DELETE FROM accounting_audit_marks",
        "UPDATE accounting_audit_marks SET state = 'finding'",
        "TRUNCATE accounting_audits CASCADE",
    ):
        with pytest.raises(DBAPIError):
            books.db.execute(text(statement))
        books.db.rollback()
    assert start(books, auditor).closed_at is None


def test_what_happens_after_the_end_changes_no_figure(books: Books, auditor: User) -> None:
    """A later change belongs to the next audit, the amount is only in the report."""
    entry = books.booked("25.00")
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    assert audit_view.mark_figures(books.db, row).checked_amount == Decimal("25.00")
    row = close(books, row, auditor, AuditAdvice.DISCHARGE)
    change(books, entry)
    books.db.commit()
    figures = audit_view.mark_figures(books.db, row)
    assert (figures.checked, figures.to_check, figures.checked_amount) == (1, 0, None)


def test_nobody_closes_over_a_note_they_have_not_seen(books: Books, auditor: User) -> None:
    """The second auditor objects while the first has the dialog open."""
    second = member(books, "Bea Beispiel", "kassenpruefer")
    entry, other = books.booked(), books.booked()
    row = start(books, auditor, second)
    mark(books, row, entry, auditor, CHECKED)
    seen = audit_view.mark_figures(books.db, row).notes
    assert seen == audits.count_notes(books.db, row) == 1
    mark(books, row, other, second, FINDING, "Falsch")

    def finish(version: int) -> AccountingAudit:
        """Closes with the notes a page showed.

        :param version: Their number.
        :return: The audit.
        """
        return audit_report.close_audit(
            books.db,
            books.settings,
            books.group,
            row.id,
            auditor,
            AuditAdvice.DISCHARGE,
            version=version,
        )

    with pytest.raises(AccountingError) as caught:
        finish(seen)
    assert caught.value.status == 409
    assert finish(seen + 1).closed_at is not None


def test_a_report_counts_as_storage_and_outlives_its_auditor(
    books: Books, auditor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the user only takes the link away, the name stays; the club goes with its files."""
    account = books.group.account
    # The last account of an instance cannot be deleted
    create_account(books.db, "Musikverein Musterhausen", [make_user(books.db, "Eva Andere")])
    entry = books.booked()
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    row = close(books, row, auditor, AuditAdvice.DISCHARGE)
    books.db.commit()
    reconcile_all(books.db, file_store(books.settings))
    lines = {line.metric: line.used for line in usage_of(books.db, books.settings, account.id)}
    assert lines[QuotaMetric.STORAGE] >= row.size > 0
    books.db.execute(delete(User).where(User.id == auditor.id))
    books.db.commit()
    row = audits.find_audit(books.db, account.id, row.id)
    assert not row.auditor_ids and row.auditor_names == ("Alex Prüfer",)
    key = row.storage_key
    account.state = AccountState.DELETION
    # The books are kept for ten years, only then the account can go
    move_clock(monkeypatch, date(YEAR + 12, 1, 1))
    books.db.commit()
    delete_account(books.db, books.settings, account, account.name)
    assert not books.db.scalars(select(AccountingAudit)).all()
    assert key is not None and file_store(books.settings).size(key) is None


def test_a_damaged_report_is_not_handed_out(books: Books, auditor: User) -> None:
    """The checksum tells a changed file from the one the auditors closed."""
    entry = books.booked()
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    row = close(books, row, auditor, AuditAdvice.DISCHARGE)
    books.db.commit()
    assert row.storage_key is not None
    file_store(books.settings).write_bytes(row.storage_key, b"%PDF-1.4 anders")
    with pytest.raises(AccountingError) as caught:
        audit_report.report_pdf(books.db, books.settings, books.group, row)
    assert caught.value.status == 409


def test_deleting_an_open_audit_leaves_a_trace(books: Books, auditor: User) -> None:
    """Its auditors may, others not; the log keeps it."""
    entry = books.booked()
    row = start(books, auditor)
    audits.draw_sample(books.db, row.account_id, row.id, auditor, size=1)
    mark(books, row, entry, auditor, QUESTION, "Was ist das?")
    other = member(books, "Chris Andere", "kassenpruefer")
    with pytest.raises(AccountingError) as caught:
        audits.delete_audit(books.db, row.account_id, row.id, other)
    assert caught.value.status == 403
    audits.delete_audit(books.db, row.account_id, row.id, auditor)
    assert not books.db.scalars(select(AccountingAuditMark)).all()
    last = books.db.scalars(
        select(AccountingAuditLog).order_by(AccountingAuditLog.seq.desc()).limit(1)
    ).one()
    assert (last.action, last.data["marks"]) == ("audit_deleted", 1)


def test_who_started_an_audit_deletes_it_only_without_notes(books: Books, auditor: User) -> None:
    """A board member who set it up cannot make an objection vanish."""
    entry = books.booked()
    board = member(books, "Vera Vorstand", "kassenpruefer", "kassier")
    values = audits.AuditValues(books.year.id, [auditor.id])
    row = audits.start_audit(books.db, books.group, board, values)
    assert audits.may_delete(books.db, row, board)
    mark(books, row, entry, auditor, FINDING, "Falsch")
    with pytest.raises(AccountingError) as caught:
        audits.delete_audit(books.db, row.account_id, row.id, board)
    assert caught.value.status == 403


def test_an_auditor_who_becomes_treasurer_is_out(books: Books, auditor: User) -> None:
    """Nobody audits their own bookings; without an auditor left the audit can be deleted."""
    entry = books.booked()
    row = start(books, auditor)
    mark(books, row, entry, auditor, QUESTION, "Was ist das?")
    other = member(books, "Chris Andere", "kassenpruefer")
    assert not audits.may_delete(books.db, row, other)
    membership = books.db.scalars(select(Membership).where(Membership.user_id == auditor.id)).one()
    treasurer = select(GroupRole).where(
        GroupRole.group_id == books.group.id, GroupRole.key == "kassier"
    )
    membership.roles.append(books.db.scalars(treasurer).one())
    books.db.commit()
    for call in (
        lambda: mark(books, row, entry, auditor, CHECKED),
        lambda: audits.draw_sample(books.db, row.account_id, row.id, auditor, size=1),
        lambda: close(books, row, auditor, AuditAdvice.DISCHARGE),
    ):
        with pytest.raises(AccountingError, match="selbst Buchungen") as caught:
            call()
        assert caught.value.status == 403
        books.db.rollback()
    audits.delete_audit(books.db, row.account_id, row.id, other)
    assert not books.db.scalars(select(AccountingAudit)).all()


def test_the_app_admin_does_not_audit(books: Books, auditor: User) -> None:
    """They may enter bookings in every group."""
    auditor.is_admin = True
    books.db.flush()
    assert audits.candidates(books.db, books.group) == []


def test_the_app_admin_of_a_token_does_not_audit(books: Books, auditor: User) -> None:
    """A token stores the right nowhere, but whoever holds it may enter bookings just the same."""
    books.booked()
    row = start(books, auditor)
    assert audits.lock_audit(books.db, row.account_id, row.id, auditor).id == row.id

    auditor.decide_admin(True)

    with pytest.raises(AccountingError) as refused:
        audits.lock_audit(books.db, row.account_id, row.id, auditor)
    assert refused.value.status == 403


# ---- receipts ------------------------------------------------------------------------------


def test_all_receipts_of_the_period_as_zip(books: Books, auditor: User) -> None:
    """Named by number and day, one of two entries once, a missing file and none in the list."""
    first, second, third = books.booked("10.00"), books.booked("20.00"), books.booked("30.00")
    shared = books.document("Rechnung: 1/2.pdf")
    for entry in (first, second):
        link_document(books.db, books.group, entry, shared)
    lost = books.document("weg.pdf")
    link_document(books.db, books.group, second, lost)
    outside = books.booked("40.00", booked_on=date(YEAR, 9, 1))
    link_document(books.db, books.group, outside, books.document("später.pdf"))
    books.db.commit()
    store = file_store(books.settings)
    assert lost.storage_key is not None
    store.delete(lost.storage_key)
    row = start(books, auditor, ends_on=date(YEAR, 6, 30))
    lines = audit_receipts.list_receipts(books.db, row)
    pieces = audit_receipts.stream_zip(
        store, lines, audit_receipts.list_header(), "Die Datei fehlt."
    )
    with zipfile.ZipFile(io.BytesIO(b"".join(pieces))) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert names == [f"0001_{DAY.isoformat()}_Rechnung- 1-2.pdf", "_belege.csv"]
        assert archive.read(names[0]).startswith(b"%PDF")
        table = archive.read("_belege.csv").decode("utf-8-sig").splitlines()
    assert len(table) == 5
    assert "weg.pdf" in table[3] or "weg.pdf" in table[2]
    assert any("Die Datei fehlt." in line for line in table)
    assert third.display_number in table[4] and "Kontoauszug" in table[4]


# ---- end of retention ----------------------------------------------------------------------


def test_an_expired_year_takes_its_audits_along(
    books: Books, auditor: User, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closed audits go with the year, and so does the file of the report."""
    entry = books.booked(direction=EntryDirection.OUT)
    row = start(books, auditor)
    mark(books, row, entry, auditor, CHECKED)
    key = close(books, row, auditor, AuditAdvice.DISCHARGE).storage_key
    locking.lock_until(books.db, settings, books.group, date(YEAR, 12, 31))
    locking.close_year(books.db, books.group, books.year.id, auditor)
    books.db.commit()
    move_clock(monkeypatch, date(YEAR + 12, 1, 1))
    delete_expired_year(books.db, settings, row.account_id, books.year.id, str(YEAR))
    books.db.commit()
    assert not books.db.scalars(select(AccountingAudit)).all()
    assert key is not None and file_store(settings).size(key) is None
