# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of budget and account groups (#701).

Planning over the dialogs, starting with the year before, the report for the treasurer and for the
organising team, and the section on the page of a project. The rules themselves are tested on the
services in ``test_buchhaltung_budget.py``. All names are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in, without_ids
from tests.test_buchhaltung_budget import group_of, planned
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingBudgetLine,
    AccountingLedgerGroup,
    EntryDirection,
    FiscalYearStatus,
    Group,
    Role,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import journal
from tutti.modules.buchhaltung.cost_centers import project_center, track_project
from tutti.modules.buchhaltung.years import create_fiscal_year

SETUP = "/g/beispiel/accounting/setup"
REPORT = "/g/beispiel/accounting/reports/budget"


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books; today lies in their year.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    monkeypatch.setattr(journal, "today", lambda: date(YEAR, 6, 1))
    return make_books(db_session, settings)


def log_in_as(client: TestClient, books: Books, *roles: str, group: Group | None = None) -> None:
    """Logs a member with some roles in.

    :param client: Test client.
    :param books: The books.
    :param roles: Keys of the roles.
    :param group: Their group, the leading one when left out.
    """
    user = make_user(books.db, f"Kim {'-'.join(roles)}")
    add_member(books.db, group or books.group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, books.settings)


def lines_of(books: Books) -> list[AccountingBudgetLine]:
    """Reads all plans afresh.

    :param books: The books.
    :return: The plans, the oldest first.
    """
    books.db.expire_all()
    return list(
        books.db.scalars(select(AccountingBudgetLine).order_by(AccountingBudgetLine.created_at))
    )


def test_a_plan_from_creation_to_deletion(client: TestClient, books: Books) -> None:
    """The dialog takes a group or an account and an amount as people type it."""
    log_in_as(client, books, "kassier")
    assert "ist noch nichts geplant" in client.get(f"{SETUP}/budget").text
    add = f"{SETUP}/fiscal-years/{books.year.id}/budget"
    form = {
        "target": f"ledger:{books.ledger('68200').id}",
        "cost_center_id": str(books.band.id),
        "amount": "1.200,50 €",
        "note": "Mappen",
    }
    page = client.post(add, data=form)
    assert "1.200,50" in page.text and "Mappen" in page.text and "68200" in page.text
    [line] = lines_of(books)
    assert "schon einen Planwert" in client.post(add, data=form).text

    path = f"{SETUP}/budget-lines/{line.id}"
    group = group_of(books, "Spenden")
    client.post(path, data={"target": f"group:{group.id}", "amount": "300"})
    [line] = lines_of(books)
    assert (line.ledger_group_id, line.ledger_account_id, line.cost_center_id) == (
        group.id,
        None,
        None,
    )
    for bad in ({"target": "group:abc", "amount": "1"}, {"target": "", "amount": "1"}):
        assert "danger" in client.post(path, data=bad).text
    assert "danger" in client.post(path, data=form | {"amount": "viel"}).text
    assert "Planwert gelöscht." in client.post(f"{path}/delete").text
    assert lines_of(books) == []


def test_a_year_starts_with_the_one_before(client: TestClient, books: Books) -> None:
    """The toast counts, the year that was chosen stays on the page."""
    log_in_as(client, books, "kassier")
    planned(books, "68200", "300.00")
    planned(books, "40000", "900.00")
    following = create_fiscal_year(books.db, books.group.account_id, YEAR + 1)
    books.ledger("40000").archived = True
    books.db.commit()
    page = client.get(f"{SETUP}/budget", params={"year": str(following.id)}).text
    assert f"Aus {YEAR} übernehmen" in page
    take = f"{SETUP}/fiscal-years/{following.id}/budget/take-over"

    text = client.post(take, data={"source": "plan"}).text

    assert "1 Planwert übernommen." in text and "archivierten Konto" in text
    assert f'<option value="{following.id}" selected>' in text
    assert "1 gab es schon" in client.post(take, data={"source": "plan"}).text
    assert "danger" in client.post(take, data={"source": "guess"}).text


def test_a_closed_year_shows_its_plan_only(client: TestClient, books: Books) -> None:
    """No dialog, a word why, and the plan of an archived account is still there."""
    log_in_as(client, books, "kassier")
    planned(books, "68200", "300.00")
    books.ledger("68200").archived = True
    books.db.commit()
    assert "Archiviert" in client.get(f"{SETUP}/budget").text
    books.year.status = FiscalYearStatus.CLOSED
    books.db.commit()
    text = client.get(f"{SETUP}/budget").text
    assert "ist abgeschlossen, sein Budget bleibt." in text
    assert "68200" in text and "plan-modal" not in text


