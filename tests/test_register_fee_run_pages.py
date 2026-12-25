# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of fee runs and charges (#720).

Covers ``/g/{slug}/register/fee-runs`` and ``/g/{slug}/register/fee-charges``, the account of the
club among the fee kinds and the section "Beitragskonto" of a sheet: the way of the treasurer from
the draft over the preview to the file, payments and returned debits, what is refused, who sees
the pages, and that none of them shows an IBAN. People and clubs are invented.
"""

# ruff: noqa: F811
import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from tests.fee_run_helpers import CLUB_IBAN, IBAN, Club, stop_clock
from tests.helpers import log_in
from tests.test_register_fee_runs_api import club  # noqa: F401
from tests.test_register_fees import bank_key  # noqa: F401
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.clock import today
from tutti.models import (
    FeeChargeStatus,
    FeeRhythm,
    FeeRunStatus,
    RegisterBankAccount,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeRun,
    RegisterSettings,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import fees

RUNS = "/g/beispiel/register/fee-runs"
CHARGES = "/g/beispiel/register/fee-charges"
KINDS = "/g/beispiel/register/fee-kinds"
FORM = {
    "title": "Beiträge 2027",
    "due_from": "2027-01-01",
    "due_to": "2027-03-31",
    "collect_on": "2027-04-01",
}


@pytest.fixture(autouse=True)
def signed_in(env: Env, club: Club) -> None:
    """Logs the member with every right in.

    :param env: The test world.
    :param club: The club, its settings hold the key of the bank data.
    """
    log_in(env.client, env.db.get_one(User, env.membership.user_id), club.settings)


def post(env: Env, path: str, **form: object) -> str:
    """Sends a form.

    :param env: The test world.
    :param path: URL.
    :param form: The fields.
    :return: Where the answer leads.
    """
    answer = env.client.post(path, data=form, follow_redirects=False)
    assert answer.status_code == 303, answer.text
    env.db.expire_all()
    return answer.headers["location"]


def page(env: Env, path: str, status: int = 200) -> str:
    """Opens a page and checks that it shows no IBAN.

    :param env: The test world.
    :param path: URL.
    :param status: Expected status.
    :return: Its HTML.
    """
    answer = env.client.get(path, follow_redirects=False)
    assert answer.status_code == status, answer.text
    assert IBAN not in answer.text and CLUB_IBAN not in answer.text
    return answer.text


def test_from_the_preview_to_the_file(env: Env, club: Club) -> None:
    """Prepare, look, take somebody out, close, download; the closed page offers no change."""
    kind = club.kind()
    anna, bernd = club.payer("Anna", kind), club.payer("Bernd", kind)
    clara = club.person("Clara")
    club.assign(clara, kind)
    club.bank(clara, iban="")
    club.db.commit()
    # The proposed days leave the time to tell the members
    listed = page(env, RUNS)
    assert "Noch kein Beitragslauf." in listed and 'value="2027-03-15"' in listed

    draft = post(env, RUNS, **FORM, fee_kind_id=str(kind.id))
    text = page(env, draft)
    assert "2 · 60,00" in text and "1 · 30,00" in text and "IBAN fehlt" in text
    assert "Erstlastschrift" in text
    seen = re.search(r'name="fingerprint" value="([^"]+)"', text)
    assert seen

    target = post(env, f"{draft}/exclusions/{bernd.id}", excluded="1")
    assert target == f"{draft}#payer-{bernd.id}"
    # The page in another tab is out of date by now
    post(env, f"{draft}/close", fingerprint=seen[1])
    run = env.db.scalars(select(RegisterFeeRun)).one()
    assert run.status == FeeRunStatus.DRAFT
    text = page(env, draft)
    assert "Seit der Vorschau hat sich etwas geändert" in text and "Ausgenommen" in text
    seen = re.search(r'name="fingerprint" value="([^"]+)"', text)
    assert seen
    post(env, f"{draft}/close", fingerprint=seen[1])
    assert run.status == FeeRunStatus.CLOSED

    text = page(env, draft)
    assert "Datei herunterladen" in text and "Anna Beispiel" in text
    assert "Bernd Beispiel" not in text and "Bearbeiten" not in text
    file = env.client.get(f"{draft}/file")
    assert IBAN.encode() in file.content and file.headers["cache-control"] == "no-store"
    post(env, draft, **FORM | {"title": "Anders"}, fee_kind_id=str(kind.id))
    assert run.title == "Beiträge 2027"
    assert "abgeschlossen" in page(env, RUNS)
    sheet = page_of_sheet(env, anna.id)
    assert "Beitragskonto" in sheet and "Lastschrift zum 01.04.2027" in sheet

    post(env, f"{draft}/cancel")
    assert run.status == FeeRunStatus.CANCELLED
    assert "zurückgenommen" in page(env, draft)
    assert "Beitragskonto" not in page_of_sheet(env, anna.id)


def page_of_sheet(env: Env, person_id: object) -> str:
    """Opens the sheet of a person.

    :param env: The test world.
    :param person_id: The person.
    :return: Its HTML.
    """
    return page(env, f"/g/beispiel/register/people/{person_id}")


def test_a_draft_says_what_is_missing(env: Env, club: Club) -> None:
    """Without creditor and account it cannot be closed; wrong days are refused; it is deleted."""
    kind = club.kind()
    club.payer("Anna", kind)
    env.db.delete(env.db.get_one(RegisterSettings, club.account_id))
    club.db.commit()
    assert post(env, RUNS, **FORM | {"due_to": ""}, fee_kind_id=str(kind.id)) == RUNS
    assert post(env, RUNS, **FORM) == RUNS
    assert env.db.scalars(select(RegisterFeeRun)).all() == []
    draft = post(env, RUNS, **FORM, fee_kind_id=str(kind.id))
    text = page(env, draft)
    assert "Gläubiger-ID des Vereins fehlt" in text and "für die Gutschrift fehlt" in text
    assert 'name="fingerprint"' not in text
    assert post(env, draft, **FORM | {"title": "Neu"}, fee_kind_id=str(kind.id)) == draft
    assert env.db.scalars(select(RegisterFeeRun.title)).one() == "Neu"
    assert post(env, f"{draft}/delete") == RUNS
    page(env, draft, 404)


def test_the_account_of_the_club_is_kept(env: Env, club: Club) -> None:
    """An empty field leaves the IBAN, a tick removes it, a wrong one changes nothing."""
    text = page(env, KINDS)
    assert "DE•• •••• 2051" in text and "Stadtkapelle" in text
    row = env.db.get_one(RegisterSettings, club.account_id)
    before = row.iban_token
    post(env, f"{KINDS}/settings", creditor_id="", account_holder="", iban="DE00123")
    assert row.iban_token == before and row.creditor_id
    post(env, f"{KINDS}/settings", creditor_id=row.creditor_id, account_holder="Verein")
    assert row.iban_token == before and row.account_holder == "Verein"
    post(env, f"{KINDS}/settings", creditor_id=row.creditor_id, clear_iban="1")
    assert row.iban_token == ""


def test_payments_by_hand(env: Env, club: Club) -> None:
    """Search, one payment for several charges, undoing it and the wish to collect."""
    kind, extra = club.kind(), club.kind("Zuschlag", "5.00")
    anna = club.person("Anna")
    club.assign(anna, kind)
    club.assign(anna, extra)
    club.assign(club.person("Bernd"), kind)
    club.closed(kind, extra)
    club.db.commit()
    text = page(env, CHARGES)
    assert "3 Beiträge · 65,00" in text and "wird beim nächsten Lauf eingezogen" not in text
    found = page(env, f"{CHARGES}?q=anna")
    assert "2 Beiträge · 35,00" in found and "Bernd" not in found

    rows = env.db.scalars(
        select(RegisterFeeCharge).where(RegisterFeeCharge.payer_person_id == anna.id)
    ).all()
    ids = [str(row.id) for row in rows]
    assert post(env, f"{CHARGES}/payments", paid_on="2027-02-26") == CHARGES
    post(env, f"{CHARGES}/payments", charge_id=ids, paid_on="2027-03-02")
    assert {row.status for row in rows} == {FeeChargeStatus.OPEN}
    post(env, f"{CHARGES}/payments", charge_id=ids, paid_on="2027-02-26", method="cash")
    assert {(row.status, str(row.paid_on)) for row in rows} == {
        (FeeChargeStatus.PAID, "2027-02-26")
    }
    text = page(env, f"{CHARGES}?tab=paid")
    assert "bezahlt am 26.02.2027 · bar" in text
    assert "bezahlt 35,00" in page_of_sheet(env, anna.id)
    post(env, f"{CHARGES}/{ids[0]}/undo")
    assert rows[0].status == FeeChargeStatus.OPEN

    club.bank(anna)
    club.db.commit()
    assert "Einziehen" in page(env, CHARGES)
    post(env, f"{CHARGES}/{ids[0]}/collect", to_collect="1")
    assert rows[0].to_collect
    assert "wird beim nächsten Lauf eingezogen" in page(env, CHARGES)
    post(env, f"{CHARGES}/{ids[0]}/collect")
    assert not rows[0].to_collect


def test_a_returned_debit(env: Env, club: Club) -> None:
    """The page of the run writes it down, also days before the debit is due."""
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind, due_to=date(2027, 2, 1), collect_on=date(2027, 3, 3))
    club.db.commit()
    path = f"{RUNS}/{run.id}"
    assert "Rücklastschrift von Anna Beispiel" in page(env, path)
    debit = env.db.scalars(select(RegisterFeeDebit)).one()
    form = {"returned_on": "2027-03-01", "reason": "Konto erloschen", "fee": "3,50"}
    # The dialog comes back with its field when the word is missing
    assert 'name="confirm_refused" value="1" required' in page(env, path)
    post(env, f"{path}/debits/{debit.id}/return", **form)
    assert "dass die Bank diese Lastschrift abgelehnt hat" in (text := page(env, path))
    assert 'data-field="confirm_refused"' in text and "zurück am" not in text
    form["confirm_refused"] = "1"
    target = post(env, f"{path}/debits/{debit.id}/return", **form, charge_fee="1")
    assert target == f"{path}#debit-{debit.id}"
    text = page(env, path)
    assert "zurück am 01.03.2027: Konto erloschen" in text
    assert "2 Beiträge · 33,50" in page(env, f"{CHARGES}?run={run.id}")


def test_the_pages_ask_before_something_is_collected_twice(
    env: Env, club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new creditor before closing, the day of the debit before taking a run back."""
    kind = club.kind("Monatsbeitrag", "5.00", rhythm=FeeRhythm.MONTHLY)
    club.payer("Anna", kind)
    club.closed(kind, due_to=date(2027, 1, 31), collect_on=date(2027, 3, 3))
    draft = club.draft(kind)
    club.db.commit()
    path = f"{RUNS}/{draft.id}"
    assert "confirm_creditor_id" not in page(env, path)
    fees.set_creditor_id(club.db, club.account_id, "DE98ZZZ01234567890")
    club.db.commit()
    text = page(env, path)
    assert "Gläubiger-Identifikationsnummer hat sich seit dem letzten Einzug" in text
    seen = re.search(r'name="fingerprint" value="([^"]+)"', text)
    assert seen and 'name="confirm_creditor_id"' in text
    post(env, f"{path}/close", fingerprint=seen[1])
    assert env.db.get_one(RegisterFeeRun, draft.id).status == FeeRunStatus.DRAFT
    assert "Bestätige, dass die Mandate auch dafür gelten" in page(env, path)
    post(env, f"{path}/close", fingerprint=seen[1], confirm_creditor_id="1")
    assert env.db.get_one(RegisterFeeRun, draft.id).status == FeeRunStatus.CLOSED

    text = page(env, path)
    assert "confirm_not_collected" not in text and "data-nw-no-retry" in text
    stop_clock(monkeypatch, draft.collect_on)
    text = page(env, path)
    assert 'name="confirm_not_collected"' in text and "confirm_refused" not in text
    # Its dialog opens again with the missing field, so modal-retry.js may not skip it
    assert "data-nw-no-retry" not in text
    post(env, f"{path}/cancel")
    assert 'data-field="confirm_not_collected"' in page(env, path)
    assert env.db.get_one(RegisterFeeRun, draft.id).status == FeeRunStatus.CLOSED
    post(env, f"{path}/cancel", confirm_not_collected="1")
    assert env.db.get_one(RegisterFeeRun, draft.id).status == FeeRunStatus.CANCELLED


