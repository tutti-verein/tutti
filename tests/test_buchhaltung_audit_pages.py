# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages, JSON routes, MCP tools and rights of the audit of the books (#704).

The way of an audit from the start over a question to the report, once with the pages and once with
the API, what an assistant may do, and for every writing route of the bookkeeping that an auditor
cannot change the books. The rules are tested on the services in ``test_buchhaltung_audit.py``. The
clock stands in February 2027. Names are invented.
"""

# ruff: noqa: F811
import io
import re
import uuid
import zipfile
from decimal import Decimal
from typing import Any

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_lockable_books
from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_user
from tests.helpers import iter_routes, log_in
from tests.test_buchhaltung_audit import change
from tests.test_buchhaltung_budget_api import Call, as_role  # noqa: F401
from tests.test_buchhaltung_budget_pages import log_in_as
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.main import ALL_ROUTERS
from tutti.models import (
    AccountingAudit,
    AccountingAuditMark,
    AccountingDonation,
    AccountingDonor,
    AccountingEntry,
    AuditMarkState,
    DonationKind,
    GroupRole,
    Membership,
    Role,
    User,
)
from tutti.modules import module_of
from tutti.modules.buchhaltung.table_export import accounting_tables

PAGES = "/g/beispiel/accounting"
AUDITS = f"{PAGES}/audit"
WRITING = {"POST", "PUT", "PATCH", "DELETE"}
# Writing routes an auditor may use besides those of the audit: the check of the log and the locked
# entries only stores its result
CHECKS = {
    "/g/{slug}/accounting/locking/check",
    "/api/v1/g/{slug}/accounting/integrity",
}


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with opening balances and moves the clock to February 2027.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    return make_lockable_books(db_session, settings, monkeypatch)


def user_of(books: Books, name: str) -> User:
    """Finds a user by the name ``log_in_as`` or ``as_role`` gave.

    :param books: The books.
    :param name: Display name.
    :return: The user.
    """
    return books.db.scalars(select(User).where(User.display_name == name)).one()


def audit_of(books: Books) -> AccountingAudit:
    """Reads the only audit afresh.

    :param books: The books.
    :return: The audit.
    """
    books.db.expire_all()
    return books.db.scalars(select(AccountingAudit)).one()


def marks_of(books: Books) -> list[AccountingAuditMark]:
    """Reads the marks afresh.

    :param books: The books.
    :return: The marks by the number of their entry.
    """
    books.db.expire_all()
    marks = books.db.scalars(select(AccountingAuditMark)).all()
    return sorted(marks, key=lambda mark: mark.entry.number or 0)


def section(page: str, key: str) -> str:
    """Cuts a section out of a page.

    :param page: The page.
    :param key: Id of the section.
    :return: What is in it, empty when the page has none.
    """
    found = re.search(rf'<section [^>]*id="{key}">(.*?)</section>', page, re.DOTALL)
    return found[1] if found else ""


def pdf_text(content: bytes) -> str:
    """Reads the text of a PDF with single spaces.

    :param content: The PDF.
    :return: The text.
    """
    with pymupdf.open(stream=content) as pdf:
        return " ".join(" ".join(page.get_text() for page in pdf).split())


def writing_routes(routers: list[Any]) -> set[tuple[str, str]]:
    """Collects the routes of the bookkeeping that write.

    :param routers: Routers to look into.
    :return: Pairs of method and path.
    """
    return {
        (method, route.path)
        for router in routers
        for route in iter_routes(router)
        if "/accounting" in route.path
        for method in WRITING & (route.methods or set())
    }


# ---- rights --------------------------------------------------------------------------------


def test_an_auditor_changes_nothing_but_the_audit(
    client: TestClient, as_role: Call, books: Books
) -> None:
    """Every writing route of the bookkeeping answers 403, on the pages and in the API."""
    # The routes of a history load their object before they look at the right to write
    donor = AccountingDonor(account_id=books.group.account_id, name="Erika Beispiel")
    donation = AccountingDonation(
        account_id=books.group.account_id,
        kind=DonationKind.MONEY,
        amount=Decimal("25.00"),
        donated_on=DAY,
    )
    books.db.add(donor)
    books.db.flush()
    donation.donor_id = donor.id
    books.db.add(donation)
    real = {
        "accounting_entry_id": books.booked().id,
        "accounting_document_id": books.document().id,
        "accounting_donation_id": donation.id,
    }
    books.db.commit()
    spec = module_of("buchhaltung")
    assert spec is not None
    own = writing_routes([*spec.load_personal_routers(), *spec.load_personal_api_routers()])
    api = as_role("kassenpruefer")
    log_in_as(client, books, "kassenpruefer")
    routes = writing_routes(ALL_ROUTERS)
    assert len(routes) > 150
    reached = set()
    for method, path in sorted(routes - own):
        url = path.replace("{slug}", "beispiel")
        for name in re.findall(r"\{(\w+)\}", url):
            url = url.replace(f"{{{name}}}", str(real.get(name) or uuid.uuid4()))
        if path.startswith("/api/"):
            code = client_status(api, method, url)
        else:
            code = client.request(method, url, follow_redirects=False).status_code
        if code != 403:
            reached.add(path)
    audits = {
        path
        for _, path in routes
        if path.startswith(("/g/{slug}/accounting/audit", "/api/v1/g/{slug}/accounting/audits"))
        and not path.endswith("/answer")
    }
    assert reached == audits | CHECKS


def client_status(api: Call, method: str, url: str) -> int:
    """Finds out how the API answers a member.

    :param api: Requests of the member.
    :param method: HTTP method.
    :param url: The path.
    :return: 403, or 0 for any other status.
    """
    try:
        api(method, url, {"note": "Notiz"}, 403)
    except AssertionError:
        return 0
    return 403


def test_only_the_auditors_write(client: TestClient, as_role: Call, books: Books) -> None:
    """Who only reads or keeps the books sees an audit and cannot work on it."""
    entry = books.booked()
    auditor = as_role("kassenpruefer")
    me = auditor("GET", "/audits")["candidates"]
    body = {"fiscal_year_id": str(books.year.id), "auditor_ids": [me[0]["user_id"]]}
    path = f"/audits/{auditor('POST', '/audits', body, 201)['id']}"
    treasurer = as_role("kassier")
    assert treasurer("GET", "/audits")["candidates"] == []
    assert treasurer("GET", path)["check"]["entries"] == 1
    treasurer("POST", "/audits", body, 403)
    treasurer("POST", f"{path}/samples", {"size": 1}, 403)
    treasurer("POST", f"{path}/entries/{entry.id}/mark", {"state": "checked"}, 403)
    treasurer("POST", f"{path}/close", {"advice": "discharge"}, 403)
    treasurer("DELETE", path, status=403)
    auditor("POST", f"{path}/entries/{entry.id}/answer", {"text": "Selbst"}, 403)
    as_role()("GET", "/audits", status=403)
    # Holding the permission is not enough, somebody has to be named in the audit
    colleague = as_role("kassenpruefer", "organisation")
    assert len(colleague("GET", "/audits")["candidates"]) == 2
    colleague("POST", f"{path}/samples", {"size": 1}, 403)

    log_in_as(client, books, "kassier")
    page = client.get(f"{AUDITS}/{path.rsplit('/', 1)[1]}").text
    assert "audit-close" not in page
    assert "sample-size" not in page
    assert "audit-start" not in client.get(AUDITS).text


def test_audits_of_another_club_do_not_exist(
    client: TestClient, as_role: Call, books: Books
) -> None:
    """Neither the audit nor an entry of another club can be reached."""
    entry = books.booked()
    auditor = as_role("kassenpruefer")
    me = auditor("GET", "/audits")["candidates"][0]["user_id"]
    body = {"fiscal_year_id": str(books.year.id), "auditor_ids": [me]}
    found = auditor("POST", "/audits", body, 201)["id"]
    strange = str(uuid.uuid4())
    for method, path, sent in (
        ("GET", f"/audits/{strange}", None),
        ("DELETE", f"/audits/{strange}", None),
        ("GET", f"/audits/{strange}/entries", None),
        ("GET", f"/audits/{strange}/report", None),
        ("GET", f"/audits/{strange}/receipts", None),
        ("POST", f"/audits/{strange}/samples", {"size": 1}),
        ("POST", f"/audits/{strange}/close", {"advice": "discharge"}),
        ("POST", f"/audits/{strange}/entries/{entry.id}/mark", {"state": "checked"}),
        ("POST", f"/audits/{found}/entries/{strange}/mark", {"state": "checked"}),
    ):
        auditor(method, path, sent, 404)
    auditor("POST", "/audits", body | {"fiscal_year_id": strange}, 404)
    auditor("POST", "/audits", body | {"auditor_ids": [strange]}, 422)

    account = create_account(books.db, "Musterhausen", [make_user(books.db, "Fremd")])
    other = make_group(books.db, "musterhausen", account=account)
    books.db.commit()
    log_in_as(client, books, "kassenpruefer", group=other)
    assert client.get(f"{AUDITS}/{found}").status_code == 404
    assert client.get(f"/g/musterhausen/accounting/audit/{found}").status_code in {403, 404}


# ---- the way of an audit -------------------------------------------------------------------


def test_an_audit_with_a_sample_of_twenty(client: TestClient, books: Books) -> None:
    """Draw 20, ask, answer, object, close: the report names what was found."""
    for number in range(30):
        books.booked(f"{number + 10}.00", counterparty=f"Firma {number}")
    books.db.commit()
    log_in_as(client, books, "kassier")
    log_in_as(client, books, "kassenpruefer")
    me, treasurer = user_of(books, "Kim kassenpruefer"), user_of(books, "Kim kassier")

    assert "audit-start" in client.get(AUDITS).text
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    answer = client.post(AUDITS, data=form, follow_redirects=False)
    path = f"{AUDITS}/{audit_of(books).id}"
    assert answer.headers["location"] == path

    drawn = client.post(f"{path}/samples", data={"kind": "random", "size": "20"})
    assert len(marks_of(books)) == 20
    assert re.search(r'nw-figure-value">20</span><span class="nw-figure-label">Noch', drawn.text)
    listed = client.get(f"{path}/entries", params={"show": "to_check"}).text
    assert "20 Buchungen" in listed

    first, second, *rest = [mark.entry for mark in marks_of(books)]
    page = client.get(f"{PAGES}/entries/{first.id}").text
    assert f'action="{path}/entries/{first.id}/mark"' in page
    ask = {"state": "question", "text": "Wofür war das?", "version": "0"}
    answer = client.post(f"{path}/entries/{first.id}/mark", data=ask, follow_redirects=False)
    assert answer.headers["location"] == f"{PAGES}/entries/{second.id}"
    object_to = {"state": "finding", "text": "Beleg unleserlich"}
    client.post(f"{path}/entries/{second.id}/mark", data=object_to)
    for entry in rest:
        answer = client.post(
            f"{path}/entries/{entry.id}/mark", data={"state": "checked"}, follow_redirects=False
        )
    # Nothing is left to look at, so the way leads back to the audit
    assert answer.headers["location"] == path

    log_in(client, treasurer, books.settings)
    home = client.get(PAGES).text
    assert "Rückfragen der Kassenprüfer" in home
    assert '<span class="nw-figure-value">1</span>' in home.split(f"{AUDITS}#questions", 1)[1]
    assert "Wofür war das?" in section(client.get(AUDITS).text, "questions")
    page = client.get(f"{PAGES}/entries/{first.id}").text
    assert f'action="{path}/entries/{first.id}/answer"' in page
    assert "/mark" not in page
    reply = {"text": "Noten für das Konzert", "version": "1"}
    client.post(f"{path}/entries/{first.id}/answer", data=reply)
    assert "Rückfragen der Kassenprüfer" not in client.get(PAGES).text
    # The answer waits for who asked, not for the treasurer
    assert not section(client.get(AUDITS).text, "answers")

    log_in(client, me, books.settings)
    assert f"{AUDITS}#answers" in client.get(PAGES).text
    listed = section(client.get(AUDITS).text, "answers")
    assert listed.count("<li>") == 1
    assert "Noten für das Konzert" in listed
    # Whoever enters bookings as well can no longer go on with the audit, so nothing waits
    member = books.db.scalars(select(Membership).where(Membership.user_id == me.id)).one()
    treasury = books.db.scalars(
        select(GroupRole).where(GroupRole.group_id == books.group.id, GroupRole.key == "kassier")
    ).one()
    member.roles.append(treasury)
    books.db.commit()
    assert f"{AUDITS}#answers" not in client.get(PAGES).text
    assert not section(client.get(AUDITS).text, "answers")
    member.roles.remove(treasury)
    books.db.commit()
    client.post(f"{path}/entries/{first.id}/mark", data={"state": "checked", "version": "2"})
    assert "Vorschau" in pdf_text(client.get(f"{path}/report").content)
    closing = {"advice": "discharge", "findings": "Die Kasse ist gut geführt."}
    # Notes nobody closing it has seen: the dialog keeps the long text and says how to go on
    late = client.post(f"{path}/close", data=closing | {"version": "0"}).text
    assert "data-nw-refused" in late and "neue Vermerke" in late
    assert "lade die Seite neu" in late and audit_of(books).closed_at is None
    done = client.post(f"{path}/close", data=closing)
    assert "Niemand kann diese Kassenprüfung mehr ändern" in done.text
    assert "audit-close" not in done.text
    report = client.get(f"{path}/report")
    assert report.headers["content-type"] == "application/pdf"
    printed = pdf_text(report.content)
    for part in (
        "Wofür war das?",
        "Noten für das Konzert",
        "Beleg unleserlich",
        "Die Kasse ist gut geführt.",
        first.display_number,
        second.display_number,
    ):
        assert part in printed
    assert "Vorschau" not in printed
    assert audit_of(books).closed_at is not None


def test_the_same_over_the_api(as_role: Call, books: Books) -> None:
    """Every step with its status and what the answers contain."""
    entries = [books.booked(f"{amount}.00") for amount in (10, 20, 300)]
    receipt = books.document("rechnung.pdf")
    books.db.commit()
    auditor, treasurer = as_role("kassenpruefer"), as_role("kassier")
    me = auditor("GET", "/audits")["candidates"][0]
    body = {"fiscal_year_id": str(books.year.id), "auditor_ids": [me["user_id"]]}
    begun = auditor("POST", "/audits", body, 201)
    assert (begun["label"], begun["auditors"]) == (str(YEAR), [me])
    assert (begun["check"]["entries"], begun["check"]["last_number"]) == (3, f"{YEAR}-0003")
    assert begun["check"]["missing_numbers"] == []
    auditor("POST", "/audits", body, 409)
    path = f"/audits/{begun['id']}"

    auditor("POST", f"{path}/samples", {"size": 1, "min_amount": "5.00"}, 422)
    auditor("POST", f"{path}/samples", {}, 422)
    sample = auditor("POST", f"{path}/samples", {"min_amount": "100.00"}, 201)
    assert (sample["kind"], sample["drawn"], sample["population"]) == ("amount", 1, 3)
    assert (sample["seed"], sample["min_amount"]) == (None, "100.00")
    drawn = auditor("GET", f"{path}/entries", show="sample")
    assert [row["number"] for row in drawn["items"]] == [f"{YEAR}-0003"]
    assert auditor("GET", f"{path}/entries")["total"] == 3

    mark = f"{path}/entries/{entries[2].id}/mark"
    auditor("POST", mark, {"state": "question"}, 422)
    asked = auditor("POST", mark, {"state": "question", "text": "Wofür?", "version": 0})
    assert (asked["state"], asked["version"], asked["sampled"]) == ("question", 1, True)
    auditor("POST", mark, {"state": "checked", "version": 0}, 409)
    waiting = treasurer("GET", "/audits")["questions"]
    assert [(row["text"], row["entry_number"]) for row in waiting] == [("Wofür?", f"{YEAR}-0003")]
    answer = {"text": "Miete der Halle", "version": waiting[0]["version"]}
    path_answer = f"{path}/entries/{entries[2].id}/answer"
    assert treasurer("POST", path_answer, answer)["state"] == "answered"
    treasurer("POST", path_answer, answer, 409)
    auditor("POST", f"{path}/close", {"advice": "discharge"}, 409)
    auditor("POST", mark, {"state": "checked"})
    # A mark on an entry outside the sample can be taken back completely
    aside = f"{path}/entries/{entries[0].id}/mark"
    auditor("POST", aside, {"state": "checked"})
    auditor("POST", aside, {"state": "open"})

    now = auditor("GET", path)
    assert (now["progress"]["checked"], now["progress"]["to_check"]) == (1, 0)
    assert now["progress"]["checked_amount"] == "300.00"
    assert [note["kind"] for note in now["talked_about"][0]["mark"]["notes"]] == [
        "question",
        "answered",
        "checked",
    ]
    auditor("POST", f"{path}/close", {"advice": "no_discharge"}, 422)
    closed = auditor("POST", f"{path}/close", {"advice": "discharge"})
    assert (closed["advice"], closed["check"]) == ("discharge", None)
    assert closed["report_sha256"]
    assert "Miete der Halle" in pdf_text(treasurer("GET", f"{path}/report").content)
    auditor("POST", mark, {"state": "open"}, 409)
    auditor("POST", f"{path}/samples", {"size": 1}, 409)
    auditor("DELETE", path, status=409)

    archive = zipfile.ZipFile(io.BytesIO(auditor("GET", f"{path}/receipts").content))
    assert "_belege.csv" in archive.namelist()
    assert receipt.filename not in "".join(archive.namelist())
    # After the report the same period can be audited again
    again = auditor("POST", "/audits", body, 201)
    auditor("DELETE", f"/audits/{again['id']}", status=204)


def test_what_the_pages_refuse(client: TestClient, books: Books) -> None:
    """Wrong input leads back with a message and changes nothing."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    for wrong in ({"fiscal_year_id": ""}, {"first_auditor_id": "x"}, {"ends_on": "gestern"}):
        client.post(AUDITS, data=form | wrong)
        assert books.db.scalars(select(AccountingAudit)).all() == []
    client.post(AUDITS, data=form)
    path = f"{AUDITS}/{audit_of(books).id}"
    for sample in ({}, {"kind": "random", "size": "viele"}, {"kind": "amount", "min_amount": "0"}):
        client.post(f"{path}/samples", data=sample)
    for mark in ({}, {"state": "answered"}, {"state": "question", "text": " "}):
        client.post(f"{path}/entries/{entry.id}/mark", data=mark)
    assert marks_of(books) == []
    page = client.post(f"{path}/close", data={"advice": "discharge"})
    assert audit_of(books).closed_at is None
    assert "alert" in page.text
    client.post(f"{path}/entries/{entry.id}/mark", data={"state": "checked"})
    client.post(f"{path}/close", data={"advice": "no_discharge"})
    assert audit_of(books).closed_at is None
    assert client.get(f"{path}/entries", params={"show": "unsinn"}).status_code == 200


