# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages and the API of the drinks of an event (#1005): a festival from the first
article to the PDF, who sees prices, and what a refused form shows."""

import re
from decimal import Decimal
from html import unescape
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.cash_helpers import FEST, Festival, make_festival, member_with
from tests.drink_helpers import add_article, counted_register, deliver, eight_articles
from tests.factories import make_group, make_project
from tests.helpers import HTMX
from tests.test_organisation_cash_api import Caller, idp  # noqa: F401
from tests.test_organisation_cash_web import enter, hidden
from tutti.config import Settings
from tutti.models import PlanningDrinkArticle, PlanningDrinkDelivery
from tutti.modules.organisation import cash, drinks
from tutti.modules.organisation.access import CASH, READ, TEMPLATES, WRITE
from tutti.modules.organisation.plan_templates import save_as_template

ORG = "/g/beispiel/organisation"


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


def flat(html: str) -> str:
    """Reads the text of a page.

    :param html: The page.
    :return: Its words with single spaces.
    """
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def post(client: TestClient, path: str, data: dict[str, Any], status: int = 303) -> str:
    """Sends a form.

    :param client: Test client, logged in.
    :param path: Path below the module.
    :param data: The fields.
    :param status: Expected status.
    :return: The page of the answer.
    """
    answer = client.post(ORG + path, data=data, follow_redirects=False)
    assert answer.status_code == status, flat(answer.text)
    return answer.text


def test_festival_on_the_pages(client: TestClient, fest: Festival) -> None:
    """Articles, a delivery with its correction, the rest, the PDF and the history."""
    register = counted_register(fest)
    enter(client, fest, fest.manager)
    base = f"/projects/{fest.project.id}/drinks"
    assert "Noch keine Artikel" in client.get(ORG + base).text
    # Without articles there is nothing to deliver or to count
    assert client.get(f"{ORG}{base}/rest", follow_redirects=False).status_code == 303
    form = {
        "name": "Bier",
        "container": "crate",
        "portions": "20",
        "price": "3,50",
        "purchase_price": "18,90",
        "deposit": "3,10",
        "target": f"register:{register.id}",
    }
    assert client.get(f"{ORG}{base}/articles/new").status_code == 200
    post(client, f"{base}/articles", form)
    [article] = drinks.articles_of(fest.db, fest.project)
    assert (article.price, article.register_id) == (Decimal("3.50"), register.id)
    # The next one starts like the last one
    following = client.get(f"{ORG}{base}/articles/new")
    assert following.status_code == 200
    assert re.search(rf'value="register:{register.id}"\s+selected', following.text)
    edit = f"/drink-articles/{article.id}"
    assert 'value="3,50"' in client.get(f"{ORG}{edit}/edit").text
    post(client, edit, form | {"portions": "24", "version": "1"})

    assert client.get(f"{ORG}{base}/deliveries/new").status_code == 200
    came = {"day": "2026-05-01", "article": [str(article.id)], "quantity": ["30"]}
    post(client, f"{base}/deliveries", came)
    [delivery] = drinks.deliveries_of(fest.db, fest.project)
    assert 'value="30"' in client.get(f"{ORG}/drink-deliveries/{delivery.id}/edit").text
    post(
        client,
        f"/drink-deliveries/{delivery.id}",
        came | {"quantity": ["32"], "note": "Lieferschein 7", "version": "1"},
    )
    rest = {
        "article": [str(article.id)],
        "version": ["2"],
        "returned": ["9"],
        "leftover": ["7,5"],
        "free": ["12"],
        "broken": [""],
    }
    post(client, f"{base}/rest", rest)
    assert 'value="7,5"' in client.get(f"{ORG}{base}/rest").text

    # 23 crates of 24 without 7.5 left and 12 free: 532.5 portions
    page = flat(client.get(ORG + base).text)
    for part in ("Soll 1.863,75 €", "Ist 1.850,00 €", "-13,75 €", "544,5 Portionen", "434,70 €"):
        assert part in page.replace("−", "-").replace("\u00a0", " "), part
    assert "32 × Bier" in page and "Lieferschein 7" in page
    answer = client.get(f"{ORG}{base}/sheet.pdf")
    assert answer.status_code == 200 and answer.content.startswith(b"%PDF")
    assert "1 Artikel" in flat(client.get(f"{ORG}/projects/{fest.project.id}").text)
    post(client, f"{base}/history", {"note": "Neun Kisten gingen zurück"})
    history = flat(client.get(f"{ORG}{base}/history", headers=HTMX).text)
    assert "Neun Kisten gingen zurück" in history and "Lieferung" in history
    # Portions read like on the page, not as stored ("0.00")
    assert "Angebrochener Rest: 0 → 7,5" in history and "Freigetränke: 0 → 12" in history

    post(client, f"/drink-deliveries/{delivery.id}/delete", {"version": "1"})
    assert "inzwischen geändert" in client.get(ORG + base).text
    post(client, f"/drink-deliveries/{delivery.id}/delete", {"version": "2"})
    post(client, f"{edit}/delete", {"version": "3"})
    fest.db.expire_all()
    assert not drinks.articles_of(fest.db, fest.project)


def test_article_of_one_kind_of_income(client: TestClient, fest: Festival) -> None:
    """The form keeps the income line of a register, whose value holds two ids."""
    register = counted_register(fest)
    enter(client, fest, fest.manager)
    target = f"register:{register.id}:{register.lines[0].id}"
    form = {"name": "Bier", "container": "crate", "portions": "20", "price": "3", "target": target}
    post(client, f"/projects/{fest.project.id}/drinks/articles", form)
    [article] = drinks.articles_of(fest.db, fest.project)
    assert (article.register_id, article.line_id) == (register.id, register.lines[0].id)
    # The only line of a register is offered as the register, saving the form keeps the comparison
    page = client.get(f"{ORG}/drink-articles/{article.id}/edit").text
    assert f'value="register:{register.id}" selected' in page
    assert "Kasse Getränke" in flat(client.get(f"{ORG}/projects/{fest.project.id}/drinks").text)
    cash.update_register(
        fest.db,
        fest.group,
        register,
        cash.RegisterValues(
            register.name,
            lines=[cash.LineValues("Getränke", id=register.lines[0].id), cash.LineValues("Essen")],
        ),
    )
    fest.db.commit()
    page = client.get(f"{ORG}/drink-articles/{article.id}/edit").text
    assert f'value="{target}" selected' in page


@pytest.mark.parametrize("language", ["de", "en"])
def test_large_numbers_survive_the_forms(client: TestClient, fest: Festival, language: str) -> None:
    """A form that is only opened and saved changes nothing, also in English (``1,200``)."""
    article = add_article(fest, portions=Decimal("1500.5"))
    rest = drinks.RestValues(free=Decimal(1200), leftover=Decimal("2.5"))
    drinks.save_rests(fest.db, fest.project, {article.id: rest})
    fest.db.commit()
    enter(client, fest, fest.manager)
    client.headers["Accept-Language"] = language
    base = f"/projects/{fest.project.id}/drinks"
    page = client.get(f"{ORG}{base}/rest").text
    assert ("Returns and leftovers" in page) == (language == "en")

    def held(html: str, field: str) -> str:
        """Reads what a field of a form holds.

        :param html: The page.
        :param field: Name of the field.
        :return: Its value.
        """
        match = re.search(rf'name="{field}" value="([^"]*)"', html)
        assert match is not None
        return match.group(1)

    fields = ("article", "version", "returned", "leftover", "free", "broken")
    # Without what the fields held every row counts as changed
    post(client, f"{base}/rest", {field: [held(page, field)] for field in fields})
    edit = f"/drink-articles/{article.id}"
    page = client.get(f"{ORG}{edit}/edit").text
    form = {key: held(page, key) for key in ("name", "portions", "price", "version")}
    post(client, edit, form | {"container": "crate"})
    fest.db.expire_all()
    assert (article.free, article.leftover, article.portions) == (
        Decimal(1200),
        Decimal("2.5"),
        Decimal("1500.5"),
    )
    typed = {"article": [str(article.id)], "version": [str(article.version)]}
    typed |= {"free": ["1,000" if language == "en" else "1.000"]}
    post(client, f"{base}/rest", typed)
    fest.db.expire_all()
    assert article.free == Decimal(1000)


def test_two_people_count_at_the_same_time(client: TestClient, fest: Festival) -> None:
    """Different articles do not get in each other's way; the same one shows its new numbers."""
    first, second = add_article(fest, "Bier"), add_article(fest, "Wein")
    enter(client, fest, fest.manager)
    path = f"/projects/{fest.project.id}/drinks/rest"
    form = {
        "article": [str(first.id), str(second.id)],
        "version": ["1", "1"],
        "returned": ["2", ""],
        "leftover": ["", ""],
        "free": ["", ""],
        "broken": ["", ""],
        "was_returned": ["", ""],
        "was_leftover": ["", ""],
        "was_free": ["", ""],
        "was_broken": ["", ""],
    }
    # Somebody else saved the second article after this form was opened
    drinks.save_rests(fest.db, fest.project, {second.id: drinks.RestValues(5, version=1)})
    fest.db.commit()
    post(client, path, form)
    fest.db.expire_all()
    assert (first.returned, second.returned) == (2, 5)

    page = post(client, path, form | {"version": ["2", "1"], "returned": ["3", "7"]}, 422)
    assert "Hier steht der neue Stand" in page
    fields = re.findall(r'name="(version|returned|was_returned)" value="([^"]*)"', page)
    values = {key: [value for name, value in fields if name == key] for key, __ in fields}
    # The first article keeps what was typed, the second one shows what is stored now
    assert values == {"version": ["2", "2"], "returned": ["3", "5"], "was_returned": ["2", "5"]}