def test_the_sheet_and_the_preview_name_a_new_iban(env: Env, club: Club) -> None:
    """The treasurer reads on both that the mandate has to be renewed."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    club.give_iban(anna, CLUB_IBAN)
    draft = club.draft(kind)
    club.db.commit()
    wanted = "IBAN geändert, neues Mandat nötig"
    assert re.search(r"nw-badge-warn[^>]*><i [^>]*></i> " + wanted, page_of_sheet(env, anna.id))
    text = page(env, f"{RUNS}/{draft.id}")
    assert wanted in text and "Erstlastschrift" not in text


def test_the_sheet_tells_a_debit_that_is_still_ahead(env: Env, club: Club) -> None:
    """A closed run notes its day at the mandate, which was not used before it comes."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    ahead, past = today() + timedelta(days=9), today() - timedelta(days=9)
    for day, wanted in ((ahead, "Nächster Einzug"), (past, "Mandat zuletzt benutzt")):
        club.db.get_one(RegisterBankAccount, anna.id).mandate_last_used = day
        club.db.commit()
        assert f"<dt>{wanted}</dt><dd>{day:%d.%m.%Y}</dd>" in page_of_sheet(env, anna.id)


def test_a_family_with_another_payer_is_explained(env: Env, club: Club) -> None:
    """The preview names both payers and what to do; who left gets the other hint."""
    kind = club.kind("Familie", "50.00", family=True)
    anna, bernd = club.person("Anna"), club.person("Bernd")
    club.assign(anna, kind, payer_person_id=bernd.id)
    club.assign(bernd, kind, payer_person_id=anna.id)
    draft = club.draft(kind)
    club.db.commit()
    text = page(env, f"{RUNS}/{draft.id}")
    assert "Zahler ist Bernd Beispiel." in text and "zahlt aber schon Anna Beispiel." in text
    assert "dieselbe Person als Zahler" in text and "nicht mehr Mitglied" not in text


