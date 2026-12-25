# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the drinks of an event by consumption (#1005).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/projects/{project_id}/drinks`` reads articles, deliveries, figures and the comparison
  with the cash registers,
- ``POST …/projects/{project_id}/drinks/articles`` and ``PUT|DELETE …/drink-articles/{id}``
  maintain the articles,
- ``GET …/projects/{project_id}/drinks/sources`` and ``POST …/projects/{project_id}/drinks/copy``
  take them over from another project,
- ``POST …/projects/{project_id}/drinks/deliveries`` and ``PUT|DELETE …/drink-deliveries/{id}``
  record deliveries,
- ``PUT …/projects/{project_id}/drinks/rest`` records what went back, stayed over, was given away
  or broke,
- ``GET …/projects/{project_id}/drinks/sheet`` sends the PDF.

Everything needs ``organisation.kasse``: it is about money of the club. Every changing answer is
the whole settlement. Articles and deliveries count their changes in ``version``; a change made on
an older one answers 409. The same services as the pages (``drinks.py``).
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.api.answers import PDF, file_answer
from tutti.api.models import RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SEEN_VERSION, SeenNumber
from tutti.db import DbSession
from tutti.history.api import add_event_routes
from tutti.models import (
    DrinkContainer,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningProject,
)
from tutti.modules.organisation import drinks
from tutti.modules.organisation.access import ApiOrganisationCashSetupAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.drink_copies import MAX_ARTICLES, MAX_NAME, MAX_PORTIONS, MAX_REST
from tutti.modules.organisation.drink_figures import DRINKS_KIND, Comparison
from tutti.modules.organisation.drink_pdf import load_sheet, render_sheet
from tutti.modules.organisation.service import PlanningError, project_in_group
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

Euros = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
Containers = Annotated[int, Field(ge=0, le=drinks.MAX_CONTAINERS)]
Portions = Annotated[Decimal, Field(ge=0, le=MAX_REST, decimal_places=2)]
SeenVersion = Annotated[
    SeenNumber | None, Query(description="Version the caller saw, 409 if older")
]


# --- What the API answers -----------------------------------------------------------------------


class DrinkArticleOut(ResponseModel):
    """A drink sold at an event with its figures."""

    id: uuid.UUID
    name: str
    container: DrinkContainer = Field(description="`keg`, `crate` or `bottle`")
    portions: Decimal = Field(description="Portions one container gives")
    price: Decimal = Field(description="Price of a portion for the guests")
    purchase_price: Decimal | None = Field(description="Price of a container without deposit")
    deposit: Decimal | None = Field(description="Deposit of a container")
    register_id: uuid.UUID | None = Field(description="Cash register it is compared with")
    line_id: uuid.UUID | None = Field(description="Only this kind of income of the register")
    area_id: uuid.UUID | None = Field(description="Area of the shift plan instead of a register")
    delivered: int = Field(description="Containers of all deliveries")
    returned: int = Field(description="Full containers that went back")
    leftover: Decimal = Field(description="Portions left in opened containers")
    free: Decimal = Field(description="Portions given away")
    broken: Decimal = Field(description="Portions broken or spilled")
    used: Decimal = Field(description="Portions used: delivered less returned and left over")
    sold: Decimal = Field(description="`used` without `free` and `broken`")
    expected: Decimal = Field(description="What `sold` should have brought")
    cost: Decimal | None = Field(
        description="Containers not returned at their purchase price, `null` without one"
    )
    deposit_open: Decimal = Field(description="Deposit that comes back with the empties")
    problem: Literal["returned", "used"] | None = Field(
        description="Figures that cannot be right: more returned than delivered, or more left, "
        "given away and broken than there was"
    )
    version: int = Field(description="Counts the changes, sent back with the next one")


class DrinkQuantityOut(ResponseModel):
    """How much of an article came with a delivery."""

    article_id: uuid.UUID
    quantity: int = Field(description="Containers")


class DrinkDeliveryOut(ResponseModel):
    """A delivery of drinks."""

    id: uuid.UUID
    delivered_on: date
    note: str | None = Field(description="Supplier or number of the delivery note")
    items: list[DrinkQuantityOut]
    version: int = Field(description="Counts the changes, sent back with the next one")


