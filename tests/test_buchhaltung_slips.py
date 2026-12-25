# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slips the books notice before they cost a proof or a wrong confirmation (#1059).

The proof of a gift in kind, the VAT status of a locked period, a donation of another year than
its money, and a claim paid back by an entry that is too small.
"""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, PDF, YEAR, make_lockable_books
from tests.donation_helpers import confirm, give, make_donation_books, make_donor
from tests.expense_helpers import approved, join, make_expense_books
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    AccountingAuditLog,
    AccountingProposal,
    AccountingVatPeriod,
    DonationKind,
    ExpenseStatus,
    VatStatus,
)
from tutti.modules.buchhaltung import (
    bank_matching,
    documents,
    donations,
    entries,
    locking,
    proposals,
    setup,
)
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.storage import file_store


@pytest.mark.parametrize("issued", [False, True])
def test_a_gift_in_kind_keeps_its_proof(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, issued: bool
) -> None:
    """The other module drops the invoice, the donation gets a copy of its own."""
    books = make_donation_books(db_session, settings, monkeypatch)
    treasurer = join(books, "Kim", "kassier")
    key = "groups/x/inventory/rechnung.pdf"
    file_store(settings).write_bytes(key, PDF)
    document = documents.refer_to_document(
        db_session, settings, books.group, key, "rechnung.pdf", documents.DocumentValues()
    )
    donation = give(
        books,
        make_donor(books, treasurer),
        "300.00",
        DonationKind.IN_KIND,
        document_id=document.id,
    )
    if issued:
        confirm(books, donation, treasurer)

    assert documents.keep_sources(db_session, settings, [key]) == 1
    db_session.commit()
    file_store(settings).delete(key)

    db_session.refresh(donation)
    assert donation.document is not None and donation.document.source_storage_key is None
    with file_store(settings).local_path(donation.document.storage_key) as path:
        assert path.read_bytes() == PDF


def test_the_vat_status_of_a_locked_period_stays(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Later periods change, the audit log names old and new status."""
    books = make_lockable_books(db_session, settings, monkeypatch)
    account_id = books.group.account_id
    new_year = date(YEAR, 1, 1)
    setup.set_vat_status(db_session, account_id, VatStatus.SMALL_BUSINESS, new_year)
    db_session.commit()
    locking.lock_until(db_session, settings, books.group, date(YEAR, 12, 31))
    db_session.commit()
    period = db_session.scalars(
        select(AccountingVatPeriod).where(AccountingVatPeriod.valid_from == new_year)
    ).one()

    for change in (
        lambda: setup.set_vat_status(db_session, account_id, VatStatus.STANDARD, new_year),
        lambda: setup.set_vat_status(db_session, account_id, VatStatus.STANDARD, DAY),
        lambda: setup.delete_vat_period(db_session, account_id, period.id),
    ):
        with pytest.raises(setup.AccountingError) as refused:
            change()
        assert (refused.value.status, refused.value.api_code) == (409, "closed")
    # The same once more changes nothing, nor does writing down what applies anyway
    setup.set_vat_status(db_session, account_id, VatStatus.SMALL_BUSINESS, new_year)
    setup.set_vat_status(db_session, account_id, VatStatus.SMALL_BUSINESS, DAY)
    later = setup.set_vat_status(db_session, account_id, VatStatus.STANDARD, date(YEAR + 1, 1, 1))
    setup.delete_vat_period(db_session, account_id, later.id)
    db_session.commit()

    logged = db_session.scalars(
        select(AccountingAuditLog)
        .where(AccountingAuditLog.action == "vat_status_changed")
        .order_by(AccountingAuditLog.seq)
    ).all()
    assert [(row.data["old"], row.data["new"]) for row in logged] == [
        (None, "small_business"),
        (None, "small_business"),
        (None, "standard"),
        ("standard", None),
    ]
    log_in(client, join(books, "Kim", "kassier"), settings)
    page = client.get(f"/g/{books.group.slug}/accounting/locking/log").text
    assert "Umsatzsteuerstatus geändert" in page
    assert f"Ab 01.01.{YEAR + 1}" in page and "→ Regelbesteuerung" in page


