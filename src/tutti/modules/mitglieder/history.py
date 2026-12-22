# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kind of object the member records write to the history (#711): the person.

``people.py`` records an event with every change of a person. Privacy decision of the milestone:
the history never holds the values of birth data, notes, contact data or (later) bank data, only
that the field changed. Such fields are stored as ``[null, null]`` and shown as "geändert". The
history is read over all groups of the club (the person belongs to the club); an event is stored
with the group of the request that made the change. Reading and correcting it need the right to
edit the card index.
"""

from collections.abc import Mapping
from typing import Any

from tutti.history.kinds import HistoryKind
from tutti.i18n import N_, _, _l
from tutti.modules.mitglieder.access import WRITE

PERSON_KIND = "mitglieder.person"
# Fields whose values never reach the history; only the fact of the change does
SENSITIVE_FIELDS = frozenset(
    {
        "birth_name",
        "birth_date",
        "birth_place",
        "marital_status",
        "wedding_date",
        "remark",
        "memo",
        "contacts",
        # A photo or a custom field changed (#716): only the fact, never the picture or the value
        "photo",
        "fields",
        # A relation to another person was added or removed (#716): the other person is not named
        "relations",
        # A member changed their own address or the sharing of a contact (#715): only the fact
        "address",
        "contact_sharing",
        # The remark of a status, area, function or instrument period (#712)
        "period_remark",
    }
)
PERSON_FIELDS = {
    "member_number": _l("Mitgliedsnummer"),
    "salutation": _l("Anrede"),
    "first_name": _l("Vorname"),
    "last_name": _l("Nachname"),
    "birth_name": _l("Geburtsname"),
    "birth_date": _l("Geburtsdatum"),
    "birth_place": _l("Geburtsort"),
    "marital_status": _l("Familienstand"),
    "wedding_date": _l("Hochzeitstag"),
    "occupation": _l("Beruf"),
    "street": _l("Straße"),
    "postal_code": _l("Postleitzahl"),
    "city": _l("Ort"),
    "district": _l("Ortsteil"),
    "country": _l("Land"),
    "remark": _l("Kurznotiz"),
    "memo": _l("Notizen"),
    "gema_free": _l("GEMA-frei"),
    "contacts": _l("Kontaktdaten"),
    "photo": _l("Foto"),
    "fields": _l("Eigene Felder"),
    "relations": _l("Beziehungen"),
    # An honour planned, awarded, changed or removed (#717): its name and day, no more
    "honours": _l("Ehrungen"),
    # A qualification entered, changed or removed (#718): its name and days, no more
    "qualifications": _l("Qualifikationen"),
    # Teacher data (#718): a summary without the hourly rate
    "teacher": _l("Ausbilder-Angaben"),
    # Fees and bank data (#719): what was done, never an amount, IBAN or other bank value
    "fees": _l("Beiträge"),
    "bank": _l("Bankdaten"),
    # Changes a member made on their own sheet (#715), the values are never stored
    "address": _l("Anschrift"),
    "contact_sharing": _l("Weitergabe der Kontakte"),
    # Consents with the old and the new state (#715)
    "consent_photo_web": _l("Einwilligung Foto auf der Website"),
    "consent_photo_tutti": _l("Einwilligung Foto in Tutti"),
    "consent_association": _l("Einwilligung Weitergabe an Verband"),
    "consent_birthday": _l("Einwilligung Geburtstag in Listen"),
    # Whether the record is linked to a login (#713); only the fact, never whose login
    "login": _l("Anmeldung verknüpft"),
    # Periods (#712): the value is named, the remark only marked as changed
    "statuses": _l("Status"),
    "areas": _l("Bereiche"),
    "functions": _l("Funktionen"),
    "instruments": _l("Instrumente"),
    "period_remark": _l("Bemerkung zum Zeitraum"),
    "counts_for_honours": _l("Zählt für Ehrungen"),
    "instrument_rank": _l("Rang des Instruments"),
}


def present_person_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Shows a change of a sensitive field as "geändert" instead of its (never stored) values.

    :param event: Stored event.
    :param data: Stored details.
    :return: Details with the sensitive fields rewritten for the page and the API.
    """
    shown: dict[str, Any] = dict(data)
    if event == "updated":
        for name in SENSITIVE_FIELDS & shown.keys():
            shown[name] = ["", _("geändert")]
    return shown


PERSON_HISTORY_KIND = HistoryKind(
    key=PERSON_KIND,
    label=_l("Mitglied"),
    read_permission=WRITE,
    write_permission=WRITE,
    fields=PERSON_FIELDS,
    present=present_person_event,
    events={"erased": N_("Daten gelöscht")},
    core_events=("created", "updated", "deleted", "correction"),
)