def test_gap_and_change_show_on_the_pages(client: TestClient, books: Books) -> None:
    """A missing number stands between its neighbours, a later change beside the tick."""
    entries = [books.booked() for _ in range(3)]
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    client.post(AUDITS, data=form)
    path = f"{AUDITS}/{audit_of(books).id}"
    client.post(f"{path}/entries/{entries[2].id}/mark", data={"state": "checked"})
    assert "danach geändert" not in client.get(f"{path}/entries").text
    change(books, books.db.get_one(AccountingEntry, entries[2].id))
    remove(books, entries[1])
    listed = client.get(f"{path}/entries").text
    assert "Nummer fehlt:" in listed
    assert f"{YEAR}-0002" in listed
    assert "danach geändert" in listed
    assert f"{YEAR}-0002" in client.get(path).text


def remove(books: Books, entry: AccountingEntry) -> None:
    """Deletes a booked entry past the app, as somebody with the database could.

    :param books: The books.
    :param entry: The entry.
    """
    books.db.commit()
    books.db.execute(text("SET LOCAL session_replication_role = replica"))
    for table, column in (
        ("accounting_entry_lines", "entry_id"),
        ("accounting_entries", "id"),
    ):
        books.db.execute(text(f"DELETE FROM {table} WHERE {column} = :id"), {"id": entry.id})
    books.db.execute(text("SET LOCAL session_replication_role = origin"))
    books.db.commit()


