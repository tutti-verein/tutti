# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of the scores without a page of their own: setup and requests for printed parts.

What has no history of its own page stands only in the change log of the group (#1458). The events
are written while the rows are flushed, see ``history/recorded.py``.
"""

from tutti.history.recorded import Recorded, recorded_kind
from tutti.i18n import _l
from tutti.models import PartRequest, SetlistTemplate, SetlistType
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.part_requests.service import STATUS_LABELS

SETUP_KIND = "noten.setup"
REQUEST_KIND = "noten.part_requests"

RECORDED = (
    Recorded(
        SetlistType,
        SETUP_KIND,
        "setlist_type",
        _l("Setlist-Typ"),
        {"name": _l("Name")},
        name="name",
        path="/admin/setlist-types",
    ),
    Recorded(
        SetlistTemplate,
        SETUP_KIND,
        "setlist_template",
        _l("Setlist-Vorlage"),
        {"name": _l("Name"), "kind": _l("Art"), "entries": _l("Einträge")},
        name="name",
        path="/admin/setlist-templates",
    ),
    # Tells the piece and the state, not for whom the part is. Who acted stands there as everywhere,
    # with a member who asks for themselves that is the same person
    Recorded(
        PartRequest,
        REQUEST_KIND,
        "part_request",
        _l("Notenanfrage"),
        {"status": _l("Status"), "answer": _l("Nachricht")},
        name="title",
        path="/part-requests",
        quiet=frozenset({"answer"}),
        labels={"status": {status.value: label for status, label in STATUS_LABELS.items()}},
    ),
)
SETUP_HISTORY_KIND = recorded_kind(SETUP_KIND, _l("Einrichtung"), WRITE, RECORDED)
REQUEST_HISTORY_KIND = recorded_kind(REQUEST_KIND, _l("Fehlende Noten"), WRITE, RECORDED)
