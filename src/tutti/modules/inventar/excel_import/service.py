# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of the existing inventory list: sheets, column mapping, dry run, creating (#204).

Clubs keep their inventory in a workbook like the inventory template: a sheet with everything
("Gesamtinventar", the column "Kategorie" names the area, "Unterkategorie" the category), one
sheet per area with the fields of that area, a sheet of loans ("Ausgabe-Rückgabe") and sheets
that are not taken over (stocktaking, musicians, labels, the start page). A CSV file is one sheet.

Every sheet gets a role (``SheetPlan``): items with the area from a column, items of one area,
loans, or skipped. The roles and the column mapping are guessed from the names and can be
corrected. Rows of all item sheets are merged by inventory number: an empty value is filled from
another sheet, two different values give a warning and the sheet of the area wins. An inventory
number that already exists in the group updates that item, so a second import does not create
duplicates; empty cells never clear a value.

"Zugeordnet an" with "Ausgabedatum" becomes an open loan, the loan sheet adds returned loans.
The sheet "Reparaturen-Wartung" becomes maintenance records of the items (#212): the status of
the sheet (Offen, In Bearbeitung, Erledigt, Zurückgestellt) is kept, the kind is taken from a
column "Art" or guessed from the work ("Prüfung", "Wartung", otherwise a repair).
A name in the form "Nachname, Vorname" is linked to a member when it matches exactly one,
otherwise it becomes a free-text recipient. The location "Musiker" only meant "issued" and is
dropped then. The condition "Ausgemustert" retires the item.

``analyze`` changes nothing and reports per item and loan what would happen; ``apply_import``
writes the report in one transaction. The file is never stored. Rights are checked by the
callers: writing the inventory for the import and its maintenance records, issuing for the loans
(``may_issue``).
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.conditions import Condition, map_condition
from tutti.date_limits import any_day
from tutti.i18n import N_, _, format_day, format_money
from tutti.loans.service import record_loan, resolve_recipient
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    ItemCondition,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    RecipientKind,
    User,
)
from tutti.modules.inventar.checks import MAX_KIND_LENGTH
from tutti.modules.inventar.field_values import (
    MAX_OPTIONS,
    UNIT_KEY,
    find_option,
    is_default_unit,
    listed_fields,
    options_of,
    with_unit,
)
from tutti.modules.inventar.german import german
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.maintenance import (
    KIND_LABELS,
    STATUS_LABELS,
    MaintenanceValues,
    check_values,
    create_record,
)
from tutti.modules.inventar.service import (
    CONDITION_LABELS,
    MAX_LENGTHS,
    MAX_NOTE_LENGTH,
    MAX_QUANTITY,
    InventoryConflict,
    InventoryError,
    ItemValues,
    categories,
    check_details,
    check_prefix,
    create_category,
    create_item,
    retire_item,
    update_item,
)
from tutti.modules.inventar.sharing import check_partner_loans, issued_by_partners
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, ItemType
from tutti.purchase import MAX_COST, PurchaseError, PurchaseValues, parse_cost, parse_purchase
from tutti.table_import import Sheet, normalize_header
from tutti.value_lists import (
    LOCATION,
    MANUFACTURER,
    MODEL,
    SHOP,
    find_value,
    model_scope,
    read_list,
    read_scopes,
)

# --- fields and names ------------------------------------------------------------------------

# Fields of an item sheet, in the order of the mapping form
ITEM_FIELDS: dict[str, str] = {
    "number": "Inventarnummer",
    "area": "Bereich (Kategorie)",
    "category": "Kategorie (Unterkategorie)",
    "name": "Bezeichnung",
    "manufacturer": "Hersteller",
    "model": "Modell",
    "serial_number": "Seriennummer",
    "quantity": "Anzahl",
    "unit": "Einheit",
    "condition": "Zustand",
    "location": "Standort",
    "last_checked_on": "Letzte Prüfung",
    # Kind of inspection (#488); a kind its category does not list joins the list
    "check_kind": "Prüfart",
    "replacement_value": "Wiederbeschaffungswert",
    "purchase_date": "Anschaffungsdatum",
    "purchase_cost": "Anschaffungswert",
    "purchase_shop": "Händler",
    "invoice_number": "Rechnungsnummer",
    "assigned_to": "Zugeordnet an",
    "issued_on": "Ausgabedatum",
    "due_on": "Geplante Rückgabe",
    "note": "Bemerkungen",
}
# Extra fields of the areas as ``details.<key>``; a key used by two areas keeps the first label
for _item_type in ITEM_TYPES:
    for _field in _item_type.fields:
        ITEM_FIELDS.setdefault(f"details.{_field.key}", german(_field.label))

# Fields of the loan sheet
LOAN_FIELDS: dict[str, str] = {
    "number": "Inventarnummer",
    "recipient": "Ausgegeben an",
    "issued_on": "Ausgabedatum",
    "due_on": "Geplante Rückgabe",
    "returned_on": "Tatsächliche Rückgabe",
    "checked_by": "Rückgabe geprüft von",
    "condition_in": "Zustand bei Rückgabe",
    "note": "Bemerkungen",
}

# Fields of the sheet of maintenance and repairs (#212), as in the inventory template
MAINTENANCE_FIELDS: dict[str, str] = {
    "number": "Inventarnummer",
    "reference": "Vorgangs-Nr.",
    "kind": "Art",
    "description": "Schaden / Wartungsarbeit",
    "reported_on": "Gemeldet am",
    "provider": "Dienstleister",
    "cost": "Kosten",
    "status": "Status",
    "done_on": "Erledigt am",
    "next_due_on": "Nächste Wartung",
    "note": "Bemerkungen",
}

# Normalized header names (``normalize_header``) that fill a field by themselves
ITEM_SYNONYMS: dict[str, tuple[str, ...]] = {
    "number": ("inventarnr", "inventarnummer", "invnr", "inventar", "nummer", "nr"),
    # "bereich" first: the export of Tutti (#205) names area and category "Bereich" and
    # "Kategorie", the template "Kategorie" and "Unterkategorie"; both go back in unchanged
    "area": ("bereich", "kategorie", "hauptkategorie"),
    "category": ("unterkategorie", "untergruppe", "gruppe", "kategorie"),
    "name": (
        "gegenstand",
        "bezeichnung",
        "name",
        "instrument",
        "kleidungsstueck",
        "geraet",
        "artikel",
        # Column of the former area "Noten & Zubehör" (#466), the name in "Büromaterial"
        "titelbezeichnung",
    ),
    "manufacturer": ("hersteller", "marke", "fabrikat"),
    "model": ("modell", "typ", "typbezeichnung"),
    "serial_number": ("seriennummer", "seriennr", "sn", "fabriknummer"),
    "quantity": ("anzahl", "menge", "stueckzahl", "stueck", "bestand"),
    "unit": ("einheit", "mengeneinheit"),
    "condition": ("zustand",),
    "location": ("standort", "lagerort", "ort", "aufbewahrung"),
    "last_checked_on": ("letztepruefung", "letztewartung", "pruefung", "geprueftam"),
    "check_kind": ("pruefart", "artderpruefung"),
    "replacement_value": ("wiederbeschaffungswert", "neuwert", "versicherungswert"),
    "purchase_date": ("anschaffungsdatum", "kaufdatum", "gekauftam", "angeschafftam"),
    "purchase_cost": ("anschaffungswert", "kaufpreis", "preis", "anschaffungspreis", "kosten"),
    "purchase_shop": ("haendler", "shop", "gekauftbei", "lieferant", "bezugsquelle"),
    "invoice_number": ("rechnungsnummer", "rechnungsnr", "belegnummer", "belegnr"),
    "assigned_to": ("zugeordnetan", "ausgegebenan", "ausgeliehenan", "empfaenger", "musiker"),
    "issued_on": ("ausgabedatum", "ausgegebenam", "ausgabe"),
    "due_on": ("geplanterueckgabe", "rueckgabedatum", "rueckgabebis", "rueckgabe"),
    "note": ("bemerkungen", "bemerkung", "notiz", "notizen", "anmerkung", "kommentar"),
    "details.tuning": ("stimmung",),
    "details.size": ("groesse", "konfektionsgroesse"),
    "details.colour": ("farbeausfuehrung", "farbe", "ausfuehrung"),
    "details.cut": ("schnitt", "schnittform"),
    "details.kind": ("art",),
}
LOAN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "number": ("inventarnr", "inventarnummer", "invnr", "nummer"),
    "recipient": ("ausgegebenan", "zugeordnetan", "empfaenger", "ausgeliehenan", "an"),
    "issued_on": ("ausgabedatum", "ausgegebenam", "ausgabe"),
    "due_on": ("geplanterueckgabe", "rueckgabebis"),
    "returned_on": ("tatsaechlicherueckgabe", "rueckgabedatum", "zurueckam", "rueckgabe"),
    "checked_by": ("rueckgabegeprueftvon", "geprueftvon", "zuruecknahmedurch"),
    "condition_in": ("zustandbeirueckgabe", "rueckgabezustand", "zustand"),
    "note": ("bemerkungen", "bemerkung", "notiz", "anmerkung"),
}

MAINTENANCE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "number": ("inventarnr", "inventarnummer", "invnr", "nummer"),
    "reference": ("vorgangsnr", "vorgangsnummer", "vorgang", "auftragsnr", "auftragsnummer"),
    "kind": ("art", "typ", "vorgangsart"),
    "description": (
        "schadenwartungsarbeit",
        "schaden",
        "wartungsarbeit",
        "arbeit",
        "beschreibung",
        "taetigkeit",
    ),
    "reported_on": ("gemeldetam", "gemeldet", "meldedatum", "datum"),
    "provider": ("dienstleister", "firma", "werkstatt", "ausgefuehrtvon"),
    "cost": ("kosten", "koste", "kosteneur", "betrag", "preis"),
    "status": ("status", "stand"),
    "done_on": ("erledigtam", "erledigt", "abgeschlossenam", "fertigam"),
    "next_due_on": ("naechstewartung", "naechstepruefung", "faellig", "faelligam"),
    "note": ("bemerkungen", "bemerkung", "notiz", "anmerkung", "ergebnis"),
}

