# SPDX-License-Identifier: AGPL-3.0-or-later
"""Details of the committee history in the language of the reader (#754).

The history stores keys and raw values: a majority as ``two_thirds``, a mode as ``share``, the
lines to sign as ``["chair", "minutes"]``. ``present_committee_event`` (``HistoryKind.present``)
names them the way the pages do, so the history of a template or a decision reads "Einfache
Mehrheit → 2/3-Mehrheit" instead of "simple → two_thirds". Other values stay as stored.
"""

from collections.abc import Collection, Mapping
from typing import Any

from tutti.history.change_text import change_words, label_words, names_words
from tutti.history.people import person_words
from tutti.i18n import N_, _, _l
from tutti.models import (
    AttendanceStatus,
    DecisionKind,
    DecisionResult,
    ItemOutcome,
    MeetingKind,
    MeetingStatus,
    OfficeAppointment,
    QuorumMode,
    SeatKind,
)
from tutti.modules.ausschuss.quorum import MAJORITY_LABELS, SIGNATURE_ROLE_LABELS
from tutti.stored_text import stored_label

# Label of the mode of the quorum by its value, as the section "Regeln" of a template names it
QUORUM_MODE_LABELS: dict[str, Any] = {
    QuorumMode.SHARE.value: N_("Anteil der Mitglieder"),
    QuorumMode.ANY.value: N_("ohne Rücksicht auf die Zahl"),
}
# Label of what a vote or the chair decided
RESULT_LABELS: dict[str, Any] = {
    DecisionResult.ACCEPTED.value: N_("angenommen"),
    DecisionResult.REJECTED.value: N_("abgelehnt"),
}
# Label of the kind of a meeting and of a decision (#755), whose values differ
KIND_LABELS: dict[str, Any] = {
    MeetingKind.COMMITTEE.value: N_("Ausschusssitzung"),
    MeetingKind.GENERAL_ASSEMBLY.value: N_("Mitgliederversammlung"),
    DecisionKind.GENERAL.value: N_("Beschluss"),
    DecisionKind.DISCHARGE.value: N_("Entlastung"),
    DecisionKind.BYLAW_CHANGE.value: N_("Satzungsänderung"),
}
# Label of the status of a meeting, also for its pages
MEETING_STATUS_LABELS = {
    MeetingStatus.PLANNED: _l("Geplant"),
    MeetingStatus.RUNNING: _l("Läuft"),
    MeetingStatus.REVIEW: _l("In Durchsicht"),
    MeetingStatus.SIGNING: _l("Wartet auf Unterschriften"),
    MeetingStatus.FINAL: _l("Abgeschlossen"),
    MeetingStatus.CANCELLED: _l("Abgesagt"),
}
# Label of how a person took part in a meeting, also for its pages
ATTENDANCE_STATUS_LABELS = {
    AttendanceStatus.EXPECTED: _l("Erwartet"),
    AttendanceStatus.PRESENT: _l("Anwesend"),
    AttendanceStatus.ONLINE: _l("Online"),
    AttendanceStatus.EXCUSED: _l("Entschuldigt"),
    AttendanceStatus.ABSENT: _l("Abwesend"),
    AttendanceStatus.GUEST: _l("Gast"),
}
# How an office is filled, also for the pages of the offices
APPOINTMENT_LABELS = {
    OfficeAppointment.ELECTED: _l("Wahl"),
    OfficeAppointment.APPOINTED: _l("Bestellung"),
}
# How a seat came about, also for the pages of the seats
SEAT_KIND_LABELS = {
    SeatKind.ELECTED: _l("gewählt"),
    SeatKind.APPOINTED: _l("bestellt"),
    SeatKind.BY_ELECTION: _l("Ersatzwahl"),
    SeatKind.ACTING: _l("kommissarisch"),
}
# Label of what became of an agenda item, also for the pages of the minutes
ITEM_OUTCOME_LABELS = {
    ItemOutcome.OPEN: _l("Offen"),
    ItemOutcome.DONE: _l("Erledigt"),
    ItemOutcome.DEFERRED: _l("Zurückgestellt"),
}
# Fields of a change by the labels their values have
LABELLED_FIELDS: dict[str, Mapping[str, Any]] = {
    "majority": MAJORITY_LABELS,
    "default_majority": MAJORITY_LABELS,
    "quorum_mode": QUORUM_MODE_LABELS,
    "casting_vote_for": RESULT_LABELS,
    # The kind of a meeting (template, meeting) and of a decision share the field name
    "kind": KIND_LABELS,
}


