# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects the bookkeeping writes to the history (#692).

Entry, receipt, expense claim (#699) and donation (#700).

Every change of an entry is recorded with the old and the new value (rule of the milestone); the
lines are written as readable text. The books belong to the account, so the history is read over
all its groups; an event is stored with the leading group of the moment. The log that proves the
books were not changed after locking is a table of its own (#695). No bank data goes in here.
"""

from collections.abc import Collection, Mapping
from dataclasses import replace
from functools import partial
from typing import Any

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.change_text import amount_words, event_lines
from tutti.history.kinds import HistoryKind
from tutti.history.people import known_people, person_words
from tutti.history.service import history_kind_for
from tutti.i18n import N_, _, _l
from tutti.models import AccountingExpenseClaim
from tutti.modules.buchhaltung.access import READ, WRITE
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history_objects import (
    find_documents,
    find_donations,
    find_entries,
    find_expenses,
)

ENTRY_KIND = "buchhaltung.entry"
DOCUMENT_KIND = "buchhaltung.document"
DONATION_KIND = "buchhaltung.donation"

ENTRY_FIELDS = {
    "number": _l("Belegnummer"),
    "booked_on": _l("Buchungsdatum"),
    "document_date": _l("Belegdatum"),
    "service_date": _l("Leistungsdatum"),
    "document_number": _l("Eigene Nummer"),
    "external_reference": _l("Rechnungsnummer"),
    "counterparty": _l("Zahlungspartner"),
    "text": _l("Buchungstext"),
    "money_account": _l("Geldkonto"),
    "transfer_money_account": _l("Ziel der Umbuchung"),
    "direction": _l("Richtung"),
    "amount": _l("Betrag"),
    "no_document_reason": _l("Begründung ohne Beleg"),
    "lines": _l("Aufteilung"),
    "documents": _l("Belege"),
}
DOCUMENT_FIELDS = {
    "filename": _l("Dateiname"),
    "kind": _l("Art"),
    "document_date": _l("Belegdatum"),
    "amount": _l("Betrag"),
    "issuer": _l("Aussteller"),
}
EXPENSE_FIELDS = {
    "amount": _l("Betrag"),
    "spent_on": _l("Belegdatum"),
    "purpose": _l("Zweck"),
    "cost_center": _l("Kostenstelle"),
    "donate": _l("Verzicht als Spende"),
    "filename": _l("Beleg"),
    "bank_data": _l("Bankverbindung"),
}
DONATION_FIELDS = {
    "donor": _l("Spender"),
    "kind": _l("Art"),
    "amount": _l("Betrag"),
    "donated_on": _l("Tag der Zuwendung"),
    "purpose": _l("Zweck"),
    "entry": _l("Buchung"),
    "description": _l("Beschreibung"),
    "age": _l("Alter"),
    "condition": _l("Zustand"),
    "purchase_price": _l("Kaufpreis"),
    "origin": _l("Herkunft"),
    "valuation": _l("Wertermittlung"),
    "document": _l("Beleg"),
}
# Settings of the donation receipts; only the audit log keeps their changes, not the history
DONATION_SETUP_FIELDS = {
    "club_name": _l("Name wie in der Satzung"),
    "street": _l("Straße und Hausnummer"),
    "postal_code": _l("PLZ"),
    "city": _l("Ort"),
    "notice_kind": _l("Bescheid"),
    "notice_date": _l("Datum des Bescheids"),
    "notice_period": _l("Letzter Zeitraum"),
    "purposes": _l("Begünstigte Zwecke"),
    "fees_deductible": _l("Auch Mitgliedsbeiträge sind steuerlich abziehbar"),
    "machine_reported_on": _l("Dem Finanzamt angezeigt am"),
    "signer": _l("Wer unterschreibt"),
}


def entry_event(event: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Words what an entry was entered or deleted with and which amount the bank showed (#1265).

    :param event: What happened.
    :param data: Stored details.
    :return: Label and text of each line; none for other events.
    """
    if event not in ("created", "deleted", "bank_matched"):
        return []
    return event_lines(
        (_("Betrag"), data.get("amount"), amount_words),
        (_("Buchungstext"), data.get("text"), str),
    )


def document_event(event: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Words which file a receipt was entered or deleted with (#1265).

    :param event: What happened.
    :param data: Stored details.
    :return: Label and text of each line; none for other events.
    """
    if event not in ("created", "deleted"):
        return []
    return event_lines((_("Dateiname"), data.get("filename"), str))


def expense_event(
    people: Collection[str], event: str, data: Mapping[str, Any]
) -> list[tuple[str, str]]:
    """Words the steps of a claim with what they were about (#1265).

    :param people: Names the reader may see.
    :param event: What happened.
    :param data: Details from ``present_expense``; they never hold bank data.
    :return: Label and text of each line; none for events the common template words.
    """
    if event not in ("created", "deleted", "approved", "approved_second", "reimbursed"):
        return []
    return event_lines(
        (_("Betrag"), data.get("amount"), amount_words),
        # Only set when somebody else entered it
        (_("Mitglied"), data.get("for"), person_words(people)),
        (_("Sachkonto"), data.get("ledger"), str),
    )


def expense_history_kind(
    db: Session, ctx: GroupContext, claim: AccountingExpenseClaim
) -> HistoryKind:
    """Gives the kind for the history page of a claim, with the names it may show (#1265).

    :param db: Database session.
    :param ctx: Group context.
    :param claim: The claim.
    :return: The kind.
    :raises HTTPException: 404 when the group has no such history, 403 without the permission.
    """
    people = known_people(db, ctx.group.id) | {claim.member_name}
    kind = history_kind_for(ctx, EXPENSE_KIND)
    return replace(kind, event_text=partial(expense_event, people))


def present_expense(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Prepares an event of an expense claim for the page and the API.

    :param event: What happened.
    :param data: Details as they were stored; they never hold bank data.
    :return: Details the common template shows: ``changes`` or one ``part`` with its amount.
    """
    shown = dict(data)
    if event == "updated" and shown.pop("bank_data", False):
        shown["changes"] = {**shown.get("changes", {}), "bank_data": ["", _("geändert")]}
    elif event == "created":
        shown["name"] = data.get("for", "")
    else:
        shown["part"] = next(
            (
                data[key]
                for key in ("question", "answer", "reason", "reference", "ledger")
                if data.get(key)
            ),
            "",
        )
    return shown


ENTRY_HISTORY_KIND = HistoryKind(
    key=ENTRY_KIND,
    label=_l("Buchung"),
    read_permission=READ,
    write_permission=WRITE,
    fields=ENTRY_FIELDS,
    event_text=entry_event,
    amounts=frozenset({"amount"}),
    events={
        "booked": N_("Gebucht"),
        "taken_over": N_("Aus einem anderen Programm übernommen"),
        "locked": N_("Festgeschrieben"),
        "reversed": N_("Storniert"),
        "bank_matched": N_("Kontoumsatz zugeordnet"),
        "bank_released": N_("Zuordnung zum Kontoumsatz gelöst"),
    },
    core_events=("created", "updated", "deleted", "correction"),
    of_account=True,
    find_objects=find_entries,
)
DOCUMENT_HISTORY_KIND = HistoryKind(
    key=DOCUMENT_KIND,
    label=_l("Beleg"),
    read_permission=READ,
    write_permission=WRITE,
    fields=DOCUMENT_FIELDS,
    event_text=document_event,
    amounts=frozenset({"amount"}),
    core_events=("created", "updated", "deleted", "correction"),
    of_account=True,
    find_objects=find_documents,
)
# Not registered: these changes are only in the audit log
DONATION_SETUP_KIND = HistoryKind(
    key="buchhaltung.books",
    label=_l("Angaben für Zuwendungsbestätigungen"),
    read_permission=READ,
    write_permission=WRITE,
    fields=DONATION_SETUP_FIELDS,
)
EXPENSE_HISTORY_KIND = HistoryKind(
    key=EXPENSE_KIND,
    label=_l("Auslage"),
    read_permission=READ,
    write_permission=WRITE,
    fields=EXPENSE_FIELDS,
    amounts=frozenset({"amount"}),
    events={
        "asked": N_("Rückfrage gestellt"),
        "answered": N_("Rückfrage beantwortet"),
        "approved": N_("Freigegeben"),
        "approved_second": N_("Zweite Freigabe"),
        "approval_taken_back": N_("Freigabe zurückgenommen"),
        "rejected": N_("Abgelehnt"),
        "handed_over": N_("In Zahlungsdatei"),
        "taken_out": N_("Aus Zahlungsdatei genommen"),
        "reimbursed": N_("Erstattet"),
        "reopened": N_("Erstattung zurückgenommen"),
    },
    present=present_expense,
    # Names nobody until ``expense_history_kind`` gives the names the reader may see
    event_text=partial(expense_event, ()),
    core_events=("created", "updated", "deleted", "correction"),
    of_account=True,
    find_objects=find_expenses,
)
DONATION_HISTORY_KIND = HistoryKind(
    key=DONATION_KIND,
    label=_l("Spende"),
    read_permission=READ,
    write_permission=WRITE,
    fields=DONATION_FIELDS,
    amounts=frozenset({"amount", "purchase_price"}),
    events={
        "receipt_issued": N_("Zuwendungsbestätigung ausgestellt"),
        "receipt_cancelled": N_("Zuwendungsbestätigung storniert"),
        "receipt_mailed": N_("Zuwendungsbestätigung verschickt"),
        "receipt_mail_failed": N_("Zuwendungsbestätigung nicht zugestellt"),
    },
    core_events=("created", "updated", "deleted", "correction"),
    of_account=True,
    find_objects=find_donations,
)