# Roles of a sheet; ``area:<key>`` names an area
ROLE_ITEMS = "items"
ROLE_LOANS = "loans"
ROLE_MAINTENANCE = "maintenance"
ROLE_SKIP = "skip"

# Sheets of the template that are not taken over, with the reason shown to the user
SKIPPED_SHEETS: dict[str, str] = {
    "start": N_("Hinweise der Vorlage, nichts zu übernehmen."),
    "inventur": N_("Die Inventur wird nicht übernommen."),
    "musiker": N_("Mitglieder kommen aus der Anmeldung; die Namen helfen nur beim Zuordnen."),
    "mitglieder": N_("Mitglieder kommen aus der Anmeldung; die Namen helfen nur beim Zuordnen."),
    "qretiketten": N_("Etiketten druckt Tutti selbst."),
}
LOAN_SHEETS = frozenset({"ausgaberueckgabe", "ausgabe", "ausgaben", "ausleihen", "ausleihe"})
MAINTENANCE_SHEETS = frozenset(
    {"reparaturenwartung", "reparaturen", "wartung", "wartungreparaturen", "pruefungen"}
)
# Values of the column "Status" by normalized name
MAINTENANCE_STATUSES: dict[str, MaintenanceStatus] = {
    **{normalize_header(german(label)): key for key, label in STATUS_LABELS.items()},
    **{normalize_header(key.value): key for key in MaintenanceStatus},
    "offen": MaintenanceStatus.OPEN,
    "inarbeit": MaintenanceStatus.IN_PROGRESS,
    "laufend": MaintenanceStatus.IN_PROGRESS,
    "fertig": MaintenanceStatus.DONE,
    "abgeschlossen": MaintenanceStatus.DONE,
    "zurueckgestellt": MaintenanceStatus.DEFERRED,
    "verschoben": MaintenanceStatus.DEFERRED,
}
# Values of the column "Art" by normalized name
MAINTENANCE_KINDS: dict[str, MaintenanceKind] = {
    **{normalize_header(german(label)): key for key, label in KIND_LABELS.items()},
    **{normalize_header(key.value): key for key in MaintenanceKind},
    "service": MaintenanceKind.MAINTENANCE,
    "inspektion": MaintenanceKind.MAINTENANCE,
    "pruefung": MaintenanceKind.INSPECTION,
    "kontrolle": MaintenanceKind.INSPECTION,
}

# Normalized names of sheets and of the column "Kategorie" mapped to an area; "zubehoer" is
# missing on purpose: the template uses it for instrument and other accessories alike
AREA_NAMES: dict[str, str] = {
    "instrumente": "instrument",
    "instrument": "instrument",
    # "Uniformen" became "Bekleidung" (#494), sheets of older lists still land there
    "uniformen": "clothing",
    "uniform": "clothing",
    "kleidung": "clothing",
    "bekleidung": "clothing",
    "buero": "office",
    "bueromaterial": "office",
    "bueroartikel": "office",
    "schreibwaren": "office",
    # "Noten & Zubehör" became "Büromaterial" (#466), sheets of older lists still land there
    "noten": "office",
    "notenzubehoer": "office",
    "notenundzubehoer": "office",
    "technik": "technology",
    "edv": "technology",
    "festinventar": "event",
    "mobiliar": "event",
    "festundmobiliar": "event",
    "fest": "event",
    "sonstiges": "other",
}
for _item_type in ITEM_TYPES:
    AREA_NAMES.setdefault(normalize_header(german(_item_type.label)), _item_type.key)
    AREA_NAMES.setdefault(normalize_header(_item_type.key), _item_type.key)
ACCESSORY = "zubehoer"

# Conditions by normalized name, the German labels and the keys of the API
CONDITIONS: dict[str, ItemCondition] = {
    **{normalize_header(german(label)): key for key, label in CONDITION_LABELS.items()},
    **{normalize_header(key.value): key for key in ItemCondition},
    "neuwertig": ItemCondition.VERY_GOOD,
    "kaputt": ItemCondition.DEFECTIVE,
    "reparatur": ItemCondition.NEEDS_REPAIR,
}
RETIRED_CONDITIONS = frozenset({"ausgemustert", "ausgesondert", "verkauft", "entsorgt"})
RETIRED_REASON = "Ausgemustert (Import)"

# The location of the template for "with a musician"; dropped when the item is issued
ISSUED_LOCATION = "musiker"
NUMBER_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9]{0,9})-\d+$")
# The first amount in a cell; the comma starts the decimals, what follows them is other text
AMOUNT = re.compile(r"\d[\d.  ]*(?:,\d+)?")
# Digits with dots between groups of three: German thousands ("1.200", "12.500")
THOUSANDS = re.compile(r"^\d{1,3}(\.\d{3})+$")
GERMAN_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})$")


class ImportConflictError(Exception):
    """The import clashed with a change made in the meantime; nothing was written."""

    api_code = "version_conflict"


# --- plan of the sheets ----------------------------------------------------------------------


@dataclass
class SheetPlan:
    """What the import does with one sheet.

    :param name: Name of the sheet.
    :param role: ``items``, ``area:<key>``, ``loans``, ``maintenance`` or ``skip``.
    :param columns: Field key by column index; columns that are not mapped are ignored.
    :param note: Why a sheet is skipped, German, or ``None``.
    """

    name: str
    role: str
    columns: dict[int, str] = field(default_factory=dict)
    note: str | None = None

    @property
    def area(self) -> str | None:
        """The area of a sheet of one area.

        :return: Key of the area, ``None`` for other roles.
        """
        return self.role.split(":", 1)[1] if self.role.startswith("area:") else None

    @property
    def takes_items(self) -> bool:
        """Tells whether the rows of the sheet are items.

        :return: ``True`` for ``items`` and ``area:<key>``.
        """
        return self.role == ROLE_ITEMS or self.area is not None


def role_choices() -> list[tuple[str, str]]:
    """Lists the roles a sheet can get, for the form and the API.

    :return: Role key and German label.
    """
    return [
        (ROLE_ITEMS, _("Gegenstände aller Bereiche")),
        *((f"area:{t.key}", _("Nur {area}").format(area=t.label)) for t in ITEM_TYPES),
        (ROLE_LOANS, _("Ausgaben und Rückgaben")),
        (ROLE_MAINTENANCE, _("Wartung und Reparaturen")),
        (ROLE_SKIP, _("nicht übernehmen")),
    ]


def valid_role(role: str) -> bool:
    """Tells whether a role is known.

    :param role: Role key.
    :return: ``True`` for every role of ``role_choices``.
    """
    return role in {key for key, _ in role_choices()}


def fields_for(role: str) -> dict[str, str]:
    """Lists the fields a sheet of a role can fill.

    :param role: Role key.
    :return: Field key and German label; the extra fields only of the area for an area sheet.
    """
    if role == ROLE_LOANS:
        return dict(LOAN_FIELDS)
    if role == ROLE_MAINTENANCE:
        return dict(MAINTENANCE_FIELDS)
    if role == ROLE_SKIP:
        return {}
    area = role.split(":", 1)[1] if role.startswith("area:") else None
    if area is None:
        return dict(ITEM_FIELDS)
    allowed = {f"details.{f.key}" for f in TYPES_BY_KEY[area].fields}
    return {
        key: label
        for key, label in ITEM_FIELDS.items()
        if (not key.startswith("details.") or key in allowed) and key != "area"
    }


def suggest_columns(headers: Sequence[str], role: str) -> dict[int, str]:
    """Guesses which column fills which field of a role from the header names.

    :param headers: Headers of the sheet.
    :param role: Role of the sheet.
    :return: Field key by column index; every field and column is used at most once.
    """
    allowed = fields_for(role)
    synonyms = {ROLE_LOANS: LOAN_SYNONYMS, ROLE_MAINTENANCE: MAINTENANCE_SYNONYMS}.get(
        role, ITEM_SYNONYMS
    )
    normalized = [normalize_header(h) for h in headers]
    columns: dict[int, str] = {}
    for key, names in synonyms.items():
        if key not in allowed:
            continue
        for name in names:
            index = next(
                (i for i, h in enumerate(normalized) if h == name and i not in columns), None
            )
            if index is not None:
                columns[index] = key
                break
    return columns


def suggest_plan(sheets: Sequence[Sheet]) -> list[SheetPlan]:
    """Guesses role and columns of every sheet from its name and headers.

    :param sheets: Sheets of the file.
    :return: One plan per sheet, in the order of the file.
    """
    plans = []
    for sheet in sheets:
        name = normalize_header(sheet.name)
        if name in SKIPPED_SHEETS:
            plans.append(SheetPlan(sheet.name, ROLE_SKIP, note=SKIPPED_SHEETS[name]))
            continue
        if name in LOAN_SHEETS:
            role = ROLE_LOANS
        elif name in MAINTENANCE_SHEETS:
            role = ROLE_MAINTENANCE
        elif name in AREA_NAMES:
            role = f"area:{AREA_NAMES[name]}"
        else:
            role = ROLE_ITEMS
        columns = suggest_columns(sheet.table.headers, role)
        if role not in (ROLE_LOANS, ROLE_MAINTENANCE) and not {"number", "name"} & set(
            columns.values()
        ):
            plans.append(
                SheetPlan(
                    sheet.name,
                    ROLE_SKIP,
                    note=_("Keine Spalte für Inventarnummer oder Bezeichnung erkannt."),
                )
            )
            continue
        plans.append(SheetPlan(sheet.name, role, columns))
    return plans


