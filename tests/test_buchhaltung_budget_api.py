# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the JSON routes of budget and account groups (#701).

Groups and plans once through their life, the report with both levels of access, the file, the
budget of a project from another group, and that nothing of another club can be reached. The rules
themselves are tested on the services in ``test_buchhaltung_budget.py``. Names are invented.
"""

import csv
import io
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_project, make_user
from tests.helpers import without_ids
from tests.test_buchhaltung_budget import group_of, planned
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import FiscalYearStatus, Group, Role
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.cost_centers import project_center, track_project

BASE = "/api/v1/g/beispiel/accounting"
Call = Callable[..., Any]


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


@pytest.fixture
def as_role(app: FastAPI, client: TestClient, settings: Settings, books: Books) -> Call:
    """Gives a function that builds a client for a member with some roles.

    :param app: The app.
    :param client: Test client.
    :param settings: Settings of the app.
    :param books: The books.
    :return: Takes roles and a group, gives a function for requests that checks the status.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)

    def login(*roles: str, group: Group | None = None) -> Call:
        """Makes a member with these roles.

        :param roles: Keys of the roles.
        :param group: Their group, the leading one when left out.
        :return: Function for requests.
        """
        subject = f"sub-{'-'.join(roles) or 'member'}"
        api_member(books.db, group or books.group, Role.MEMBER, subject=subject, extra_roles=roles)
        headers = bearer(idp.token(sub=subject, email=f"{subject}@example.org"))

        def call(method: str, path: str, body: Any = None, status: int = 200, **params: Any) -> Any:
            """Sends a request and checks its status.

            :param method: HTTP method.
            :param path: Path below the bookkeeping, or a whole one.
            :param body: JSON body.
            :param status: Expected status.
            :param params: Query parameters.
            :return: The JSON, the answer itself for a file, ``None`` without content.
            """
            url = path if path.startswith("/api/") else BASE + path
            answer = client.request(method, url, json=body, headers=headers, params=params)
            assert answer.status_code == status, answer.text
            if not answer.content:
                return None
            is_json = answer.headers["content-type"].startswith("application/json")
            return answer.json() if is_json else answer

        return call

    return login


def test_groups_from_creation_to_deletion(as_role: Call, books: Books) -> None:
    """Added as the last one, renamed and moved, used by an account, deleted without it."""
    api = as_role("kassier")
    body = {"name": "Jugendarbeit", "direction": "out"}
    group = api("POST", "/setup/ledger-groups", body, 201)
    rows = [row for row in api("GET", "/setup/ledger-groups") if row["direction"] == "out"]
    assert rows[-1] == group
    assert (group["position"], group["ledger_accounts"]) == (len(rows), 0)
    api("POST", "/setup/ledger-groups", body, 409)
    api("POST", "/setup/ledger-groups", body | {"direction": "transfer"}, 422)

    path = f"/setup/ledger-groups/{group['id']}"
    changed = api("PATCH", path, {"name": "Jugend", "position": 1})
    assert (changed["name"], changed["position"]) == ("Jugend", 1)
    ledger = f"/setup/ledger-accounts/{books.ledger('68200').id}"
    before = api("PATCH", ledger, {"name": "Noten"})["ledger_group_id"]
    assert before is not None
    assert api("PATCH", ledger, {"ledger_group_id": group["id"]})["ledger_group_id"] == group["id"]
    income = {"ledger_group_id": str(group_of(books, "Spenden").id)}
    api("PATCH", ledger, income, 422)
    api("DELETE", path, status=204)
    api("DELETE", path, status=404)
    row = next(row for row in api("GET", "/setup/ledger-accounts") if row["number"] == "68200")
    assert row["ledger_group_id"] is None