class DrinkComparisonOut(ResponseModel):
    """What articles should have brought beside what was taken in."""

    key: str = Field(
        description="`register:<id>`, `line:<id>` (a kind of income of a register), `area:<id>` "
        "or `total`"
    )
    label: str
    expected: Decimal
    actual: Decimal | None = Field(description="Income of the registers, `null` while not known")
    difference: Decimal | None = Field(description="`actual` less `expected`; negative is missing")
    percent: Decimal | None = Field(description="The difference in percent of `expected`")
    missing: Literal["count", "split", "register"] | None = Field(
        description="Why `actual` is not known: the money is not counted, the income not split, or "
        "no register belongs to the area"
    )
    provisional: bool = Field(description="Whether a register is still open")


class DrinksOut(ResponseModel):
    """The drinks of an event: articles, deliveries and result."""

    project_id: uuid.UUID
    articles: list[DrinkArticleOut]
    deliveries: list[DrinkDeliveryOut] = Field(description="The oldest first")
    expected: Decimal = Field(description="What all articles should have brought")
    cost: Decimal | None = Field(
        description="Cost of goods without deposit, `null` when no article has a purchase price"
    )
    cost_complete: bool = Field(description="Whether every article has a purchase price")
    deposit: Decimal = Field(description="Deposit that comes back with the empties")
    unassigned: Decimal = Field(
        description="What articles without a register or area should have brought"
    )
    comparisons: list[DrinkComparisonOut] = Field(description="By register, kind of income or area")
    total: DrinkComparisonOut | None = Field(
        description="All comparisons together, `null` without any"
    )


class DrinkSourceOut(ResponseModel):
    """Another project whose articles can be taken over."""

    project_id: uuid.UUID
    name: str
    articles: int = Field(description="How many articles it has")


class DrinkSourcePage(PageOut[DrinkSourceOut]):
    """One page of the projects drinks can be taken over from (#1275)."""


class DrinksCopiedOut(ResponseModel):
    """The drinks after articles were taken over."""

    added: int = Field(description="Articles added, without those of a name already there")
    drinks: DrinksOut


# --- What the API takes -------------------------------------------------------------------------


class DrinkArticleInput(RequestModel):
    """An article to add."""

    name: str = Field(max_length=MAX_NAME, description="Unique within the project")
    container: DrinkContainer
    portions: Decimal = Field(gt=0, le=MAX_PORTIONS, decimal_places=2)
    price: Euros
    purchase_price: Euros | None = None
    deposit: Euros | None = None
    register_id: uuid.UUID | None = Field(None, description="A register of the project")
    line_id: uuid.UUID | None = Field(None, description="A kind of income of `register_id`")
    area_id: uuid.UUID | None = Field(None, description="Instead of `register_id`")


class DrinkArticleUpdate(DrinkArticleInput):
    """The whole article as it shall be; its quantities stay."""

    version: SeenNumber = Field(description=SEEN_VERSION)


class DrinkQuantityInput(RequestModel):
    """How much of an article came."""

    article_id: uuid.UUID
    quantity: Containers


class DrinkDeliveryInput(RequestModel):
    """A delivery to record."""

    delivered_on: date
    note: str = Field("", max_length=drinks.MAX_NOTE)
    items: list[DrinkQuantityInput] = Field(min_length=1, max_length=MAX_ARTICLES)


class DrinkDeliveryUpdate(DrinkDeliveryInput):
    """The whole delivery as it shall be; an article left out did not come with it."""

    version: SeenNumber = Field(description=SEEN_VERSION)


class DrinkRestInput(RequestModel):
    """What was left of an article."""

    article_id: uuid.UUID
    returned: Containers = Field(0, description="Full containers that went back")
    leftover: Portions = Field(Decimal(0), description="Portions left in opened containers")
    free: Portions = Field(Decimal(0), description="Portions given away")
    broken: Portions = Field(Decimal(0), description="Portions broken or spilled")
    version: SeenNumber = Field(description=SEEN_VERSION)