def test_a_donation_belongs_to_the_year_of_its_money(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Money of May is no donation of last December, one at the turn of the year is fine."""
    books = make_donation_books(db_session, settings, monkeypatch)
    donor = make_donor(books, join(books, "Kim", "kassier"))

    def income(day: date):  # noqa: ANN202
        """Books 50 euros that came in on a day."""
        return books.booked("50.00", books.line("40450", "50.00"), direction="in", booked_on=day)

    entry = income(DAY)
    with pytest.raises(setup.AccountingError) as refused:
        give(books, donor, "50.00", day=date(YEAR - 1, 12, 30), entry_id=entry.id)
    assert refused.value.field == "donated_on"
    db_session.rollback()

    turn = income(date(YEAR, 1, 2))
    early = give(books, donor, "50.00", day=date(YEAR - 1, 12, 30), entry_id=turn.id)
    same_year = give(books, donor, "50.00", day=DAY - timedelta(days=60), entry_id=income(DAY).id)
    assert early.entry_id == turn.id and same_year.entry_id is not None


def test_a_corrected_entry_keeps_its_donation(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The year was locked, so the correction is of a later day; the donation follows it."""
    books = make_donation_books(db_session, settings, monkeypatch)
    donor = make_donor(books, join(books, "Kim", "kassier"))
    last_year = date(YEAR - 1, 11, 20)

    def income(**changes):  # noqa: ANN003, ANN202
        """Books 50 euros."""
        line = books.line("40450", "50.00")
        return books.booked("50.00", line, direction="in", booked_on=DAY, **changes)

    wrong = income(service_date=last_year)
    donation = give(books, donor, "50.00", day=last_year, entry_id=wrong.id)
    reverse_entry(db_session, books.group, wrong, DAY, "Falsches Konto")
    # Also without the old day: the donation was checked when it was entered
    right = income()
    donations.link_entry(db_session, books.group, donation.id, right.id)
    db_session.commit()

    assert donation.entry_id == right.id


def test_an_entry_stays_in_the_year_of_its_donation(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A draft cannot leave the year either, that would get around the check."""
    books = make_donation_books(db_session, settings, monkeypatch)
    donor = make_donor(books, join(books, "Kim", "kassier"))
    line = books.line("40450", "50.00")
    draft = books.draft("50.00", line, direction="in", booked_on=DAY)
    give(books, donor, "50.00", day=DAY, entry_id=draft.id)
    values = entries.values_of(draft)

    with pytest.raises(setup.AccountingError) as refused:
        moved = replace(values, booked_on=date(YEAR - 1, 6, 1))
        entries.update_entry(db_session, books.group, draft, moved)
    assert refused.value.field == "booked_on"
    db_session.rollback()
    entries.update_entry(
        db_session, books.group, draft, replace(values, booked_on=DAY + timedelta(days=3))
    )


def test_a_new_entry_pays_the_whole_claim(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither booking a claim nor changing its entry later leaves the member short."""
    books = make_expense_books(db_session, settings, monkeypatch)
    member, treasurer = join(books, "Anna"), join(books, "Kim", "kassier")
    (claim,) = approved(books, member, treasurer, "100.00")
    waiting = db_session.scalars(select(AccountingProposal.id)).one()

    def pay(amount: str):  # noqa: ANN202
        """Makes an entry from the claim."""
        values = entries.values_of(books.draft(amount))
        return bank_matching.create_entry(
            db_session, books.group, values, treasurer, proposal_id=waiting
        )

    with pytest.raises(setup.AccountingError, match="reicht nicht"):
        pay("5.00")
    db_session.rollback()
    assert claim.status == ExpenseStatus.APPROVED
    entry = pay("100.00")
    db_session.commit()

    values = entries.values_of(entry)
    less = replace(
        values,
        amount=Decimal("60.00"),
        lines=tuple(replace(line, amount=Decimal("60.00")) for line in values.lines),
    )
    with pytest.raises(setup.AccountingError, match="Auslagen über 100,00"):
        entries.update_entry(db_session, books.group, entry, less)


def test_a_claim_needs_an_entry_that_is_big_enough(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One transfer may pay several claims, but never more than it holds."""
    books = make_expense_books(db_session, settings, monkeypatch)
    member, treasurer = join(books, "Anna"), join(books, "Kim", "kassier")
    first, second = approved(books, member, treasurer, "100.00", "60.00")
    waiting = {each.source_id: each.id for each in db_session.scalars(select(AccountingProposal))}
    small, big = books.booked("5.00"), books.booked("150.00")
    db_session.commit()

    with pytest.raises(setup.AccountingError, match="reicht nicht"):
        proposals.link(db_session, books.group, waiting[first.id], small, treasurer)
    db_session.rollback()
    proposals.link(db_session, books.group, waiting[first.id], big, treasurer)
    db_session.commit()
    with pytest.raises(setup.AccountingError, match="Frei sind 50,00"):
        proposals.link(db_session, books.group, waiting[second.id], big, treasurer)
    db_session.rollback()

    assert first.status == ExpenseStatus.REIMBURSED
    assert second.status == ExpenseStatus.APPROVED