def test_plans_from_creation_to_deletion(as_role: Call, books: Books) -> None:
    """The plan of a year with its sums, changed to a group and without a cost center."""
    api = as_role("kassier")
    year = f"/setup/fiscal-years/{books.year.id}/budget"
    empty = api("GET", year)
    assert (empty["editable"], empty["previous_year_id"], empty["lines"]) == (True, None, [])
    body = {
        "ledger_account_id": str(books.ledger("68200").id),
        "cost_center_id": str(books.band.id),
        "amount": "300.00",
        "note": "Mappen",
    }
    line = api("POST", year, body, 201)
    assert line["ledger_account_number"] == "68200"
    assert (line["direction"], line["note"], line["ledger_group_id"]) == ("out", "Mappen", None)
    api("POST", year, body, 409)
    api("POST", year, body | {"amount": "0"}, 422)
    api("POST", year, {"amount": "1.00"}, 422)

    path = f"/setup/budget-lines/{line['id']}"
    group = group_of(books, "Spenden")
    change = {"ledger_account_id": None, "ledger_group_id": str(group.id), "cost_center_id": None}
    row = api("PATCH", path, change | {"amount": "400"})
    assert (row["direction"], row["name"], row["cost_center_id"]) == ("in", "Spenden", None)
    assert row["ledger_account_number"] is None
    api("PATCH", path, {"amount": None}, 422)
    assert api("PATCH", path, {"note": ""})["amount"] == "400.00"
    plan = api("GET", year)
    assert (plan["planned_income"], plan["planned_expenses"]) == ("400.00", "0.00")
    api("DELETE", path, status=204)
    api("DELETE", path, status=404)


def test_a_new_year_starts_with_the_one_before(as_role: Call, books: Books) -> None:
    """Over the API with plan or actual; a closed year answers 409."""
    api = as_role("kassier")
    planned(books, "68200", "300.00")
    books.db.commit()
    following = api("POST", "/setup/fiscal-years", {}, 201)["id"]
    year = f"/setup/fiscal-years/{following}/budget"
    assert api("GET", year)["previous_year_id"] == str(books.year.id)
    planned_over = api("POST", f"{year}/take-over", {"source": "plan", "dry_run": True})
    assert api("GET", year)["planned_expenses"] == "0.00"
    done = api("POST", f"{year}/take-over", {"source": "plan"})
    assert (done["added"], done["kept"], done["left_out"]) == (1, 0, 0)
    for answer in (planned_over, done):
        [line] = answer["budget_lines"]
        assert (line["ledger_account_number"], line["amount"]) == ("68200", "300.00")
    api("POST", f"{year}/take-over", {"source": "guess"}, 422)
    api("POST", f"{year}/take-over", {"source": "actual"}, 409)
    books.year.status = FiscalYearStatus.CLOSED
    books.db.commit()
    first = f"/setup/fiscal-years/{books.year.id}/budget"
    assert api("GET", first)["editable"] is False
    line = api("GET", first)["lines"][0]
    api("PATCH", f"/setup/budget-lines/{line['id']}", {"amount": "1.00"}, 409)


def test_the_report_for_who_reads_the_books(as_role: Call, books: Books) -> None:
    """Rows with accounts, the traffic light, the filters and what they refuse."""
    planned(books, "68200", "100.00", cost_center_id=books.band.id, note="Mappen")
    books.booked("120.00", books.line("68200", "120.00", cost_center_id=books.band.id))
    books.booked("40.00", books.line("40500", "40.00"), direction="in")
    books.db.commit()
    api = as_role("kassenpruefer")

    report = api("GET", "/reports/budget", fiscal_year_id=str(books.year.id))

    assert (report["detailed"], report["fiscal_year_name"]) == (True, books.year.name)
    band, rest = report["cost_centers"]
    assert (band["cost_center_id"], rest["cost_center_id"]) == (str(books.band.id), None)
    [row] = band["rows"]
    assert (row["ledger_account_number"], row["note"], row["state"]) == ("68200", "Mappen", "over")
    assert (row["planned"], row["actual"], row["rest"], row["percent"]) == (
        "100.00",
        "120.00",
        "-20.00",
        120,
    )
    assert rest["income"]["planned"] is None
    assert (report["result"], report["planned_result"]) == ("-80.00", "-100.00")
    assert [row["name"] for row in report["fiscal_years"]] == [books.year.name]

    only = api("GET", "/reports/budget", cost_center_id="none")
    assert ([row["name"] for row in only["cost_centers"]], only["result"]) == (
        ["Ohne Kostenstelle"],
        "40.00",
    )
    unused = api("GET", "/reports/budget", cost_center_id=str(books.festival.id))
    assert (unused["cost_centers"], unused["income"]["planned"]) == ([], None)
    part = api("GET", "/reports/budget", starts_on=f"{YEAR}-06-01")
    assert part["expenses"]["actual"] == "0.00"
    api("GET", "/reports/budget", starts_on=f"{YEAR + 1}-06-01", status=422)
    api("GET", "/reports/budget", cost_center_id="alle", status=422)
    api("GET", "/reports/budget", cost_center_id=str(uuid.uuid4()), status=404)
    api("GET", "/reports/budget", fiscal_year_id=str(uuid.uuid4()), status=404)