def checked_plan(sheets: Sequence[Sheet], plans: Sequence[SheetPlan]) -> list[SheetPlan]:
    """Drops what does not fit a plan that came back from a form or a client.

    :param sheets: Sheets of the file.
    :param plans: One plan per sheet, possibly tampered with.
    :return: Plans with known roles, columns inside the sheet and fields of the role only.
    :raises ValueError: When the number of plans does not match the sheets.
    """
    if len(plans) != len(sheets):
        raise ValueError("one plan per sheet")
    checked = []
    for sheet, plan in zip(sheets, plans, strict=True):
        role = plan.role if valid_role(plan.role) else ROLE_SKIP
        allowed = fields_for(role)
        columns: dict[int, str] = {}
        used: set[str] = set()
        for index, key in sorted(plan.columns.items()):
            if 0 <= index < len(sheet.table.headers) and key in allowed and key not in used:
                columns[index] = key
                used.add(key)
        note = None
        if role == ROLE_SKIP:
            # A plan from a form carries no note; the reason of a known sheet comes back
            skipped = SKIPPED_SHEETS.get(normalize_header(sheet.name))
            note = plan.note or (_(skipped) if skipped else None)
        checked.append(SheetPlan(sheet.name, role, columns, note))
    return checked


# --- report ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """Where a value came from: sheet and row as numbered in a spreadsheet (header is row 1)."""

    sheet: str
    row: int

    def __str__(self) -> str:
        return _("{sheet}, Zeile {row}").format(sheet=self.sheet, row=self.row)


@dataclass
class PlannedLoan:
    """A loan the import would create.

    :param recipient: Name as it will be stored.
    :param membership_id: Member the name matched, ``None`` for a free-text recipient.
    :param issued_on: Day of issue.
    :param due_on: Planned return.
    :param returned_on: Day of return, ``None`` for an open loan.
    :param condition_in: State at return, read from the list (#492); ``None`` when the cell names
        no condition.
    :param note: Free text.
    """

    recipient: str
    membership_id: uuid.UUID | None
    issued_on: date
    due_on: date | None = None
    returned_on: date | None = None
    condition_in: Condition | None = None
    note: str | None = None


@dataclass
class ItemResult:
    """What the import would do with one item, merged from all its rows.

    :param number: Inventory number from the file, ``None`` when the rows had none.
    :param sources: Rows the item was built from.
    :param raw: Text per field from the file, merged.
    :param area: Key of the area, ``None`` when it could not be found.
    :param action: ``create``, ``update``, ``unchanged`` or ``error``.
    :param errors: Reasons why the item is not imported, German.
    :param warnings: Hints that do not stop the import, German.
    :param changes: For ``update``: German field name with old and new value as shown.
    :param item_id: The existing item that is updated.
    :param values: Checked values the item gets, ``None`` with errors.
    :param category_key: Category by ``(area, lower name)``, for categories created first.
    :param retire: Whether the item is retired.
    :param loans: Loans the import creates for the item.
    :param maintenance: Maintenance records the import creates for the item (#212).
    """

    number: str | None
    sources: list[Source]
    raw: dict[str, str]
    area: str | None = None
    action: str = "create"
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)
    item_id: uuid.UUID | None = None
    values: ItemValues | None = None
    category_key: tuple[str, str] | None = None
    retire: bool = False
    loans: list[PlannedLoan] = field(default_factory=list)
    maintenance: list[MaintenanceValues] = field(default_factory=list)

    @property
    def name(self) -> str:
        """The name shown in the report.

        :return: The name of the item, or what the file had instead.
        """
        if self.values is not None:
            return self.values.name
        return self.raw.get("name") or ""

    @property
    def area_label(self) -> str:
        """The German name of the area.

        :return: The label, empty when unknown.
        """
        return TYPES_BY_KEY[self.area].label if self.area else ""


@dataclass
class LoanResult:
    """One row of the loan sheet.

    :param source: The row.
    :param number: Inventory number of the item.
    :param recipient: Name as in the file.
    :param action: ``create``, ``skip`` or ``error``.
    :param messages: Reasons, German.
    """

    source: Source
    number: str
    recipient: str
    action: str = "create"
    messages: list[str] = field(default_factory=list)


@dataclass
class MaintenanceResult:
    """One row of the sheet of maintenance and repairs (#212).

    :param source: The row.
    :param number: Inventory number of the item.
    :param description: Damage or work as in the file.
    :param action: ``create``, ``skip`` or ``error``.
    :param messages: Reasons and hints, German.
    :param kind: Kind of the planned record, ``None`` with errors.
    :param status: Status of the planned record, ``None`` with errors.
    """

    source: Source
    number: str
    description: str
    action: str = "create"
    messages: list[str] = field(default_factory=list)
    kind: MaintenanceKind | None = None
    status: MaintenanceStatus | None = None


@dataclass(frozen=True)
class NewCategory:
    """A category the import creates before the items.

    :param area: Key of the area.
    :param name: Name as in the file.
    :param prefix: Prefix of its inventory numbers.
    """

    area: str
    name: str
    prefix: str

    @property
    def area_label(self) -> str:
        """The German name of the area.

        :return: The label.
        """
        return TYPES_BY_KEY[self.area].label


@dataclass(frozen=True)
class NewValue:
    """A size or other listed value the import adds to the list of a category (#485).

    :param area: Key of the area.
    :param category: Name of the category.
    :param field: German label of the field, e.g. "Größe".
    :param value: The value as in the file.
    """

    area: str
    category: str
    field: str
    value: str

    @property
    def area_label(self) -> str:
        """The German name of the area.

        :return: The label.
        """
        return TYPES_BY_KEY[self.area].label


@dataclass
class SheetResult:
    """A sheet with its plan and how many rows it has."""

    plan: SheetPlan
    headers: tuple[str, ...]
    rows: int


@dataclass
class InventoryReport:
    """The dry run of an import.

    Holds the sheets, the items, the rows of the loan and maintenance sheets, and the categories,
    locations, makers, models, shops (#490) and listed values (sizes, colours, #485) the import
    adds.
    """

    sheets: list[SheetResult]
    items: list[ItemResult]
    loans: list[LoanResult]
    new_categories: list[NewCategory]
    new_locations: list[str]
    maintenance: list[MaintenanceResult] = field(default_factory=list)
    new_values: list[NewValue] = field(default_factory=list)
    # Makers ("Instrumente: Yamaha"), models ("Instrumente · Yamaha: YTR-2330") and shops the
    # import adds to the lists of the group (#490), as the page names them
    new_manufacturers: list[str] = field(default_factory=list)
    new_models: list[str] = field(default_factory=list)
    new_shops: list[str] = field(default_factory=list)

    def count(self, action: str) -> int:
        """Counts the items with an action.

        :param action: ``create``, ``update``, ``unchanged`` or ``error``.
        :return: Number of items.
        """
        return sum(1 for item in self.items if item.action == action)

    @property
    def retired(self) -> int:
        """Number of items the import retires.

        :return: Items with ``retire`` that are written.
        """
        return sum(1 for item in self.items if item.retire and item.action in ("create", "update"))

    @property
    def open_loans(self) -> int:
        """Number of open loans the import creates.

        :return: Loans without return day of the items that are written.
        """
        return sum(
            1
            for item in self.items
            if item.action != "error"
            for loan in item.loans
            if loan.returned_on is None
        )

    @property
    def returned_loans(self) -> int:
        """Number of returned loans the import creates.

        :return: Loans with return day of the items that are written.
        """
        return sum(
            1
            for item in self.items
            if item.action != "error"
            for loan in item.loans
            if loan.returned_on is not None
        )

    @property
    def maintenance_records(self) -> int:
        """Number of maintenance records the import creates.

        :return: Planned records of the items that are written.
        """
        return sum(len(item.maintenance) for item in self.items if item.action != "error")

    @property
    def importable(self) -> int:
        """Number of items, loans and maintenance records confirming would write.

        :return: Created and updated items plus loans and records of unchanged items.
        """
        return (
            self.count("create")
            + self.count("update")
            + sum(len(i.loans) + len(i.maintenance) for i in self.items if i.action == "unchanged")
        )

    @property
    def errors(self) -> int:
        """Number of items, loan rows and maintenance rows with errors.

        :return: Items with ``error`` plus rows of the loan and maintenance sheets with ``error``.
        """
        return (
            self.count("error")
            + sum(1 for loan in self.loans if loan.action == "error")
            + sum(1 for row in self.maintenance if row.action == "error")
        )


# --- reading values --------------------------------------------------------------------------


class _ValueError(ValueError):
    """A cell that cannot be read; the message is German."""


def _day(text: str, label: str, *, past: bool = True) -> date | None:
    """Reads a date as written by Excel (``2026-01-01``) or by hand (``1.1.2026``, ``1.1.26``).

    :param text: The cell.
    :param label: German name of the field for the message.
    :param past: Whether a day in the future is an error.
    :return: The date, ``None`` when empty.
    :raises _ValueError: When it is no date or lies in the future.
    """
    value = text.strip()
    if not value:
        return None
    try:
        match = GERMAN_DATE.match(value)
        if match:
            day, month, year = (int(part) for part in match.groups())
            if year < 100:
                # Two digits: this century up to the current year, the last century after it
                year += 2000 if year <= today().year % 100 else 1900
            parsed = date(year, month, day)
        else:
            parsed = date.fromisoformat(value[:10])
    except ValueError:
        raise _ValueError(
            _("{label}: „{value}“ ist kein Datum.").format(label=label, value=value)
        ) from None
    if past and parsed > today():
        raise _ValueError(_("{label} liegt in der Zukunft.").format(label=label))
    return parsed