def test_a_wrong_year_is_shown_at_its_field(env: Env, club: Club) -> None:
    """Every form with a day names the field and saves nothing (#1183)."""

    def refused(back: str, field: str, path: str, **form: object) -> None:
        """Sends a form and looks for the message.

        :param back: Page the answer leads to.
        :param field: Field with the wrong day.
        :param path: Address of the form.
        :param form: The fields.
        """
        assert post(env, path, **form) == back, field
        text = page(env, back)
        assert "Bitte prüfe das Jahr." in text and f'data-field="{field}"' in text, field

    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind)
    club.assign(club.person("Bernd"), fine := club.kind("Zuschlag", "5.00"))
    club.closed(fine)
    draft = club.draft(club.kind("Nachtrag", "2.00"))
    club.db.commit()
    form = FORM | {"fee_kind_id": str(kind.id)}
    for field in ("due_from", "due_to", "collect_on"):
        refused(RUNS, field, RUNS, **form | {field: "0026-03-31"})
        refused(f"{RUNS}/{draft.id}", field, f"{RUNS}/{draft.id}", **form | {field: "2526-03-31"})
    debit = env.db.scalars(select(RegisterFeeDebit)).one()
    back = f"{RUNS}/{run.id}"
    refused(back, "returned_on", f"{back}/debits/{debit.id}/return", returned_on="0026-03-01")
    charge = env.db.scalars(select(RegisterFeeCharge).filter_by(title="Zuschlag")).one()
    refused(CHARGES, "paid_on", f"{CHARGES}/payments", charge_id=charge.id, paid_on="0026-03-01")

    env.db.expire_all()
    assert len(env.db.scalars(select(RegisterFeeRun)).all()) == 3
    assert (draft.due_to, draft.collect_on) == (date(2027, 3, 31), date(2027, 4, 1))
    assert debit.returned_on is None and charge.status == FeeChargeStatus.OPEN


