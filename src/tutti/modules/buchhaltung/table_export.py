# SPDX-License-Identifier: AGPL-3.0-or-later
"""The module Buchhaltung in the table export: the books of the club as tables (#692, #728).

The books belong to the account and run in one group, so the account export holds them once, in the
folder of the leading group. Every table starts with ``accounting_``; ``docs/export.md`` documents
every column (``tests/test_export_docs.py``). Rules as everywhere: a row has its ``id``, a
reference is ``<x>_id`` plus the readable name beside it, each table is read with one query.

The receipts travel along below ``buchhaltung/documents/``, also those that lie in another module.
Left out on purpose: every IBAN, of a bank account and of a transaction (a secret, only whether
there is one and its last digits), the keys in the file store, the hash that finds a transaction
again, and what only the offline sync of the apps needs: change numbers and deletion
records (``AccountingSyncDeletion``).
"""

import json
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
)
from tutti.groups.table_helpers import enum_text, stored_file_path
from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonationSettings,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingPayoutDetails,
    AccountingProposal,
    AccountingProposalAccount,
    AccountingProposalLine,
    AccountingRecurringEntry,
    AccountingRecurringLine,
    AccountingSettings,
    AccountingVatPeriod,
    Group,
    PlanningProject,
    User,
)
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.audit_report import file_name
from tutti.modules.buchhaltung.audits import label_of
from tutti.modules.buchhaltung.documents import document_file_key
from tutti.modules.buchhaltung.expiry import retain_until

_TEXT = ColumnKind.TEXT
_INT = ColumnKind.INT
_DECIMAL = ColumnKind.DECIMAL
_BOOL = ColumnKind.BOOL
_DATE = ColumnKind.DATE
_DATETIME = ColumnKind.DATETIME
_ID = ColumnKind.ID

_STAMPS = (
    ExportColumn("created_at", "Angelegt am", _DATETIME),
    ExportColumn("updated_at", "Geändert am", _DATETIME),
)