class DrinksRestInput(RequestModel):
    """What was left at the end; articles left out keep their numbers."""

    articles: list[DrinkRestInput] = Field(min_length=1, max_length=MAX_ARTICLES)


class DrinksCopyInput(RequestModel):
    """The project whose articles are taken over."""

    project_id: uuid.UUID


# --- Loading and converting ---------------------------------------------------------------------


def _not_found() -> HTTPException:
    """Answers a row of another group like one that does not exist.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


def get_article(
    drink_article_id: uuid.UUID, ctx: ApiOrganisationCashSetupAccess, db: DbSession
) -> PlanningDrinkArticle:
    """Loads the article of the path.

    :param drink_article_id: Id from the path.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :return: The article.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return drinks.article_in_group(db, ctx.group, drink_article_id)
    except LookupError:
        raise _not_found() from None


def get_delivery(
    drink_delivery_id: uuid.UUID, ctx: ApiOrganisationCashSetupAccess, db: DbSession
) -> PlanningDrinkDelivery:
    """Loads the delivery of the path.

    :param drink_delivery_id: Id from the path.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :return: The delivery.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return drinks.delivery_in_group(db, ctx.group, drink_delivery_id)
    except LookupError:
        raise _not_found() from None


ArticleByPath = Annotated[PlanningDrinkArticle, Depends(get_article)]
DeliveryByPath = Annotated[PlanningDrinkDelivery, Depends(get_delivery)]


def _comparison_out(row: Comparison) -> DrinkComparisonOut:
    """Converts a comparison.

    :param row: The comparison.
    :return: The answer.
    """
    return DrinkComparisonOut(
        key=row.key,
        label=row.label,
        expected=row.expected,
        actual=row.actual,
        difference=row.difference,
        percent=row.percent,
        missing=row.missing or None,  # type: ignore[arg-type]
        provisional=row.provisional,
    )


def drinks_out(db: DbSession, project: PlanningProject) -> DrinksOut:
    """Converts the drinks of a project.

    :param db: Database session.
    :param project: The project.
    :return: The answer.
    """
    view = drinks.view_of(db, project)
    return DrinksOut(
        project_id=project.id,
        articles=[
            DrinkArticleOut(
                id=row.article.id,
                name=row.article.name,
                container=row.article.container,
                portions=row.article.portions,
                price=row.article.price,
                purchase_price=row.article.purchase_price,
                deposit=row.article.deposit,
                register_id=row.article.register_id,
                line_id=row.article.line_id,
                area_id=row.article.area_id,
                delivered=row.delivered,
                returned=row.article.returned,
                leftover=row.article.leftover,
                free=row.article.free,
                broken=row.article.broken,
                used=row.used,
                sold=row.sold,
                expected=row.expected,
                cost=row.cost,
                deposit_open=row.deposit,
                problem=row.problem or None,  # type: ignore[arg-type]
                version=row.article.version,
            )
            for row in view.rows
        ],
        deliveries=[
            DrinkDeliveryOut(
                id=delivery.id,
                delivered_on=delivery.delivered_on,
                note=delivery.note,
                items=[
                    DrinkQuantityOut(article_id=item.article_id, quantity=item.quantity)
                    for item in delivery.items
                ],
                version=delivery.version,
            )
            for delivery in view.deliveries
        ],
        expected=view.expected,
        cost=view.cost,
        cost_complete=view.cost_complete,
        deposit=view.deposit,
        unassigned=view.unassigned,
        comparisons=[_comparison_out(row) for row in view.comparisons],
        total=_comparison_out(view.total) if view.total is not None else None,
    )


def _article_values(body: DrinkArticleInput) -> drinks.ArticleValues:
    """Reads an article of a request.

    :param body: As sent.
    :return: As the service takes it.
    """
    return drinks.ArticleValues(
        name=body.name,
        container=body.container,
        portions=body.portions,
        price=body.price,
        purchase_price=body.purchase_price,
        deposit=body.deposit,
        register_id=body.register_id,
        line_id=body.line_id,
        area_id=body.area_id,
    )


def _delivery_values(body: DrinkDeliveryInput) -> drinks.DeliveryValues:
    """Reads a delivery of a request.

    :param body: As sent.
    :return: As the service takes it; an article named twice counts with its last number.
    """
    return drinks.DeliveryValues(
        delivered_on=body.delivered_on,
        quantities={each.article_id: each.quantity for each in body.items},
        note=body.note,
    )


def _quantity_names(body: DrinkDeliveryInput) -> dict[str, str]:
    """Names the quantities of a delivery as the request does.

    :param body: As sent.
    :return: Path into ``items`` by the name of the service, for one named twice the last.
    """
    return {
        f"quantity_{each.article_id}": f"items.{place}.quantity"
        for place, each in enumerate(body.items)
    }


def _change[Result](
    db: DbSession, change: Callable[[], Result], names: Mapping[str, str] | None = None
) -> Result:
    """Runs a change and commits it.

    :param db: Database session.
    :param change: The change.
    :param names: Fields of the request by their name in the service, where the two differ.
    :return: What it gives.
    :raises HTTPException: 422 for a value that breaks a rule, 409 when somebody changed the
        drinks meanwhile, 404 when an article or the thing itself is gone.
    """
    try:
        result = change()
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, names or {}) from None
    except LookupError:
        db.rollback()
        raise _not_found() from None
    db.commit()
    return result


def _changed(
    db: DbSession,
    row: PlanningDrinkArticle | PlanningDrinkDelivery,
    change: Callable[[], object],
    names: Mapping[str, str] | None = None,
) -> DrinksOut:
    """Changes an article or a delivery and answers with the settlement.

    :param db: Database session.
    :param row: The article or delivery.
    :param change: The change.
    :param names: Fields of the request by their name in the service, where the two differ.
    :return: The drinks of its project.
    """
    project_id = row.project_id
    _change(db, change, names)
    return drinks_out(db, db.get_one(PlanningProject, project_id))


# --- Reading ------------------------------------------------------------------------------------


@router.get("/projects/{project_id}/drinks")
def get_drinks_api(
    ctx: ApiOrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> DrinksOut:
    """Reads the drinks of a project with consumption, expected income and comparison.

    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The drinks, empty lists when it has none.
    """
    del ctx  # checked by the dependency
    return drinks_out(db, project)


@router.get(
    "/projects/{project_id}/drinks/sheet", response_class=Response, responses=file_answer(PDF)
)
def get_drinks_sheet_api(
    request: Request, ctx: ApiOrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Sends the settlement of the drinks as PDF.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The PDF.
    """
    enforce(request, "shifts", str(ctx.user.id))
    pdf = render_sheet(load_sheet(db, ctx.group, request.app.state.settings, project))
    return Response(
        pdf, media_type="application/pdf", headers={"Cache-Control": "private, no-store"}
    )