def test_refused_forms_keep_what_was_typed(client: TestClient, fest: Festival) -> None:
    """The error stands at its field and nothing typed is lost."""
    article = add_article(fest)
    enter(client, fest, fest.manager)
    base = f"/projects/{fest.project.id}/drinks"
    form = {"name": "Wein", "container": "bottle", "portions": "5", "price": ""}
    page = post(client, f"{base}/articles", form, 422)
    assert 'id="price-error"' in page and 'value="Wein"' in page
    page = post(client, f"{base}/articles", form | {"price": "4", "portions": "viele"}, 422)
    assert 'id="portions-error"' in page
    page = post(client, f"{base}/articles", form | {"price": "4", "target": "register:x"}, 422)
    assert "Bitte wähle einen Eintrag der Liste." in page
    row = {"article": [str(article.id)], "quantity": ["3,5"], "day": "2026-05-01", "note": "Eilig"}
    page = post(client, f"{base}/deliveries", row, 422)
    assert f'id="quantity_{article.id}-error"' in page and 'value="3,5"' in page
    assert 'value="Eilig"' in page
    page = post(client, f"{base}/deliveries", row | {"quantity": ["3"], "day": ""}, 422)
    assert "Bitte den Tag der Lieferung angeben." in page
    rest = {"article": [str(article.id)], "version": ["1"], "returned": ["x"], "free": ["4"]}
    page = post(client, f"{base}/rest", rest, 422)
    assert f'id="returned_{article.id}-error"' in page and 'value="4"' in page
    assert client.post(f"{ORG}{base}/rest", data={"article": ["x"]}).status_code == 404


