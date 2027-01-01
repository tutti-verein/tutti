# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects the committee records in the history (#592): names, fields, events.

The services write the events with every change (``record_event``); this file names them for the
history pages and the API and for the services themselves (kind keys, fields compared on a
change). Reading the history of a meeting needs the read permission of the module. Items,
decisions, tasks and topics may be confidential, and the generic history page does not know
that: their history needs the right for confidential items until a filter by
``visibility.confidential_object_ids`` lets everybody see the rest.
"""

from dataclasses import replace
from functools import partial

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import named_in_group
from tutti.history.kinds import HistoryKind
from tutti.history.people import known_people
from tutti.history.service import history_kind_for
from tutti.i18n import _l
from tutti.models import (
    CommitteeAppointment,
    CommitteeBylaw,
    CommitteeLetter,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeTemplate,
    CommitteeTopic,
    MeetingKind,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, RELEASE, TEMPLATES, WRITE
from tutti.modules.ausschuss.history_objects import (
    find_bylaw_versions,
    find_decisions,
    find_elections,
    find_items,
    find_meetings,
    find_rubrics,
    find_seats,
    find_tasks,
    names_of_meetings,
)
from tutti.modules.ausschuss.history_text import (
    APPOINTMENT_LABELS,
    SEAT_KIND_LABELS,
    item_change,
    meeting_change,
    meeting_event,
    present_committee_event,
    rubric_event,
)

MEETING_KIND = "ausschuss.meeting"
ITEM_KIND = "ausschuss.item"
TOPIC_KIND = "ausschuss.topic"
DECISION_KIND = "ausschuss.decision"
TASK_KIND = "ausschuss.task"
RUBRIC_KIND = "ausschuss.rubric"
TEMPLATE_KIND = "ausschuss.template"
SEAT_KIND = "ausschuss.seat"
OFFICE_KIND = "ausschuss.office"
APPOINTMENT_KIND = "ausschuss.appointment"
BYLAW_KIND = "ausschuss.bylaw"
BYLAW_VERSION_KIND = "ausschuss.bylaw_version"
ELECTION_KIND = "ausschuss.election"
LETTER_KIND = "ausschuss.letter"

# The rules of procedure of a template and of a meeting, written by ``quorum.recorded_rules``
RULE_LABELS: dict[str, str] = {
    "quorum_mode": _l("Beschlussfähigkeit"),
    # One entry "1/2" instead of numerator and denominator
    "quorum_share": _l("Anteil für die Beschlussfähigkeit"),
    "online_counts": _l("Online zählt als anwesend"),
    "default_majority": _l("Standardmehrheit"),
    "casting_vote": _l("Stichentscheid der Leitung"),
    "chair_from_offices": _l("Leitung laut Ämtern"),
    "signature_lines": _l("Unterschriftszeilen"),
}
MEETING_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "day": _l("Tag"),
    "starts_at": _l("Beginn"),
    "ends_at": _l("Ende"),
    "location": _l("Ort"),
    "online_url": _l("Online-Link"),
    "chair": _l("Leitung"),
    "minutes_by": _l("Protokollführung"),
    "status": _l("Status"),
    "kind": _l("Art der Sitzung"),
    "published_on": _l("Bekannt gemacht am"),
    "voters_present": _l("Anwesende Stimmberechtigte"),
    "guests": _l("Gäste"),
    "notice_days": _l("Einberufungsfrist in Tagen"),
    "notice_form": _l("Art der Bekanntmachung"),
    "motion_days": _l("Antragsfrist in Tagen"),
    "extraordinary": _l("Außerordentlich"),
    **RULE_LABELS,
}
ITEM_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "preparation": _l("Vorbereitung"),
    "result": _l("Ergebnis"),
    "confidential": _l("Vertraulich"),
    "outcome": _l("Stand"),
}
TOPIC_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "description": _l("Beschreibung"),
    "rubric_id": _l("Rubrik"),
    "status": _l("Status"),
    "wanted_for": _l("Gewünscht für"),
    "confidential": _l("Vertraulich"),
    "is_motion": _l("Antrag eines Mitglieds"),
    "received_on": _l("Eingegangen am"),
    "motion_by": _l("Antragsteller"),
}
DECISION_FIELDS: dict[str, str] = {
    "text": _l("Beschluss"),
    "result": _l("Ergebnis"),
    "votes_yes": _l("Ja-Stimmen"),
    "votes_no": _l("Nein-Stimmen"),
    "votes_abstain": _l("Enthaltungen"),
    "majority": _l("Mehrheit"),
    "casting_vote_used": _l("Stichentscheid"),
    "casting_vote_for": _l("Ergebnis des Stichentscheids"),
    "quorate_at_decision": _l("Beschlussfähig"),
    "kind": _l("Art des Beschlusses"),
    "discharge_body": _l("Entlastung für"),
    "bylaw_version_id": _l("Satzungsfassung"),
    "announced": _l("Angekündigt"),
    "amount": _l("Betrag"),
    "condition": _l("Bedingung"),
}
TASK_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "note": _l("Notiz"),
    "due_on": _l("Fällig am"),
    "status": _l("Status"),
}
RUBRIC_FIELDS: dict[str, str] = {
    "name": _l("Name"),
    "archived": _l("Archiviert"),
}
TEMPLATE_FIELDS: dict[str, str] = {
    "name": _l("Name"),
    "title": _l("Titel"),
    "location": _l("Ort"),
    "starts_at": _l("Beginn"),
    "ends_at": _l("Ende"),
    "is_default": _l("Standard"),
    **RULE_LABELS,
    "kind": _l("Art der Sitzung"),
    "notice_days": _l("Einberufungsfrist in Tagen"),
    "notice_form": _l("Art der Bekanntmachung"),
    "motion_days": _l("Antragsfrist in Tagen"),
    "extraordinary": _l("Außerordentlich"),
}
ELECTION_FIELDS: dict[str, str] = {
    "office_name": _l("Amt"),
    "by_election": _l("Nachwahl"),
    "term_starts_on": _l("Amtsbeginn"),
    "accepted": _l("Wahl angenommen"),
    "candidates": _l("Kandidaten"),
}
SEAT_FIELDS: dict[str, str] = {
    "person": _l("Person"),
    "short_name": _l("Rufname"),
    "function": _l("Funktion"),
    "active_from": _l("Von"),
    "active_to": _l("Bis"),
    "office": _l("Amt"),
    "kind": _l("Art der Besetzung"),
    "elected_on": _l("Gewählt am"),
    "elected_until": _l("Gewählt bis"),
}
OFFICE_FIELDS: dict[str, str] = {
    "name": _l("Name"),
    "seats_min": _l("Plätze mindestens"),
    "seats_max": _l("Plätze höchstens"),
    "in_committee": _l("Gehört zum Ausschuss"),
    "appointment": _l("Besetzung durch"),
    "term_years": _l("Amtsdauer in Jahren"),
    "is_chair": _l("Vorsitz"),
    "bylaw_ref": _l("Satzung"),
}
# Birthdays have no history on purpose (#596): they hold data of third persons that is deleted a
# year after the day, and a history of names would outlive that
APPOINTMENT_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "host": _l("Veranstalter"),
    "location": _l("Ort"),
    "starts_on": _l("Beginn (Tag)"),
    "ends_on": _l("Ende (Tag)"),
    "starts_at": _l("Beginn"),
    "ends_at": _l("Ende"),
    "meeting_point": _l("Treffpunkt"),
    "meeting_at": _l("Abfahrt"),
    "status": _l("Status"),
    "reply_sent": _l("Antwort verschickt"),
    "terms": _l("Bedingungen"),
    "note": _l("Notiz"),
}
# Without the text and the recipients: both may name third persons, a history would outlive them
LETTER_FIELDS: dict[str, str] = {
    "subject": _l("Betreff"),
    "place": _l("Ort"),
    "written_on": _l("Datum"),
    "signer": _l("Unterzeichnet von"),
    "signer_role": _l("Funktion"),
}
BYLAW_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "kind": _l("Art"),
    "sort": _l("Reihenfolge"),
}

MEETING_EVENTS = {
    # A line under the minutes was signed (#756); ``role``, ``person``, ``kind``, the checksum and,
    # for a person without an account, ``on_device_of`` name it
    "signed": _l("Unterschrieben"),
    "status": _l("Status geändert"),
    # A person's attendance set or removed, ``person`` and ``status`` name it
    "attendance": _l("Teilnahme geändert"),
    # Minutes opened again after closing; the reason is in the note
    "reopened": _l("Wieder geöffnet"),
    # The order of the sections or items changed
    "ordered": _l("Reihenfolge geändert"),
    # The agenda or minutes went to the committee by email (#599); ``recipients`` lists the names,
    # ``what`` is ``agenda`` or ``minutes``, ``attached`` tells whether a PDF went along
    "sent": _l("An den Ausschuss gesendet"),
}
ITEM_EVENTS = {
    "moved": _l("Verschoben"),
    "deferred": _l("Zurückgestellt"),
    # A project of the organisation was linked, unlinked or its state taken over (#772); ``id``
    # names it, never its title: the history is read without ``organisation.lesen``
    "project_linked": _l("Projekt verknüpft"),
    "project_unlinked": _l("Projekt gelöst"),
    "project_adopted": _l("Stand des Projekts übernommen"),
}
TOPIC_EVENTS = {
    "responsibles": _l("Zuständige geändert"),
    "scheduled": _l("Auf die Tagesordnung gesetzt"),
    "released": _l("Wieder offen"),
    "deferred": _l("Zurückgestellt"),
    "done": _l("Erledigt"),
}
DECISION_EVENTS = {
    "replaced": _l("Ersetzt"),
    # A project of the organisation was linked or unlinked (#772)
    "project_linked": _l("Projekt verknüpft"),
    "project_unlinked": _l("Projekt gelöst"),
    # The running number was given when the minutes were closed
    "numbered": _l("Nummer vergeben"),
}
TASK_EVENTS = {
    "status": _l("Status geändert"),
    "assigned": _l("Zuständigkeit geändert"),
    "handed_over": _l("Übergeben"),
}
TEMPLATE_EVENTS = {
    # The rubrics, their order, blocks or presets changed; the details list the rubric names
    "sections": _l("Rubriken geändert"),
    "copied": _l("Kopiert"),
    "from_meeting": _l("Aus Sitzung gespeichert"),
}
RUBRIC_EVENTS = {
    "responsibles": _l("Zuständige geändert"),
    "archived": _l("Archiviert"),
    "restored": _l("Wiederhergestellt"),
}
SEAT_EVENTS = {"ended": _l("Ausgeschieden")}
APPOINTMENT_EVENTS = {
    "status": _l("Status geändert"),
    "reply_sent": _l("Antwort verschickt"),
}
LETTER_EVENTS = {
    # The text, salutation or closing changed; the details do not hold them
    "text": _l("Text geändert"),
    "recipients": _l("Empfänger geändert"),
    "project": _l("Projekt geändert"),
    # Marked as sent; the PDF was stored and the letter is closed
    "mailed": _l("Als verschickt markiert"),
}
ELECTION_EVENTS = {
    # The result was taken over into the line-up of the offices (#755)
    "adopted": _l("In die Besetzung übernommen"),
}
BYLAW_EVENTS: dict[str, str] = {}
BYLAW_VERSION_EVENTS = {
    "status": _l("Status geändert"),
    # The outline was replaced; ``sections`` and ``paragraphs`` count what it holds, never the text
    "outline": _l("Gliederung geändert"),
}

MEETING_HISTORY_KIND = HistoryKind(
    MEETING_KIND,
    _l("Sitzung"),
    read_permission=READ,
    write_permission=RELEASE,
    events=MEETING_EVENTS,
    fields=MEETING_FIELDS,
    present=present_committee_event,
    # ``reopened`` also holds a status, but the page lists its lapsed signatures instead
    change_text=meeting_change,
    change_events=frozenset({"status"}),
    # Names nobody until ``meeting_history_kind`` gives the names the reader may see
    event_text=partial(meeting_event, None),
    find_objects=find_meetings,
)
ITEM_HISTORY_KIND = HistoryKind(
    ITEM_KIND,
    _l("Tagesordnungspunkt"),
    read_permission=CONFIDENTIAL,
    write_permission=RELEASE,
    events=ITEM_EVENTS,
    fields=ITEM_FIELDS,
    # Only the outcome is stored directly as ``[old, new]``
    change_text=item_change,
    change_events=frozenset({"updated", "deferred"}),
    find_objects=find_items,
)
TOPIC_HISTORY_KIND = HistoryKind(
    TOPIC_KIND,
    _l("Thema"),
    read_permission=CONFIDENTIAL,
    write_permission=RELEASE,
    events=TOPIC_EVENTS,
    fields=TOPIC_FIELDS,
    find_objects=named_in_group(CommitteeTopic.title, "/committee/topics/{}"),
)
DECISION_HISTORY_KIND = HistoryKind(
    DECISION_KIND,
    _l("Beschluss"),
    read_permission=CONFIDENTIAL,
    write_permission=RELEASE,
    events=DECISION_EVENTS,
    fields=DECISION_FIELDS,
    amounts=frozenset({"amount"}),
    present=present_committee_event,
    find_objects=find_decisions,
)
TASK_HISTORY_KIND = HistoryKind(
    TASK_KIND,
    _l("Aufgabe"),
    read_permission=CONFIDENTIAL,
    write_permission=RELEASE,
    events=TASK_EVENTS,
    fields=TASK_FIELDS,
    find_objects=find_tasks,
)
# Setup objects hold no confidential content, every reader of the minutes may read their history
RUBRIC_HISTORY_KIND = HistoryKind(
    RUBRIC_KIND,
    _l("Rubrik"),
    read_permission=READ,
    write_permission=TEMPLATES,
    events=RUBRIC_EVENTS,
    fields=RUBRIC_FIELDS,
    event_text=partial(rubric_event, ()),
    find_objects=find_rubrics,
)
TEMPLATE_HISTORY_KIND = HistoryKind(
    TEMPLATE_KIND,
    _l("Sitzungsvorlage"),
    read_permission=READ,
    write_permission=TEMPLATES,
    events=TEMPLATE_EVENTS,
    fields=TEMPLATE_FIELDS,
    present=present_committee_event,
    find_objects=named_in_group(
        CommitteeTemplate.name, "/committee/templates/{}", opens_with=TEMPLATES
    ),
)
OFFICE_HISTORY_KIND = HistoryKind(
    OFFICE_KIND,
    _l("Amt"),
    read_permission=READ,
    write_permission=TEMPLATES,
    events={},
    fields=OFFICE_FIELDS,
    labels={"appointment": APPOINTMENT_LABELS},
    find_objects=named_in_group(
        CommitteeOffice.name, "/committee/offices?history={}", opens_with=TEMPLATES
    ),
)
SEAT_HISTORY_KIND = HistoryKind(
    SEAT_KIND,
    _l("Besetzung"),
    read_permission=READ,
    write_permission=TEMPLATES,
    events=SEAT_EVENTS,
    fields=SEAT_FIELDS,
    labels={"kind": SEAT_KIND_LABELS},
    find_objects=find_seats,
)
APPOINTMENT_HISTORY_KIND = HistoryKind(
    APPOINTMENT_KIND,
    _l("Termin"),
    read_permission=READ,
    write_permission=WRITE,
    events=APPOINTMENT_EVENTS,
    fields=APPOINTMENT_FIELDS,
    find_objects=named_in_group(
        CommitteeAppointment.title, "/committee/appointments#appointment-{}"
    ),
)
ELECTION_HISTORY_KIND = HistoryKind(
    ELECTION_KIND,
    _l("Wahl"),
    read_permission=READ,
    write_permission=WRITE,
    events=ELECTION_EVENTS,
    fields=ELECTION_FIELDS,
    find_objects=find_elections,
)
LETTER_HISTORY_KIND = HistoryKind(
    LETTER_KIND,
    _l("Schreiben"),
    read_permission=READ,
    write_permission=WRITE,
    events=LETTER_EVENTS,
    fields=LETTER_FIELDS,
    find_objects=named_in_group(CommitteeLetter.subject, "/committee/letters/{}"),
)
# Drafts of regulations are for who maintains them; the history shows no text, but who changed what
BYLAW_HISTORY_KIND = HistoryKind(
    BYLAW_KIND,
    _l("Ordnung"),
    read_permission=TEMPLATES,
    write_permission=TEMPLATES,
    events=BYLAW_EVENTS,
    fields=BYLAW_FIELDS,
    find_objects=named_in_group(CommitteeBylaw.title, "/committee/bylaws/{}"),
)
BYLAW_VERSION_HISTORY_KIND = HistoryKind(
    BYLAW_VERSION_KIND,
    _l("Fassung einer Ordnung"),
    read_permission=TEMPLATES,
    write_permission=TEMPLATES,
    events=BYLAW_VERSION_EVENTS,
    fields={"label": _l("Name der Fassung")},
    find_objects=find_bylaw_versions,
)

HISTORY_KINDS = (
    MEETING_HISTORY_KIND,
    ITEM_HISTORY_KIND,
    TOPIC_HISTORY_KIND,
    DECISION_HISTORY_KIND,
    TASK_HISTORY_KIND,
    RUBRIC_HISTORY_KIND,
    TEMPLATE_HISTORY_KIND,
    SEAT_HISTORY_KIND,
    OFFICE_HISTORY_KIND,
    APPOINTMENT_HISTORY_KIND,
    ELECTION_HISTORY_KIND,
    LETTER_HISTORY_KIND,
    BYLAW_HISTORY_KIND,
    BYLAW_VERSION_HISTORY_KIND,
)


def meeting_history_kind(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> HistoryKind:
    """Gives the kind for the history page of a meeting, with the names it may show (#1265).

    :param db: Database session.
    :param ctx: Group context.
    :param meeting: The meeting.
    :return: The kind; for a general meeting without names, its page counts heads only.
    :raises HTTPException: 404 when the group has no such history, 403 without the permission.
    """
    kind = history_kind_for(ctx, MEETING_KIND)
    if meeting.kind == MeetingKind.GENERAL_ASSEMBLY:
        return kind
    people = names_of_meetings(db, meeting.group_id, [meeting.id])[meeting.id]
    return replace(kind, event_text=partial(meeting_event, people))


def rubric_history_kind(db: Session, ctx: GroupContext) -> HistoryKind:
    """Gives the kind for the history page of a rubric, with the names it may show (#1265).

    :param db: Database session.
    :param ctx: Group context.
    :return: The kind; only members are responsible, so only their names show.
    :raises HTTPException: 404 when the group has no such history, 403 without the permission.
    """
    kind = history_kind_for(ctx, RUBRIC_KIND)
    return replace(kind, event_text=partial(rubric_event, known_people(db, ctx.group.id)))
