# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kind of object the member records write to the history (#711): the person.

``people.py`` records an event with every change of a person. Privacy decision of the milestone:
the history never holds the values of birth data, notes, contact data or (later) bank data, only
that the field changed. Such fields are stored as ``[null, null]`` and shown as "geändert". The
history is read over all groups of the club (the person belongs to the club); an event is stored
with the group of the request that made the change. Reading and correcting it need the right to
edit the card index; which fees changed only shows with the fees right (``person_history_kind``,
and ``restricted`` for the export).
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.erasure import counts_text
from tutti.history.kinds import HistoryKind
from tutti.history.service import history_kind_for
from tutti.i18n import N_, _, _l
from tutti.models import Group, ObjectEvent, RegisterPerson
from tutti.modules.mitglieder.access import FEES, WRITE
from tutti.modules.mitglieder.history_text import change_text

PERSON_KIND = "mitglieder.person"
# What other modules cleared when the data went, by module and kind (``tutti.erasure.counts_of``)
ELSEWHERE = "elsewhere"
# Whether a link that was cut had been a mistake, see ``user_link.detach_user``
WRONG_LINK = "wrong_link"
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
        # Bank data entered, changed or removed (#719): not even whether there were some before
        "bank",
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
    "no_honours": _l("Keine weiteren Ehrungen"),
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
    # Fees (#719): what was done, never an amount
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
    # Only when a link is cut (#1152): the login never was this person
    WRONG_LINK: _l("Die Verknüpfung war falsch"),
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
    :return: Details with the sensitive fields rewritten for the page and the API, what other
        modules cleared and whether a link was wrong as a text.
    """
    shown: dict[str, Any] = dict(data)
    if event == "updated":
        for name in SENSITIVE_FIELDS & shown.keys():
            shown[name] = ["", _("geändert")]
        if shown.get(WRONG_LINK, [None, None])[1]:
            shown[WRONG_LINK] = ["", _("ja")]
    if isinstance(shown.get(ELSEWHERE), dict):
        shown[ELSEWHERE] = counts_text(shown[ELSEWHERE])
    return shown


def elsewhere_data(counts: Mapping[str, int]) -> dict[str, Any]:
    """Notes in an event what other modules cleared with the person (#1152), numbers only.

    :param counts: From ``elsewhere.release_person``.
    :return: Details to add to the event, empty when there was nothing.
    """
    return {ELSEWHERE: dict(counts)} if counts else {}


# Values that outlive a deleted person; what went elsewhere is a number and names nobody, and a
# wrong link tells why an open loan of the login did not block the erasure
KEPT_AFTER_DELETE = frozenset({"member_number", ELSEWHERE, WRONG_LINK})
# With the chronicle: what the record itself keeps, too. The names stay there, not the former ones.
KEPT_IN_CHRONICLE = KEPT_AFTER_DELETE | {
    "honours",
    "no_honours",
    "statuses",
    "areas",
    "functions",
    "instruments",
    "instrument_rank",
    "counts_for_honours",
}


def clear_values(db: Session, person_id: uuid.UUID, kept: Collection[str]) -> None:
    """Clears stored values in the history of a person whose data are erased or deleted.

    What changed and when stays, only the values go. Free text goes too, a correction may name
    the data.

    :param db: Database session; flushed, not committed.
    :param person_id: The person.
    :param kept: The fields whose values stay.
    """
    for event in db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == PERSON_KIND, ObjectEvent.object_id == person_id
        )
    ):
        _clear(event, kept)
    db.flush()


def _clear(event: ObjectEvent, kept: Collection[str]) -> None:
    """Clears the stored values of one event.

    :param event: The event.
    :param kept: The fields whose values stay.
    """
    event.note = None
    data = event.data or {}
    gone = data.keys() - set(kept)
    if gone:
        event.data = {k: ([None, None] if k in gone else v) for k, v in data.items()}


def clear_imported(db: Session, account_id: uuid.UUID) -> None:
    """Clears the history of deleted and erased people of an account that was just imported.

    An export from before that was done at once still carries their former values (#1071). A person
    the import left out, because the card index was damaged, counts as deleted.

    :param db: Database session with the people and their history; flushed, not committed.
    :param account_id: The new account.
    """
    rows = db.execute(
        select(ObjectEvent, RegisterPerson.id)
        .join(Group, Group.id == ObjectEvent.group_id)
        .outerjoin(RegisterPerson, RegisterPerson.id == ObjectEvent.object_id)
        .where(
            Group.account_id == account_id,
            ObjectEvent.kind == PERSON_KIND,
            or_(RegisterPerson.id.is_(None), RegisterPerson.erased_on.is_not(None)),
        )
    )
    for event, person_id in rows.tuples():
        _clear(event, KEPT_AFTER_DELETE if person_id is None else KEPT_IN_CHRONICLE)
    db.flush()


def _without_fees(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Shows only that fees changed, not which.

    :param event: Stored event.
    :param data: Stored details.
    :return: Details for who has no right to see the fees of the people.
    """
    shown = present_person_event(event, data)
    if "fees" in shown:
        shown["fees"] = ["", _("geändert")]
    return shown


def person_history_kind(ctx: GroupContext, *, write: bool = False) -> HistoryKind:
    """Finds the history of the people as the user may see it.

    :param ctx: Group context of the request.
    :param write: Check the permission to add a correction instead of the one to read.
    :return: The kind; without ``mitglieder.beitraege`` it hides the values of fees (#1224).
    :raises HTTPException: 404 when the module is off, 403 without the permission.
    """
    kind = history_kind_for(ctx, PERSON_KIND, write=write)
    return kind if ctx.can(FEES) else replace(kind, present=_without_fees)


PERSON_HISTORY_KIND = HistoryKind(
    key=PERSON_KIND,
    label=_l("Mitglied"),
    read_permission=WRITE,
    write_permission=WRITE,
    fields=PERSON_FIELDS,
    present=present_person_event,
    change_text=change_text,
    events={"erased": N_("Daten gelöscht"), "imported": N_("Aus einer Liste übernommen")},
    core_events=("created", "updated", "deleted", "correction"),
    of_account=True,
    restricted={"fees": FEES},
)
