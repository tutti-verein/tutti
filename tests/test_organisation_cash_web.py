# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the cash registers of an event (#698): the evening from the change to the
closed register on the phone, who gets in, and what a refused form shows."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.cash_helpers import Festival, make_festival, member_with, money
from tests.factories import make_group
from tests.helpers import HTMX, log_in
from tests.test_inventar_attachments import pdf_bytes
from tutti.config import Settings
from tutti.models import CashCountKind, CashRegisterStatus, Membership, PlanningCashRegister
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import READ

ORG = "/g/beispiel/organisation"


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


def enter(client: TestClient, fest: Festival, member: Membership) -> TestClient:
    """Logs one of the members in.

    :param client: Test client.
    :param fest: The festival.
    :param member: The member.
    :return: The client.
    """
    log_in(client, member.user, fest.settings)
    return client


def pieces(**numbers: int) -> list[str]:
    """Fills the list of notes and coins of the form.

    :param numbers: ``p5000=10`` for ten of 50 €.
    :return: One text per note and coin.
    """
    return [str(numbers.get(f"p{value}", "")) for value in cash.DENOMINATIONS]


def test_an_evening_from_setup_to_the_closed_register(client: TestClient, fest: Festival) -> None:
    """Manager sets up, the counting member counts and confirms, the manager closes."""
    enter(client, fest, fest.manager)
    base = f"{ORG}/projects/{fest.project.id}/cash"
    assert client.get(base).status_code == 200
    assert client.get(f"{base}/new").status_code == 200
    answer = client.post(
        base,
        data={
            "name": "Kasse Essen",
            "person": [str(fest.counter.id)],
            "line_text": ["Speisen", "Getränke"],
        },
        follow_redirects=False,
    )
    assert answer.status_code == 303
    url = answer.headers["location"]
    register = fest.db.get_one(PlanningCashRegister, url.rsplit("/", 1)[1])
    assert client.get(url).status_code == 200
    assert client.get(f"{url}/edit").status_code == 200

    enter(client, fest, fest.counter)
    assert "Kasse Essen" in client.get(f"{ORG}/mine").text
    assert client.get(f"{url}/counts/new?kind=float").status_code == 200
    for form in (
        {
            "kind": "float",
            "piece": pieces(),
            "amount": "100,00",
            "day": "2026-05-02",
            "time": "17:00",
        },
        {
            "kind": "final",
            "piece": pieces(p5000=10, p200=5),
            "person": [str(fest.counter.id)],
            "day": "2026-05-02",
            "time": "23:30",
        },
    ):
        assert client.post(f"{url}/counts", data=form, follow_redirects=False).status_code == 303
    answer = client.post(
        f"{url}/expenses",
        data={"text": "Eiswürfel", "amount": "12,50"},
        files={"file": ("eis.pdf", pdf_bytes(), "application/pdf")},
        follow_redirects=False,
    )
    assert answer.status_code == 303
    fest.db.expire_all()
    assert cash.result_of(register).income == money("422.50")
    assert client.get(f"{url}/files/{register.expenses[0].receipt_id}").status_code == 200

    page = client.get(url).text
    assert "422,50" in page
    food, drinks = register.lines
    client.post(
        f"{url}/split",
        data={
            "line": [str(food.id), str(drinks.id)],
            "share": ["300", "122,50"],
            "basis": "Strichliste",
            "version": str(register.version),
        },
    )
    fest.db.expire_all()
    client.post(f"{url}/confirm", data={"version": str(register.version)})
    fest.db.expire_all()
    assert register.status == CashRegisterStatus.OPEN

    enter(client, fest, fest.manager)
    client.post(f"{url}/confirm", data={"version": str(register.version)})
    fest.db.expire_all()
    assert register.status == CashRegisterStatus.CLOSED
    page = client.get(url)
    assert page.status_code == 200
    assert "Abgeschlossen" in page.text
    assert client.get(f"{url}/sheet.pdf").headers["content-type"] == "application/pdf"
    history = client.get(f"{url}/history", headers=HTMX)
    assert history.status_code == 200
    assert "<p>: </p>" not in history.text
    assert "<p>Einnahmen: 422,50" in history.text
    assert "Kasse Essen" in client.get(base).text