def test_groups_over_the_page(client: TestClient, books: Books) -> None:
    """Add, rename, move and delete; the one of a ledger account is chosen on its page."""
    log_in_as(client, books, "kassier")
    path = f"{SETUP}/ledger-groups"
    client.post(path, data={"name": "Jugendarbeit", "direction": "out"})
    group = group_of(books, "Jugendarbeit")
    client.post(f"{path}/{group.id}", data={"name": "Jugend", "position": "1"})
    books.db.refresh(group)
    assert (group.name, group.position) == ("Jugend", 1)
    ledger = books.ledger("68200")
    form = {
        "number": ledger.number,
        "name": ledger.name,
        "kind": ledger.kind.value,
        "ledger_group_id": str(group.id),
    }
    client.post(f"{SETUP}/ledger-accounts/{ledger.id}", data=form)
    books.db.refresh(ledger)
    assert ledger.ledger_group_id == group.id
    assert "Jugend" in client.get(f"{SETUP}/ledger-accounts").text
    assert "Kontengruppe gelöscht." in client.post(f"{path}/{group.id}/delete").text
    books.db.expire_all()
    assert books.db.scalar(select(AccountingLedgerGroup).filter_by(name="Jugend")) is None
    assert books.ledger("68200").ledger_group_id is None


def test_the_report_leads_to_the_entries(client: TestClient, books: Books) -> None:
    """Every row of an account links the journal with its filters; bad filters are left out."""
    log_in_as(client, books, "kassier")
    planned(books, "68200", "100.00", cost_center_id=books.band.id)
    books.booked("120.00", books.line("68200", "120.00", cost_center_id=books.band.id))
    books.booked("5.00", books.line("40000", "5.00"), direction=EntryDirection.IN)
    books.db.commit()

    text = client.get(REPORT, params={"starts_on": "nie", "center": "xyz"}).text

    assert "überzogen" in text and "nicht geplant" in text
    link = f"/g/beispiel/accounting/entries?year={books.year.id}&amp;ledger="
    assert link + f"{books.ledger('68200').id}&amp;center={books.band.id}" in text
    filtered = client.get(
        REPORT, params={"center": str(books.band.id), "starts_on": f"{YEAR}-06-01"}
    ).text
    assert "Plan des ganzen Jahres" in filtered and "40000" not in without_ids(filtered)
    answer = client.get(f"{REPORT}/export", params={"format": "csv", "center": "none"})
    assert "40000" in answer.text and "68200" not in answer.text


def test_a_cost_center_without_anything_stays_chosen(client: TestClient, books: Books) -> None:
    """The page says so instead of showing the whole club, the file holds no row."""
    log_in_as(client, books, "kassier")
    planned(books, "68200", "100.00", cost_center_id=books.band.id)
    books.db.commit()
    params = {"center": str(books.festival.id)}

    text = client.get(REPORT, params=params).text

    assert "Für diese Auswahl ist nichts geplant und nichts gebucht." in text
    assert f'value="{books.festival.id}" selected' in text and "68200" not in without_ids(text)
    answer = client.get(f"{REPORT}/export", params=params | {"format": "csv"})
    assert answer.status_code == 200 and "68200" not in answer.text


def test_the_organising_team_sees_no_account(client: TestClient, books: Books) -> None:
    """The page with sums only, from the menu; planning stays closed."""
    log_in_as(client, books, "organisation")
    planned(books, "68200", "100.00", cost_center_id=books.band.id, note="Geheim")
    books.booked("120.00", books.line("68200", "120.00", cost_center_id=books.band.id))
    books.db.commit()

    text = client.get(REPORT).text

    assert "Du siehst die Summen je Kostenstelle." in text
    assert "120,00" in text and "100,00" in text
    assert (
        "68200" not in without_ids(text)
        and "Geheim" not in text
        and "/accounting/entries" not in text
    )
    # No period to choose, and one in the address is left out
    assert "starts_on" not in text
    period = {"starts_on": f"{YEAR}-06-01", "ends_on": f"{YEAR}-06-01"}
    assert "120,00" in client.get(REPORT, params=period).text
    assert f'href="{REPORT}"' in client.get("/g/beispiel").text
    assert client.get(f"{SETUP}/budget").status_code == 403
    assert client.get("/g/beispiel/accounting/entries").status_code == 403


