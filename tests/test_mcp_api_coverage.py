# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard test: every route of ``/api/v1`` has an MCP tool, an exception, or a known gap (#858).

A feature is only done when an assistant reaches it through the MCP server; ``call_api`` is the
last resort, not a replacement. This test lists every route of the app (method and path template,
without the prefix ``/api/v1`` and ``/g/{slug}``) and sorts it into one of three tables:

* ``COVERED``: a tool of the MCP server calls the route (value: the tool, which must exist).
* ``EXCEPTIONS``: no tool by decision, with the reason (locked for the assistant, binary answer,
  file upload, only for the apps).
* ``KNOWN_GAPS``: no tool yet, grouped by area. Each area has a follow-up issue; a gap is removed
  from the table when its tool exists, the test fails for a stale entry. New routes never go here.

A new or changed route fails the test until it is in ``COVERED`` (with its tool) or, with a
reason, in ``EXCEPTIONS``. Entries that point to a route or a tool that is gone fail as well.

The handbook page of the MCP server is held to the same list (#1272): ``docs/mcp.md`` and its
English copy describe every tool and none that is gone.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_server import all_tools, idp, mcp_client, rpc, token  # noqa: F401
from tutti.config import Settings

API_PREFIX = "/api/v1"
GROUP_PREFIX = "/g/{slug}"
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# Reasons for ``EXCEPTIONS``; each one is a decision, not a to-do
ASSISTANT_LOCK = "locked for the assistant (refuse_assistant, #602): adopting, signing, closing"
BINARY = "binary answer (PDF, CSV, spreadsheet, image or file), a tool answers with JSON"
UPLOAD = "file upload (multipart), a tool cannot carry the file"
RIGHTS_LOCK = "refuse_assistant: rights change (#865), roles and rights are read only through MCP"
MEMBERSHIP_LOCK = (
    "refuse_assistant (#919): who is in a group is decided by a person, as with rights"
)
NO_WAY_BACK = (
    "refuse_assistant (#1078): a person deletes for good, hands out a login link and drops the "
    "confirmations of a cash register"
)
SECOND_PERSON = (
    "locked for the assistant (#699): the second approval of an expense is a second person looking"
)
PAYMENT_FILE = (
    "refuse_assistant (#699): the payment file holds the bank data of the members, a person "
    "downloads and releases it"
)
FEE_RUN = (
    "refuse_assistant (#720): closing a fee run lets money leave the accounts of the members, a "
    "person looks at the preview, closes it and takes it back"
)
DONATION_RECEIPT = (
    "refuse_assistant (#700): the club is liable for a wrong donation receipt, a person issues, "
    "cancels and sends it"
)
AUDIT_RESULT = (
    "refuse_assistant (#704): the auditors sign the result with their name, a person closes or "
    "deletes an audit"
)
SIGNATURE = "the picture of the signature is set and removed together by a person in the app (#700)"
SECRET_LINK = "returns the secret calendar link, a credential that stays with the member (#865)"
APP_ADMIN = (
    "app administration of the installation (#920, #921): the routes lie outside any group, the "
    "MCP server reaches only routes below a group"
)
APP_ONLY = "only for the apps or the login (sync, forScore, demo login, server data, short links)"

# Route (method, path without prefix) -> the tool that calls it. A route that a tool only reads on
# the way (a lookup of members, templates, rubrics) counts as covered by that tool.
COVERED: dict[str, str] = {
    "GET /export": "list_export_parts",
    "GET /music/overview": "get_music_overview",
    "GET /inventory/overview": "get_inventory_overview",
    "GET /organisation/overview": "get_organisation_overview",
    "GET /export/{module}": "list_module_exports",
    "POST /export/{module}": "start_module_export",
    "GET /me": "list_groups",
    "GET /scores": "search_score_sets",
    "GET /scores/{score_set_id}": "get_score_set",
    "PUT /scores/{score_set_id}": "update_score_set",
    "GET /setlists": "list_setlists",
    "GET /setlists/{setlist_id}": "get_setlist",
    "PUT /setlists/{setlist_id}/recordings": "set_setlist_recordings",
    "POST /setlists": "create_setlist",
    "PUT /setlists/{setlist_id}": "update_setlist",
    "POST /setlists/{setlist_id}/played": "update_setlist",
    "POST /setlists/{setlist_id}/reopen": "update_setlist",
    "GET /imports": "list_imports",
    "GET /imports/{job_id}": "get_import",
    "GET /imports/{job_id}/review": "review_import",
    "POST /imports/{job_id}/confirm": "confirm_import",
    "DELETE /imports/{job_id}": "delete_import",
    "GET /labels/layouts": "list_label_layouts",
    "GET /pieces/suggest": "suggest_pieces",
    "GET /suggest/{field}": "suggest_values",
    "POST /scores": "create_score_set",
    "DELETE /scores/{score_set_id}": "delete_score_set",
    "POST /scores/{score_set_id}/comments": "add_score_comment",
    "DELETE /scores/{score_set_id}/comments/{comment_id}": "delete_score_comment",
    "GET /scores/{score_set_id}/events": "list_score_events",
    "POST /scores/{score_set_id}/events": "add_score_event",
    "PATCH /scores/{score_set_id}/files/{file_id}": "update_score_file",
    "DELETE /scores/{score_set_id}/files/{file_id}": "delete_score_file",
    "PUT /scores/{score_set_id}/lineup": "set_score_lineup",
    "POST /scores/{score_set_id}/lineup/from-files": "create_lineup_from_files",
    "DELETE /scores/{score_set_id}/receipt": "delete_score_receipt",
    # Printed parts musicians still need (#1467)
    "GET /part-requests": "list_part_requests",
    "POST /part-requests": "create_part_requests",
    "GET /part-requests/mine": "list_my_part_requests",
    "POST /part-requests/mine": "create_my_part_requests",
    "DELETE /part-requests/mine/{request_id}": "withdraw_my_part_request",
    "POST /part-requests/status": "set_part_requests_status",
    "DELETE /part-requests/{request_id}": "delete_part_request",
    "DELETE /setlists/{setlist_id}": "delete_setlist",
    "GET /setlists/{setlist_id}/share": "get_setlist_share",
    "PUT /setlists/{setlist_id}/share": "share_setlist",
    "DELETE /setlists/{setlist_id}/share": "revoke_setlist_share",
    "GET /loans/{loan_id}/handover": "list_handover",
    "POST /loans/{loan_id}/handover": "return_handover",
    "GET /setlist-types": "list_setlist_types",
    "POST /setlist-types": "create_setlist_type",
    "PUT /setlist-types/{type_id}": "update_setlist_type",
    "DELETE /setlist-types/{type_id}": "delete_setlist_type",
    "GET /setlist-templates": "list_setlist_templates",
    "PUT /setlist-templates/{setlist_template_id}": "update_setlist_template",
    "DELETE /setlist-templates/{setlist_template_id}": "delete_setlist_template",
    "POST /setlists/{setlist_id}/template": "save_setlist_as_template",
    "POST /setlists/{setlist_id}/copy": "copy_setlist",
    "GET /loans": "list_loans",
    "POST /loans": "lend",
    "POST /loans/{loan_id}/extend": "extend_loan",
    "POST /loans/{loan_id}/return": "return_loan",
    "GET /inventory/items": "search_inventory",
    "GET /inventory/items/{item_id}": "get_inventory_item",
    "GET /inventory/maintenance": "list_maintenance",
    "POST /inventory/items/{item_id}/maintenance": "record_maintenance",
    "PATCH /inventory/maintenance/{maintenance_id}": "update_maintenance",
    "GET /inventory/categories": "list_inventory_categories",
    "POST /inventory/categories": "create_inventory_category",
    "DELETE /inventory/categories/{category_id}": "delete_inventory_category",
    "PATCH /inventory/categories/{category_id}": "update_inventory_category",
    "GET /inventory/counts": "list_inventory_counts",
    "POST /inventory/counts": "create_inventory_count",
    "DELETE /inventory/counts/{count_id}": "delete_inventory_count",
    "GET /inventory/counts/{count_id}": "get_inventory_count",
    "GET /inventory/counts/{count_id}/entries": "list_count_entries",
    "GET /inventory/counts/{count_id}/entries/{count_entry_id}": "list_count_entries",
    "PATCH /inventory/counts/{count_id}/entries/{count_entry_id}": "update_count_entry",
    "POST /inventory/counts/{count_id}/finish": "finish_inventory_count",
    "POST /inventory/counts/{count_id}/retire": "retire_inventory_count",
    "POST /inventory/counts/{count_id}/scan": "scan_inventory_count",
    "POST /inventory/items": "create_inventory_item",
    "GET /inventory/items/by-number/{inventory_number}": "find_inventory_item_by_number",
    "DELETE /inventory/items/{item_id}": "delete_inventory_item",
    "PATCH /inventory/items/{item_id}": "update_inventory_item",
    "GET /inventory/items/{item_id}/attachments": "list_item_attachments",
    "DELETE /inventory/items/{item_id}/attachments/{attachment_id}": "delete_item_attachment",
    "PATCH /inventory/items/{item_id}/attachments/{attachment_id}": "update_item_attachment",
    "GET /inventory/items/{item_id}/events": "list_item_events",
    "POST /inventory/items/{item_id}/events": "add_item_event",
    "POST /inventory/items/{item_id}/loans": "issue_inventory_item",
    "GET /inventory/items/{item_id}/maintenance": "list_item_maintenance",
    "GET /inventory/items/{item_id}/part-candidates": "list_item_part_candidates",
    "POST /inventory/items/{item_id}/parts": "add_item_parts",
    "GET /inventory/items/{item_id}/reservations": "list_item_reservations",
    "DELETE /inventory/items/{item_id}/reservations/{reservation_id}": "cancel_item_reservation",
    "POST /inventory/items/{item_id}/restore": "restore_inventory_item",
    "POST /inventory/items/{item_id}/retire": "retire_inventory_item",
    "GET /inventory/loans": "list_inventory_loans",
    "POST /inventory/loans/batch": "batch_inventory_loans",
    "POST /inventory/loans/{item_loan_id}/extend": "extend_inventory_loan",
    "POST /inventory/loans/{item_loan_id}/return": "return_inventory_loan",
    "POST /inventory/loans/{item_loan_id}/write-off": "write_off_inventory_loan",
    "DELETE /inventory/maintenance/{maintenance_id}": "delete_maintenance",
    "GET /inventory/mine": "list_my_inventory",
    "GET /inventory/shares": "list_inventory_shares",
    "PUT /inventory/shares": "set_inventory_share",
    "DELETE /inventory/shares/{share_id}": "delete_inventory_share",
    "GET /inventory/sizes": "list_inventory_sizes",
    "GET /inventory/value-lists": "list_value_lists",
    "PUT /inventory/value-lists/{kind}": "set_value_list",
    "GET /loan-terms": "get_loan_terms",
    "PUT /loan-terms/{scope}": "set_loan_terms",
    "POST /loans/batch": "batch_loan",
    "GET /loans/people": "list_loan_people",
    "GET /loans/people/loans/{loan_id}": "get_person_loans",
    "GET /loans/people/members/{membership_id}": "get_person_loans",
    "GET /loans/{loan_id}": "get_loan",
    "POST /loans/{loan_id}/write-off": "write_off_loan",
    "GET /setlists/{setlist_id}/events": "list_history_events",
    "POST /setlists/{setlist_id}/events": "add_history_correction",
    "GET /organisation/projects/{project_id}/events": "list_history_events",
    "POST /organisation/projects/{project_id}/events": "add_history_correction",
    "GET /organisation/tasks/{task_id}/events": "list_history_events",
    "POST /organisation/tasks/{task_id}/events": "add_history_correction",
    "GET /committee/meetings/{meeting_id}/events": "list_history_events",
    "POST /committee/meetings/{meeting_id}/events": "add_history_correction",
    "GET /committee/rubrics/{rubric_id}/events": "list_history_events",
    "POST /committee/rubrics/{rubric_id}/events": "add_history_correction",
    "GET /committee/templates/{committee_template_id}/events": "list_history_events",
    "POST /committee/templates/{committee_template_id}/events": "add_history_correction",
    "GET /committee/seats/{seat_id}/events": "list_history_events",
    "POST /committee/seats/{seat_id}/events": "add_history_correction",
    "GET /committee/offices/{office_id}/events": "list_history_events",
    "POST /committee/offices/{office_id}/events": "add_history_correction",
    "PATCH /me": "update_my_settings",
    "PUT /profile/start-group": "set_my_start_group",
    "GET /profile/instruments": "list_my_instruments",
    "GET /profile/instruments/options": "list_my_instruments",
    "POST /profile/instruments": "add_my_instrument",
    "DELETE /profile/instruments/{member_instrument_id}": "remove_my_instrument",
    "PUT /profile/columns": "set_my_score_columns",
    "PUT /folder/recordings": "set_my_folder_recordings",
    "GET /instruments": "list_instruments",
    "POST /instruments": "add_instrument",
    "PUT /instruments/order": "order_instruments",
    "POST /instruments/{instrument_id}/move": "move_instrument",
    "PATCH /instruments/{instrument_id}": "update_instrument",
    "POST /instruments/{instrument_id}/synonyms": "add_instrument_synonym",
    "DELETE /instruments/{instrument_id}/synonyms/{synonym_id}": "delete_instrument_synonym",
    "GET /shops": "list_shops",
    "PUT /shops": "set_shops",
    "GET /slip-settings": "get_slip_settings",
    "PUT /slip-settings": "set_slip_settings",
    "GET /stats": "get_statistics",
    "GET /accounts": "list_accounts",
    "GET /accounting": "get_accounting_info",
    "GET /accounting/overview": "get_accounting_overview",
    "GET /accounting/search": "search_accounting",
    "GET /accounting/entries": "list_accounting_entries",
    "POST /accounting/entries": "create_accounting_entry",
    "GET /accounting/entries/{accounting_entry_id}": "get_accounting_entry",
    "PATCH /accounting/entries/{accounting_entry_id}": "update_accounting_entry",
    "DELETE /accounting/entries/{accounting_entry_id}": "delete_accounting_entry",
    "POST /accounting/entries/{accounting_entry_id}/book": "book_accounting_entry",
    "GET /accounting/locking": "get_accounting_locking",
    "POST /accounting/integrity": "check_accounting_integrity",
    "GET /accounting/audit-log": "list_accounting_audit_log",
    "GET /accounting/entries/{accounting_entry_id}/events": "list_history_events",
    "POST /accounting/entries/{accounting_entry_id}/events": "add_history_correction",
    "GET /accounting/money-accounts/{money_account_id}/ledger": "get_accounting_ledger",
    "GET /accounting/documents": "list_accounting_documents",
    "GET /accounting/documents/{accounting_document_id}": "get_accounting_document",
    "PATCH /accounting/documents/{accounting_document_id}": "update_accounting_document",
    "DELETE /accounting/documents/{accounting_document_id}": "delete_accounting_document",
    "GET /accounting/documents/{accounting_document_id}/events": "list_history_events",
    "POST /accounting/documents/{accounting_document_id}/events": "add_history_correction",
    "GET /accounting/setup/settings": "get_accounting_setup",
    "PATCH /accounting/setup/settings": "update_accounting_settings",
    "GET /accounting/setup/checklist": "get_accounting_setup",
    "GET /accounting/setup/vat-periods": "get_accounting_setup",
    "POST /accounting/setup/vat-periods": "set_accounting_vat_status",
    "DELETE /accounting/setup/vat-periods/{vat_period_id}": "delete_accounting_vat_status",
    "GET /accounting/setup/tax-keys": "list_accounting_tax_keys",
    "GET /accounting/setup/ledger-accounts": "list_accounting_ledger_accounts",
    "POST /accounting/setup/ledger-accounts": "create_accounting_ledger_account",
    "POST /accounting/setup/ledger-accounts/load-chart": "load_accounting_chart",
    "PATCH /accounting/setup/ledger-accounts/{ledger_account_id}": "update_accounting_ledger_account",  # noqa: E501
    "DELETE /accounting/setup/ledger-accounts/{ledger_account_id}": "delete_accounting_ledger_account",  # noqa: E501
    "GET /accounting/setup/ledger-groups": "list_accounting_ledger_groups",
    "POST /accounting/setup/ledger-groups": "create_accounting_ledger_group",
    "PATCH /accounting/setup/ledger-groups/{ledger_group_id}": "update_accounting_ledger_group",
    "DELETE /accounting/setup/ledger-groups/{ledger_group_id}": "delete_accounting_ledger_group",
    "GET /accounting/setup/fiscal-years/{fiscal_year_id}/budget": "get_accounting_budget",
    "POST /accounting/setup/fiscal-years/{fiscal_year_id}/budget": "create_accounting_budget_line",
    "POST /accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over": "take_over_accounting_budget",  # noqa: E501
    "PATCH /accounting/setup/budget-lines/{budget_line_id}": "update_accounting_budget_line",
    "DELETE /accounting/setup/budget-lines/{budget_line_id}": "delete_accounting_budget_line",
    "GET /accounting/audits": "list_accounting_audits",
    "POST /accounting/audits": "start_accounting_audit",
    "GET /accounting/audits/{accounting_audit_id}": "get_accounting_audit",
    "GET /accounting/audits/{accounting_audit_id}/entries": "list_accounting_audit_entries",
    "POST /accounting/audits/{accounting_audit_id}/samples": "draw_accounting_audit_sample",
    "POST /accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark": "ask_accounting_audit_question",  # noqa: E501
    "POST /accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer": "answer_accounting_audit_question",  # noqa: E501
    "GET /accounting/reports/budget": "get_accounting_budget_report",
    "GET /accounting/reports/annual": "get_accounting_annual_report",
    "GET /accounting/reports/spheres": "get_accounting_sphere_report",
    "GET /accounting/setup/proposal-accounts": "get_accounting_setup",
    "PATCH /accounting/setup/proposal-accounts": "set_accounting_proposal_account",
    "GET /accounting/setup/money-accounts": "list_accounting_money_accounts",
    "POST /accounting/setup/money-accounts": "create_accounting_money_account",
    "PATCH /accounting/setup/money-accounts/{money_account_id}": "update_accounting_money_account",
    "DELETE /accounting/setup/money-accounts/{money_account_id}": "delete_accounting_money_account",
    "GET /accounting/setup/cost-centers": "list_accounting_cost_centers",
    "POST /accounting/setup/cost-centers": "create_accounting_cost_center",
    "PATCH /accounting/setup/cost-centers/{cost_center_id}": "update_accounting_cost_center",
    "DELETE /accounting/setup/cost-centers/{cost_center_id}": "delete_accounting_cost_center",
    "GET /accounting/setup/recurring-entries": "list_accounting_recurring_entries",
    "POST /accounting/setup/recurring-entries": "create_accounting_recurring_entry",
    "GET /accounting/setup/recurring-entries/{recurring_entry_id}": "list_accounting_recurring_entries",  # noqa: E501
    "PATCH /accounting/setup/recurring-entries/{recurring_entry_id}": "update_accounting_recurring_entry",  # noqa: E501
    "DELETE /accounting/setup/recurring-entries/{recurring_entry_id}": "delete_accounting_recurring_entry",  # noqa: E501
    "POST /accounting/setup/recurring-entries/{recurring_entry_id}/skip": "skip_accounting_recurring_date",  # noqa: E501
    "GET /accounting/bank": "get_accounting_bank_status",
    "GET /accounting/bank-transactions": "list_accounting_bank_transactions",
    "GET /accounting/bank-transactions/{bank_transaction_id}": "get_accounting_bank_transaction",
    "GET /accounting/bank-transactions/{bank_transaction_id}/candidates": "get_accounting_bank_transaction",  # noqa: E501
    "POST /accounting/bank-transactions/{bank_transaction_id}/match": "match_accounting_bank_transaction",  # noqa: E501
    "DELETE /accounting/bank-transactions/{bank_transaction_id}/match": "release_accounting_bank_transaction",  # noqa: E501
    "GET /accounting/bank-imports": "list_accounting_bank_imports",
    "GET /accounting/bank-imports/{bank_import_id}": "list_accounting_bank_imports",
    "DELETE /accounting/bank-imports/{bank_import_id}": "delete_accounting_bank_import",
    "GET /accounting/setup/money-accounts/{money_account_id}/csv-mapping": "get_accounting_csv_mapping",  # noqa: E501
    "PUT /accounting/setup/money-accounts/{money_account_id}/csv-mapping": "set_accounting_csv_mapping",  # noqa: E501
    "DELETE /accounting/setup/money-accounts/{money_account_id}/csv-mapping": "delete_accounting_csv_mapping",  # noqa: E501
    "GET /accounting-status": "get_accounting_status",
    "GET /accounting/proposals": "list_accounting_proposals",
    "GET /accounting/proposals/{accounting_proposal_id}": "get_accounting_proposal",
    "GET /accounting/proposals/{accounting_proposal_id}/candidates": "get_accounting_proposal",
    "POST /accounting/proposals/{accounting_proposal_id}/reject": "reject_accounting_proposal",
    "POST /accounting/proposals/{accounting_proposal_id}/reopen": "reopen_accounting_proposal",
    "POST /accounting/proposals/{accounting_proposal_id}/link": "link_accounting_proposal",
    "POST /accounting/proposals/{accounting_proposal_id}/confirm": "confirm_accounting_proposal",
    "POST /accounting/proposals/catch-up": "catch_up_accounting_proposals",
    "GET /accounting/my-expenses": "list_my_expenses",
    "GET /accounting/my-expenses/cost-centers": "list_my_expense_cost_centers",
    "GET /accounting/my-expenses/payout-details": "get_my_payout_details",
    "DELETE /accounting/my-expenses/payout-details": "forget_my_payout_details",
    "GET /accounting/my-expenses/drafts": "list_my_expense_drafts",
    "POST /accounting/my-expenses/drafts": "create_my_expense_draft",
    "GET /accounting/my-expenses/drafts/{accounting_expense_draft_id}": "get_my_expense_draft",
    "PATCH /accounting/my-expenses/drafts/{accounting_expense_draft_id}": "update_my_expense_draft",
    "DELETE /accounting/my-expenses/drafts/{accounting_expense_draft_id}": "delete_my_expense_draft",  # noqa: E501
    "POST /accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit": "submit_my_expense_draft",  # noqa: E501
    "GET /accounting/my-expenses/{accounting_expense_claim_id}": "get_my_expense",
    "PATCH /accounting/my-expenses/{accounting_expense_claim_id}": "update_my_expense",
    "DELETE /accounting/my-expenses/{accounting_expense_claim_id}": "delete_my_expense",
    "GET /accounting/expenses": "list_accounting_expenses",
    "GET /accounting/expenses/members": "list_accounting_expense_members",
    "GET /accounting/expenses/{accounting_expense_claim_id}": "get_accounting_expense",
    "PATCH /accounting/expenses/{accounting_expense_claim_id}": "update_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/ask": "ask_about_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/approve": "approve_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/take-back": "take_back_accounting_expense",  # noqa: E501
    "POST /accounting/expenses/{accounting_expense_claim_id}/reject": "reject_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/pay": "pay_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/take-out": "take_accounting_expense_out",  # noqa: E501
    "GET /accounting/expenses/{accounting_expense_claim_id}/events": "get_accounting_expense",
    "POST /accounting/expenses/{accounting_expense_claim_id}/events": "add_history_correction",
    "GET /accounting/expense-payments": "list_accounting_expense_payments",
    "POST /accounting/expense-payments": "create_accounting_expense_payment",
    "GET /accounting/expense-payments/{accounting_expense_payment_id}": "book_accounting_expense_payment",  # noqa: E501
    "POST /accounting/expense-payments/{accounting_expense_payment_id}/book": "book_accounting_expense_payment",  # noqa: E501
    "DELETE /accounting/expense-payments/{accounting_expense_payment_id}": "cancel_accounting_expense_payment",  # noqa: E501
    "GET /accounting/donors": "list_accounting_donors",
    "GET /accounting/donors/people": "list_accounting_donor_people",
    "POST /accounting/donors": "create_accounting_donor",
    "GET /accounting/donors/{accounting_donor_id}": "update_accounting_donor",
    "PATCH /accounting/donors/{accounting_donor_id}": "update_accounting_donor",
    "DELETE /accounting/donors/{accounting_donor_id}": "delete_accounting_donor",
    "GET /accounting/donations": "list_accounting_donations",
    "GET /accounting/donations/entries": "list_accounting_donation_entries",
    "POST /accounting/donations": "create_accounting_donation",
    "GET /accounting/donations/{accounting_donation_id}": "get_accounting_donation",
    "PATCH /accounting/donations/{accounting_donation_id}": "update_accounting_donation",
    "DELETE /accounting/donations/{accounting_donation_id}": "delete_accounting_donation",
    "PUT /accounting/donations/{accounting_donation_id}/entry": "link_accounting_donation",
    "GET /accounting/donations/{accounting_donation_id}/events": "get_accounting_donation",
    "POST /accounting/donations/{accounting_donation_id}/events": "add_history_correction",
    "POST /accounting/bank-transactions/{bank_transaction_id}/donation": "donate_accounting_bank_transaction",  # noqa: E501
    "GET /accounting/donation-receipts": "list_accounting_donation_receipts",
    "GET /accounting/donation-receipts/{accounting_donation_receipt_id}": "get_accounting_donation_receipt",  # noqa: E501
    "GET /accounting/setup/donations": "get_accounting_donation_setup",
    "PATCH /accounting/setup/donations": "update_accounting_donation_setup",
    "GET /accounting/setup/bank-rules": "list_accounting_bank_rules",
    "POST /accounting/setup/bank-rules": "create_accounting_bank_rule",
    "PATCH /accounting/setup/bank-rules/{bank_rule_id}": "update_accounting_bank_rule",
    "DELETE /accounting/setup/bank-rules/{bank_rule_id}": "delete_accounting_bank_rule",
    "GET /accounting/setup/fiscal-years": "list_accounting_fiscal_years",
    "POST /accounting/setup/fiscal-years": "create_accounting_fiscal_year",
    "DELETE /accounting/setup/fiscal-years/{fiscal_year_id}": "delete_accounting_fiscal_year",
    "GET /accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances": "get_accounting_opening_balances",  # noqa: E501
    "PUT /accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances": "set_accounting_opening_balance",  # noqa: E501
    "GET /accounts/{account_id}/books": "list_accounting_books",
    "GET /accounts/{account_id}/exports": "list_account_exports",
    "POST /accounts/{account_id}/exports": "start_account_export",
    "GET /accounts/{account_id}/stats": "get_account_stats",
    "DELETE /me/avatar": "delete_my_avatar",
    "DELETE /me/calendar": "delete_my_calendar",
    "GET /me/calendar": "get_my_calendar",
    "PUT /me/calendar/kinds": "set_calendar_kinds",
    "GET /members": "list_members",
    "GET /mine/tasks": "list_my_tasks",
    "GET /mine/blocks": "get_my_start_page",
    "PUT /mine/blocks/preferences": "set_start_page_preferences",
    "DELETE /mine/blocks/preferences": "reset_start_page_preferences",
    "DELETE /modules/order": "reset_module_order",
    "PUT /modules/order": "set_module_order",
    "GET /overview": "get_overview",
    "DELETE /overview/preferences": "reset_overview_preferences",
    "PUT /overview/preferences": "set_overview_preferences",
    "GET /permissions": "list_permissions",
    "GET /roles": "list_roles",
    "GET /roles/log": "list_role_log",
    "GET /change-log": "list_change_log",
    "GET /change-log/filters": "list_change_log_filters",
    "GET /usage": "get_usage",
    "GET /settings": "get_group_settings",
    "PUT /settings": "update_group_settings",
    "PUT /settings/slug": "set_group_slug",
    "PUT /settings/modules": "set_group_modules",
    "DELETE /settings/logo": "delete_group_logo",
    "DELETE /settings/heading-font": "delete_group_heading_font",
    "GET /committee/bylaws": "list_bylaws",
    "GET /committee/bylaws/{bylaw_id}": "get_bylaw",
    "GET /committee/bylaws/{bylaw_id}/at": "get_bylaw",
    "GET /committee/bylaws/{bylaw_id}/versions": "get_bylaw",
    "GET /committee/bylaws/{bylaw_id}/versions/{version_id}": "get_bylaw",
    "POST /committee/bylaws": "create_bylaw",
    "PATCH /committee/bylaws/{bylaw_id}": "update_bylaw",
    "POST /committee/bylaws/{bylaw_id}/versions": "create_bylaw_version",
    "PATCH /committee/bylaws/{bylaw_id}/versions/{version_id}": "update_bylaw_version",
    "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/parse": "parse_bylaw_text",
    "GET /committee/bylaws/{bylaw_id}/versions/{version_id}/diff": "diff_bylaw_versions",
    "GET /committee/meetings": "list_meetings",
    "GET /committee/meetings/{meeting_id}": "get_meeting",
    "GET /committee/assemblies": "list_assemblies",
    "GET /committee/assemblies/{meeting_id}": "get_assembly",
    "GET /committee/assemblies/{meeting_id}/invitation": "get_assembly_invitation",
    # The same invitation for readers of the committee: the tool reads it through the route of the
    # assemblies, which ``ausschuss.lesen`` opens as well
    "GET /committee/meetings/{meeting_id}/invitation": "get_assembly_invitation",
    "GET /committee/elections-due": "get_elections_due",
    "GET /committee/mine/signatures": "list_my_signatures",
    "DELETE /committee/meetings/{meeting_id}": "delete_meeting",
    "PATCH /committee/meetings/{meeting_id}": "update_meeting",
    "GET /committee/meetings/{meeting_id}/assembly": "get_assembly_preparation",
    "PUT /committee/meetings/{meeting_id}/attendance/me": "set_my_attendance",
    "PUT /committee/meetings/{meeting_id}/attendances": "set_attendances",
    "POST /committee/meetings/{meeting_id}/cancel": "cancel_meeting",
    "GET /committee/meetings/{meeting_id}/checks": "get_meeting_checks",
    "GET /committee/meetings/{meeting_id}/documents": "list_meeting_documents",
    "GET /committee/meetings/{meeting_id}/elections": "list_elections",
    "POST /committee/meetings/{meeting_id}/elections": "create_election",
    "POST /committee/meetings/{meeting_id}/elections/prepare": "prepare_elections",
    "DELETE /committee/meetings/{meeting_id}/elections/{election_id}": "delete_election",
    "GET /committee/meetings/{meeting_id}/elections/{election_id}": "list_elections",
    "PATCH /committee/meetings/{meeting_id}/elections/{election_id}": "update_election",
    "GET /committee/meetings/{meeting_id}/minutes": "get_minutes",
    "PUT /committee/meetings/{meeting_id}/order": "order_meeting",
    "GET /committee/meetings/{meeting_id}/recipients": "get_meeting_recipients",
    "POST /committee/meetings/{meeting_id}/reinstate": "reinstate_meeting",
    "POST /committee/meetings/{meeting_id}/save-as-template": "save_meeting_as_template",
    "GET /committee/meetings/{meeting_id}/signatures": "get_signatures",
    "POST /committee/meetings/{meeting_id}/status": "set_meeting_status",
    "GET /committee/meetings/{meeting_id}/topic-suggestions": "suggest_meeting_topics",
    "GET /committee/meetings/{meeting_id}/verify": "get_signatures",
    "GET /committee/meetings/{meeting_id}/versions": "list_minutes_versions",
    "GET /committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes": "get_minutes",
    "GET /committee/search": "search_minutes",
    "GET /committee/tasks": "list_committee_tasks",
    "GET /committee/seats": "list_committee_tasks",
    "GET /committee/decisions": "list_decisions",
    "POST /committee/meetings": "plan_meeting",
    "POST /committee/meetings/{meeting_id}/topics": "plan_meeting",
    "GET /committee/meetings/{meeting_id}/carry-over": "plan_meeting",
    "POST /committee/meetings/{meeting_id}/carry-over": "plan_meeting",
    "GET /committee/templates": "plan_meeting",
    "GET /committee/topics": "plan_meeting",
    "POST /committee/meetings/{meeting_id}/items": "write_minutes",
    "PATCH /committee/items/{committee_item_id}": "write_minutes",
    "POST /committee/items/{committee_item_id}/decisions": "write_minutes",
    "POST /committee/tasks": "write_minutes",
    "POST /committee/topics": "add_topic",
    "GET /committee/rubrics": "add_topic",
    "PATCH /committee/tasks/{committee_task_id}": "update_committee_task",
    "GET /organisation/projects": "list_projects",
    "GET /organisation/projects/{project_id}": "get_project",
    "GET /organisation/projects/{project_id}/packages": "get_project",
    "GET /organisation/projects/{project_id}/tasks": "get_project",
    "GET /organisation/projects/{project_id}/milestones": "get_project",
    "GET /organisation/projects/{project_id}/checklists": "get_project",
    "GET /organisation/tasks": "list_open_tasks",
    "POST /organisation/projects/{project_id}/packages": "create_tasks",
    "POST /organisation/projects/{project_id}/tasks": "create_tasks",
    "PATCH /organisation/tasks/{task_id}": "update_task",
    "POST /organisation/tasks/{task_id}/notes": "update_task",
    "POST /organisation/checklist-items/{checklist_item_id}/check": "check_items",
    "POST /organisation/projects/{project_id}/checklists": "create_checklist",
    "POST /organisation/checklists/{checklist_id}/items": "create_checklist",
    "PATCH /organisation/checklist-items/{checklist_item_id}": "update_checklist_item",
    "GET /organisation/templates": "list_project_templates",
    "GET /organisation/templates/{template_id}": "get_project_template",
    "GET /organisation/templates/{template_id}/preview": "plan_from_template",
    "POST /organisation/templates/{template_id}/projects": "plan_from_template",
    "GET /organisation/members": "assign_helpers",
    "GET /organisation/projects/{project_id}/shift-plan": "get_shift_plan",
    "POST /organisation/projects/{project_id}/shift-days": "create_shifts",
    "POST /organisation/projects/{project_id}/shift-areas": "create_shifts",
    "POST /organisation/projects/{project_id}/shift-plan/shifts": "create_shifts",
    "GET /organisation/helpers": "create_helpers",
    "POST /organisation/helpers": "create_helpers",
    "GET /organisation/helpers/settings": "create_helpers",
    "POST /organisation/shifts/{shift_id}/assignments": "assign_helpers",
    "POST /organisation/projects/{project_id}/shift-roles": "assign_helpers",
    "GET /organisation/cash-registers": "list_cash_registers",
    "GET /organisation/projects/{project_id}/cash-registers": "list_cash_registers",
    "POST /organisation/projects/{project_id}/cash-registers": "save_cash_register",
    "GET /organisation/cash-choices": "get_cash_register_choices",
    "GET /organisation/cash-registers/{cash_register_id}": "get_cash_register",
    "PUT /organisation/cash-registers/{cash_register_id}": "save_cash_register",
    "DELETE /organisation/cash-registers/{cash_register_id}": "delete_cash_register",
    "POST /organisation/cash-registers/{cash_register_id}/counts": "save_cash_count",
    "PUT /organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}": "save_cash_count",
    "DELETE /organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}": "delete_cash_register_part",  # noqa: E501
    "POST /organisation/cash-registers/{cash_register_id}/expenses": "save_cash_expense",
    "PUT /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}": "save_cash_expense",  # noqa: E501
    "DELETE /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}": "delete_cash_register_part",  # noqa: E501
    "DELETE /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt": "delete_cash_register_part",  # noqa: E501
    "POST /organisation/cash-registers/{cash_register_id}/split": "split_cash_register",
    "GET /organisation/cash-registers/{cash_register_id}/events": "list_history_events",
    "POST /organisation/cash-registers/{cash_register_id}/events": "add_history_correction",
    "GET /organisation/projects/{project_id}/drinks": "get_drinks",
    "POST /organisation/projects/{project_id}/drinks/articles": "save_drink_article",
    "PUT /organisation/drink-articles/{drink_article_id}": "save_drink_article",
    "DELETE /organisation/drink-articles/{drink_article_id}": "delete_drink_article",
    "GET /organisation/projects/{project_id}/drinks/sources": "list_drink_sources",
    "POST /organisation/projects/{project_id}/drinks/copy": "copy_drink_articles",
    "POST /organisation/projects/{project_id}/drinks/deliveries": "save_drink_delivery",
    "PUT /organisation/drink-deliveries/{drink_delivery_id}": "save_drink_delivery",
    "DELETE /organisation/drink-deliveries/{drink_delivery_id}": "delete_drink_delivery",
    "PUT /organisation/projects/{project_id}/drinks/rest": "save_drinks_rest",
    "GET /organisation/projects/{project_id}/drinks/events": "list_history_events",
    "POST /organisation/projects/{project_id}/drinks/events": "add_history_correction",
    "GET /organisation/projects/{project_id}/feedback": "get_feedback",
    "POST /organisation/projects/{project_id}/feedback": "add_feedback",
    "PATCH /organisation/feedback/{feedback_id}": "evaluate_feedback",
    "POST /organisation/projects/{project_id}/feedback/merge": "evaluate_feedback",
    "POST /organisation/feedback/{feedback_id}/apply-to-template": "apply_feedback_to_template",
    "GET /organisation/feedback/{feedback_id}": "apply_feedback_to_template",
    "POST /organisation/projects": "create_project",
    "DELETE /organisation/projects/{project_id}": "delete_project",
    "PATCH /organisation/projects/{project_id}": "update_project",
    "POST /organisation/projects/{project_id}/bring-categories": "add_project_bring_category",
    "GET /organisation/projects/{project_id}/bring-list": "get_project_bring_list",
    "GET /organisation/projects/{project_id}/committee": "get_project_committee",
    "GET /organisation/projects/{project_id}/budget": "get_project_budget",
    "GET /organisation/projects/{project_id}/cost-center": "get_project_cost_center",
    "PUT /organisation/projects/{project_id}/cost-center": "set_project_cost_center",
    "GET /organisation/projects/{project_id}/contacts": "list_project_contacts",
    "POST /organisation/projects/{project_id}/contacts": "add_project_contact",
    "POST /organisation/projects/{project_id}/copy": "copy_project",
    "GET /organisation/projects/{project_id}/documents": "list_project_documents",
    "GET /organisation/projects/{project_id}/info-sheet": "get_project_info_sheet",
    "PUT /organisation/projects/{project_id}/info-sheet": "set_project_info_sheet",
    "POST /organisation/projects/{project_id}/milestones": "add_project_milestone",
    "GET /organisation/projects/{project_id}/notes": "list_project_notes",
    "POST /organisation/projects/{project_id}/notes": "add_project_note",
    "GET /organisation/projects/{project_id}/people": "list_project_people",
    "GET /organisation/projects/{project_id}/requests": "list_project_requests",
    "POST /organisation/projects/{project_id}/requests": "add_project_requests",
    "POST /organisation/projects/{project_id}/requests/previous": "copy_previous_requests",
    "GET /organisation/projects/{project_id}/reservations": "list_project_reservations",
    "POST /organisation/projects/{project_id}/reservations": "add_project_reservation",
    "POST /organisation/projects/{project_id}/reservations/checklist": "add_reservation_checklist",
    "GET /organisation/projects/{project_id}/review": "get_project_review",
    "PUT /organisation/projects/{project_id}/review": "set_project_review",
    "GET /organisation/projects/{project_id}/setlists": "list_project_setlists",
    "POST /organisation/projects/{project_id}/setlists": "add_project_setlist",
    "POST /organisation/projects/{project_id}/shift": "move_project_days",
    "GET /organisation/projects/{project_id}/shift-plan/elsewhere": "assign_helpers",
    "GET /organisation/projects/{project_id}/shift-plan/people": "list_shift_plan_people",
    "POST /organisation/projects/{project_id}/template": "save_project_as_template",
    "GET /organisation/projects/{project_id}/timeline": "get_project_timeline",
    "POST /organisation/templates": "create_project_template",
    "DELETE /organisation/templates/{template_id}": "delete_project_template",
    "PUT /organisation/templates/{template_id}": "update_project_template",
    "DELETE /organisation/bring-categories/{bring_category_id}": "delete_bring_category",
    "GET /organisation/bring-categories/{bring_category_id}": "get_bring_category",
    "PATCH /organisation/bring-categories/{bring_category_id}": "update_bring_category",
    "POST /organisation/bring-categories/{bring_category_id}/pledges": "add_bring_pledge",
    "DELETE /organisation/bring-pledges/{bring_pledge_id}": "delete_bring_pledge",
    "PATCH /organisation/bring-pledges/{bring_pledge_id}": "update_bring_pledge",
    "GET /organisation/bring-slip-templates": "list_bring_slip_templates",
    "POST /organisation/bring-slip-templates": "create_bring_slip_template",
    "POST /organisation/bring-slip-templates/example": "create_example_bring_slip_template",
    "DELETE /organisation/bring-slip-templates/{slip_template_id}": "delete_bring_slip_template",
    "GET /organisation/bring-slip-templates/{slip_template_id}": "get_bring_slip_template",
    "PATCH /organisation/bring-slip-templates/{slip_template_id}": "update_bring_slip_template",
    "DELETE /organisation/bring-slip-templates/{slip_template_id}/image": "remove_bring_slip_template_image",  # noqa: E501
    "DELETE /organisation/helper-requests/{helper_request_id}": "delete_helper_request",
    "GET /organisation/helper-requests/{helper_request_id}": "get_helper_request",
    "PATCH /organisation/helper-requests/{helper_request_id}": "update_helper_request",
    "GET /organisation/helper-requests/{helper_request_id}/events": "list_helper_request_events",
    "POST /organisation/helper-requests/{helper_request_id}/events": "add_helper_request_event",
    "POST /organisation/helpers/from-members": "add_helpers_from_members",
    "POST /organisation/feedback/{feedback_id}/unmerge": "unmerge_feedback",
    "DELETE /organisation/projects/{project_id}/info-sheet": "reset_project_info_sheet",
    "GET /organisation/print-templates": "list_print_templates",
    "PUT /organisation/print-templates/{print_kind}": "set_print_template",
    "DELETE /organisation/print-templates/{print_kind}": "reset_print_template",
    "PATCH /organisation/helpers/settings": "update_helper_settings",
    "DELETE /organisation/helpers/{helper_id}": "delete_helper",
    "GET /organisation/helpers/register-candidates": "list_helper_register_candidates",
    "POST /organisation/helpers/from-register": "add_helpers_from_register",
    "PUT /organisation/helpers/{helper_id}/register-person": "link_helper_to_register",
    "GET /organisation/helpers/{helper_id}": "get_helper",
    "PATCH /organisation/helpers/{helper_id}": "update_helper",
    "GET /organisation/helpers/{helper_id}/requests": "list_helper_projects",
    "DELETE /organisation/packages/{package_id}": "delete_work_package",
    "PATCH /organisation/packages/{package_id}": "update_work_package",
    "DELETE /organisation/shift-areas/{shift_area_id}": "delete_shift_area",
    "PATCH /organisation/shift-areas/{shift_area_id}": "update_shift_area",
    "DELETE /organisation/shift-assignments/{shift_assignment_id}": "remove_shift_assignment",
    "PATCH /organisation/shift-assignments/{shift_assignment_id}": "update_shift_assignment",
    "DELETE /organisation/shift-days/{shift_day_id}": "delete_shift_day",
    "PATCH /organisation/shift-days/{shift_day_id}": "update_shift_day",
    "DELETE /organisation/shift-roles/{shift_role_id}": "delete_shift_duty",
    "DELETE /organisation/shifts/{shift_id}": "delete_shift",
    "GET /organisation/shifts/{shift_id}": "get_shift",
    "PATCH /organisation/shifts/{shift_id}": "update_shift",
    "GET /organisation/contacts": "list_contacts",
    "POST /organisation/contacts": "create_contact",
    "GET /organisation/contacts/{contact_id}": "get_contact",
    "PATCH /organisation/contacts/{contact_id}": "update_contact",
    "DELETE /organisation/contacts/{contact_id}": "delete_contact",
    "PATCH /organisation/contact-links/{contact_link_id}": "update_contact_link",
    "DELETE /organisation/contact-links/{contact_link_id}": "delete_contact_link",
    "GET /organisation/documents/{document_id}": "get_document",
    "PATCH /organisation/documents/{document_id}": "update_document",
    "DELETE /organisation/documents/{document_id}": "delete_document",
    "GET /organisation/notes/{note_id}": "get_note",
    "PATCH /organisation/notes/{note_id}": "update_note",
    "DELETE /organisation/notes/{note_id}": "delete_note",
    "PATCH /organisation/milestones/{milestone_id}": "update_milestone",
    "DELETE /organisation/milestones/{milestone_id}": "delete_milestone",
    "GET /organisation/tasks/{task_id}": "get_task",
    "DELETE /organisation/tasks/{task_id}": "delete_task",
    "POST /organisation/tasks/{task_id}/done": "update_task",
    "GET /organisation/mine": "get_my_organisation_tasks",
    "POST /organisation/mine/checklist-items/{checklist_item_id}/check": "check_my_checklist_item",
    "POST /organisation/mine/{task_id}/notes": "add_my_task_note",
    "POST /organisation/mine/{task_id}/status": "set_my_task_status",
    "GET /organisation/checklists/{checklist_id}": "get_checklist",
    "GET /organisation/checklists/{checklist_id}/items": "get_checklist",
    "PATCH /organisation/checklists/{checklist_id}": "update_checklist",
    "POST /organisation/checklists/{checklist_id}/reset": "reset_checklist",
    "DELETE /organisation/checklists/{checklist_id}": "delete_checklist",
    "DELETE /organisation/checklist-items/{checklist_item_id}": "delete_checklist_item",
    "GET /organisation/reservations/{reservation_id}": "get_reservation",
    "PATCH /organisation/reservations/{reservation_id}": "update_reservation",
    "DELETE /organisation/reservations/{reservation_id}": "delete_reservation",
    "DELETE /organisation/references/{reference_id}": "delete_project_setlist_link",
    "DELETE /organisation/feedback/{feedback_id}": "delete_feedback",
    "GET /committee": "get_committee_info",
    "GET /register": "get_register_info",
    "GET /register/own-lists": "list_register_own_lists",
    "POST /register/own-lists": "create_register_own_list",
    "GET /register/own-lists/{own_list_id}": "get_register_own_list",
    "PATCH /register/own-lists/{own_list_id}": "update_register_own_list",
    "DELETE /register/own-lists/{own_list_id}": "delete_register_own_list",
    "GET /register/own-lists/{own_list_id}/table": "get_register_own_list",
    "POST /register/own-lists/{own_list_id}/copy": "copy_register_own_list",
    "GET /register/values": "list_register_values",
    "POST /register/values": "create_register_value",
    "PUT /register/values/order": "reorder_register_values",
    "PATCH /register/values/{value_id}": "update_register_value",
    "DELETE /register/values/{value_id}": "delete_register_value",
    "GET /register/people": "search_register_people",
    "POST /register/people": "create_register_person",
    "GET /register/people/{person_id}": "get_register_person",
    "PATCH /register/people/{person_id}": "update_register_person",
    "DELETE /register/people/{person_id}/access-link": "revoke_register_access_link",
    "GET /register/users": "list_register_user_candidates",
    "PUT /register/people/{person_id}/user": "link_register_user",
    "DELETE /register/people/{person_id}/user": "unlink_register_user",
    "GET /register/me": "get_my_register_entry",
    "PATCH /register/me": "update_my_register_entry",
    "POST /register/me/contacts": "add_my_register_contact",
    "PATCH /register/me/contacts/{own_contact_id}": "update_my_register_contact",
    "DELETE /register/me/contacts/{own_contact_id}": "delete_my_register_contact",
    "PUT /register/people/{person_id}/consents": "set_register_consents",
    "GET /register/changes": "list_register_changes",
    "POST /register/changes/{notice_id}/done": "resolve_register_change",
    "GET /register/fields": "list_register_fields",
    "POST /register/fields": "create_register_field",
    "PUT /register/fields/order": "reorder_register_fields",
    "PATCH /register/fields/{field_id}": "update_register_field",
    "DELETE /register/fields/{field_id}": "delete_register_field",
    "PUT /register/people/{person_id}/fields": "set_register_field_values",
    "DELETE /register/people/{person_id}/photo": "delete_register_person_photo",
    "DELETE /register/me/photo": "delete_my_register_photo",
    # Relations and guardians (#716): the own tools take the maintained child as `person`
    "GET /register/people/{person_id}/relations": "list_register_relations",
    "POST /register/people/{person_id}/relations": "add_register_relation",
    "DELETE /register/people/{person_id}/relations/{relation_id}": "remove_register_relation",
    # Honours (#717): catalogue, honours of a person and the ones falling due
    "GET /register/honour-catalog": "list_register_honours",
    "POST /register/honour-catalog": "create_register_honour",
    "POST /register/honour-catalog/defaults": "create_default_register_honours",
    "PUT /register/honour-catalog/order": "reorder_register_honours",
    "PATCH /register/honour-catalog/{honour_id}": "update_register_honour",
    "DELETE /register/honour-catalog/{honour_id}": "delete_register_honour",
    "GET /register/honour-settings": "get_register_honour_settings",
    "PATCH /register/honour-settings": "update_register_honour_settings",
    "GET /register/people/{person_id}/honours": "list_register_person_honours",
    "POST /register/people/{person_id}/honours": "add_register_person_honour",
    "PATCH /register/people/{person_id}/honours/{honour_entry_id}": "update_register_person_honour",  # noqa: E501
    "DELETE /register/people/{person_id}/honours/{honour_entry_id}": "delete_register_person_honour",  # noqa: E501
    "DELETE /register/people/{person_id}/honours/{honour_entry_id}/certificate": "delete_register_certificate",  # noqa: E501
    "GET /register/honours/due": "list_due_register_honours",
    "GET /register/honours/honorary": "list_open_honorary_members",
    "POST /register/people/{person_id}/honours/{honour_entry_id}/honorary-status": "enter_honorary_status",  # noqa: E501
    "GET /register/upcoming": "get_register_upcoming",
    "GET /register/people/{person_id}/erasure": "check_register_person_erasure",
    "GET /register/privacy": "get_register_privacy",
    "PUT /register/privacy": "set_register_privacy",
    "GET /register/bank-log": "get_register_bank_log",
    "GET /register/lineup": "get_register_lineup",
    "GET /register/people/{person_id}/events": "get_register_person_history",
    "POST /register/people/{person_id}/events": "add_register_person_correction",
    "GET /register/lists/{list_kind}": "get_register_list",
    "POST /register/honours/plan": "plan_register_honours",
    "POST /register/honours/award": "award_register_honours",
    "POST /register/honours/unplan": "unplan_register_honours",
    "POST /register/honours/topic": "submit_register_honours_topic",
    # Fees and bank data (#719)
    "GET /register/fee-kinds": "list_register_fee_kinds",
    "POST /register/fee-kinds": "create_register_fee_kind",
    "PATCH /register/fee-kinds/{fee_kind_id}": "update_register_fee_kind",
    "DELETE /register/fee-kinds/{fee_kind_id}": "delete_register_fee_kind",
    "GET /register/fee-settings": "get_register_fee_settings",
    "PATCH /register/fee-settings": "update_register_fee_settings",
    "GET /register/joining-forms": "get_register_joining_forms",
    "PATCH /register/joining-forms/{books_id}": "update_register_joining_form",
    "GET /register/fee-runs": "list_register_fee_runs",
    "POST /register/fee-runs": "create_register_fee_run",
    "GET /register/fee-runs/{fee_run_id}": "get_register_fee_run",
    "GET /register/fee-runs/{fee_run_id}/preview": "get_register_fee_run",
    "GET /register/fee-runs/{fee_run_id}/debits": "get_register_fee_run",
    "PATCH /register/fee-runs/{fee_run_id}": "update_register_fee_run",
    "DELETE /register/fee-runs/{fee_run_id}": "delete_register_fee_run",
    "PUT /register/fee-runs/{fee_run_id}/exclusions/{person_id}": "exclude_from_register_fee_run",
    "DELETE /register/fee-runs/{fee_run_id}/exclusions/{person_id}": "exclude_from_register_fee_run",  # noqa: E501
    "POST /register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return": "return_register_fee_debit",  # noqa: E501
    "GET /register/fee-charges": "list_register_fee_charges",
    "GET /register/fee-charges/bank-matches": "list_register_fee_bank_matches",
    "POST /register/fee-charges/payments": "record_register_fee_payment",
    "DELETE /register/fee-charges/{fee_charge_id}/payment": "undo_register_fee_payment",
    "POST /register/fee-charges/{fee_charge_id}/waiver": "waive_register_fee_charge",
    "DELETE /register/fee-charges/{fee_charge_id}/waiver": "undo_register_fee_waiver",
    "PATCH /register/fee-charges/{fee_charge_id}": "update_register_fee_charge",
    "GET /register/people/{person_id}/fee-account": "get_register_person_fee_account",
    "GET /register/people/{person_id}/fees": "list_register_person_fees",
    "POST /register/people/{person_id}/fees": "add_register_person_fee",
    "PATCH /register/people/{person_id}/fees/{fee_id}": "update_register_person_fee",
    "DELETE /register/people/{person_id}/fees/{fee_id}": "delete_register_person_fee",
    "GET /register/people/{person_id}/bank": "get_register_person_bank",
    "PATCH /register/people/{person_id}/bank": "update_register_person_bank",
    "PATCH /register/people/{person_id}/bank/mandates/{books_id}": "update_register_person_mandate",
    # Qualifications and teacher data (#718)
    "GET /register/qualifications": "list_register_qualifications",
    "GET /register/people/{person_id}/qualifications": "list_register_person_qualifications",
    "POST /register/people/{person_id}/qualifications": "add_register_person_qualification",
    "PATCH /register/people/{person_id}/qualifications/{qualification_entry_id}": "update_register_person_qualification",  # noqa: E501
    "DELETE /register/people/{person_id}/qualifications/{qualification_entry_id}": "delete_register_person_qualification",  # noqa: E501
    "DELETE /register/people/{person_id}/qualifications/{qualification_entry_id}/proof": "delete_register_qualification_proof",  # noqa: E501
    "GET /register/people/{person_id}/teacher": "get_register_teacher",
    "PATCH /register/people/{person_id}/teacher": "update_register_teacher",
    "DELETE /register/people/{person_id}/teacher": "delete_register_teacher",
    "GET /register/me/people": "list_my_register_people",
    "GET /register/me/people/{person_id}": "get_my_register_entry",
    "PATCH /register/me/people/{person_id}": "update_my_register_entry",
    "POST /register/me/people/{person_id}/contacts": "add_my_register_contact",
    "PATCH /register/me/people/{person_id}/contacts/{own_contact_id}": "update_my_register_contact",
    "DELETE /register/me/people/{person_id}/contacts/{own_contact_id}": "delete_my_register_contact",  # noqa: E501
    "DELETE /register/me/people/{person_id}/photo": "delete_my_register_photo",
    "POST /register/people/bulk-periods": "bulk_register_periods",
    "POST /register/people/{person_id}/{period_kind}": "add_register_period",
    "POST /register/people/{person_id}/{period_kind}/switch": "switch_register_period",
    "PATCH /register/people/{person_id}/{period_kind}/{period_id}": "update_register_period",
    "DELETE /register/people/{person_id}/{period_kind}/{period_id}": "delete_register_period",
    "GET /committee/overview": "get_committee_overview",
    "GET /committee/linkable-projects": "list_linkable_projects",
    "GET /committee/letters": "list_committee_letters",
    "POST /committee/letters": "create_committee_letter",
    "GET /committee/letters/{letter_id}": "get_committee_letter",
    "PATCH /committee/letters/{letter_id}": "update_committee_letter",
    "DELETE /committee/letters/{letter_id}": "delete_committee_letter",
    "POST /committee/letters/{letter_id}/mark-sent": "mark_committee_letter_sent",
    "GET /committee/letters/{letter_id}/events": "list_history_events",
    "POST /committee/letters/{letter_id}/events": "add_history_correction",
    "POST /committee/letters/{letter_id}/copy": "copy_committee_letter",
    "GET /addresses": "list_addresses",
    "POST /addresses": "create_address",
    "PATCH /addresses/{address_id}": "update_address",
    "DELETE /addresses/{address_id}": "delete_address",
    "GET /committee/letter-templates": "list_committee_letter_templates",
    "POST /committee/letter-templates": "create_committee_letter_template",
    "PATCH /committee/letter-templates/{letter_template_id}": "update_committee_letter_template",
    "DELETE /committee/letter-templates/{letter_template_id}": "delete_committee_letter_template",
    "GET /committee/letter-settings": "get_committee_letter_settings",
    "PUT /committee/letter-settings": "set_committee_letter_settings",
    "GET /committee/appointments": "list_committee_appointments",
    "POST /committee/appointments": "create_committee_appointment",
    "PATCH /committee/appointments/{appointment_id}": "update_committee_appointment",
    "DELETE /committee/appointments/{appointment_id}": "delete_committee_appointment",
    "GET /committee/birthdays": "list_committee_birthdays",
    "POST /committee/birthdays": "create_committee_birthday",
    "GET /committee/birthdays/register": "list_committee_register_birthdays",
    "POST /committee/birthdays/from-register": "take_committee_birthday_from_register",
    "PATCH /committee/birthdays/{birthday_id}": "update_committee_birthday",
    "DELETE /committee/birthdays/{birthday_id}": "delete_committee_birthday",
    "DELETE /committee/bylaws/{bylaw_id}": "delete_bylaw",
    "DELETE /committee/bylaws/{bylaw_id}/versions/{version_id}": "delete_bylaw_version",
    "PATCH /committee/decisions/{decision_id}": "update_committee_decision",
    "DELETE /committee/decisions/{decision_id}": "delete_committee_decision",
    "GET /committee/decisions/{decision_id}/links": "list_decision_links",
    "POST /committee/decisions/{decision_id}/links": "link_decision_to_project",
    "DELETE /committee/decisions/{decision_id}/links/{committee_decision_link_id}": "unlink_decision_from_project",  # noqa: E501
    "GET /committee/documents/{committee_document_id}": "get_committee_document",
    "DELETE /committee/documents/{committee_document_id}": "delete_committee_document",
    "DELETE /committee/items/{committee_item_id}": "delete_committee_item",
    "GET /committee/items/{committee_item_id}/links": "list_item_links",
    "POST /committee/items/{committee_item_id}/links": "link_item_to_project",
    "DELETE /committee/items/{committee_item_id}/links/{committee_item_link_id}": "unlink_item_from_project",  # noqa: E501
    "GET /committee/items/{committee_item_id}/links/{committee_item_link_id}/status": "get_item_project_status",  # noqa: E501
    "POST /committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt": "take_over_project_status",  # noqa: E501
    "GET /committee/mine/tasks": "list_my_committee_tasks",
    "PATCH /committee/mine/tasks/{committee_task_id}": "update_my_committee_task",
    "GET /committee/office-settings": "get_committee_office_settings",
    "PUT /committee/office-settings": "set_committee_office_settings",
    "GET /committee/offices": "list_committee_offices",
    "POST /committee/offices": "create_committee_office",
    "POST /committee/offices/defaults": "create_default_committee_offices",
    "GET /committee/offices/hints": "get_committee_office_hints",
    "GET /committee/offices/history": "list_committee_office_history",
    "DELETE /committee/offices/{office_id}": "delete_committee_office",
    "PATCH /committee/offices/{office_id}": "update_committee_office",
    "GET /committee/reminder-settings": "get_committee_reminder_settings",
    "PUT /committee/reminder-settings": "set_committee_reminder_settings",
    "POST /committee/rubrics": "create_committee_rubric",
    "POST /committee/rubrics/defaults": "create_default_committee_rubrics",
    "PUT /committee/rubrics/order": "order_committee_rubrics",
    "DELETE /committee/rubrics/{rubric_id}": "delete_committee_rubric",
    "GET /committee/rubrics/{rubric_id}": "get_committee_rubric",
    "PATCH /committee/rubrics/{rubric_id}": "update_committee_rubric",
    "POST /committee/seats": "create_committee_seat",
    "PUT /committee/seats/order": "order_committee_seats",
    "PUT /committee/offices/order": "order_committee_offices",
    "POST /committee/meetings/{meeting_id}/sections": "add_meeting_section",
    "DELETE /committee/meetings/{meeting_id}/sections/{section_id}": "delete_meeting_section",
    "DELETE /committee/seats/{seat_id}": "delete_committee_seat",
    "GET /committee/seats/{seat_id}": "get_committee_seat",
    "PATCH /committee/seats/{seat_id}": "update_committee_seat",
    "GET /committee/signing-settings": "get_committee_signing_settings",
    "DELETE /committee/tasks/{committee_task_id}": "delete_committee_task",
    "POST /committee/tasks/{committee_task_id}/handover": "hand_over_committee_task",
    "POST /committee/templates": "create_committee_template",
    "POST /committee/templates/general-assembly-default": "create_general_assembly_template",
    "DELETE /committee/templates/{committee_template_id}": "delete_committee_template",
    "GET /committee/templates/{committee_template_id}": "get_committee_template",
    "PATCH /committee/templates/{committee_template_id}": "update_committee_template",
    "POST /committee/templates/{committee_template_id}/copy": "copy_committee_template",
    "GET /committee/topics/{topic_id}": "get_committee_topic",
    "PATCH /committee/topics/{topic_id}": "update_committee_topic",
    "DELETE /committee/topics/{topic_id}": "delete_committee_topic",
}

# Routes without a tool by decision, with the reason. A new entry needs a real reason of one of the
# kinds below; "no time" is a gap and goes nowhere: the route gets its tool.
EXCEPTIONS: dict[str, str] = {
    # Photos of the member records (#716): the picture is binary, the upload is multipart
    "GET /register/people/{person_id}/photo": BINARY,
    "POST /register/people/{person_id}/photo": UPLOAD,
    "POST /register/import/analyze": UPLOAD,
    "POST /register/import/apply": UPLOAD,
    "POST /register/import/photos": UPLOAD,
    "POST /register/import/history/analyze": UPLOAD,
    "POST /register/import/history/apply": UPLOAD,
    "GET /register/me/photo": BINARY,
    "POST /register/me/photo": UPLOAD,
    "GET /register/me/people/{person_id}/photo": BINARY,
    "POST /register/me/people/{person_id}/photo": UPLOAD,
    # Certificates and the order list of the honours (#717): files and a download
    "GET /register/people/{person_id}/honours/{honour_entry_id}/certificate": BINARY,
    "POST /register/people/{person_id}/honours/{honour_entry_id}/certificate": UPLOAD,
    # The change log as file (#1458), list_change_log reads the same entries
    "GET /change-log.csv": BINARY,
    "GET /register/honours/due.csv": BINARY,
    "GET /register/joining-forms/{books_id}/form.pdf": BINARY,
    "GET /accounting/expense-sheet.pdf": BINARY,
    # Proofs of the qualifications (#718): files
    "GET /register/people/{person_id}/qualifications/{qualification_entry_id}/proof": BINARY,
    "POST /register/people/{person_id}/qualifications/{qualification_entry_id}/proof": UPLOAD,
    "GET /admin/accounts": APP_ADMIN,
    "GET /admin/accounts/{account_id}": APP_ADMIN,
    "GET /admin/groups": APP_ADMIN,
    "GET /admin/stats": APP_ADMIN,
    "GET /admin/general": APP_ADMIN,
    "POST /admin/accounts": APP_ADMIN,
    "POST /admin/accounts/import": APP_ADMIN,
    "PATCH /admin/accounts/{account_id}": APP_ADMIN,
    "POST /admin/accounts/{account_id}/groups": APP_ADMIN,
    "POST /admin/accounts/{account_id}/owners": APP_ADMIN,
    "DELETE /admin/accounts/{account_id}/owners/{user_id}": APP_ADMIN,
    "PUT /admin/accounts/{account_id}/quota": APP_ADMIN,
    "POST /admin/groups": APP_ADMIN,
    "GET /admin/quota-profiles": APP_ADMIN,
    "POST /admin/quota-profiles": APP_ADMIN,
    "PUT /admin/quota-profiles/{profile_id}": APP_ADMIN,
    "DELETE /admin/quota-profiles/{profile_id}": APP_ADMIN,
    "GET /admin/catalog": APP_ADMIN,
    "POST /admin/catalog": APP_ADMIN,
    "PUT /admin/catalog/{piece_id}": APP_ADMIN,
    "DELETE /admin/catalog/{piece_id}": APP_ADMIN,
    "GET /admin/instruments": APP_ADMIN,
    "POST /admin/instruments": APP_ADMIN,
    "PUT /admin/instruments/order": APP_ADMIN,
    "POST /admin/instruments/{instrument_id}/move": APP_ADMIN,
    "PATCH /admin/instruments/{instrument_id}": APP_ADMIN,
    "DELETE /admin/instruments/{instrument_id}": APP_ADMIN,
    "POST /admin/instruments/{instrument_id}/synonyms": APP_ADMIN,
    "DELETE /admin/instruments/{instrument_id}/synonyms/{synonym_id}": APP_ADMIN,
    # Locked for the assistant by decision (`refuse_assistant`, #602): a person does this
    "POST /accounting/locking": ASSISTANT_LOCK,
    "POST /organisation/cash-registers/{cash_register_id}/reopen": NO_WAY_BACK,
    "DELETE /register/people/{person_id}": NO_WAY_BACK,
    "POST /register/people/{person_id}/access-link": NO_WAY_BACK,
    "POST /register/privacy/{person_id}/erase": NO_WAY_BACK,
    "DELETE /register/people/{person_id}/bank": NO_WAY_BACK,
    "POST /accounting/entries/{accounting_entry_id}/reverse": ASSISTANT_LOCK,
    "POST /accounting/setup/fiscal-years/{fiscal_year_id}/close": ASSISTANT_LOCK,
    "POST /accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired": ASSISTANT_LOCK,
    "POST /organisation/cash-registers/{cash_register_id}/confirm": ASSISTANT_LOCK,
    "POST /committee/bylaws/{bylaw_id}/versions/{version_id}/status": ASSISTANT_LOCK,
    "PUT /accounts/{account_id}/modules/{key}/group": RIGHTS_LOCK,
    # Which group keeps whose books decides who sees them (#1390)
    "POST /accounts/{account_id}/books": RIGHTS_LOCK,
    "PATCH /accounts/{account_id}/books/{books_id}": RIGHTS_LOCK,
    "DELETE /accounts/{account_id}/books/{books_id}": RIGHTS_LOCK,
    "POST /accounts/{account_id}/books/{books_id}/groups": RIGHTS_LOCK,
    "POST /committee/decisions/{decision_id}/adopt-bylaw": ASSISTANT_LOCK,
    "POST /committee/meetings/{meeting_id}/elections/{election_id}/adopt": ASSISTANT_LOCK,
    "POST /committee/meetings/{meeting_id}/import-close": ASSISTANT_LOCK,
    "POST /committee/meetings/{meeting_id}/send": ASSISTANT_LOCK,
    "POST /committee/meetings/{meeting_id}/signatures": ASSISTANT_LOCK,
    # Rights are changed by a person in Tutti (roles, members' roles) and the secret link stays
    # with the member (#865)
    "POST /me/calendar": SECRET_LINK,
    "PUT /members/{membership_id}/roles": RIGHTS_LOCK,
    "POST /roles": RIGHTS_LOCK,
    "DELETE /roles/{role_id}": RIGHTS_LOCK,
    "PUT /roles/{role_id}": RIGHTS_LOCK,
    "POST /inventory/mine/confirm": ASSISTANT_LOCK,
    # Binary answer (PDF, CSV, spreadsheet, image, file): a tool answers with JSON text
    "GET /accounts/{account_id}/exports/{export_id}/download": BINARY,
    "GET /export/{module}/{module_export_id}/download": BINARY,
    "GET /committee/bylaws/{bylaw_id}/current.pdf": BINARY,
    "GET /committee/bylaws/{bylaw_id}/versions/{version_id}.pdf": BINARY,
    "GET /committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf": BINARY,
    "GET /committee/decisions.csv": BINARY,
    "GET /committee/documents/{committee_document_id}/file": BINARY,
    "GET /committee/documents/{committee_document_id}/preview": BINARY,
    "GET /committee/letters/{letter_id}/pdf": BINARY,
    "GET /committee/meetings/{meeting_id}/agenda.pdf": BINARY,
    "GET /committee/meetings/{meeting_id}/minutes.pdf": BINARY,
    "GET /committee/meetings/{meeting_id}/invitation.pdf": BINARY,
    "GET /committee/assemblies/{meeting_id}/invitation.pdf": BINARY,
    "GET /committee/assemblies/{meeting_id}/minutes.pdf": BINARY,
    "GET /imports/{job_id}/pages/{page}/preview.png": BINARY,
    "GET /inventory/export": BINARY,
    "GET /inventory/items/{item_id}/attachments/{attachment_id}/file": BINARY,
    "GET /inventory/items/{item_id}/attachments/{attachment_id}/preview": BINARY,
    "POST /inventory/labels": BINARY,
    "GET /inventory/mine/statement": BINARY,
    "GET /loans/people/loans/{loan_id}/statement": BINARY,
    "GET /loans/people/members/{membership_id}/statement": BINARY,
    "GET /loans/{loan_id}/receipt": BINARY,
    "GET /loans/{loan_id}/slip": BINARY,
    "GET /organisation/bring-slip-templates/{slip_template_id}/image": BINARY,
    "GET /organisation/documents/{document_id}/file": BINARY,
    "GET /organisation/documents/{document_id}/preview": BINARY,
    "GET /organisation/cash-registers/{cash_register_id}/files/{cash_file_id}": BINARY,
    "GET /organisation/cash-registers/{cash_register_id}/sheet": BINARY,
    "GET /organisation/projects/{project_id}/drinks/sheet": BINARY,
    "GET /organisation/feedback/{feedback_id}/photos/{photo_id}/file": BINARY,
    "GET /organisation/feedback/{feedback_id}/photos/{photo_id}/preview": BINARY,
    "GET /organisation/mine/info-sheet.pdf": BINARY,
    "GET /organisation/projects/{project_id}/bring-slips.pdf": BINARY,
    "GET /organisation/projects/{project_id}/info-sheets.pdf": BINARY,
    "POST /organisation/helpers/import": UPLOAD,
    "GET /organisation/projects/{project_id}/requests/export": BINARY,
    "GET /organisation/projects/{project_id}/shift-plan.pdf": BINARY,
    "POST /scores/labels": BINARY,
    "GET /scores/{score_set_id}/receipt": BINARY,
    "GET /part-requests/print.pdf": BINARY,
    "GET /scores/{score_set_id}/files/{file_id}": BINARY,
    "GET /setlists/{setlist_id}/gema.csv": BINARY,
    "GET /setlists/{setlist_id}/toc": BINARY,
    # File upload (multipart): a tool cannot carry the file
    "POST /accounting/bank-imports": UPLOAD,
    "POST /accounting/import/analyze": UPLOAD,
    "POST /accounting/import/apply": UPLOAD,
    "POST /accounting/documents": UPLOAD,
    "GET /accounting/documents/{accounting_document_id}/file": BINARY,
    "POST /accounting/my-expenses": UPLOAD,
    "GET /accounting/my-expenses/drafts/{accounting_expense_draft_id}/file": BINARY,
    "PUT /accounting/my-expenses/drafts/{accounting_expense_draft_id}/file": UPLOAD,
    "GET /accounting/my-expenses/{accounting_expense_claim_id}/file": BINARY,
    "PUT /accounting/my-expenses/{accounting_expense_claim_id}/file": UPLOAD,
    "POST /accounting/expenses": UPLOAD,
    "GET /accounting/expenses/{accounting_expense_claim_id}/file": BINARY,
    "PUT /accounting/expenses/{accounting_expense_claim_id}/file": UPLOAD,
    "POST /accounting/expenses/{accounting_expense_claim_id}/approve-second": SECOND_PERSON,
    "GET /accounting/expense-payments/{accounting_expense_payment_id}/file": PAYMENT_FILE,
    "GET /register/fee-runs/{fee_run_id}/file": PAYMENT_FILE,
    "POST /register/fee-runs/{fee_run_id}/close": FEE_RUN,
    "POST /register/fee-runs/{fee_run_id}/cancel": FEE_RUN,
    "POST /accounting/donations/{accounting_donation_id}/receipt": DONATION_RECEIPT,
    "POST /accounting/donation-receipts": DONATION_RECEIPT,
    "POST /accounting/donation-receipts/mail": DONATION_RECEIPT,
    "POST /accounting/donation-receipts/{accounting_donation_receipt_id}/cancel": DONATION_RECEIPT,
    "POST /accounting/donation-receipts/{accounting_donation_receipt_id}/mail": DONATION_RECEIPT,
    "GET /accounting/donation-receipts/file": BINARY,
    "POST /accounting/audits/{accounting_audit_id}/close": AUDIT_RESULT,
    "DELETE /accounting/audits/{accounting_audit_id}": AUDIT_RESULT,
    "GET /accounting/audits/{accounting_audit_id}/report": BINARY,
    "GET /accounting/audits/{accounting_audit_id}/receipts": BINARY,
    "GET /accounting/reports/budget/export": BINARY,
    "GET /accounting/reports/annual/export": BINARY,
    "GET /accounting/reports/spheres/export": BINARY,
    "GET /accounting/donation-receipts/{accounting_donation_receipt_id}/file": BINARY,
    "GET /accounting/setup/donations/signature": BINARY,
    "GET /accounting/setup/donations/sample": BINARY,
    "PUT /accounting/setup/donations/signature": UPLOAD,
    "DELETE /accounting/setup/donations/signature": SIGNATURE,
    "POST /committee/meetings/import": UPLOAD,
    "GET /members/candidates": MEMBERSHIP_LOCK,
    "POST /members": MEMBERSHIP_LOCK,
    "GET /register/admissions": MEMBERSHIP_LOCK,
    "POST /register/admissions": MEMBERSHIP_LOCK,
    "DELETE /members/{membership_id}": MEMBERSHIP_LOCK,
    "PUT /roles/{role_id}/members/{membership_id}": RIGHTS_LOCK,
    "DELETE /roles/{role_id}/members/{membership_id}": RIGHTS_LOCK,
    "POST /leave": MEMBERSHIP_LOCK,
    "PUT /settings/logo": UPLOAD,
    "PUT /settings/heading-font": UPLOAD,
    "POST /committee/meetings/{meeting_id}/documents": UPLOAD,
    "POST /forscore-sync/read": UPLOAD,
    "POST /imports": UPLOAD,
    "POST /inventory/import/analyze": UPLOAD,
    "POST /inventory/import/apply": UPLOAD,
    "POST /inventory/items/{item_id}/attachments": UPLOAD,
    "POST /inventory/mine/{item_id}/reports": UPLOAD,
    "PUT /me/avatar": UPLOAD,
    "PUT /organisation/bring-slip-templates/{slip_template_id}/image": UPLOAD,
    "PUT /organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt": UPLOAD,  # noqa: E501
    "POST /organisation/feedback/{feedback_id}/photo": UPLOAD,
    "POST /organisation/projects/{project_id}/documents": UPLOAD,
    "POST /scores/{score_set_id}/files": UPLOAD,
    "PUT /scores/{score_set_id}/receipt": UPLOAD,
    "POST /stock-import": UPLOAD,
    # Only for the apps or the login: sync cursors, forScore, demo login, server data, links
    "GET /accounting/my-expenses/sync": APP_ONLY,
    "GET /accounting/sync": APP_ONLY,
    "GET /sync": APP_ONLY,
    "GET /committee/sync": APP_ONLY,
    "GET /register/sync": APP_ONLY,
    "POST /demo/token": APP_ONLY,
    "GET /demo/users": APP_ONLY,
    "GET /folder/{setlist_id}": APP_ONLY,
    "GET /folder/{setlist_id}/download": APP_ONLY,
    "GET /folder/{setlist_id}/exports/{export_id}": APP_ONLY,
    "GET /folder/{setlist_id}/exports/{export_id}/file": APP_ONLY,
    "GET /folder/{setlist_id}/forscore": APP_ONLY,
    "GET /folder/{setlist_id}/parts": APP_ONLY,
    "POST /forscore-sync": APP_ONLY,
    "GET /inventory/sync": APP_ONLY,
    "GET /links/{code}": APP_ONLY,
    "GET /links/{code}/qr": APP_ONLY,
    "GET /me/avatar": APP_ONLY,
    "PUT /me/onboarding": APP_ONLY,
    "GET /organisation/sync": APP_ONLY,
    "GET /ping": APP_ONLY,
    "GET /server": APP_ONLY,
    "PUT /committee/signing-settings": ASSISTANT_LOCK,
}

# Follow-up issue per area of KNOWN_GAPS (below). All of them (#861-#865) are done, so both
# tables are empty; they stay as the place for the case that a route ever needs one again.
GAP_ISSUES: dict[str, int] = {}

# Routes without a tool yet, grouped by area. Each area has a follow-up issue (GAP_ISSUES) that
# builds the tools and then removes its routes from here. This table only shrinks: a new route
# gets its tool in its own PR (repository rule "MCP-Tool im selben PR").
KNOWN_GAPS: dict[str, list[str]] = {}


# OpenAPI paths by app and number of routes. Building the schema takes 6 to 8 seconds and five
# tests of three files ask for it; the shared app is the same object for a worker's whole run and
# these tests add no route, so the schema is built once per worker instead of once per test (#891).
_PATHS_BY_APP: dict[tuple[int, int], dict[str, Any]] = {}
# One worker for these tests, so they meet in the same cache
OPENAPI_PATHS = pytest.mark.xdist_group("openapi_paths")


def openapi_paths(app: FastAPI) -> dict[str, Any]:
    """Returns the ``paths`` of the OpenAPI schema, built once per app and route count.

    :param app: The test app.
    :return: The ``paths`` object of ``app.openapi()``.
    """
    key = (id(app), len(app.router.routes))
    if key not in _PATHS_BY_APP:
        _PATHS_BY_APP[key] = app.openapi()["paths"]
    return _PATHS_BY_APP[key]


def api_routes(app: FastAPI) -> set[str]:
    """Lists the routes of ``/api/v1`` as ``"METHOD /path"`` without prefix and group.

    :param app: The test app.
    :return: Keys like ``"GET /committee/bylaws/{bylaw_id}"``; routes outside the API are skipped.
    """
    keys = set()
    for path, operations in openapi_paths(app).items():
        if not path.startswith(API_PREFIX):
            continue
        short = path.removeprefix(API_PREFIX).removeprefix(GROUP_PREFIX) or "/"
        keys.update(
            f"{method.upper()} {short}" for method in operations if method.upper() in METHODS
        )
    return keys


def gap_routes() -> list[str]:
    """Flattens the known gaps of all areas.

    :return: Every route listed in ``KNOWN_GAPS``.
    """
    return [route for routes in KNOWN_GAPS.values() for route in routes]


@OPENAPI_PATHS
def test_every_route_has_a_tool_an_exception_or_a_known_gap(app: FastAPI) -> None:
    """A route in none of the three tables is new: it needs its MCP tool in the same PR."""
    listed = set(COVERED) | set(EXCEPTIONS) | set(gap_routes())
    new = sorted(api_routes(app) - listed)

    assert not new, (
        f"{len(new)} Route(n) ohne MCP-Tool: {new}. Jede neue oder geänderte "
        "API-Funktion bekommt im selben PR ein MCP-Tool (src/tutti/mcp_server/*_tools.py, "
        "Test in tests/test_mcp_*.py). "
        "Dann die Route mit dem Tool in COVERED eintragen. Nur wenn kein Tool sein darf "
        "(für den Assistenten gesperrt, Binärdownload, Datei-Upload, nur für Apps), in "
        "EXCEPTIONS mit Grund. "
        "KNOWN_GAPS ist für neue Routen tabu."
    )


@OPENAPI_PATHS
def test_no_entry_points_to_a_route_that_is_gone(app: FastAPI) -> None:
    """A renamed or removed route must leave the tables, otherwise they rot."""
    stale = sorted((set(COVERED) | set(EXCEPTIONS) | set(gap_routes())) - api_routes(app))

    assert not stale, (
        f"Einträge für Routen, die es nicht mehr gibt: {stale}. Aus COVERED, EXCEPTIONS oder "
        "KNOWN_GAPS entfernen bzw. auf den neuen Pfad ändern."
    )


def test_a_route_is_listed_in_one_table_only() -> None:
    """A route with a tool is no gap, and an exception is no gap: the tables stay disjoint."""
    gaps = gap_routes()
    twice = sorted({route for route in gaps if gaps.count(route) > 1})
    both = sorted(
        (set(COVERED) & set(EXCEPTIONS))
        | (set(COVERED) & set(gaps))
        | (set(EXCEPTIONS) & set(gaps))
    )

    assert not twice + both, (
        f"Mehrfach eingetragen: {twice + both}. Eine Route steht in genau einer Tabelle; hat ihr "
        "Tool die Lücke geschlossen, wird sie aus KNOWN_GAPS gestrichen."
    )


def test_every_covering_tool_exists(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """The tool named in COVERED is registered on the MCP server, so a rename is noticed."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
    names = {tool["name"] for tool in tools}
    missing = sorted({tool for tool in COVERED.values() if tool not in names})

    assert not missing, f"COVERED nennt Tools, die der MCP-Server nicht anbietet: {missing}"


DOCS = Path(__file__).resolve().parent.parent / "docs"
# A name in backticks, the way the handbook writes tools, arguments and fields
CODE_NAME = re.compile(r"`([a-z][a-z0-9_]*)`")


def table_tools(page: str) -> set[str]:
    """Reads the tools the table of the section "Tools" describes.

    :param page: Markdown of the page.
    :return: The names in the first column of the table.
    """
    section = page.split("\n## Tools\n", 1)[1].split("\n### ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    return {name for row in rows for name in CODE_NAME.findall(row.split(" | ", 1)[0])}


def argument_names(schema: Any) -> set[str]:
    """Collects the names of all arguments in an input schema, also of nested objects.

    :param schema: The ``inputSchema`` of a tool or a part of it.
    :return: The names of the properties.
    """
    if isinstance(schema, list):
        return {name for part in schema for name in argument_names(part)}
    if not isinstance(schema, dict):
        return set()
    properties = schema.get("properties")
    own = set(properties) if isinstance(properties, dict) else set()
    return own | {name for part in schema.values() for name in argument_names(part)}


def unknown_tools(page: str, tools: set[str], others: set[str]) -> set[str]:
    """Finds names on the page that are meant as a tool although the server has none.

    Outside the first column a name counts as a tool when it begins with a verb the tools use
    (``list_…``, ``update_…``) and the server does not know it as something else.

    :param page: Markdown of the page.
    :param tools: Names of the tools of the server.
    :param others: Prompts and arguments, some look like tools (``plan_event``,
        ``confirm_duplicate``).
    :return: The names without a tool.
    """
    verbs = {name.split("_", 1)[0] for name in tools if "_" in name}
    named = {
        name for name in CODE_NAME.findall(page) if "_" in name and name.split("_", 1)[0] in verbs
    }
    return (table_tools(page) - tools) | (named - tools - others)


@pytest.mark.parametrize("path", ["mcp.md", "en/mcp.md"])
def test_the_handbook_describes_every_tool_and_no_other(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    path: str,
) -> None:
    """A new tool needs its row in both languages, a removed or renamed one loses it (#1272)."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = all_tools(test_client, db_session, idp)
        # The member with all rights that ``all_tools`` creates
        prompts = rpc(test_client, token(idp, "alle-rechte"), "prompts/list", {})["prompts"]
    tools = {tool["name"] for tool in listed}
    others = {prompt["name"] for prompt in prompts}
    others |= {name for tool in listed for name in argument_names(tool["inputSchema"])}
    page = (DOCS / path).read_text(encoding="utf-8")
    missing = sorted(tools - set(CODE_NAME.findall(page)))
    unknown = sorted(unknown_tools(page, tools, others))

    assert not missing, f"{len(missing)} Tools fehlen in docs/{path}: {missing}"
    assert not unknown, f"docs/{path} nennt Tools, die es nicht gibt: {unknown}"


def test_an_unknown_tool_on_the_page_is_found() -> None:
    """The check sees a wrong name in the table and in a sentence, but no argument or prompt."""
    page = (
        "# MCP\n\n## Tools\n\n| Tool | Zweck |\n|---|---|\n"
        "| `lend`, `borrow` | Mit `dry_run`, danach `list_ghosts` |\n\n"
        "### Planen\n\nDer Prompt `list_event` und das Tool `list_loans`.\n"
    )

    assert table_tools(page) == {"lend", "borrow"}
    assert unknown_tools(page, {"lend", "list_loans"}, {"list_event"}) == {"borrow", "list_ghosts"}


def test_no_description_names_a_tool_that_is_gone(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """An assistant would call the tool a description sends it to, so it has to exist (#1276)."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = all_tools(test_client, db_session, idp)
    tools = {tool["name"] for tool in listed}
    verbs = {name.split("_", 1)[0] for name in tools if "_" in name}
    arguments = {name for tool in listed for name in argument_names(tool["inputSchema"])}
    unknown = {
        (tool["name"], name)
        for tool in listed
        # The whole tool: the arguments have descriptions of their own
        for name in re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b", str(tool))
        if name.split("_", 1)[0] in verbs and name not in tools | arguments
    }

    assert not unknown, f"Beschreibungen nennen Tools, die es nicht gibt: {sorted(unknown)}"


# Beginnings of the names of tools that delete something or cannot be taken back
DESTRUCTIVE = ("delete_", "remove_", "erase_", "write_off_", "book_")
# Final as well, though the name does not say so
ALSO_DESTRUCTIVE = {
    "draw_accounting_audit_sample",
    "finish_inventory_count",
    "retire_inventory_count",
    "retire_inventory_item",
    "share_setlist",
}


def test_destructive_tools_say_so(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """A client asks the member only for tools with ``destructiveHint`` (#1080)."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
    harmless = sorted(
        tool["name"]
        for tool in tools
        if (tool["name"].startswith(DESTRUCTIVE) or tool["name"] in ALSO_DESTRUCTIVE)
        and not tool["annotations"].get("destructiveHint")
    )

    assert {tool["name"] for tool in tools} >= ALSO_DESTRUCTIVE
    assert not harmless, f"Diese Tools brauchen annotations=DELETE: {harmless}"


def test_every_exception_has_a_reason() -> None:
    """An exception without a reason is a gap in disguise."""
    assert all(len(reason) > 10 for reason in EXCEPTIONS.values())


def test_every_gap_area_has_a_follow_up_issue() -> None:
    """A gap without an issue is forgotten: each area of KNOWN_GAPS names its issue."""
    assert set(KNOWN_GAPS) == set(GAP_ISSUES)


# Only ever lower this number. A new route needs its tool, so the gaps may not grow (#858).
MAX_KNOWN_GAPS = 0


def test_known_gaps_only_shrink() -> None:
    """The number of routes without a tool never rises; lower MAX_KNOWN_GAPS when a gap closes."""
    assert len(gap_routes()) <= MAX_KNOWN_GAPS, (
        f"{len(gap_routes())} Lücken, erlaubt sind {MAX_KNOWN_GAPS}. Neue Routen brauchen ein "
        "Tool, KNOWN_GAPS wächst nicht."
    )


# Keys that a route inside and one outside the group share. Both are the same thing for the tables
# (``GET /ping``: the health check of the apps), so one entry covers both. Never add to this.
SHARED_KEYS = {"GET /ping"}


@OPENAPI_PATHS
def test_route_keys_are_unique(app: FastAPI) -> None:
    """A group route and a route outside the group share a key only if listed in SHARED_KEYS."""
    seen: dict[str, int] = {}
    for path, operations in openapi_paths(app).items():
        if not path.startswith(API_PREFIX):
            continue
        short = path.removeprefix(API_PREFIX).removeprefix(GROUP_PREFIX) or "/"
        for method in operations:
            if method.upper() in METHODS:
                key = f"{method.upper()} {short}"
                seen[key] = seen.get(key, 0) + 1

    assert {key for key, count in seen.items() if count > 1} == SHARED_KEYS
