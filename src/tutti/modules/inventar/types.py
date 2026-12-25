# SPDX-License-Identifier: AGPL-3.0-or-later
"""The areas of the inventory: each has its own list, tab and fields; one menu entry "Bestand".

The areas are fixed, not a setting of the group: forms, fields and the import of the existing
list (#200, #204) are built per area. They follow the inventory template of the clubs (one sheet
per area); categories subdivide an area and are kept per group (``InventoryCategory``), the
defaults below are only where a group starts. Areas, extra fields and default categories were
decided on 26.11.2026 (#200).
"""

from dataclasses import dataclass
from typing import Annotated

from tutti.api.models import Shown
from tutti.i18n import _l
from tutti.modules.inventar.german import german


@dataclass(frozen=True)
class ItemField:
    """An extra field of one area, stored in ``InventoryItem.details`` under its key.

    A field with ``listed`` has a list of values per category (#485, ``field_values.py``): the
    item form offers them in a select, they are kept like tags on the page "Kategorien".
    The list is closed: a value outside it may only be entered when the category allows it for
    the field (``InventoryCategory.free_fields``), then the form offers "Andere…" with a text
    field; otherwise the service refuses it. Fields without a list stay free text with
    suggestions.

    :param key: Stable key in ``details`` and in the API.
    :param label: German label in forms, lists and the import.
    :param max_length: Longest accepted text.
    :param suggest: Whether the input suggests values used before in the group.
    :param listed: Whether each category keeps a list of values for the field.
    :param plural: German plural for the list, e.g. ``Größen`` in "Andere Größen erlauben";
        only for listed fields.
    :param default_options: Values a new category of the area lists for the field (#493), e.g.
        the cuts of a uniform jacket; only for listed fields, empty for none.
    """

    key: str
    label: str
    max_length: int = 100
    suggest: bool = True
    listed: bool = False
    plural: str = ""
    default_options: tuple[str, ...] = ()


@dataclass(frozen=True)
class DefaultCategory:
    """A category a group gets for an area when it starts with the inventory.

    :param name: German name of the category.
    :param prefix: Prefix of the inventory numbers in the category, e.g. ``IN``.
    """

    name: str
    prefix: str


@dataclass(frozen=True)
class ItemType:
    """One area of the inventory.

    :param key: Stable key, stored with each item and category (``area``).
    :param path: Path segment below ``/g/{slug}/inventory``.
    :param label: German name in navigation and headings.
    :param icon: Name of the icon in the icon set of the interface.
    :param description: One line on what belongs to the area.
    :param prefix: Prefix of inventory numbers for items without a category.
    :param fields: Extra fields of the area next to the common ones.
    :param categories: Categories a group starts with.
    :param former_keys: Keys the area had before; account exports written then still import.
    :param former_fields: Extra fields it had before; an import folds their values into the note.
    :param former_paths: Path segments the area had before; the pages redirect them to ``path``
        (#494), so bookmarks and links in mails keep working.
    """

    key: str
    path: str
    label: str
    icon: str
    description: str
    prefix: str
    fields: tuple[ItemField, ...] = ()
    categories: tuple[DefaultCategory, ...] = ()
    former_keys: tuple[str, ...] = ()
    former_fields: tuple[ItemField, ...] = ()
    former_paths: tuple[str, ...] = ()


# Cuts every new clothing category lists until the group changes its list (#493); migration 0063
# wrote the same values into the categories that existed then
CUT_OPTIONS = ("Herren", "Damen", "Unisex", "Kinder")

