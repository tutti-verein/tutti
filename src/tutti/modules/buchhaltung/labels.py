# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names of the fixed values of the bookkeeping as the pages show them (#693)."""

from babel.dates import get_month_names

from tutti.i18n import _l, current_language, lazy_pgettext
from tutti.models import (
    AccountingDocumentKind,
    BankFileFormat,
    BankTransactionStatus,
    CostCenterKind,
    DonationKind,
    DonationOrigin,
    DonationReceiptKind,
    EntryDirection,
    EntryStatus,
    ExpenseStatus,
    FiscalYearStatus,
    LedgerKind,
    MoneyAccountKind,
    NoticeKind,
    ProposalStatus,
    ProposalTopic,
    ReceiptMail,
    RecurringRhythm,
    Sphere,
    VatStatus,
)
from tutti.modules.buchhaltung.budget_figures import BudgetState

LEDGER_KINDS = {
    LedgerKind.INCOME: _l("Einnahmen"),
    LedgerKind.EXPENSE: lazy_pgettext("money", "Ausgaben"),
    LedgerKind.ASSET: _l("Anschaffungen"),
    LedgerKind.MONEY: _l("Geldkonten"),
    LedgerKind.TRANSIT: _l("Durchlaufende Posten"),
    LedgerKind.TAX: _l("Umsatzsteuer-Zahlungen"),
}
SPHERES = {
    Sphere.IDEAL: _l("Ideeller Bereich"),
    Sphere.ASSET_MANAGEMENT: _l("Vermögensverwaltung"),
    Sphere.PURPOSE_BUSINESS: _l("Zweckbetrieb"),
    Sphere.COMMERCIAL: _l("Wirtschaftlicher Geschäftsbetrieb"),
}
MONEY_KINDS = {
    MoneyAccountKind.BANK: _l("Bankkonto"),
    MoneyAccountKind.CASH: _l("Barkasse"),
    MoneyAccountKind.PAYPAL: "PayPal",
    MoneyAccountKind.OTHER: _l("Anderes Geldkonto"),
}
MONEY_ICONS = {
    MoneyAccountKind.BANK: "bank",
    MoneyAccountKind.CASH: "cash-coin",
    MoneyAccountKind.PAYPAL: "paypal",
    MoneyAccountKind.OTHER: "wallet2",
}
CENTER_KINDS = {
    CostCenterKind.GROUP: _l("Gruppen"),
    CostCenterKind.PROJECT: _l("Projekte"),
    CostCenterKind.CUSTOM: _l("Eigene Kostenstellen"),
}
DIRECTIONS = {
    EntryDirection.OUT: lazy_pgettext("money", "Ausgabe"),
    EntryDirection.IN: _l("Einnahme"),
    EntryDirection.TRANSFER: _l("Umbuchung"),
}
# The two sides of a budget and of a report
SIDES = {
    EntryDirection.IN: _l("Einnahmen"),
    EntryDirection.OUT: lazy_pgettext("money", "Ausgaben"),
}
BUDGET_STATES = {
    BudgetState.OK: _l("im Plan"),
    BudgetState.WARNING: _l("fast aufgebraucht"),
    BudgetState.OVER: _l("überzogen"),
}
# The colour is never the only sign, each state has its word and its icon
BUDGET_BADGES = {
    BudgetState.OK: ("ok", "check-circle"),
    BudgetState.WARNING: ("warn", "exclamation-circle"),
    BudgetState.OVER: ("danger", "exclamation-triangle"),
}
# How close the commercial income is to the limit of the taxation (#703)
LIMIT_STATES = {
    "ok": _l("unter der Grenze"),
    "warning": _l("nah an der Grenze"),
    "exceeded": _l("über der Grenze"),
}
LIMIT_BADGES = {
    "ok": ("ok", "check-circle"),
    "warning": ("warn", "exclamation-circle"),
    "exceeded": ("danger", "exclamation-triangle"),
}
ENTRY_STATUSES = {
    EntryStatus.BOOKED: _l("gebucht"),
    EntryStatus.DRAFT: _l("Entwurf"),
}
DOCUMENT_KINDS = {
    AccountingDocumentKind.INVOICE: _l("Rechnung"),
    AccountingDocumentKind.RECEIPT: _l("Quittung"),
    AccountingDocumentKind.BANK_STATEMENT: _l("Kontoauszug"),
    AccountingDocumentKind.CASH_COUNT: _l("Zählprotokoll"),
    AccountingDocumentKind.DONATION: _l("Spende"),
    AccountingDocumentKind.OTHER: _l("Sonstiges"),
}
VAT_STATUSES = {
    VatStatus.SMALL_BUSINESS: _l("Kleinunternehmer (§ 19 UStG)"),
    VatStatus.STANDARD: _l("Regelbesteuerung (Umsatzsteuer ausweisen)"),
}
YEAR_STATUSES = {
    FiscalYearStatus.OPEN: _l("offen"),
    FiscalYearStatus.CLOSED: _l("abgeschlossen"),
}
RHYTHMS = {
    RecurringRhythm.MONTHLY: _l("Jeden Monat"),
    RecurringRhythm.QUARTERLY: _l("Alle drei Monate"),
    RecurringRhythm.HALF_YEARLY: _l("Jedes halbe Jahr"),
    RecurringRhythm.YEARLY: _l("Jedes Jahr"),
}
BANK_FORMATS = {
    BankFileFormat.CAMT: "CAMT.053",
    BankFileFormat.CSV: "CSV",
}
TRANSACTION_STATUSES = {
    BankTransactionStatus.OPEN: _l("offen"),
    BankTransactionStatus.MATCHED: _l("zugeordnet"),
    BankTransactionStatus.BOOKED: _l("gebucht"),
}
# How sure a suggestion is, by ``Suggestion.level``
SUGGESTION_LEVELS = {
    "sure": _l("passt sehr gut"),
    "likely": _l("passt wahrscheinlich"),
    "possible": _l("Betrag passt"),
}
TOPICS = {
    ProposalTopic.SCORE_PURCHASE: _l("Kauf von Noten"),
    ProposalTopic.ITEM_PURCHASE: _l("Kauf im Inventar"),
    ProposalTopic.REPAIR: _l("Wartung und Reparatur"),
    ProposalTopic.CASH_DESK: _l("Einnahmen einer Festkasse"),
    ProposalTopic.EXPENSE: _l("Auslagen der Mitglieder"),
    ProposalTopic.MEMBERSHIP_FEE: _l("Mitgliedsbeiträge"),
}