def _amount(text: str, label: str) -> Decimal | None:
    """Reads an amount in euros, also when the cell holds more text ("547,00 € (brutto)").

    :param text: The cell.
    :param label: German name of the field for the message.
    :return: The amount, ``None`` when empty.
    :raises _ValueError: When there is no amount or it is out of range.
    """
    if not text.strip():
        return None
    match = AMOUNT.search(text)
    # "1,234.50" is no German amount, its first part must not become 1.23
    if match is None or re.match(r"[.,]\d", text[match.end() :]):
        raise _ValueError(_("{label}: „{text}“ ist kein Betrag.").format(label=label, text=text))
    number = re.sub(r"[  ]", "", match.group().strip())
    try:
        amount = parse_cost(number)
    except PurchaseError:
        raise _ValueError(
            _("{label}: „{text}“ ist kein Betrag.").format(label=label, text=text)
        ) from None
    if amount is None or amount > MAX_COST:
        raise _ValueError(_("{label} ist zu hoch.").format(label=label))
    return amount


def _quantity(text: str) -> int:
    """Reads a quantity, also with a unit behind it ("40 Stück").

    :param text: The cell, empty for 1.
    :return: The quantity.
    :raises _ValueError: When it is no whole number between 1 and the maximum.
    """
    value = text.strip()
    if not value:
        return 1
    match = re.match(r"^(\d[\d.]*)(?:,0+)?(?![\d,.])", value)
    digits = match.group(1) if match else ""
    if THOUSANDS.match(digits):
        digits = digits.replace(".", "")
    elif digits.endswith(".0") or re.fullmatch(r"\d+\.0+", digits):
        digits = digits.split(".", 1)[0]
    if not digits.isdigit():
        raise _ValueError(_("Anzahl: „{value}“ ist keine ganze Zahl.").format(value=value))
    number = int(digits)
    if not 1 <= number <= MAX_QUANTITY:
        raise _ValueError(
            _("Die Anzahl muss zwischen 1 und {limit} liegen.").format(
                limit=f"{MAX_QUANTITY:,}".replace(",", ".")
            )
        )
    return number


def _text(value: str | None, key: str) -> str | None:
    """Trims a text and checks its length against the column.

    :param value: The cell.
    :param key: Field key, its limit comes from ``MAX_LENGTHS``.
    :return: The text, ``None`` when empty.
    :raises _ValueError: When it is too long.
    """
    text = (value or "").strip()
    limit = MAX_LENGTHS.get(key, 200)
    if len(text) > limit:
        raise _ValueError(
            _("{label} ist länger als {limit} Zeichen.").format(
                label=ITEM_FIELDS.get(key, key), limit=limit
            )
        )
    return text or None


def person_name(text: str) -> str:
    """Turns "Nachname, Vorname" into "Vorname Nachname", as names are typed elsewhere.

    :param text: Name as in the file.
    :return: The name; other forms are only trimmed.
    """
    value = " ".join(text.split())
    parts = [part.strip() for part in value.split(",")]
    if len(parts) == 2 and all(parts):
        return f"{parts[1]} {parts[0]}"
    return value


def _recipient(db: Session, group: Group, text: str) -> tuple[str, uuid.UUID | None]:
    """Finds the member a name in the file belongs to.

    :param db: Database session.
    :param group: The group.
    :param text: Name as in the file, "Nachname, Vorname" or "Vorname Nachname".
    :return: Name to store (the display name of a matched member) and the membership.
    :raises _ValueError: When the name is too long.
    """
    name = person_name(text)
    if len(name) > 200:
        raise _ValueError(_("Der Name des Empfängers ist zu lang."))
    for candidate in dict.fromkeys([name, " ".join(text.split())]):
        kind, membership_id = resolve_recipient(db, group, candidate)
        if kind == RecipientKind.MEMBER and membership_id is not None:
            shown = db.scalar(
                select(User.display_name)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.id == membership_id)
            )
            return shown or name, membership_id
    return name, None


# --- analysis --------------------------------------------------------------------------------


@dataclass
class _Record:
    """Rows of the item sheets with the same inventory number, before they are checked."""

    number: str | None
    sources: list[Source] = field(default_factory=list)
    raw: dict[str, str] = field(default_factory=dict)
    origin: dict[str, Source] = field(default_factory=dict)
    sheet_areas: dict[str, Source] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _row_values(row: Sequence[str], columns: dict[int, str]) -> dict[str, str]:
    """Picks the mapped, non-empty cells of a row.

    :param row: Cells of the row.
    :param columns: Field key by column index.
    :return: Text per field.
    """
    return {key: row[i].strip() for i, key in columns.items() if i < len(row) and row[i].strip()}


def _collect(sheets: Sequence[Sheet], plans: Sequence[SheetPlan]) -> list[_Record]:
    """Merges the rows of all item sheets by inventory number.

    Sheets with the area from a column come first; a sheet of one area fills empty values and
    wins over them when two values differ.

    :param sheets: Sheets of the file.
    :param plans: Checked plans, one per sheet.
    :return: One record per inventory number, rows without number each on their own.
    """
    records: dict[str, _Record] = {}
    ordered: list[_Record] = []
    pairs = [(s, p) for s, p in zip(sheets, plans, strict=True) if p.takes_items]
    pairs.sort(key=lambda pair: pair[1].area is not None)
    for sheet, plan in pairs:
        seen: set[str] = set()
        for index, row in enumerate(sheet.table.rows):
            source = Source(sheet.name, index + 2)
            values = _row_values(row, plan.columns)
            if not values:
                continue
            number = values.pop("number", None)
            key = number.lower() if number else None
            if key is not None and key in records:
                record = records[key]
            else:
                record = _Record(number)
                ordered.append(record)
                if key is not None:
                    records[key] = record
            if key is not None and key in seen:
                record.errors.append(
                    _("Die Inventarnummer steht im Blatt „{sheet}“ zweimal.").format(
                        sheet=sheet.name
                    )
                )
            if key is not None:
                seen.add(key)
            record.sources.append(source)
            if plan.area is not None:
                record.sheet_areas.setdefault(plan.area, source)
            for name, value in values.items():
                old = record.raw.get(name)
                if old is None:
                    record.raw[name] = value
                    record.origin[name] = source
                elif old.casefold() != value.casefold():
                    label = ITEM_FIELDS.get(name, name)
                    if plan.area is not None and record.origin[name].sheet != sheet.name:
                        record.warnings.append(
                            _(
                                "{label}: „{old}“ ({old_source}) und „{new}“ ({new_source}); "
                                "es gilt „{used}“."
                            ).format(
                                label=label,
                                old=old,
                                old_source=record.origin[name],
                                new=value,
                                new_source=source,
                                used=value,
                            )
                        )
                        record.raw[name] = value
                        record.origin[name] = source
                    else:
                        record.warnings.append(
                            _(
                                "{label}: „{old}“ ({old_source}) und „{new}“ ({new_source}); "
                                "es gilt „{used}“."
                            ).format(
                                label=label,
                                old=old,
                                old_source=record.origin[name],
                                new=value,
                                new_source=source,
                                used=old,
                            )
                        )
    return ordered


@dataclass
class _Context:
    """What the analysis looks up once: categories, items and locations of the group."""

    group: Group
    may_issue: bool
    create_categories: bool
    categories: dict[tuple[str, str], InventoryCategory]
    items: dict[str, InventoryItem]
    open_loans: dict[uuid.UUID, Loan]
    returned_loans: set[tuple[uuid.UUID, date, date, str]]
    locations: set[str]
    # The lists of makers (by area), models (by area and maker) and shops of the group (#490)
    makers: dict[str, list[str]] = field(default_factory=dict)
    models: dict[str, list[str]] = field(default_factory=dict)
    shops: list[str] = field(default_factory=list)
    # Maintenance records already in Tutti: item, day reported and work, for a second import
    records: set[tuple[uuid.UUID, date, str]] = field(default_factory=set)
    new_categories: dict[tuple[str, str], NewCategory] = field(default_factory=dict)
    category_areas: dict[str, set[str]] = field(default_factory=dict)


def _context(db: Session, group: Group, may_issue: bool, create_categories: bool) -> _Context:
    """Loads what the analysis compares the file with.

    Only items of the group itself count: an inventory number is unique within a group, items
    shared by other groups may carry the same number and are never changed by the import.

    :param db: Database session.
    :param group: The group the import writes into.
    :param may_issue: Whether the user may issue items (loans are planned only then).
    :param create_categories: Whether unknown categories are created.
    :return: The context.
    """
    found_categories = categories(db, group)
    category_areas: dict[str, set[str]] = {}
    for category in found_categories:
        category_areas.setdefault(category.name.casefold(), set()).add(category.area)
    for item_type in ITEM_TYPES:
        for default in item_type.categories:
            category_areas.setdefault(default.name.casefold(), set()).add(item_type.key)
    items = {
        item.number.lower(): item
        for item in db.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id))
    }
    item_ids = [item.id for item in items.values()]
    loans = (
        list(
            db.scalars(
                select(Loan).where(
                    Loan.group_id == group.id, Loan.kind == ITEM_KIND, Loan.object_id.in_(item_ids)
                )
            )
        )
        if item_ids
        else []
    )
    # The list of locations: the import adds the locations it does not name (#490)
    locations = {value.casefold() for value in read_list(db, group.id, LOCATION)}
    return _Context(
        group=group,
        may_issue=may_issue,
        create_categories=create_categories,
        categories={(c.area, c.name.casefold()): c for c in found_categories},
        items=items,
        open_loans={loan.object_id: loan for loan in loans if loan.returned_on is None},
        returned_loans={
            (loan.object_id, loan.issued_on, loan.returned_on, loan.recipient_name.casefold())
            for loan in loans
            if loan.returned_on is not None
        },
        locations=locations,
        makers=read_scopes(db, group.id, MANUFACTURER),
        models=read_scopes(db, group.id, MODEL),
        shops=read_list(db, group.id, SHOP),
        category_areas=category_areas,
        records={
            (record.item_id, record.reported_on, record.description.casefold())
            for record in db.scalars(
                select(InventoryMaintenance).where(InventoryMaintenance.group_id == group.id)
            )
        },
    )


