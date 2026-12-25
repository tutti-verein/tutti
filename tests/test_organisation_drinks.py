# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the drinks of an event by consumption (#1005): what was used and should have been
taken in, the comparison with registers, kinds of income and areas, rules, conflicts, copies."""

import uuid
from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.cash_helpers import FEST, Festival, make_festival, member_with
from tests.drink_helpers import (
    ARTICLES,
    EXPECTED,
    FIRST_DAY,
    RESULTS,
    add_article,
    counted_register,
    deliver,
    eight_articles,
)
from tests.factories import make_group, make_project
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import ObjectEvent, PlanningDrinkArticle, PlanningDrinkDelivery
from tutti.modules.organisation import cash, drinks, shifts
from tutti.modules.organisation.access import CASH, READ
from tutti.modules.organisation.blueprint import Assignment, read_template
from tutti.modules.organisation.blueprint_doc import to_blueprint, to_document
from tutti.modules.organisation.drink_figures import DRINKS_KIND
from tutti.modules.organisation.drink_pdf import load_sheet, render_sheet
from tutti.modules.organisation.plan_templates import (
    copy_project,
    create_template,
    project_from_template,
    save_as_template,
)
from tutti.modules.organisation.service import PlanningError, delete_project


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


def rows_of(fest: Festival) -> list[tuple[str, Decimal | None, Decimal | None, str]]:
    """Shortens the comparisons of the festival.

    :param fest: The festival.
    :return: Name, expected, taken in and what is missing of each.
    """
    view = drinks.view_of(fest.db, fest.project)
    return [(row.label, row.expected, row.actual, row.missing) for row in view.comparisons]


def test_eight_articles_and_two_deliveries(fest: Festival) -> None:
    """Consumption, expected income, cost and the difference to the register."""
    eight_articles(fest, counted_register(fest))

    view = drinks.view_of(fest.db, fest.project)

    assert [(row.used, row.expected) for row in view.rows] == [
        (Decimal(used), Decimal(expected)) for used, expected in RESULTS
    ]
    assert [len(each.items) for each in view.deliveries] == [8, 4]
    assert (view.expected, view.unassigned) == (EXPECTED, 0)
    assert (view.cost, view.cost_complete, view.deposit) == (
        Decimal("572.60"),
        False,
        Decimal("161.50"),
    )
    assert view.total is not None and view.total.actual == Decimal("1850.00")
    assert (view.total.difference, view.total.percent) == (Decimal("-41.50"), Decimal("-2.2"))
    assert view.total.provisional


def test_register_that_sells_food_as_well(fest: Festival) -> None:
    """Only the line of the drinks counts, once the income is split."""
    register = fest.register("Theke", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    food, bar = register.lines
    deliver(fest, {add_article(fest, register=register, line=bar.id).id: 5})
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), None, "count")]
    fest.count(register)
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), None, "split")]
    cash.split_income(fest.db, register, {food.id: Decimal(210), bar.id: Decimal(290)}, "")
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), Decimal(290), "")]
    # An article of the whole register takes the line in, the same money never counts twice
    add_article(fest, "Wein", register)
    assert rows_of(fest) == [("Theke", Decimal(300), Decimal(500), "")]


def test_share_of_a_line_counts_only_while_it_adds_up(fest: Festival) -> None:
    """An older split says nothing once the count at the end changed or is gone."""
    register = fest.register("Theke", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    food, bar = register.lines
    fest.count(register)
    deliver(fest, {add_article(fest, register=register, line=bar.id).id: 5})
    cash.split_income(fest.db, register, {food.id: Decimal(210), bar.id: Decimal(290)}, "")
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), Decimal(290), "")]
    [final] = register.counts
    fest.count(register, pieces={5000: 9}, count_id=final.id)
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), None, "split")]
    cash.delete_count(fest.db, register, final.id)
    assert rows_of(fest) == [("Theke: Getränke", Decimal(300), None, "count")]


def test_line_that_goes_leaves_its_drinks_without_comparison(fest: Festival) -> None:
    """They do not slip to the whole register, whose income holds the food as well."""
    lines = [cash.LineValues(text) for text in ("Speisen", "Bier", "Wein")]
    register = fest.register("Theke", *lines)
    food, beer, wine = register.lines
    first = add_article(fest, "Bier", register, beer.id)
    deliver(fest, {first.id: 1, add_article(fest, "Wein", register, wine.id).id: 1})
    kept = [cash.LineValues(line.text, id=line.id) for line in (food, wine)]
    values = cash.RegisterValues("Theke", lines=kept)
    cash.update_register(fest.db, fest.group, register, values)
    fest.db.expire_all()
    assert rows_of(fest) == [("Theke: Wein", Decimal(60), None, "count")]
    assert drinks.view_of(fest.db, fest.project).unassigned == Decimal(60)
    assert (first.register_id, first.line_id, first.version) == (None, None, 2)


def test_delivery_goes_with_its_only_article(fest: Festival) -> None:
    """An empty delivery would keep the project from being deleted without the right."""
    first, second = add_article(fest, "Bier"), add_article(fest, "Wein")
    deliver(fest, {first.id: 1})
    deliver(fest, {first.id: 1, second.id: 2})
    drinks.delete_article(fest.db, first)
    [left] = drinks.deliveries_of(fest.db, fest.project)
    assert [item.article_id for item in left.items] == [second.id]


def test_area_with_two_registers(fest: Festival) -> None:
    """All registers of the area count together, also one an article names itself."""
    area = shifts.create_area(fest.db, fest.group, fest.project, shifts.AreaValues("Ausschank"))
    article = add_article(fest, area=area.id)
    deliver(fest, {article.id: 10})
    assert rows_of(fest) == [("Ausschank", Decimal(600), None, "register")]
    first = fest.register("Links", area_id=area.id)
    second = fest.register("Rechts", area_id=area.id)
    fest.count(first)
    assert rows_of(fest) == [("Ausschank", Decimal(600), None, "count")]
    fest.count(second, pieces={5000: 1})
    deliver(fest, {add_article(fest, "Wein", first).id: 1})
    assert rows_of(fest) == [("Ausschank", Decimal(660), Decimal(550), "")]
    # Without the register its articles are compared with nothing
    cash.delete_register(fest.db, fest.settings, first)
    fest.db.expire_all()
    view = drinks.view_of(fest.db, fest.project)
    assert view.unassigned == Decimal(60)


def test_figures_that_cannot_be_right(fest: Festival) -> None:
    """More returned than delivered and more given away than there was are named, not refused."""
    first, second = add_article(fest, "Bier"), add_article(fest, "Wein")
    deliver(fest, {first.id: 1, second.id: 1})
    rests = {
        first.id: drinks.RestValues(2, version=1),
        second.id: drinks.RestValues(free=Decimal(21), version=1),
    }
    assert drinks.save_rests(fest.db, fest.project, rests) == 2
    view = drinks.view_of(fest.db, fest.project)
    assert [row.problem for row in view.rows] == ["returned", "used"]


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"name": " "}, "name"),
        ({"name": "BIER"}, "name"),
        ({"portions": Decimal(0)}, "portions"),
        ({"portions": Decimal("1.234")}, "portions"),
        ({"portions": Decimal("NaN")}, "portions"),
        ({"price": Decimal(-1)}, "price"),
        ({"purchase_price": Decimal("1.234")}, "purchase_price"),
        ({"register_id": uuid.uuid4()}, "register_id"),
        ({"line_id": uuid.uuid4()}, "register_id"),
        ({"area_id": uuid.uuid4()}, "area_id"),
    ],
)
def test_article_rules(fest: Festival, values: dict, field: str) -> None:
    """A name once per project, at least one portion, real amounts, targets of the project."""
    add_article(fest, "Bier")
    entered = {"name": "Wein", "container": "crate", "portions": Decimal(20), "price": Decimal(3)}
    with pytest.raises(PlanningError) as error:
        drinks.create_article(fest.db, fest.project, drinks.ArticleValues(**{**entered, **values}))
    assert error.value.field == field


def test_targets_of_another_project_are_refused(fest: Festival) -> None:
    """Neither its register nor its area nor a line of another register."""
    first = fest.register("Eine")
    second = fest.register("Andere")
    fest.project = make_project(fest.db, fest.group, "Anderes Fest", event_starts_on=FEST)
    own = fest.register("Eigene")
    area = shifts.create_area(fest.db, fest.group, fest.project, shifts.AreaValues("Bar"))
    for register, line, place in (
        (first, None, None),
        (own, second.lines[0].id, None),
        (own, None, area.id),
    ):
        with pytest.raises(PlanningError):
            add_article(fest, register=register, line=line, area=place)


def test_changes_are_noted_and_old_versions_refused(fest: Festival) -> None:
    """Every change is in the history of the project; who saw an older version is told."""
    article = add_article(fest)
    deliver(fest, {article.id: 3})
    [delivery] = drinks.deliveries_of(fest.db, fest.project)
    price, register = Decimal("3.50"), fest.register("Theke")
    new = drinks.ArticleValues(
        "Bier", article.container, Decimal(20), price, register_id=register.id
    )
    drinks.update_article(fest.db, article, new, 1)
    drinks.update_delivery(fest.db, delivery, drinks.DeliveryValues(FEST, {article.id: 4}), 1)
    drinks.save_rests(fest.db, fest.project, {article.id: drinks.RestValues(1, version=2)})
    # Unchanged numbers do not count as a change, whatever version they come with
    same = {article.id: drinks.RestValues(1, version=1)}
    assert drinks.save_rests(fest.db, fest.project, same) == 0
    events = {
        event.event: event.data
        for event in fest.db.scalars(
            select(ObjectEvent).where(
                ObjectEvent.kind == DRINKS_KIND, ObjectEvent.object_id == fest.project.id
            )
        )
    }
    assert events["drink_changed"]["changes"] == {
        "price": ["3.00", "3.50"],
        "target": [None, "Theke"],
    }
    assert events["delivery_changed"]["changes"] == {
        "delivered_on": [FIRST_DAY.isoformat(), FEST.isoformat()],
        "items": ["3 × Bier", "4 × Bier"],
    }
    assert events["rest_counted"]["changes"] == {"returned": [0, 1]}

    for stale in (
        lambda: drinks.update_article(fest.db, article, new, 1),
        lambda: drinks.delete_article(fest.db, article, 1),
        lambda: drinks.delete_delivery(fest.db, delivery, 1),
        lambda: drinks.save_rests(
            fest.db, fest.project, {article.id: drinks.RestValues(2, version=1)}
        ),
    ):
        with pytest.raises(PlanningError) as error:
            stale()
        assert error.value.field == "version"
    drinks.delete_delivery(fest.db, delivery, 2)
    drinks.delete_article(fest.db, article, 3)
    fest.db.flush()
    assert not drinks.view_of(fest.db, fest.project).rows


def test_delivery_rules(fest: Festival) -> None:
    """At least one container, no wrong numbers, only articles of the project."""
    article = add_article(fest)
    for quantities, field in (({}, "items"), ({article.id: 0}, "items")):
        with pytest.raises(PlanningError) as error:
            deliver(fest, quantities)
        assert error.value.field == field
    with pytest.raises(PlanningError) as error:
        deliver(fest, {article.id: -1})
    assert error.value.field == f"quantity_{article.id}"
    with pytest.raises(LookupError):
        deliver(fest, {uuid.uuid4(): 1})


def test_deliveries_keep_a_project_from_readers_without_the_right(fest: Festival) -> None:
    """Without ``organisation.kasse`` a project with deliveries stays, a price list goes along."""
    article = add_article(fest)
    deliver(fest, {article.id: 1})
    with pytest.raises(PermissionError):
        delete_project(fest.db, fest.project, file_store(fest.settings))
    drinks.delete_delivery(fest.db, drinks.deliveries_of(fest.db, fest.project)[0])
    delete_project(fest.db, fest.project, file_store(fest.settings))
    fest.db.flush()
    assert fest.db.scalar(select(PlanningDrinkArticle)) is None


def prices(fest: Festival, project_id: uuid.UUID) -> list[tuple[str, Decimal, Decimal | None]]:
    """Reads names and prices of the articles of a project without any quantity.

    :param fest: The festival.
    :param project_id: The project.
    :return: Name, price and purchase price in their order.
    """
    found = fest.db.scalars(
        select(PlanningDrinkArticle)
        .where(PlanningDrinkArticle.project_id == project_id)
        .order_by(PlanningDrinkArticle.position)
    ).all()
    for each in found:
        assert (each.returned, each.leftover, each.free, each.broken) == (0, 0, 0, 0)
        assert each.register_id is None and each.line_id is None
    return [(each.name, each.price, each.purchase_price) for each in found]


def test_copies_take_articles_and_prices_without_quantities(fest: Festival) -> None:
    """The copy of a project, a template with its new project and a list taken over later."""
    area = shifts.create_area(fest.db, fest.group, fest.project, shifts.AreaValues("Ausschank"))
    eight_articles(fest, counted_register(fest))
    add_article(fest, "Wasser", area=area.id)
    wanted = [
        *((row[0], Decimal(row[3]), Decimal(row[4]) if row[4] else None) for row in ARTICLES),
        ("Wasser", Decimal(3), None),
    ]
    day = date(2027, 5, 1)

    copy = copy_project(fest.db, fest.group, fest.project, "Nächstes Fest", day)
    template = save_as_template(fest.db, fest.group, fest.project, "Fest", {})
    planned = project_from_template(
        fest.db, fest.group, template, "Übernächstes", day, Assignment()
    )
    later = make_project(fest.db, fest.group, "Noch eins", event_starts_on=day)
    fest.db.flush()
    names = [name for _id, name, _count in drinks.source_projects(fest.db, later)]
    assert set(names) == {"Nächstes Fest", "Übernächstes", "Sommerfest"}
    assert drinks.copy_articles(fest.db, later, fest.project) == 9
    assert drinks.copy_articles(fest.db, later, fest.project) == 0

    for project in (copy, planned, later):
        assert prices(fest, project.id) == wanted
        assert not drinks.deliveries_of(fest.db, project)
    [target] = [a.area_id for a in drinks.articles_of(fest.db, copy) if a.name == "Wasser"]
    assert target in {each.id for each in shifts.areas(fest.db, copy)}


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"container": "Karton"},
        {"portions": "0"},
        {"portions": 20},
        {"price": None},
        {"price": "NaN"},
        {"deposit": "-1.00"},
        {"area": 5},
    ],
)
def test_broken_drinks_of_a_template_are_refused(fest: Festival, change: dict) -> None:
    """A file or the API may send anything; every value is checked like in the form."""
    add_article(fest)
    template = save_as_template(fest.db, fest.group, fest.project, "Fest", {})
    document = to_document(read_template(fest.db, template))
    document.extras["drinks"]["articles"][0] |= change
    with pytest.raises(PlanningError):
        create_template(fest.db, fest.group, to_blueprint(document))


def test_sheet_names_figures_and_difference(fest: Festival) -> None:
    """The PDF holds articles, deliveries and the comparison."""
    register = counted_register(fest)
    eight_articles(fest, register)
    pdf = render_sheet(load_sheet(fest.db, fest.group, fest.settings, fest.project))
    with pymupdf.open(stream=pdf) as document:
        text = " ".join("".join(page.get_text() for page in document).split())
    for part in ("Bier vom Fass", "1.891,50", "1.850,00", "-41,50", "-2,2 %", "Kasse Getränke"):
        assert part in text.replace("−", "-").replace("\u00a0", " "), part


def test_other_groups_find_nothing(fest: Festival, db_session: Session, settings: Settings) -> None:
    """Loading by group is the only way in; the right is asked for by every route."""
    article = add_article(fest)
    deliver(fest, {article.id: 1})
    foreign = make_group(db_session, "fremd", "Brassband Musterhausen")
    with pytest.raises(LookupError):
        drinks.article_in_group(db_session, foreign, article.id)
    delivery = db_session.scalars(select(PlanningDrinkDelivery)).one()
    with pytest.raises(LookupError):
        drinks.delivery_in_group(db_session, foreign, delivery.id)
    reader = member_with(db_session, fest.group, "Lea Leserin", READ)
    assert not fest.context(reader).can(CASH) and fest.context(fest.manager).can(CASH)