PROPOSAL_STATUSES = {
    ProposalStatus.OPEN: _l("offen"),
    ProposalStatus.CHANGED: _l("geändert"),
    ProposalStatus.ACCEPTED: _l("übernommen"),
    ProposalStatus.REJECTED: _l("abgelehnt"),
}
EXPENSE_STATUSES = {
    ExpenseStatus.SUBMITTED: _l("Eingereicht"),
    ExpenseStatus.QUESTION: _l("Rückfrage"),
    ExpenseStatus.SECOND_APPROVAL: _l("Zweite Freigabe offen"),
    ExpenseStatus.APPROVED: _l("Freigegeben"),
    ExpenseStatus.HANDED_OVER: _l("In Zahlung"),
    ExpenseStatus.REIMBURSED: _l("Erstattet"),
    ExpenseStatus.REJECTED: _l("Abgelehnt"),
    ExpenseStatus.DONATED: _l("Gespendet"),
}
# Colour of the badge: what waits for somebody stands out
EXPENSE_BADGES = {
    ExpenseStatus.SUBMITTED: "accent",
    ExpenseStatus.QUESTION: "warn",
    ExpenseStatus.SECOND_APPROVAL: "accent",
    ExpenseStatus.APPROVED: "ok",
    ExpenseStatus.HANDED_OVER: "ok",
    ExpenseStatus.REIMBURSED: "muted",
    ExpenseStatus.REJECTED: "danger",
    ExpenseStatus.DONATED: "muted",
}
DONATION_KINDS = {
    DonationKind.MONEY: _l("Geldspende"),
    DonationKind.IN_KIND: _l("Sachspende"),
    DonationKind.EXPENSE_WAIVER: _l("Verzicht auf Erstattung"),
}
# Where a thing comes from; the receipt has to say it
DONATION_ORIGINS = {
    DonationOrigin.PRIVATE: _l("Privatvermögen"),
    DonationOrigin.BUSINESS: _l("Betriebsvermögen"),
    DonationOrigin.UNKNOWN: _l("Keine Angabe trotz Nachfrage"),
}
# Keys of ``donations.DonationState``
DONATION_STATES = {
    "unbooked": _l("Buchung fehlt"),
    "open": _l("Noch nicht bestätigt"),
    "confirmed": _l("Bestätigt"),
    "reversed": _l("Bestätigt, Buchung fehlt"),
}
DONATION_BADGES = {
    "unbooked": "warn",
    "open": "accent",
    "confirmed": "ok",
    "reversed": "danger",
}
RECEIPT_KINDS = {
    DonationReceiptKind.MONEY: _l("Geldzuwendung"),
    DonationReceiptKind.IN_KIND: _l("Sachzuwendung"),
    DonationReceiptKind.COLLECTIVE: _l("Sammelbestätigung"),
}
RECEIPT_MAILS = {
    ReceiptMail.NONE: _l("Nicht verschickt"),
    ReceiptMail.QUEUED: _l("Wird verschickt"),
    ReceiptMail.SENT: _l("Per E-Mail verschickt"),
    ReceiptMail.FAILED: _l("E-Mail nicht zugestellt"),
}
NOTICE_KINDS = {
    NoticeKind.EXEMPTION: _l("Freistellungsbescheid"),
    NoticeKind.ASSESSMENT: _l("Anlage zum Körperschaftsteuerbescheid"),
    NoticeKind.STATUTES: _l("Feststellung nach § 60a AO"),
}

# Keys of ``todo.TaskKind``
TASKS = {
    "audit_questions": _l("Rückfragen der Kassenprüfer"),
    "audit_answers": _l("Antworten auf deine Rückfragen"),
    "open_expenses": _l("Offene Auslagen"),
    "expenses_to_pay": _l("Auslagen zu zahlen"),
    "open_proposals": _l("Offene Vorschläge"),
    "changed_proposals": _l("Nach dem Buchen geändert"),
    "open_bank_transactions": _l("Offene Kontoumsätze"),
    "unlinked_documents": _l("Belege ohne Buchung"),
    "drafts": _l("Entwürfe"),
    "entries_without_document": _l("Buchungen ohne Beleg"),
    "blocked_recurring_entries": _l("Wiederkehrende ohne Entwurf"),
    "overdue_months": _l("Monate festzuschreiben"),
}


def month_names() -> list[str]:
    """Names the months in the language of the request.

    :return: Twelve names, January first.
    """
    names = get_month_names("wide", context="stand-alone", locale=current_language())
    return [names[month] for month in range(1, 13)]
