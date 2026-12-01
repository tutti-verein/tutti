# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fields of the module "Inventar" whose input suggests values used before (#226, #201).

Maker, model, storage location and shop come from the items of the group itself, the extra fields
of the areas (``types.ItemField`` with ``suggest``) from the same rows' ``details``, companies from
the maintenance records of the group (#212). Items other groups share stay out: the suggestions
are what this group typed. Sizes (#211) offer the sizes its categories list before those typed.
"""

from collections.abc import Callable

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.loans.service import recipient_suggestions
from tutti.models import InventoryCategory, InventoryItem, InventoryMaintenance
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.sizes import SIZE_KEY, natural_key
from tutti.modules.inventar.types import ITEM_TYPES
from tutti.suggest.fields import SuggestField, Suggestion, distinct_values


def _values(
    column: ColumnElement[str | None],
) -> Callable[[Session, GroupContext, str, int], list[Suggestion]]:
    """Builds the query for a text column or a text inside ``details``.

    :param column: Column of ``InventoryItem`` or a text taken from ``details``.
    :return: Query for ``SuggestField``.
    """

    def query(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
        """Finds the values of the column among the items of the group.

        :param db: Database session.
        :param ctx: Group context of the request.
        :param text: Text typed so far.
        :param limit: Most suggestions.
        :return: The suggestions.
        """
        return distinct_values(
            db,
            column,  # type: ignore[arg-type]
            [InventoryItem.group_id == ctx.group.id],
            text,
            limit,
        )

    return query


def _loan_recipients(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds members of the group and earlier recipients of loans, for the form to issue (#209).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    return recipient_suggestions(db, ctx.group, text, limit)


def _providers(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds companies of earlier maintenance records of the group (#212).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    return distinct_values(
        db,
        InventoryMaintenance.provider,
        [InventoryMaintenance.group_id == ctx.group.id],
        text,
        limit,
    )


def _sizes(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds sizes: those the categories of the group list, then those typed on its items (#211).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions; listed sizes count as unused unless items have them.
    """
    used = _values(InventoryItem.details[SIZE_KEY].astext)(db, ctx, text, limit)
    counts = {suggestion.value.lower(): suggestion for suggestion in used}
    needle = text.strip().lower()
    listed: list[str] = []
    for options in db.scalars(
        select(InventoryCategory.size_options).where(InventoryCategory.group_id == ctx.group.id)
    ):
        for option in options or []:
            if needle in option.lower() and option.lower() not in {v.lower() for v in listed}:
                listed.append(option)
    listed.sort(key=natural_key)
    found = [counts.pop(option.lower(), Suggestion(option, 0)) for option in listed]
    return [*found, *counts.values()][:limit]


# Extra fields with suggestions, each key once even when several areas have it
_DETAIL_FIELDS = {
    field.key: field.label
    for item_type in ITEM_TYPES
    for field in item_type.fields
    if field.suggest
}

FIELDS = (
    SuggestField("inventar.manufacturer", "Hersteller", WRITE, _values(InventoryItem.manufacturer)),
    SuggestField("inventar.model", "Modell", WRITE, _values(InventoryItem.model)),
    SuggestField("inventar.location", "Standort", WRITE, _values(InventoryItem.location)),
    SuggestField("inventar.purchase_shop", "Shop", WRITE, _values(InventoryItem.purchase_shop)),
    *(
        SuggestField(
            f"inventar.{key}",
            label,
            WRITE,
            _sizes if key == SIZE_KEY else _values(InventoryItem.details[key].astext),
        )
        for key, label in _DETAIL_FIELDS.items()
    ),
    SuggestField("inventar.loan_recipient", "Empfänger", ISSUE, _loan_recipients),
    SuggestField("inventar.maintenance_provider", "Firma", WRITE, _providers),
)