# --- Articles -----------------------------------------------------------------------------------


@router.post("/projects/{project_id}/drinks/articles", status_code=status.HTTP_201_CREATED)
def create_drink_article_api(
    body: DrinkArticleInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
) -> DrinksOut:
    """Adds an article to a project.

    :param body: The article.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The drinks, the new article is the last one.
    """
    del ctx  # checked by the dependency
    _change(db, lambda: drinks.create_article(db, project, _article_values(body)))
    return drinks_out(db, project)


@router.put("/drink-articles/{drink_article_id}")
def update_drink_article_api(
    body: DrinkArticleUpdate, db: DbSession, article: ArticleByPath
) -> DrinksOut:
    """Changes name, container, prices and register of an article; its quantities stay.

    :param body: The whole article as it shall be.
    :param db: Database session.
    :param article: Article of the path.
    :return: The drinks of the project.
    """
    return _changed(
        db,
        article,
        lambda: drinks.update_article(db, article, _article_values(body), body.version),
    )


@router.delete("/drink-articles/{drink_article_id}")
def delete_drink_article_api(
    db: DbSession, article: ArticleByPath, version: SeenVersion = None
) -> DrinksOut:
    """Deletes an article with all its quantities.

    :param db: Database session.
    :param article: Article of the path.
    :param version: Version the caller saw, 409 if older.
    :return: The drinks of the project.
    """
    return _changed(db, article, lambda: drinks.delete_article(db, article, version))