def test_paths_of_a_register_are_closed_to_others(client: TestClient, fest: Festival) -> None:
    """No amounts without the right: neither the page nor the list nor the project says a word."""
    register = fest.register()
    fest.count(register)
    url = f"{ORG}/cash-registers/{register.id}"
    reader = member_with(fest.db, fest.group, "Lena Leserin", READ)

    enter(client, fest, fest.helper)
    for path in ("", "/edit", "/counts/new", "/sheet.pdf", "/history"):
        assert client.get(url + path).status_code in (403, 404)
    assert client.get(f"{ORG}/projects/{fest.project.id}/cash").status_code == 404
    assert "Kasse Essen" not in client.get(f"{ORG}/mine").text

    enter(client, fest, reader)
    page = client.get(f"{ORG}/projects/{fest.project.id}")
    assert page.status_code == 200
    assert "Kasse Essen" not in page.text
    assert client.get(url).status_code in (403, 404)


def test_counting_member_may_not_set_up_or_reopen(client: TestClient, fest: Festival) -> None:
    """Recording is one thing, managing another."""
    register = fest.register()
    fest.count(register)
    fest.confirm(register)
    url = f"{ORG}/cash-registers/{register.id}"

    enter(client, fest, fest.counter)
    page = client.get(url).text
    assert "/reopen" not in page
    assert "/edit" not in page
    for path in ("", "/delete", "/reopen"):
        assert client.post(url + path, data={"reason": "x", "name": "x"}).status_code in (403, 404)
    fest.db.expire_all()
    assert register.status == CashRegisterStatus.CLOSED


def test_refused_count_keeps_what_was_typed(client: TestClient, fest: Festival) -> None:
    """Nobody counts the coins again because a name was missing."""
    register = fest.register()
    url = f"{ORG}/cash-registers/{register.id}"
    enter(client, fest, fest.counter)

    answer = client.post(
        f"{url}/counts",
        data={
            "kind": "final",
            "piece": pieces(p5000=13),
            "note": "Zelt",
            "day": "2026-05-02",
            "time": "23:30",
        },
    )

    assert answer.status_code == 422
    assert re.search(r'value="13"', answer.text)
    assert "Zelt" in answer.text
    assert "wer gezählt hat" in answer.text


@pytest.mark.parametrize("number", ["x", "-1", "1.5", "²"])
def test_pieces_that_are_no_numbers_are_refused(
    client: TestClient, fest: Festival, number: str
) -> None:
    """A typing error never becomes a wrong sum."""
    register = fest.register()
    enter(client, fest, fest.counter)
    answer = client.post(
        f"{ORG}/cash-registers/{register.id}/counts",
        data={
            "kind": "final",
            "piece": [number],
            "person": [str(fest.counter.id)],
            "day": "2026-05-02",
            "time": "23:30",
        },
    )
    assert answer.status_code == 422
    fest.db.expire_all()
    assert register.counts == []


def test_page_without_or_with_an_old_version_changes_nothing(
    client: TestClient, fest: Festival
) -> None:
    """Confirming, correcting and splitting need the version the page showed."""
    register = fest.register()
    fest.count(register)
    url = f"{ORG}/cash-registers/{register.id}"
    count = register.counts[0]
    enter(client, fest, fest.manager)
    for version in ("", "x", str(register.version - 1)):
        client.post(f"{url}/confirm", data={"version": version})
        client.post(f"{url}/counts/{count.id}/delete", data={"version": version})
        client.post(f"{url}/delete", data={"version": version})
    fest.db.expire_all()
    assert register.confirmations == []
    assert len(register.counts) == 1


def test_register_of_another_group_is_not_found(client: TestClient, fest: Festival) -> None:
    """The manager of one club does not reach the registers of the next."""
    other = make_festival(fest.db, fest.settings, make_group(fest.db, "anders", "Brassband"))
    theirs = other.register()
    enter(client, fest, fest.manager)

    assert client.get(f"{ORG}/cash-registers/{theirs.id}").status_code == 404
    assert client.get(f"{ORG}/projects/{other.project.id}/cash").status_code == 404
    mine = fest.register()
    file_url = f"{ORG}/cash-registers/{mine.id}/files/{other.project.id}"
    assert client.get(file_url).status_code == 404


