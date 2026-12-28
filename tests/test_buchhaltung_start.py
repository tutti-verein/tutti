# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start page, the figures and the search of the books (#705).

Every task on the start page has to lead to a list with exactly the entries that were counted. A
member without the read permission only sees where their own claims stand. Names and numbers are
invented.
"""

import re
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_books, move_clock
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_user
from tests.helpers import log_in
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingBankImport,
    AccountingBankTransaction,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonor,
    AccountingExpenseClaim,
    AccountingProposal,
    BankFileFormat,
    DonationKind,
    DonationReceiptKind,
    EntryDirection,
    ExpenseStatus,
    ProposalStatus,
    Role,
    Sphere,
    User,
)
from tutti.modules.buchhaltung import journal, stats
from tutti.modules.buchhaltung.amount_search import read_span
from tutti.modules.buchhaltung.documents import link_document
from tutti.modules.buchhaltung.own_tile import personal_tiles
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.todo import PATHS, TaskKind

HOME = "/g/beispiel"
BASE = f"{HOME}/accounting"
API = "/api/v1/g/beispiel/accounting"
FIGURE = re.compile(
    r'<a class="nw-figure" href="([^"]+)"><span class="nw-figure-value">(\d+)</span>'
)


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books and stops the clock in their year, three months after ``DAY``.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    today = DAY + timedelta(days=90)
    move_clock(monkeypatch, today)
    for module in (journal, stats):
        monkeypatch.setattr(module, "today", lambda: today)
    return make_books(db_session, settings)


def sign_in(client: TestClient, books: Books, *roles: str) -> User:
    """Logs a member of the group in.

    :param client: Test client.
    :param books: The books.
    :param roles: Keys of the further roles.
    :return: The member.
    """
    user = make_user(books.db, "Kim Beispiel")
    add_member(books.db, books.group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, books.settings)
    return user


def add_claim(books: Books, user: User, status: ExpenseStatus, purpose: str) -> None:
    """Writes an expense claim.

    :param books: The books.
    :param user: Who paid.
    :param status: Where it stands.
    :param purpose: What for.
    """
    books.db.add(
        AccountingExpenseClaim(
            account_id=books.group.account_id,
            number=int(uuid.uuid4()) % 90000 + 1,
            user_id=user.id,
            member_name=user.display_name,
            status=status,
            amount=Decimal("12.00"),
            spent_on=DAY,
            purpose=purpose,
            storage_key=f"test/{uuid.uuid4()}.pdf",
            filename="bon.pdf",
            content_type="application/pdf",
            size=1,
        )
    )
    books.db.flush()


def add_donation(books: Books, name: str, amount: str, number: int | None = None) -> None:
    """Writes a donation, with a receipt when it gets a number.

    :param books: The books.
    :param name: Who gave it.
    :param amount: The amount.
    :param number: Number of its receipt.
    """
    mine = {"account_id": books.group.account_id}
    donor = AccountingDonor(**mine, name=name)
    books.db.add(donor)
    books.db.flush()
    gift = AccountingDonation(
        **mine, donor_id=donor.id, kind=DonationKind.MONEY, amount=Decimal(amount), donated_on=DAY
    )
    books.db.add(gift)
    books.db.flush()
    if number is None:
        return
    receipt = AccountingDonationReceipt(
        **mine,
        year=YEAR,
        number=number,
        kind=DonationReceiptKind.MONEY,
        donor_id=donor.id,
        donor_name=name,
        donor_street="Beispielweg 1",
        donor_postal_code="12345",
        donor_city="Beispielstadt",
        amount=gift.amount,
        period_start=DAY,
        period_end=DAY,
        issued_on=DAY,
        storage_key="test/bestaetigung.pdf",
        size=1,
        sha256="0" * 64,
    )
    books.db.add(receipt)
    books.db.flush()
    books.db.add(AccountingDonationReceiptItem(**mine, receipt_id=receipt.id, donation_id=gift.id))
    books.db.flush()


def add_waiting(books: Books, member: User) -> None:
    """Puts one or two of everything into the books that waits, and as much that does not.

    :param books: The books.
    :param member: Who handed the expense claims in.
    """
    mine = {"account_id": books.group.account_id}
    books.draft("5.00", text="Entwurf A")
    # An open month from long ago; the draft above lies in it too
    books.booked("6.00", text="Ohne Beleg")
    with_receipt = books.booked("7.00", text="Mit Beleg")
    link_document(books.db, books.group, with_receipt, books.document("gebucht.pdf"))
    # Neither can get a receipt any more
    wrong = books.booked("8.00", text="Falsch")
    reverse_entry(books.db, books.group, wrong, DAY, "Doppelt")
    books.document("eingang.pdf")
    for status in ExpenseStatus:
        add_claim(books, member, status, f"Auslage {status.value}")
    for status in ProposalStatus:
        books.db.add(
            AccountingProposal(
                **mine,
                group_id=books.group.id,
                source_kind="noten.score_set",
                source_id=uuid.uuid4(),
                direction=EntryDirection.OUT,
                amount=Decimal("9.00"),
                occurred_on=DAY,
                text=f"Kauf {status.value}",
                status=status,
                entry_id=with_receipt.id
                if status in (ProposalStatus.ACCEPTED, ProposalStatus.CHANGED)
                else None,
            )
        )
    statement = AccountingBankImport(
        **mine,
        money_account_id=books.bank.id,
        document_id=books.document("auszug.csv.pdf").id,
        file_format=BankFileFormat.CSV,
        starts_on=DAY,
        ends_on=DAY,
        turnover=Decimal("-9.00"),
        transaction_count=1,
        duplicate_count=0,
        ignored_count=0,
    )
    books.db.add(statement)
    books.db.flush()
    books.db.add(
        AccountingBankTransaction(
            **mine,
            money_account_id=books.bank.id,
            import_id=statement.id,
            position=1,
            booked_on=DAY,
            amount=Decimal("-9.00"),
            counterparty="Umsatz offen",
            fingerprint="0" * 64,
        )
    )
    books.db.commit()


# ---- what waits ----------------------------------------------------------------------------


# What each list has to show, and nothing else of the names below
EXPECTED = {
    TaskKind.OPEN_EXPENSES: {"Auslage submitted", "Auslage question", "Auslage second_approval"},
    TaskKind.EXPENSES_TO_PAY: {"Auslage approved", "Auslage handed_over"},
    TaskKind.OPEN_PROPOSALS: {"Kauf open"},
    TaskKind.CHANGED_PROPOSALS: {"Kauf changed"},
    TaskKind.OPEN_BANK_TRANSACTIONS: {"Umsatz offen"},
    TaskKind.UNLINKED_DOCUMENTS: {"eingang.pdf"},
    TaskKind.DRAFTS: {"Entwurf A"},
    TaskKind.ENTRIES_WITHOUT_DOCUMENT: {"Ohne Beleg"},
}
NAMES = re.compile(
    r"Auslage [a-z_]+|Kauf [a-z]+|Umsatz offen|eingang\.pdf|gebucht\.pdf|Entwurf A|Ohne Beleg"
    r"|Mit Beleg|Falsch"
)


def listed(page: str) -> set[str]:
    """Finds the names of ``add_waiting`` in the lists of a page.

    :param page: The page.
    :return: The names inside ``strong``, table cells and links of the rows.
    """
    found = re.findall(r"<(?:strong|a)[^>]*>([^<]+)</(?:strong|a)>", page)
    return {text.strip() for text in found if NAMES.fullmatch(text.strip())}


def test_every_task_leads_to_exactly_what_it_counted(client: TestClient, books: Books) -> None:
    """The figure of a task is the length of the list behind its link."""
    member = sign_in(client, books, "kassier")
    add_waiting(books, member)
    figures = dict(FIGURE.findall(client.get(BASE).text.replace("&amp;", "&")))
    shown = {
        kind: int(figures[BASE + PATHS[kind]]) for kind in TaskKind if BASE + PATHS[kind] in figures
    }
    assert shown == {kind: len(names) for kind, names in EXPECTED.items()} | {
        TaskKind.OVERDUE_MONTHS: 1
    }
    for kind, names in EXPECTED.items():
        assert listed(client.get(BASE + PATHS[kind]).text) == names, kind

    months = client.get(BASE + PATHS[TaskKind.OVERDUE_MONTHS]).text
    assert months.count("überfällig</span>") == 1
    assert months.count("<strong>01.") == 1
    assert client.get(f"{BASE}/locking").text.count("<strong>01.") > 1


def test_nothing_to_do_shows_no_list(client: TestClient, books: Books) -> None:
    """Without anything that waits the section is missing."""
    sign_in(client, books, "kassier")
    page = client.get(BASE).text
    assert "Zu erledigen" not in page
    assert 'action="/g/beispiel/accounting/search"' in page


def test_the_api_names_the_same_tasks(
    app: FastAPI, client: TestClient, books: Books, settings: Settings
) -> None:
    """Kind, count and page of every task, the limit beside them."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    member = api_member(books.db, books.group, extra_roles=("kassier",))
    add_waiting(books, member.user)
    answer = client.get(f"{API}/overview", headers=bearer(idp.token()))
    assert answer.status_code == 200, answer.text
    found = answer.json()
    assert {row["kind"]: row["count"] for row in found["tasks"]} == {
        kind.value: len(names) for kind, names in EXPECTED.items()
    } | {"overdue_months": 1}
    assert all(row["path"] == BASE + PATHS[TaskKind(row["kind"])] for row in found["tasks"])
    limit = found["commercial_limit"]
    assert (limit["income"], Decimal(limit["rest"])) == ("0.00", Decimal(limit["limit"]))


