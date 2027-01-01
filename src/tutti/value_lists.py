# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists of values a group maintains: makers, models, locations and shops (#490), and the
circles of the card index of helpers (#542).

The fields manufacturer, model and location of inventory items and the shop of inventory items
and score sets are chosen from lists, not typed. Each list is one row of ``value_lists`` (model
``ValueList``): the makers per area, the models per area and maker, the locations and the shops
of the whole group. The shop list is one list for the group that every module uses, which is why
this module lives in the core and knows nothing of the modules.

The lists are closed. ``check_choice`` refuses a value outside the list, except the value the
object already had (old values stay until someone changes them). Imports of old data never
refuse: they pass ``extend=True``, which adds the value to the list instead. Values are stored
trimmed with inner whitespace collapsed, each once whatever the case; a listed value is always
spelled as the list spells it.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import ValueList

# Longest value, the same as the columns of the items (manufacturer, model, location, shop)
MAX_LENGTH = 200
# Longest scope of a list: area key, slash and maker (``MAX_LENGTH`` characters) with some room;
# an import skips a longer one instead of cutting it
MAX_SCOPE_LENGTH = 300
# Most values of one list; more is a typing accident, an import skips the rest
MAX_VALUES = 200

# Checks a shop against the list, as ``shop_checker`` builds it
ShopCheck = Callable[[str | None], str | None]

MANUFACTURER = "manufacturer"
MODEL = "model"
LOCATION = "location"
SHOP = "shop"
CIRCLE = "circle"


@dataclass(frozen=True)
class ValueKind:
    """One kind of list.

    :param key: Key stored in ``value_lists.kind`` and used in the API.
    :param label: German name of the value, marked with ``N_``; messages show ``_(label)``.
    :param plural: German name of the values, marked the same way.
    :param scoped: Whether the kind has several lists told apart by a scope (makers per area,
        models per area and maker); otherwise it has one list per group.
    """

    key: str
    label: str
    plural: str
    scoped: bool


KINDS: dict[str, ValueKind] = {
    kind.key: kind
    for kind in (
        ValueKind(MANUFACTURER, N_("Hersteller"), N_("Hersteller"), True),
        ValueKind(MODEL, N_("Modell"), N_("Modelle"), True),
        ValueKind(LOCATION, N_("Standort"), N_("Standorte"), False),
        ValueKind(SHOP, N_("Shop"), N_("Shops"), False),
        # Circles of the card index of helpers of the organisation (#542): "Aktiv", "Passiv", …
        ValueKind(CIRCLE, N_("Kreis"), N_("Kreise"), False),
    )
}


class ValueListError(ValueError):
    """A value or list the lists cannot take, with a German message.

    :param message: German message.
    :param field: Name of the form or API field the message belongs to, ``None`` for none.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def model_scope(area: str, manufacturer: str) -> str:
    """Builds the scope of the models of one maker in one area.

    :param area: Key of the area.
    :param manufacturer: Name of the maker; the case does not matter.
    :return: ``<area>/<maker in lower case>``.
    """
    return f"{area}/{' '.join(manufacturer.split()).casefold()}"


def find_value(values: Iterable[str], text: str) -> str | None:
    """Finds a value in a list, whatever the case and spacing.

    :param values: The values of the list.
    :param text: The value looked for.
    :return: The value as the list spells it, ``None`` when it is not listed.
    """
    wanted = " ".join(text.split()).casefold()
    return next((value for value in values if value.casefold() == wanted), None)


def clean_values(kind: ValueKind, values: Iterable[str], field: str | None = None) -> list[str]:
    """Checks a list as entered: trimmed, each value once, not too long, not too many.

    :param kind: Kind of the list, for messages.
    :param values: Values in the wanted order.
    :param field: Name of the field for errors.
    :return: The values with inner whitespace collapsed, without empty or repeated ones (the
        first spelling wins).
    :raises ValueListError: for a value over ``MAX_LENGTH`` characters or more than
        ``MAX_VALUES`` values.
    """
    found: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = " ".join(raw.split())
        if not value or value.casefold() in seen:
            continue
        if len(value) > MAX_LENGTH:
            raise ValueListError(
                _("{label} „{value}“ ist länger als {max} Zeichen.").format(
                    label=_(kind.label), value=value[:30], max=MAX_LENGTH
                ),
                field,
            )
        seen.add(value.casefold())
        found.append(value)
    if len(found) > MAX_VALUES:
        raise ValueListError(
            _("Eine Liste kann höchstens {max} {plural} haben.").format(
                max=MAX_VALUES, plural=_(kind.plural)
            ),
            field,
        )
    return found


def _kind(key: str) -> ValueKind:
    """Finds a kind by its key.

    :param key: Key of the kind.
    :return: The kind.
    :raises LookupError: for an unknown key (the routes answer 404).
    """
    found = KINDS.get(key)
    if found is None:
        raise LookupError(key)
    return found


def read_list(db: Session, group_id: UUID, kind: str, scope: str = "") -> list[str]:
    """Reads one list.

    :param db: Database session.
    :param group_id: Id of the group.
    :param kind: Key of the kind.
    :param scope: Scope of the list, empty for a list of the whole group.
    :return: The values in their order; empty when there is no list.
    """
    values = db.scalar(
        select(ValueList.values).where(
            ValueList.group_id == group_id, ValueList.kind == kind, ValueList.scope == scope
        )
    )
    return [value for value in values or [] if isinstance(value, str)]


def read_scopes(db: Session, group_id: UUID, kind: str) -> dict[str, list[str]]:
    """Reads every list of one kind of a group.

    :param db: Database session.
    :param group_id: Id of the group.
    :param kind: Key of the kind.
    :return: The values by scope; only scopes that have a list.
    """
    rows = db.execute(
        select(ValueList.scope, ValueList.values).where(
            ValueList.group_id == group_id, ValueList.kind == kind
        )
    )
    return {scope: [v for v in values or [] if isinstance(v, str)] for scope, values in rows}


def _locked_row(db: Session, group_id: UUID, kind: str, scope: str) -> ValueList:
    """Loads the row of a list with a lock, creating it when it does not exist.

    :param db: Database session.
    :param group_id: Id of the group.
    :param kind: Key of the kind.
    :param scope: Scope of the list.
    :return: The locked row; a new one has an empty list.
    """
    query = (
        select(ValueList)
        .where(ValueList.group_id == group_id, ValueList.kind == kind, ValueList.scope == scope)
        .with_for_update()
    )
    row = db.scalar(query)
    if row is None:
        # Two requests creating the same list at once: the loser inserts nothing and reads the row
        db.execute(
            insert(ValueList)
            .values(group_id=group_id, kind=kind, scope=scope, values=[])
            .on_conflict_do_nothing(index_elements=["group_id", "kind", "scope"])
        )
        row = db.scalars(query.execution_options(populate_existing=True)).one()
    return row


def set_list(
    db: Session,
    group_id: UUID,
    kind: str,
    scope: str,
    values: Iterable[str],
    field: str | None = None,
) -> list[str]:
    """Replaces one list; objects keep their values, also those no longer listed.

    :param db: Database session, the caller commits.
    :param group_id: Id of the group.
    :param kind: Key of the kind.
    :param scope: Scope of the list, empty for a list of the whole group.
    :param values: The values in their order, empty to delete the list.
    :param field: Name of the field for errors.
    :return: The values as stored.
    :raises LookupError: for an unknown kind.
    :raises ValueListError: for a value that is too long or too many values.
    """
    checked = clean_values(_kind(kind), values, field)
    if not checked:
        stored = db.scalar(
            select(ValueList)
            .where(ValueList.group_id == group_id, ValueList.kind == kind, ValueList.scope == scope)
            .with_for_update()
        )
        if stored is not None:
            # Emptied first: the change log tells which values went (#1458)
            stored.values = []
            db.flush()
            db.delete(stored)
            db.flush()
        return []
    row = _locked_row(db, group_id, kind, scope)
    row.values = checked
    db.flush()
    return checked


def set_manufacturers(
    db: Session, group_id: UUID, area: str, values: Iterable[str], field: str | None = None
) -> list[str]:
    """Replaces the makers of an area and drops the model lists of makers that left the list.

    :param db: Database session, the caller commits.
    :param group_id: Id of the group.
    :param area: Key of the area.
    :param values: The makers in their order.
    :param field: Name of the field for errors.
    :return: The makers as stored.
    :raises ValueListError: for a value that is too long or too many values.
    """
    before = read_list(db, group_id, MANUFACTURER, area)
    stored = set_list(db, group_id, MANUFACTURER, area, values, field)
    for gone in before:
        if find_value(stored, gone) is None:
            set_list(db, group_id, MODEL, model_scope(area, gone), [])
    return stored


def extend_list(
    db: Session, group_id: UUID, kind: str, scope: str, values: Iterable[str]
) -> list[str]:
    """Adds values that are not listed yet to the end of a list; for imports, which never refuse.

    A full list (``MAX_VALUES``) takes no more, a value that is too long is skipped, the object
    keeps its value anyway.

    :param db: Database session, the caller commits.
    :param group_id: Id of the group.
    :param kind: Key of the kind.
    :param scope: Scope of the list.
    :param values: Candidates.
    :return: The values added, as the list now spells them.
    """
    row = _locked_row(db, group_id, kind, scope)
    # Read under the lock, so parallel imports see each other's values and cannot repeat them
    current = [v for v in row.values or [] if isinstance(v, str)]
    added: list[str] = []
    for raw in values:
        value = " ".join(raw.split())
        if (
            not value
            or len(value) > MAX_LENGTH
            or len(current) + len(added) >= MAX_VALUES
            or find_value([*current, *added], value) is not None
        ):
            continue
        added.append(value)
    if added:
        row.values = [*current, *added]
        db.flush()
    return added


def check_choice(
    db: Session,
    group_id: UUID,
    kind: str,
    scope: str,
    value: str | None,
    *,
    field: str,
    previous: str | None = None,
    extend: bool = False,
) -> str | None:
    """Checks a value an object takes against its list.

    :param db: Database session.
    :param group_id: Id of the group whose lists apply.
    :param kind: Key of the kind.
    :param scope: Scope of the list.
    :param value: The value entered, ``None`` or blank for none.
    :param field: Name of the field for the error.
    :param previous: The value the object had before; it stays allowed outside the list.
    :param extend: Add a value outside the list to it instead of refusing it (imports).
    :return: The value as the list spells it (a kept old value as it was), ``None`` for none.
    :raises ValueListError: at ``field`` for a value outside the list that the object did not
        have before.
    """
    text = " ".join((value or "").split())
    if not text:
        return None
    listed = find_value(read_list(db, group_id, kind, scope), text)
    if listed is not None:
        return listed
    if previous is not None and text.casefold() == " ".join(previous.split()).casefold():
        return " ".join(previous.split())
    if extend:
        extend_list(db, group_id, kind, scope, [text])
        return find_value(read_list(db, group_id, kind, scope), text) or text
    label = _(_kind(kind).label)
    raise ValueListError(
        _("{label} „{value}“ steht nicht in der Liste. Die Liste pflegt die Verwaltung.").format(
            label=label, value=text[:30]
        ),
        field,
    )


def shop_checker(
    db: Session, group_id: UUID, *, previous: str | None = None, extend: bool = False
) -> ShopCheck:
    """Builds the check of a shop for ``purchase.parse_purchase``.

    :param db: Database session.
    :param group_id: Id of the group whose shop list applies.
    :param previous: The shop the object had before, which stays allowed.
    :param extend: Add an unknown shop to the list instead of refusing it (imports).
    :return: Function that returns the shop as the list spells it, ``None`` for none, and raises
        ``ValueListError`` for a shop outside the list.
    """

    def check(shop: str | None) -> str | None:
        """Checks one shop.

        :param shop: The shop entered.
        :return: The shop as the list spells it.
        :raises ValueListError: for a shop outside the list.
        """
        return check_choice(
            db, group_id, SHOP, "", shop, field="purchase_shop", previous=previous, extend=extend
        )

    return check


def select_options(listed: Iterable[str], current: str | None) -> list[tuple[str, str]]:
    """Builds the options of a select for a list, keeping a value outside the list visible.

    :param listed: The values of the list in their order.
    :param current: The value the form holds, ``None`` or empty for none.
    :return: Pairs of value and text; a current value that is not listed comes last as
        "<value> (nicht in der Liste)", so saving the form keeps it (old values stay, #490).
    """
    options = [(value, value) for value in listed]
    text = " ".join((current or "").split())
    if text and find_value(listed, text) is None:
        options.append((text, _("{value} (nicht in der Liste)").format(value=text)))
    return options


def selected_value(listed: Iterable[str], current: str | None) -> str:
    """Names the option of a select that is chosen for a value.

    :param listed: The values of the list.
    :param current: The value the form holds.
    :return: The value as the list spells it, the value itself when it is not listed (it is then
        the last option), empty for none.
    """
    text = " ".join((current or "").split())
    return (find_value(listed, text) or text) if text else ""


@dataclass
class ValueChoice:
    """The select of one list field in a form (``_value_select.html``).

    :param name: Name of the select.
    :param label: Label shown.
    :param options: Pairs of value and text, see ``select_options``.
    :param selected: The chosen value.
    :param hint: German hint below the select, ``None`` for none.
    :param manage_url: Page where the list is maintained, for the link in the hint; ``None`` when
        the user may not maintain it or it is not the user's own list.
    :param manage_label: Text of that link.
    """

    name: str
    label: str
    options: list[tuple[str, str]]
    selected: str
    hint: str | None = None
    manage_url: str | None = None
    manage_label: str = ""


def build_choice(
    name: str,
    label: str,
    listed: list[str],
    current: str | None,
    *,
    empty_hint: str,
    manage_url: str | None,
    manage_label: str,
) -> ValueChoice:
    """Builds the select of a list field for the value a form holds.

    :param name: Name of the select.
    :param label: Label shown.
    :param listed: The values of the list.
    :param current: The value the form holds.
    :param empty_hint: Hint shown while the list is empty.
    :param manage_url: Page where the list is maintained, ``None`` for no link.
    :param manage_label: Text of the link.
    :return: The choice; an empty list gets ``empty_hint`` with the link.
    """
    return ValueChoice(
        name=name,
        label=label,
        options=select_options(listed, current),
        selected=selected_value(listed, current),
        hint=None if listed else empty_hint,
        manage_url=manage_url if not listed else None,
        manage_label=manage_label,
    )


def shop_choice(
    db: Session, group_id: UUID, current: str | None, *, manage_url: str | None = None
) -> ValueChoice:
    """Builds the select of the shop for a purchase form (``_purchase.html``).

    :param db: Database session.
    :param group_id: Id of the group whose shop list applies.
    :param current: The shop the form holds.
    :param manage_url: Page "Shops & Händler", ``None`` when the user may not open it.
    :return: The choice.
    """
    return build_choice(
        "purchase_shop",
        _("Shop oder Händler"),
        read_list(db, group_id, SHOP),
        current,
        empty_hint=_("Noch kein Shop angelegt."),
        manage_url=manage_url,
        manage_label=_("Shops anlegen"),
    )


def split_values(text: str) -> list[str]:
    """Splits typed text into values, separated by commas, semicolons or lines.

    :param text: Text of the field "new value".
    :return: The parts, trimmed, without empty ones.
    """
    return [part.strip() for part in re.split(r"[,;\n]+", text) if part.strip()]


def sent_values(chips: Iterable[str], new_text: str, removed: str) -> list[str]:
    """Reads a list a page sends, after adding and removing.

    The page shows the values as chips with a hidden field each, a text field for new values and
    the buttons "Hinzufügen" and × (``static/js/inventory-tags.js``); without JavaScript the
    buttons send the form.

    :param chips: Values of the hidden fields, in order.
    :param new_text: Text of the field for new values, separated by commas.
    :param removed: Value of the button × that was pressed, empty for none.
    :return: The chips, then the new values, without the removed value; checked later by
        ``set_list``.
    """
    gone = " ".join(removed.split()).casefold()
    return [
        value
        for value in [*chips, *split_values(new_text)]
        if not gone or " ".join(value.split()).casefold() != gone
    ]