def _area_of(record: _Record, existing: InventoryItem | None) -> tuple[str | None, list[str]]:
    """Decides the area of an item.

    The sheet of an area wins, then the column "Kategorie", then a category name that only one
    area knows, then the prefix of the inventory number.

    :param record: The merged rows.
    :param existing: The item of the group with the same number.
    :return: Key of the area (``None`` when unknown) and warnings.
    """
    warnings: list[str] = []
    column = record.raw.get("area")
    from_column = AREA_NAMES.get(normalize_header(column)) if column else None
    if record.sheet_areas:
        area = next(iter(record.sheet_areas))
        if from_column is not None and from_column != area:
            warnings.append(
                _("Die Kategorie „{column}“ passt nicht zum Blatt, es gilt {area}.").format(
                    column=column, area=TYPES_BY_KEY[area].label
                )
            )
        return area, warnings
    if from_column is not None:
        return from_column, warnings
    if existing is not None and not column:
        return existing.area, warnings
    return None, warnings


def _area_from_hints(ctx: _Context, record: _Record) -> str | None:
    """Finds the area of an item whose "Kategorie" is missing or ambiguous ("Zubehör").

    :param ctx: Context of the analysis.
    :param record: The merged rows.
    :return: Key of the area, ``None`` when nothing decides it.
    """
    category = record.raw.get("category")
    if category:
        areas = ctx.category_areas.get(category.casefold(), set())
        if len(areas) == 1:
            return next(iter(areas))
    if record.number:
        match = NUMBER_PREFIX.match(record.number)
        if match:
            prefix = match.group(1).upper()
            areas = {t.key for t in ITEM_TYPES if t.prefix == prefix}
            areas |= {c.area for c in ctx.categories.values() if c.number_prefix.upper() == prefix}
            areas |= {t.key for t in ITEM_TYPES for d in t.categories if d.prefix == prefix}
            if len(areas) == 1:
                return next(iter(areas))
    column = record.raw.get("area")
    if column and normalize_header(column) == ACCESSORY:
        return "other"
    return None


def _category_of(ctx: _Context, result: ItemResult, area: ItemType) -> uuid.UUID | None:
    """Finds or plans the category of an item.

    :param ctx: Context of the analysis, collects new categories.
    :param result: The item; ``category_key`` is set for a category that is created first.
    :param area: Its area.
    :return: Id of an existing category, ``None`` for none or a new one.
    """
    name = result.raw.get("category")
    if not name:
        return None
    key = (area.key, name.casefold())
    if key in ctx.categories:
        return ctx.categories[key].id
    if key not in ctx.new_categories:
        if not ctx.create_categories:
            result.warnings.append(
                _(
                    "Die Kategorie „{name}“ gibt es nicht; der Gegenstand bleibt ohne Kategorie."
                ).format(name=name)
            )
            return None
        if len(name) > 100:
            result.warnings.append(
                _("Der Name der Kategorie „{name}…“ ist zu lang.").format(name=name[:40])
            )
            return None
        match = NUMBER_PREFIX.match(result.number or "")
        prefix = area.prefix
        if match:
            try:
                prefix = check_prefix(match.group(1).upper())
            except InventoryError:
                prefix = area.prefix
        ctx.new_categories[key] = NewCategory(area.key, name.strip(), prefix)
    result.category_key = key
    return None


def _values(
    ctx: _Context,
    result: ItemResult,
    area: ItemType,
    existing: InventoryItem | None,
) -> ItemValues:
    """Builds the checked values of an item: the existing ones overwritten by the file.

    :param ctx: Context of the analysis.
    :param result: The item, errors and warnings are added to it.
    :param area: Its area.
    :param existing: The item of the group with the same number.
    :return: The values; errors make the caller skip the item.
    """
    raw = result.raw
    base = _existing_values(existing) if existing is not None else ItemValues(name="")
    changed: dict[str, Any] = {}

    def read(key: str, reader: Any) -> None:
        if key not in raw:
            return
        try:
            changed[key] = reader(raw[key])
        except _ValueError as error:
            result.errors.append(str(error))

    for key in ("name", "manufacturer", "model", "serial_number", "unit"):
        read(key, lambda text, key=key: _text(text, key))
    read("quantity", _quantity)
    read("last_checked_on", lambda text: _day(text, "Letzte Prüfung"))
    read("check_kind", _check_kind)
    read("replacement_value", lambda text: _amount(text, "Wiederbeschaffungswert"))
    if "note" in raw:
        note = raw["note"].strip()
        if len(note) > MAX_NOTE_LENGTH:
            result.errors.append(
                _("Die Bemerkung ist länger als {limit} Zeichen.").format(limit=MAX_NOTE_LENGTH)
            )
        else:
            changed["note"] = note
    read("location", lambda text: _text(text, "location"))

    condition = raw.get("condition")
    if condition:
        normalized = normalize_header(condition)
        if normalized in RETIRED_CONDITIONS:
            if existing is not None and existing.id in ctx.open_loans:
                result.warnings.append(
                    _("Ist in Tutti ausgegeben und wird deshalb nicht ausgesondert.")
                )
            elif existing is None or existing.retired_on is None:
                result.retire = True
        elif normalized in CONDITIONS:
            changed["condition"] = CONDITIONS[normalized]
        else:
            result.warnings.append(
                _("Den Zustand „{condition}“ kennt Tutti nicht, er bleibt leer.").format(
                    condition=condition
                )
            )
    if (
        existing is not None
        and existing.retired_on is not None
        and condition
        and normalize_header(condition) not in RETIRED_CONDITIONS
    ):
        result.warnings.append(_("Der Gegenstand ist in Tutti ausgesondert und bleibt es."))

    details = dict(base.details)
    allowed = {f.key for f in area.fields}
    for key in [k for k in raw if k.startswith("details.")]:
        detail = key.split(".", 1)[1]
        if detail in allowed:
            details[detail] = raw[key]
        else:
            result.warnings.append(
                _("„{field}“ gibt es bei {area} nicht und wird nicht übernommen.").format(
                    field=ITEM_FIELDS[key], area=area.label
                )
            )
    try:
        details = check_details(area, details)
    except InventoryError as error:
        result.errors.append(str(error))
    if details != base.details:
        changed["details"] = details

    purchase = base.purchase
    if {"purchase_date", "purchase_cost", "purchase_shop", "invoice_number"} & set(raw):
        try:
            cost = _amount(raw.get("purchase_cost", ""), "Anschaffungswert")
            day = _day(raw.get("purchase_date", ""), "Anschaffungsdatum")
            given = parse_purchase(day, raw.get("purchase_shop"), raw.get("invoice_number"), cost)
            purchase = PurchaseValues(
                purchase_date=given.purchase_date or purchase.purchase_date,
                purchase_shop=given.purchase_shop or purchase.purchase_shop,
                invoice_number=given.invoice_number or purchase.invoice_number,
                purchase_cost=given.purchase_cost
                if given.purchase_cost is not None
                else purchase.purchase_cost,
            )
        except (_ValueError, PurchaseError) as error:
            result.errors.append(str(error))
        if purchase != base.purchase:
            changed["purchase"] = purchase

    category_id = _category_of(ctx, result, area)
    if category_id is not None or result.category_key is not None:
        changed["category_id"] = category_id
    values = replace(base, **changed)
    if not values.name:
        fallback = values.details.get("kind")
        if fallback:
            values = replace(values, name=fallback[: MAX_LENGTHS["name"]])
        else:
            result.errors.append(_("Es fehlt die Bezeichnung."))
    if existing is not None:
        values = replace(values, number=existing.number)
    else:
        values = replace(values, number=result.number)
    return values


def _check_kind(text: str) -> str | None:
    """Reads the kind of inspection of an item (#488).

    :param text: The cell.
    :return: The kind, ``None`` when empty; the import adds it to the list of the category.
    :raises _ValueError: When it is longer than a kind may be.
    """
    kind = text.strip()
    if len(kind) > MAX_KIND_LENGTH:
        raise _ValueError(
            _("Die Prüfart ist länger als {limit} Zeichen.").format(limit=MAX_KIND_LENGTH)
        )
    return kind or None


def _existing_values(item: InventoryItem) -> ItemValues:
    """Reads the values of an existing item, as the form would show them.

    :param item: The item.
    :return: Its values.
    """
    return ItemValues(
        name=item.name,
        number=item.number,
        category_id=item.category_id,
        manufacturer=item.manufacturer,
        model=item.model,
        serial_number=item.serial_number,
        quantity=item.quantity,
        unit=item.unit,
        condition=item.condition,
        location=item.location,
        last_checked_on=item.last_checked_on,
        check_interval_months=item.check_interval_months,
        check_kind=item.check_kind,
        replacement_value=item.replacement_value,
        details=dict(item.details or {}),
        instrument_id=item.instrument_id,
        note=item.note,
        purchase=PurchaseValues(
            purchase_date=item.purchase_date,
            purchase_shop=item.purchase_shop,
            invoice_number=item.invoice_number,
            purchase_cost=item.purchase_cost,
        ),
    )