# ---- figures -------------------------------------------------------------------------------


def test_the_limit_says_how_much_is_left(books: Books) -> None:
    """Rounded down below the limit, named differently above it, and only for a nonprofit club."""
    [figure] = stats.overview_figures(books.db, books.group)
    assert (figure.key, figure.value) == ("buchhaltung.tax_limit", 50000)
    books.booked(
        "49999.50",
        books.line("40450", "49999.50", sphere=Sphere.COMMERCIAL),
        direction=EntryDirection.IN,
    )
    [figure] = stats.overview_figures(books.db, books.group)
    assert (figure.value, figure.label) == (0, "bis zur Steuergrenze 2026")
    books.booked(
        "100.00",
        books.line("40450", "100.00", sphere=Sphere.COMMERCIAL),
        direction=EntryDirection.IN,
    )
    [figure] = stats.overview_figures(books.db, books.group)
    assert (figure.value, figure.label) == (99, "über der Steuergrenze 2026")
    settings_of(books.db, books.group.account_id).nonprofit = False
    books.db.flush()
    assert stats.overview_figures(books.db, books.group) == []


def test_the_statistics_only_count(books: Books) -> None:
    """Numbers of the year, no amounts, and nothing of another year."""
    member = make_user(books.db, "Kim Beispiel")
    add_member(books.db, books.group, member, Role.MEMBER)
    add_waiting(books, member)
    add_donation(books, "Petra Muster", "50.00")
    books.db.query(AccountingDonation).one().donated_on = date(YEAR - 1, 12, 31)
    add_donation(books, "Paul Muster", "50.00")
    values = stats.stat_snapshot(books.db, books.group)
    assert values == {
        "buchhaltung.entries_year": 4,
        "buchhaltung.documents": 3,
        "buchhaltung.expenses_year": len(ExpenseStatus),
        "buchhaltung.donations_year": 1,
    }
    assert set(values) == {figure.key for figure in stats.STAT_FIGURES}


