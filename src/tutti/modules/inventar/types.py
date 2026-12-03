# SPDX-License-Identifier: AGPL-3.0-or-later
"""The areas of the inventory: each has its own list, tab and fields; one menu entry "Bestand".

The areas are fixed, not a setting of the group: forms, fields and the import of the existing
list (#200, #204) are built per area. They follow the inventory template of the clubs (one sheet
per area); categories subdivide an area and are kept per group (``InventoryCategory``), the
defaults below are only where a group starts. Areas, extra fields and default categories were
decided on 26.11.2026 (#200).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ItemField:
    """An extra field of one area, stored in ``InventoryItem.details`` under its key.

    :param key: Stable key in ``details`` and in the API.
    :param label: German label in forms, lists and the import.
    :param max_length: Longest accepted text.
    :param suggest: Whether the input suggests values used before in the group.
    """

    key: str
    label: str
    max_length: int = 100
    suggest: bool = True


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


ITEM_TYPES = (
    ItemType(
        "instrument",
        "instruments",
        "Instrumente",
        "music-note-beamed",
        "Instrumente des Vereins mit Zubehör und Koffern",
        "IN",
        fields=(ItemField("tuning", "Stimmung", max_length=20),),
        categories=(
            DefaultCategory("Blechblasinstrument", "IN"),
            DefaultCategory("Holzblasinstrument", "IN"),
            DefaultCategory("Schlagwerk", "IN"),
            DefaultCategory("Instrumentenzubehör", "ZU"),
        ),
    ),
    ItemType(
        "uniform",
        "uniforms",
        "Uniformen",
        "person-badge",
        "Uniformteile wie Jacken, Hosen, Westen, Hüte und Krawatten",
        "U",
        fields=(
            ItemField("size", "Größe", max_length=20),
            ItemField("colour", "Farbe / Ausführung"),
        ),
        categories=(DefaultCategory("Uniform", "U"),),
    ),
    # Was "Noten & Zubehör" (sheet_music) until #466: the score archive is the module Noten, the
    # area now holds what secretary and treasurer use; migration 0058 moved the existing items
    ItemType(
        "office",
        "office-supplies",
        "Büromaterial",
        "printer",
        "Drucker, Laminiergerät, Stempel, Ordner und anderes für Schriftführung und Kasse",
        "BM",
        fields=(ItemField("kind", "Art"),),
        categories=(DefaultCategory("Büromaterial", "BM"),),
        former_keys=("sheet_music",),
        former_fields=(
            ItemField("title", "Titel / Bezeichnung"),
            ItemField("publisher", "Komponist / Verlag"),
        ),
    ),
    ItemType(
        "technology",
        "technology",
        "Technik",
        "lightning-charge",
        "Licht, Ton, Kabel, Strom und EDV",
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
        "Fest & Mobiliar",
        "house-door",
        "Zelte, Festausstattung, Tische und Stühle",
        "FE",
        categories=(
            DefaultCategory("Zelt & Ausstattung", "FE"),
            DefaultCategory("Bestuhlung", "MO"),
        ),
    ),
    ItemType(
        "other",
        "other",
        "Sonstiges",
        "box",
        "Notenständer und alles, was in keinen anderen Bereich passt",
        "SO",
        categories=(DefaultCategory("Zubehör", "ZU"),),
    ),
)
# Area by path segment, for the routes
TYPES_BY_PATH = {item_type.path: item_type for item_type in ITEM_TYPES}
# Area by key, for items, categories and the API
TYPES_BY_KEY = {item_type.key: item_type for item_type in ITEM_TYPES}


def current_key(key: str) -> str:
    """Maps a former key of an area to the key it has today (#466).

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
    former = {item_field.key: item_field.label for item_field in area.former_fields}
    lines = [note] if note else []
    kept: dict[str, object] = {}
    for key, value in details.items():
        if key not in former:
            kept[key] = value
        elif isinstance(value, str) and value.strip():
            lines.append(f"{former[key]}: {value.strip()}")
    return kept, "\n".join(lines) or None
