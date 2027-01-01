# SPDX-License-Identifier: AGPL-3.0-or-later
"""Categories and attachments of the inventory in the change log.

What has no history of its own page stands only in the change log of the group (#1458). The events
are written while the rows are flushed, see ``history/recorded.py``.
"""

from tutti.history.recorded import Recorded, recorded_kind
from tutti.i18n import _l
from tutti.models import InventoryAttachment, InventoryCategory, InventoryItem
from tutti.modules.inventar.access import WRITE
from tutti.modules.inventar.events import ITEM_LOAN_KIND
from tutti.modules.inventar.history_objects import path_of

SETUP_KIND = "inventar.setup"
ATTACHMENT_KIND = "inventar.attachment"

CATEGORY_TABLE = Recorded(
    InventoryCategory,
    SETUP_KIND,
    "category",
    _l("Kategorie"),
    {
        "name": _l("Name"),
        "number_prefix": _l("Kürzel"),
        "check_kinds": _l("Prüfungen"),
        "check_interval_months": _l("Prüfungen"),
        "check_intervals": _l("Prüfungen"),
        "size_options": _l("Größen"),
        "free_fields": _l("Eigene Felder"),
        "value_options": _l("Auswahlwerte"),
    },
    name="name",
    path="/inventory/categories/{id}",
    quiet=frozenset({"check_kinds", "check_interval_months", "check_intervals"}),
)
ATTACHMENT_TABLE = Recorded(
    InventoryAttachment,
    ATTACHMENT_KIND,
    "attachment",
    _l("Foto oder Dokument"),
    {
        "title": _l("Titel"),
        "is_cover": _l("Titelbild"),
        "purchase_receipt": _l("Rechnung des Kaufs"),
    },
    name="title",
    path="/inventory/{owner}/{item_id}",
    belongs_to=("item_id", InventoryItem.name),
    owner_in_path=(InventoryItem.area, path_of),
    keeps={"item_id": ITEM_LOAN_KIND},
)
RECORDED = (CATEGORY_TABLE, ATTACHMENT_TABLE)
RECORDED_KINDS = (
    recorded_kind(SETUP_KIND, _l("Einrichtung"), WRITE, (CATEGORY_TABLE,)),
    recorded_kind(ATTACHMENT_KIND, _l("Foto oder Dokument"), WRITE, (ATTACHMENT_TABLE,)),
)
