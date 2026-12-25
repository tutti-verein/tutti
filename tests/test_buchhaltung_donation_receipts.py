# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the donation receipts (#700): the three templates, issuing, cancelling, mail, retention.

The wording of the templates is binding, so the tests compare whole sentences.
"""

import hashlib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pymupdf
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, move_clock
from tests.donation_helpers import (
    GIVEN,
    confirm,
    give,
    machine_made,
    make_donation_books,
    make_donor,
    set_up,
    signature,
    text_of,
)
from tests.expense_helpers import join
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.mail import MailError
from tutti.models import (
    AccountingAuditLog,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    AccountingSettings,
    DonationKind,
    DonationOrigin,
    DonationReceiptKind,
    NoticeKind,
    ObjectEvent,
    QuotaMetric,
    ReceiptMail,
    User,
)
from tutti.modules.buchhaltung import (
    audit,
    donation_mail,
    donation_receipts,
    donation_setup,
    donors,
    expiry,
    locking,
)
from tutti.modules.buchhaltung.donation_pdf import amount_words, number_words
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.years import set_opening_balance
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current

MONEY, IN_KIND, WAIVER = DonationKind.MONEY, DonationKind.IN_KIND, DonationKind.EXPENSE_WAIVER
FORM = DonationReceiptKind


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books of a club that may confirm donations.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_donation_books(db_session, settings, monkeypatch)


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer.

    :param books: The books.
    :return: The treasurer.
    """
    return join(books, "Kim Kasse", "kassier")


@pytest.fixture
def erika(books: Books, kim: User) -> AccountingDonor:
    """Creates a donor.

    :param books: The books.
    :param kim: The treasurer.
    :return: The donor.
    """
    return make_donor(books, kim)