def test_who_sees_the_pages(env: Env, club: Club) -> None:
    """The entry in the menu and the pages need the fees right; another club answers 404."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    run = club.closed(kind)
    club.db.commit()
    assert f'href="{RUNS}"' in page(env, "/g/beispiel/register")
    env.give("mitglieder")
    assert f'href="{RUNS}"' not in page(env, "/g/beispiel/register")
    assert "Beitragskonto" not in page_of_sheet(env, anna.id)
    for path in (RUNS, CHARGES, f"{RUNS}/{run.id}", f"{RUNS}/{run.id}/file"):
        page(env, path, 403)
    env.give(None)
    foreign = env.foreign
    env.db.commit()
    log_in(env.client, env.db.get_one(User, env.membership.user_id), club.settings)
    page(env, f"/g/{foreign.slug}/register/fee-runs/{run.id}", 404)


def test_without_the_module_there_is_nothing(env: Env, club: Club) -> None:
    """Switching the module off closes the pages and keeps the data."""
    kind = club.kind()
    club.payer("Anna", kind)
    club.closed(kind)
    switch_modules(env.db, env.group, set())
    env.db.commit()
    page(env, RUNS, 404)
    assert env.db.scalars(select(RegisterFeeRun)).one().status == FeeRunStatus.CLOSED