def test_manager_reopens_and_deletes(client: TestClient, fest: Festival) -> None:
    """A closed register opens with a reason, then it may go."""
    register = fest.register()
    fest.count(register, CashCountKind.FINAL)
    fest.confirm(register)
    url = f"{ORG}/cash-registers/{register.id}"
    enter(client, fest, fest.manager)

    client.post(f"{url}/reopen", data={"reason": "Vertauscht"})
    fest.db.expire_all()
    assert register.status == CashRegisterStatus.OPEN
    register_id = register.id
    client.post(f"{url}/delete", data={"version": str(register.version)})
    fest.db.expire_all()
    assert fest.db.get(PlanningCashRegister, register_id) is None


def hidden(page: str, name: str = "version") -> str:
    """Reads a hidden field of the first form that has it.

    :param page: The page.
    :param name: Name of the field.
    :return: Its value.
    """
    found = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert found is not None
    return found[1]


def test_an_outdated_register_form_says_what_saving_does(
    client: TestClient, fest: Festival
) -> None:
    """The typed values stay, the way to the stored ones is there, saving again replaces them."""
    register = fest.register()
    url = f"{ORG}/cash-registers/{register.id}"
    enter(client, fest, fest.manager)
    form = {"name": "Kasse Bar", "person": [str(fest.counter.id)], "line_text": ["Bar"]}
    form["version"] = str(register.version)
    form["line_id"] = [str(register.lines[0].id)]
    fest.count(register)

    # Another mistake first: it must not hide that the register has changed
    page = client.post(url, data=form | {"person": ["x"]})
    assert page.status_code == 422 and hidden(page.text) == form["version"]

    page = client.post(url, data=form)
    fest.db.expire_all()
    assert page.status_code == 422 and register.name == "Kasse Essen"
    assert "Deine Eingaben stehen noch da" in page.text and 'value="Kasse Bar"' in page.text
    assert f'href="{url}/edit"' in page.text

    client.post(url, data=form | {"version": hidden(page.text)})
    fest.db.expire_all()
    assert register.name == "Kasse Bar"


def test_an_outdated_count_says_what_saving_does(client: TestClient, fest: Festival) -> None:
    """A corrected count is compared with the state its form was opened on, also after an error."""
    register = fest.register()
    fest.count(register)
    count = register.counts[0]
    url = f"{ORG}/cash-registers/{register.id}/counts/{count.id}"
    enter(client, fest, fest.manager)
    form = {
        "kind": "final",
        "piece": pieces(p5000=13),
        "person": [str(fest.counter.id)],
        "day": "2026-05-02",
        "time": "23:30",
        "version": str(register.version),
    }
    fest.count(register, pieces={5000: 11}, count_id=count.id)

    page = client.post(url, data=form | {"day": ""})
    assert page.status_code == 422 and hidden(page.text) == form["version"]

    page = client.post(url, data=form)
    fest.db.expire_all()
    assert page.status_code == 422 and register.counts[0].amount == money("550.00")
    assert "Deine Eingaben stehen noch da" in page.text and 'value="13"' in page.text
    assert f'href="{url}/edit"' in page.text

    client.post(url, data=form | {"version": hidden(page.text)})
    fest.db.expire_all()
    assert register.counts[0].amount == money("650.00")


def test_an_outdated_expense_keeps_its_text_and_says_how_to_go_on(
    client: TestClient, fest: Festival
) -> None:
    """The dialog opens again with its old version, so the message names the way out of it."""
    register = fest.register()
    url = f"{ORG}/cash-registers/{register.id}"
    enter(client, fest, fest.manager)
    client.post(f"{url}/expenses", data={"text": "Eis", "amount": "4,00"})
    fest.db.expire_all()
    [expense] = register.expenses
    old = {"version": str(register.version - 1)}

    page = client.post(f"{url}/expenses/{expense.id}", data=old | {"text": "Eis", "amount": "5"})
    assert "data-nw-refused" in page.text and "lade die Seite neu" in page.text
    # Without a dialog there is nothing to open again
    page = client.post(f"{url}/expenses/{expense.id}/delete", data=old)
    assert "inzwischen geändert" in page.text and "data-nw-refused" not in page.text
    fest.db.expire_all()
    assert [each.amount for each in register.expenses] == [money("4.00")]
