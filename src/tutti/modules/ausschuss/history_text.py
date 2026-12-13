# SPDX-License-Identifier: AGPL-3.0-or-later
"""Details of the committee history in the language of the reader (#754).

The history stores keys and raw values: a majority as ``two_thirds``, a mode as ``share``, the
lines to sign as ``["chair", "minutes"]``. ``present_committee_event`` (``HistoryKind.present``)
names them the way the pages do, so the history of a template or a decision reads "Einfache
Mehrheit → 2/3-Mehrheit" instead of "simple → two_thirds". Other values stay as stored.
"""

from collections.abc import Mapping
from typing import Any

from tutti.i18n import N_
from tutti.models import DecisionKind, DecisionResult, MeetingKind, QuorumMode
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