def test_the_organising_team_sees_sums_and_no_account(as_role: Call, books: Books) -> None:
    """``buchhaltung.budget`` alone: totals per cost center, in the answer and in the file."""
    planned(books, "68200", "100.00", cost_center_id=books.band.id, note="Geheim")
    books.booked("120.00", books.line("68200", "120.00", cost_center_id=books.band.id))
    books.db.commit()
    team = as_role("organisation")

    report = team("GET", "/reports/budget")

    assert report["detailed"] is False
    [center] = report["cost_centers"]
    assert center["rows"] == []
    assert (center["expenses"]["planned"], center["expenses"]["actual"]) == ("100.00", "120.00")
    text = team("GET", "/reports/budget/export", format="csv").content.decode("utf-8-sig")
    assert "68200" not in text and "Geheim" not in text and "120,00" in text
    for path in ("/setup/ledger-groups", f"/setup/fiscal-years/{books.year.id}/budget"):
        team("GET", path, status=403)
    # Day by day the sums would tell amount and date of an entry
    for path in ("/reports/budget", "/reports/budget/export"):
        for name in ("starts_on", "ends_on"):
            team("GET", path, status=403, **{name: DAY.isoformat()})


def test_the_start_page_names_what_is_left(as_role: Call, books: Books) -> None:
    """The figures of the books hold the rest of the budget beside everything else."""
    api = as_role("kassenpruefer")
    assert api("GET", "/overview")["budget_rest"] is None
    planned(books, "68200", "100.00")
    books.booked("120.00", books.line("68200", "120.00"))
    books.db.commit()
    found = api("GET", "/overview")
    assert (found["budget_rest"], found["sums"]["expenses"]) == ("-20.00", "120.00")


def test_the_file_holds_numbers(as_role: Call, books: Books) -> None:
    """Also what is over the plan stays a number, a name never becomes a formula."""
    planned(books, "68200", "100.00", note="=1+1")
    books.booked("120.00", books.line("68200", "120.00"))
    books.db.commit()
    api = as_role("kassier")

    answer = api("GET", "/reports/budget/export", format="csv", starts_on=f"{YEAR}-02-01")
    assert f"budget-{YEAR}-{YEAR}0201-{YEAR}1231.csv" in answer.headers["content-disposition"]
    [row] = csv.DictReader(io.StringIO(answer.content.decode("utf-8-sig")), delimiter=";")
    assert (row["Konto"], row["Plan"], row["Ist"]) == ("68200", "100,00", "120,00")
    assert (row["Rest"], row["Prozent"], row["Notiz"]) == ("-20,00", "120", "'=1+1")

    answer = api("GET", "/reports/budget/export")
    assert f'"budget-{YEAR}.xlsx"' in answer.headers["content-disposition"]
    sheet = load_workbook(io.BytesIO(answer.content)).active
    header, values = sheet.iter_rows(values_only=True)
    found = dict(zip(header, values, strict=True))
    assert (found["Rest"], found["Notiz"]) == (-20, "=1+1")
    assert sheet.cell(2, len(header)).data_type == "s"
    api("GET", "/reports/budget/export", format="pdf", status=422)


def test_who_may_not(as_role: Call, books: Books) -> None:
    """A plain member sees nothing, an auditor changes nothing."""
    member, auditor = as_role(), as_role("kassenpruefer")
    group = group_of(books, "Spenden").id
    for path in ("/reports/budget", "/reports/budget/export", "/setup/ledger-groups"):
        member("GET", path, status=403)
    year = f"/setup/fiscal-years/{books.year.id}/budget"
    auditor("GET", year)
    auditor("POST", year, {"ledger_group_id": str(group), "amount": "1.00"}, 403)
    auditor("POST", f"{year}/take-over", {"source": "plan"}, 403)
    auditor("POST", "/setup/ledger-groups", {"name": "X", "direction": "in"}, 403)
    auditor("PATCH", f"/setup/ledger-groups/{group}", {"name": "X"}, 403)
    auditor("DELETE", f"/setup/ledger-groups/{group}", status=403)