def _shown(value: object) -> str:
    """Writes a value for the list of changes.

    :param value: A value of ``ItemValues``.
    :return: Text in the language of the page, empty for nothing.
    """
    if value is None:
        return ""
    if isinstance(value, ItemCondition):
        return str(CONDITION_LABELS[value])
    if isinstance(value, date):
        return format_day(value)
    if isinstance(value, Decimal):
        return format_money(value)
    return str(value)


def _changes(
    ctx: _Context, existing: InventoryItem, values: ItemValues, result: ItemResult
) -> dict[str, tuple[str, str]]:
    """Lists what an update changes, by German field name.

    :param ctx: Context of the analysis, for the names of categories.
    :param existing: The item as it is.
    :param values: The values it gets.
    :param result: The item of the report, for a category created first.
    :return: Old and new value as shown.
    """
    before = _existing_values(existing)
    changes: dict[str, tuple[str, str]] = {}
    labels = {
        "name": "Bezeichnung",
        "manufacturer": "Hersteller",
        "model": "Modell",
        "serial_number": "Seriennummer",
        "quantity": "Anzahl",
        "unit": "Einheit",
        "condition": "Zustand",
        "location": "Standort",
        "last_checked_on": "Letzte Prüfung",
        "check_kind": "Prüfart",
        "replacement_value": "Wiederbeschaffungswert",
        "note": "Bemerkungen",
    }
    for key, label in labels.items():
        old, new = getattr(before, key), getattr(values, key)
        if old != new:
            changes[label] = (_shown(old), _shown(new))
    if result.category_key is not None:
        old_name = next(
            (c.name for c in ctx.categories.values() if c.id == existing.category_id), ""
        )
        changes["Kategorie"] = (old_name, ctx.new_categories[result.category_key].name)
    elif before.category_id != values.category_id:
        names = {c.id: c.name for c in ctx.categories.values()}
        changes["Kategorie"] = (
            names.get(before.category_id, "") if before.category_id else "",
            names.get(values.category_id, "") if values.category_id else "",
        )
    area = TYPES_BY_KEY[existing.area]
    for item_field in area.fields:
        old, new = before.details.get(item_field.key), values.details.get(item_field.key)
        if old != new:
            changes[item_field.label] = (old or "", new or "")
    purchase_labels = {
        "purchase_date": "Anschaffungsdatum",
        "purchase_cost": "Anschaffungswert",
        "purchase_shop": "Händler",
        "invoice_number": "Rechnungsnummer",
    }
    for key, label in purchase_labels.items():
        old, new = getattr(before.purchase, key), getattr(values.purchase, key)
        if old != new:
            changes[label] = (_shown(old), _shown(new))
    return changes


def _plan_assignment(
    db: Session, ctx: _Context, result: ItemResult, existing: InventoryItem | None
) -> None:
    """Turns "Zugeordnet an" of an item into an open loan.

    :param db: Database session.
    :param ctx: Context of the analysis.
    :param result: The item with its values.
    :param existing: The item of the group with the same number.
    """
    name = result.raw.get("assigned_to")
    if not name or result.values is None:
        return
    if not ctx.may_issue:
        result.warnings.append(
            _("„Zugeordnet an“ wird nicht übernommen: Dir fehlt das Recht, Inventar auszugeben.")
        )
        return
    if result.values.quantity != 1:
        result.warnings.append(
            _("„Zugeordnet an“ wird nicht übernommen: Nur Einzelstücke werden ausgegeben.")
        )
        return
    if result.retire or (existing is not None and existing.retired_on is not None):
        result.warnings.append(_("„Zugeordnet an“ wird nicht übernommen: Er ist ausgesondert."))
        return
    try:
        recipient, membership_id = _recipient(db, ctx.group, name)
        issued = _day(result.raw.get("issued_on", ""), "Ausgabedatum")
        due = _day(result.raw.get("due_on", ""), "Geplante Rückgabe", past=False)
    except _ValueError as error:
        result.warnings.append(
            _("„Zugeordnet an“ wird nicht übernommen: {reason}").format(reason=error)
        )
        return
    if issued is None:
        issued = today()
        result.warnings.append(_("Ohne Ausgabedatum, die Ausgabe bekommt das heutige Datum."))
    if due is not None and due < issued:
        result.warnings.append(
            _("„Zugeordnet an“ wird nicht übernommen: Die geplante Rückgabe liegt vor der Ausgabe.")
        )
        return
    if existing is not None and existing.id in ctx.open_loans:
        current = ctx.open_loans[existing.id]
        _drop_issued_location(result, existing)
        if current.recipient_name.casefold() != recipient.casefold():
            result.warnings.append(
                _(
                    "Ist in Tutti an {current} ausgegeben; die Zuordnung an "
                    "{recipient} wird nicht übernommen."
                ).format(current=current.recipient_name, recipient=recipient)
            )
        return
    result.loans.append(PlannedLoan(recipient, membership_id, issued, due))
    _drop_issued_location(result, existing)


def _drop_issued_location(result: ItemResult, existing: InventoryItem | None) -> None:
    """Leaves out the location "Musiker" of an item that is issued.

    In the template "Musiker" only meant "issued"; the loan says that now, so the item keeps
    the location it had in Tutti, or none.

    :param result: The item with its values.
    :param existing: The item of the group with the same number.
    """
    location = result.raw.get("location", "")
    if result.values is not None and location.strip().casefold() == ISSUED_LOCATION:
        kept = existing.location if existing is not None else None
        result.values = replace(result.values, location=kept)


def _plan_loan_rows(
    db: Session,
    ctx: _Context,
    sheets: Sequence[Sheet],
    plans: Sequence[SheetPlan],
    by_number: dict[str, ItemResult],
    extra: list[ItemResult],
) -> list[LoanResult]:
    """Adds the rows of the loan sheet to their items.

    :param db: Database session.
    :param ctx: Context of the analysis.
    :param sheets: Sheets of the file.
    :param plans: Checked plans.
    :param by_number: Items of the report by lower-case inventory number.
    :param extra: Collects entries for items that are only in Tutti and get a loan.
    :return: One result per row of the loan sheets.
    """
    results: list[LoanResult] = []
    for sheet, plan in zip(sheets, plans, strict=True):
        if plan.role != ROLE_LOANS:
            continue
        for index, row in enumerate(sheet.table.rows):
            values = _row_values(row, plan.columns)
            if not values:
                continue
            source = Source(sheet.name, index + 2)
            number = values.get("number", "")
            result = LoanResult(source, number, values.get("recipient", ""))
            results.append(result)
            _plan_loan_row(db, ctx, values, result, by_number, extra)
    return results


def _plan_loan_row(
    db: Session,
    ctx: _Context,
    values: dict[str, str],
    result: LoanResult,
    by_number: dict[str, ItemResult],
    extra: list[ItemResult],
) -> None:
    """Checks one row of the loan sheet and plans its loan.

    :param db: Database session.
    :param ctx: Context of the analysis.
    :param values: Text per field of the row.
    :param result: The result of the row, action and messages are set.
    :param by_number: Items of the report by lower-case inventory number.
    :param extra: Collects entries for items that are only in Tutti and get a loan.
    """

    def fail(message: str, action: str = "error") -> None:
        result.action = action
        result.messages.append(message)

    if not ctx.may_issue:
        fail(_("Nicht übernommen: Dir fehlt das Recht, Inventar auszugeben."), "skip")
        return
    if not result.number:
        fail(_("Es fehlt die Inventarnummer."))
        return
    if not result.recipient:
        fail(_("Es fehlt, an wen ausgegeben wurde."))
        return
    item = by_number.get(result.number.lower())
    existing = ctx.items.get(result.number.lower())
    if item is None and existing is None:
        fail(_("Diese Inventarnummer gibt es weder in der Datei noch in Tutti."))
        return
    if item is not None and item.action == "error":
        fail(_("Der Gegenstand wird wegen eines Fehlers nicht übernommen."), "skip")
        return
    quantity = item.values.quantity if item and item.values else existing.quantity  # type: ignore[union-attr]
    if quantity != 1:
        fail(_("Nur Einzelstücke werden ausgegeben."))
        return
    try:
        recipient, membership_id = _recipient(db, ctx.group, result.recipient)
        issued = _day(values.get("issued_on", ""), "Ausgabedatum")
        due = _day(values.get("due_on", ""), "Geplante Rückgabe", past=False)
        returned = _day(values.get("returned_on", ""), "Tatsächliche Rückgabe")
    except _ValueError as error:
        fail(str(error))
        return
    if issued is None:
        fail(_("Es fehlt das Ausgabedatum."))
        return
    if returned is not None and returned < issued:
        fail(_("Die Rückgabe liegt vor der Ausgabe."))
        return
    if due is not None and due < issued:
        fail(_("Die geplante Rückgabe liegt vor der Ausgabe."))
        return
    notes = [values.get("note", "").strip()]
    if values.get("checked_by"):
        notes.append(_("Rückgabe geprüft von {name}").format(name=values["checked_by"].strip()))
    note = "\n".join(n for n in notes if n) or None
    # Only the fixed list (#492): a cell that names no condition stays empty, the row still counts
    condition = map_condition(values.get("condition_in"))
    loan = PlannedLoan(recipient, membership_id, issued, due, returned, condition, note)

    if item is None:
        # The item is only in Tutti: the loan hangs on an "unchanged" entry of its own
        assert existing is not None
        item = ItemResult(
            existing.number,
            [result.source],
            {},
            area=existing.area,
            action="unchanged",
            item_id=existing.id,
            values=_existing_values(existing),
        )
        by_number[result.number.lower()] = item
        extra.append(item)
    target_id = existing.id if existing is not None else None
    if item.retire or (existing is not None and existing.retired_on is not None):
        # Names of free-text recipients are removed when an item is retired, so none are added
        fail(_("Der Gegenstand ist ausgesondert, seine Ausgaben werden nicht übernommen."), "skip")
        return
    if returned is None:
        if any(planned.returned_on is None for planned in item.loans):
            current = next(p for p in item.loans if p.returned_on is None)
            if current.recipient.casefold() == recipient.casefold():
                fail(_("Die Ausgabe steht schon beim Gegenstand („Zugeordnet an“)."), "skip")
            else:
                fail(
                    _("Der Gegenstand ist laut Datei schon an {recipient} ausgegeben.").format(
                        recipient=current.recipient
                    )
                )
            return
        if target_id is not None and target_id in ctx.open_loans:
            current_loan = ctx.open_loans[target_id]
            if current_loan.recipient_name.casefold() == recipient.casefold():
                fail(_("Diese Ausgabe gibt es in Tutti schon."), "skip")
            else:
                fail(
                    _("Ist in Tutti schon an {recipient} ausgegeben.").format(
                        recipient=current_loan.recipient_name
                    )
                )
            return
    elif target_id is not None and (target_id, issued, returned, recipient.casefold()) in (
        ctx.returned_loans
    ):
        fail(_("Diese Ausgabe gibt es in Tutti schon."), "skip")
        return
    item.loans.append(loan)