def test_only_the_right_opens_prices(client: TestClient, fest: Festival) -> None:
    """A member who reads and plans sees no amounts, neither in the project nor in templates."""
    article = add_article(fest, price=Decimal("8.88"))
    deliver(fest, {article.id: 1})
    template = save_as_template(fest.db, fest.group, fest.project, "Festvorlage", {})
    planner = member_with(fest.db, fest.group, "Petra Planerin", READ, WRITE, TEMPLATES)
    pages = (
        f"{ORG}/projects/{fest.project.id}",
        f"{ORG}/templates/{template.id}",
        f"{ORG}/templates/{template.id}/file",
        f"{ORG}/projects/{fest.project.id}/history",
    )
    enter(client, fest, planner)
    for path in pages:
        text = client.get(path, headers=HTMX if path.endswith("/history") else None).text
        assert "8,88" not in text and "8.88" not in text, path
    assert "getraenke" not in client.get(pages[0]).text
    assert client.get(f"{pages[0]}/drinks").status_code == 403
    # A project with deliveries stays when somebody without the right deletes it
    client.post(f"{ORG}/projects/{fest.project.id}/delete")
    fest.db.expire_all()
    assert fest.db.get(PlanningDrinkArticle, article.id) is not None


def test_articles_of_another_project(client: TestClient, fest: Festival) -> None:
    """The list comes over once; a project of another group is not found."""
    eight_articles(fest)
    later = make_project(fest.db, fest.group, "Nächstes Fest", event_starts_on=FEST)
    foreign_group = make_group(fest.db, "fremd", "Brassband Musterhausen")
    foreign = make_project(fest.db, foreign_group, "Fremdes Fest", event_starts_on=FEST)
    fest.db.commit()
    enter(client, fest, fest.manager)
    path = f"/projects/{later.id}/drinks"
    assert "Sommerfest (8)" in client.get(ORG + path).text
    post(client, f"{path}/copy", {"source": str(fest.project.id)})
    assert "8 Artikel übernommen." in client.get(ORG + path).text
    post(client, f"{path}/copy", {"source": str(fest.project.id)})
    assert "Alle Artikel gibt es hier schon." in client.get(ORG + path).text
    post(client, f"{path}/copy", {"source": str(foreign.id)}, 404)