SETTINGS_SCHEMA = TableSchema(
    "accounting_settings",
    "Einstellungen",
    (
        ExportColumn("fiscal_year_start_month", "Geschäftsjahr beginnt im Monat", _INT),
        ExportColumn("nonprofit", "Gemeinnützig", _BOOL),
        ExportColumn("tax_number", "Steuernummer", _TEXT),
        ExportColumn("tax_office", "Finanzamt", _TEXT),
        ExportColumn("datev_consultant_number", "DATEV-Beraternummer", _TEXT),
        ExportColumn("datev_client_number", "DATEV-Mandantennummer", _TEXT),
        ExportColumn("account_number_length", "Länge der Kontonummern", _INT),
        ExportColumn("chart", "Kontenrahmen", _TEXT),
        ExportColumn("locked_until", "Festgeschrieben bis", _DATE),
        ExportColumn("second_approval_from", "Zweite Freigabe ab", _DECIMAL),
        ExportColumn("expense_sheet_note", "Hinweis auf dem Auslagen-Vordruck", _TEXT),
        ExportColumn("expense_sheet_footer", "Fußzeile des Auslagen-Vordrucks", _TEXT),
        ExportColumn("expenses_told_on", "Kassier zuletzt erinnert am", _DATE),
        ExportColumn("last_claim_number", "Letzte Nummer einer Auslage", _INT),
        ExportColumn("integrity_checked_at", "Zuletzt geprüft am", _DATETIME),
        ExportColumn("integrity_findings", "Befund der letzten Prüfung (JSON)", _TEXT),
        *_STAMPS,
    ),
)
VAT_PERIODS_SCHEMA = TableSchema(
    "accounting_vat_periods",
    "Umsatzsteuerstatus",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("valid_from", "Gültig ab", _DATE),
        ExportColumn("status", "Status", _TEXT),
        *_STAMPS,
    ),
)
FISCAL_YEARS_SCHEMA = TableSchema(
    "accounting_fiscal_years",
    "Geschäftsjahre",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("starts_on", "Beginn", _DATE),
        ExportColumn("ends_on", "Ende", _DATE),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("closed_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("closed_by_id", "Abgeschlossen von (ID)", _ID),
        ExportColumn("closed_by_name", "Abgeschlossen von", _TEXT),
        ExportColumn("last_number", "Letzte Belegnummer", _INT),
        ExportColumn("retain_until", "Aufbewahren bis", _DATE),
        *_STAMPS,
    ),
)
LEDGER_GROUPS_SCHEMA = TableSchema(
    "accounting_ledger_groups",
    "Kontengruppen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("direction", "Richtung", _TEXT),
        ExportColumn("position", "Reihenfolge", _INT),
        ExportColumn("name", "Name", _TEXT),
        *_STAMPS,
    ),
)
LEDGER_ACCOUNTS_SCHEMA = TableSchema(
    "accounting_ledger_accounts",
    "Kontenplan",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("number", "Kontonummer", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("sphere", "Bereich", _TEXT),
        ExportColumn("default_tax_key", "Üblicher Steuerschlüssel", _TEXT),
        ExportColumn("ledger_group_id", "Kontengruppe (ID)", _ID),
        ExportColumn("ledger_group_name", "Kontengruppe", _TEXT),
        ExportColumn("from_chart", "Aus dem Kontenrahmen", _BOOL),
        ExportColumn("archived", "Archiviert", _BOOL),
        *_STAMPS,
    ),
)
PROPOSAL_ACCOUNTS_SCHEMA = TableSchema(
    "accounting_proposal_accounts",
    "Konten für Vorschläge",
    (
        ExportColumn("topic", "Anlass", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        *_STAMPS,
    ),
)
MONEY_ACCOUNTS_SCHEMA = TableSchema(
    "accounting_money_accounts",
    "Geldkonten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("csv_mapping", "Spalten der CSV-Dateien (JSON)", _TEXT),
        ExportColumn("archived", "Archiviert", _BOOL),
        *_STAMPS,
    ),
)
OPENING_BALANCES_SCHEMA = TableSchema(
    "accounting_opening_balances",
    "Anfangsbestände",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("fiscal_year_id", "Geschäftsjahr (ID)", _ID),
        ExportColumn("fiscal_year_name", "Geschäftsjahr", _TEXT),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        *_STAMPS,
    ),
)
COST_CENTERS_SCHEMA = TableSchema(
    "accounting_cost_centers",
    "Kostenstellen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("code", "Kürzel", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("group_id", "Gruppe (ID)", _ID),
        ExportColumn("group_name", "Gruppe", _TEXT),
        ExportColumn("planning_project_id", "Projekt (ID)", _ID),
        ExportColumn("planning_project_name", "Projekt", _TEXT),
        ExportColumn("archived", "Archiviert", _BOOL),
        *_STAMPS,
    ),
)
BUDGET_LINES_SCHEMA = TableSchema(
    "accounting_budget_lines",
    "Budget",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("fiscal_year_id", "Geschäftsjahr (ID)", _ID),
        ExportColumn("fiscal_year_name", "Geschäftsjahr", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("ledger_group_id", "Kontengruppe (ID)", _ID),
        ExportColumn("ledger_group_name", "Kontengruppe", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        ExportColumn("amount", "Geplanter Betrag", _DECIMAL),
        ExportColumn("note", "Notiz", _TEXT),
        *_STAMPS,
    ),
)
DOCUMENTS_SCHEMA = TableSchema(
    "accounting_documents",
    "Belege",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("filename", "Dateiname", _TEXT),
        ExportColumn("file", "Datei im Archiv", _TEXT),
        ExportColumn("content_type", "Dateityp", _TEXT),
        ExportColumn("size", "Größe in Byte", _INT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("file_error_at", "Datei beschädigt seit", _DATETIME),
        ExportColumn("from_other_module", "Liegt in einem anderen Modul", _BOOL),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("document_date", "Belegdatum", _DATE),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("issuer", "Aussteller", _TEXT),
        ExportColumn("datev_guid", "DATEV-Kennung", _ID),
        ExportColumn("uploaded_by_id", "Hochgeladen von (ID)", _ID),
        ExportColumn("uploaded_by_name", "Hochgeladen von", _TEXT),
        *_STAMPS,
    ),
)
ENTRIES_SCHEMA = TableSchema(
    "accounting_entries",
    "Buchungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("display_number", "Belegnummer", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("fiscal_year_id", "Geschäftsjahr (ID)", _ID),
        ExportColumn("fiscal_year_name", "Geschäftsjahr", _TEXT),
        ExportColumn("number", "Laufende Nummer", _INT),
        ExportColumn("booked_on", "Buchungsdatum", _DATE),
        ExportColumn("document_date", "Belegdatum", _DATE),
        ExportColumn("service_date", "Leistungsdatum", _DATE),
        ExportColumn("document_number", "Eigene Nummer", _TEXT),
        ExportColumn("external_reference", "Rechnungsnummer", _TEXT),
        ExportColumn("counterparty", "Zahlungspartner", _TEXT),
        ExportColumn("text", "Buchungstext", _TEXT),
        ExportColumn("no_document_reason", "Begründung ohne Beleg", _TEXT),
        ExportColumn("direction", "Richtung", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("transfer_money_account_id", "Ziel der Umbuchung (ID)", _ID),
        ExportColumn("transfer_money_account_name", "Ziel der Umbuchung", _TEXT),
        ExportColumn("reversal_of_id", "Storno von (ID)", _ID),
        ExportColumn("reversal_of_number", "Storno von", _TEXT),
        ExportColumn("recurring_entry_id", "Wiederkehrende Buchung (ID)", _ID),
        ExportColumn("recurring_entry_name", "Wiederkehrende Buchung", _TEXT),
        ExportColumn("recurring_on", "Termin der wiederkehrenden Buchung", _DATE),
        ExportColumn("booked_at", "Gebucht am", _DATETIME),
        ExportColumn("booked_by_id", "Gebucht von (ID)", _ID),
        ExportColumn("booked_by_name", "Gebucht von", _TEXT),
        ExportColumn("locked_at", "Festgeschrieben am", _DATETIME),
        ExportColumn("exported_at", "An DATEV übergeben am", _DATETIME),
        ExportColumn("version", "Version", _INT),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        *_STAMPS,
    ),
)
ENTRY_LINES_SCHEMA = TableSchema(
    "accounting_entry_lines",
    "Buchungszeilen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Belegnummer", _TEXT),
        ExportColumn("position", "Zeile", _INT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("ledger_account_name", "Name des Sachkontos", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        ExportColumn("sphere", "Bereich", _TEXT),
        ExportColumn("tax_key", "Steuerschlüssel", _TEXT),
        ExportColumn("tax_rate", "Steuersatz in Prozent", _DECIMAL),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("net_amount", "Netto", _DECIMAL),
        ExportColumn("tax_amount", "Steuer", _DECIMAL),
        ExportColumn("text", "Text", _TEXT),
        *_STAMPS,
    ),
)
ENTRY_DOCUMENTS_SCHEMA = TableSchema(
    "accounting_entry_documents",
    "Belege der Buchungen",
    (
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Belegnummer", _TEXT),
        ExportColumn("document_id", "Beleg (ID)", _ID),
        ExportColumn("document_name", "Dateiname des Belegs", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)
PROPOSALS_SCHEMA = TableSchema(
    "accounting_proposals",
    "Buchungsvorschläge",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("source_kind", "Art der Quelle", _TEXT),
        ExportColumn("source_id", "Quelle (ID)", _ID),
        ExportColumn("group_id", "Gruppe (ID)", _ID),
        ExportColumn("group_name", "Gruppe", _TEXT),
        ExportColumn("direction", "Richtung", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("occurred_on", "Datum", _DATE),
        ExportColumn("text", "Text", _TEXT),
        ExportColumn("counterparty", "Zahlungspartner", _TEXT),
        ExportColumn("external_reference", "Rechnungsnummer", _TEXT),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("document_id", "Beleg (ID)", _ID),
        ExportColumn("document_name", "Dateiname des Belegs", _TEXT),
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Belegnummer", _TEXT),
        ExportColumn("reason", "Grund der Ablehnung", _TEXT),
        ExportColumn("withdrawn", "Quelle entfallen", _BOOL),
        ExportColumn("decided_at", "Entschieden am", _DATETIME),
        ExportColumn("decided_by_id", "Entschieden von (ID)", _ID),
        ExportColumn("decided_by_name", "Entschieden von", _TEXT),
        *_STAMPS,
    ),
)
PROPOSAL_LINES_SCHEMA = TableSchema(
    "accounting_proposal_lines",
    "Zeilen der Vorschläge",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("proposal_id", "Vorschlag (ID)", _ID),
        ExportColumn("position", "Zeile", _INT),
        ExportColumn("text", "Text", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        ExportColumn("sphere", "Bereich", _TEXT),
        ExportColumn("tax_key", "Steuerschlüssel", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        *_STAMPS,
    ),
)
RECURRING_SCHEMA = TableSchema(
    "accounting_recurring_entries",
    "Wiederkehrende Buchungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("rhythm", "Rhythmus", _TEXT),
        ExportColumn("next_on", "Nächster Termin", _DATE),
        ExportColumn("due_day", "Tag im Monat", _INT),
        ExportColumn("ends_on", "Letzter Tag", _DATE),
        ExportColumn("paused", "Pausiert", _BOOL),
        ExportColumn("direction", "Richtung", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("transfer_money_account_id", "Ziel der Umbuchung (ID)", _ID),
        ExportColumn("transfer_money_account_name", "Ziel der Umbuchung", _TEXT),
        ExportColumn("counterparty", "Zahlungspartner", _TEXT),
        ExportColumn("text", "Buchungstext", _TEXT),
        ExportColumn("no_document_reason", "Begründung ohne Beleg", _TEXT),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        *_STAMPS,
    ),
)
RECURRING_LINES_SCHEMA = TableSchema(
    "accounting_recurring_lines",
    "Zeilen der wiederkehrenden Buchungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("recurring_entry_id", "Wiederkehrende Buchung (ID)", _ID),
        ExportColumn("position", "Zeile", _INT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        ExportColumn("sphere", "Bereich", _TEXT),
        ExportColumn("tax_key", "Steuerschlüssel", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("text", "Text", _TEXT),
        *_STAMPS,
    ),
)
BANK_IMPORTS_SCHEMA = TableSchema(
    "accounting_bank_imports",
    "Eingelesene Kontoauszüge",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("document_id", "Beleg (ID)", _ID),
        ExportColumn("document_name", "Beleg", _TEXT),
        ExportColumn("file_format", "Format", _TEXT),
        ExportColumn("starts_on", "Erster Tag", _DATE),
        ExportColumn("ends_on", "Letzter Tag", _DATE),
        ExportColumn("opening_balance", "Anfangssaldo", _DECIMAL),
        ExportColumn("closing_balance", "Endsaldo", _DECIMAL),
        ExportColumn("turnover", "Summe der Umsätze", _DECIMAL),
        ExportColumn("transaction_count", "Umsätze", _INT),
        ExportColumn("duplicate_count", "Davon schon bekannt", _INT),
        ExportColumn("ignored_count", "Ausgelassene Zeilen", _INT),
        ExportColumn("created_by_id", "Eingelesen von (ID)", _ID),
        ExportColumn("created_by_name", "Eingelesen von", _TEXT),
        ExportColumn("created_at", "Eingelesen am", _DATETIME),
    ),
)
BANK_TRANSACTIONS_SCHEMA = TableSchema(
    "accounting_bank_transactions",
    "Umsätze der Kontoauszüge",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("import_id", "Import (ID)", _ID),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("position", "Zeile", _INT),
        ExportColumn("booked_on", "Buchungstag", _DATE),
        ExportColumn("value_date", "Wertstellung", _DATE),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("fee", "Davon Gebühr", _DECIMAL),
        ExportColumn("counterparty", "Zahlungspartner", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("purpose", "Verwendungszweck", _TEXT),
        ExportColumn("booking_text", "Art laut Bank", _TEXT),
        ExportColumn("reference", "Referenz der Bank", _TEXT),
        ExportColumn("payment_reference", "Kennung der Zahlungsdatei", _TEXT),
        ExportColumn("status", "Stand", _TEXT),
        *_STAMPS,
    ),
)
BANK_LINKS_SCHEMA = TableSchema(
    "accounting_bank_links",
    "Zuordnungen der Umsätze",
    (
        ExportColumn("transaction_id", "Umsatz (ID)", _ID),
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Belegnummer", _TEXT),
        ExportColumn("created_by_id", "Zugeordnet von (ID)", _ID),
        ExportColumn("created_by_name", "Zugeordnet von", _TEXT),
        ExportColumn("created_at", "Zugeordnet am", _DATETIME),
    ),
)
BANK_RULES_SCHEMA = TableSchema(
    "accounting_bank_rules",
    "Regeln für Umsätze",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("direction", "Richtung", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("counterparty", "Zahlungspartner", _TEXT),
        ExportColumn("search_text", "Suchtext", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        *_STAMPS,
    ),
)
EXPENSE_CLAIMS_SCHEMA = TableSchema(
    "accounting_expense_claims",
    "Auslagen der Mitglieder",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("number", "Laufende Nummer", _INT),
        ExportColumn("label", "Nummer", _TEXT),
        ExportColumn("user_id", "Mitglied (ID)", _ID),
        ExportColumn("member_name", "Mitglied", _TEXT),
        ExportColumn("status", "Stand", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("spent_on", "Belegdatum", _DATE),
        ExportColumn("purpose", "Zweck", _TEXT),
        ExportColumn("cost_center_id", "Kostenstelle (ID)", _ID),
        ExportColumn("cost_center_code", "Kostenstelle", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("account_holder", "Kontoinhaber", _TEXT),
        ExportColumn("donate", "Verzicht als Spende", _BOOL),
        ExportColumn("filename", "Dateiname des Belegs", _TEXT),
        ExportColumn("content_type", "Dateityp", _TEXT),
        ExportColumn("size", "Größe (Byte)", _INT),
        ExportColumn("file", "Datei", _TEXT),
        ExportColumn("client_id", "ID aus der App", _ID),
        ExportColumn("question", "Rückfrage", _TEXT),
        ExportColumn("answer", "Antwort", _TEXT),
        ExportColumn("reason", "Grund der Ablehnung", _TEXT),
        ExportColumn("ledger_account_id", "Sachkonto (ID)", _ID),
        ExportColumn("ledger_account_number", "Sachkonto", _TEXT),
        ExportColumn("approved_at", "Freigegeben am", _DATETIME),
        ExportColumn("approved_by_id", "Freigegeben von (ID)", _ID),
        ExportColumn("approved_by_name", "Freigegeben von", _TEXT),
        ExportColumn("second_approved_at", "Zweite Freigabe am", _DATETIME),
        ExportColumn("second_approved_by_id", "Zweite Freigabe von (ID)", _ID),
        ExportColumn("second_approved_by_name", "Zweite Freigabe von", _TEXT),
        ExportColumn("payment_id", "Zahlungsdatei (ID)", _ID),
        ExportColumn("payment_reference", "Zahlungsdatei", _TEXT),
        ExportColumn("done_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("told_at", "Kassier benachrichtigt am", _DATETIME),
        ExportColumn("notice", "Offene E-Mail an das Mitglied", _TEXT),
        ExportColumn("notice_tries", "Versuche der E-Mail", _INT),
        ExportColumn("created_by_id", "Eingetragen von (ID)", _ID),
        ExportColumn("created_by_name", "Eingetragen von", _TEXT),
        *_STAMPS,
    ),
)
EXPENSE_PAYMENTS_SCHEMA = TableSchema(
    "accounting_expense_payments",
    "Zahlungsdateien für Auslagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("reference", "Kennung", _TEXT),
        ExportColumn("money_account_id", "Geldkonto (ID)", _ID),
        ExportColumn("money_account_name", "Geldkonto", _TEXT),
        ExportColumn("execute_on", "Ausführung am", _DATE),
        ExportColumn("debtor_name", "Auftraggeber", _TEXT),
        ExportColumn("has_iban", "Hat eine IBAN", _BOOL),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("created_by_id", "Erstellt von (ID)", _ID),
        ExportColumn("created_by_name", "Erstellt von", _TEXT),
        ExportColumn("created_at", "Erstellt am", _DATETIME),
    ),
)
PAYOUT_DETAILS_SCHEMA = TableSchema(
    "accounting_payout_details",
    "Gemerkte Bankverbindungen",
    (
        ExportColumn("user_id", "Mitglied (ID)", _ID),
        ExportColumn("user_name", "Mitglied", _TEXT),
        ExportColumn("iban_hint", "IBAN (verkürzt)", _TEXT),
        ExportColumn("account_holder", "Kontoinhaber", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)
DONATION_SETTINGS_SCHEMA = TableSchema(
    "accounting_donation_settings",
    "Angaben für Zuwendungsbestätigungen",
    (
        ExportColumn("club_name", "Name des Vereins", _TEXT),
        ExportColumn("street", "Straße", _TEXT),
        ExportColumn("postal_code", "PLZ", _TEXT),
        ExportColumn("city", "Ort", _TEXT),
        ExportColumn("notice_kind", "Art des Bescheids", _TEXT),
        ExportColumn("notice_date", "Datum des Bescheids", _DATE),
        ExportColumn("notice_period", "Letzter Veranlagungszeitraum", _TEXT),
        ExportColumn("purposes", "Geförderte Zwecke", _TEXT),
        ExportColumn("fees_deductible", "Beiträge abziehbar", _BOOL),
        ExportColumn("machine_reported_on", "Dem Finanzamt angezeigt am", _DATE),
        ExportColumn("signer", "Unterschrift von", _TEXT),
        ExportColumn("has_signature", "Hat ein Bild der Unterschrift", _BOOL),
        *_STAMPS,
    ),
)
DONORS_SCHEMA = TableSchema(
    "accounting_donors",
    "Spender",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("person_id", "Person der Kartei (ID)", _ID),
        ExportColumn("user_id", "Mitglied (ID)", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("street", "Straße", _TEXT),
        ExportColumn("postal_code", "PLZ", _TEXT),
        ExportColumn("city", "Ort", _TEXT),
        ExportColumn("country", "Land", _TEXT),
        ExportColumn("email", "E-Mail", _TEXT),
        *_STAMPS,
    ),
)
DONATIONS_SCHEMA = TableSchema(
    "accounting_donations",
    "Spenden",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("donor_id", "Spender (ID)", _ID),
        ExportColumn("donor_name", "Spender", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("donated_on", "Tag der Spende", _DATE),
        ExportColumn("purpose", "Zweck", _TEXT),
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Buchung", _TEXT),
        ExportColumn("claim_id", "Auslage (ID)", _ID),
        ExportColumn("claim_number", "Auslage", _TEXT),
        ExportColumn("description", "Bezeichnung der Sache", _TEXT),
        ExportColumn("age", "Alter", _TEXT),
        ExportColumn("condition", "Zustand", _TEXT),
        ExportColumn("purchase_price", "Kaufpreis", _DECIMAL),
        ExportColumn("origin", "Herkunft", _TEXT),
        ExportColumn("valuation", "Wertermittlung", _TEXT),
        ExportColumn("document_id", "Unterlage (ID)", _ID),
        ExportColumn("document_name", "Unterlage", _TEXT),
        ExportColumn("created_by_id", "Eingetragen von (ID)", _ID),
        ExportColumn("created_by_name", "Eingetragen von", _TEXT),
        *_STAMPS,
    ),
)
DONATION_RECEIPTS_SCHEMA = TableSchema(
    "accounting_donation_receipts",
    "Zuwendungsbestätigungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("year", "Jahr", _INT),
        ExportColumn("number", "Laufende Nummer", _INT),
        ExportColumn("label", "Nummer", _TEXT),
        ExportColumn("kind", "Muster", _TEXT),
        ExportColumn("donor_id", "Spender (ID)", _ID),
        ExportColumn("donor_name", "Name", _TEXT),
        ExportColumn("donor_street", "Straße", _TEXT),
        ExportColumn("donor_postal_code", "PLZ", _TEXT),
        ExportColumn("donor_city", "Ort", _TEXT),
        ExportColumn("donor_country", "Land", _TEXT),
        ExportColumn("amount", "Betrag", _DECIMAL),
        ExportColumn("period_start", "Zeitraum von", _DATE),
        ExportColumn("period_end", "Zeitraum bis", _DATE),
        ExportColumn("issued_on", "Ausgestellt am", _DATE),
        ExportColumn("issued_by_id", "Ausgestellt von (ID)", _ID),
        ExportColumn("issued_by_name", "Ausgestellt von", _TEXT),
        ExportColumn("machine_made", "Maschinell erstellt", _BOOL),
        ExportColumn("size", "Größe (Byte)", _INT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("file", "Datei", _TEXT),
        ExportColumn("replaces_id", "Ersetzt (ID)", _ID),
        ExportColumn("replaces_number", "Ersetzt", _TEXT),
        ExportColumn("cancelled_at", "Storniert am", _DATETIME),
        ExportColumn("cancelled_by_id", "Storniert von (ID)", _ID),
        ExportColumn("cancelled_by_name", "Storniert von", _TEXT),
        ExportColumn("cancel_reason", "Grund", _TEXT),
        ExportColumn("mail_state", "Stand der E-Mail", _TEXT),
        ExportColumn("mail_to", "E-Mail an", _TEXT),
        ExportColumn("mail_tries", "Versuche der E-Mail", _INT),
        ExportColumn("mailed_at", "Verschickt am", _DATETIME),
        *_STAMPS,
    ),
)
DONATION_RECEIPT_ITEMS_SCHEMA = TableSchema(
    "accounting_donation_receipt_items",
    "Spenden der Bestätigungen",
    (
        ExportColumn("receipt_id", "Bestätigung (ID)", _ID),
        ExportColumn("receipt_number", "Bestätigung", _TEXT),
        ExportColumn("donation_id", "Spende (ID)", _ID),
    ),
)
AUDITS_SCHEMA = TableSchema(
    "accounting_audits",
    "Kassenprüfungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("label", "Prüfung", _TEXT),
        ExportColumn("fiscal_year_id", "Geschäftsjahr (ID)", _ID),
        ExportColumn("fiscal_year_name", "Geschäftsjahr", _TEXT),
        ExportColumn("starts_on", "Von", _DATE),
        ExportColumn("ends_on", "Bis", _DATE),
        ExportColumn("first_auditor_id", "Kassenprüfer (ID)", _ID),
        ExportColumn("first_auditor_name", "Kassenprüfer", _TEXT),
        ExportColumn("second_auditor_id", "Zweiter Kassenprüfer (ID)", _ID),
        ExportColumn("second_auditor_name", "Zweiter Kassenprüfer", _TEXT),
        ExportColumn("advice", "Empfehlung", _TEXT),
        ExportColumn("findings", "Feststellungen", _TEXT),
        ExportColumn("closed_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("closed_by_id", "Abgeschlossen von (ID)", _ID),
        ExportColumn("closed_by_name", "Abgeschlossen von", _TEXT),
        ExportColumn("size", "Größe (Byte)", _INT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("file", "Datei", _TEXT),
        ExportColumn("created_by_id", "Angelegt von (ID)", _ID),
        ExportColumn("created_by_name", "Angelegt von", _TEXT),
        *_STAMPS,
    ),
)
AUDIT_SAMPLES_SCHEMA = TableSchema(
    "accounting_audit_samples",
    "Stichproben der Kassenprüfung",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("audit_id", "Kassenprüfung (ID)", _ID),
        ExportColumn("audit_label", "Kassenprüfung", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("seed", "Startwert", _INT),
        ExportColumn("size", "Gewünschte Anzahl", _INT),
        ExportColumn("min_amount", "Ab Betrag", _DECIMAL),
        ExportColumn("population", "Buchungen zur Auswahl", _INT),
        ExportColumn("drawn", "Gezogen", _INT),
        ExportColumn("created_at", "Gezogen am", _DATETIME),
    ),
)
AUDIT_MARKS_SCHEMA = TableSchema(
    "accounting_audit_marks",
    "Vermerke der Kassenprüfung",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("audit_id", "Kassenprüfung (ID)", _ID),
        ExportColumn("audit_label", "Kassenprüfung", _TEXT),
        ExportColumn("entry_id", "Buchung (ID)", _ID),
        ExportColumn("entry_number", "Belegnummer", _TEXT),
        ExportColumn("sampled", "Aus einer Stichprobe", _BOOL),
        ExportColumn("state", "Stand", _TEXT),
        ExportColumn("notes", "Verlauf (JSON)", _TEXT),
        ExportColumn("entry_digest", "Prüfsumme der Buchung", _TEXT),
        *_STAMPS,
    ),
)
AUDIT_LOG_SCHEMA = TableSchema(
    "accounting_audit_log",
    "Protokoll",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("seq", "Zeile", _INT),
        ExportColumn("occurred_at", "Zeitpunkt", _DATETIME),
        ExportColumn("actor_id", "Wer (ID)", _ID),
        ExportColumn("actor_name", "Wer", _TEXT),
        ExportColumn("action", "Was", _TEXT),
        ExportColumn("object_kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt (ID)", _ID),
        ExportColumn("label", "Objekt", _TEXT),
        ExportColumn("data", "Einzelheiten (JSON)", _TEXT),
        ExportColumn("prev_hash", "Prüfsumme der Zeile davor", _TEXT),
        ExportColumn("hash", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("origin_account_id", "Konto in der Prüfsumme (ID)", _ID),
    ),
)

TABLE_SCHEMAS = (
    SETTINGS_SCHEMA,
    VAT_PERIODS_SCHEMA,
    FISCAL_YEARS_SCHEMA,
    LEDGER_GROUPS_SCHEMA,
    LEDGER_ACCOUNTS_SCHEMA,
    PROPOSAL_ACCOUNTS_SCHEMA,
    MONEY_ACCOUNTS_SCHEMA,
    OPENING_BALANCES_SCHEMA,
    COST_CENTERS_SCHEMA,
    BUDGET_LINES_SCHEMA,
    DOCUMENTS_SCHEMA,
    ENTRIES_SCHEMA,
    ENTRY_LINES_SCHEMA,
    ENTRY_DOCUMENTS_SCHEMA,
    PROPOSALS_SCHEMA,
    PROPOSAL_LINES_SCHEMA,
    RECURRING_SCHEMA,
    RECURRING_LINES_SCHEMA,
    BANK_IMPORTS_SCHEMA,
    BANK_TRANSACTIONS_SCHEMA,
    BANK_LINKS_SCHEMA,
    BANK_RULES_SCHEMA,
    EXPENSE_CLAIMS_SCHEMA,
    EXPENSE_PAYMENTS_SCHEMA,
    PAYOUT_DETAILS_SCHEMA,
    DONATION_SETTINGS_SCHEMA,
    DONORS_SCHEMA,
    DONATIONS_SCHEMA,
    DONATION_RECEIPTS_SCHEMA,
    DONATION_RECEIPT_ITEMS_SCHEMA,
    AUDITS_SCHEMA,
    AUDIT_SAMPLES_SCHEMA,
    AUDIT_MARKS_SCHEMA,
    AUDIT_LOG_SCHEMA,
)


def _table(
    schema: TableSchema, rows: list[Any], extra: Callable[[Any], dict[str, Any]] | None = None
) -> ExportTable:
    """Fills a table: columns named like an attribute of the row, the others from ``extra``.

    :param schema: The schema.
    :param rows: ORM objects.
    :param extra: Computes the columns that are no attributes, e.g. the names beside the ids.
    :return: The table.
    """
    result = []
    for row in rows:
        values = extra(row) if extra else {}
        for column in schema.columns:
            if column.key not in values:
                value = getattr(row, column.key)
                values[column.key] = enum_text(value) if column.kind == _TEXT else value
        result.append(values)
    return ExportTable.from_schema(schema, result)


def accounting_tables(db: Session, group: Group) -> ModuleTables:
    """Describes the books of the account of a group as tables.

    :param db: Database session.
    :param group: The leading group; the books of its account are exported.
    :return: Tables of ``TABLE_SCHEMAS`` and the receipts they refer to.
    """
    books_id = group.books_id

    def read(model: Any, *order: Any) -> list[Any]:
        """Reads all rows of a table of the books.

        :param model: ORM class with ``books_id``.
        :param order: Columns to sort by, ending in a unique one.
        :return: The rows.
        """
        return list(db.scalars(select(model).where(model.books_id == books_id).order_by(*order)))

    settings = read(AccountingSettings, AccountingSettings.books_id)
    periods = read(AccountingVatPeriod, AccountingVatPeriod.valid_from)
    years = read(AccountingFiscalYear, AccountingFiscalYear.starts_on)
    ledger_groups = read(
        AccountingLedgerGroup,
        AccountingLedgerGroup.direction,
        AccountingLedgerGroup.position,
        AccountingLedgerGroup.id,
    )
    ledgers = read(AccountingLedgerAccount, AccountingLedgerAccount.number)
    topics = read(AccountingProposalAccount, AccountingProposalAccount.topic)
    money = read(AccountingMoneyAccount, AccountingMoneyAccount.name, AccountingMoneyAccount.id)
    balances = read(AccountingOpeningBalance, AccountingOpeningBalance.id)
    centers = read(AccountingCostCenter, AccountingCostCenter.code)
    plans = read(
        AccountingBudgetLine,
        AccountingBudgetLine.fiscal_year_id,
        AccountingBudgetLine.created_at,
        AccountingBudgetLine.id,
    )
    documents = read(AccountingDocument, AccountingDocument.created_at, AccountingDocument.id)
    entries = read(AccountingEntry, AccountingEntry.booked_on, AccountingEntry.id)
    lines = read(
        AccountingEntryLine,
        AccountingEntryLine.entry_id,
        AccountingEntryLine.position,
        AccountingEntryLine.id,
    )
    links = read(
        AccountingEntryDocument,
        AccountingEntryDocument.entry_id,
        AccountingEntryDocument.document_id,
    )
    proposals = read(AccountingProposal, AccountingProposal.created_at, AccountingProposal.id)
    proposal_lines = read(
        AccountingProposalLine,
        AccountingProposalLine.proposal_id,
        AccountingProposalLine.position,
        AccountingProposalLine.id,
    )
    recurring = read(
        AccountingRecurringEntry, AccountingRecurringEntry.name, AccountingRecurringEntry.id
    )
    recurring_lines = read(
        AccountingRecurringLine,
        AccountingRecurringLine.recurring_entry_id,
        AccountingRecurringLine.position,
        AccountingRecurringLine.id,
    )
    imports = read(AccountingBankImport, AccountingBankImport.created_at, AccountingBankImport.id)
    transactions = read(
        AccountingBankTransaction,
        AccountingBankTransaction.booked_on,
        AccountingBankTransaction.position,
        AccountingBankTransaction.id,
    )
    bank_links = read(
        AccountingBankLink, AccountingBankLink.transaction_id, AccountingBankLink.entry_id
    )
    rules = read(AccountingBankRule, AccountingBankRule.created_at, AccountingBankRule.id)
    claims = read(AccountingExpenseClaim, AccountingExpenseClaim.number)
    payments = read(
        AccountingExpensePayment, AccountingExpensePayment.created_at, AccountingExpensePayment.id
    )
    payouts = read(AccountingPayoutDetails, AccountingPayoutDetails.user_id)

    gift_setup = read(AccountingDonationSettings)
    donors = read(AccountingDonor, AccountingDonor.name, AccountingDonor.id)
    donations = read(AccountingDonation, AccountingDonation.donated_on, AccountingDonation.id)
    confirmed = read(
        AccountingDonationReceipt, AccountingDonationReceipt.year, AccountingDonationReceipt.number
    )
    confirmed_items = read(
        AccountingDonationReceiptItem,
        AccountingDonationReceiptItem.receipt_id,
        AccountingDonationReceiptItem.donation_id,
    )

    audits = read(AccountingAudit, AccountingAudit.starts_on, AccountingAudit.id)
    samples = read(
        AccountingAuditSample,
        AccountingAuditSample.audit_id,
        AccountingAuditSample.created_at,
        AccountingAuditSample.id,
    )
    marks = read(AccountingAuditMark, AccountingAuditMark.audit_id, AccountingAuditMark.entry_id)
    log = read(AccountingAuditLog, AccountingAuditLog.seq)
    year_names = {row.id: row.name for row in years}
    ledger_group_names = {row.id: row.name for row in ledger_groups}
    ledger_by_id = {row.id: row for row in ledgers}
    money_names = {row.id: row.name for row in money}
    codes = {row.id: row.code for row in centers}
    document_names = {row.id: row.filename for row in documents}
    references = {row.id: row.reference for row in payments}
    numbers = {row.id: row.display_number for row in entries}
    claim_labels = {row.id: row.label for row in claims}
    donor_names = {row.id: row.name for row in donors}
    confirmation_labels = {row.id: row.label for row in confirmed}
    recurring_names = {row.id: row.name for row in recurring}
    # A cost center outlives the group that left the club (#1041), its present names are not ours
    ours = Group.books_id == group.books_id
    group_names = _names(
        db, Group.id, Group.name, [row.group_id for row in [*centers, *proposals]], ours
    )
    project_names = _names(
        db,
        PlanningProject.id,
        PlanningProject.name,
        [row.planning_project_id for row in centers],
        PlanningProject.group_id.in_(select(Group.id).where(ours)),
    )
    users = _names(
        db,
        User.id,
        User.display_name,
        [row.closed_by_id for row in years]
        + [row.uploaded_by_id for row in documents]
        + [user_id for row in entries for user_id in (row.booked_by_id, row.created_by_id)]
        + [row.created_by_id for row in [*recurring, *imports, *bank_links, *claims, *payments]]
        + [user_id for row in claims for user_id in (row.approved_by_id, row.second_approved_by_id)]
        + [row.user_id for row in payouts]
        + [row.created_by_id for row in donations]
        + [row.cancelled_by_id for row in confirmed]
        + [user_id for row in audits for user_id in (row.closed_by_id, row.created_by_id)]
        + [row.decided_by_id for row in proposals],
    )

    def number_of(ledger_id: uuid.UUID | None) -> str:
        """Finds the number of a ledger account.

        :param ledger_id: Its id or ``None``.
        :return: The number, empty for none.
        """
        return ledger_by_id[ledger_id].number if ledger_id else ""

    files = [
        ExportFile(
            document_file_key(row),
            stored_file_path(MODULE_KEY, "documents", row.id, row.filename),
            DOCUMENTS_SCHEMA.name,
            "file",
        )
        for row in documents
    ]
    receipts = [
        ExportFile(
            row.storage_key,
            stored_file_path(MODULE_KEY, "expenses", row.id, row.filename),
            EXPENSE_CLAIMS_SCHEMA.name,
            "file",
        )
        for row in claims
    ]
    receipt_paths = {row.id: file.path for row, file in zip(claims, receipts, strict=True)}
    confirmations = [
        ExportFile(
            row.storage_key,
            stored_file_path(MODULE_KEY, "donation-receipts", row.id, f"{row.label}.pdf"),
            DONATION_RECEIPTS_SCHEMA.name,
            "file",
        )
        for row in confirmed
    ]
    confirmation_paths = {
        row.id: file.path for row, file in zip(confirmed, confirmations, strict=True)
    }
    # An open audit has no report yet
    closed = [row for row in audits if row.storage_key]
    audit_reports = [
        ExportFile(
            row.storage_key,
            stored_file_path(MODULE_KEY, "audits", row.id, file_name(row)),
            AUDITS_SCHEMA.name,
            "file",
        )
        for row in closed
    ]
    audit_paths = {row.id: file.path for row, file in zip(closed, audit_reports, strict=True)}
    audit_labels = {row.id: label_of(row) for row in audits}
    paths = {row.id: file.path for row, file in zip(documents, files, strict=True)}
    return ModuleTables(
        tables=[
            _table(
                SETTINGS_SCHEMA,
                settings,
                lambda row: {"integrity_findings": _json(row.integrity_findings)},
            ),
            _table(VAT_PERIODS_SCHEMA, periods),
            _table(
                FISCAL_YEARS_SCHEMA,
                years,
                lambda row: {
                    "closed_by_name": users.get(row.closed_by_id, ""),
                    "retain_until": retain_until(row),
                },
            ),
            _table(LEDGER_GROUPS_SCHEMA, ledger_groups),
            _table(
                LEDGER_ACCOUNTS_SCHEMA,
                ledgers,
                lambda row: {"ledger_group_name": ledger_group_names.get(row.ledger_group_id, "")},
            ),
            _table(
                PROPOSAL_ACCOUNTS_SCHEMA,
                topics,
                lambda row: {"ledger_account_number": number_of(row.ledger_account_id)},
            ),
            _table(
                MONEY_ACCOUNTS_SCHEMA,
                money,
                lambda row: {
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "has_iban": bool(row.iban_token),
                    "csv_mapping": _json(row.csv_mapping),
                },
            ),
            _table(
                OPENING_BALANCES_SCHEMA,
                balances,
                lambda row: {
                    "fiscal_year_name": year_names[row.fiscal_year_id],
                    "money_account_name": money_names[row.money_account_id],
                },
            ),
            _table(
                COST_CENTERS_SCHEMA,
                centers,
                lambda row: {
                    "group_name": group_names.get(row.group_id, ""),
                    "planning_project_name": project_names.get(row.planning_project_id, ""),
                },
            ),
            _table(
                BUDGET_LINES_SCHEMA,
                plans,
                lambda row: {
                    "fiscal_year_name": year_names[row.fiscal_year_id],
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "ledger_group_name": ledger_group_names.get(row.ledger_group_id, ""),
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                },
            ),
            _table(
                DOCUMENTS_SCHEMA,
                documents,
                lambda row: {
                    "file": paths[row.id],
                    "from_other_module": row.storage_key is None,
                    "uploaded_by_name": users.get(row.uploaded_by_id, ""),
                },
            ),
            _table(
                ENTRIES_SCHEMA,
                entries,
                lambda row: {
                    "fiscal_year_name": year_names.get(row.fiscal_year_id, ""),
                    "money_account_name": money_names[row.money_account_id],
                    "transfer_money_account_name": money_names.get(
                        row.transfer_money_account_id, ""
                    ),
                    "reversal_of_number": numbers.get(row.reversal_of_id, ""),
                    "recurring_entry_name": recurring_names.get(row.recurring_entry_id, ""),
                    "booked_by_name": users.get(row.booked_by_id, ""),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                ENTRY_LINES_SCHEMA,
                lines,
                lambda row: {
                    "entry_number": numbers[row.entry_id],
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "ledger_account_name": ledger_by_id[row.ledger_account_id].name,
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                },
            ),
            _table(
                ENTRY_DOCUMENTS_SCHEMA,
                links,
                lambda row: {
                    "entry_number": numbers[row.entry_id],
                    "document_name": document_names[row.document_id],
                },
            ),
            _table(
                PROPOSALS_SCHEMA,
                proposals,
                lambda row: {
                    "group_name": group_names.get(row.group_id, ""),
                    "money_account_name": money_names.get(row.money_account_id, ""),
                    "document_name": document_names.get(row.document_id, ""),
                    "entry_number": numbers.get(row.entry_id, ""),
                    "decided_by_name": users.get(row.decided_by_id, ""),
                },
            ),
            _table(
                PROPOSAL_LINES_SCHEMA,
                proposal_lines,
                lambda row: {
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                },
            ),
            _table(
                RECURRING_SCHEMA,
                recurring,
                lambda row: {
                    "money_account_name": money_names[row.money_account_id],
                    "transfer_money_account_name": money_names.get(
                        row.transfer_money_account_id, ""
                    ),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                RECURRING_LINES_SCHEMA,
                recurring_lines,
                lambda row: {
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                },
            ),
            _table(
                BANK_IMPORTS_SCHEMA,
                imports,
                lambda row: {
                    "money_account_name": money_names[row.money_account_id],
                    "document_name": document_names[row.document_id],
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                BANK_TRANSACTIONS_SCHEMA,
                transactions,
                lambda row: {
                    "money_account_name": money_names[row.money_account_id],
                    "has_iban": bool(row.iban_hint),
                },
            ),
            _table(
                BANK_LINKS_SCHEMA,
                bank_links,
                lambda row: {
                    "entry_number": numbers[row.entry_id],
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                BANK_RULES_SCHEMA,
                rules,
                lambda row: {
                    "has_iban": bool(row.iban_hint),
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                },
            ),
            _table(
                EXPENSE_CLAIMS_SCHEMA,
                claims,
                lambda row: {
                    "has_iban": bool(row.iban_token),
                    "file": receipt_paths[row.id],
                    "cost_center_code": codes.get(row.cost_center_id, ""),
                    "ledger_account_number": number_of(row.ledger_account_id),
                    "approved_by_name": users.get(row.approved_by_id, ""),
                    "second_approved_by_name": users.get(row.second_approved_by_id, ""),
                    "payment_reference": references.get(row.payment_id, ""),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                EXPENSE_PAYMENTS_SCHEMA,
                payments,
                lambda row: {
                    "money_account_name": money_names[row.money_account_id],
                    "has_iban": bool(row.iban_token),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                PAYOUT_DETAILS_SCHEMA,
                payouts,
                lambda row: {"user_name": users.get(row.user_id, "")},
            ),
            _table(
                DONATION_SETTINGS_SCHEMA,
                gift_setup,
                lambda row: {"has_signature": row.signature_key is not None},
            ),
            _table(DONORS_SCHEMA, donors),
            _table(
                DONATIONS_SCHEMA,
                donations,
                lambda row: {
                    "donor_name": donor_names[row.donor_id],
                    "entry_number": numbers.get(row.entry_id) or "",
                    "claim_number": claim_labels.get(row.claim_id, ""),
                    "document_name": document_names.get(row.document_id, ""),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                DONATION_RECEIPTS_SCHEMA,
                confirmed,
                lambda row: {
                    "file": confirmation_paths[row.id],
                    "replaces_number": confirmation_labels.get(row.replaces_id, ""),
                    "cancelled_by_name": users.get(row.cancelled_by_id, ""),
                },
            ),
            _table(
                DONATION_RECEIPT_ITEMS_SCHEMA,
                confirmed_items,
                lambda row: {"receipt_number": confirmation_labels[row.receipt_id]},
            ),
            _table(
                AUDITS_SCHEMA,
                audits,
                lambda row: {
                    "label": audit_labels[row.id],
                    "fiscal_year_name": year_names[row.fiscal_year_id],
                    "file": audit_paths.get(row.id, ""),
                    "closed_by_name": users.get(row.closed_by_id, ""),
                    "created_by_name": users.get(row.created_by_id, ""),
                },
            ),
            _table(
                AUDIT_SAMPLES_SCHEMA,
                samples,
                lambda row: {"audit_label": audit_labels[row.audit_id]},
            ),
            _table(
                AUDIT_MARKS_SCHEMA,
                marks,
                lambda row: {
                    "audit_label": audit_labels[row.audit_id],
                    "entry_number": numbers[row.entry_id],
                    "notes": json.dumps(row.notes, ensure_ascii=False, sort_keys=True),
                },
            ),
            _table(
                AUDIT_LOG_SCHEMA,
                log,
                lambda row: {
                    "data": _json(row.data),
                    "origin_account_id": row.origin_account_id or row.books_id,
                },
            ),
        ],
        files=[*files, *receipts, *confirmations, *audit_reports],
    )


def _json(value: dict[str, Any] | None) -> str:
    """Writes a stored JSON value as text.

    :param value: The value.
    :return: JSON with sorted keys, empty for none.
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value is not None else ""


def _names(
    db: Session, key: Any, name: Any, ids: list[uuid.UUID | None], *only: ColumnElement[bool]
) -> dict[uuid.UUID, str]:
    """Reads the names of the objects the rows refer to with one query.

    :param db: Database session.
    :param key: Id column.
    :param name: Name column.
    :param ids: Ids, may hold ``None`` and repeat.
    :param only: Further conditions; an object that misses them stays without a name.
    :return: Name by id.
    """
    wanted = {value for value in ids if value}
    if not wanted:
        return {}
    return dict(db.execute(select(key, name).where(key.in_(wanted), *only)).all())
