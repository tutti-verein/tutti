# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup, own lists and fees of the card index in the change log of the group.

What has no history of its own page stands only in the change log of the group (#1458). The events
are written while the rows are flushed, see ``history/recorded.py``.
"""

from tutti.history.recorded import Part, Recorded, recorded_kind
from tutti.i18n import _l
from tutti.models import (
    RegisterCreditor,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterField,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterHonourOffice,
    RegisterOwnList,
    RegisterSettings,
    RegisterValue,
)
from tutti.modules.mitglieder.access import FEES, READ, SETUP
from tutti.modules.mitglieder.fee_periods import RHYTHM_LABELS
from tutti.modules.mitglieder.labels import (
    BASIS_LABELS,
    FIELD_KIND_LABELS,
    ISSUER_LABELS,
    MEANINGS,
    RUN_STATUS_LABELS,
    VISIBILITY_LABELS,
)

SETUP_KIND = "mitglieder.setup"
FEES_KIND = "mitglieder.fees"
LIST_KIND = "mitglieder.list"

# Of the account of the club only that it changed; the log of the bank data tells the rest
BANK_FIELDS = {
    "creditor_id": _l("Bankverbindung des Vereins"),
    "iban_token": _l("Bankverbindung des Vereins"),
    "account_holder": _l("Bankverbindung des Vereins"),
}
CREDITOR_FIELDS = {
    **BANK_FIELDS,
    "honorary_exempt": _l("Ehrenmitglieder zahlen keinen Beitrag"),
    "joining_form": _l("Beitrittserklärung"),
}

SETUP_TABLES = (
    Recorded(
        RegisterSettings,
        SETUP_KIND,
        "settings",
        _l("Einstellungen"),
        {
            "retention_left_months": _l("Monate nach dem Austritt"),
            "retention_deceased_months": _l("Monate nach dem Tod"),
            "keep_chronicle": _l("Chronik behalten"),
            "active_covers_supporting": _l("Aktive Ehrung ersetzt fördernde Stufen"),
            "honorary_ends_club_honours": _l(
                "Ehrenmitglieder bekommen keine weiteren Vereinsehrungen"
            ),
            **CREDITOR_FIELDS,
        },
        path="/register/privacy",
        quiet=frozenset(CREDITOR_FIELDS),
        only_updates=True,
    ),
    Recorded(
        RegisterValue,
        SETUP_KIND,
        "value",
        _l("Wert einer Werteliste"),
        {
            "name": _l("Name"),
            "meaning": _l("Bedeutung"),
            "other_club": _l("Zeit in einem anderen Verein"),
            "group_id": _l("Gruppe"),
            "role_id": _l("Rolle"),
            "association_name": _l("Verbandsbezeichnung"),
            "reverse_name": _l("Name von der anderen Seite"),
            "guardian": _l("Person A ist erziehungsberechtigt"),
            "archived": _l("Archiviert"),
        },
        name="name",
        path="/register/values",
        labels={"meaning": MEANINGS},
    ),
    Recorded(
        RegisterField,
        SETUP_KIND,
        "field",
        _l("Eigenes Feld"),
        {
            "name": _l("Name"),
            "kind": _l("Art"),
            "choices": _l("Optionen"),
            "visibility": _l("Wer sieht die Werte?"),
        },
        name="name",
        path="/register/fields",
        labels={"kind": FIELD_KIND_LABELS, "visibility": VISIBILITY_LABELS},
    ),
    Recorded(
        RegisterHonour,
        SETUP_KIND,
        "honour",
        _l("Ehrung im Katalog"),
        {
            "name": _l("Name"),
            "issuer": _l("Herausgeber"),
            "basis": _l("Grundlage"),
            "years": _l("Jahre"),
            "function_value_id": _l("Funktion"),
            "min_active_years": _l("Davon mindestens aktive Jahre"),
            "max_years_after_end": _l("Frist in Jahren"),
            "own_club_only": _l("Nur Zeit im eigenen Verein"),
            "grants_honorary": _l("Ist die Ehrenmitgliedschaft"),
            "archived": _l("Archiviert"),
            "conditions": _l("Voraussetzungen"),
            "offices": _l("Funktionen"),
        },
        name="name",
        path="/register/honour-catalog",
        labels={"issuer": ISSUER_LABELS, "basis": BASIS_LABELS},
        parts=(
            Part(RegisterHonourCondition, "honour_id", "conditions"),
            Part(RegisterHonourOffice, "honour_id", "offices"),
        ),
    ),
)
# Only who may see fees learns their amounts
FEE_TABLES = (
    Recorded(
        RegisterFeeKind,
        FEES_KIND,
        "fee_kind",
        _l("Beitragsart"),
        {
            "name": _l("Name"),
            "amount": _l("Betrag"),
            "rhythm": _l("Rhythmus"),
            "due_month": _l("Fällig im Monat"),
            "due_day": _l("Fällig am Tag"),
            "suggest_max_age": _l("Vorschlag bis Alter"),
            "suggest_status_id": _l("Vorschlag für Status"),
            "family": _l("Familienbeitrag"),
            "archived": _l("Archiviert"),
            "accounting_books_id": _l("Rechtsträger"),
        },
        name="name",
        path="/register/fee-kinds",
        opens_with=SETUP,
        labels={"rhythm": RHYTHM_LABELS},
    ),
    Recorded(
        RegisterFeeRun,
        FEES_KIND,
        "fee_run",
        _l("Beitragslauf"),
        {
            "title": _l("Titel"),
            "due_from": _l("Fällig von"),
            "due_to": _l("Fällig bis"),
            "collect_on": _l("Einzug am"),
            "status": _l("Status"),
        },
        name="title",
        path="/register/fee-runs/{id}",
        labels={"status": RUN_STATUS_LABELS},
    ),
    Recorded(
        RegisterCreditor,
        FEES_KIND,
        "creditor",
        _l("Einzug eines Rechtsträgers"),
        CREDITOR_FIELDS,
        path="/register/fee-kinds",
        opens_with=SETUP,
        quiet=frozenset(CREDITOR_FIELDS),
        only_updates=True,
    ),
)
# A list may search for a name, so of its filters only that they changed
LIST_FILTERS = {
    name: _l("Wer auf die Liste kommt")
    for name in (
        "query",
        "status_id",
        "area_id",
        "function_id",
        "instrument_id",
        "field_id",
        "field_value",
        "unguarded",
        "incomplete",
        "former",
        "age_from",
        "age_to",
        "birth_month",
    )
}
LIST_TABLE = Recorded(
    RegisterOwnList,
    LIST_KIND,
    "own_list",
    _l("Eigene Liste"),
    {
        "name": _l("Name"),
        "description": _l("Beschreibung"),
        **LIST_FILTERS,
        "columns": _l("Spalten"),
        "sort": _l("Reihenfolge und Papier"),
        "group_by": _l("Reihenfolge und Papier"),
        "landscape": _l("Reihenfolge und Papier"),
    },
    name="name",
    path="/register/lists/own/{id}",
    quiet=frozenset({"description", *LIST_FILTERS, "sort", "group_by", "landscape"}),
)
RECORDED = (*SETUP_TABLES, *FEE_TABLES, LIST_TABLE)
RECORDED_KINDS = (
    recorded_kind(FEES_KIND, _l("Beiträge"), FEES, FEE_TABLES),
    recorded_kind(LIST_KIND, _l("Eigene Liste"), READ, (LIST_TABLE,)),
    recorded_kind(SETUP_KIND, _l("Einrichtung"), SETUP, SETUP_TABLES),
)