def test_festival_through_the_api(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,
) -> None:
    """The same with JSON: figures, conflicts, the sheet and the events."""
    register = counted_register(fest)
    call = Caller(client, idp, fest.manager)
    base = f"/projects/{fest.project.id}/drinks"
    body = {
        "name": "Bier",
        "container": "crate",
        "portions": "20",
        "price": "3.50",
        "purchase_price": "18.90",
        "register_id": str(register.id),
    }
    [article] = call("POST", f"{base}/articles", 201, json=body)["articles"]
    path = f"/drink-articles/{article['id']}"
    [changed] = call("PUT", path, json=body | {"deposit": "3.10", "version": 1})["articles"]
    assert changed["deposit"] == "3.10" and changed["version"] == 2
    assert call("PUT", path, 409, json=body | {"version": 1})
    items = [{"article_id": article["id"], "quantity": 30}]
    came = {"delivered_on": "2026-05-01", "items": items}
    [delivery] = call("POST", f"{base}/deliveries", 201, json=came)["deliveries"]
    items[0]["quantity"] = 28
    [article] = call(
        "PUT",
        f"/drink-deliveries/{delivery['id']}",
        json={"delivered_on": "2026-05-01", "items": items, "version": 1},
    )["articles"]
    rest = {"article_id": article["id"], "returned": 1, "free": "4"}
    call("PUT", f"{base}/rest", 422, json={"articles": [rest]})
    now = call(
        "PUT",
        f"{base}/rest",
        json={"articles": [rest | {"version": article["version"]}]},
    )
    [row] = now["articles"]
    assert (row["delivered"], row["used"], row["sold"]) == (28, "540.00", "536.00")
    assert (row["expected"], row["cost"], row["problem"]) == ("1876.00", "510.30", None)
    assert now["total"]["difference"] == "-26.00" and now["comparisons"][0]["provisional"]
    assert call("GET", base) == now
    assert call("GET", f"{base}/sheet").content.startswith(b"%PDF")
    assert {each["event"] for each in call("GET", f"{base}/events")["items"]} >= {"rest_counted"}

    body["version"] = row["version"]
    call("PUT", path, 422, json=body | {"price": "-1"})
    call("PUT", path, 422, json=body | {"line_id": str(register.id)})
    unknown = [{"article_id": str(fest.project.id), "quantity": 1}]
    call("POST", f"{base}/deliveries", 404, json={"delivered_on": "2026-05-01", "items": unknown})
    later = make_project(fest.db, fest.group, "Nächstes Fest", event_starts_on=FEST)
    fest.db.commit()
    target = f"/projects/{later.id}/drinks"
    page = call("GET", f"{target}/sources", params={"per_page": 1})
    [source] = page["items"]
    assert page["total"] == 1
    assert call("GET", f"{target}/sources", params={"page": 2, "per_page": 1})["items"] == []
    assert source["articles"] == 1
    copied = call("POST", f"{target}/copy", 201, json={"project_id": source["project_id"]})
    assert copied["added"] == 1 and copied["drinks"]["articles"][0]["delivered"] == 0
    call("DELETE", f"/drink-deliveries/{delivery['id']}", 409, params={"version": 1})
    call("DELETE", f"/drink-deliveries/{delivery['id']}")
    assert call("DELETE", path)["articles"] == []

    reader = Caller(client, idp, member_with(fest.db, fest.group, "Lea Leserin", READ))
    reader("GET", base, 403)
    reader("GET", f"{base}/events", 403)