def test_other_members_see_nothing(client: TestClient, books: Books) -> None:
    """Neither the page nor the entry in the menu; an auditor reads the plan without buttons."""
    log_in_as(client, books)
    assert client.get(REPORT).status_code == 403
    assert client.get(f"{REPORT}/export").status_code == 403
    assert f'href="{REPORT}"' not in client.get("/g/beispiel").text
    planned(books, "68200", "100.00")
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    text = client.get(f"{SETUP}/budget").text
    assert "100,00" in text and "plan-modal" not in text
    add = f"{SETUP}/fiscal-years/{books.year.id}/budget"
    assert client.post(add, data={}).status_code == 403


def test_the_report_without_any_year(client: TestClient, books: Books) -> None:
    """The page says what is missing, there is no file yet."""
    log_in_as(client, books, "kassier")
    books.db.delete(books.year)
    books.db.commit()
    assert "Noch keine Geschäftsjahre." in client.get(REPORT).text
    assert "Noch keine Geschäftsjahre." in client.get(f"{SETUP}/budget").text
    assert client.get(f"{REPORT}/export").status_code == 404


def test_forms_refuse_ids_of_another_club(client: TestClient, books: Books) -> None:
    """In the path they are unknown, in a field nothing is saved."""
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, books.settings, "fremd", other)
    line = planned(foreign, "68200", "10.00")
    books.db.commit()
    log_in_as(client, books, "kassier")
    group = group_of(foreign, "Spenden").id
    mine = f"group:{group_of(books, 'Spenden').id}"
    form = {"target": mine, "amount": "1"}
    for path in (
        f"/budget-lines/{line.id}",
        f"/budget-lines/{line.id}/delete",
        f"/ledger-groups/{group}",
        f"/ledger-groups/{group}/delete",
        f"/fiscal-years/{foreign.year.id}/budget",
    ):
        assert client.post(f"{SETUP}{path}", data=form | {"name": "X"}).status_code == 404
    add = f"{SETUP}/fiscal-years/{books.year.id}/budget"
    client.post(add, data={"target": f"group:{group}", "amount": "1"})
    client.post(add, data=form | {"cost_center_id": str(foreign.band.id)})
    assert [row.id for row in lines_of(books)] == [line.id]


def test_a_project_shows_plan_and_actual(client: TestClient, books: Books) -> None:
    """Sums for the organising team, a link to the planning only for the treasurer."""
    switch_modules(books.db, books.group, ["buchhaltung", "organisation"])
    project = make_project(books.db, books.group, "Sommerkonzert")
    page = f"/g/beispiel/organisation/projects/{project.id}"
    log_in_as(client, books, "organisation")
    assert 'id="budget"' not in client.get(page).text
    track_project(books.db, project, True)
    center = project_center(books.db, project)
    assert center is not None
    books.db.commit()
    assert "Für dieses Projekt ist noch nichts geplant." in client.get(page).text
    planned(books, "68200", "100.00", cost_center_id=center.id)
    line = books.line("68200", "130.00", cost_center_id=center.id)
    books.booked("130.00", line)
    books.draft("130.00", line)
    books.db.commit()

    text = client.get(page).text

    assert "Die Ausgaben liegen 30,00" in text
    assert "noch nicht gebucht" in text
    assert "68200" not in without_ids(text) and "Budget planen" not in text
    log_in_as(client, books, "kassier", "organisation")
    assert f"{SETUP}/budget" in client.get(page).text


def test_a_project_of_another_group_needs_the_right_in_the_leading_one(
    client: TestClient, books: Books
) -> None:
    """A planner of the youth band sees no figures of the books of the main band."""
    youth = make_group(books.db, "jugend", "Jugendkapelle Beispielstadt")
    switch_modules(books.db, youth, ["organisation"])
    project = make_project(books.db, youth, "Sommerkonzert")
    track_project(books.db, project, True)
    books.db.commit()
    page = f"/g/jugend/organisation/projects/{project.id}"
    log_in_as(client, books, "organisation", group=youth)
    assert 'id="budget"' not in client.get(page).text