@pytest.fixture
def sent(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Sets up a relay that only notes the mails.

    :param settings: Settings of the app.
    :param monkeypatch: Replaces the sending.
    :return: Arguments of every mail.
    """
    settings.smtp_host = "mail.example.org"
    mails: list[tuple[Any, ...]] = []
    monkeypatch.setattr(donation_mail, "send_mail", lambda _settings, *args: mails.append(args))
    return mails


def pdf_text(books: Books, receipt: AccountingDonationReceipt) -> str:
    """Reads the text of an issued receipt.

    :param books: The books.
    :param receipt: The receipt.
    :return: Its text.
    """
    return text_of(donation_receipts.read_pdf(books.settings, receipt))


# ---- templates -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "words"),
    [
        (0, "null"),
        (1, "ein"),
        (16, "sechzehn"),
        (17, "siebzehn"),
        (21, "einundzwanzig"),
        (30, "dreißig"),
        (101, "einhundertein"),
        (1322, "eintausenddreihundertzweiundzwanzig"),
        (1_000_000, "eine Million"),
        (2_001_010, "zwei Millionen eintausendzehn"),
    ],
)
def test_numbers_in_words(number: int, words: str) -> None:
    """As they stand in front of "Euro"."""
    assert number_words(number) == words


def test_amount_in_words() -> None:
    """Cents only when there are any."""
    assert amount_words(Decimal("50.00")) == "fünfzig Euro"
    assert amount_words(Decimal("1.01")) == "ein Euro und ein Cent"


def test_money_gets_the_form_for_money(books: Books, kim: User, erika: AccountingDonor) -> None:
    """Every part the template asks for is there, the receipt fits on one page."""
    receipt = confirm(books, give(books, erika, "1322.50"), kim)
    assert (receipt.kind, receipt.label) == (FORM.MONEY, "ZB-2026-0001")
    content = donation_receipts.read_pdf(books.settings, receipt)
    found = text_of(content)
    for part in (
        "Aussteller (Bezeichnung und Anschrift der steuerbegünstigten Einrichtung) "
        "Stadtkapelle Beispielstadt e. V. Musterweg 1 12345 Beispielstadt",
        "Bestätigung über Geldzuwendungen/Mitgliedsbeitrag im Sinne des § 10b des "
        "Einkommensteuergesetzes an eine der in § 5 Abs. 1 Nr. 9 des Körperschaftsteuergesetzes "
        "bezeichneten Körperschaften, Personenvereinigungen oder Vermögensmassen",
        "Name und Anschrift des Zuwendenden: Erika Beispiel Hauptstraße 5 12345 Beispielstadt",
        "1.322,50 €",
        "eintausenddreihundertzweiundzwanzig Euro und fünfzig Cent",
        "Tag der Zuwendung: 04.05.2026",
        "Es handelt sich um den Verzicht auf Erstattung von Aufwendungen",
        "Wir sind wegen Förderung von Kunst und Kultur nach dem Freistellungsbescheid bzw. nach "
        "der Anlage zum Körperschaftsteuerbescheid des Finanzamtes Beispielstadt, StNr. "
        "12/345/67890, vom 03.05.2024 für den letzten Veranlagungszeitraum 2021 bis 2023",
        "Es wird bestätigt, dass die Zuwendung nur zur Förderung von Kunst und Kultur verwendet "
        "wird.",
        "Es wird bestätigt, dass es sich nicht um einen Mitgliedsbeitrag handelt",
        "Beispielstadt, 20.05.2026",
        "haftet für die entgangene Steuer",
        "länger als 5 Jahre bzw.",
    ):
        assert part in found
    assert "maschinell" not in found
    with pymupdf.open(stream=content) as document:
        assert document.page_count == 1
        # Read-only: everybody may read and print it, nobody may change it
        assert not document.permissions & pymupdf.PDF_PERM_MODIFY
        assert document.permissions & pymupdf.PDF_PERM_PRINT
    assert (receipt.size, receipt.sha256) == (len(content), hashlib.sha256(content).hexdigest())


def test_a_thing_gets_the_form_for_things(books: Books, kim: User, erika: AccountingDonor) -> None:
    """With the exact description, where it comes from and the papers about its value."""
    document = books.document()
    donation = give(
        books,
        erika,
        "750.00",
        IN_KIND,
        origin=DonationOrigin.BUSINESS,
        purchase_price=Decimal("2400.00"),
        document_id=document.id,
    )
    receipt = confirm(books, donation, kim)
    found = pdf_text(books, receipt)
    assert receipt.kind == FORM.IN_KIND
    for part in (
        "Bestätigung über Sachzuwendungen",
        "Wert der Zuwendung",
        "Tenorhorn in B, Seriennummer 4711",
        "Alter: 12 Jahre, Zustand: gut, Kaufpreis: 2.400,00 €, Wertermittlung: Schätzung",
        "aus dem Betriebsvermögen",
        "Geeignete Unterlagen, die zur Wertermittlung gedient haben",
    ):
        assert part in found
    for part in ("Verzicht auf Erstattung", "Mitgliedsbeitrag handelt", "Privatvermögen"):
        assert part not in found


def test_several_gifts_share_a_collective_receipt(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """Three donations of a year: all with day and kind in the list; a thing gets its own."""
    give(books, erika, "100.00", day=date(YEAR, 2, 3))
    give(books, erika, "23.45", WAIVER, date(YEAR, 3, 4))
    give(books, erika, "50.00", day=date(YEAR, 5, 4))
    give(books, erika, "750.00", IN_KIND)
    give(books, erika, "9.00", WAIVER, date(YEAR - 1, 12, 31))
    result = donation_receipts.issue_year(books.db, books.settings, books.group, YEAR, kim)
    books.db.commit()
    assert [(row.kind, row.amount) for row in result.receipts] == [
        (FORM.COLLECTIVE, Decimal("173.45")),
        (FORM.IN_KIND, Decimal("750.00")),
    ]
    assert (result.skipped, result.remaining) == ([], 0)
    found = pdf_text(books, result.receipts[0])
    for part in (
        "Sammelbestätigung über Geldzuwendungen/Mitgliedsbeiträge",
        "01.01.2026 – 20.05.2026",
        "keine weiteren Bestätigungen, weder formelle Zuwendungsbestätigungen noch",
        "Verzicht auf Erstattung von Aufwendungen handelt, ist der Anlage",
        "Anlage zur Sammelbestätigung",
        "03.02.2026 Geldzuwendung nein 100,00 €",
        "04.03.2026 Geldzuwendung ja 23,45 €",
        "04.05.2026 Geldzuwendung nein 50,00 €",
        "Gesamtsumme: 173,45 €",
    ):
        assert part in found
    # Nothing is left, so a second run issues none
    again = donation_receipts.issue_year(books.db, books.settings, books.group, YEAR, kim)
    assert again.receipts == []


def test_wording_for_a_finding_after_60a(books: Books, kim: User, erika: AccountingDonor) -> None:
    """A young club has no exemption yet, its receipts name the finding."""
    set_up(books, notice_kind=NoticeKind.STATUTES, notice_period="", fees_deductible=True)
    found = pdf_text(books, confirm(books, give(books, erika), kim))
    assert (
        "vom Finanzamt Beispielstadt, StNr. 12/345/67890, mit Bescheid vom 03.05.2024 nach § 60a "
        "AO gesondert festgestellt. Wir fördern nach unserer Satzung die Zwecke „Förderung von "
        "Kunst und Kultur“." in found
    )
    assert "Freistellungsbescheid bzw." not in found
    assert "Mitgliedsbeitrag handelt" not in found


def test_long_texts_still_fit_on_one_page(books: Books, kim: User, erika: AccountingDonor) -> None:
    """The type gets smaller instead of a second page."""
    set_up(books, purposes="von " + "Kunst und Kultur sowie Jugendhilfe " * 11)
    texts = {"description": "Tenorhorn " * 29, "valuation": "Gutachten " * 29}
    receipt = confirm(books, give(books, erika, "750.00", IN_KIND, **texts), kim)
    with pymupdf.open(stream=donation_receipts.read_pdf(books.settings, receipt)) as document:
        assert document.page_count == 1
        lowest = max(block[3] for block in document[0].get_text("blocks"))
        assert lowest < document[0].rect.height - 30
        assert "§ 63 Abs. 5 AO" in document[0].get_text()


@pytest.mark.parametrize("kind", FORM)
def test_samples_are_marked_and_not_stored(books: Books, kind: DonationReceiptKind) -> None:
    """Every template can be looked at before the first real receipt."""
    found = text_of(
        donation_receipts.sample(books.db, books.settings, books.group.account_id, kind)
    )
    assert "MUSTER" in found and "Beispielstadt" in found
    assert books.db.scalars(select(AccountingDonationReceipt)).all() == []


def test_machine_made_receipts_name_the_tax_office(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """With the picture of the signature and the day the tax office was told."""
    machine_made(books)
    receipt = confirm(books, give(books, erika), kim)
    assert receipt.machine_made
    found = pdf_text(books, receipt)
    assert "Kim Kasse, Kassier" in found
    assert "wurde dem Finanzamt Beispielstadt am 07.01.2025 angezeigt." in found
    donation_setup.remove_signature(books.db, books.settings, books.group.account_id)
    books.db.commit()
    assert not confirm(books, give(books, erika), kim).machine_made


@pytest.mark.parametrize("kind", [DonationKind.IN_KIND, DonationKind.EXPENSE_WAIVER])
def test_only_money_goes_without_a_signature_by_hand(
    books: Books, kim: User, erika: AccountingDonor, kind: DonationKind
) -> None:
    """R 10b.1 Abs. 4 Satz 3 EStR leaves out things and waived expenses."""
    machine_made(books)
    receipt = confirm(books, give(books, erika, kind=kind), kim)
    assert not receipt.machine_made
    assert "maschinell erstellt" not in pdf_text(books, receipt)


def test_the_specimen_shows_the_signature_only_to_who_may_see_it(books: Books) -> None:
    """Whoever only reads the books gets the one with an empty line."""
    machine_made(books)
    account_id, money = books.group.account_id, DonationReceiptKind.MONEY
    for allowed in (False, True):
        found = donation_receipts.sample(
            books.db, books.settings, account_id, money, with_signature=allowed
        )
        assert ("maschinell erstellt" in text_of(found)) is allowed


# ---- who may get one -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"city": ""}, "Anschrift des Vereins"),
        ({"purposes": ""}, "Zwecke"),
        ({"notice_date": None}, "Bescheids"),
        ({"notice_period": ""}, "Veranlagungszeitraum"),
        # Five years to the day: 19 May 2021 ended yesterday
        ({"notice_date": date(YEAR - 5, 5, 19)}, "zu alt"),
        ({"notice_kind": NoticeKind.STATUTES, "notice_date": date(YEAR - 3, 5, 19)}, "zu alt"),
    ],
)
def test_a_club_that_may_not_confirm_is_told_why(
    books: Books, kim: User, erika: AccountingDonor, changes: dict[str, Any], reason: str
) -> None:
    """Whoever issues a wrong receipt is liable, so Tutti refuses."""
    donation = give(books, erika)
    set_up(books, **changes)
    with pytest.raises(AccountingError, match=reason):
        confirm(books, donation, kim)
    with pytest.raises(AccountingError, match=reason):
        donation_receipts.issue_year(books.db, books.settings, books.group, YEAR, kim)


def test_the_last_day_of_a_notice_counts(books: Books, kim: User, erika: AccountingDonor) -> None:
    """And the page warns half a year ahead."""
    set_up(books, notice_date=date(YEAR - 5, 5, 20))
    row = donation_setup.read_setup(books.db, books.group.account_id).donations
    assert donation_setup.valid_until(row) == date(YEAR, 5, 20)
    assert donation_setup.expires_soon(row)
    confirm(books, give(books, erika), kim)


def test_only_nonprofit_clubs_confirm(books: Books, kim: User, erika: AccountingDonor) -> None:
    """The switch of the setup counts."""
    books.db.get_one(AccountingSettings, books.group.account_id).nonprofit = False
    books.db.commit()
    with pytest.raises(AccountingError, match="gemeinnützig"):
        confirm(books, give(books, erika), kim)


def test_what_is_missing_is_skipped_with_a_reason(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """No address and money that was not booked; the others still get theirs."""
    homeless = make_donor(books, kim, "Olga Ohne", street="", postal_code="", city="")
    give(books, homeless)
    give(books, erika, "10.00", entry_id=None)
    give(books, erika, "20.00")
    result = donation_receipts.issue_year(books.db, books.settings, books.group, YEAR, kim)
    assert [row.kind for row in result.receipts] == [FORM.MONEY]
    assert [(row.donor.name, row.reason) for row in result.skipped] == [
        ("Erika Beispiel", "Der Geldeingang ist noch nicht gebucht."),
        ("Olga Ohne", "Die Anschrift des Spenders ist nicht vollständig."),
    ]


def test_a_country_shows_only_abroad(books: Books, kim: User) -> None:
    """Germany goes without saying."""
    at_home = make_donor(books, kim, country="Deutschland")
    abroad = make_donor(books, kim, "Franz Beispiel", country="Österreich")
    assert donation_receipts.donor_lines(at_home)[-1] == "12345 Beispielstadt"
    assert donation_receipts.donor_lines(abroad)[-1] == "Österreich"


# ---- issued means fixed --------------------------------------------------------------------


def test_an_issued_receipt_cannot_be_changed(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """Not in the database either; name and address stay as they were."""
    db = books.db
    receipt = confirm(books, give(books, erika), kim)
    for statement in (
        "UPDATE accounting_donation_receipts SET amount = 1",
        "UPDATE accounting_donation_receipts SET donor_name = 'x'",
        "UPDATE accounting_donation_receipts SET sha256 = 'x'",
        "DELETE FROM accounting_donation_receipt_items",
        "DELETE FROM accounting_donation_receipts",
        "TRUNCATE accounting_donation_receipts CASCADE",
    ):
        with pytest.raises(DatabaseError), db.begin_nested():
            db.execute(text(statement))
    values = donors.DonorValues("Erika Neu", "Neue Straße 1", "11111", "Neustadt")
    donors.update_donor(db, books.group.account_id, erika.id, values, kim)
    db.commit()
    db.refresh(receipt)
    assert (receipt.donor_name, receipt.donor_city) == ("Erika Beispiel", "Beispielstadt")


def test_a_changed_file_is_noticed(books: Books, kim: User, erika: AccountingDonor) -> None:
    """The checksum is compared with every download."""
    receipt = confirm(books, give(books, erika), kim)
    file_store(books.settings).write_bytes(receipt.storage_key, b"%PDF-1.4 changed")
    with pytest.raises(AccountingError, match="verändert"):
        donation_receipts.read_pdf(books.settings, receipt)


def test_a_cancelled_receipt_stays_and_is_replaced(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """The next one gets a new number and names it; the log proves both."""
    db, group = books.db, books.group
    donation = give(books, erika)
    first = confirm(books, donation, kim)
    seen = donation.change_seq
    with pytest.raises(AccountingError) as failed:
        donation_receipts.cancel(db, group, first.id, " ", kim)
    assert failed.value.field == "reason"
    donation_receipts.cancel(db, group, first.id, "falsche Anschrift", kim)
    db.commit()
    db.refresh(donation)
    assert donation.change_seq > seen
    with pytest.raises(AccountingError, match="schon storniert"):
        donation_receipts.cancel(db, group, first.id, "noch einmal", kim)
    with pytest.raises(DatabaseError), db.begin_nested():
        db.execute(text("UPDATE accounting_donation_receipts SET cancelled_at = NULL"))

    second = confirm(books, donation, kim)
    assert (second.label, second.replaces_id) == ("ZB-2026-0002", first.id)
    assert "Nr. ZB-2026-0002 (ersetzt ZB-2026-0001)" in pdf_text(books, second)
    assert donation_receipts.replaced_by(db, first) == [second]
    assert donation_receipts.filename(first) == "ZB-2026-0001-storniert.pdf"
    log = db.scalars(
        select(AccountingAuditLog)
        .where(AccountingAuditLog.object_kind == audit.RECEIPT_KIND)
        .order_by(AccountingAuditLog.seq)
    ).all()
    assert [(row.action, row.label) for row in log] == [
        ("receipt_issued", "ZB-2026-0001"),
        ("receipt_cancelled", "ZB-2026-0001"),
        ("receipt_issued", "ZB-2026-0002"),
    ]
    assert log[2].data["sha256"] == second.sha256
    assert "Erika" not in str([row.data for row in log])


def test_receipts_are_listed_and_printed_together(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """A search finds number and name; the file for printing leaves cancelled ones out."""
    db, account_id = books.db, books.group.account_id
    cancelled = confirm(books, give(books, erika), kim)
    donation_receipts.cancel(db, books.group, cancelled.id, "Fehler", kim)
    confirm(books, give(books, erika), kim)
    confirm(books, give(books, make_donor(books, kim, "Olga Beispiel")), kim)

    def found(**wanted: Any) -> list[str]:
        """Reads the numbers of the matching receipts."""
        return [row.label for row in donation_receipts.list_receipts(db, account_id, **wanted).rows]

    assert found(year=YEAR) == ["ZB-2026-0003", "ZB-2026-0002", "ZB-2026-0001"]
    assert found(text="olga") == found(text="zb-2026-0003") == ["ZB-2026-0003"]
    assert found(year=YEAR - 1) == []
    merged = donation_receipts.merged_pdf(db, books.settings, account_id, YEAR)
    assert merged is not None
    with pymupdf.open(stream=merged) as document:
        assert document.page_count == 2
    assert donation_receipts.merged_pdf(db, books.settings, account_id, YEAR - 1) is None


def test_receipts_count_in_the_storage(books: Books, kim: User, erika: AccountingDonor) -> None:
    """The counter and the nightly sum agree."""
    db, account = books.db, books.group.account
    before = current(db, account.id, QuotaMetric.STORAGE)
    receipt = confirm(books, give(books, erika), kim)
    after = current(db, account.id, QuotaMetric.STORAGE)
    assert after - before == receipt.size
    assert storage_total(db, file_store(books.settings), account.id) == after


def test_receipts_of_another_club_are_unknown(
    books: Books, kim: User, erika: AccountingDonor
) -> None:
    """The id alone is not enough."""
    receipt = confirm(books, give(books, erika), kim)
    with pytest.raises(UnknownObjectError):
        donation_receipts.find_receipt(books.db, kim.id, receipt.id)


# ---- signature -----------------------------------------------------------------------------


def test_a_new_signature_replaces_the_old_file(books: Books) -> None:
    """Only a picture is taken; the former file goes with the commit."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    machine_made(books)
    row, store = donation_setup.read_setup(db, account_id).donations, file_store(settings)
    old = row.signature_key
    assert old is not None and store.size(old)
    donation_setup.store_signature(db, settings, account_id, signature())
    db.commit()
    assert row.signature_key != old and store.size(old) is None
    fake = signature()
    fake.write(b"nonsense")
    fake.seek(0)
    with pytest.raises(AccountingError) as failed:
        donation_setup.store_signature(db, settings, account_id, fake)
    assert failed.value.field == "signature"


# ---- mail ----------------------------------------------------------------------------------


def test_only_machine_made_receipts_go_by_mail(
    books: Books, kim: User, erika: AccountingDonor, sent: list[tuple[Any, ...]]
) -> None:
    """One that needs a signature by hand is refused."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    by_hand = confirm(books, give(books, erika), kim)
    with pytest.raises(AccountingError, match="Unterschrift von Hand"):
        donation_receipts.queue_mail(db, settings, account_id, by_hand.id)
    machine_made(books)
    receipt = confirm(books, give(books, erika), kim)
    with pytest.raises(AccountingError) as failed:
        donation_receipts.queue_mail(
            db, settings, account_id, receipt.id, "a@example.org, b@example.org"
        )
    assert failed.value.field == "email"
    donation_receipts.queue_mail(db, settings, account_id, receipt.id)
    db.commit()

    now = datetime.now(UTC)
    assert donation_mail.send_receipt_mails(db, settings, now) == 1
    assert donation_mail.send_receipt_mails(db, settings, now) == 0
    db.refresh(receipt)
    assert (receipt.mail_state, receipt.mail_to) == (ReceiptMail.SENT, "erika@example.org")
    to, subject, body, attachments = sent[0]
    assert to == "erika@example.org"
    assert subject == ("Zuwendungsbestätigung ZB-2026-0002 von Stadtkapelle Beispielstadt e. V.")
    assert "Guten Tag Erika Beispiel" in body
    assert attachments[0].filename == "ZB-2026-0002.pdf"
    assert hashlib.sha256(attachments[0].content).hexdigest() == receipt.sha256
    events = db.scalars(
        select(ObjectEvent).where(ObjectEvent.event == "receipt_mailed").order_by(ObjectEvent.seq)
    ).all()
    assert len(events) == 1 and "example.org" not in str(events[0].data)


def test_a_mail_is_tried_three_times(
    books: Books,
    kim: User,
    erika: AccountingDonor,
    sent: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once a round; then the treasurer sees that it failed."""
    db, settings = books.db, books.settings

    def refuse(*_args: Any) -> None:
        """Fails like a relay that is down."""
        raise MailError("down")

    monkeypatch.setattr(donation_mail, "send_mail", refuse)
    machine_made(books)
    receipt = confirm(books, give(books, erika), kim)
    donation_receipts.queue_mail(db, settings, books.group.account_id, receipt.id)
    db.commit()
    now = datetime.now(UTC)
    for tries, state in ((1, "queued"), (2, "queued"), (3, "failed"), (3, "failed")):
        now += timedelta(minutes=10)
        assert donation_mail.send_receipt_mails(db, settings, now) == 0
        db.refresh(receipt)
        assert (receipt.mail_tries, receipt.mail_state) == (tries, state)


def test_send_all_leaves_out_who_has_no_address(
    books: Books, kim: User, erika: AccountingDonor, sent: list[tuple[Any, ...]]
) -> None:
    """And what was sent already; a cancelled one leaves the queue."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    machine_made(books)
    first = confirm(books, give(books, erika), kim)
    confirm(books, give(books, make_donor(books, kim, "Olga Ohne", email="")), kim)
    assert donation_receipts.count_unsent(db, account_id, YEAR) == 1
    assert donation_receipts.queue_year(db, settings, account_id, YEAR) == (1, 1)
    donation_receipts.cancel(db, books.group, first.id, "Fehler", kim)
    db.commit()
    assert donation_mail.send_receipt_mails(db, settings, datetime.now(UTC)) == 0
    assert donation_receipts.queue_year(db, settings, account_id, YEAR) == (0, 1)


# ---- retention -----------------------------------------------------------------------------


def test_everything_a_kept_receipt_replaced_is_kept(
    books: Books, kim: User, erika: AccountingDonor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The third one was issued a year later, so the first two stay with it."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    donation, chain = give(books, erika), []
    for day in (GIVEN, GIVEN, date(YEAR + 1, 2, 1)):
        move_clock(monkeypatch, max(day, date(YEAR, 12, 1)))
        chain.append(confirm(books, donation, kim).id)
        donation_receipts.cancel(db, books.group, chain[-1], "Fehler", kim)
        db.commit()
    set_opening_balance(db, books.year, books.cash, Decimal("0.00"))
    locking.lock_until(db, settings, books.group, date(YEAR, 12, 31))
    locking.close_year(db, books.group, books.year.id)
    db.commit()
    move_clock(monkeypatch, date(YEAR + 11, 1, 2))
    expiry.delete_expired_year(db, settings, account_id, books.year.id, str(YEAR))
    db.commit()
    left = db.scalars(
        select(AccountingDonationReceipt.id).order_by(AccountingDonationReceipt.number)
    ).all()
    assert left == chain


def test_receipts_are_kept_for_ten_years_from_their_issue(
    books: Books,
    kim: User,
    erika: AccountingDonor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One issued in the next year outlives the fiscal year of its donation."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    early, late = give(books, erika, "10.00"), give(books, erika, "20.00")
    first = confirm(books, early, kim)
    move_clock(monkeypatch, date(YEAR + 1, 2, 1))
    second = confirm(books, late, kim)
    set_opening_balance(db, books.year, books.cash, Decimal("0.00"))
    db.commit()
    retention = expiry.books_retention(db, account_id)
    assert retention is not None and retention.until == date(YEAR + 11, 12, 31)
    locking.lock_until(db, settings, books.group, date(YEAR, 12, 31))
    locking.close_year(db, books.group, books.year.id)
    db.commit()
    ids = {name: row.id for name, row in (("early", early), ("late", late), ("first", first))}
    second_id, key = second.id, first.storage_key

    move_clock(monkeypatch, date(YEAR + 11, 1, 2))
    expiry.delete_expired_year(db, settings, account_id, books.year.id, str(YEAR))
    db.commit()
    db.expire_all()
    assert db.get(AccountingDonationReceipt, ids["first"]) is None
    assert db.get(AccountingDonation, ids["early"]) is None
    assert file_store(settings).size(key) is None
    kept = db.get_one(AccountingDonation, ids["late"])
    assert kept.entry_id is None and kept.donor is not None
    assert donation_receipts.read_pdf(settings, db.get_one(AccountingDonationReceipt, second_id))