# ---- tile of the member --------------------------------------------------------------------


def test_a_member_sees_where_their_own_claims_stand(client: TestClient, books: Books) -> None:
    """The tile counts the own open claims, the page shows no way into the books of the club."""
    member = sign_in(client, books)
    other = make_user(books.db, "Toni Beispiel")
    add_member(books.db, books.group, other, Role.MEMBER)
    add_claim(books, other, ExpenseStatus.SUBMITTED, "Fremd")
    add_claim(books, member, ExpenseStatus.REIMBURSED, "Fertig")
    books.db.commit()
    context = load_group_context(books.group.slug, member, books.db)
    assert personal_tiles(books.db, context) == []

    for status in (ExpenseStatus.SUBMITTED, ExpenseStatus.QUESTION, ExpenseStatus.APPROVED):
        add_claim(books, member, status, "Offen")
    books.db.commit()
    [tile] = personal_tiles(books.db, context)
    assert tile.label == "Meine Auslagen (3)"
    assert tile.description == "1 Rückfrage an dich · 1 wartet auf Freigabe · 1 wird ausgezahlt"
    page = client.get(HOME).text
    assert "Meine Auslagen" in page
    assert f'href="{BASE}"' not in page


# ---- search --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("50", "50.00", "50.00"),
        ("-1.234,56 €", "1234.56", "1234.56"),
        ("~50", "47.50", "52.50"),
        ("ca. 1.000", "950.00", "1050.00"),
        ("Ca 10", "9.00", "11.00"),
        # At least one euro around it, but never down to nothing
        ("≈ 0,50", "0.01", "1.50"),
    ],
)
def test_amounts_are_read_the_way_people_type_them(text: str, low: str, high: str) -> None:
    """Exact ones and rough ones."""
    span = read_span(text)
    assert span is not None
    assert (span.low, span.high) == (Decimal(low), Decimal(high))