def test_a_finished_audit_shows_on_the_entry(client: TestClient, books: Books) -> None:
    """The entry keeps what was said, without a form, also for the treasurer."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    client.post(AUDITS, data=form)
    path = f"{AUDITS}/{audit_of(books).id}"
    here = f"{PAGES}/entries/{entry.id}"
    client.post(f"{path}/entries/{entry.id}/mark", data={"state": "finding", "text": "Zu teuer"})
    client.post(f"{path}/close", data={"advice": "discharge"})
    for role in ("kassenpruefer", "kassier"):
        if role == "kassier":
            log_in_as(client, books, role)
        page = client.get(here).text
        assert "Zu teuer" in page
        assert "/mark" not in page
        assert "/answer" not in page
    [mark] = marks_of(books)
    assert mark.state == AuditMarkState.FINDING


def test_the_audit_in_the_export(as_role: Call, books: Books) -> None:
    """The tables name audit and entry, the report of a closed audit lies in the archive."""
    entry = books.booked()
    books.db.commit()
    auditor = as_role("kassenpruefer")
    me = auditor("GET", "/audits")["candidates"][0]["user_id"]
    body = {"fiscal_year_id": str(books.year.id), "auditor_ids": [me]}
    path = f"/audits/{auditor('POST', '/audits', body, 201)['id']}"
    auditor("POST", f"{path}/samples", {"size": 1}, 201)
    auditor("POST", f"{path}/entries/{entry.id}/mark", {"state": "checked", "text": "Passt"})
    open_audit = accounting_tables(books.db, books.group)
    assert [file.path for file in open_audit.files] == []
    auditor("POST", f"{path}/close", {"advice": "discharge"})
    books.db.expire_all()
    export = accounting_tables(books.db, books.group)
    tables = {table.name: table.rows for table in export.tables}
    [row] = tables["accounting_audits"]
    assert (row["label"], row["advice"]) == (str(YEAR), "discharge")
    assert [file.path for file in export.files] == [row["file"]]
    assert row["file"].endswith(f"kassenpruefung-{YEAR}.pdf")
    assert tables["accounting_audit_samples"][0]["audit_label"] == str(YEAR)
    [mark] = tables["accounting_audit_marks"]
    assert (mark["entry_number"], mark["state"]) == (f"{YEAR}-0001", "checked")
    assert "Passt" in mark["notes"]


def test_deleting_an_open_audit(client: TestClient, books: Books) -> None:
    """The dialog deletes it, and the list is empty again."""
    books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    page = client.post(AUDITS, data=form)
    assert "audit-delete" in page.text
    gone = client.post(f"{AUDITS}/{audit_of(books).id}/delete")
    assert "Noch keine Kassenprüfung." in gone.text


# ---- assistants ----------------------------------------------------------------------------


def test_a_refused_note_or_answer_keeps_its_text(client: TestClient, books: Books) -> None:
    """Both forms stand on the page of the entry; it comes back with the text and the new notes."""
    entry = books.booked()
    books.db.commit()
    treasurer = member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",)).user
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    client.post(AUDITS, data=form)
    path = f"{AUDITS}/{audit_of(books).id}/entries/{entry.id}"
    client.post(f"{path}/mark", data={"state": "question", "text": "Wofür?", "version": "0"})

    old = {"state": "question", "text": "Mit Beleg <b>?", "version": "0"}
    page = client.post(f"{path}/mark", data=old)
    assert page.status_code == 409 and "inzwischen einen neuen Vermerk" in page.text
    assert re.search(r'name="text"[^>]*>Mit Beleg &lt;b&gt;\?</textarea>', page.text)
    assert "Wofür?" in page.text and 'name="version" value="1"' in page.text
    # Also when the entry itself has changed, and when something else is wrong
    page = client.post(f"{path}/mark", data=old | {"version": "1", "entry_digest": "x"})
    assert page.status_code == 409 and "Mit Beleg" in page.text
    page = client.post(f"{path}/mark", data=old | {"version": "1", "state": "unsinn"})
    assert page.status_code == 422 and "Mit Beleg" in page.text
    client.post(f"{path}/mark", data=old | {"version": "1"})

    log_in(client, treasurer, books.settings)
    answer = {"text": "Für Noten", "version": "1"}
    page = client.post(f"{path}/answer", data=answer)
    assert page.status_code == 409 and "Für Noten</textarea>" in page.text
    assert 'name="version" value="2"' in page.text and "Mit Beleg" in page.text

    # The auditor ticks the entry off meanwhile: no answer is asked for any more, the text is shown
    marks_of(books)[0].state = AuditMarkState.CHECKED
    books.db.commit()
    page = client.post(f"{path}/answer", data=answer)
    assert f'action="{path}/answer"' not in page.text
    assert "nicht gespeichert" in page.text and "Für Noten</textarea>" in page.text
    assert "Hier lässt sich gerade nichts mehr senden." in page.text


def test_another_refusal_of_a_note_does_not_hide_a_change(client: TestClient, books: Books) -> None:
    """A text too long says nothing about the note somebody added meanwhile: sending again tells."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    client.post(AUDITS, data=form)
    path = f"{AUDITS}/{audit_of(books).id}/entries/{entry.id}"
    client.post(f"{path}/mark", data={"state": "question", "text": "Wofür?", "version": "0"})

    seen = {"state": "checked", "version": "0", "entry_digest": "seen before"}
    page = client.post(f"{path}/mark", data=seen | {"text": "a" * 1001})
    assert page.status_code == 422 and "a</textarea>" in page.text
    assert 'name="version" value="0"' in page.text
    assert 'name="entry_digest" value="seen before"' in page.text
    page = client.post(f"{path}/mark", data=seen | {"text": "Passt"})
    assert page.status_code == 409 and 'name="version" value="1"' in page.text
    assert "seen before" not in page.text