def test_nothing_of_another_club_is_reached(as_role: Call, books: Books) -> None:
    """Ids of another club answer 404 in the path and 422 in a body."""
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, books.settings, "fremd", other)
    line = planned(foreign, "68200", "10.00")
    books.db.commit()
    api = as_role("kassier")
    group = group_of(foreign, "Spenden").id
    for method, path, body in (
        ("PATCH", f"/setup/ledger-groups/{group}", {"name": "Neu"}),
        ("DELETE", f"/setup/ledger-groups/{group}", None),
        ("PATCH", f"/setup/budget-lines/{line.id}", {"amount": "1.00"}),
        ("DELETE", f"/setup/budget-lines/{line.id}", None),
        ("GET", f"/setup/fiscal-years/{foreign.year.id}/budget", None),
        ("POST", f"/setup/fiscal-years/{foreign.year.id}/budget/take-over", {"source": "plan"}),
        ("GET", f"/reports/budget?fiscal_year_id={foreign.year.id}", None),
        ("GET", f"/reports/budget?cost_center_id={foreign.band.id}", None),
    ):
        # The query is part of the path here, so no parameters are added
        api_path, _sep, query = path.partition("?")
        params = dict([query.split("=")]) if query else {}
        api(method, api_path, body, 404, **params)
    year = f"/setup/fiscal-years/{books.year.id}/budget"
    api("POST", year, {"ledger_group_id": str(group), "amount": "1.00"}, 422)
    mine = {"ledger_group_id": str(group_of(books, "Spenden").id), "amount": "1.00"}
    api("POST", year, mine | {"cost_center_id": str(foreign.band.id)}, 422)
    ledger = f"/setup/ledger-accounts/{books.ledger('40500').id}"
    api("PATCH", ledger, {"ledger_group_id": str(group)}, 422)


def test_the_report_without_a_year(as_role: Call, db_session: Session, books: Books) -> None:
    """Books that are not set up yet say so instead of an empty report."""
    db_session.delete(books.year)
    db_session.commit()
    as_role("kassier")("GET", "/reports/budget", status=409)


# ---- a project -----------------------------------------------------------------------------


@pytest.fixture
def youth(books: Books) -> Group:
    """Creates a second group of the club that plans projects.

    :param books: The books, led by the other group.
    :return: The group.
    """
    group = make_group(books.db, "jugend", "Jugendkapelle Beispielstadt")
    switch_modules(books.db, group, ["organisation"])
    books.db.commit()
    return group


def test_the_budget_of_a_project_needs_the_right_where_the_books_are(
    as_role: Call, books: Books, youth: Group
) -> None:
    """The role "Organisation" of the own group does not open the books of another one."""
    project = make_project(books.db, youth, "Sommerkonzert")
    path = f"/api/v1/g/jugend/organisation/projects/{project.id}/budget"
    team = as_role("organisation", group=youth)
    team("GET", path, status=403)
    as_role("organisation")  # the same member, now also in the leading group

    empty = team("GET", path)
    assert (empty["tracked"], empty["planned_expenses"], empty["expenses"]) == (False, None, "0")
    track_project(books.db, project, True)
    center = project_center(books.db, project)
    assert center is not None
    planned(books, "68200", "100.00", cost_center_id=center.id)
    books.booked("30.00", books.line("68200", "30.00", cost_center_id=center.id))
    books.draft("5.00", books.line("68200", "5.00", cost_center_id=center.id))
    books.db.commit()

    found = team("GET", path)
    assert found["tracked"] is True
    assert (found["planned_expenses"], found["expenses"], found["open_expenses"]) == (
        "100.00",
        "30.00",
        "5.00",
    )
    assert "68200" not in without_ids(str(found))

    switch_modules(books.db, books.group, [])
    books.db.commit()
    team("GET", path, status=409)
