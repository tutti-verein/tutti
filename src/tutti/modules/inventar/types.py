# SPDX-License-Identifier: AGPL-3.0-or-later
"""The areas of the inventory: each has its own entry in the navigation, its own list and fields.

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
    """

    key: str
    path: str
    label: str
    icon: str
    description: str
    prefix: str
    fields: tuple[ItemField, ...] = ()
    categories: tuple[DefaultCategory, ...] = ()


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
    ItemType(
        "sheet_music",
        "sheet-music",
        "Noten & Zubehör",
        "journal-bookmark",
        "Marschbücher, Notenmappen und anderes Material rund um die Noten",
        "NO",
        fields=(
            ItemField("kind", "Art"),
            ItemField("title", "Titel / Bezeichnung", max_length=200, suggest=False),
            ItemField("publisher", "Komponist / Verlag", max_length=200),
        ),
        categories=(DefaultCategory("Notenmaterial", "NO"),),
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