def _lines(value: object) -> object:
    """Names the roles of the lines to sign.

    :param value: Stored list of roles.
    :return: The roles by name, separated by commas; anything else unchanged.
    """
    if not isinstance(value, list):
        return value
    names = [str(stored_label(role, SIGNATURE_ROLE_LABELS)) for role in value]
    return ", ".join(names) if names else "–"


def _shown_value(name: str, value: object) -> object:
    """Shows one stored value of a changed field.

    :param name: Field name.
    :param value: Stored value.
    :return: The label of a majority, mode or result, the roles of the lines to sign by name,
        every other value unchanged.
    """
    if name == "signature_lines":
        return _lines(value)
    if name in LABELLED_FIELDS:
        return stored_label(value, LABELLED_FIELDS[name])
    return value


def meeting_change(name: str, values: object) -> str:
    """Words the change of a meeting that is stored directly, its status (#1258).

    :param name: Field name.
    :param values: Stored change, ``[old, new]``.
    :return: ``alt → neu`` or "geändert".
    """
    return change_words(values, label_words(MEETING_STATUS_LABELS) if name == "status" else str)


def meeting_event(
    people: Collection[str] | None, event: str, data: Mapping[str, Any]
) -> list[tuple[str, str]]:
    """Words an attendance or a new order of the sections (#1265).

    :param people: Names the reader may see; ``None`` where the page of the meeting names nobody,
        a general meeting only counts heads.
    :param event: Stored event.
    :param data: Stored details.
    :return: One line; none for other events.
    """
    if event == "attendance":
        who = _("Teilnahme") if people is None else person_words(people)(data.get("person"))
        return [(who, change_words(data.get("status"), label_words(ATTENDANCE_STATUS_LABELS)))]
    if event == "ordered" and (sections := names_words(data.get("sections"))):
        return [(_("Neue Reihenfolge"), sections)]
    return []


def rubric_event(
    people: Collection[str], event: str, data: Mapping[str, Any]
) -> list[tuple[str, str]]:
    """Words who was and who is responsible for a rubric (#1265).

    :param people: Names the reader may see.
    :param event: Stored event.
    :param data: Stored details, ``responsibles`` with the names before and after.
    :return: One line; none for other events.
    """
    sides = data.get("responsibles")
    if event != "responsibles" or not isinstance(sides, list) or len(sides) != 2:
        return []
    old, new = (names_words(side, person_words(people)) for side in sides)
    return [] if old is None or new is None else [(_("Zuständig"), f"{old} → {new}")]


def item_change(name: str, values: object) -> str:
    """Words one change of an agenda item that is stored directly, its outcome (#1258).

    :param name: Field name.
    :param values: Stored change, ``[old, new]``.
    :return: ``alt → neu`` or "geändert".
    """
    return change_words(values, label_words(ITEM_OUTCOME_LABELS) if name == "outcome" else str)


def present_committee_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Turns the stored details of an event into what is shown.

    :param event: Stored event, not needed: the details tell what is named.
    :param data: Stored details, with ``changes`` for a change.
    :return: A copy of the details with majority, mode, result and lines to sign named.
    """
    del event
    result = dict(data)
    changes = data.get("changes")
    if isinstance(changes, dict):
        result["changes"] = {
            name: [_shown_value(name, value) for value in values]
            if isinstance(values, list)
            else values
            for name, values in changes.items()
        }
    return result