def test_an_assistant_prepares_and_asks_but_does_not_judge(
    app: FastAPI, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """Starting, drawing and asking are planned first; ticks and the report stay with a person."""
    entry = books.booked()
    books.db.commit()
    membership = member(books.db, books.group, Role.MEMBER, extra_roles=("kassenpruefer",))
    name = membership.user.display_name
    write = {"dry_run": False}
    with mcp_client(app, settings, books.db, idp) as client:
        begin = {"fiscal_year_name": str(YEAR), "auditors": [name]}
        assert run(client, idp, "start_accounting_audit", begin)["auditors"] == [name]
        assert run(client, idp, "list_accounting_audits", {})["audits"] == []
        begun = run(client, idp, "start_accounting_audit", begin | write)["audit"]
        this = {"audit": str(YEAR)}
        draw = this | {"size": 5}
        assert run(client, idp, "draw_accounting_audit_sample", draw)["would_draw"] == {"size": 5}
        sample = run(client, idp, "draw_accounting_audit_sample", draw | write)["sample"]
        assert sample["drawn"] == 1
        ask = this | {"entry": f"{YEAR}-0001", "question": "Wofür?"}
        assert run(client, idp, "ask_accounting_audit_question", ask)["would_ask"] == "Wofür?"
        mark = run(client, idp, "ask_accounting_audit_question", ask | write)["mark"]
        assert mark["state"] == "question"
        # What an auditor decided stays, an assistant cannot turn it into a question
        [mark_row] = marks_of(books)
        mark_row.state = AuditMarkState.FINDING
        books.db.commit()
        assert "403" in refused(client, idp, "ask_accounting_audit_question", **ask, **write)
        mark_row.state = AuditMarkState.QUESTION
        books.db.commit()
        listed = run(client, idp, "list_accounting_audit_entries", this | {"show": "questions"})
        assert listed["total"] == 1
        assert run(client, idp, "get_accounting_audit", this)["progress"]["questions"] == 1
        path = f"/accounting/audits/{begun['id']}"
        for method, below, body in (
            ("POST", f"/entries/{entry.id}/mark", {"state": "checked"}),
            ("POST", f"/entries/{entry.id}/mark", {"state": "finding", "text": "Nein"}),
            ("POST", f"/entries/{entry.id}/mark", {"state": "open"}),
            ("POST", "/close", {"advice": "discharge"}),
            ("DELETE", "", None),
        ):
            message = refused(client, idp, "call_api", method=method, path=path + below, body=body)
            assert "403" in message or "KI-Assistent" in message
    [mark] = marks_of(books)
    assert mark.state == AuditMarkState.QUESTION


def test_an_assistant_answers_for_the_treasurer(
    app: FastAPI, client: TestClient, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """The question is found by the number of the entry."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    me = user_of(books, "Kim kassenpruefer")
    form = {"fiscal_year_id": str(books.year.id), "first_auditor_id": str(me.id)}
    client.post(AUDITS, data=form)
    ask = {"state": "question", "text": "Wofür?"}
    client.post(f"{AUDITS}/{audit_of(books).id}/entries/{entry.id}/mark", data=ask)
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    with mcp_client(app, settings, books.db, idp) as assistant:
        reply = {"audit": str(YEAR), "entry": f"{YEAR}-0001", "answer": "Noten"}
        tool = "answer_accounting_audit_question"
        assert run(assistant, idp, tool, reply)["would_answer"] == "Noten"
        assert marks_of(books)[0].state == AuditMarkState.QUESTION
        done = run(assistant, idp, tool, reply | {"dry_run": False})
        assert done["mark"]["state"] == "answered"