def test_templates_through_the_api(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,
) -> None:
    """Without the right a template shows no drinks, and saving it does not lose or change them."""
    add_article(fest, price=Decimal("8.88"))
    template = save_as_template(fest.db, fest.group, fest.project, "Festvorlage", {})
    rights = (READ, WRITE, TEMPLATES)
    planner = Caller(client, idp, member_with(fest.db, fest.group, "Petra Planerin", *rights))
    manager = Caller(client, idp, member_with(fest.db, fest.group, "Maria", *rights, CASH))
    path = f"/templates/{template.id}"

    seen = planner("GET", path)
    assert "8.88" not in str(seen) and "drinks" not in seen["document"]["extras"]
    full = manager("GET", path)["document"]
    assert full["extras"]["drinks"]["articles"][0]["price"] == "8.88"
    sent = seen["document"] | {"name": "Neuer Name"}
    sent["extras"] = {**sent["extras"], "drinks": {"articles": []}}
    planner("PUT", path, json={"document": sent, "version": seen["version"]})
    after = manager("GET", path)["document"]
    assert after["name"] == "Neuer Name" and after["extras"]["drinks"] == full["extras"]["drinks"]
    # Saving a project over it neither takes its own drinks along nor drops those stored
    other = make_project(fest.db, fest.group, "Ohne Getränke")
    fest.db.commit()
    body = {"name": "Neuer Name", "template_id": str(template.id), "roles": []}
    planner("POST", f"/projects/{other.id}/template", 201, json=body)
    assert manager("GET", path)["document"]["extras"]["drinks"] == full["extras"]["drinks"]
    manager("POST", f"/projects/{other.id}/template", 201, json=body)
    assert not manager("GET", path)["document"]["extras"].get("drinks")


def test_outdated_forms_of_drinks_can_be_saved_again(client: TestClient, fest: Festival) -> None:
    """The typed values stay with a way to the stored ones, saving again replaces those."""
    article = add_article(fest, "Bier")
    deliver(fest, {article.id: 3})
    delivery = fest.db.scalars(select(PlanningDrinkDelivery)).one()
    enter(client, fest, fest.manager)
    drink = {"name": "Radler", "container": "bottle", "portions": "5", "price": "4"}
    goods = {"article": [str(article.id)], "quantity": ["7"], "day": "2026-05-01"}
    for path, form in (
        (f"/drink-articles/{article.id}", drink),
        (f"/drink-deliveries/{delivery.id}", goods),
    ):
        old = hidden(client.get(f"{ORG}{path}/edit").text)
        post(client, path, form | {"version": old, "name": "Pils", "quantity": ["5"]})
        page = post(client, path, form | {"version": old}, 422)
        assert "Deine Eingaben stehen noch da" in page
        assert f'href="{ORG}{path}/edit"' in page
        post(client, path, form | {"version": hidden(page)})
    fest.db.expire_all()
    assert article.name == "Radler" and [each.quantity for each in delivery.items] == [7]