ITEM_TYPES = (
    ItemType(
        "instrument",
        "instruments",
        _l("Instrumente"),
        "music-note-beamed",
        _l("Instrumente des Vereins mit Zubehör und Koffern"),
        "IN",
        fields=(ItemField("tuning", _l("Stimmung"), max_length=20),),
        categories=(
            DefaultCategory("Blechblasinstrument", "IN"),
            DefaultCategory("Holzblasinstrument", "IN"),
            DefaultCategory("Schlagwerk", "IN"),
            DefaultCategory("Instrumentenzubehör", "ZU"),
        ),
    ),
    # Was "Uniformen" (uniform, path uniforms) until #494: polos, shirts, trousers and helmets
    # joined, so the area holds all clothing of the club (decided 03.12.2026); migration 0064
    # moved the existing items, the categories keep their names
    ItemType(
        "clothing",
        "clothing",
        _l("Bekleidung"),
        "person-badge",
        _l("Uniformen, Polos, Shirts, Hosen, Westen, Hüte, Helme und Krawatten"),
        "U",
        fields=(
            # Sizes and colours only from the lists of the category, others when it allows
            # them (#485, decided 03.12.2026)
            ItemField("size", _l("Größe"), max_length=20, listed=True, plural=_l("Größen")),
            ItemField("colour", _l("Farbe / Ausführung"), listed=True, plural=_l("Farben")),
            # The cut of a part, a closed list like size and colour; new categories start with
            # CUT_OPTIONS (#493, decided 03.12.2026)
            ItemField(
                "cut",
                _l("Schnitt"),
                listed=True,
                plural=_l("Schnitte"),
                default_options=CUT_OPTIONS,
            ),
        ),
        categories=(DefaultCategory("Uniform", "U"),),
        former_keys=("uniform",),
        former_paths=("uniforms",),
    ),
    # Was "Noten & Zubehör" (sheet_music) until #466: the score archive is the module Noten, the
    # area now holds what secretary and treasurer use; migration 0058 moved the existing items
    ItemType(
        "office",
        "office-supplies",
        _l("Büromaterial"),
        "printer",
        _l("Drucker, Laminiergerät, Stempel, Ordner und anderes für Schriftführung und Kasse"),
        "BM",
        fields=(ItemField("kind", _l("Art")),),
        categories=(DefaultCategory("Büromaterial", "BM"),),
        former_keys=("sheet_music",),
        former_fields=(
            ItemField("title", _l("Titel / Bezeichnung")),
            ItemField("publisher", _l("Komponist / Verlag")),
        ),
    ),
    ItemType(
        "technology",
        "technology",
        _l("Technik"),
        "lightning-charge",
        _l("Licht, Ton, Kabel, Strom und EDV"),
        "TE",
        categories=(
            DefaultCategory("Beschallung", "TE"),
            DefaultCategory("Licht", "TE"),
            DefaultCategory("EDV", "TE"),
        ),
    ),
    ItemType(
        "event",
        "event-equipment",
        _l("Fest & Mobiliar"),
        "house-door",
        _l("Zelte, Festausstattung, Tische und Stühle"),
        "FE",
        categories=(
            DefaultCategory("Zelt & Ausstattung", "FE"),
            DefaultCategory("Bestuhlung", "MO"),
        ),
    ),
    ItemType(
        "other",
        "other",
        _l("Sonstiges"),
        "box",
        _l("Notenständer und alles, was in keinen anderen Bereich passt"),
        "SO",
        categories=(DefaultCategory("Zubehör", "ZU"),),
    ),
)
# Area by path segment, for the routes
TYPES_BY_PATH = {item_type.path: item_type for item_type in ITEM_TYPES}
# Area by key, for items, categories and the API
TYPES_BY_KEY = {item_type.key: item_type for item_type in ITEM_TYPES}
# Key of an area in a request; the routes answer an unknown one with 422
AreaKey = Annotated[str, Shown(one_of=lambda: TYPES_BY_KEY)]
# Area by a path segment it had before, for the redirect of old links (#494)
TYPES_BY_FORMER_PATH = {
    path: item_type for item_type in ITEM_TYPES for path in item_type.former_paths
}


def default_lists(area: str) -> dict[str, list[str]]:
    """Lists the values a new category of an area starts with, per listed field (#493).

    :param area: Key of the area.
    :return: Values by field key, only fields with ``default_options``; empty for an unknown area.
    """
    item_type = TYPES_BY_KEY.get(area)
    if item_type is None:
        return {}
    return {f.key: list(f.default_options) for f in item_type.fields if f.default_options}


def has_field(area: str, key: str) -> bool:
    """Tells whether the items of an area carry an extra field.

    :param area: Key of the area.
    :param key: Key of the field, e.g. ``cut``.
    :return: ``True`` when the area has the field.
    """
    item_type = TYPES_BY_KEY.get(area)
    return item_type is not None and any(f.key == key for f in item_type.fields)


def current_key(key: str) -> str:
    """Maps a former key of an area to the key it has today (#466, #494).

    :param key: Key as stored somewhere older, e.g. in an account export.
    :return: Today's key; an unknown key comes back unchanged.
    """
    for item_type in ITEM_TYPES:
        if key in item_type.former_keys:
            return item_type.key
    return key


def fold_former_details(
    area: ItemType, details: dict[str, object], note: str | None
) -> tuple[dict[str, object], str | None]:
    """Moves values of fields the area no longer has into the note, as migration 0058 did.

    :param area: The area of the item.
    :param details: Extra fields as written by an older export.
    :param note: The note of the item.
    :return: The details without former fields and the note with a line ``Label: value`` per
        non-empty former field.
    """
    former = {item_field.key: german(item_field.label) for item_field in area.former_fields}
    lines = [note] if note else []
    kept: dict[str, object] = {}
    for key, value in details.items():
        if key not in former:
            kept[key] = value
        elif isinstance(value, str) and value.strip():
            lines.append(f"{former[key]}: {value.strip()}")
    return kept, "\n".join(lines) or None