def _plan_maintenance_rows(
    ctx: _Context,
    sheets: Sequence[Sheet],
    plans: Sequence[SheetPlan],
    by_number: dict[str, ItemResult],
    extra: list[ItemResult],
) -> list[MaintenanceResult]:
    """Adds the rows of the maintenance sheets to their items (#212).

    :param ctx: Context of the analysis.
    :param sheets: Sheets of the file.
    :param plans: Checked plans.
    :param by_number: Items of the report by lower-case inventory number.
    :param extra: Collects entries for items that are only in Tutti and get a record.
    :return: One result per row of the maintenance sheets.
    """
    results: list[MaintenanceResult] = []
    for sheet, plan in zip(sheets, plans, strict=True):
        if plan.role != ROLE_MAINTENANCE:
            continue
        for index, row in enumerate(sheet.table.rows):
            values = _row_values(row, plan.columns)
            if not values:
                continue
            result = MaintenanceResult(
                Source(sheet.name, index + 2),
                values.get("number", ""),
                values.get("description", ""),
            )
            results.append(result)
            _plan_maintenance_row(ctx, values, result, by_number, extra)
    return results


def _maintenance_kind(values: dict[str, str]) -> MaintenanceKind:
    """Takes the kind of a record from the column "Art", or guesses it from the work.

    :param values: Text per field of the row.
    :return: The kind; a repair when nothing hints at a service or an inspection.
    :raises _ValueError: for a value in "Art" that is no known kind.
    """
    if values.get("kind"):
        kind = MAINTENANCE_KINDS.get(normalize_header(values["kind"]))
        if kind is None:
            raise _ValueError(
                _("Art: „{value}“ ist keine Wartung, Reparatur oder Prüfung.").format(
                    value=values["kind"]
                )
            )
        return kind
    work = normalize_header(values.get("description", ""))
    if "pruef" in work or "kontroll" in work:
        return MaintenanceKind.INSPECTION
    if "wartung" in work or "service" in work or "inspektion" in work:
        return MaintenanceKind.MAINTENANCE
    return MaintenanceKind.REPAIR


def _maintenance_values(values: dict[str, str], messages: list[str]) -> MaintenanceValues:
    """Reads one row of the maintenance sheet into the values of a record.

    A missing status is "Erledigt" with a day finished, otherwise "Offen"; a finished row without
    day finished takes the day reported, a row without day reported the day finished.

    :param values: Text per field of the row.
    :param messages: Collects hints about filled-in values, German.
    :return: The values, not yet checked by the service.
    :raises _ValueError: for a cell that cannot be read.
    """
    kind = _maintenance_kind(values)
    reported = _day(values.get("reported_on", ""), "Gemeldet am")
    done = _day(values.get("done_on", ""), "Erledigt am")
    next_due = _day(values.get("next_due_on", ""), "Nächste Wartung", past=False)
    cost = _amount(values.get("cost", ""), "Kosten")
    if values.get("status"):
        found = MAINTENANCE_STATUSES.get(normalize_header(values["status"]))
        if found is None:
            raise _ValueError(_("Status: „{value}“ ist unbekannt.").format(value=values["status"]))
        record_status = found
    else:
        record_status = MaintenanceStatus.DONE if done else MaintenanceStatus.OPEN
    if record_status == MaintenanceStatus.DONE and done is None and reported is not None:
        done = reported
        messages.append(_("Ohne „Erledigt am“: es gilt das Meldedatum."))
    if reported is None and done is not None:
        reported = done
        messages.append(_("Ohne „Gemeldet am“: es gilt der Tag der Erledigung."))
    if reported is None:
        raise _ValueError(_("Es fehlt das Meldedatum."))
    notes = [values.get("note", "").strip()]
    if values.get("reference"):
        notes.insert(0, _("Vorgang {reference}").format(reference=values["reference"].strip()))
    return MaintenanceValues(
        kind=kind,
        status=record_status,
        description=values.get("description", ""),
        reported_on=reported,
        done_on=done,
        provider=values.get("provider"),
        cost=cost,
        next_due_on=next_due,
        note="\n".join(note for note in notes if note) or None,
    )


def _plan_maintenance_row(
    ctx: _Context,
    values: dict[str, str],
    result: MaintenanceResult,
    by_number: dict[str, ItemResult],
    extra: list[ItemResult],
) -> None:
    """Checks one row of the maintenance sheet and plans its record.

    :param ctx: Context of the analysis.
    :param values: Text per field of the row.
    :param result: The result of the row, action and messages are set.
    :param by_number: Items of the report by lower-case inventory number.
    :param extra: Collects entries for items that are only in Tutti and get a record.
    """

    def fail(message: str, action: str = "error") -> None:
        result.action = action
        result.messages.append(message)

    if not result.number:
        fail(_("Es fehlt die Inventarnummer."))
        return
    if not result.description:
        fail(_("Es fehlt, worum es geht („Schaden / Wartungsarbeit“)."))
        return
    item = by_number.get(result.number.lower())
    existing = ctx.items.get(result.number.lower())
    if item is None and existing is None:
        fail(_("Diese Inventarnummer gibt es weder in der Datei noch in Tutti."))
        return
    if item is not None and item.action == "error":
        fail(_("Der Gegenstand wird wegen eines Fehlers nicht übernommen."), "skip")
        return
    if (item is not None and item.retire) or (existing is not None and existing.retired_on):
        fail(_("Der Gegenstand ist ausgesondert, seine Wartung wird nicht übernommen."), "skip")
        return
    hints: list[str] = []
    try:
        planned = _maintenance_values(values, hints)
        check_values(planned)
    except (_ValueError, InventoryError) as error:
        fail(str(error))
        return
    result.messages.extend(hints)
    result.kind, result.status = planned.kind, planned.status
    if (
        existing is not None
        and (
            existing.id,
            planned.reported_on,
            planned.description.strip().casefold(),
        )
        in ctx.records
    ):
        fail(_("Diesen Eintrag gibt es in Tutti schon."), "skip")
        return
    if item is None:
        # The item is only in Tutti: the record hangs on an "unchanged" entry of its own
        assert existing is not None
        item = ItemResult(
            existing.number,
            [result.source],
            {},
            area=existing.area,
            action="unchanged",
            item_id=existing.id,
            values=_existing_values(existing),
        )
        by_number[result.number.lower()] = item
        extra.append(item)
    if any(
        other.reported_on == planned.reported_on
        and other.description.strip().casefold() == planned.description.strip().casefold()
        for other in item.maintenance
    ):
        fail(_("Diese Zeile steht in der Datei zweimal."), "skip")
        return
    item.maintenance.append(planned)


def _check_new_category(
    db: Session, group: Group, existing: InventoryItem, result: ItemResult
) -> None:
    """Reports a category that would hide the item from a partner group at its row (#1074).

    Saving refuses it as well, but then the whole import fails without naming the row.

    :param db: Database session.
    :param group: Group that owns the item.
    :param existing: The item, issued by a partner group.
    :param result: The row with its values; gets the error.
    """
    assert result.values is not None
    if result.category_key is None and result.values.category_id == existing.category_id:
        return
    try:
        # A category the import creates has no grant yet, so its missing id asks the right thing
        check_partner_loans(db, [existing.id], group.id, result.values.category_id)
    except InventoryConflict as error:
        result.errors.append(str(error))