@router.get("/projects/{project_id}/drinks/sources")
def list_drink_sources_api(
    ctx: ApiOrganisationCashSetupAccess, db: DbSession, project: ProjectByPath, paging: Paging
) -> DrinkSourcePage:
    """Lists the other projects of the group that have articles, the latest first.

    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param paging: Wanted page.
    :return: The page, by the day of the event descending.
    """
    del ctx  # checked by the dependency
    rows = drinks.source_projects(db, project, offset=paging.offset, limit=paging.per_page)
    return DrinkSourcePage(
        **paging.of(
            rows,
            drinks.source_project_count(db, project),
            lambda row: DrinkSourceOut(project_id=row[0], name=row[1], articles=row[2]),
        )
    )


@router.post("/projects/{project_id}/drinks/copy", status_code=status.HTTP_201_CREATED)
def copy_drink_articles_api(
    body: DrinksCopyInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
) -> DrinksCopiedOut:
    """Takes articles and prices over from another project, without quantities.

    :param body: The other project.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: How many were added, and the drinks.
    :raises HTTPException: 404 for a project of another group.
    """
    added = _change(
        db,
        lambda: drinks.copy_articles(db, project, project_in_group(db, ctx.group, body.project_id)),
    )
    return DrinksCopiedOut(added=added, drinks=drinks_out(db, project))


# --- Quantities ---------------------------------------------------------------------------------


@router.post("/projects/{project_id}/drinks/deliveries", status_code=status.HTTP_201_CREATED)
def create_drink_delivery_api(
    body: DrinkDeliveryInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
) -> DrinksOut:
    """Records a delivery.

    :param body: The delivery.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The drinks.
    :raises HTTPException: 404 for an article the project does not have.
    """
    del ctx  # checked by the dependency
    _change(
        db,
        lambda: drinks.create_delivery(db, project, _delivery_values(body)),
        _quantity_names(body),
    )
    return drinks_out(db, project)


@router.put("/drink-deliveries/{drink_delivery_id}")
def update_drink_delivery_api(
    body: DrinkDeliveryUpdate, db: DbSession, delivery: DeliveryByPath
) -> DrinksOut:
    """Corrects a delivery.

    :param body: The whole delivery as it shall be.
    :param db: Database session.
    :param delivery: Delivery of the path.
    :return: The drinks of the project.
    """
    return _changed(
        db,
        delivery,
        lambda: drinks.update_delivery(db, delivery, _delivery_values(body), body.version),
        _quantity_names(body),
    )


@router.delete("/drink-deliveries/{drink_delivery_id}")
def delete_drink_delivery_api(
    db: DbSession, delivery: DeliveryByPath, version: SeenVersion = None
) -> DrinksOut:
    """Deletes a delivery.

    :param db: Database session.
    :param delivery: Delivery of the path.
    :param version: Version the caller saw, 409 if older.
    :return: The drinks of the project.
    """
    return _changed(db, delivery, lambda: drinks.delete_delivery(db, delivery, version))


@router.put("/projects/{project_id}/drinks/rest")
def save_drinks_rest_api(
    body: DrinksRestInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
) -> DrinksOut:
    """Records what went back full, stayed over, was given away or broke.

    :param body: Numbers by article.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The drinks.
    :raises HTTPException: 404 for an article the project does not have, 409 when somebody
        changed one of them meanwhile.
    """
    del ctx  # checked by the dependency
    rests = {
        each.article_id: drinks.RestValues(
            each.returned, each.leftover, each.free, each.broken, each.version
        )
        for each in body.articles
    }
    names = {
        f"{name}_{each.article_id}": f"articles.{place}.{name}"
        for place, each in enumerate(body.articles)
        for name in ("returned", "leftover", "free", "broken")
    }
    _change(db, lambda: drinks.save_rests(db, project, rests), names)
    return drinks_out(db, project)


add_event_routes(
    router,
    path="/projects/{project_id}/drinks",
    kind_key=DRINKS_KIND,
    loader=ProjectByPath,
    name="drinks",
    label="the drinks of a project",
)