@pytest.mark.parametrize("text", ["", "~", "Noten", "ca. Mai", "0", "1,234", "999999999999", "NaN"])
def test_other_texts_are_no_amount(text: str) -> None:
    """They only search the texts."""
    assert read_span(text) is None


def test_the_search_finds_all_three_kinds(client: TestClient, books: Books) -> None:
    """By amount, roughly, by name, by the number of an invoice and of a donation receipt."""
    sign_in(client, books, "kassier")
    books.booked(
        "49.90", text="Saiten", counterparty="Musikhaus Beispiel", external_reference="RE-4711"
    )
    books.document("saiten.pdf", amount=Decimal("49.90"), issuer="Musikhaus Beispiel")
    add_donation(books, "Petra Muster", "50.00", number=7)
    books.db.commit()

    def found(q: str) -> list[str]:
        """Searches and lists the hits.

        :param q: Search text.
        :return: Which of the three were found.
        """
        page = client.get(f"{BASE}/search", params={"q": q})
        assert page.status_code == 200
        return [
            name for name in ("Saiten", "saiten.pdf", "Petra Muster") if f">{name}<" in page.text
        ]

    assert found("49,90") == ["Saiten", "saiten.pdf"]
    assert found("~50") == ["Saiten", "saiten.pdf", "Petra Muster"]
    assert found("musikhaus") == ["Saiten", "saiten.pdf"]
    assert found("4711") == ["Saiten"]
    assert found(f"ZB-{YEAR}-0007") == ["Petra Muster"]
    assert found("Posaune") == []
    page = client.get(f"{BASE}/search", params={"q": "49,90"}).text
    assert f'href="{BASE}/search?q=~49%2C90"' in page
    assert "Was suchst du?" in client.get(f"{BASE}/search").text


def test_a_long_result_leads_to_the_full_list(client: TestClient, books: Books) -> None:
    """The page shows the newest, the link the same search in the journal of all years."""
    sign_in(client, books, "kassier")
    for number in range(11):
        books.booked("3.00", text=f"Porto {number}")
    books.db.commit()
    page = client.get(f"{BASE}/search", params={"q": "Porto"}).text
    assert "Buchungen (11)" in page
    assert len(re.findall(r"<strong>Porto \d+</strong>", page)) == 10
    link = f"{BASE}/entries?year=all&q=Porto"
    assert link in page.replace("&amp;", "&")
    assert "11 Buchungen" in client.get(link).text


def test_the_search_stays_in_the_books_of_the_club(
    app: FastAPI, client: TestClient, books: Books, settings: Settings
) -> None:
    """Nothing of another club is found, and a plain member may not search at all."""
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, settings, "fremd", other)
    foreign.booked("49.90", text="Fremde Saiten")
    foreign.document("fremd.pdf", amount=Decimal("49.90"))
    add_donation(foreign, "Fremder Spender", "49.90", number=1)
    books.db.commit()
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(books.db, books.group, extra_roles=("kassier",))
    headers = bearer(idp.token())
    for q in ("49,90", "Fremd", "ZB-"):
        found: dict[str, Any] = client.get(f"{API}/search", params={"q": q}, headers=headers).json()
        totals = [found[f"{kind}_total"] for kind in ("entries", "documents", "donations")]
        assert totals == [0, 0, 0]
    assert client.get(f"{API}/search", headers=headers).status_code == 422
    assert client.get(f"{API}/search", params={"q": "  "}, headers=headers).json()["entries"] == []

    sign_in(client, books)
    assert client.get(f"{BASE}/search", params={"q": "x"}).status_code == 403


def test_the_start_page_asks_a_fixed_number_of_questions(client: TestClient, books: Books) -> None:
    """More entries never mean more queries."""
    sign_in(client, books, "kassier")
    books.booked("1.00")
    books.document("eins.pdf")
    books.db.commit()
    queries: list[str] = []

    def note(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        """Remembers a statement.

        :param statement: The SQL.
        """
        queries.append(statement)

    engine = books.db.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        # The first page also loads what the session remembers afterwards
        client.get(BASE)
        first = len(queries)
        for number in range(5):
            books.booked("1.00", booked_on=DAY + timedelta(days=number))
            books.document(f"mehr-{number}.pdf")
        books.db.commit()
        queries.clear()
        assert client.get(BASE).status_code == 200
        assert len(queries) <= first
    finally:
        event.remove(engine, "before_cursor_execute", note)