def analyze(
    db: Session,
    group: Group,
    sheets: Sequence[Sheet],
    plans: Sequence[SheetPlan],
    *,
    may_issue: bool,
    create_categories: bool = True,
) -> InventoryReport:
    """Checks every sheet without changing anything.

    :param db: Database session.
    :param group: Group the items would belong to.
    :param sheets: Sheets of the file.
    :param plans: One plan per sheet (``suggest_plan`` or corrected), checked here again.
    :param may_issue: Whether the user may issue items; without, loans are left out.
    :param create_categories: Whether unknown categories are created (else items stay without).
    :return: The report.
    """
    plans = checked_plan(sheets, plans)
    ctx = _context(db, group, may_issue, create_categories)
    items: list[ItemResult] = []
    by_number: dict[str, ItemResult] = {}
    with_partners = issued_by_partners(db, group)
    for record in _collect(sheets, plans):
        existing = ctx.items.get(record.number.lower()) if record.number else None
        result = ItemResult(
            record.number,
            record.sources,
            record.raw,
            errors=list(record.errors),
            warnings=list(record.warnings),
        )
        items.append(result)
        if record.number:
            by_number[record.number.lower()] = result
            if len(record.number) > MAX_LENGTHS["number"]:
                result.errors.append(
                    _("Die Inventarnummer ist länger als {limit} Zeichen.").format(
                        limit=MAX_LENGTHS["number"]
                    )
                )
        else:
            result.warnings.append(
                _(
                    "Ohne Inventarnummer: Tutti vergibt die nächste Nummer, ein zweiter Import "
                    "legt den Gegenstand noch einmal an."
                )
            )
        if len(record.sheet_areas) > 1:
            area: str | None = None
            result.errors.append(_("Die Inventarnummer steht in den Blättern mehrerer Bereiche."))
        else:
            area, warnings = _area_of(record, existing)
            result.warnings.extend(warnings)
            if area is None:
                area = _area_from_hints(ctx, record)
        if area is None and len(record.sheet_areas) <= 1:
            result.errors.append(
                _(
                    "Der Bereich ist nicht erkannt; bitte die Spalte „Kategorie“ füllen oder das "
                    "Blatt einem Bereich zuordnen."
                )
            )
        elif existing is not None and existing.area != area:
            result.errors.append(
                _("Die Inventarnummer gehört in Tutti zu {area}.").format(
                    area=TYPES_BY_KEY[existing.area].label
                )
            )
        result.area = area
        if area is not None:
            result.values = _values(ctx, result, TYPES_BY_KEY[area], existing)
        if existing is not None:
            result.item_id = existing.id
            if existing.id in with_partners and result.values is not None:
                _check_new_category(db, group, existing, result)
        if result.errors:
            result.action = "error"
            result.values = None
            continue
        _plan_assignment(db, ctx, result, existing)
        if existing is not None:
            assert result.values is not None
            result.changes = _changes(ctx, existing, result.values, result)
            if result.retire:
                result.changes["Ausgesondert"] = ("", "ja")
            result.action = "update" if result.changes else "unchanged"

    loan_only: list[ItemResult] = []
    loans = _plan_loan_rows(db, ctx, sheets, plans, by_number, loan_only)
    maintenance = _plan_maintenance_rows(ctx, sheets, plans, by_number, loan_only)
    items.extend(loan_only)

    used = {item.category_key for item in items if item.action != "error" and item.category_key}
    new_locations = sorted(
        {
            item.values.location
            for item in items
            if item.values is not None
            and item.values.location
            and item.values.location.casefold() not in ctx.locations
        },
        key=str.casefold,
    )
    new_manufacturers, new_models, new_shops = _new_list_values(ctx, items)
    return InventoryReport(
        sheets=[
            SheetResult(plan, sheet.table.headers, len(sheet.table.rows))
            for sheet, plan in zip(sheets, plans, strict=True)
        ],
        items=items,
        loans=loans,
        new_categories=[c for key, c in ctx.new_categories.items() if key in used],
        new_locations=new_locations,
        maintenance=maintenance,
        new_values=_new_values(ctx, items),
        new_manufacturers=new_manufacturers,
        new_models=new_models,
        new_shops=new_shops,
    )


def _new_list_values(
    ctx: _Context, items: Sequence[ItemResult]
) -> tuple[list[str], list[str], list[str]]:
    """Lists the makers, models and shops the lists of the group do not have yet (#490).

    The import never refuses them, it adds them to the lists (``create_item`` with
    ``extend_lists``); the report names them. A model counts only with its maker.

    :param ctx: Context of the analysis, with the lists of the group.
    :param items: The items of the report.
    :return: Makers, models and shops, each once whatever the case, in the order of the file.
    """
    makers: dict[tuple[str, str], str] = {}
    models: dict[tuple[str, str, str], str] = {}
    shops: dict[str, str] = {}
    for result in items:
        values = result.values
        if result.action not in ("create", "update") or values is None or not result.area:
            continue
        label = TYPES_BY_KEY[result.area].label
        maker = " ".join((values.manufacturer or "").split())
        if maker and find_value(ctx.makers.get(result.area, []), maker) is None:
            makers.setdefault((result.area, maker.casefold()), f"{label}: {maker}")
        model = " ".join((values.model or "").split())
        scope = model_scope(result.area, maker) if maker else ""
        if model and maker and find_value(ctx.models.get(scope, []), model) is None:
            models.setdefault(
                (result.area, maker.casefold(), model.casefold()), f"{label} · {maker}: {model}"
            )
        shop = " ".join((values.purchase.purchase_shop or "").split())
        if shop and find_value(ctx.shops, shop) is None:
            shops.setdefault(shop.casefold(), shop)
    return list(makers.values()), list(models.values()), list(shops.values())


def _new_values(ctx: _Context, items: Sequence[ItemResult]) -> list[NewValue]:
    """Lists the sizes and other listed values the lists of the categories do not have yet.

    The import never refuses them, it adds them to the list of the category of the item (#485),
    so an old list goes through without rework; the report names them. A list that is full
    (``MAX_OPTIONS``) takes no more, so those values are not named; the items keep them anyway.

    :param ctx: Context of the analysis, with the categories of the group and the new ones.
    :param items: The items of the report.
    :return: Each value once per category and field, in the order of the file.
    """
    by_id = {category.id: category for category in ctx.categories.values()}
    found: dict[tuple[str, str, str, str], NewValue] = {}
    # Values a list takes in this report, so a list that fills up names no more (like learn_values)
    taken: dict[tuple[str, str, str], int] = {}
    for result in items:
        if result.action not in ("create", "update") or result.values is None or not result.area:
            continue
        if result.category_key is not None:
            category = None
            name = ctx.new_categories[result.category_key].name
        elif result.values.category_id in by_id:
            category = by_id[result.values.category_id]
            name = category.name
        else:
            continue
        # The unit is listed per category too (#527); "Stück" never goes into a list
        values = with_unit(result.values.details, result.values.unit)
        for item_field in listed_fields(result.area):
            value = values.get(item_field.key)
            if (
                not value
                or (item_field.key == UNIT_KEY and is_default_unit(value))
                or find_option(options_of(category, item_field.key), value) is not None
            ):
                continue
            key = (result.area, name.casefold(), item_field.key, value.casefold())
            if key in found or len(value) > item_field.max_length:
                continue
            list_key = key[:3]
            size = taken.get(list_key, len(options_of(category, item_field.key)))
            if size >= MAX_OPTIONS:
                continue
            taken[list_key] = size + 1
            found[key] = NewValue(result.area, name, item_field.label, value)
    return list(found.values())


# --- writing ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportOutcome:
    """What ``apply_import`` wrote."""

    created: int
    updated: int
    retired: int
    loans: int
    categories: int
    maintenance: int = 0


def _write_loan(
    db: Session, group: Group, item: InventoryItem, loan: PlannedLoan, user_id: uuid.UUID | None
) -> None:
    """Writes one loan of the import with its events in the history of the item.

    The kind is the one the issuing of items uses (``ITEM_KIND``); the import takes over past
    loans with their own dates, so it uses ``record_loan`` instead of ``issue_loan``.

    :param db: Database session.
    :param group: The group.
    :param item: The item.
    :param loan: The planned loan.
    :param user_id: The user who imports, recorded as the one who issued and took back.
    """
    record_loan(
        db,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient=loan.recipient,
        membership_id=loan.membership_id,
        issued_on=loan.issued_on,
        due_on=loan.due_on,
        returned_on=loan.returned_on,
        condition_in=loan.condition_in,
        note=loan.note,
        user_id=user_id,
    )


@any_day()
def apply_import(
    db: Session, group: Group, report: InventoryReport, user_id: uuid.UUID | None
) -> ImportOutcome:
    """Writes categories, items, loans and maintenance records of a report in one transaction.

    :param db: Database session, committed at the end.
    :param group: The group the items belong to.
    :param report: Report of ``analyze`` for the same file and plan, made in this request.
    :param user_id: The user who imports.
    :return: What was written.
    :raises ImportConflictError: When something changed in the meantime (a number taken, a
        category added); nothing is written then.
    """
    try:
        created_categories: dict[tuple[str, str], uuid.UUID] = {}
        for new in report.new_categories:
            category = create_category(db, group, new.area, new.name, new.prefix)
            created_categories[(new.area, new.name.casefold())] = category.id
        created = updated = retired = loans = records = 0
        for result in report.items:
            if result.action == "error" or result.values is None or result.area is None:
                continue
            values = result.values
            if result.category_key is not None:
                values = replace(values, category_id=created_categories[result.category_key])
            if result.action == "create":
                # Sizes and colours the lists lack are added to them, never refused (#485)
                item = create_item(db, group, result.area, values, counted=False, extend_lists=True)
                created += 1
            else:
                item = db.get(InventoryItem, result.item_id)
                if item is None or item.group_id != group.id:
                    raise ImportConflictError
                if result.action == "update":
                    update_item(db, item, values, extend_lists=True)
                    updated += 1
            if result.retire and item.retired_on is None:
                retire_item(db, item, today(), RETIRED_REASON, counted=False)
                retired += 1
            for loan in sorted(result.loans, key=lambda planned: planned.returned_on is None):
                _write_loan(db, group, item, loan, user_id)
                loans += 1
            # Oldest first, so the last inspection of the item ends on the newest one
            for planned in sorted(result.maintenance, key=lambda values: values.reported_on):
                create_record(db, item, planned)
                records += 1
        db.flush()
        db.commit()
    except (InventoryError, IntegrityError, ImportConflictError) as error:
        db.rollback()
        raise ImportConflictError(str(error)) from error
    return ImportOutcome(created, updated, retired, loans, len(created_categories), records)


def count_group_items(db: Session, group: Group) -> int:
    """Counts the items of a group, for tests and the success message.

    :param db: Database session.
    :param group: The group.
    :return: Number of items, retired ones included.
    """
    return (
        db.scalar(
            select(func.count())
            .select_from(InventoryItem)
            .where(InventoryItem.group_id == group.id)
        )
        or 0
    )
